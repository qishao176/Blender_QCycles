# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Background only. Run blender -b -t 6 --factory-startup --python-exit-code 1
-P tests/python/cycles_dispersion_photon_reconstruction.py -- --output-dir OUT
--suite matrix --device CUDA. See doc/qcycles_dispersion_aware_photon_reconstruction.md.
"""

import argparse
import json
from pathlib import Path
import sys
import time

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cycles_gaussian_surface_density as g

CASES = dict(clear='A', prism='F', diamond='A', tandem='F', mirror='B',
             rough='C', groups='D', sequence='E', overlap='F', sparse='F',
             moving='I', legacy='J', empty='H')
METHODS = dict(gaussian=g.METHOD, disk='FIXED', ellipse='DIFFERENTIAL')


def dielectric(obj, ior=1.5, abbe=12):
    mat = bpy.data.materials.new('Dispersive dielectric')
    mat.cycles.caustics_refractive = True
    bsdf = mat.node_tree.nodes['Principled BSDF']
    for name, v in (('Base Color', (1, 1, 1, 1)), ('Transmission Weight', 1), ('Roughness', 0),
                    ('IOR', ior), ('Transmission Dispersion Scale', 1),
                    ('Transmission Dispersion Abbe Number', abbe)):
        bsdf.inputs[name].default_value = v
    obj.data.materials[0] = mat
    return bsdf


def make_scene(a, case, method):
    code = 'F' if case == 'thin' else CASES[case]
    pt = method == 'pt'
    a.matched = False
    scene, receiver, lights, chain = g.fixture(a, code, 'PT' if pt else g.METHOD,
                                               with_lpe=False, diagnostics=False)
    c = scene.cycles
    if not pt:
        footprint, _, mode = method.partition('_')
        c.photon_caustics_footprint = METHODS[footprint]
        assert mode in ('', 'rgb', 'hue', 'cache', 'min', 'max', 'optix', 'oidn')
        if mode in ('min', 'max'):
            c.photon_denoising_strength = 1 if mode == 'min' else 8
        if mode == 'cache':
            c.photon_caustics_separate_sampling = c.use_photon_cache = True
            c.photon_cache_order = 'BEFORE'
        c.photon_denoising_method = dict(hue='PRESERVE_HUE', optix='OPTIX',
                                         oidn='OPENIMAGEDENOISE').get(mode, 'RGB')
        c.use_photon_denoising = c.use_photon_pass_denoising = mode in ('rgb', 'hue', 'min', 'max', 'optix', 'oidn')
    if code not in 'FJA' or case == 'diamond':
        dielectric(chain[0], 2.42 if case == 'diamond' else 1.5, 20 if case == 'diamond' else 12)
    if case == 'thin':
        # A narrow, slightly tilted dispersion strip with a gentle chromatic gradient.
        for vertex in chain[0].data.vertices:
            vertex.co.x *= .28
            if vertex.co.z < 2.1:
                vertex.co.z = 2 + (vertex.co.z - 2) * .28
        chain[0].data.update()
        chain[0].rotation_euler.z = .17
        scene.camera.location.x = -.77
        scene.camera.location.y = -.13
        scene.camera.data.ortho_scale = 1.20
        lights[0].data.angle = .006
        mat = chain[0].data.materials[0]
        mat.node_tree.nodes['Principled BSDF'].inputs['Transmission Dispersion Abbe Number'].default_value = 28
        c.gaussian_surface_support = .015
    if case == 'tandem':
        prism = chain[0].copy()
        prism.data = chain[0].data.copy()
        prism.name = 'Second wedge'
        prism.location = (-.18, 0, -.43)
        prism.scale.x = 2.4
        scene.collection.objects.link(prism)
        chain.append(prism)
        scene.camera.location.x = -1.12
    if case == 'overlap':
        # Same light, object, shader, event order and depth. Two independent
        # microfacet closures at each interface yield overlapping optical paths.
        tree = chain[0].data.materials[0].node_tree
        x = tree.nodes['Principled BSDF']
        y = tree.nodes.new('ShaderNodeBsdfPrincipled')
        for key in ('Base Color', 'Transmission Weight', 'Roughness',
                    'Transmission Dispersion Scale', 'Transmission Dispersion Abbe Number'):
            y.inputs[key].default_value = x.inputs[key].default_value
        y.inputs['IOR'].default_value = 1.514
        mix = tree.nodes.new('ShaderNodeMixShader')
        mix.inputs[0].default_value = .5
        tree.links.new(x.outputs[0], mix.inputs[1])
        tree.links.new(y.outputs[0], mix.inputs[2])
        tree.links.new(mix.outputs[0], tree.nodes['Material Output'].inputs[0])
    if case == 'groups':
        lights[0].data.color = (1, .95, .85)
        lights[1].data.color = (.8, .9, 1)
    if case == 'sparse':
        c.photon_caustics_count = 1024
        c.gaussian_surface_support = c.photon_caustics_radius = .014
    if not pt:
        # The fixture already created the light groups, add the LPE graph only.
        layer = bpy.context.view_layer
        for light in lights:
            light.lightgroup = ''
        for group in list(layer.lightgroups):
            layer.lightgroups.remove(group)
        g.attach_outputs(lights, chain, True)
    g.match_transport('E' if case == 'tandem' else code, lights, photon=not pt)
    bpy.context.view_layer.update()
    return scene, lights, chain


def summary(data):
    return dict(rgb=np.sum(data, axis=(0, 1), dtype=np.float64).tolist(),
                integral=float(np.sum(data, dtype=np.float64)), peak=float(data.max()),
                empty=float(np.mean(np.max(np.abs(data), axis=-1) <= 1.e-8)))


def render(a, scene, case, name, save=False):
    folder = a.output_dir / case
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (name + '.exr')
    scene.render.filepath = str(path)
    if save:
        bpy.ops.wm.save_as_mainfile(filepath=str(path.with_suffix('.blend')), copy=True)
    print('GSD_BEGIN', case, name, flush=True)
    start, cpu = time.perf_counter(), time.process_time()
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    seconds, cpu = time.perf_counter() - start, time.process_time() - cpu
    print('GSD_END', case, name, seconds, flush=True)
    p = g.read_passes(path)
    c = scene.cycles
    report = dict(case=case, name=name, file=str(path), seconds=seconds, cpu_seconds=cpu,
                  device=a.device, build=bpy.app.build_time.decode(), samples=c.samples, seed=c.seed,
                  resolution=scene.render.resolution_x, photons=c.photon_caustics_count,
                  method=c.photon_caustics_footprint if c.caustics_method == 'PHOTON' else 'PT',
                  photon_filter=getattr(c, 'use_photon_denoising', False),
                  filter_passes=getattr(c, 'use_photon_pass_denoising', False),
                  filter_method=getattr(c, 'photon_denoising_method', None),
                  photon_samples=c.photon_caustics_samples if c.photon_caustics_sampling_budget == 'INDEPENDENT' else c.samples,
                  filter_strength=getattr(c, 'photon_denoising_strength', None),
                  native_filter=c.use_denoising, tiled=c.use_auto_tile,
                  order=c.photon_cache_order, frame=scene.frame_current,
                  passes={k: summary(v) if v.ndim == 3 else dict(
                      mean=float(v.mean()), maximum=float(v.max()),
                      percentiles=np.percentile(v, [5, 50, 95, 99]).tolist()) for k, v in p.items()})
    report['matched'] = summary(g.matched_radiance(p))
    assert all(np.isfinite(v).all() for v in p.values())
    if report['photon_filter']:
        assert 'Noisy Image' in p
    if 'LPE_Key' in p:
        report['groups_max'] = g.max_error(p['lg_Key_Photon'] + p.get('lg_Fill_Photon', 0), p['Caustics'])
        report['lpe_max'] = g.max_error(p['LPE_Key'] + p.get('LPE_Fill', 0), p['Caustics'])
        report['total_max'] = g.max_error(p['LPE_KeyTotal'] + p.get('LPE_FillTotal', 0), p['Combined'])
    path.with_suffix('.json').write_text(json.dumps(report, indent=2), encoding='utf8')
    print('RECON', case, name, report['matched']['integral'], report['filter_method'], flush=True)
    return p


def matrix(a):
    for case in a.cases.split(','):
        for m in a.methods.split(','):
            scene, _, _ = make_scene(a, case, m)
            render(a, scene, case, m, m == 'gaussian_rgb')


def plain(a):
    """Only Combined and Noisy Image. No extra photon outputs required."""
    scene, lights, _ = make_scene(a, 'prism', 'gaussian_cache')
    layer = bpy.context.view_layer
    layer.lpe_node_tree = None
    for light in lights:
        light.lightgroup = ''
    for group in list(layer.lightgroups):
        layer.lightgroups.remove(group)
    layer.cycles.use_pass_caustics = False
    layer.use_pass_diffuse_direct = layer.use_pass_diffuse_indirect = layer.use_pass_diffuse_color = False
    layer.use_pass_glossy_direct = layer.use_pass_glossy_indirect = layer.use_pass_glossy_color = False
    c = scene.cycles
    c.denoiser = 'OPENIMAGEDENOISE'
    c.denoising_use_gpu = False
    a.output_dir.mkdir(parents=True, exist_ok=True)
    results = {}
    for label, photons, oidn in [('raw', False, False), ('filtered', True, False), ('both', True, True)]:
        c.use_denoising = oidn
        c.use_photon_denoising = photons
        layer.update_render_passes()
        layer.update()
        path = a.output_dir / (label + '.exr')
        scene.render.filepath = str(path)
        print('GSD_BEGIN plain', label, flush=True)
        assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
        print('GSD_END plain', label, flush=True)
        p = g.read_passes(path)
        assert 'Caustics' not in p and not any(k.startswith(('lg_', 'LPE_')) for k in p)
        if photons:
            np.testing.assert_allclose(p['Noisy Image'], raw, atol=1.e-4)
            assert g.max_error(p['Combined'], raw) > 1.e-5
        else:
            raw = p['Combined']
        results[label] = dict(passes=list(p), change=g.max_error(p['Combined'], raw))
    (a.output_dir / 'plain.json').write_text(json.dumps(results, indent=2), encoding='utf8')


def strength(a):
    assert a.filter in ('optix', 'rgb')
    scene, _, _ = make_scene(a, 'groups', 'gaussian_' + a.filter)
    c = scene.cycles
    assert c.photon_denoising_strength == 5
    shots = {}
    for level in (1, 2, 3, 4, 5, 6, 7, 8, 1):
        c.photon_denoising_strength = level
        label = 'restored' if level in shots else str(level)
        p = render(a, scene, 'strength', label)
        if shots:
            np.testing.assert_allclose(p['Noisy Image'], shots[1]['Noisy Image'], atol=1.e-4)
            if a.filter == 'rgb':
                np.testing.assert_allclose(p['Caustics'].sum((0, 1), dtype=np.float64),
                                           shots[1]['Caustics'].sum((0, 1), dtype=np.float64), rtol=1.e-5)
            else:
                # With scene denoising off the combined correction equals the photon correction.
                delta = np.abs(p['Combined'] - p['Noisy Image']).sum(dtype=np.float64)
                if label != 'restored':
                    assert delta > previous, (level, delta, previous)
        previous = np.abs(p['Combined'] - p['Noisy Image']).sum(dtype=np.float64)
        np.testing.assert_allclose(p['Caustics'], p['LPE_Key'] + p['LPE_Fill'], atol=1.e-4)
        np.testing.assert_allclose(p['Caustics'], p['lg_Key_Photon'] + p['lg_Fill_Photon'], atol=1.e-4)
        if label == 'restored':
            np.testing.assert_allclose(p['Caustics'], shots[1]['Caustics'], atol=1.e-4)
        else:
            shots[level] = p
    assert all(g.max_error(shots[i]['Caustics'], shots[i + 1]['Caustics']) > 1.e-5 for i in range(1, 8))


def independent_denoisers(a):
    scene, _, _ = make_scene(a, 'groups', 'gaussian_cache')
    c = scene.cycles
    c.use_denoising = False
    c.use_photon_denoising = False
    raw = render(a, scene, 'denoisers', 'raw')
    assert raw['Caustics'].sum() > 0
    c.use_photon_denoising = True
    results = {}
    for method in ('OPTIX', 'OPENIMAGEDENOISE'):
        c.photon_denoising_method = method
        c.use_photon_pass_denoising = True
        p = render(a, scene, 'denoisers', method)
        def error(x, y):
            return float(np.abs(x-y).sum(dtype=np.float64) / max(1e-8, np.abs(y).sum(dtype=np.float64)))
        photon = p['Caustics']
        checks = dict(noisy=error(p['Noisy Image'], raw['Combined']),
                      groups=error(p['lg_Key_Photon'] + p['lg_Fill_Photon'], photon),
                      lpe=error(p['LPE_Key'] + p['LPE_Fill'], photon),
                      combined=error(p['Combined'] - photon, raw['Combined'] - raw['Caustics']),
                      total=error(p['LPE_KeyTotal'] + p['LPE_FillTotal'], p['Combined']))
        change = error(photon, raw['Caustics'])
        results[method] = dict(errors=checks, relative_change=change,
                               energy=float(photon.sum(dtype=np.float64)))
        print('DENOISER CHECK', method, results[method], flush=True)
        assert photon.sum() > 0 and change > .001 and max(checks.values()) < 1e-4, results
        c.use_photon_pass_denoising = False
        keep = render(a, scene, 'denoisers', method + '_raw_passes')
        for key in ('Caustics', 'LPE_Key', 'LPE_Fill', 'lg_Key_Photon', 'lg_Fill_Photon'):
            assert error(keep[key], raw[key]) < 1e-4, key
        assert error(keep['Combined'], p['Combined']) < 1e-4
    (a.output_dir/'denoisers.json').write_text(json.dumps(results, indent=2), encoding='utf8')


def photon_presets(a):
    scene, _, _ = make_scene(a, 'prism', 'gaussian_cache')
    c = scene.cycles
    for name in ('Fast', 'High_Precision', 'Fog'):
        path = next(Path(d)/(name+'.py') for d in bpy.utils.preset_paths('cycles/photon')
                    if bpy.utils.is_path_builtin(d) and (Path(d)/(name+'.py')).exists())
        assert bpy.ops.script.execute_preset(filepath=str(path), menu_idname='CYCLES_PT_photon_presets') == {'FINISHED'}
        assert c.photon_caustics_samples == 512 and c.photon_caustics_sampling_budget == 'INDEPENDENT'
        assert c.use_photon_denoising and c.photon_denoising_method == 'OPTIX'
        p = render(a, scene, 'presets', name)
        assert p['Caustics'].sum() > 0
        np.testing.assert_allclose(p['LPE_Key'], p['Caustics'], atol=1e-4)
        np.testing.assert_allclose(p['lg_Key_Photon'], p['Caustics'], atol=1e-4)
        assert np.abs(p['Noisy Image'] - p['Combined']).sum() > 1e-4


def switches(a):
    c = bpy.context.scene.cycles
    assert c.photon_caustics_footprint == 'DIFFERENTIAL'
    assert not c.use_photon_denoising and not c.use_photon_pass_denoising
    assert c.photon_denoising_method == 'OPTIX' and c.photon_denoising_strength == 5
    scene, lights, _ = make_scene(a, 'clear', 'gaussian')
    c = scene.cycles
    baseline = render(a, scene, 'switches', 'off')
    c.use_photon_pass_denoising = True
    c.photon_denoising_method = 'PRESERVE_HUE'
    c.photon_denoising_strength = 8
    off = render(a, scene, 'switches', 'inactive_channel')
    assert set(baseline) == set(off)
    for name in baseline:
        np.testing.assert_allclose(baseline[name], off[name], atol=1e-4)
    lights[0].data.cycles.is_caustics_light = False
    c.use_photon_denoising = True
    empty = render(a, scene, 'switches', 'inactive_light')
    assert not empty['Caustics'].any()
    np.testing.assert_allclose(empty['Combined'], empty['Noisy Image'], atol=1e-4)

    # Exercise the actual order selected by the new panel, including an authored
    # Simultaneous choice that becomes temporarily unavailable during filtering.
    scene, _, _ = make_scene(a, 'groups', 'gaussian_cache')
    c = scene.cycles
    for order in ('BEFORE', 'AFTER', 'SIMULTANEOUS'):
        c.photon_cache_order = order
        assert c.photon_cache_order == order
        current = render(a, scene, 'switches', order.lower())
        if order == 'BEFORE':
            reference = current
        else:
            for name in ('Caustics', 'LPE_Key', 'LPE_Fill', 'Combined'):
                np.testing.assert_allclose(current[name], reference[name], atol=1e-4)
    c.use_photon_denoising = True
    assert c.photon_cache_order == 'BEFORE'
    denoised = render(a, scene, 'switches', 'forced_before')
    np.testing.assert_allclose(denoised['Noisy Image'], reference['Combined'], atol=1e-4)
    c.use_photon_denoising = False
    assert c.photon_cache_order == 'SIMULTANEOUS'
    restored = render(a, scene, 'switches', 'restored')
    np.testing.assert_allclose(restored['Combined'], current['Combined'], atol=1e-4)


def filters(a):
    scene, _, _ = make_scene(a, 'groups', 'gaussian')
    c = scene.cycles
    c.photon_caustics_separate_sampling = c.use_photon_cache = True
    c.denoiser = 'OPENIMAGEDENOISE'
    c.denoising_use_gpu = False
    c.photon_cache_order = 'BEFORE'
    c.tile_size = 16
    for name, native, filt, passes, tile, order in [
            ('raw', False, False, False, False, 'BEFORE'),
            ('only', False, True, False, False, 'BEFORE'),
            ('channels', False, True, True, False, 'BEFORE'),
            ('oidn', True, True, False, False, 'BEFORE'),
            ('both', True, True, True, False, 'BEFORE'),
            ('after', True, True, True, False, 'AFTER'),
            ('tiled', True, True, True, True, 'BEFORE'),
            ('tiled_after', True, True, True, True, 'AFTER'),
            ('simultaneous', True, True, True, False, 'SIMULTANEOUS')]:
        c.use_auto_tile = tile
        c.use_denoising = native
        c.use_photon_denoising = filt
        c.use_photon_pass_denoising = passes
        if order == 'SIMULTANEOUS':
            c.use_photon_denoising = False
            c.photon_cache_order = order
            c.use_photon_denoising = True
        else:
            c.photon_cache_order = order
        if name == 'simultaneous':
            c.photon_caustics_separate_sampling = c.use_photon_cache = False
        bpy.context.view_layer.update()
        render(a, scene, 'filter', name)


def rebuild(a):
    scene, lights, chain = make_scene(a, 'moving', 'gaussian_rgb')
    c = scene.cycles
    key = lights[0]
    obj = chain[0]
    bsdf = obj.data.materials[0].node_tree.nodes['Principled BSDF']
    render(a, scene, 'rebuild', 'base')
    for name, target, keyname, value in (
            ('ior', bsdf.inputs['IOR'], 'default_value', 1.75),
            ('abbe', bsdf.inputs['Transmission Dispersion Abbe Number'], 'default_value', 6),
            ('roughness', bsdf.inputs['Roughness'], 'default_value', .08),
            ('lamp', key.data, 'energy', key.data.energy * .5),
            ('camera', scene.camera.location, 'x', .21),
            ('glass', obj.location, 'x', .25),
            ('receiver', scene.objects['Caustic Receiver'].location, 'z', -.15),
            ('frame', scene, 'frame_current', 2)):
        prev = getattr(target, keyname)
        setattr(target, keyname, value)
        render(a, scene, 'rebuild', name)
        setattr(target, keyname, prev)
    c.use_photon_denoising = False
    render(a, scene, 'rebuild', 'old')
    c.use_photon_denoising = True
    render(a, scene, 'rebuild', 'restored')
    obj.location.x = -.25
    obj.keyframe_insert(data_path="location", frame=1)
    obj.location.x = .25
    obj.keyframe_insert(data_path="location", frame=3)
    scene.frame_set(2)
    scene.render.use_motion_blur = True
    scene.render.motion_blur_shutter = 1.0
    render(a, scene, 'rebuild', 'shutter')
    scene.render.use_motion_blur = False
    render(a, scene, 'rebuild', 'still')
    scene.render.use_motion_blur = True
    render(a, scene, 'rebuild', 'shutter_repeat')


def motion(a):
    """Compare frame differences to the same moving optics rendered with native PT."""
    sequence = {}
    for method in ('pt', 'gaussian', 'gaussian_rgb'):
        scene, _, chain = make_scene(a, 'moving', method)
        c = scene.cycles
        c.use_animated_seed = True
        if method == 'pt':
            c.samples, c.seed = 65536, 39
        frames = []
        scene.frame_end = 8
        for frame in range(1, 9):
            scene.frame_set(frame)
            chain[0].location.x = .03 * (frame - 4.5)
            scene.camera.location.x = -.01 * (frame - 4.5)
            for ob in (chain[0], scene.camera):
                ob.keyframe_insert(data_path="location", frame=frame)
        for frame in range(1, 9):
            scene.frame_set(frame)
            p = render(a, scene, method, f'frame_{frame:02}', save=frame == 1)
            frames.append(g.matched_radiance(p).astype(np.float64))
        sequence[method] = np.stack(frames)
    result = {}
    reference = sequence['pt']
    for method in ('gaussian', 'gaussian_rgb'):
        residual = sequence[method] - reference
        step = np.diff(residual, axis=0)
        energy = sequence[method].sum((1, 2, 3)) / reference.sum((1, 2, 3)) - 1
        result[method] = {
            'relative_energy_residual': energy.tolist(),
            'rms_energy_step': float(np.sqrt(np.mean(np.diff(energy)**2))),
            'rmse_step_rgb': np.sqrt(np.mean(step**2, axis=(1, 2, 3))).tolist(),
            'rmse_step': float(np.sqrt(np.mean(step**2))),
            'rmse_image': float(np.sqrt(np.mean(residual**2))),
        }
    (a.output_dir / 'motion.json').write_text(json.dumps(result, indent=2, allow_nan=False), encoding='utf8')


def receivers(a):
    from cycles_photon_receiver_query import scene_setup
    from cycles_sss_passes import render as render_passes
    a.radius, a.lights, a.benchmark = .18, 8, False
    scene = scene_setup(a)
    scene.cycles.caustics_method = 'PHOTON'
    scene.cycles.photon_caustics_footprint = g.METHOD
    scene.cycles.gaussian_surface_support = a.radius
    layer = bpy.context.view_layer
    scene.render.film_transparent = True
    for name in ('Warm', 'Cool'):
        layer.lightgroups.add(name=name).use_pass_photon = True
    for ob in scene.objects:
        if ob.type == 'LIGHT':
            ob.lightgroup = 'Warm' if ob.data.color.r > ob.data.color.b else 'Cool'
    a.output_dir.mkdir(parents=True, exist_ok=True)
    report = {}
    for name in ('raw', 'denoised'):
        scene.cycles.use_photon_denoising = name == 'denoised'
        scene.cycles.use_photon_pass_denoising = True
        print('GSD_BEGIN receiver', name, flush=True)
        start = time.perf_counter()
        p = render_passes(a.output_dir, name)
        seconds = time.perf_counter() - start
        print('GSD_END receiver', name, seconds, flush=True)
        report[name] = dict(seconds=seconds, combined=summary(p['Combined']), photon=summary(p['Caustics']),
                            error=g.max_error(p['Combined'],p['Caustics']),
                            lpe=g.max_error(p['Caustics'],p['LPE_Warm']+p['LPE_Cool']))
        assert p['Caustics'].max()>0 and report[name]['error'] < 1e-4 and report[name]['lpe'] < 1e-4
        for group in ('Warm','Cool'):
            np.testing.assert_allclose(p['lg_'+group+'_Photon'],p['LPE_'+group],atol=2.e-5,rtol=1.e-4)
    (a.output_dir/'receiver.json').write_text(json.dumps(report,indent=2),encoding='utf8')


def spectral(a):
    scene, lights, chain = make_scene(a,'prism','gaussian_rgb')
    results = {}
    for eye in (False,True):
        if eye:
            g.spectral_camera(lights,chain)
        for label,color in [('white',(1,1,1)), ('red',(1,0,0)), ('green',(0,1,0)), ('blue',(0,0,1))]:
            lights[0].data.color=color
            name=('eye_' if eye else '')+label
            p = render(a,scene,'spectral',name)
            k=p['Caustics']
            if label != 'white':
                assert not np.delete(k,color.index(1),axis=2).any()
            assert k.max()>0
            results[name]=summary(k)
    (a.output_dir/'spectral.json').write_text(json.dumps(results,indent=2),encoding='utf8')

def separation(a):
    scene, lights, _ = make_scene(a, 'groups', 'gaussian_' + a.filter)
    c = scene.cycles
    c.use_denoising = c.use_photon_denoising = c.use_photon_pass_denoising = True
    c.denoiser = 'OPENIMAGEDENOISE'
    c.denoising_use_gpu = False
    c.photon_caustics_separate_sampling = True
    c.photon_caustics_sampling_budget = 'INDEPENDENT'
    c.photon_caustics_samples = 5
    report = {}
    for order in ('AFTER','BEFORE'):
        c.photon_cache_order = order
        pairs = []
        for label, size in (('small', .025), ('wide', .09)):
            c.gaussian_surface_support = size
            c.use_photon_pass_denoising = False
            original = render(a, scene, 'separation', order + '_' + label + '_raw_channels')
            c.use_photon_pass_denoising = True
            result = render(a, scene, 'separation', order + '_' + label)
            np.testing.assert_allclose(original['Combined'], result['Combined'], atol=1e-4)
            np.testing.assert_allclose(original['Noisy Image'], result['Noisy Image'], atol=1e-4)
            pairs.append((result, original['Noisy Image'] - original['Caustics']))
        (small, small_raw), (wide, wide_raw) = pairs
        def residual(p):
            return p['Combined'] - p['Caustics']
        report[order] = dict(native=g.max_error(residual(small), residual(wide)),
                             raw=g.max_error(small_raw,wide_raw),
                             photon=g.max_error(small['Caustics'],wide['Caustics']),
                             oidn=g.max_error(residual(small),small_raw))
        assert report[order]['photon']>.01 and report[order]['oidn']>.01
        assert max(report[order]['raw'],report[order]['native'])<1.e-4
    lights[1].lightgroup = 'Key'
    shared = render(a,scene,'separation','shared')
    report['shared'] = g.max_error(shared['lg_Key_Photon'],shared['Caustics'])
    assert report['shared']<1e-4
    lights[1].lightgroup = 'Fill'
    restored = render(a,scene,'separation','restored')
    report['restored'] = g.max_error(restored['lg_Fill_Photon'],wide['lg_Fill_Photon'])
    assert report['restored']<1e-4
    layer = bpy.context.view_layer
    graph = layer.lpe_node_tree
    output = next(n for n in graph.nodes if n.bl_idname=='LPENodeOutput')
    key, fill = [next(i for i,slot in enumerate(output.path_items) if slot.name==label)
                 for label in ('Key','Fill')]
    key_in, fill_in = (g.item_input(output,i) for i in (key,fill))
    original = key_in.links[0].from_socket
    graph.links.new(fill_in.links[0].from_socket, key_in)
    changed = render(a,scene,'separation','lpe_change')
    graph.links.new(original,key_in)
    recovered = render(a,scene,'separation','lpe_restore')
    report['lpe_changed'] = g.max_error(changed['LPE_Key'],changed['LPE_Fill'])
    report['lpe_restored'] = g.max_error(recovered['LPE_Key'],wide['LPE_Key'])
    assert max(report['lpe_changed'],report['lpe_restored']) < 1e-4
    (a.output_dir/'separation.json').write_text(json.dumps(report,indent=2),encoding='utf8')

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--suite', default='matrix')
    parser.add_argument('--device', choices=['CPU','CUDA','OPTIX'], default='CPU')
    parser.add_argument('--methods', default='gaussian,gaussian_rgb,gaussian_hue,disk,disk_rgb,ellipse,ellipse_rgb,pt')
    parser.add_argument('--filter', choices=('rgb', 'optix', 'oidn', 'hue'), default='rgb')
    parser.add_argument('--cases', default=','.join(CASES))
    for name, value in dict(threads=6, samples=8, resolution=48, photons=8192, interval=1,
                            seed=17, neighbors=16).items():
        parser.add_argument('--' + name, type=int, default=value)
    parser.add_argument('--support', type=float, default=.05)
    a = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    a.output_dir = a.output_dir.resolve()
    dict(matrix=matrix, denoisers=independent_denoisers, presets=photon_presets, filters=filters, rebuild=rebuild, plain=plain,
         receivers=receivers, spectral=spectral, separation=separation,
         motion=motion, switches=switches, strength=strength)[a.suite](a)
