# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: GPL-2.0-or-later
"""One-render, two-replica CUDA or OptiX simulation; no second physical GPU required.

Each simulated device owns a full film, photon map and random stream. The test
executes them sequentially inside one render, using the production reduction.
Independent reference renders verify the estimator, not just image brightness.
"""
import argparse
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import bpy
import numpy as np
import OpenImageIO as oiio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_photon_motion_volume import setup
from cycles_sss_passes import render, read_passes
from cycles_lpe_passes import item_input


def run(args):
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report = {'hardware': f'single {args.device} GPU; two sequential logical replicas', 'checks': {}}

    def check(name, condition, detail=None):
        report['checks'][name] = {'passed': bool(condition), 'detail': detail}
        (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf8')
        assert condition, (name, detail)

    def mode(replicas, index=0):
        # No persistent render session: each render re-creates PathTrace from these test hooks.
        os.environ['CYCLES_PHOTON_TEST_DEVICES'] = str(replicas)
        os.environ['CYCLES_PHOTON_TEST_REPLICA'] = str(index)

    def scene_setup(samples=19):
        mode(1)
        scene, mirror, receiver, light, tree, caster, output = setup(SimpleNamespace(
            device=args.device, samples=samples, photons=4096, volume_method='NULL'))
        scene.render.use_persistent_data = False
        layer = bpy.context.view_layer
        layer.lightgroups.add(name='PhotonSource')
        light.lightgroup = 'PhotonSource'
        layer.cycles.pass_debug_sample_count = True
        layer.use_pass_z = layer.use_pass_object_index = layer.use_pass_material_index = True
        layer.use_pass_normal = True
        receiver.pass_index = 7
        receiver.data.materials[0].pass_index = 11
        source = next(n for n in tree.nodes if n.bl_idname == 'LPENodeLight')
        output.path_items.new('Total')
        tree.links.new(source.outputs['Total Light'], item_input(output, 1))
        return scene, mirror, receiver, light, tree

    def compare(name, passes=('Combined', 'Caustics', 'LPE_Caustic', 'LPE_Total', 'Combined_PhotonSource')):
        mode(1, 0)
        a = render(args.output_dir, name + '_reference_0')
        mode(1, 1)
        b = render(args.output_dir, name + '_reference_1')
        mode(2)
        merged = render(args.output_dir, name + '_two_in_one_render')
        for key in passes:
            expected = (a[key] + b[key]) * .5
            error = float(np.abs(merged[key] - expected).max())
            check(name + '_' + key, np.allclose(merged[key], expected, rtol=8e-5, atol=8e-6), error)
        check(name + '_independent_streams', not np.array_equal(a['Caustics'], b['Caustics']))
        check(name + '_positive', merged['Caustics'].sum() > 0)
        check(name + '_lpe', np.allclose(merged['Caustics'], merged['LPE_Caustic'], rtol=5e-5, atol=2e-6))
        check(name + '_total_includes_caustics', np.allclose(merged['Combined'], merged['LPE_Total'], rtol=5e-5, atol=2e-6))
        for key in ('Object Index', 'Material Index', 'Debug Sample Count'):
            if key in a:
                check(name + '_' + key, np.array_equal(a[key], merged[key]))
        return merged

    scene, mirror, receiver, light, tree = scene_setup()
    compare('odd_budget')
    scene.cycles.photon_caustics_update_interval = 3
    scene.cycles.photon_caustics_sampling_budget = 'INDEPENDENT'
    scene.cycles.samples = 11
    scene.cycles.photon_caustics_samples = 23
    compare('unequal_budgets')
    scene.cycles.use_sample_subset = True
    scene.cycles.sample_offset = 13
    scene.cycles.sample_subset_length = 7
    # This subset has no native samples; test photon-only metadata and normalization.
    compare('photon_only_subset', ('Caustics', 'LPE_Caustic'))

    # Match identity-bearing passes by ID rather than averaging their numeric hashes.
    scene, mirror, receiver, light, tree = scene_setup(17)
    layer = bpy.context.view_layer
    layer.use_pass_cryptomatte_object = True
    layer.use_pass_cryptomatte_material = True
    layer.use_pass_cryptomatte_asset = True
    layer.pass_cryptomatte_depth = 6
    bpy.ops.mesh.primitive_plane_add(size=.93, location=(.13, .17, 3.98))
    patch = bpy.context.object
    patch.rotation_euler = receiver.rotation_euler
    patch.data.materials.append(receiver.data.materials[0].copy())
    compare('cryptomatte')

    def channels(name):
        image = oiio.ImageInput.open(str(args.output_dir / (name + '.exr')))
        result = {}
        sub = 0
        while image.seek_subimage(sub, 0):
            spec = image.spec()
            data = np.asarray(image.read_image(sub, 0, 0, spec.nchannels, oiio.FLOAT))
            result.update({name: data[..., i].copy() for i, name in enumerate(spec.channelnames)})
            sub += 1
        image.close()
        return result

    def crypto_weights(data):
        result = {}
        for channel, ids in data.items():
            if 'Crypto' not in channel or not channel.endswith(('.r', '.b')):
                continue
            weights = data[channel[:-1] + ('g' if channel.endswith('.r') else 'a')]
            family = channel.rsplit('.', 1)[0][:-2]
            for identity in np.unique(ids.view(np.uint32)):
                if identity == 0:
                    continue
                key = (family, int(identity))
                result[key] = result.get(key, 0) + np.where(ids.view(np.uint32) == identity, weights, 0)
        return result

    raw0 = channels('cryptomatte_reference_0')
    raw1 = channels('cryptomatte_reference_1')
    raw2 = channels('cryptomatte_two_in_one_render')
    weights = [crypto_weights(data) for data in (raw0, raw1, raw2)]
    check('crypto_present', bool(weights[2]))
    for identity in set(weights[0]) | set(weights[1]) | set(weights[2]):
        expected = (weights[0].get(identity, 0) + weights[1].get(identity, 0)) * .5
        check('crypto_' + str(identity), np.allclose(weights[2].get(identity, 0), expected, atol=3e-6))
    for channel in raw0:
        if any(name in channel for name in ('Depth.', 'Object Index.', 'Material Index.')):
            check('metadata_' + channel, np.array_equal(raw0[channel], raw2[channel]))

    # Denoise the aggregate, and keep raw caustics/LPE data accessible afterwards.
    mode(2)
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = 'OPTIX'
    denoised = render(args.output_dir, 'aggregate_denoised')
    check('denoised_caustics_unchanged', np.allclose(
        denoised['Caustics'], read_passes(args.output_dir / 'cryptomatte_two_in_one_render.exr')['Caustics'],
        rtol=5e-5, atol=3e-6))
    check('denoised_finite', all(np.isfinite(value).all() for value in denoised.values()))

    scene, mirror, receiver, light, tree = scene_setup(17)
    scene.cycles.photon_caustics_separate_sampling = False
    compare('coupled_estimator')

    scene, mirror, receiver, light, tree = scene_setup(65)
    mode(2)
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_min_samples = 8
    scene.cycles.adaptive_threshold = 1
    # Native converges first while the independent photon budget continues.
    adaptive = render(args.output_dir, 'aggregate_adaptive')
    check('adaptive_finite', all(np.isfinite(v).all() for v in adaptive.values()))
    check('adaptive_positive', adaptive['Caustics'].sum() > 0)
    check('adaptive_stopped_pixels', float(adaptive['Debug Sample Count'].min()) < .9,
          [float(adaptive['Debug Sample Count'].min()), float(adaptive['Debug Sample Count'].max())])
    check('adaptive_lpe', np.allclose(adaptive['Caustics'], adaptive['LPE_Caustic'], rtol=5e-5, atol=2e-6))
    # Re-render a longer fixed budget to exercise multiple cumulative merges and reset.
    scene.cycles.use_adaptive_sampling = False
    fixed = compare('multiple_merge_windows')
    # Four tiles exercise disk assembly and offsets without spatial slicing between replicas.
    scene.cycles.use_auto_tile = True
    scene.cycles.tile_size = 16
    mode(2)
    tiled = render(args.output_dir, 'replicas_tiled')
    check('tiled_combined', np.allclose(tiled['Combined'], fixed['Combined'], rtol=8e-5, atol=8e-6))
    check('tiled_caustics', np.allclose(tiled['Caustics'], fixed['Caustics'], rtol=8e-5, atol=8e-6))
    scene.cycles.use_auto_tile = False

    # Reuse the scene across method changes, and verify no stale aggregate survives.
    mode(2)
    mirror.cycles.is_caustics_caster = False
    inactive = render(args.output_dir, 'inactive_photons')
    check('inactive_zero', not np.any(inactive['Caustics']))
    mirror.cycles.is_caustics_caster = True
    recovered = render(args.output_dir, 'reactivated_photons')
    check('reactivated_positive', recovered['Caustics'].sum() > 0)

    # UI validation uses the same selected device list as preferences, including CPU mixing.
    from cycles.ui import photon_caustics_unavailable_reason
    prefs = bpy.context.preferences.addons['cycles'].preferences
    check('single_gpu_ui', photon_caustics_unavailable_reason(bpy.context) is None)
    def fake_devices(names):
        fake_prefs = SimpleNamespace(compute_device_type=args.device, has_active_device=lambda: True,
                                     get_devices_for_type=lambda _: [SimpleNamespace(
                                         name=name, type=args.device, use=True) for name in names])
        return SimpleNamespace(scene=scene, view_layer=bpy.context.view_layer,
                               preferences=SimpleNamespace(addons={'cycles': SimpleNamespace(preferences=fake_prefs)}))
    check('identical_models_ui_allowed', photon_caustics_unavailable_reason(
        fake_devices(['Model A', 'Model A'])) is None)
    check('different_models_ui_rejected', photon_caustics_unavailable_reason(
        fake_devices(['Model A', 'Model B'])) ==
          'Use matching CUDA or OptiX GPUs without CPU')
    cpus = [d for d in prefs.get_devices_for_type(args.device) if d.type == 'CPU']
    for cpu in cpus:
        cpu.use = True
    check('cpu_gpu_ui_rejected', photon_caustics_unavailable_reason(bpy.context) ==
          'Use matching CUDA or OptiX GPUs without CPU')
    try:
        bpy.ops.render.render()
    except RuntimeError as exc:
        check('cpu_gpu_runtime_rejected', 'identical OptiX GPUs' in str(exc), str(exc))
    else:
        raise AssertionError('Mixed CPU/GPU Photon configuration silently accepted')
    for cpu in cpus:
        cpu.use = False
    recovered = render(args.output_dir, 'after_device_rejection')
    check('device_rejection_recovers', recovered['Caustics'].sum() > 0)
    scene.render.image_settings.media_type = 'IMAGE'
    scene.render.image_settings.file_format = 'DEEP_EXR'
    check('deep_multi_ui_rejected', photon_caustics_unavailable_reason(
        fake_devices(['Model A', 'Model A'])) ==
          'Multi-GPU photon rendering in Deep EXR is not supported')
    try:
        bpy.ops.render.render()
    except RuntimeError as exc:
        check('deep_multi_runtime_rejected', 'multi-GPU photon rendering in Deep EXR' in str(exc))
    else:
        raise AssertionError('Multi-GPU Photon silently accepted Deep EXR')
    check('no_mnee_fallback', scene.cycles.caustics_method == 'PHOTON')
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    recovered = render(args.output_dir, 'after_deep_rejection')
    check('deep_rejection_recovers', recovered['Caustics'].sum() > 0)
    scene.render.use_persistent_data = True
    active = render(args.output_dir, 'persistent_active')
    mirror.cycles.is_caustics_caster = False
    inactive = render(args.output_dir, 'persistent_inactive')
    check('persistent_inactive_zero', not np.any(inactive['Caustics']))
    mirror.cycles.is_caustics_caster = True
    recovered = render(args.output_dir, 'persistent_reactivated')
    check('persistent_reactivated', np.allclose(recovered['Caustics'], active['Caustics'],
                                                rtol=8e-5, atol=8e-6))
    light.data.cycles.is_caustics_light = False
    inactive_light = render(args.output_dir, 'persistent_light_disabled')
    check('persistent_light_zero', not np.any(inactive_light['Caustics']))
    light.data.cycles.is_caustics_light = True
    restored_light = render(args.output_dir, 'persistent_light_restored')
    check('persistent_light_restored', np.allclose(restored_light['Caustics'], active['Caustics'],
                                                   rtol=8e-5, atol=8e-6))
    scene.render.use_persistent_data = False
    report['passed'] = True
    (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf8')
    print('Photon replica checks passed', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=('OPTIX', 'CUDA'), default='OPTIX')
    parser.add_argument('--output-dir', type=Path, required=True)
    run(parser.parse_args(sys.argv[sys.argv.index('--') + 1:]))
