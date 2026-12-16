# SPDX-License-Identifier: Apache-2.0
"""Full-frame caustic scheduling. Run with the workspace Blender, -- before or -- after."""
import bpy
import json
import os
from pathlib import Path
import sys
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from glass_render import BASE, render

tag = sys.argv[sys.argv.index('--') + 1]
root = BASE/'fg_plus'/'pixel'
out = root/'tiles'/tag
out.mkdir(parents=True, exist_ok=True)
stats = {}


def suzanne():
    bpy.ops.wm.open_mainfile(filepath=str(root/'paths'/'Suzanne.blend'), load_ui=False)
    scene = bpy.context.scene
    render.set_device(scene, 'OPTIX')
    c = scene.cycles
    assert c.caustics_method == 'LIGHT_TRACING' and c.light_tracing_reflections
    assert c.use_photon_guiding and not c.use_denoising
    print('SUZANNE_SAVED_RADIUS', c.light_tracing_radius, flush=True)
    c.property_unset('light_tracing_radius')
    scene.render.resolution_x, scene.render.resolution_y = 512, 288
    scene.render.resolution_percentage = 100
    c.samples, c.seed = 32, 41
    c.photon_caustics_separate_sampling = True
    c.photon_caustics_sampling_budget = 'INDEPENDENT'
    c.photon_caustics_samples, c.light_tracing_paths = 128, 65536
    c.photon_cache_order, c.tile_size = 'BEFORE', 128
    for tiled in (False, True):
        c.use_auto_tile = tiled
        name = 'Suzanne_tiles' if tiled else 'Suzanne_full'
        scene.render.filepath = str(out/(name+'.exr'))
        if tiled:
            bpy.ops.wm.save_as_mainfile(filepath=str(out/'Suzanne.blend'), copy=True, relative_remap=False)
        assert 'FINISHED' in bpy.ops.render.render(write_still=True)
        a = render.read_passes(scene.render.filepath)
        keys = ('Combined', 'Caustics', 'LPE_LT', 'LPE_Direct', 'LPE_Indirect', 'LPE_Mirror', 'LPE_TransmitOnly')
        stats[name] = {k:float(a[k].sum(dtype=np.float64)) for k in keys}
        print('SUZANNE',name,stats[name],flush=True)
        assert all(value>0 for value in stats[name].values())
        np.testing.assert_allclose(a['Caustics'], a['LPE_LT'], atol=2e-5, rtol=5e-5)
        residual = np.linalg.norm(a['LPE_Direct']+a['LPE_Indirect']-a['Caustics'])/np.linalg.norm(a['Caustics'])
        print('PARTITION',float(residual),flush=True)
        assert residual < 1e-5
        if not tiled:
            reference = a
        else:
            stats['max_abs'] = {k:float(np.max(np.abs(reference[k]-a[k]))) for k in keys}
            print('SUZANNE_DIFF',stats['max_abs'],flush=True)
            for k in keys:
                np.testing.assert_allclose(a[k],reference[k],atol=2e-5,rtol=2e-4,err_msg=k)
    (out/'stats.json').write_text(json.dumps(stats,indent=2))


if '--suzanne' in sys.argv:
    suzanne()
    print('TILES_OK',tag,flush=True)
    sys.exit(0)

large = '--large' in sys.argv
for case in (('photon', 'mirror') if large else ('photon', 'mirror', 'direct', 'glass')):
    bpy.ops.wm.open_mainfile(filepath=str(root/'after'/(case+'.blend')), load_ui=False)
    s = bpy.context.scene
    render.set_device(s, 'OPTIX')
    c = s.cycles
    c.samples = 8
    c.photon_caustics_samples = 5
    c.photon_caustics_update_interval = 1
    print('SAVED_RADIUS', case, c.is_property_set('light_tracing_radius'), c.light_tracing_radius, flush=True)
    c.property_unset('light_tracing_radius')
    c.tile_size = 32
    if large:
        s.render.resolution_x, s.render.resolution_y = 1537, 1025
        s.render.resolution_percentage = 100
        c.tile_size = 512
        c.samples = 4
        c.photon_caustics_samples = 3
    print('RADIUS', c.light_tracing_radius, c.photon_caustics_radius, flush=True)
    if tag != 'before':
        assert abs(c.light_tracing_radius-.0001)<1e-9
        c.use_auto_tile = False
        c.photon_cache_order = 'SIMULTANEOUS'
        c.use_auto_tile = True
        assert c.photon_cache_order == 'BEFORE'
        c.use_auto_tile = False
        assert c.photon_cache_order == 'SIMULTANEOUS'
    def shot(label, tiled, separate, cache, order='BEFORE', independent=False):
        c.use_auto_tile = tiled
        c.photon_caustics_separate_sampling = separate
        c.photon_caustics_sampling_budget = 'INDEPENDENT' if independent else 'SHARED'
        c.use_photon_cache = cache
        c.photon_cache_order = order
        name = case + '_' + label
        path = out/(name+'.exr')
        s.render.filepath = str(path)
        if tag != 'before' and label == 'tile_independent':
            bpy.ops.wm.save_as_mainfile(filepath=str(out/(case+'.blend')),copy=True,relative_remap=False)
        preview = label == 'tile_independent' and not large
        if preview:
            prefix = 'CYCLES_' + ('PHOTON' if case == 'photon' else 'LT') + '_TEST_PREVIEW_'
            os.environ[prefix+'PASS'] = 'Caustics'
            os.environ[prefix+'FILE'] = str(out/(case+'.preview'))
        print('TILE_BEGIN', name, flush=True)
        assert 'FINISHED' in bpy.ops.render.render(write_still=True)
        if preview:
            del os.environ[prefix+'PASS'], os.environ[prefix+'FILE']
        print('TILE_END', name, flush=True)
        a = render.read_passes(path)
        a = {k:v for k,v in a.items() if k in ('Caustics','Combined','LPE_R','LPE_T','LPE_All')}
        assert np.isfinite(a['Combined']).all() and a['Caustics'].sum()>0
        if preview:
            frame = np.fromfile(out/(case+'.preview'), np.float32).reshape(96, 96, -1)[::-1, :, :3]
            np.testing.assert_allclose(frame,a['Caustics'],rtol=2e-4,atol=1e-5)
            print('PREVIEW',case,float(np.max(np.abs(frame-a['Caustics']))),flush=True)
        np.testing.assert_allclose(a['LPE_R']+a['LPE_T'],a['Caustics'],rtol=1e-4,atol=5e-6)
        stats[name] = {k:float(v.sum()) for k,v in a.items()}
        (out/'stats.json').write_text(json.dumps(stats,indent=2))
        return a

    def check(label, a, b):
        print('DIFF', case, label, {k:float(np.max(np.abs(a[k]-b[k]))) for k in a},flush=True)
        for k in a:
            np.testing.assert_allclose(a[k],b[k],rtol=2e-4,atol=1e-5,err_msg=case+' '+label+' '+k)

    if large:
        ref = shot('full',False,True,True)
        check('shared',ref,shot('shared',True,False,False))
        del ref
        ind = shot('independent',False,True,True,independent=True)
        check('independent',ind,shot('tile_independent',True,True,False,independent=True))
        del ind
        continue
    full = shot('full',False,True,True)
    tile = shot('tile',True,True,True)
    shared = shot('shared',True,False,True)
    legacy = shot('legacy',True,True,False)
    if tag == 'before':
        if case == 'mirror':
            break
        continue
    for label, v in [('tile',tile),('shared',shared),('legacy',legacy)]:
        check(label,full,v)
    check('alternate',full,shot('alternate',False,False,True))
    ind = shot('independent',False,True,True,independent=True)
    check('independent',ind,shot('tile_independent',True,True,True,independent=True))
    check('after',ind,shot('after',True,True,True,'AFTER',True))
    check('simultaneous',ind,shot('simultaneous',False,True,True,'SIMULTANEOUS',True))
    assert not np.array_equal(ind['Caustics'],full['Caustics'])
    if case == 'mirror':
        c.photon_caustics_samples = 13
        extra = shot('extra',False,True,True,independent=True)
        check('extra',extra,shot('tile_extra',True,True,True,independent=True))
        check('extra_alternating',extra,shot('alt_extra',False,True,True,'SIMULTANEOUS',True))
        check('extra_after',extra,shot('after_extra',False,True,True,'AFTER',True))
        c.photon_caustics_samples = 1
        one = shot('one',True,True,True,independent=True)
        check('one_alternating',one,shot('alt_one',False,True,True,'SIMULTANEOUS',True))
print('TILES_OK',tag,flush=True)
