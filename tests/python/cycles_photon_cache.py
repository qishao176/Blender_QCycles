# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Full-frame photon cache, tiled native film and real CPU + OptiX replicas.

Run Blender with --log cycles --log-level debug, then use --check-log with Python.
"""
import argparse
import json
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace


def check_log(args):
    report_path = args.output_dir / 'report.json'
    report = json.loads(report_path.read_text(encoding='utf8'))
    assert report['render_checks_passed']
    log = args.check_log.read_text(encoding='utf8', errors='replace')
    assert 'Traceback (most recent call last)' not in log
    assert 'Illegal address' not in log
    for name, expected in (('full_legacy', 4), ('nine_legacy', 4),
                           ('nine_cached', 4), ('full_cached', 4)):
        block = log.split('PHOTON_CACHE_TEST_BEGIN ' + name)[1].split('PHOTON_CACHE_TEST_END ' + name)[0]
        counts = {backend: len(re.findall(backend + r' photon caustics: emitted ', block))
                  for backend in ('CPU', 'OptiX')}
        assert counts == {'CPU': expected, 'OptiX': expected}, (name, counts)
        report['emission_builds'][name] = counts
        if 'cached' in name:
            matches = re.findall(r'compact floats/pixel (\d+), tiled floats/pixel (\d+)', block)
            assert len(matches) == 1
            compact, tiled = map(int, matches[0])
            assert compact < tiled / 2, (compact, tiled)
            report['compact_floats_per_pixel'] = compact
            report['legacy_floats_per_pixel'] = tiled
            # No photon emission until the dedicated full-frame phase.
            native_log = block.split('Photon cache:')[0]
            assert 'photon caustics: emitted ' not in native_log
    for order in ('before', 'after'):
        name = 'preview_' + order + '_Combined'
        block = log.split('PHOTON_CACHE_TEST_BEGIN ' + name)[1].split('PHOTON_CACHE_TEST_END ' + name)[0]
        phases = re.findall(r'PHOTON_PREVIEW phase=(\w+)', block)
        assert phases and set(phases) == {'native', 'photon'}, (name, phases)
        assert 'PHOTON_PREVIEW phase=photon sample=1 force=0' in block, name
        assert phases[0] == ('photon' if order == 'before' else 'native'), (name, phases)
        assert phases[-1] == ('native' if order == 'before' else 'photon'), (name, phases)
    compact_block = log.split('PHOTON_CACHE_TEST_BEGIN compact_channels_after')[1].split(
        'PHOTON_CACHE_TEST_END compact_channels_after')[0]
    compact, native = map(int, re.search(
        r'compact floats/pixel (\d+), tiled floats/pixel (\d+)', compact_block).groups())
    # 15 RGB lobe passes and the two selected-shadow RGB inputs occupy no photon slots.
    assert compact <= native // 3 - 17 * 3, (compact, native)
    report['compact_subchannels'] = dict(compact_floats=compact, native_floats=native,
                                         omitted_zero_floats=17 * 3)
    # Every cache epoch is a real CPU/GPU pair; log intervals share the batch time origin.
    pairs = {}
    completed = []
    pattern = (r'PHOTON_HYBRID case=(\S+) replica=(\d+) backend=(CPU|OPTIX) seed=(\d+) '
               r'sample=(\d+) samples=(\d+) begin=([\d.]+) end=([\d.]+) phase=(\S+)')
    for match in re.finditer(pattern, log):
        label, replica, backend, seed, start, count, begin, end, phase = match.groups()
        if phase != 'photon_cache' or label == 'cpu_guiding':
            continue
        key = label, int(start), int(count)
        pair = pairs.setdefault(key, {})
        assert backend not in pair, key
        pair[backend] = dict(replica=int(replica), seed=int(seed), begin=float(begin), end=float(end))
        if len(pair) == 2:
            assert pair['CPU']['seed'] != pair['OPTIX']['seed']
            overlap = min(v['end'] for v in pair.values()) - max(v['begin'] for v in pair.values())
            completed.append(dict(case=label, start_sample=int(start), samples=int(count),
                                  overlap_seconds=max(0, overlap)))
            del pairs[key]
    assert not pairs and completed
    assert any(v['overlap_seconds'] > 1e-5 for v in completed)
    report['cache_epochs'] = completed
    report['passed'] = True
    report_path.write_text(json.dumps(report, indent=2), encoding='utf8')
    print('Photon cache emission counts, compact layout and CPU/OptiX overlap verified')


def run(args):
    import bpy
    import numpy as np
    from mathutils import Vector
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from cycles_photon_motion_volume import setup
    from cycles_sss_passes import render, read_passes
    from cycles_lpe_passes import item_input
    args.output_dir.mkdir(parents=True, exist_ok=True)
    os.environ['CYCLES_PHOTON_TEST_HYBRID'] = '1'
    os.environ['CYCLES_PHOTON_TEST_DEVICES'] = '1'
    os.environ['CYCLES_PHOTON_TEST_REPLICA'] = '0'
    report = dict(build_hash=bpy.app.build_hash.decode(), cells=args.cells,
                  checks={}, emission_builds={}, passed=False)

    def check(name, condition, detail=None):
        report['checks'][name] = dict(passed=bool(condition), detail=detail)
        (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf8')
        assert condition, (name, detail)

    def fixture(samples=16, size=96):
        scene, mirror, receiver, light, tree, caster, output = setup(SimpleNamespace(
            device='OPTIX', samples=samples, photons=4096, volume_method='NULL'))
        check('cache_default_enabled', scene.cycles.use_photon_cache)
        prefs = bpy.context.preferences.addons['cycles'].preferences
        devices = prefs.get_devices_for_type('OPTIX')
        assert sorted(d.type for d in devices) == ['CPU', 'OPTIX']
        for device in devices:
            device.use = True
        scene.render.threads_mode = 'FIXED'
        scene.render.threads = 8
        scene.render.resolution_x = scene.render.resolution_y = size
        scene.cycles.photon_caustics_update_interval = 4
        scene.cycles.photon_caustics_radius = .35
        if args.cells:
            scene.cycles.photon_caustics_footprint = 'DIFFERENTIAL'
            scene.cycles.use_photon_adaptive_radius = True
            scene.cycles.photon_adaptive_max_scale = 2
            scene.cycles.photon_reconstruction_method = 'ELLIPSE_COVERAGE'
            scene.cycles.photon_reconstruction_pilot_scale = 4
            scene.cycles.use_photon_cell_statistics = True
        scene.cycles.photon_caustics_scatter = .5
        layer = bpy.context.view_layer
        layer.lightgroups.add(name='CacheSource')
        light.lightgroup = 'CacheSource'
        layer.cycles.pass_debug_sample_count = True
        source = next(n for n in tree.nodes if n.bl_idname == 'LPENodeLight')
        output.path_items.new('Total')
        tree.links.new(source.outputs['Total Light'], item_input(output, 1))
        return scene, mirror, receiver, light

    def case(name, cache, tile, tiling=True):
        scene = bpy.context.scene
        scene.cycles.use_auto_tile = tiling
        scene.cycles.use_photon_cache = cache
        scene.cycles.tile_size = tile
        os.environ['CYCLES_PHOTON_TEST_LABEL'] = name
        print('PHOTON_CACHE_TEST_BEGIN ' + name, flush=True)
        passes = render(args.output_dir, name)
        print('PHOTON_CACHE_TEST_END ' + name, flush=True)
        check(name + '_finite', all(np.isfinite(p).all() for p in passes.values()))
        check(name + '_lpe', np.allclose(passes['Caustics'], passes['LPE_Caustic'], rtol=5e-5, atol=3e-6))
        check(name + '_lightgroup', np.allclose(passes['LPE_Total'], passes['Combined_CacheSource'],
                                               rtol=5e-5, atol=3e-6))
        return passes

    def compare(name, expected, actual, keys=None):
        for key in keys or ('Combined', 'Caustics', 'LPE_Caustic', 'LPE_Total',
                            'Combined_CacheSource', 'DiffDir', 'DiffInd', 'Debug Sample Count'):
            if key not in expected:
                continue
            error = float(np.abs(actual[key] - expected[key]).max())
            check(name + '_' + key, np.allclose(actual[key], expected[key], rtol=2e-4, atol=8e-6), error)

    scene, mirror, receiver, light = fixture()
    check('default_no_tiling', not scene.cycles.use_auto_tile)
    check('default_before', scene.cycles.photon_cache_order == 'BEFORE')
    scene.cycles.photon_cache_order = 'SIMULTANEOUS'
    simultaneous = case('ordinary_simultaneous', True, 32, False)
    for order in ('BEFORE', 'AFTER'):
        scene.cycles.photon_cache_order = order
        for cache in (False, True):
            label = 'ordinary_' + order.lower() + ('_compact' if cache else '_legacy')
            compare(label, simultaneous, case(label, cache, 32, False))
    scene.cycles.photon_cache_order = 'SIMULTANEOUS'
    scene.cycles.use_auto_tile = True
    check('tiling_saved_simultaneous_maps_to_before', scene.cycles.photon_cache_order == 'BEFORE')
    try:
        scene.cycles.photon_cache_order = 'SIMULTANEOUS'
    except TypeError:
        pass
    else:
        raise AssertionError('Tiled render must not offer Simultaneous')
    scene.cycles.use_auto_tile = False
    check('untiled_restores_simultaneous', scene.cycles.photon_cache_order == 'SIMULTANEOUS')
    full = case('full_legacy', False, 128)
    tiled = case('nine_legacy', False, 32)
    cached = case('nine_cached', True, 32)
    cached_full = case('full_cached', True, 128)
    compare('legacy_tiling', full, tiled)
    compare('cached_tiling', full, cached)
    compare('cached_full', full, cached_full)
    check('positive_caustics', cached['Caustics'].sum() > 0)
    check('order_saved_simultaneous_maps_to_before', scene.cycles.photon_cache_order == 'BEFORE')
    scene.cycles.photon_cache_order = 'BEFORE'
    compare('before_legacy_tiling', cached, case('nine_before_legacy', False, 32))
    compare('before_tiling', cached, case('nine_before', True, 32))

    # Exercise the same progressive pass composition used by the GUI without requiring
    # a desktop in automated tests. Nonlinear LPE must combine its inputs first.
    tree = bpy.context.view_layer.lpe_node_tree
    source = next(n for n in tree.nodes if n.bl_idname == 'LPENodeLight')
    output = next(n for n in tree.nodes if n.bl_idname == 'LPENodeOutput')
    square = tree.nodes.new('ShaderNodeMath')
    square.operation = 'POWER'
    square.inputs[1].default_value = 2
    tree.links.new(source.outputs['Total Light'], square.inputs[0])
    output.path_items.new('SquaredTotal')
    tree.links.new(square.outputs[0], item_input(output, len(output.path_items) - 1))
    for order in ('BEFORE', 'AFTER'):
        scene.cycles.photon_cache_order = order
        for selected in ('Combined', 'Caustics', 'LPE_Total', 'LPE_SquaredTotal', 'Combined_CacheSource', 'Debug Sample Count'):
            name = 'preview_' + order.lower() + '_' + selected.replace(' ', '_')
            pixels_file = args.output_dir / (name + '.rgba')
            os.environ['CYCLES_PHOTON_TEST_PREVIEW_FILE'] = str(pixels_file)
            os.environ['CYCLES_PHOTON_TEST_PREVIEW_PASS'] = selected
            final = case(name, True, 32)
            # Cycles film/texture rows start at the bottom; EXR rows start at the top.
            preview = np.fromfile(pixels_file, dtype=np.float32).reshape(96, 96, 4)[::-1, :, :3]
            expected = final[selected]
            if expected.ndim == 2:
                expected = np.repeat(expected[..., None], 3, axis=2)
            check(name + '_matches_final', np.allclose(preview, expected, rtol=2e-4, atol=8e-6),
                  float(np.abs(preview - expected).max()))
    scene.cycles.photon_cache_order = 'BEFORE'
    for initial, selected in (('Combined', 'Caustics'), ('Caustics', 'Combined'),
                              ('Caustics', 'LPE_SquaredTotal')):
        name = 'preview_switch_' + selected
        pixels_file = args.output_dir / (name + '.rgba')
        os.environ['CYCLES_PHOTON_TEST_PREVIEW_FILE'] = str(pixels_file)
        os.environ['CYCLES_PHOTON_TEST_PREVIEW_PASS'] = initial
        os.environ['CYCLES_PHOTON_TEST_PREVIEW_SWITCH_PASS'] = selected
        os.environ['CYCLES_PHOTON_TEST_PREVIEW_SWITCH_AFTER_TILES'] = '2'
        final = case(name, True, 32)
        preview = np.fromfile(pixels_file, np.float32).reshape(96, 96, 4)[::-1, :, :3]
        expected = final[selected]
        if expected.ndim == 2:
            expected = np.repeat(expected[..., None], 3, axis=2)
        check(name + '_preserves_completed_tiles',
              np.allclose(preview, expected, rtol=2e-4, atol=8e-6),
              float(np.abs(preview - expected).max()))
    os.environ.pop('CYCLES_PHOTON_TEST_PREVIEW_SWITCH_PASS')
    os.environ.pop('CYCLES_PHOTON_TEST_PREVIEW_SWITCH_AFTER_TILES')

    scene.cycles.use_denoising = True
    for order in ('BEFORE', 'AFTER'):
        scene.cycles.photon_cache_order = order
        name = 'denoising_preview_' + order.lower()
        pixels_file = args.output_dir / (name + '.rgba')
        os.environ['CYCLES_PHOTON_TEST_PREVIEW_FILE'] = str(pixels_file)
        os.environ['CYCLES_PHOTON_TEST_PREVIEW_PASS'] = 'Combined'
        final = case(name, True, 32)
        preview = np.fromfile(pixels_file, np.float32).reshape(96, 96, 4)[::-1, :, :3]
        check(name + '_raw_before_denoise', np.allclose(preview, final['Noisy Image'], rtol=2e-4, atol=8e-6))
    scene.cycles.use_denoising = False
    os.environ.pop('CYCLES_PHOTON_TEST_PREVIEW_FILE')
    os.environ.pop('CYCLES_PHOTON_TEST_PREVIEW_PASS')
    scene.cycles.photon_cache_order = 'AFTER'

    scene.cycles.photon_caustics_sampling_budget = 'INDEPENDENT'
    scene.cycles.samples = 7
    scene.cycles.photon_caustics_samples = 17
    scene.cycles.photon_caustics_update_interval = 3
    unequal = case('unequal_on', True, 32)
    compare('unequal_budgets', case('unequal_off', False, 32), unequal)
    scene.cycles.photon_cache_order = 'BEFORE'
    compare('unequal_before', unequal, case('unequal_before', True, 32))
    compare('unequal_legacy_before', unequal, case('unequal_legacy_before', False, 32))
    scene.cycles.use_sample_subset = True
    scene.cycles.sample_offset = 9
    scene.cycles.sample_subset_length = 5
    compare('photon_only_subset', case('subset_off', False, 32), case('subset_on', True, 32),
            ('Caustics', 'LPE_Caustic'))

    scene, mirror, receiver, light = fixture(65, 32)
    scene.cycles.photon_caustics_update_interval = 1
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_min_samples = 8
    scene.cycles.adaptive_threshold = 1
    adaptive = case('independent_convergence', True, 16)
    check('native_converges_before_photons', float(adaptive['Debug Sample Count'].max()) < .9)
    for order in ('BEFORE', 'AFTER'):
        scene.cycles.photon_cache_order = order
        compare('legacy_adaptive_' + order.lower(), adaptive,
                case('legacy_adaptive_' + order.lower(), False, 16))

    scene, mirror, receiver, light = fixture(16, 32)
    scene.render.use_persistent_data = True
    first = case('persistent_active', True, 16)
    light.data.cycles.is_caustics_light = False
    disabled = case('persistent_inactive', True, 16)
    check('inactive_has_no_stale_cache', not np.any(disabled['Caustics']))
    light.data.cycles.is_caustics_light = True
    compare('persistent_restore', first, case('persistent_restored', True, 16))
    scene.render.use_persistent_data = False
    # Readback after scene release must not rely on the current scene's pass offsets.
    scene.cycles.use_denoising = True
    denoised = case('denoised_final', True, 16)
    check('denoised_caustics_preserved', np.allclose(first['Caustics'], denoised['Caustics'],
                                                   rtol=2e-4, atol=8e-6))
    scene.cycles.use_denoising = False

    scene, mirror, receiver, light = fixture(16, 32)
    scene.render.use_motion_blur = True
    scene.render.motion_blur_shutter = 1
    for obj in (mirror, receiver, light, scene.camera):
        origin = obj.location.copy()
        for frame, delta in ((1, -3), (3, 3)):
            obj.location = origin + Vector((delta, 0, 0))
            obj.keyframe_insert(data_path='location', frame=frame)
    scene.frame_set(2)
    compare('motion', case('motion_off', False, 16), case('motion_on', True, 16))

    scene.render.use_border = True
    scene.render.use_crop_to_border = True
    scene.render.border_min_x, scene.render.border_max_x = .125, .875
    scene.render.border_min_y, scene.render.border_max_y = .25, .75
    compare('cropped_motion', case('crop_off', False, 16), case('crop_on', True, 16))

    scene, mirror, receiver, light = fixture(8, 32)
    second_layer = scene.view_layers.new('Different Cache Layout')
    second_layer.cycles.use_pass_caustics = True
    second_layer.use_pass_normal = True
    second_layer.use_pass_diffuse_direct = True
    layers_off = case('layers_off', False, 16)
    second_off = read_passes(args.output_dir / 'layers_off.exr', second_layer.name)
    layers_on = case('layers_on', True, 16)
    second_on = read_passes(args.output_dir / 'layers_on.exr', second_layer.name)
    compare('first_layer_layout', layers_off, layers_on)
    compare('second_layer_layout', second_off, second_on, ('Combined', 'Caustics'))

    scene, mirror, receiver, light = fixture(4096, 32)
    scene.cycles.time_limit = .05
    limited = case('time_limited', True, 16)
    check('time_limited_has_photons', limited['Caustics'].sum() > 0)
    check('time_limited_stops_early', float(limited['Debug Sample Count'].max()) < .5)
    for order in ('BEFORE', 'AFTER'):
        scene.cycles.photon_cache_order = order
        limited = case('legacy_time_limit_' + order.lower(), False, 16)
        check('legacy_time_limit_' + order.lower() + '_has_photons', limited['Caustics'].sum() > 0)
        check('legacy_time_limit_' + order.lower() + '_stops', float(limited['Debug Sample Count'].max()) < .5)

    # Procedural heterogeneous density and multiple scatter events remain available.
    scene, mirror, receiver, light = fixture(32, 32)
    receiver.hide_render = True
    light.location.z = 4.5
    scene.camera.location = (0, -5, 2)
    scene.camera.rotation_euler = Vector((0, 1, 0)).to_track_quat('-Z', 'Y').to_euler()
    scene.camera.data.ortho_scale = 3.5
    bpy.ops.mesh.primitive_cube_add(size=3, location=(0, 0, 2))
    material = bpy.data.materials.new('Cached Heterogeneous Fog')
    material.use_nodes = True
    nodes = material.node_tree.nodes
    nodes.clear()
    scatter = nodes.new('ShaderNodeVolumeScatter')
    noise = nodes.new('ShaderNodeTexNoise')
    output = nodes.new('ShaderNodeOutputMaterial')
    material.node_tree.links.new(noise.outputs['Fac'], scatter.inputs['Density'])
    material.node_tree.links.new(scatter.outputs[0], output.inputs['Volume'])
    bpy.context.object.data.materials.append(material)
    scene.cycles.volume_bounces = 1
    single = case('volume_single', True, 16)
    scene.cycles.volume_bounces = 6
    multiple = case('volume_multiple', True, 16)
    check('volume_multi_scattering', multiple['Caustics'].sum() > single['Caustics'].sum() > 0)
    scene.cycles.photon_cache_order = 'BEFORE'
    compare('volume_order', multiple, case('volume_before', True, 16))
    # Compact photon storage must not allocate permanently black lobe/shadow channels.
    scene, mirror, receiver, light = fixture(16, 32)
    layer = bpy.context.view_layer
    for group in layer.lightgroups:
        for family in ('diffuse', 'glossy', 'transmission', 'subsurface', 'volume'):
            setattr(group, 'use_pass_' + family + '_all', True)
    tree = layer.lpe_node_tree
    caster = next(n for n in tree.nodes if n.bl_idname == 'LPENodeObject')
    output = next(n for n in tree.nodes if n.bl_idname == 'LPENodeOutput')
    shadow_receiver = tree.nodes.new('LPENodeObject')
    item_input(shadow_receiver).default_value = receiver
    tree.links.new(caster.outputs['Shadow'], shadow_receiver.inputs['Light Path'])
    output.path_items.new('SelectedShadow')
    tree.links.new(shadow_receiver.outputs['Total Light'], item_input(output, len(output.path_items) - 1))
    ordinary = case('compact_channels_off', False, 16)
    for order in ('BEFORE', 'AFTER'):
        scene.cycles.photon_cache_order = order
        packed = case('compact_channels_' + order.lower(), True, 16)
        compare('compact_channels_' + order.lower(), ordinary, packed,
                tuple(ordinary.keys()))
        for selected in ('lg_CacheSource_Diff', 'LPE_SelectedShadow'):
            label = 'zero_channel_preview_' + order.lower() + '_' + selected
            pixels_file = args.output_dir / (label + '.rgba')
            os.environ['CYCLES_PHOTON_TEST_PREVIEW_FILE'] = str(pixels_file)
            os.environ['CYCLES_PHOTON_TEST_PREVIEW_PASS'] = selected
            final = case(label, True, 16)
            preview = np.fromfile(pixels_file, np.float32).reshape(32, 32, 4)[::-1, :, :3]
            check(label + '_matches_final', np.allclose(preview, final[selected], rtol=2e-4, atol=8e-6))
    os.environ.pop('CYCLES_PHOTON_TEST_PREVIEW_FILE')
    os.environ.pop('CYCLES_PHOTON_TEST_PREVIEW_PASS')

    scene, mirror, receiver, light = fixture(32, 32)
    scene.cycles.device = 'CPU'
    scene.cycles.use_guiding = True
    scene.cycles.guiding_training_samples = 16
    guided = case('cpu_guiding', True, 16)
    check('cpu_guiding_positive_caustics', guided['Caustics'].sum() > 0)
    report['render_checks_passed'] = True
    (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf8')
    print('Photon cache render checks passed; run --check-log', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--check-log', type=Path)
    parser.add_argument('--cells', action='store_true')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else sys.argv[1:])
    check_log(args) if args.check_log else run(args)
