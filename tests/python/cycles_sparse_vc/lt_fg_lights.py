# SPDX-License-Identifier: Apache-2.0
"""Smoke tests for independent Light Tracing. Use a workspace Blender, --python-exit-code 1."""
from pathlib import Path
import os
import sys
from types import SimpleNamespace

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycles_photon_caustics import configure_scene
from cycles_sparse_vc.schedule import BASE, render

out = BASE / 'fg_plus' / 'lights'
if '--radius' in sys.argv:
    out = out / sys.argv[sys.argv.index('--radius')+1]
out.mkdir(exist_ok=True)
device = 'CPU' if '--cpu' in sys.argv else 'CUDA' if '--cuda' in sys.argv else 'OPTIX'
s, lamp, ground = configure_scene(SimpleNamespace(device=device,samples=24,resolution=64,
                                                 light_type='POINT',light_radius=0))
ground.cycles.is_caustics_receiver = False
s.camera.data.type = 'PERSP'
s.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
s.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
s.render.image_settings.color_depth = '32'
c = s.cycles
c.caustics_method = 'LIGHT_TRACING'
c.use_photon_cache = c.photon_caustics_separate_sampling = False
c.light_tracing_paths = 16384
c.light_tracing_reflections = c.use_gpu_guiding = c.use_auto_tile = False
c.use_photon_guiding = False
if '--spread' in sys.argv:
    assert c.photon_cache_order == 'SIMULTANEOUS' and c.light_tracing_preview_interval == 1
    assert c.caustics_volume_spread == 5
else:
    c.caustics_volume_spread = 1
    c.photon_cache_order = 'BEFORE'
layer = bpy.context.view_layer
layer.cycles.use_pass_caustics = True
tree = bpy.data.node_groups.new('LT Total', 'LPENodeTree')
layer.lpe_node_tree = tree
output = tree.nodes.new('LPENodeOutput')
output.path_items.clear()
total = tree.nodes.new('LPENodeTotalLighting')
render.connect(tree,output,'LT',total.outputs['Caustics'])
render.connect(tree,output,'Photon',total.outputs['Photon'])
light = s.objects['Caustic Light']


def case(name, positive=True):
    layer.update()
    assert not tree.state_error,tree.state_error
    s.render.filepath = str(out/(name+'.exr'))
    print('START',name,flush=True)
    bpy.ops.render.render(write_still=True)
    a = render.read_passes(s.render.filepath)
    print('LIGHT',name,*(round(float(a[k].sum()),5) for k in
          ('Combined','Caustics','LPE_LT','LPE_Photon')),flush=True)
    np.testing.assert_allclose(a['LPE_LT'],a['Caustics'],atol=1e-5,rtol=3e-5)
    if c.caustics_method == 'LIGHT_TRACING':
        assert not a['LPE_Photon'].any()
    assert (a['Caustics'].sum()>0) == positive
    return a


if '--replicas' in sys.argv:
    # Deliberately leave partial CUDA blocks in emission, projection and film
    # accumulation. Identical global round IDs must survive the 7+6 split.
    s.render.use_persistent_data = False
    s.render.resolution_x, s.render.resolution_y = 97, 91
    c.light_tracing_paths = 16387
    c.photon_caustics_separate_sampling = True
    c.photon_caustics_sampling_budget = 'INDEPENDENT'
    c.photon_caustics_samples = 13
    c.photon_cache_order = 'BEFORE'
    os.environ['CYCLES_PHOTON_TEST_DEVICES'] = '1'
    single = case('single_13')
    os.environ['CYCLES_PHOTON_TEST_DEVICES'] = '2'
    paired = case('split_13')
    for key in ('Caustics', 'LPE_LT', 'LPE_Photon'):
        print('REPLICA',device,key,float(np.abs(single[key]-paired[key]).max()),flush=True)
        np.testing.assert_allclose(single[key],paired[key],rtol=4e-5,atol=2e-6)
    # Adaptive proposals need not be equal across replicas. Check the LPE
    # partition and that both local guides start with an empty history.
    c.use_photon_guiding = True
    case('split_guided')
    print('LT_REPLICAS_OK',device,flush=True)
    sys.exit(0)


if '--fog' in sys.argv:
    if '--radius' in sys.argv:
        s.render.resolution_x = s.render.resolution_y = 160
        c.seed = 41
        c.volume_bounces = 4
        c.photon_caustics_count = c.light_tracing_paths
        c.photon_caustics_update_interval = 1
        c.use_photon_adaptive_radius = False
        c.light_tracing_radius = .0001
    photon_only = '--photon-check' in sys.argv
    if not photon_only and '--spread' not in sys.argv and '--boundary' not in sys.argv:
        clear = case('dry')
    bpy.ops.mesh.primitive_cube_add(size=5,location=(0,0,1))
    fog = bpy.context.object
    mat = bpy.data.materials.new('Bounded homogeneous mist')
    mat.use_nodes = True
    tree2 = mat.node_tree
    tree2.nodes.clear()
    scatter = tree2.nodes.new('ShaderNodeVolumeScatter')
    scatter.inputs['Density'].default_value = .08
    scatter.inputs['Color'].default_value = (1,1,1,1)
    tree2.links.new(scatter.outputs[0],tree2.nodes.new('ShaderNodeOutputMaterial').inputs['Volume'])
    fog.data.materials.append(mat)
    source = render.select(tree, light,'Total Light',match='DEFAULT')
    render.connect(tree,output,'Surface',render.whole_event(tree,render.select(tree,ground,'Total Light',source),'CAUSTICS'))
    render.connect(tree,output,'Volume',render.whole_event(tree,total.outputs['Caustics'],'VOLUME'))
    # A Volume socket adjacent to the lamp excludes the intervening glass.
    caster = render.select(tree,s.objects['Glass Caster'],'Caustics',source,match='CASTER')
    render.connect(tree,output,'Mist',render.select(tree,fog,'Volume',caster))
    if '--boundary' in sys.argv:
        # Moving an almost transparent volume boundary across the camera may
        # change transmittance slightly, but must not turn receivers into blockers.
        scatter.inputs['Density'].default_value = .00001
        outside = case('outside')['LPE_Surface']
        fog.scale = (4,4,4)
        inside = case('inside')['LPE_Surface']
        fog.hide_render = True
        dry = case('no_medium')['Caustics']
        ratios = [float(im.sum()/dry.sum()) for im in (outside,inside)]
        print('BOUNDARY',device,ratios,flush=True)
        np.testing.assert_allclose(ratios,1,atol=.002)
        sys.exit(0)
    if '--spread' in sys.argv:
        assert '--radius' in sys.argv
        from time import perf_counter
        def check(name):
            t = perf_counter()
            a = case(name)
            v = a['LPE_Volume'].mean(axis=2)
            print('SPREAD',name,'seconds',round(perf_counter()-t,3),'lit',int((v>0).sum()),
                  'sum',float(v.sum()),'peak',float(v.max()),'surface',a['LPE_Surface'].sum(),flush=True)
            assert v.sum() > 0
            # A ground event and a volume scatter can coexist on a photon path.
            # The pure projection fixture has no such camera-side bounces.
            if method == 'LIGHT_TRACING':
                np.testing.assert_allclose(a['Caustics'],a['LPE_Surface']+a['LPE_Volume'],atol=4e-5,rtol=5e-5)
            a['NoVolume'] = a['Caustics'] - a['LPE_Volume']
            return a
        def compare(a,b,keys=('Combined','Caustics','LPE_Volume','LPE_Surface')):
            for key in keys:
                np.testing.assert_allclose(a[key],b[key],atol=3e-5,rtol=1e-4,err_msg=key)
        c.photon_caustics_radius = .005
        method = 'PHOTON' if device == 'CPU' or '--photons' in sys.argv else 'LIGHT_TRACING'
        c.caustics_method = method
        c.photon_cache_order = 'BEFORE'
        if method == 'PHOTON':
            # A path with a surface lookup can also have a camera-side volume
            # event. Isolate the estimators geometrically before comparing them.
            fog.hide_render = True
            c.caustics_volume_spread = 1
            dry = case('dry_1')
            c.caustics_volume_spread = 5
            compare(dry,case('dry_5'))
            fog.hide_render = False
            ground.hide_render = True
            c.photon_caustics_radius = .02
        c.caustics_volume_spread = 1
        original = check('original')
        c.caustics_volume_spread = 5
        expanded = check('expanded')
        if method == 'LIGHT_TRACING':
            compare(original,expanded,('NoVolume','LPE_Surface'))
        assert np.count_nonzero(expanded['LPE_Volume']) > np.count_nonzero(original['LPE_Volume'])
        if method == 'PHOTON':
            c.caustics_volume_spread = 1
            c.photon_caustics_radius = .1
            equivalent = check('global_radius')
            compare(expanded,equivalent,('LPE_Volume',))
            c.photon_caustics_radius = .02
            c.caustics_volume_spread = 5
            c.use_photon_adaptive_radius = True
            check('adaptive')
        else:
            np.testing.assert_allclose(expanded['LPE_Volume'],expanded['LPE_Mist'],atol=2e-5,rtol=5e-5)
            c.photon_cache_order = 'SIMULTANEOUS'
            compare(expanded,check('simultaneous'))
            c.photon_cache_order = 'BEFORE'
            c.light_tracing_preview_interval = 97
            compare(expanded,check('shared_97'))
            c.photon_caustics_separate_sampling = True
            c.photon_caustics_sampling_budget = 'INDEPENDENT'
            c.photon_caustics_samples = 13
            c.light_tracing_preview_interval = 1
            a = check('independent_1')
            c.light_tracing_preview_interval = 97
            compare(a,check('independent_97'))
            c.use_auto_tile, c.tile_size = True, 64
            tiled = check('independent_97_tiled')
            compare(a,tiled,('Caustics','LPE_Volume','LPE_Surface'))
            # The ordinary PT volume sampler may change with tiling. Test its
            # delta independently with identical scene settings and LT disabled.
            lamp.cycles.is_caustics_light = False
            pt_tiled = case('pt_tiled',False)
            c.use_auto_tile = False
            pt = case('pt',False)
            lamp.cycles.is_caustics_light = True
            residual = (tiled['Combined']-a['Combined']) - (pt_tiled['Combined']-pt['Combined'])
            print('PT_TILE_DELTA',np.max(abs(pt_tiled['Combined']-pt['Combined'])),
                  'residual',np.max(abs(residual)),flush=True)
            np.testing.assert_allclose(residual,0,atol=4e-5)
            c.time_limit = .01
            compare(a,check('timed_97'),('LPE_Volume','Caustics'))
            c.time_limit = 0
            c.photon_caustics_samples, c.light_tracing_preview_interval = 24, 1
            s.render.filepath = str(out/'preview.exr')
            bpy.ops.wm.save_as_mainfile(filepath=str(out/'VolumeSpread.blend'),copy=True)
        print('SPREAD_OK',device,method,flush=True)
        sys.exit(0)
    if photon_only:
        assert '--radius' in sys.argv
        c.caustics_method = 'PHOTON'
        c.photon_caustics_radius = .005
        def check_volume(name):
            a = case(name)
            m = a['LPE_Volume'].mean(axis=2)
            print('VOLUME',name,'sum',float(m.sum()),'lit',int((m>0).sum()),
                  'peak',float(m.max()),'surface',float(a['LPE_Surface'].sum()),flush=True)
        c.use_photon_adaptive_radius = True
        for scale in (2,4):
            c.photon_adaptive_max_scale = scale
            check_volume('adaptive_%d'%scale)
        c.use_photon_adaptive_radius = False
        c.photon_caustics_radius = .02
        c.seed = 71
        c.samples = 512
        c.photon_caustics_count = 131072
        check_volume('photon_ref_002')
        print('PHOTON_CHECK_OK',flush=True)
        sys.exit(0)
    wet = case('fog')
    v = wet['LPE_Mist']
    trans = (wet['Caustics']-v).sum()/clear['Caustics'].sum()
    print('FOG',v.sum(),trans,wet['LPE_Volume'].sum(),wet['LPE_Surface'].sum(),
          (wet['Caustics']-wet['LPE_Surface']).sum(),flush=True)
    assert 0 < trans < 1 and v.sum() > 0
    np.testing.assert_allclose(v,wet['LPE_Volume'],atol=2e-5,rtol=5e-5)
    if '--radius' in sys.argv:
        def measure(name,a):
            m = a['LPE_Volume'].mean(axis=2)
            print('VOLUME',name,'sum',float(m.sum()),'lit',int((m>0).sum()),
                  'peak',float(m.max()),'surface',float(a['LPE_Surface'].sum()),flush=True)
        measure('lt',wet)
        c.light_tracing_radius = .08
        wide = case('lt_wide')
        measure('lt_wide',wide)
        print('LT_RADIUS_DELTA',float(np.abs(v-wide['LPE_Volume']).max()),flush=True)
        c.caustics_method = 'PHOTON'
        for r in (.005,.02,.08):
            c.photon_caustics_radius = r
            measure(r,case('photon_'+str(r)))
        if '--reference' in sys.argv:
            c.caustics_method = 'LIGHT_TRACING'
            c.photon_caustics_separate_sampling = True
            c.photon_caustics_sampling_budget = 'INDEPENDENT'
            c.photon_caustics_samples = 512
            c.light_tracing_paths = 131072
            c.seed = 71
            ref = case('lt_ref')['LPE_Volume'].mean(axis=2)
            low = v.mean(axis=2)
            # Measurement only. Normalized tent with radius in image pixels.
            def tent(im,r):
                for axis in (0,1):
                    pad = [(0,0),(0,0)]
                    pad[axis]=(r,r)
                    im = np.pad(im,pad,mode='symmetric')
                    weights = np.arange(-r,r+1)
                    weights = (r+1-np.abs(weights))/(r+1)**2
                    im = np.apply_along_axis(lambda row: np.convolve(row,weights,'valid'),axis,im)
                return im
            mask = tent(ref,1) > ref.max()*.01
            dark = tent(ref,2) < ref.max()*.0001
            print('REFERENCE',ref.sum(),mask.sum(),dark.sum(),flush=True)
            for radius in (0,1,2,4):
                img = tent(low,radius)
                print('TENT',radius,'energy',img.sum(),'holes',np.mean(img[mask]==0),
                      'rL2',np.linalg.norm(img-ref)/np.linalg.norm(ref),
                      'dark_fraction',img[dark].sum()/img.sum(),'peak',img.max(),flush=True)
            c.photon_caustics_samples = 64
            c.light_tracing_paths = 32768
            c.seed = 41
            s.camera.data.dof.use_dof = True
            s.camera.data.dof.focus_distance = 3
            s.camera.data.dof.aperture_fstop = .4
            measure('dof',case('fog_dof'))
else:
    for kind, size in [('POINT',0),('POINT',.1),('SPOT',0),('SPOT',.1),
                       ('AREA',.25),('SUN',0),('SUN',.05)]:
        if '--more' in sys.argv and kind in ('POINT','SPOT'):
            continue
        if lamp.type != kind:
            light.data = bpy.data.lights.new('LT '+kind,kind)
            lamp = light.data
        lamp.energy = 3 if kind=='SUN' else 250
        if kind=='SUN':
            lamp.angle = size
        elif kind=='AREA':
            lamp.size = size
        else:
            lamp.shadow_soft_size = size
        lamp.cycles.is_caustics_light = True
        case(kind+str(size))
        if kind=='AREA':
            lamp.shape = 'DISK'
            case('disk')
    light.hide_render = True
    width,height = 512,256
    v,u = np.mgrid[0:height,0:width]
    theta = np.pi*(1-(v+.5)/height)
    phi = np.pi-2*np.pi*(u+.5)/width
    direction = np.stack((np.sin(theta)*np.cos(phi),np.sin(theta)*np.sin(phi),np.cos(theta)),axis=2)
    sun = np.array([-.25,-.1,.96])
    bright = (direction@(sun/np.linalg.norm(sun)))>np.cos(.035)
    pixels = np.ones((height,width,4),dtype=np.float32)
    pixels[:,:,:3] = np.where(bright[:,:,None],1000.,.02)
    img = bpy.data.images.new('HDR test sun',width=width,height=height,float_buffer=True)
    img.pixels.foreach_set(pixels.ravel())
    img.pack()
    w = s.world
    w.cycles.is_caustics_light = w.cycles.visible_photon = True
    w.cycles.sample_map_resolution = 512
    tex = w.node_tree.nodes.new('ShaderNodeTexEnvironment')
    tex.image = img
    bg = w.node_tree.nodes['Background']
    bg.inputs['Strength'].default_value = 1
    w.node_tree.links.new(tex.outputs['Color'],bg.inputs['Color'])
    case('hdr')
    w.cycles.photon_sun_threshold = 1e9
    case('hdr_disabled',False)
print('LIGHTS_OK',flush=True)
