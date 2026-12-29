# SPDX-License-Identifier: GPL-3.0-or-later
"""BDF1, one layer of independent tetrahedra against fixed affine tetrahedra."""
import numpy as np
import tempfile
from uipc import Engine, World, Scene, builtin, view, Logger, Timer
from uipc.constitution import StableNeoHookean, AffineBodyConstitution, ElasticModuli
from uipc.core import FiniteElementStateAccessorFeature
from uipc.geometry import tetmesh, label_surface, label_triangle_orient, flip_inward_triangles

Timer.disable_all()
Logger.set_level(Logger.Level.Error)

def tetrahedra(vertices):
    points = np.require(vertices, dtype=np.float64, requirements=['C'])
    if len(points)%4 or not 4 <= len(points) <= 4096:
        raise ValueError('Expected one group of four vertices per tetrahedron')
    cells = np.arange(len(points),dtype=np.int32).reshape(-1,4)
    det = np.linalg.det(points[cells[:,1:]] - points[cells[:,:1]])
    if not np.isfinite(det).all() or np.min(np.abs(det)) < 1.e-10:
        raise ValueError('Degenerate tetrahedron')
    cells[det<0] = cells[det<0][:,[1,0,2,3]]
    m=tetmesh(points,cells)
    label_surface(m)
    label_triangle_orient(m)
    return flip_inward_triangles(m)

def solve(rest, pos, vel, solid, dt, stiffness, stages=1):
    if not (0 < dt <= .05 and 1000 <= stiffness <= 1.e8):
        raise ValueError('Expected positive dt up to 50 ms and 1 kPa to 100 MPa')
    with tempfile.TemporaryDirectory(prefix='qxUIPC-') as workspace:
        engine = Engine('cuda',workspace)
        world = World(engine)
        cfg = Scene.default_config()
        cfg['gravity'] = [[0.],[0.],[-9.81]]
        cfg['dt'] = float(dt)
        cfg['integrator']['type'] = 'bdf1'
        cfg['contact']['d_hat'] = .01
        cfg['contact']['d_hat_relative'] = 0.
        cfg['newton']['semi_implicit']['enable'] = 0
        cfg['newton']['velocity_tol'] = 1e-7
        scene = Scene(cfg)
        scene.contact_tabular().default_model(0.,1.e8)
        material = scene.contact_tabular().default_element()
        a = tetrahedra(rest)
        StableNeoHookean().apply_to(a,ElasticModuli.youngs_poisson(float(stiffness),.39),mass_density=1000.)
        material.apply_to(a)
        scene.objects().create('FEM').geometries().create(a)
        if len(solid):
            b=tetrahedra(solid)
            AffineBodyConstitution().apply_to(b,1.e8)
            material.apply_to(b)
            view(b.instances().find(builtin.is_fixed))[:] = 1
            scene.objects().create('ABD').geometries().create(b)
        world.init(scene)
        if not world.is_valid():raise RuntimeError('CUDA initialization rejected')
        feat=world.features().find(FiniteElementStateAccessorFeature)
        state=feat.create_geometry()
        p=state.vertices().create(builtin.position,np.zeros(3))
        v=state.vertices().create(builtin.velocity,np.zeros(3))
        view(p).reshape(-1,3)[:] = pos
        view(v).reshape(-1,3)[:] = vel
        feat.copy_from(state)
        for _ in range(stages):
            world.advance()
            world.retrieve()
            if not world.is_valid() or not engine.frame_stats()['converged']:
                raise RuntimeError('CUDA step failed to converge')
        feat.copy_to(state)
        return view(p).reshape(-1,3).copy(),view(v).reshape(-1,3).copy()

if __name__=='__main__':
    rest=np.array([[-.11,-.10,.045],[.12,-.10,.045],[0.,.12,.045],[0.,0.,.28]])
    solid=np.array([[-.62,-.5,0.],[.62,-.5,0.],[0.,.68,0.],[0.,0.,-.31]])
    p,v=rest.copy(),np.zeros_like(rest)
    for i in range(10):
        p,v=solve(rest,p,v,solid,.02,40000)
        print(i+1,p[:,2],v[:,2],flush=True)
    pp,vv=solve(rest,rest,np.zeros_like(rest),solid,.02,40000,10)
    print('MATCH',abs(p-pp).max(),abs(v-vv).max())
    print('NO COLLISION',solve(rest,rest,np.zeros_like(rest),[],.02,40000,10)[0][:,2])
