# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: Apache-2.0
"""Exercise real DLSS reconstruction with Gaussian surface photons.

blender -b --factory-startup --debug-cycles --log cycles --log-level debug
  --python-exit-code 1 -P <this script> -- --output-dir DIR --device CUDA
  --resolution 256 --samples 8 --photons 16384 --cases SAC

S checks stills, A runs a real camera/glass animation including invalidation,
C checks the explicit capture against a zero-gain control. Verify the NGX
evaluation, history, fallback and budget messages in the Cycles log as well.
"""

import json
from pathlib import Path
import sys
import time

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_gaussian_surface_density import METHOD, DIAGNOSTICS, fixture, parse_args, stats
from cycles_gaussian_surface_query import query_scene
from cycles_lpe_passes import item_input
from cycles_photon_receiver import relative_error
from cycles_sss_passes import read_passes, render


def configure(args, scene):
    prefs = bpy.context.preferences.addons['cycles'].preferences
    assert args.device in {'CUDA', 'OPTIX'} and prefs.has_dlss_gpu_devices()
    assert sum(d.use and d.type == args.device for d in prefs.devices) == 1
    c = scene.cycles
    c.use_denoising = True
    c.use_photon_denoising = False
    # A saved pass preference must not opt photons out of Combined RR.
    c.use_photon_pass_denoising = True
    c.denoiser = 'DLSS'
    c.dlss_progressive = True
    c.use_animated_seed = c.use_adaptive_sampling = False
    c.dlss_animation_first_samples = c.samples = args.samples
    c.dlss_animation_next_samples = 2
    c.dlss_render_density = 100
    c.dlss_denoise_passes = False
    # Saved settings must survive DLSS's joint render policy.
    c.use_auto_tile = True
    c.tile_size = 128
    c.photon_caustics_separate_sampling = c.use_photon_cache = True
    c.photon_caustics_sampling_budget = 'INDEPENDENT'
    c.photon_caustics_samples = args.samples * 3 + 1
    c.photon_cache_order = 'BEFORE'
    scene.render.image_settings.exr_codec = 'ZIP'
    scene.render.resolution_x = scene.render.resolution_y = args.resolution
    scene.render.use_border = scene.render.use_crop_to_border = False
    bpy.context.view_layer.cycles.pass_debug_sample_count = True
    bpy.context.view_layer.update()


def preferences(args, scene):
    c = scene.cycles
    assert c.use_auto_tile and c.use_photon_cache and c.photon_caustics_separate_sampling
    assert c.photon_caustics_sampling_budget == 'INDEPENDENT' and c.photon_cache_order == 'BEFORE'
    assert c.photon_caustics_samples == args.samples * 3 + 1


def check(args, name, p, joint, gaussian=True):
    combined, noisy, caustics = p['Combined'], p['Noisy Image'], p['Caustics']
    assert noisy.shape == combined.shape == (args.resolution, args.resolution, 3)
    assert combined.max() > 0 and caustics.max() > 0 and np.any(combined != noisy)
    assert np.allclose(p['Debug Sample Count'], 1), np.unique(p['Debug Sample Count'])
    result = dict(joint=joint, gaussian=gaussian, combined=stats(combined), noisy=stats(noisy),
                  caustics=stats(caustics), dlss_vs_input=relative_error(combined, noisy), errors={})

    def compare(label, value, expected):
        result['errors'][label] = relative_error(value, expected)
        print('DLSS_MATCH', name, label, result['errors'][label], flush=True)
        np.testing.assert_allclose(value, expected, rtol=2e-4, atol=5e-5, err_msg=name + ' ' + label)

    compare('combined_groups', p['Combined_Key'] + p['Combined_Fill'], combined if joint else noisy)
    compare('photon_groups', p['lg_Key_Photon'] + p['lg_Fill_Photon'], caustics)
    for light in ('Key', 'Fill'):
        assert p['lg_' + light + '_Photon'].max() > 0
        if 'LPE_' + light in p:
            compare(light, p['LPE_' + light], p['lg_' + light + '_Photon'])
            compare(light + '_total', p['LPE_' + light + 'Total'], p['Combined_' + light])
    if gaussian:
        assert all('Gaussian ' + k in p for k in DIAGNOSTICS)
        assert p['Gaussian Query'].max() == 1 and p['Gaussian Support Count'].max() > 0
        assert 0 < p['Gaussian Confidence'].max() <= 1.0001
        assert p['Gaussian Surface Density'].max() > 0 and not p['Gaussian Invalid Cache'].any()
        compare('radiance', p['Gaussian Radiance'], caustics)
        result['density'] = stats(p['Gaussian Surface Density'])
        result['support'] = stats(p['Gaussian Support Count'])
        result['confidence'] = stats(p['Gaussian Confidence'])
    return result


def run(args):
    assert args.samples >= 4 and args.resolution >= 128
    args.output_dir.mkdir(parents=True, exist_ok=True)
    data = dict(device=args.device, first=args.samples, next=2, cases={})
    cases = data['cases']

    def save():
        (args.output_dir / 'dlss.json').write_text(json.dumps(data, indent=2), encoding='utf-8')

    def still(name, *, density=100, joint=False, gaussian=True):
        c = scene.cycles
        c.dlss_render_density = density
        c.dlss_denoise_passes = joint
        print('GSD_DLSS_BEGIN', name, density, joint, gaussian, flush=True)
        start = time.perf_counter()
        p = render(args.output_dir, name)
        seconds = time.perf_counter() - start
        cases[name] = check(args, name, p, joint, gaussian)
        cases[name].update(seconds=seconds, density_percent=density)
        preferences(args, scene)
        save()
        print('GSD_DLSS_END', name, seconds, flush=True)
        return p

    selected = args.cases or 'SAC'
    if 'S' in selected:
        scene, _, _, _ = fixture(args, 'D')
        configure(args, scene)
        base = still('raw100')
        joint = still('joint100', joint=True)
        for k in ('Noisy Image', 'Gaussian Surface Density', 'Gaussian Confidence',
                  'Gaussian Support Count'):
            error = relative_error(joint[k], base[k])
            cases['joint100']['errors']['raw_' + k] = error
            assert error < 5e-5, (k, error)
        still('raw50', density=50)
        still('joint50', density=50, joint=True)
        c = scene.cycles
        c.photon_caustics_footprint = 'DIFFERENTIAL'
        still('ellipse', gaussian=False)
        c.photon_caustics_footprint = METHOD
        c.gaussian_surface_support = args.support * 2
        wide = still('wide')
        c.gaussian_surface_support = args.support
        restored = still('restored')
        data['support_change'] = relative_error(wide['Caustics'], base['Caustics'])
        assert data['support_change'] > .01
        data['restored'] = {k: relative_error(restored[k], base[k]) for k in
                            ('Combined', 'Caustics', 'Noisy Image', 'Gaussian Surface Density')}
        print('GSD_DLSS_RESTORED', data['restored'], flush=True)
        assert max(data['restored'].values()) < .001
        save()

    if 'A' in selected:
        scene, _, _, chain = fixture(args, 'D')
        configure(args, scene)
        c = scene.cycles
        c.dlss_denoise_passes = True
        scene.frame_start, scene.frame_end = 1, 13
        for obj, shift in ((scene.camera, .13), (chain[0], -.10)):
            obj.keyframe_insert('location', frame=1)
            obj.location.x += shift
            obj.keyframe_insert('location', frame=9)
        # Consecutive transforms keep motion history. Changes to the Gaussian
        # bandwidth, neighbor target, estimator or precision policy must break history.
        for f in range(1, scene.frame_end + 1):
            c.gaussian_surface_support = args.support if f < 4 else 2 * args.support
            c.gaussian_surface_neighbors = 16 if f < 6 else 24
            c.photon_caustics_footprint = 'FIXED' if f == 8 else METHOD
            c.use_far_origin_precision = f in {10, 11}
            for prop in ('gaussian_surface_support', 'gaussian_surface_neighbors',
                         'photon_caustics_footprint', 'use_far_origin_precision'):
                assert scene.keyframe_insert('cycles.' + prop, frame=f)
        scene.frame_set(1)
        scene.render.filepath = str((args.output_dir / 'motion_').resolve())
        bpy.ops.wm.save_as_mainfile(filepath=str(args.output_dir / 'dlss_motion.blend'), copy=True)
        print('GSD_DLSS_BEGIN animation', flush=True)
        start = time.perf_counter()
        assert bpy.ops.render.render(animation=True) == {'FINISHED'}
        data['animation_seconds'] = time.perf_counter() - start
        for f in range(1, scene.frame_end + 1):
            name = 'motion_%04d' % f
            p = read_passes(str(args.output_dir / (name + '.exr')))
            cases[name] = check(args, name, p, True, f != 8)
            cases[name]['far_origin'] = f in {10, 11}
            cases[name]['expected_reuse'] = f in {2, 3, 5, 7, 11, 13}
            save()
        assert relative_error(read_passes(str(args.output_dir / 'motion_0001.exr'))['Caustics'],
                              p['Caustics']) > .05
        preferences(args, scene)
        print('GSD_DLSS_END animation', flush=True)

    if 'C' in selected:
        scene, _, capture = query_scene(args)
        configure(args, scene)
        layer = bpy.context.view_layer
        tree = bpy.data.node_groups.new('DLSS detector', 'LPENodeTree')
        layer.lpe_node_tree = tree
        out = tree.nodes.new('LPENodeOutput')
        out.path_items.clear()
        for i, light in enumerate(('Key', 'Fill')):
            source = tree.nodes.new('LPENodeLight')
            item_input(source).default_value = scene.objects[light]
            receiver = tree.nodes.new('LPENodeObject')
            item_input(receiver).default_value = scene.objects['Meter']
            tree.links.new(source.outputs['Photon'], receiver.inputs['Light Path'])
            out.path_items.new('Meter' + light)
            tree.links.new(receiver.outputs['Total Light'], item_input(out, i))
        active = still('meter')
        both = still('meter_joint', joint=True)
        assert both['LPE_MeterKey'].max() > 0 and both['LPE_MeterFill'].max() > 0
        capture.inputs['Capture Gain'].default_value = 0
        control = still('meter_zero')
        assert not control['LPE_MeterKey'].any() and not control['LPE_MeterFill'].any()
        value = active['LPE_MeterKey'] + active['LPE_MeterFill']
        assert value.max() > 0
        data['detector'] = {k: relative_error(active[k] - control[k], value)
                            for k in ('Noisy Image', 'Caustics')}
        data['detector']['visible_change'] = relative_error(active['Combined'], control['Combined'])
        # A post-RR raw overlay would make this delta equal the unfiltered meter.
        delta = active['Combined'] - control['Combined']
        data['detector']['rr_vs_raw'] = relative_error(delta, value)
        assert data['detector']['rr_vs_raw'] > 1e-3, data['detector']
        assert min(data['detector']['visible_change'], value.max()) > 0
        assert max(data['detector'][k] for k in ('Noisy Image', 'Caustics')) < 5e-5
        save()
    print('GAUSSIAN_DLSS_PASSED', args.device, len(cases), flush=True)


if __name__ == '__main__':
    run(parse_args())
