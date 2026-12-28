import os,sys,ctypes as C,traceback
from pathlib import Path
base=Path(os.environ['QX_NEDO_ROOT'])
runtime_cache=Path(os.environ['TEMP'])/'qx_nedo_plus'
runtime_cache.mkdir(parents=True,exist_ok=True)
log=open(runtime_cache/f'solver-{os.getpid()}.log','w',encoding='utf8',buffering=1)
sys.stdout=sys.stderr=log
C.windll.kernel32.GetModuleHandleW.restype=C.c_void_p
driver=C.CDLL('worker.exe',handle=C.windll.kernel32.GetModuleHandleW(None))
driver.read_state.argtypes=[C.c_void_p,C.c_size_t]
driver.read_state.restype=C.c_size_t
driver.solved.argtypes=[C.c_void_p,C.c_size_t,C.c_uint64,C.c_uint32,C.c_int,C.c_int]
driver.solved.restype=None
driver.report.argtypes=[C.c_uint32,C.c_char_p]
driver.report.restype=None

def main():
    sys.path.insert(0,str(base/'upstream'))
    os.environ['TRITON_CACHE_DIR']=str(runtime_cache/'triton_cache')
    os.environ['WARP_CACHE_PATH']=str(runtime_cache/'warp_cache')
    import numpy as np,torch,warp as wp
    import hashlib
    if hashlib.sha256((base/'upstream/checkpoints/2026-12-05.pt').read_bytes()).hexdigest()!='2be06733c735120e89ad008b1a79e216290a3026db9b83d5cb6389e06b3c498f':raise ValueError('WEIGHT_HASH')
    wp.config.kernel_cache_dir=str(runtime_cache/'warp_cache')
    from dataclasses import replace
    from nedo.config import load_config,inference_weights,load_checkpoint
    from nedo.model import ModelBuilder
    from nedo.nn.network import LearnedOptimizer
    from nedo.solver.solver import Solver
    from nedo.state import Control,State
    torch.set_num_threads(1)
    torch.cuda.set_per_process_memory_fraction(.35)
    if torch.cuda.mem_get_info()[0] < (1024<<20): raise RuntimeError('GPU_HEADROOM')
    torch.set_grad_enabled(False)
    w=inference_weights(load_checkpoint(base/'upstream/checkpoints/2026-12-05.pt'))
    net=LearnedOptimizer(**w["config"]["network"]).cuda().eval()
    net.load_state_dict(w['network'])
    print("neural",sum(p.numel() for p in net.parameters()))
    cfg=load_config(base/'upstream/config.yaml')
    from nedo.collision.body import BodyContactQuery

    class MeshQuery(BodyContactQuery):
        def query(self, candidate, body_next, body_current):
            contact = super().query(candidate, body_next, body_current)
            if self.all_closed:
                return contact
            # Open sheets have no inside. Orient their tangent planes towards
            # the cloth's side at the start of this substep.
            normal = contact.collision_normals
            gap = candidate[:,None] - contact.collision_points + contact.collision_displacement
            flip = (self._comp_closed[None,:,None] == 0) & ((normal*gap).sum(-1,keepdim=True) < 0)
            return replace(contact, collision_normals=torch.where(flip, -normal, normal))

    class PlainSolver(Solver):
        def inference_network(self):
            return self.network

        def constrain(self,positions,control):
            return torch.where(self.model.pinned[:,None],control.pin_targets,positions)
        def finish(self,state,**kw):
            # Limit residual penetration after the learned optimizer. Use the
            # existing contact planes and leave prescribed vertices untouched.
            contact=state.body_contact
            if contact is not None:
                x=state.candidate
                normal=contact.collision_normals
                gap=((x[:,None]-contact.collision_points)*normal).sum(-1,keepdim=True)
                correction=(normal*(.0015-gap).clamp_min(0)).sum(1)
                state.candidate=torch.where(self.model.pinned[:,None],x,x+correction)
            return super().finish(state,**kw)
        def predict(self,state,control,**kw):
            a,b=super().predict(state,control,**kw)
            # Shift the inertia minimum and initial guess equally. Gravity is
            # included once in the external acceleration, in local SI units.
            shift=self.acceleration*(self.model.config.dt**2)
            return self.constrain(a+shift,control),self.constrain(b+shift,control)

    class Cloth:
        def __init__(self,x,tri,iters,body,body_tri):
            self.model=model=ModelBuilder(x,tri).build(cfg.material,replace(cfg.physics,
                gravity=0.0,cloth_contact_stiffness=0.,damping_rate=1.4))
            query=MeshQuery(body_tri) if len(body_tri) else None
            self.solver=PlainSolver(model,net,body_tri,body_query=query,config=replace(cfg.solver,dat=False,cuda_graph=False,
                                 reuse_contacts=False,iterations=iters))
            self.x=x.clone()
            self.v=torch.zeros_like(x)
            self.prev=self.v.clone()
            self.h=net.initial_history(x[None])
            self.targets=x.clone()
            self.solver.acceleration=torch.zeros_like(x)
            self.body=body.clone()
            self.next_body=body.clone()
            self.ctl=Control(self.body,self.next_body,self.targets)
            stream=torch.cuda.Stream()
            stream.wait_stream(torch.cuda.current_stream())
            with torch.cuda.stream(stream):
                for _ in range(3): self.run()
                self.graph=torch.cuda.CUDAGraph()
                with torch.cuda.graph(self.graph,stream=stream):
                    self.run()
            torch.cuda.current_stream().wait_stream(stream)
            self.x.copy_(x)
            self.v.zero_()
            self.prev.zero_()
            self.history(net.initial_history(x[None]))
        def history(self,h):
            self.h.last_gradient.copy_(h.last_gradient)
            self.h.last_update.copy_(h.last_update)
            self.h.log_scale.copy_(h.log_scale)
        def run(self):
            state=State(self.x,self.v,self.prev,self.h)
            self.solver.step(state,self.ctl,compute_energy=False)
            self.x.copy_(state.positions)
            self.prev.copy_(state.previous_velocity)
            self.v.copy_(state.velocity)
            self.history(state.history)

        # solver end
    n,faces,m,nf,ne,nc=map(int,sys.argv[1:7])
    fields=3*(n+m)
    off=fields+4*n+9
    top=off+2*ne
    clock=top+3*(nf+nc)
    buf=np.empty(clock+3+3*faces,np.float32)
    result=np.empty(3*nc+ne,np.float32)
    sign=torch.tensor([1.,1.,-1.],device='cuda')
    def world(v):
        return torch.as_tensor(v[:,[0,2,1]].copy(),device='cuda')*sign
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import dijkstra,connected_components
    cloth=grip=last_frame=None
    step=0
    cuts=np.zeros(ne,bool)
    cache={}
    cache_bytes=0

    def rebuild(transfer):
        nonlocal cloth,grip
        # Corners belong to the same particle iff the incident face fan is
        # still joined at that vertex through uncut edges.
        if cuts.any():
            active=~cuts[shared]
            pairs=ends[active]
            a,b=pairs[:,0,:].reshape(-1),pairs[:,1,:].reshape(-1)
            graph=csr_matrix((np.ones(len(a),np.uint8),(a,b)),shape=(nc,nc))
            _,particle=connected_components(graph,directed=False)
        else:
            particle=verts.copy()
        _,first=np.unique(particle,return_index=True)
        source=verts[first]
        tri=particle[loops]
        x=world(basepos[source])
        model=Cloth(x,torch.tensor(tri,dtype=torch.int64,device='cuda'),iterations,body,body_tri)
        if transfer:
            old_index=torch.as_tensor(cloth.particle[first],device='cuda',dtype=torch.long)
            for name in ('x','v','prev'):
                getattr(model,name).copy_(getattr(cloth,name)[old_index])
            model.body.copy_(cloth.body)
        model.particle=particle
        model.source=source
        model.rest=x
        model.adjacency=None
        model.tri=tri
        cloth=model
        grip=None

    def neighbors(i,radius,mask):
        if radius==0:
            return np.array([i])
        if cloth.adjacency is None:
            pairs=cloth.tri[:,[0,1,1,2,2,0]].reshape(-1,2)
            u,v=np.unique(np.sort(pairs,axis=1),axis=0).T
            rest=basepos[cloth.source]
            dist=np.linalg.norm(rest[u]-rest[v],axis=1)
            size=len(rest)
            graph=csr_matrix((dist,(u,v)),shape=(size,size))
            cloth.adjacency=graph+graph.T
        return np.flatnonzero(np.isfinite(dijkstra(cloth.adjacency,indices=i,limit=radius)) & ~mask)

    def snapshot(frame):
        nonlocal cache_bytes
        tensors=(cloth.x,cloth.v,cloth.prev,cloth.h.last_gradient,cloth.h.last_update,cloth.h.log_scale,cloth.body)
        cost=cuts.nbytes+sum(t.numel()*t.element_size() for t in tensors)
        while cache and (cache_bytes+cost>128*1024**2 or len(cache)>=250):
            cache_bytes-=cache.pop(next(iter(cache)))[0]
        if cost<=128*1024**2:
            cache[frame]=(cost,step,cuts.copy(),[v.cpu() for v in tensors])
            cache_bytes+=cost

    def restore(frame):
        nonlocal cache_bytes,step,grip
        _,step,old,values=cache[frame]
        if not np.array_equal(cuts,old):
            cuts[:]=old
            rebuild(False)
        for dst,src in zip((cloth.x,cloth.v,cloth.prev,cloth.h.last_gradient,cloth.h.last_update,
                            cloth.h.log_scale,cloth.body),values):
            dst.copy_(src)
        grip=None
        for key in list(cache):
            if key>frame:
                cache_bytes-=cache.pop(key)[0]

    def publish():
        xyz=(cloth.x*sign)[:,[0,2,1]].contiguous().cpu().numpy()
        if not np.isfinite(xyz).all():raise ValueError("NON_FINITE_SOLUTION")
        result[:3*nc].reshape(-1,3)[:]=xyz[cloth.particle]
        result[3*nc:]=cuts
        # Report only a real, contiguous range of stored whole frames.
        stored = [int(f) for f in cache if f.is_integer()]
        first, last = 0, -1
        if stored and stored[-1] - stored[0] + 1 == len(stored):
            first, last = stored[0], stored[-1]
        driver.solved(result.ctypes.data,result.size,step,int(cuts.sum()),first,last)
        return xyz

    while True:
        if driver.read_state(buf.ctypes.data,buf.size)!=buf.size:raise ValueError("STATE_LENGTH")
        g,iterations,steps,radius,play,anchor,*target=buf[off-9:off]
        frame,fps,_=map(float,buf[clock:clock+3])
        iterations,steps=round(float(iterations)),round(float(steps))
        body_np=buf[3*n:fields].reshape(m,3)
        body=world(body_np)
        allow=buf[off:off+ne]>.5
        threshold=buf[off+ne:top]
        if not (1<=steps<=64 and 1<=iterations<=64 and -100<=g<=100 and
                radius>=0 and -1<=anchor<nc and int(anchor)==anchor and fps>0):
            raise ValueError("CHECK_GRAVITY_ITERATIONS_STEPS_OR_GRAB")
        if (threshold[allow]<0).any():raise ValueError("NEGATIVE_STRAIN_LIMIT")
        body_faces=buf[top:top+3*nf].view(np.int32).reshape(-1,3)
        if nf:
            if body_faces.min()<0 or body_faces.max()>=m:raise ValueError("INVALID_COLLIDER")
            ca,cb,cc=body_np[body_faces.T]
            if np.any(np.linalg.norm(np.cross(cb-ca,cc-ca),axis=1)<1e-10):
                raise ValueError("DEGENERATE_COLLIDER")
        if cloth is None:
            body_tri=torch.tensor(body_faces,dtype=torch.int32,device='cuda')
            verts,edge,face=buf[top+3*nf:clock].view(np.int32).reshape(-1,3).T.copy()
            loops=buf[clock+3:].view(np.int32).reshape(-1,3).copy()
            if loops.min()<0 or loops.max()>=nc or verts.min()<0 or verts.max()>=n or edge.min()<0 or edge.max()>=ne:
                raise ValueError("INVALID_CORNERS")
            tri=verts[loops]
            basepos=buf[:3*n].reshape(n,3).copy()
            a,b,c=basepos[tri.T]
            if np.any(np.linalg.norm(np.cross(b-a,c-a),axis=1)<1e-10):raise ValueError("DEGENERATE_FACE")
            if len(np.unique(tri))!=n:raise ValueError("LOOSE_VERTICES")
            counts=np.bincount(edge,minlength=ne)
            if counts.max()>2 or counts.min()==0:raise ValueError("NON_MANIFOLD_OR_LOOSE_EDGES")
            next_corner=np.arange(nc)+1
            starts=np.flatnonzero(np.r_[True,np.diff(face)!=0])
            next_corner[np.r_[starts[1:]-1,nc-1]]=starts
            shared=np.flatnonzero(counts==2)
            sides=np.argsort(edge,kind='stable')[np.cumsum(counts)[shared,None]+np.array([-2,-1])]
            ends=np.stack([sides,next_corner[sides]],axis=2)
            reverse=verts[ends[:,:,0]]>verts[ends[:,:,1]]
            ends[reverse]=ends[reverse][:,::-1]
            if not np.array_equal(verts[ends[:,0]],verts[ends[:,1]]):raise ValueError("INVALID_EDGE")
            u,v=verts[ends[:,0]].T
            lengths=np.linalg.norm(basepos[u]-basepos[v],axis=1)
            rebuild(False)
            print("NeDO CUDA",torch.cuda.get_device_name(),n,faces,iterations)
            publish()
            continue
        if play==2:
            if last_frame is None:
                origin=frame
                rate=fps
                last_frame=frame
                cloth.body.copy_(body)
                snapshot(frame)
                publish()
                continue
            if fps!=rate:raise ValueError("RESET_AFTER_FPS_CHANGE")
            if frame==last_frame:
                publish()
                continue
            if frame<last_frame:
                if frame in cache:
                    restore(frame)
                elif frame<=origin:
                    cuts.fill(False)
                    step=0
                    rebuild(False)
                    cache.clear()
                    cache_bytes=0
                    origin=frame
                    snapshot(frame)
                else:raise ValueError("REWIND_TO_FIRST_FRAME")
                last_frame=frame
                publish()
                continue
            if frame-last_frame>1.001:raise ValueError("USE_PLAY_EVERY_FRAME")
            def at(t):return round((t-origin)/rate/cfg.physics.dt)
            steps=at(frame)-at(last_frame)
            if steps>600:raise ValueError("FRAME_STEP_BUDGET")
            last_frame=frame
        else:
            cache.clear()
            cache_bytes=0
            last_frame=None
        force=world(buf[fields+n:fields+4*n].reshape(n,3)[cloth.source])
        force[:,1]-=float(g)
        cloth.solver.acceleration.copy_(force)
        if step==0 and play!=2:
            cloth.body.copy_(body)
        body_start=cloth.body.clone() if m else None
        mask=buf[fields:fields+n][cloth.source]>.5
        pins=mask.copy()
        cloth.targets.copy_(cloth.rest)
        i=int(cloth.particle[int(anchor)]) if anchor>=0 else -1
        if i<0 or mask[i]:
            grip=None
        else:
            if grip!=(i,radius) or not np.array_equal(previous_mask,mask):
                near=neighbors(i,float(radius),mask)
                indices=torch.as_tensor(near,device='cuda',dtype=torch.long)
                relative=cloth.x[indices]-cloth.x[i]
                previous_mask=mask.copy()
                grip=(i,radius)
                print("GRIP",i,len(near),radius)
            pins[near]=True
            dest=world(np.array([target],np.float32))[0]+relative
            old=cloth.x[indices]
        cloth.model.pinned.copy_(torch.as_tensor(pins,device='cuda'))
        for k in range(steps):
            if grip is not None:
                cloth.targets[indices]=torch.lerp(old,dest,(k+1)/steps)
            if m:
                torch.lerp(body_start,body,(k+1)/steps,out=cloth.next_body)
            cloth.graph.replay()
            if m:cloth.body.copy_(cloth.next_body)
            step+=1
        eligible=allow[shared]&~cuts[shared]
        if steps and eligible.any():
            xyz=cloth.x.cpu().numpy()
            a,b=cloth.particle[ends[eligible,0]].T
            stretch=np.linalg.norm(xyz[a]-xyz[b],axis=1)
            ids=shared[eligible]
            torn=ids[stretch>lengths[eligible]*(1+threshold[ids])]
            if len(torn):
                cuts[torn]=True
                rebuild(True)
                print("CUT",step,len(torn),len(cloth.source))
        if play==2:snapshot(frame)
        publish()


try:
    main()
except BaseException as e:
    traceback.print_exc()
    msg=str(e)
    kind=1 if isinstance(e,MemoryError) else (2 if "out of memory" in msg.lower() else 5)
    driver.report(kind,(type(e).__name__+": "+msg).encode('ascii','replace'))
