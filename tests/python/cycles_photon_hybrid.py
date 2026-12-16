# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: GPL-2.0-or-later
"""CPU + OptiX photon replica experiment, with independent backend references.

Run in Blender, then run the same script using Python with --check-log to verify
actual overlapping device task intervals. No sequential logical GPU duplication.
"""
import argparse
import json
import os
from pathlib import Path
import re
import statistics
import sys
import time
from types import SimpleNamespace


def check_log(args):
    path = args.output_dir / 'report.json'
    report = json.loads(path.read_text(encoding='utf8'))
    assert report['render_checks_passed']
    pattern = re.compile(r'PHOTON_HYBRID case=(\S+) replica=(\d+) backend=(CPU|OPTIX) '
                         r'seed=(\d+) sample=(\d+) samples=(\d+) begin=([\d.]+) end=([\d.]+) phase=(\S+)')
    log = args.check_log.read_text(encoding='utf8', errors='replace')
    assert 'Traceback (most recent call last)' not in log, 'Unexpected Python error in render log'
    assert 'Illegal address' not in log, 'Device memory error in render log'
    batches = {}
    for match in pattern.finditer(log):
        label, replica, backend, seed, sample, samples, begin, end, phase = match.groups()
        key = label, phase, int(sample), int(samples)
        entries = batches.setdefault(key, {})
        assert backend not in entries, ('duplicate device snapshot', key, backend)
        entries[backend] = dict(replica=int(replica), seed=int(seed), begin=float(begin), end=float(end))
    assert batches, 'No concurrent CPU/OptiX work was recorded'
    timeline = []
    for (label, phase, sample, samples), pair in batches.items():
        assert set(pair) == {'CPU', 'OPTIX'}, (label, sample, pair)
        assert pair['CPU']['replica'] == 1 and pair['OPTIX']['replica'] == 0
        assert pair['CPU']['seed'] != pair['OPTIX']['seed'], 'Duplicated random streams'
        overlap = max(0, min(x['end'] for x in pair.values()) - max(x['begin'] for x in pair.values()))
        timeline.append(dict(case=label, phase=phase, start_sample=sample, samples=samples,
                             overlap_seconds=overlap, devices=pair))
    expected = {name for name, case in report['cases'].items() if case['mode'] == 'HYBRID' and case['photon_active']}
    assert expected <= {item['case'] for item in timeline}, 'A hybrid render skipped device work'
    overlapping = sum(item['overlap_seconds'] > 1e-5 for item in timeline)
    assert overlapping > 0, 'CPU and GPU work was serialized'
    report['concurrency'] = dict(batches=len(timeline), overlapping_batches=overlapping,
                                  maximum_overlap_seconds=max(x['overlap_seconds'] for x in timeline),
                                  timeline=timeline)
    report['passed'] = True
    path.write_text(json.dumps(report, indent=2), encoding='utf8')
    print('Hybrid concurrent task intervals verified:', overlapping, '/', len(timeline))


def run(args):
    import bpy
    import numpy as np
    from mathutils import Vector
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from cycles_photon_motion_volume import setup
    from cycles_sss_passes import render
    from cycles_lpe_passes import item_input
    from cycles.ui import photon_caustics_unavailable_reason, photon_caustics_inactive_reason

    args.output_dir.mkdir(parents=True, exist_ok=True)
    os.environ['CYCLES_PHOTON_TEST_DEVICES'] = '1'
    os.environ['CYCLES_PHOTON_TEST_HYBRID'] = '1'
    report = {'build_hash': bpy.app.build_hash.decode(), 'checks': {}, 'cases': {},
              'real_cpu_optix_devices': True, 'real_multi_gpu_tested': False, 'passed': False}

    def save():
        (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf8')

    def check(name, condition, detail=None):
        report['checks'][name] = {'passed': bool(condition), 'detail': detail}
        save()
        assert condition, (name, detail)

    def fixture(samples=17):
        os.environ['CYCLES_PHOTON_TEST_REPLICA'] = '0'
        scene, mirror, receiver, light, tree, caster, output = setup(SimpleNamespace(
            device='OPTIX', samples=samples, photons=4096, volume_method='NULL'))
        scene.render.use_persistent_data = False
        layer = bpy.context.view_layer
        layer.lightgroups.add(name='HybridSource')
        light.lightgroup = 'HybridSource'
        layer.cycles.pass_debug_sample_count = True
        source = next(n for n in tree.nodes if n.bl_idname == 'LPENodeLight')
        output.path_items.new('Total')
        tree.links.new(source.outputs['Total Light'], item_input(output, 1))
        return scene, mirror, receiver, light, tree

    def select(mode):
        scene = bpy.context.scene
        prefs = bpy.context.preferences.addons['cycles'].preferences
        prefs.compute_device_type = 'OPTIX'
        devices = prefs.get_devices_for_type('OPTIX')
        assert sum(d.type == 'OPTIX' for d in devices) == 1, 'This experiment expects one OptiX GPU'
        assert sum(d.type == 'CPU' for d in devices) == 1
        for device in devices:
            device.use = device.type == 'OPTIX' or (mode == 'HYBRID' and device.type == 'CPU')
        scene.cycles.device = 'CPU' if mode == 'CPU' else 'GPU'
        os.environ['CYCLES_PHOTON_TEST_REPLICA'] = '1' if mode == 'CPU' else '0'
        # Match native mixed-device policy: reserve one host thread for the GPU.
        scene.render.threads_mode = 'FIXED'
        scene.render.threads = args.threads - 1 if mode == 'CPU' else args.threads
        assert photon_caustics_unavailable_reason(bpy.context) is None
        report['devices'] = [{'type': d.type, 'name': d.name} for d in devices]

    def case(name, mode):
        select(mode)
        os.environ['CYCLES_PHOTON_TEST_LABEL'] = name
        start = time.perf_counter()
        passes = render(args.output_dir, name)
        elapsed = time.perf_counter() - start
        report['cases'][name] = {'mode': mode, 'seconds': elapsed,
                                'photon_active': photon_caustics_inactive_reason(bpy.context) is None,
                                'native_budget_per_device': bpy.context.scene.cycles.samples,
                                'caustics_sum': float(passes['Caustics'].sum(dtype=np.float64))}
        check(name + '_finite', all(np.isfinite(value).all() for value in passes.values()))
        check(name + '_lpe_caustics', np.allclose(passes['Caustics'], passes['LPE_Caustic'],
                                                rtol=5e-5, atol=3e-6))
        check(name + '_lightgroup', np.allclose(passes['LPE_Total'], passes['Combined_HybridSource'],
                                               rtol=5e-5, atol=3e-6))
        return passes

    def compare(name):
        gpu = case(name + '_optix', 'OPTIX')
        cpu = case(name + '_cpu_replica_1', 'CPU')
        mixed = case(name + '_hybrid', 'HYBRID')
        for key in ('Combined', 'Caustics', 'LPE_Caustic', 'LPE_Total', 'Combined_HybridSource'):
            expected = (gpu[key] + cpu[key]) * .5
            error = float(np.abs(mixed[key] - expected).max())
            check(name + '_mean_' + key, np.allclose(mixed[key], expected, rtol=2e-4, atol=1e-5), error)
        check(name + '_positive', mixed['Caustics'].sum() > 0)
        return mixed

    scene, mirror, receiver, light, tree = fixture()
    compare('surface')
    scene.cycles.photon_caustics_update_interval = 3
    scene.cycles.photon_caustics_sampling_budget = 'INDEPENDENT'
    scene.cycles.samples = 11
    scene.cycles.photon_caustics_samples = 23
    compare('unequal_budgets')

    scene, mirror, receiver, light, tree = fixture(65)
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_min_samples = 8
    scene.cycles.adaptive_threshold = 1
    adaptive = case('independent_convergence', 'HYBRID')
    counts = adaptive['Debug Sample Count']
    check('native_stopped_photons_continued', float(counts.max()) < .9,
          [float(counts.min()), float(counts.max())])

    scene, mirror, receiver, light, tree = fixture(32)
    scene.render.use_motion_blur = True
    scene.render.motion_blur_shutter = 1
    scene.frame_set(2)
    stationary = case('stationary_shutter', 'HYBRID')
    for obj in (mirror, receiver, light, scene.camera):
        origin = obj.location.copy()
        for frame, delta in ((1, -3), (3, 3)):
            obj.location = origin + Vector((delta, 0, 0))
            obj.keyframe_insert(data_path='location', frame=frame)
        obj.location = origin
    scene.frame_set(2)
    moving = case('co_moving_shutter', 'HYBRID')
    check('coherent_motion', np.allclose(moving['Caustics'], stationary['Caustics'], rtol=.005, atol=2e-4),
          float(np.abs(moving['Caustics'] - stationary['Caustics']).max()))

    scene, mirror, receiver, light, tree = fixture(32)
    receiver.hide_render = True
    light.location.z = 4.5
    scene.cycles.photon_caustics_radius = .3
    scene.camera.location = (0, -5, 2)
    scene.camera.rotation_euler = Vector((0, 1, 0)).to_track_quat('-Z', 'Y').to_euler()
    scene.camera.data.ortho_scale = 3.5
    bpy.ops.mesh.primitive_cube_add(size=3, location=(0, 0, 2))
    medium = bpy.context.object
    mat = bpy.data.materials.new('Hybrid Heterogeneous Fog')
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    nodes.clear()
    scatter = nodes.new('ShaderNodeVolumeScatter')
    noise = nodes.new('ShaderNodeTexNoise')
    noise.inputs['Scale'].default_value = 2
    output = nodes.new('ShaderNodeOutputMaterial')
    mat.node_tree.links.new(noise.outputs['Fac'], scatter.inputs['Density'])
    mat.node_tree.links.new(scatter.outputs[0], output.inputs['Volume'])
    medium.data.materials.append(mat)
    scene.cycles.volume_bounces = 1
    single = case('texture_volume_single', 'HYBRID')
    scene.cycles.volume_bounces = 6
    multiple = case('texture_volume_multiple', 'HYBRID')
    check('volume_multiple_scatter', multiple['Caustics'].sum() > single['Caustics'].sum() > 0,
          float(multiple['Caustics'].sum() / max(single['Caustics'].sum(), 1e-12)))

    scene, mirror, receiver, light, tree = fixture(8)
    select('HYBRID')
    scene.render.use_persistent_data = True
    before = case('persistent_active', 'HYBRID')
    mirror.cycles.is_caustics_caster = False
    disabled = case('persistent_disabled', 'HYBRID')
    check('persistent_no_stale_photons', not np.any(disabled['Caustics']))
    mirror.cycles.is_caustics_caster = True
    after = case('persistent_restored', 'HYBRID')
    check('persistent_restore', np.allclose(before['Caustics'], after['Caustics'], rtol=2e-4, atol=1e-5))
    light.data.cycles.is_caustics_light = False
    disabled_light = case('persistent_light_disabled', 'HYBRID')
    check('persistent_no_stale_light', not np.any(disabled_light['Caustics']))
    light.data.cycles.is_caustics_light = True
    restored_light = case('persistent_light_restored', 'HYBRID')
    check('persistent_light_restore', np.allclose(before['Caustics'], restored_light['Caustics'],
                                                 rtol=2e-4, atol=1e-5))
    scene.render.use_persistent_data = False

    # Equal TOTAL camera-sample budgets; this is timing evidence, not an equal-error benchmark.
    scene, mirror, receiver, light, tree = fixture(32)
    scene.render.resolution_x = scene.render.resolution_y = 64
    scene.cycles.photon_caustics_count = 8192
    case('benchmark_warmup', 'HYBRID')
    gpu_times, hybrid_times = [], []
    for repeat in range(3):
        scene.cycles.samples = 64
        name = 'benchmark_optix_' + str(repeat)
        case(name, 'OPTIX')
        gpu_times.append(report['cases'][name]['seconds'])
        scene.cycles.samples = 32
        name = 'benchmark_hybrid_' + str(repeat)
        case(name, 'HYBRID')
        hybrid_times.append(report['cases'][name]['seconds'])
    report['benchmark'] = dict(resolution=[64, 64], photons_per_round=8192,
                               optix_samples=64, hybrid_samples_per_device=32,
                               hybrid_cpu_threads=args.threads - 1,
                               optix_seconds=gpu_times, hybrid_seconds=hybrid_times,
                               optix_median=statistics.median(gpu_times), hybrid_median=statistics.median(hybrid_times))

    os.environ['CYCLES_PHOTON_TEST_HYBRID'] = '0'
    check('default_policy_still_rejects_mixing', photon_caustics_unavailable_reason(bpy.context) ==
          'Use matching CUDA or OptiX GPUs without CPU')
    try:
        bpy.ops.render.render()
    except RuntimeError as exc:
        check('default_runtime_rejects_mixing', 'identical OptiX GPUs' in str(exc))
    else:
        raise AssertionError('Hybrid test bypass leaked into the default policy')
    os.environ['CYCLES_PHOTON_TEST_HYBRID'] = '1'
    scene.cycles.samples = 8
    recovered = case('after_policy_rejection', 'HYBRID')
    check('policy_rejection_recovers', recovered['Caustics'].sum() > 0)
    report['render_checks_passed'] = True
    save()
    print('Hybrid render checks passed; run --check-log to verify overlap', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--check-log', type=Path)
    parser.add_argument('--threads', type=int, default=8)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else sys.argv[1:])
    assert args.threads >= 2
    check_log(args) if args.check_log else run(args)
