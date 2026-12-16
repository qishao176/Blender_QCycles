# SPDX-License-Identifier: Apache-2.0
"""Single-frame LT gather / RIS, real Suzanne. Run with system Python from checkout."""
import ctypes as ct
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from benchmark import BASE, BUILD, memory_reader


def render_cases(out):
    import bpy
    import numpy as np
    from glass_render import fixture, render, check
    from cycles_lpe_path_segment import select, whole_event
    from cycles_lpe_state_limits import connect
    mode = os.environ['QCYCLES_LT_FG']
    cuda = Path('C:/Program Files/NVIDIA GPU Computing Toolkit/CUDA/v12.9')
    dlls = [os.add_dll_directory(str(cuda / p)) for p in ('bin', 'extras/CUPTI/lib64')]
    gpu = ct.CDLL(str(BASE / 'glass_activity/gpu_activity.dll'))
    check(gpu.gpu_open())
    s = fixture('pt', 'still', out)
    layer = bpy.context.view_layer
    c = s.cycles
    c.caustics_method = 'LIGHT_TRACING'
    c.use_gpu_guiding = c.use_auto_tile = False
    c.photon_cache_order = 'BEFORE'
    c.photon_caustics_radius = .02
    c.light_tracing_paths = 9216
    c.light_tracing_reflections = True
    c.time_limit = 0
    light, glass, ground = [s.objects[n] for n in ('Light', 'Cube', 'Plane')]
    mirror = next(o for o in s.objects if o.name.startswith('Bézier'))
    assert mirror.cycles.is_caustics_caster and glass.cycles.is_caustics_caster
    light.data.cycles.is_caustics_light = True
    ground.cycles.is_caustics_receiver = False
    layer.cycles.use_pass_caustics = True
    tree = bpy.data.node_groups.new('FG partition', 'LPENodeTree')
    layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    total = tree.nodes.new('LPENodeTotalLighting')
    recv = select(tree, ground, 'Total Light', select(tree, light, 'Total Light', match='DEFAULT'))
    for k, source in [('LT',total.outputs['Caustics']), ('Photon',total.outputs['Photon']),
                      ('Ground',whole_event(tree,recv,'CAUSTICS')),
                      ('Mirror',whole_event(tree, select(tree,mirror,'Glossy',recv),'CAUSTICS')),
                      ('CasterPath',select(tree, ground, 'Diffuse',
                          select(tree,glass,'Caustics',select(tree,light,'Total Light'),match='CASTER')))]:
        connect(tree,output,k,source)
    layer.update()
    assert not tree.state_error, tree.state_error
    jobs = json.loads((out/'jobs.json').read_text())
    try:
        for name, guide, seed, spp in [['warm', True, 41, 2]] + jobs:
            if (out.parent/'PAUSE').exists():
                raise RuntimeError("Paused")
            c.samples, c.seed, c.use_photon_guiding = spp, seed, guide
            ground.cycles.is_caustics_receiver = name == 'marked'
            c.light_tracing_reflections = name != 'direct'
            light.data.cycles.is_caustics_light = name != 'pt'
            layer.update()
            assert not tree.state_error, tree.state_error
            s.render.filepath = str(out/(name+'.exr'))
            print('BEGIN',name,mode,guide,seed,spp,c.photon_caustics_radius,flush=True)
            stats = (ct.c_uint64*6)()
            check(gpu.gpu_begin())
            start = time.time()
            t = time.perf_counter()
            bpy.ops.render.render(write_still=True)
            wall = time.perf_counter()-t
            check(gpu.gpu_end(stats))
            check(gpu.gpu_stages(os.fsencode(out/(name+'.tsv'))))
            a = render.read_passes(s.render.filepath)
            ca = a['Caustics']
            print('FG',name,round(wall,3),[round(float(a[k].sum()),5) for k in
                  ('Combined','Caustics','LPE_LT','LPE_Ground','LPE_Mirror','LPE_CasterPath')], flush=True)
            assert stats[0] and stats[4] == 0
            assert not a['LPE_Photon'].any()
            np.testing.assert_allclose(a['LPE_LT'],ca,atol=5e-5,rtol=3e-5)
            if name == 'pt':
                assert not ca.any()
            elif name != 'warm':
                assert ca.max() > 0
            row = dict(mode=mode,guide=guide,seed=seed,spp=spp,start=start,wall=wall,
                       gpu=stats[0]*1e-9,kernels=stats[2],dropped=stats[4])
            (out/(name+'.json')).write_text(json.dumps(row))
    finally:
        check(gpu.gpu_close())


def launch(mode, jobs, label):
    mem = memory_reader()
    folder = BASE / 'fg_plus' / label
    folder.mkdir(parents=True, exist_ok=False)
    (folder/'jobs.json').write_text(json.dumps(jobs))
    env = dict(os.environ, QCYCLES_LT_FG=mode)
    for key in ('cycles','cuda','optix','extensions'):
        name = 'BLENDER_USER_EXTENSIONS' if key == 'extensions' else key.upper()+'_CACHE_PATH'
        env[name] = str(BASE/'cache'/key)
    cmd = [BUILD/'bin/Release/blender.exe','-b','--factory-startup','--disable-autoexec',
           '-t','4','--debug-cycles','--log','cycles','--log-level','debug','--python-exit-code','1',
           BASE/'light_tracing/LightTracing_Suzanne.blend','--python',Path(__file__).resolve(),'--',folder]
    readings = [[time.time(),mem()]]
    print('START',label,flush=True)
    with (folder/'run.log').open('xb') as log:
        p = subprocess.Popen(cmd,env=env,stdout=log,stderr=subprocess.STDOUT)
        while p.poll() is None:
            readings.append([time.time(),mem()])
            time.sleep(.01)
    (folder/'memory.json').write_text(json.dumps(readings))
    log = (folder/'run.log').read_text(encoding='utf8',errors='replace')
    if p.returncode:
        raise RuntimeError(log[-1300:])
    assert 'RTX 5070' in log
    print(*[line for line in log.splitlines() if line.startswith('FG ')],sep='\n',flush=True)


if __name__ == '__main__':
    if '--' in sys.argv:
        render_cases(Path(sys.argv[-1]))
    elif '--wall' in sys.argv:
        # Measured budgets on the local RTX 5070, paired with the unguided 512 spp rows.
        for mode,n in (('gather',392), ('ris',408)):
            launch(mode, [[f'g1_{seed}_{n}',True,seed,n] for seed in (41,73,107)], 'wall_'+mode)
    else:
        for mode in ('gather','ris'):
            cases = [[f'g{int(g)}_{seed}_{n}',g,seed,n] for seed in (41,73,107)
                     for n in (128,256,512) for g in (False,True)]
            if mode == 'gather':
                cases = [['marked',True,41,128],['direct',True,41,128],['pt',True,41,128]] + cases
            launch(mode,cases,mode)
        launch('gather', [['ref',True,211,4096],['ref2',False,353,4096]],'ref')
