# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Fixed-budget glass resize and LPE storage checks. Use --log cycles --log-level debug.

Pass the Blender log to --check-log after rendering. Use --motion with the
previous build's output as --reference to compare frame differences, including
the guide update and the moving blocker's return to its original position.
For a scaling run, use --single --rounds 4 --photons N. Keep radius, resolution,
blocker and LPE settings identical within a series. --legacy-log is solely for
checking a baseline binary without GPU capacity/replay counters.
Compare --no-lpe and --lpe-only to keep the same number of RGB outputs.
--shutter animates the caster during the actual shutter, unlike --motion.
Use --single --rounds 256 to exercise the 64-round OptiX reserve transition
and subsequent guide updates. Add --basic for a stable unguided control.
Use --motion --rounds 256 for the seven-frame temporal regression.
"""
import argparse
import json
from pathlib import Path
import re
import sys
import time
from types import SimpleNamespace


def run(args):
    import bpy
    import numpy as np
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from cycles_photon_caustics import configure_scene
    from cycles_sss_passes import read_passes
    from cycles_lpe_passes import item_input

    scene, _, _ = configure_scene(SimpleNamespace(
        device=args.device, samples=40, resolution=args.resolution, light_type='POINT'))
    scene.render.use_persistent_data = True
    scene.render.use_compositing = False
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    c = scene.cycles
    c.caustics_method = 'PHOTON'
    c.photon_caustics_count = args.photons
    assert c.photon_caustics_count == args.photons
    c.photon_caustics_update_interval = 1
    c.photon_caustics_separate_sampling = True
    c.photon_caustics_sampling_budget = 'SHARED'
    c.photon_cache_order = 'BEFORE'
    c.photon_caustics_radius = args.radius
    c.use_photon_guiding = not args.basic
    if args.basic:
        c.photon_caustics_footprint = 'DIFFERENTIAL'
    c.use_photon_adaptive_radius = False
    c.photon_reconstruction_filter = 'LEGACY'
    if args.motion or args.reconstruct:
        c.photon_caustics_footprint = 'DIFFERENTIAL'
        c.use_photon_adaptive_radius = True
        c.photon_reconstruction_method = 'ELLIPSE_COVERAGE'
        c.photon_reconstruction_filter = 'PATH_NORMAL'
        c.use_photon_beam_continuity = True
        c.use_photon_cell_statistics = True
        c.photon_reconstruction_pilot_scale = 2.0
        c.use_photon_neural_bandwidth = True
        c.use_photon_neighbor_selection = True
        c.samples = 36
    if args.single or (args.motion and args.rounds != 1):
        c.samples = args.rounds
        assert c.samples == args.rounds
    layer = bpy.context.view_layer
    layer.cycles.use_pass_caustics = not args.lpe_only
    caster = scene.objects['Glass Caster']
    if args.shutter:
        scene.render.use_motion_blur = True
        scene.render.motion_blur_shutter = 1.0
        for frame, x in ((1, -.16), (3, .16)):
            caster.location.x = x
            caster.keyframe_insert(data_path='location', frame=frame)
        scene.frame_set(2)
    # The emitter's target bounds track the glass scale. Change visibility separately
    # without touching the target, by covering part of the cone halfway to the glass.
    bpy.ops.mesh.primitive_plane_add(size=4, location=(-2.20, -.15, 2.5))
    blocker = bpy.context.object
    blocker.name = 'Opaque blocker'
    blocker.cycles.is_caustics_caster = False
    blocker.visible_camera = False
    tree = bpy.data.node_groups.new('Photon storage test', 'LPENodeTree')
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = scene.objects['Caustic Light']
    selected = tree.nodes.new('LPENodeObject')
    item_input(selected).default_value = caster
    tree.links.new(source.outputs['Total Light'], selected.inputs['Light Path'])
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.new('Caustic')
    tree.links.new(selected.outputs['Caustics'], item_input(output))
    report = dict(device=args.device, seed=c.seed, samples=c.samples, attempts=c.photon_caustics_count,
                  guiding=c.use_photon_guiding, resolution=args.resolution, radius=c.photon_caustics_radius,
                  footprint=c.photon_caustics_footprint, shutter=scene.render.use_motion_blur,
                  neural=c.use_photon_neural_bandwidth, caustics_pass=layer.cycles.use_pass_caustics,
                  cases={})
    args.output_dir.mkdir(parents=True, exist_ok=True)
    cases = [('large', 1, True), ('small', .2, True), ('blocked', 1, True),
             ('restored', 1, True), ('no_lpe', 1, False)]
    if args.motion:
        cases = [(f'frame{i}', 1, True) for i in range(7)]
    if args.single:
        cases = [('large' if args.unblocked else 'blocked', 1, not args.no_lpe)]
    previous = None
    temporal_failures = []
    for frame, (label, scale, lpe) in enumerate(cases):
        caster.scale = (scale,) * 3
        blocker.hide_render = label != 'blocked' and not args.motion
        if args.motion:
            scene.frame_set(frame + 1)
            blocker.location.x = -2.2 - .015 * min(frame, 6 - frame)
        layer.lpe_node_tree = tree if lpe else None
        print('ALLOCATION_BEGIN', label, flush=True)
        start = time.perf_counter()
        scene.render.filepath = str((args.output_dir / (label + '.exr')).resolve())
        result = bpy.ops.render.render(write_still=True)
        wall_seconds = time.perf_counter() - start
        assert 'FINISHED' in result, result
        passes = read_passes(scene.render.filepath)
        print('ALLOCATION_END', label, flush=True)
        image = passes['LPE_Caustic' if args.lpe_only else 'Caustics']
        assert ('Caustics' in passes) == (not args.lpe_only)
        assert ('LPE_Caustic' in passes) == lpe
        case = report['cases'][label] = dict(scale=scale, lpe=lpe, wall_seconds=wall_seconds,
                                             rgb_sum=float(image.sum(dtype=np.float64)),
                                             channels={key: value.shape[-1] for key, value in passes.items()})
        assert case['rgb_sum'] > 0
        if lpe and not args.lpe_only:
            case['lpe_max_error'] = float(np.abs(image - passes['LPE_Caustic']).max())
            np.testing.assert_allclose(image, passes['LPE_Caustic'], rtol=5e-5, atol=5e-6)
        if args.reference:
            reference = read_passes(args.reference / (label + '.exr'))
            for key in ('Caustics', 'Combined'):
                ref_key = 'LPE_Caustic' if key == 'Caustics' and key not in reference else key
                base = reference[ref_key].astype(np.float64)
                current = image if key == 'Caustics' else passes[key]
                error = np.abs(current - base).sum() / max(1e-20, np.abs(base).sum())
                case[key + '_reference_l1'] = float(error)
                if args.motion:
                    if not error < .003:
                        temporal_failures.append((label, key, float(error)))
                else:
                    assert error < .003, case
            if args.motion:
                # Real lighting changes cancel. Measure additional frame-to-frame
                # variation relative to the same motion, seed and total photon budget.
                old = reference['Caustics'].astype(np.float64)
                residual = image - old
                if previous is not None:
                    case['temporal_residual_l1'] = float(
                        np.abs(residual - previous).sum() / max(1e-20, np.abs(old).sum()))
                    if not case['temporal_residual_l1'] < .003:
                        temporal_failures.append((label, 'residual', case['temporal_residual_l1']))
                previous = residual
        if args.motion:
            np.save(args.output_dir / label, image)
            if frame >= 4:
                prior = np.load(args.output_dir / f'frame{6-frame}.npy')
                case['return_l1'] = float(np.abs(prior-image).sum() / np.abs(prior).sum())
                if not case['return_l1'] < .003:
                    temporal_failures.append((label, 'return', case['return_l1']))
        elif args.single:
            pass
        elif label == 'large':
            baseline = passes
        elif label == 'blocked':
            assert case['rgb_sum'] < report['cases']['large']['rgb_sum']
        elif scale == 1:
            for key in ('Caustics', 'Combined'):
                error = float(np.abs(passes[key] - baseline[key]).sum(dtype=np.float64) /
                              np.abs(baseline[key]).sum(dtype=np.float64))
                case[key + '_relative_l1'] = error
                assert error < .003, case
    # Preserve all frames and residuals for diagnosis even if one comparison fails.
    if args.motion:
        report['temporal_failures'] = temporal_failures
    (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf8')
    assert not temporal_failures, temporal_failures


def check_reserve(block, case, emitted, stored, slots, replays, optix, shutter):
    """Check actual completed maps, including the warmup boundary and overflow recovery."""
    plans = re.findall(r'reserve percent (\d+), next slots (\d+)', block)
    assert len(plans) == len(stored)
    fitted = {int(epoch) * 32 for epoch in re.findall(r'photon (?:area )?guiding: fitted epoch (\d+)', block)}
    motion = optix and shutter
    rebases = (3, 67) if motion else (0, 64)
    peak = 0
    changes = []
    for i, ((percent, pending), count, cap, budget) in enumerate(zip(plans, stored, slots, emitted)):
        percent, pending = int(percent), int(pending)
        expected = (50 if i < 64 else 30) if optix else 25
        assert percent == expected, (i + 1, percent, expected)

        def reserve(n):
            pages = (n * (100 + expected) + 25599) // 25600
            return min(budget, max(1, pages) * 256)

        assert cap <= budget and count <= cap
        if replays[i]:
            # These fixtures have no detector crossings or texture retries.
            assert replays[i] == 1 and cap == reserve(count), (i + 1, count, cap)
        if i and cap != slots[i - 1]:
            changes.append(i + 1)
            assert replays[i] or cap == int(plans[i - 1][1])
        peak = max(peak, count)
        # The first completed warmup and steady-state estimates must be applied even
        # if normal hysteresis would have kept an oversized allocation.
        rebase = optix and i in rebases
        review = rebase or (i + 1) % 4 == 0 or (not motion and (i == 0 or i in fitted))
        if rebase or pending:
            assert review
            assert pending == reserve(peak), (i + 1, pending, peak)
        if review:
            peak = 0
    case.update(reserve_percent=[int(p) for p, _ in plans], capacity_changes=changes)


def check_log(args):
    path = args.output_dir / 'report.json'
    report = json.loads(path.read_text(encoding='utf8'))
    log = args.check_log.read_text(encoding='utf8', errors='replace')
    for label, case in report['cases'].items():
        block = log.split('ALLOCATION_BEGIN ' + label)[1].split('ALLOCATION_END ' + label)[0]
        records = re.findall(
            r'photon caustics: emitted (\d+), stored (\d+), radius .*?round (\d+), .*?'
            r'LPE cache bytes (\d+).*?photon record bytes (\d+), photon auxiliary bytes (\d+)', block)
        assert len(records) == report['samples'], (label, len(records))
        emitted, stored, rounds, lpe, physical, auxiliary = zip(*(map(int, row) for row in records))
        assert list(rounds) == list(range(report['samples']))
        assert set(emitted) == {report['attempts']}
        assert all(bool(value) == (case['lpe'] or report.get('neural', False)) for value in lpe)
        if report.get('shutter'):
            assert 'Use Object Motion True' in block, 'Missing animated object in motion-blur test'
        if report['device'] == 'OPTIX' and not args.legacy_log:
            # The floor bounds the hash buckets only. A larger actual map can still grow.
            target = min(emitted[0], 65536)
            min_bytes = 4 * (1 << (2 * target - 1).bit_length())
            sizes = re.findall(r'Buffer allocate: photon_caustics_(?:query_)?hash, ([\d,]+) bytes', block)
            assert all(int(v.replace(',', '')) >= min_bytes for v in sizes)
            if args.single:
                assert sizes, 'Missing OptiX photon hash allocation in debug log'
        sizes = [a + b for a, b in zip(physical, auxiliary)]
        case['min_array_bytes'] = min(sizes)
        case['max_array_bytes'] = max(sizes)
        case['build_seconds'] = [float(t) for t in re.findall(r'scene revision \d+, build seconds ([\d.e+-]+)', block)]
        case['render_seconds'] = [float(t) for t in re.findall(r'Total render time: ([\d.e+-]+)', block)]
        if report['device'] != 'CPU' and not args.legacy_log:
            stats = re.findall(r'map slots (\d+), batch (\d+), sizing replays (\d+), '
                               r'attempted including replays (\d+)', block)
            assert len(stats) == len(records)
            slots, batches, replays, work = zip(*(map(int, row) for row in stats))
            assert all(n <= c <= b for n, c, b in zip(stored, slots, emitted))
            assert all(s > 0 and s <= e for s, e in zip(batches, emitted))
            assert all(w >= e * (1 + r) for w, e, r in zip(work, emitted, replays))
            case.update(map_slots=slots, batch=batches[0], replays=sum(replays),
                        executed_paths=sum(work), replay_rounds=[i + 1 for i, n in enumerate(replays) if n])
            check_reserve(block, case, emitted, stored, slots, replays,
                          report['device'] == 'OPTIX', report.get('shutter', False))
            if label == 'blocked' and emitted[0] >= 65536:
                assert max(slots) < emitted[0] // 2
        case.update(stored=stored, physical_bytes=physical[0], auxiliary_bytes=auxiliary[0],
                    fits=block.count('photon guiding: fitted epoch'),
                    lpe_bytes=lpe[0])
        print(label, 'stored', min(stored), max(stored), 'first', stored[0],
              'LPE bytes', lpe[0], 'replay rounds', case.get('replay_rounds'))
    if {'blocked', 'large'} <= report['cases'].keys():
        assert max(report['cases']['blocked']['stored'][:32]) < min(report['cases']['large']['stored'][:32])
    path.write_text(json.dumps(report, indent=2), encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='OPTIX')
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--reference', type=Path)
    parser.add_argument('--check-log', type=Path)
    parser.add_argument('--motion', action='store_true')
    parser.add_argument('--single', action='store_true')
    parser.add_argument('--rounds', type=int, default=1)
    parser.add_argument('--radius', type=float, default=.05)
    parser.add_argument('--resolution', type=int, default=48)
    parser.add_argument('--unblocked', action='store_true')
    outputs = parser.add_mutually_exclusive_group()
    outputs.add_argument('--no-lpe', action='store_true')
    outputs.add_argument('--lpe-only', action='store_true')
    parser.add_argument('--shutter', action='store_true')
    parser.add_argument('--reconstruct', action='store_true')
    parser.add_argument('--basic', action='store_true',
                        help='Differential footprint without emission guiding')
    parser.add_argument('--legacy-log', action='store_true')
    parser.add_argument('--photons', type=int, default=65536)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else sys.argv[1:])
    if args.single and args.motion:
        parser.error('--motion and --single are mutually exclusive')
    if not (args.single or args.motion) and args.rounds != 1:
        parser.error('--rounds requires --single or --motion')
    if not args.single and (args.unblocked or args.no_lpe or args.basic or
                            args.lpe_only or args.shutter or args.reconstruct):
        parser.error('Single-image controls require --single')
    check_log(args) if args.check_log else run(args)
