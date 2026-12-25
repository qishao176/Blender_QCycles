# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: Apache-2.0
"""Exercise actual Cycles viewport sessions, including destruction and recreation.

blender -b --factory-startup --python-exit-code 1 -P cycles_gaussian_surface_ipr.py -- \
    --device CUDA --output-dir DIR --cases ABCDEFGHIJ

For DLSS use --cases I --viewport-mode progressive|realtime. Progressive
requires CYCLES_DLSS_TEST_VIEWPORT_SAMPLE (the final spp) and
CYCLES_DLSS_TEST_VIEWPORT_RGBA (a new file in the output folder) at startup.

For --memory-guard, set QCYCLES_TEST_PHOTON_IPR_FREE_BYTES=8388608 for this
process only. The guard uses case A at 4 spp and 4096 photons per round.
"""

import json
import os
from pathlib import Path
import sys
import time
import traceback

import bpy
import _cycles
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_gaussian_surface_density import METHOD, fixture, image_errors, parse_args, stats


def check_memory_guard(scene, owner, display, capture, observations, base, restart):
    """Exhaust the test-only allocation budget, then rebuild in the same session."""
    def probe():
        return dict(work=list(_cycles.photon_viewport_probe(owner)), ready=_cycles.query_gpu_ready(owner))

    def check_valid(label):
        data = probe()
        observations[label].update(data)
        # completed updates, requested photons per update, total emitted and total stored.
        assert data['ready'] == 2 and data['work'][14:16] == [4, 4096], data
        emitted, stored = data['work'][22:24]
        assert emitted == 16384 and stored == observations['initial']['work'][23] > 0, data

    check_valid('restart' if restart else 'initial')
    if restart:
        return
    scene.cycles.photon_caustics_count = 1048576
    blank = capture('over_budget', blocked=True)
    observations['over_budget'].update(probe())
    assert not blank.any() and observations['over_budget']['ready'] == 0
    for _ in range(50):
        _cycles.viewport_debug_display(owner, display)
        state = _cycles.viewport_debug_state(owner)
        data = probe()
        assert not state['error'] and not state['sample'], state
        assert data['ready'] == 0 and data['work'][22:24] == [0, 0], data
        time.sleep(.015)
    observations['redraws'] = dict(redraws=50, **probe())
    scene.cycles.photon_caustics_count = 4096
    restored = capture('restored')
    check_valid('restored')
    difference = image_errors(restored, base)
    observations['restored']['vs_initial'] = difference
    assert restored.max() > 0 and difference['relative_l1'] < .001, difference


def viewport(args, case):
    ctx = bpy.context
    out = args.output_dir / case
    out.mkdir(parents=True, exist_ok=True)
    os.environ['CYCLES_PHOTON_TEST_PREVIEW_FILE'] = str(out / 'preview')
    method = 'PHOTON' if args.suite == 'regression' else METHOD
    scene, receiver, lights, chain = fixture(args, case, method, with_lpe=False, diagnostics=False)
    dlss = args.viewport_mode != 'native'
    progressive = args.viewport_mode == 'progressive'
    realtime = args.viewport_mode == 'realtime'
    scene.render.preview_pixel_size = '2' if dlss else '8'
    scene.cycles.preview_samples = args.samples
    scene.cycles.use_preview_adaptive_sampling = False
    scene.cycles.use_preview_denoising = dlss
    if dlss:
        assert args.device in {'CUDA', 'OPTIX'}
        assert ctx.preferences.addons['cycles'].preferences.has_dlss_gpu_devices()
        scene.cycles.preview_denoiser = 'DLSS'
        scene.cycles.dlss_progressive = progressive
        scene.cycles.dlss_preview_density = 50
        scene.cycles.preview_denoising_upscale_quality = 'QUALITY'
        scene.cycles.dlss_reduce_navigation = False
        if progressive:
            assert int(os.environ['CYCLES_DLSS_TEST_VIEWPORT_SAMPLE']) == args.samples
            readback = Path(os.environ['CYCLES_DLSS_TEST_VIEWPORT_RGBA'])
            assert readback.parent.resolve() == args.output_dir.resolve()
            assert not readback.exists(), 'Unexpected existing viewport readback'
    area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    space = area.spaces.active
    space.camera = scene.camera
    space.shading.use_scene_lights_render = space.shading.use_scene_world_render = True
    space.shading.cycles.render_pass = 'COMBINED' if dlss else 'CAUSTICS'
    rv = space.region_3d
    rv.view_perspective = 'CAMERA'
    rv.view_camera_offset = (0, 0)
    rv.view_camera_zoom = 0
    ctx.view_layer.update()
    # Headless mode lacks the GL context for RegionView3D.update(). Align the
    # complete scene with the existing view without changing relative transforms.
    transform = rv.view_matrix.inverted() @ scene.camera.matrix_world.inverted()
    for obj in scene.objects:
        if not obj.parent:
            obj.matrix_world = transform @ obj.matrix_world
    ctx.view_layer.update()
    np.testing.assert_allclose(rv.view_matrix, scene.camera.matrix_world.inverted(), atol=1e-5)
    observations = {}
    errors = []

    class GaussianViewport(bpy.types.RenderEngine):
        bl_idname = 'CYCLES_TEST_GAUSSIAN_SURFACE'
        bl_label = 'Headless Gaussian surface viewport'

        def render(self, _):
            def session(restart):
                owner = _cycles.create(self.as_pointer(), ctx.preferences.as_pointer(),
                                       bpy.data.as_pointer(), area.id_data.as_pointer(),
                                       region.as_pointer(), space.as_pointer(), rv.as_pointer(), False)
                try:
                    _cycles.reset(owner, bpy.data.as_pointer(), graph.as_pointer())
                    display = _cycles.viewport_debug_display(owner)

                    def capture(label, *, blocked=False):
                        if restart and label != 'restart':
                            label = 'repeat_' + label
                        before = _cycles.viewport_debug_state(owner)['resets']
                        shown_before = _cycles.viewport_debug_display(owner, display)['updates']

                        def sync_updated_ids(_, evaluated):
                            if evaluated.as_pointer() == graph.as_pointer():
                                _cycles.sync(owner, graph.as_pointer())

                        start = time.monotonic()
                        print('GSD_BEGIN', case, label, flush=True)
                        scene.update_tag()
                        bpy.app.handlers.depsgraph_update_post.append(sync_updated_ids)
                        try:
                            graph.update()
                        finally:
                            bpy.app.handlers.depsgraph_update_post.remove(sync_updated_ids)
                        while True:
                            state = _cycles.viewport_debug_state(owner)
                            assert not state['error'], state
                            shown = _cycles.viewport_debug_display(owner, display)
                            if (blocked and state['resets'] > before and time.monotonic() - start > 1 and
                                    not _cycles.query_gpu_ready(owner) and not _cycles.photon_viewport_probe(owner)[22]):
                                break
                            if (state['resets'] > before and state['progress'] == 1 and
                                    state['sample'] >= args.samples and shown['updates'] > shown_before):
                                break
                            if time.monotonic() - start > (1800 if not before else 90):
                                raise RuntimeError((label, state, shown, before, shown_before))
                            if state['resets'] <= before:
                                _cycles.sync(owner, graph.as_pointer())
                            time.sleep(.01)
                        elapsed = time.monotonic() - start
                        print('GSD_END', case, label, elapsed, flush=True)
                        assert state['device'].upper() == args.device, state
                        assert state['native_pass'].lower() == ('combined' if dlss else 'caustics'), state
                        w, h = shown['texture_size']
                        raw = _cycles.viewport_debug_display(owner, display, True)
                        rgb = np.frombuffer(raw, np.float16).reshape(h, w, 4)[::-1, :, :3].astype(np.float32)
                        assert np.isfinite(rgb).all()
                        print('IPR', case, label, w, h, state, stats(rgb), flush=True)
                        np.save(out / (label + '.npy'), rgb)
                        observations[label] = {'state': state, 'seconds': elapsed,
                                               'updates': shown['updates'] - shown_before, **stats(rgb)}
                        if progressive:
                            rgba = np.fromfile(readback, np.float32).reshape(-1, 4)
                            assert np.isfinite(rgba).all() and rgba[:, :3].max() > 0
                            assert len(rgba) == w * h, (w, h, rgba.shape)
                            readback.replace(out / (label + '.rgba'))
                            pixels = rgba[:, :3].reshape(h, w, 3)[::-1]
                            observations[label]['ngx'] = stats(pixels)
                            diff = image_errors(rgb, pixels)
                            observations[label]['display_vs_ngx'] = diff
                            print('GSD_DLSS_DISPLAY', label, diff, flush=True)
                            assert diff['relative_l1'] < .001, diff
                        return rgb

                    base = capture('restart' if restart else 'initial')
                    if case != 'H':
                        assert base.max() > 0, case
                    else:
                        assert not base.any(), case
                    if args.memory_guard:
                        check_memory_guard(scene, owner, display, capture, observations, base, restart)
                    if case == 'I' and (not restart or dlss):
                        rv.view_camera_zoom = 18
                        moved = capture('camera')
                        rv.view_camera_zoom = 0
                        pos = chain[0].location.copy()
                        chain[0].location += transform.to_3x3().col[0] * .25
                        glass = capture('glass')
                        chain[0].location = pos
                        lights[0].data.energy *= .5
                        half = capture('light')
                        lights[0].data.energy *= 2
                        tree = receiver.data.materials[0].node_tree
                        color = next(n for n in tree.nodes if n.type == 'BSDF_DIFFUSE').inputs['Color']
                        color.default_value = (.325, .325, .325, 1)
                        material = capture('material')
                        color.default_value = (.65, .65, .65, 1)
                        scene.frame_current = 2
                        frame = capture('frame')
                        scene.frame_current = 1
                        restored = capture('restored')
                        changes = [('camera', moved), ('glass', glass), ('light', half),
                                   ('material', material), ('frame', frame), ('restored', restored)]
                        if dlss and method == METHOD:
                            # Change the reconstruction in-place without recreating the viewport.
                            c = scene.cycles
                            c.gaussian_surface_support = args.support * 2
                            changes.append(('wide', capture('wide')))
                            c.gaussian_surface_neighbors = 24 if args.neighbors != 24 else 16
                            changes.append(('neighbors', capture('neighbors')))
                            c.photon_caustics_footprint = 'DIFFERENTIAL'
                            changes.append(('ellipse', capture('ellipse')))
                            c.photon_caustics_footprint = 'FIXED'
                            changes.append(('fixed', capture('fixed')))
                            c.gaussian_surface_support = args.support
                            c.gaussian_surface_neighbors = args.neighbors
                            c.photon_caustics_footprint = METHOD
                            changes.append(('reenabled', capture('reenabled')))
                        if method == METHOD:
                            # Even with an unchanged camera, changing ray precision must refresh
                            # the light paths. Toggling back must not reuse the intervening map.
                            assert not scene.cycles.use_far_origin_precision
                            scene.cycles.use_far_origin_precision = True
                            changes.append(('precision_on', capture('precision_on')))
                            scene.cycles.use_far_origin_precision = False
                            changes.append(('precision_off', capture('precision_off')))
                        for key, array in changes:
                            obs = observations['repeat_' + key if restart else key]
                            obs['vs_initial'] = image_errors(array, base)
                            if restart:
                                # Compare identical edit and jitter sequences on independent sessions.
                                previous = np.load(out / (key + '.npy'))
                                obs['replay'] = image_errors(array, previous)
                                print('GSD_DLSS_REPLAY', key, obs['replay'], flush=True)
                                assert obs['replay']['relative_l1'] < .01, (key, obs['replay'])
                        assert observations['camera']['vs_initial']['relative_l1'] > (.01 if dlss else .1)
                        assert observations['glass']['vs_initial']['relative_l1'] > (.01 if dlss else .1)
                        for label in ('light', 'material'):
                            ratio = observations[label]['sum'] / observations['initial']['sum']
                            assert abs(ratio - .5) < (.05 if dlss else .002), (label, ratio)
                        if dlss and method == METHOD:
                            key = 'repeat_reenabled' if restart else 'reenabled'
                            recovered = observations[key]['vs_initial']
                            print('GSD_DLSS_REENABLED', key, recovered, flush=True)
                            # Realtime changes the seed with every camera jitter. Resetting NGX
                            # does not rewind this stream. Compare energy to cold start, and
                            # compare pixels at the identical point of the replayed sequence.
                            assert abs(recovered['energy_relative_error']) < .01, recovered
                            if progressive:
                                assert recovered['relative_l1'] < .01, recovered
                            if restart:
                                assert observations[key]['replay']['relative_l1'] < .001, observations[key]
                        if method == METHOD and not dlss:
                            assert observations['precision_off']['vs_initial']['relative_l1'] < .001
                        restored_error = observations['repeat_restored' if restart else 'restored']['vs_initial']
                        if realtime:
                            assert abs(restored_error['energy_relative_error']) < .01, restored_error
                        else:
                            assert restored_error['relative_l1'] < (.01 if dlss else .001), restored_error
                    return base
                finally:
                    _cycles.free(owner)

            try:
                initial = session(False)
                repeated = session(True)
                comparison = image_errors(repeated, initial)
                assert comparison['relative_l1'] is None or comparison['relative_l1'] < .001
                (out / 'ipr.json').write_text(json.dumps(
                    {'method': method, 'device': args.device, 'case': case, 'mode': args.viewport_mode,
                     'restart_error': comparison,
                     'measurements': observations}, indent=2), encoding='utf-8')
                print('IPR_RESTART', case, comparison, flush=True)
            except Exception:
                errors.append(traceback.format_exc())
            result = self.begin_result(0, 0, 32, 32)
            self.end_result(result)

    bpy.utils.register_class(GaussianViewport)
    try:
        scene.render.engine = GaussianViewport.bl_idname
        graph = ctx.evaluated_depsgraph_get()
        bpy.ops.render.render()
        assert not errors, '\n'.join(errors)
        assert 'restart' in observations
    finally:
        scene.render.engine = 'CYCLES'
        bpy.utils.unregister_class(GaussianViewport)


if __name__ == '__main__':
    options = parse_args(viewport=True)
    if options.memory_guard:
        assert os.environ.get('QCYCLES_TEST_PHOTON_IPR_FREE_BYTES') == '8388608'
        assert options.device in {'CUDA', 'OPTIX'} and options.viewport_mode == 'native'
        assert options.suite != 'regression' and options.cases in {'', 'A'}
        options.cases = 'A'
        options.samples, options.photons, options.interval = 4, 4096, 1
    for selected in options.cases or 'I':
        viewport(options, selected)
    print('GAUSSIAN_VIEWPORT_PASSED', options.device, flush=True)
