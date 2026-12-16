# SPDX-License-Identifier: Apache-2.0
"""Run inside the workspace Blender on the LT Suzanne copy with QCYCLES_LT_FG=gather."""
from pathlib import Path
from types import SimpleNamespace
import json
import os
import sys
import time

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0,str(Path(__file__).resolve().parent))
from glass_render import BASE, fixture, render
from cycles_lpe_path_segment import select, whole_event, segment
from cycles_lpe_state_limits import connect
from point_probe import fixture as plate, WIDTH, SIZE

root = BASE/'fg_plus'/'validation'
args = sys.argv[sys.argv.index('--')+1:]
case = args[0]
out = root/case
out.mkdir(parents=True,exist_ok=True)
assert os.environ.get('QCYCLES_LT_FG') == 'gather'


def setup(s, lamp, photon=False):
    c = s.cycles
    lamp.data.cycles.is_caustics_light = True
    c.caustics_method = 'PHOTON' if photon else 'LIGHT_TRACING'
    c.use_auto_tile = c.use_gpu_guiding = c.use_photon_cache = False
    c.use_denoising = c.use_adaptive_sampling = c.use_animated_seed = False
    c.photon_caustics_separate_sampling = False
    c.photon_cache_order = 'BEFORE'
    c.light_tracing_paths = 9216
    c.light_tracing_reflections = c.use_photon_guiding = True
    c.photon_caustics_radius = .02
    c.use_photon_adaptive_radius = photon
    c.use_photon_neural_bandwidth = False
    c.time_limit = 0
    if photon:
        c.photon_caustics_count = 4096
        c.photon_caustics_update_interval = 1
        c.photon_caustics_footprint = 'DIFFERENTIAL'
        c.photon_reconstruction_method = 'ELLIPSE_COVERAGE'
        c.use_photon_cell_statistics = True
        c.use_photon_gradient_guard = True
        c.photon_adaptive_max_scale = 2
        c.photon_adaptive_neighbors = 16
        c.use_photon_motion_blur_correction = True
    layer = bpy.context.view_layer
    layer.cycles.use_pass_caustics = True
    tree = bpy.data.node_groups.new('LT verification','LPENodeTree')
    layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    total = tree.nodes.new('LPENodeTotalLighting')
    connect(tree,output,'All',total.outputs['Caustics'])
    connect(tree,output,'OnlyPhoton',total.outputs['Photon'])
    return tree,output


def paths(t,o,lamp,ground,mirror):
    recv = select(t,ground,'Total Light',select(t,lamp,'Total Light',match='DEFAULT'))
    for k,v in [('Direct',recv),('Indirect',segment(t,recv,'ANY','ONE_OR_MORE')),
                ('Mirror',select(t,mirror,'Glossy',recv)),
                ('Transmission',segment(t,recv,'TRANSMISSION','ONE_OR_MORE'))]:
        connect(t,o,k,whole_event(t,v,'CAUSTICS'))


def proof(s,label,spp):
    """Separate CUPTI verification run. Its instrumentation does not affect timing rows."""
    path = out/(label+'.tsv')
    if path.exists():
        assert (out/(label+'.blend')).is_file()
        assert path.read_text().count('photon_caustics_reconstruct') == (
            spp if s.cycles.caustics_method=='PHOTON' else 0)
        frame(s,label,spp)
        return
    import ctypes as ct
    from glass_render import check
    cuda = Path('C:/Program Files/NVIDIA GPU Computing Toolkit/CUDA/v12.9')
    dlls = [os.add_dll_directory(str(cuda/p)) for p in ('bin','extras/CUPTI/lib64')]
    gpu = ct.CDLL(str(BASE/'glass_activity/gpu_activity.dll'))
    check(gpu.gpu_open())
    try:
        s.cycles.samples,s.cycles.seed = spp,41
        s.render.filepath = '//'+label+'.exr'
        bpy.context.view_layer.update()
        copy = out/(label+'.blend')
        if not copy.exists():
            bpy.ops.wm.save_as_mainfile(filepath=str(copy),copy=True,relative_remap=False)
        assert not (out/(label+'.exr')).exists(), 'Existing EXR without corresponding CUPTI trace'
        check(gpu.gpu_begin())
        frame(s,label,spp)
        stats = (ct.c_uint64*6)()
        check(gpu.gpu_end(stats))
        check(gpu.gpu_stages(os.fsencode(path)))
        assert not stats[4]
        rows = path.read_text().splitlines()
        count = sum('photon_caustics_reconstruct' in row for row in rows)
        print('RECONSTRUCTION',label,count,flush=True)
        assert count == (spp if s.cycles.caustics_method=='PHOTON' else 0)
    finally:
        check(gpu.gpu_close())


def frame(s,name,n=128,seed=41):
    path = out/(name+'.exr')
    meta = path.with_suffix('.json')
    c = s.cycles
    c.samples,c.seed = n,seed
    layer = bpy.context.view_layer
    layer.update()
    assert not layer.lpe_node_tree.state_error,layer.lpe_node_tree.state_error
    assert c.integrator_method=='PATH_TRACING' and not c.use_denoising
    photon = c.caustics_method=='PHOTON'
    cfg = dict(spp=n,seed=seed,frame=s.frame_current_final,blur=s.render.use_motion_blur,
               shutter=s.render.motion_blur_shutter,method=c.caustics_method,
               guide=c.use_photon_guiding,adaptive=c.use_photon_adaptive_radius,
               neural=c.use_photon_neural_bandwidth,
               radius=c.photon_caustics_radius if photon else c.light_tracing_radius,
               photon_radius=c.photon_caustics_radius,
               footprint=c.photon_caustics_footprint if photon else 'DISK',
               reconstruction=c.photon_reconstruction_method if photon else 'NONE',
               guard=c.use_photon_gradient_guard if photon else False,
               interval=c.photon_caustics_update_interval if photon else 1,
               paths=c.photon_caustics_count if photon else c.light_tracing_paths,
               energy={ob.name:ob.data.energy for ob in s.objects if ob.type=='LIGHT'})
    if path.exists() or meta.exists():
        assert path.exists() and meta.exists(), f'Incomplete output pair at {path}'
        prior = json.loads(meta.read_text())
        # Early runs predate the split radius and only stored the active value.
        for key, value in cfg.items():
            if key=='photon_radius' and key not in prior:
                continue
            if not photon and key in ('reconstruction','guard') and key not in prior:
                continue
            assert prior[key]==value, (path,key,prior[key],value)
        return render.read_passes(path)
    print('BEGIN',name,cfg,flush=True)
    s.render.filepath = str(path)
    t = time.perf_counter()
    bpy.ops.render.render(write_still=True)
    cfg['wall'] = time.perf_counter()-t
    a = render.read_passes(path)
    cfg['rgb'] = {k:float(v.sum(dtype=np.float64)) for k,v in a.items()
                  if k.startswith('LPE_') or k in ('Caustics','Combined')}
    print('FRAME',name,round(cfg['wall'],3),{k:round(v,5) for k,v in cfg['rgb'].items()},flush=True)
    assert all(np.isfinite(v).all() for v in a.values())
    meta.write_text(json.dumps(cfg,indent=2))
    return a


def monkey(shutter='still',photon=False):
    s = fixture('pt',shutter,out)
    lamp,ground,glass = [s.objects[k] for k in ('Light','Plane','Cube')]
    mirror = next(o for o in s.objects if o.name.startswith('Bézier'))
    ground.cycles.is_caustics_receiver = photon
    t,o = setup(s,lamp,photon)
    paths(t,o,lamp,ground,mirror)
    return s,t,o,lamp,glass


def multi():
    s,t,o,a,glass = monkey()
    def make(name,kind,pos,watts):
        d = bpy.data.lights.new(name,kind)
        d.energy = watts
        ob = bpy.data.objects.new(name,d)
        s.collection.objects.link(ob)
        ob.location = pos
        ob.rotation_euler = (glass.location-ob.location).to_track_quat('-Z','Y').to_euler()
        return ob
    b = make('Side','POINT',(-1.52,1.4,2.9),300)
    b.data.shadow_soft_size = 0
    fill = make('Fill','AREA',(1,-2,3),50)
    fill.data.size = 1
    fill.data.cycles.is_caustics_light = False
    for label,ob in [('A',a),('B',b),('Fill',fill)]:
        source = select(t,ob,'Total Light',match='DEFAULT')
        connect(t,o,label,whole_event(t,source,'CAUSTICS'))
        connect(t,o,'Full'+label,source)
    c = s.cycles
    if case=='multi_split':
        b.data.cycles.is_caustics_light = True
        recv = select(t,s.objects['Plane'],'Total Light',select(t,b,'Total Light',match='DEFAULT'))
        connect(t,o,'BDirect',whole_event(t,recv,'CAUSTICS'))
        connect(t,o,'BIndirect',whole_event(t,segment(t,recv,'ANY','ONE_OR_MORE'),'CAUSTICS'))
        frame(s,'marked_AB',256)
        return
    def run(name,mark,guide=True,power=300,n=128,seed=41):
        c.use_photon_guiding = guide
        a.data.cycles.is_caustics_light = 'A' in mark
        b.data.cycles.is_caustics_light = 'B' in mark
        b.data.energy = power
        return frame(s,name,n,seed)
    run('warm','AB',n=2)
    for m in ('AB','A','B','off'):
        run('raw_'+m,m,False)
    run('raw_dim','AB',False,30)
    for n in (128,256,512):
        run('both_'+str(n),'AB',n=n)
        run('dim_'+str(n),'AB',power=30,n=n)
    run('ref','AB',n=2048,seed=211)
    run('ref_dim','AB',power=30,n=2048,seed=353)


def animate(s,ob,velocity):
    start = ob.location.copy()
    for f in (18,22):
        ob.location = start + velocity*(f-20)
        ob.keyframe_insert('location',frame=f)
    act = ob.animation_data.action
    for strip in act.layers[0].strips:
        for fc in strip.channelbag(act.slots[0]).fcurves:
            for k in fc.keyframe_points:
                k.interpolation = 'LINEAR'
    s.frame_set(20)
    return start


def slices(s,ob,f,velocity,k=8,n=256,seed=3000):
    s.render.use_motion_blur = False
    s.frame_set(f)
    center = ob.location.copy()
    for j in range(k):
        t = .8*((j+.5)/k-.5)
        s.frame_set(int(f+t),subframe=f+t-int(f+t))
        assert (ob.location-center-t*velocity).length<1e-4
        frame(s,f'slice_{f}_{j}',n,seed+f*100+j)
    s.frame_set(f)


def motion():
    photon = case in ('pglass','pglass_extra','proof_photon')
    camera = case=='camera'
    s,t,o,lamp,glass = monkey('still' if camera else 'uniform',photon)
    c = s.cycles
    ob = s.camera if camera else glass
    velocity = (s.camera.matrix_world.to_quaternion() @ Vector((1,0,0))).normalized()*(.32 if camera else .62)
    if camera:
        animate(s,ob,velocity)
    s.frame_set(20)
    s.render.use_motion_blur = True
    if case.startswith('proof_'):
        proof(s,'MotionPhoton4096' if photon else 'MotionFG',128 if photon else 512)
        return
    if case=='pglass_extra':
        total = t.nodes.new('LPENodeTotalLighting')
        for j in (0,1,2,3):
            connect(t,o,'Diffuse'+str(j),whole_event(t,total.outputs['Photon'],'DIFFUSE',j))
        frame(s,'depth',128)
        return
    if case=='glass_check':
        assert not c.is_property_set('light_tracing_radius')
        frame(s,'old_file',128)
        c.light_tracing_radius = .01
        frame(s,'narrow',128)
        assert abs(c.photon_caustics_radius-.02)<1e-7
        return
    if case=='ref16':
        slices(s,ob,20,velocity,k=16,n=192,seed=12000)
        return
    if case=='shutter_audit':
        frame(s,'warm',2)
        for seed in (73,107,211):
            frame(s,f'seed_{seed}',256,seed)
        frame(s,'ref_uniform',2048,935)
        return
    frame(s,'warm',2)
    for f in ([20] if camera or photon else [20,19,21]):
        s.frame_set(f)
        for n in ([256] if f!=20 or camera else [128,256,512]):
            frame(s,f'mb_{f}_{n}',n)
    if photon:
        return
    if not camera:
        s.frame_set(20)
        curve = s.render.motion_blur_shutter_curve
        for p in curve.curves[0].points:
            p.location.y = .05 + .95*p.location.x
        curve.update()
        frame(s,'ramp_20',256)
        for p in curve.curves[0].points:
            p.location.y = 1
        curve.update()
        s.render.use_motion_blur = False
        frame(s,'closed',128)
        data = ob.animation_data.action
        ob.animation_data.action = None
        s.frame_set(20)
        frame(s,'static',128)
        s.render.use_motion_blur = True
        frame(s,'static_shutter',128)
        ob.animation_data.action = data
        s.frame_set(20)
    for f in ([20] if camera else [20,19,21]):
        slices(s,ob,f,velocity,n=256 if f==20 else 128)


def layers():
    photon = case in ('plates_photon','plates_extra','plates_proof')
    s = plate(SimpleNamespace(case='mirror',mode='pt',radius=0.0))
    s.camera.data.clip_start = .0005
    step = WIDTH/SIZE
    rear = s.objects['C Receiver']
    front = render.mesh('Front',[render.quad(24*step*.7,2,-2,2,.24)],rear.active_material)
    flag = render.mesh('Flag',[render.quad(34*step*.5,37*step*.5,-.07,.07,.4)],
                       render.material('black',(0,0,0),raytrace=False))
    for obj in (rear,front):
        obj.cycles.is_caustics_receiver = photon
    lamp = s.objects['A Point']
    for name in ('B Main','B Rare'):
        s.objects[name].cycles.is_caustics_caster = True
    t,o = setup(s,lamp,photon)
    c = s.cycles
    c.max_bounces = 4
    s.render.motion_blur_position = 'CENTER'
    s.render.motion_blur_shutter = .8
    curve = s.render.motion_blur_shutter_curve
    curve.initialize()
    for p in curve.curves[0].points:
        p.location.y = 1
    curve.update()
    mat = bpy.data.materials.new('Test interface')
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    bsdf = nt.nodes.new('ShaderNodeBsdfRefraction')
    bsdf.inputs['Color'].default_value = (1,1,1,1)
    bsdf.inputs['IOR'].default_value = 1.0001
    bsdf.inputs['Roughness'].default_value = 0
    nt.links.new(bsdf.outputs[0],nt.nodes.new('ShaderNodeOutputMaterial').inputs['Surface'])
    pane = render.mesh('Eye',[render.quad(-.002,.002,-.002,.002,.797)],mat)
    for name,ob in [('Front',front),('Rear',rear)]:
        recv = select(t,ob,'Total Light',select(t,lamp,'Total Light',match='DEFAULT'))
        connect(t,o,name,whole_event(t,select(t,pane,'Transmission',recv),'CAUSTICS'))
        connect(t,o,name+'Direct',whole_event(t,recv,'CAUSTICS'))
    velocity = Vector((.035,0,0))
    animate(s,flag,velocity)
    if case=='plates_motion':
        s.render.use_motion_blur = True
        frame(s,'warm',2)
        frame(s,'moving',256)
        pane.hide_render = True
        frame(s,'moving_direct',256)
        pane.hide_render = False
        slices(s,flag,20,velocity,n=128)
        pane.hide_render = True
        for j in range(8):
            tm = 19.6+.1*(j+.5)
            s.frame_set(int(tm),subframe=tm-int(tm))
            frame(s,f'direct_20_{j}',128,5000+j)
        return
    s.render.use_motion_blur = False
    if case=='plates_proof':
        proof(s,'LayersPhoton4096',256)
        return
    if case=='plates_check':
        frame(s,'old_file',128)
        c.light_tracing_radius = .01
        assert abs(c.photon_caustics_radius-.02)<1e-7
        frame(s,'separate',256)
        frame(s,'separate512',512)
        pane.hide_render = True
        frame(s,'direct',128)
        pane.hide_render = False
        c.light_tracing_radius = .005
        frame(s,'fine',256)
        c.light_tracing_radius = .01
        s.render.use_motion_blur = True
        frame(s,'moving',256)
        s.render.use_motion_blur = False
        s.render.filepath = '//edge_preview.exr'
        c.samples = 256
        save_path = out/'TwoLayers.blend'
        if not save_path.exists():
            bpy.ops.wm.save_as_mainfile(filepath=str(save_path),copy=True)
        c.caustics_method = 'PHOTON'
        assert abs(c.photon_caustics_radius-.02)<1e-7
        c.photon_caustics_count = 4096
        c.photon_caustics_update_interval = 1
        c.photon_caustics_footprint = 'DIFFERENTIAL'
        c.photon_reconstruction_method = 'ELLIPSE_COVERAGE'
        c.use_photon_adaptive_radius = c.use_photon_gradient_guard = True
        c.use_photon_cell_statistics = True
        c.photon_adaptive_max_scale,c.photon_adaptive_neighbors = 2,16
        frame(s,'switch_back',128)
        return
    if case=='plates_extra':
        total = t.nodes.new('LPENodeTotalLighting')
        for j in (1,2,3):
            connect(t,o,'Diffuse'+str(j),whole_event(t,total.outputs['Photon'],'DIFFUSE',j))
        frame(s,'depth4',128)
        c.diffuse_bounces = 0
        frame(s,'no_diffuse',128)
        return
    if case=='plates_photon':
        frame(s,'warm',2)
        for n in (128,256,512):
            frame(s,f'layers_{n}',n)
        pane.hide_render = True
        frame(s,'direct',256)
        pane.hide_render = False
        s.render.use_motion_blur = True
        frame(s,'moving',256)
        return
    if case=='plates':
        frame(s,'warm',2)
        for n in (128,256,512):
            frame(s,f'layers_{n}',n)
        pane.hide_render = True
        for n in (128,256,512):
            frame(s,f'direct_{n}',n)
        return
    if case=='plates_radius':
        frame(s,'warm',2)
        for radius in (.01,.005):
            c.light_tracing_radius = radius
            for n in (128,256,512):
                frame(s,f'r{round(radius*1000)}_{n}',n)
        s.render.use_motion_blur = True
        frame(s,'moving',256)
        return


if case in ('multi','multi_split'):
    multi()
elif case in ('motion','camera','pglass','pglass_extra','shutter_audit','ref16','glass_check',
              'proof_photon','proof_lt'):
    motion()
elif case in ('plates','plates_photon','plates_motion','plates_extra','plates_proof',
              'plates_check','plates_radius'):
    layers()
else:
    raise ValueError(case)
