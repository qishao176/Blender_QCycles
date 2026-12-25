# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise short independent GPU batches on a real background IPR session."""
import argparse
import json
import os
from pathlib import Path
import sys
import time
import traceback
from types import SimpleNamespace

import bpy
import numpy as np
import _cycles
from cycles import engine, lpe_query

parser = argparse.ArgumentParser()
parser.add_argument('--device', choices=('OPTIX', 'CUDA'), default='OPTIX')
parser.add_argument('--output-dir', type=Path, required=True)
parser.add_argument('--photon-scene', action='store_true')
parser.add_argument('--lt-scene', action='store_true')
parser.add_argument('--photon-interval', type=int)
parser.add_argument('--dlss', choices=('progressive', 'realtime'))
parser.add_argument('--visibility', action='store_true')
parser.add_argument('--viewport-lighting', choices=('SCENE', 'LIGHTS_OFF', 'STUDIO'), default='SCENE')
args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
args.output_dir.mkdir(parents=True, exist_ok=True)
os.environ['CYCLES_PHOTON_TEST_PREVIEW_FILE'] = str(args.output_dir / 'query_ipr_display')
scene = bpy.context.scene
if args.visibility:
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete()
    scene.world = None
    bpy.ops.mesh.primitive_plane_add(size=100)
    card = bpy.context.object
    card.data.materials.append(bpy.data.materials.new('Matte receiver'))
    if args.viewport_lighting == 'STUDIO':
        card.hide_set(True)
        card.hide_render = True
    bpy.ops.object.camera_add(location=(0, 0, 5))
    scene.camera = bpy.context.object
    scene.camera.data.type = 'ORTHO'
    scene.camera.data.ortho_scale = 4
    for name in ('Visible sun', 'Hidden sun'):
        bpy.ops.object.light_add(type='SUN')
        lamp = bpy.context.object
        lamp.name = name
        lamp.data.energy = 2
    lamp.hide_set(True)
if args.photon_interval:
    scene.cycles.photon_caustics_update_interval = args.photon_interval
scene.render.preview_pixel_size = '4'
scene.cycles.preview_samples = 4 if args.photon_scene or args.visibility else 256
if args.lt_scene:
    assert scene.cycles.caustics_method == 'LIGHT_TRACING'
    scene.cycles.preview_samples = 4
    scene.cycles.light_tracing_preview_paths = 16384
scene.cycles.use_preview_denoising = bool(args.dlss)
if args.dlss:
    assert args.photon_scene
    scene.render.preview_pixel_size = '2'
    scene.cycles.preview_denoiser = 'DLSS'
    scene.cycles.dlss_progressive = args.dlss == 'progressive'
    scene.cycles.dlss_preview_density = 50
    scene.cycles.preview_denoising_upscale_quality = 'QUALITY'
    scene.cycles.dlss_reduce_navigation = False
# The headless scheduler can render the remaining budget in a single batch.
# Native convergence checks provide actual intermediate boundaries like an interactive display.
scene.cycles.use_preview_adaptive_sampling = not args.dlss
scene.cycles.preview_adaptive_min_samples = 16
scene.cycles.preview_adaptive_threshold = .0001
if not args.photon_scene:
    scene.render.resolution_x = scene.render.resolution_y = 32
scene.render.use_compositing = False
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type = args.device
prefs.get_device_list(args.device)
for entry in prefs.devices:
    entry.use = entry.type == args.device
scene.cycles.device = 'GPU'
view = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
space = view.spaces.active
space.shading.type = 'RENDERED'
space.region_3d.view_perspective = 'CAMERA'
if args.visibility:
    space.shading.use_scene_lights_render = args.viewport_lighting == 'SCENE'
    space.shading.use_scene_world_render = args.viewport_lighting != 'STUDIO'
    if args.viewport_lighting == 'STUDIO':
        # A uniform HDRI isolates environment lighting from differences between
        # the headless test viewport's projection and the offline camera.
        path = args.output_dir / 'query_studio.exr'
        hdr = bpy.data.images.new('Query studio', width=16, height=8, float_buffer=True)
        hdr.pixels.foreach_set(np.tile(np.float32([.035, .18, .72, 1.]), 16 * 8))
        hdr.filepath_raw, hdr.file_format = str(path), 'OPEN_EXR'
        hdr.save()
        studio = bpy.context.preferences.studio_lights.load(str(path), 'WORLD')
        space.shading.studio_light = studio.name
        space.shading.studiolight_rotate_z = .7
        space.shading.studiolight_intensity = 1.75
        space.shading.studiolight_background_alpha = .8
region = next(r for r in view.regions if r.type == 'WINDOW')
key = lpe_query.target_id(bpy.context.window, view, region)
report = {}

def cpu_lighting_reference():
    ctx = bpy.context
    query = lpe_query.Query()
    try:
        with ctx.temp_override(area=view, region=region):
            props = lpe_query.settings(ctx)
            props.samples, props.visibility = 4, 'VIEWPORT'
            lpe_query._runtime.rect = ((.49, .49), (.51, .51))
            job = lpe_query.build_request(ctx, view, region)
            job['threads'] = 2
            query.launch_cpu(ctx, job)
        assert query.process.wait(timeout=60) == 0, (Path(query.folder.name)/'worker.log').read_text()
        with np.load(query.request['output']) as packet:
            meta = json.loads(str(packet['meta']))
            assert meta['done']
            return packet['images'][0, :, :, :3].mean(axis=(0, 1))
    finally:
        query.clear(False)


cpu_reference = cpu_lighting_reference() if args.visibility and args.viewport_lighting != 'SCENE' else None


def check_visibility_ipr(owner, dims, deadline):
    from unittest.mock import patch
    ctx = bpy.context
    props = lpe_query.settings(ctx)
    props.device, props.samples = 'GPU', 4
    lpe_query._runtime.target = key
    lpe_query._runtime.rect = ((.49, .49), (.51, .51))
    engine.register_query_viewport(SimpleNamespace(session=owner), ctx)
    assert engine._query_viewports[key][3]
    last_preview = None
    def sample(mode, expect_gpu):
        nonlocal last_preview
        props.visibility = mode
        job = lpe_query.build_request(ctx, view, region)
        assert job['visibility'] == mode and job['frame_size'] == dims
        query = lpe_query.Query()
        with patch.object(query, 'launch_cpu') as fallback:
            query.launch(ctx, job)
            assert bool(query.gpu) == expect_gpu, (mode, query.backend)
            if not expect_gpu:
                fallback.assert_called_once()
                return
        try:
            runner = query.gpu
            while not query.meta.get('done'):
                error = runner.step(query, ctx, job)
                assert not error and time.monotonic() < deadline, error
                time.sleep(.005)
            lights = {vertex[1] for row in query.meta['rows'] for vertex in row['path']
                      if vertex[0] == 'LIGHT'}
            assert lights == ({'Visible sun'} if args.viewport_lighting == 'SCENE' else set()), (mode, lights)
            last_preview = runner.film.packet(True)[1][0, :, :, :3].mean(axis=(0, 1))
            return runner.film.beauty.copy()
        finally:
            query.stop()
    viewport = sample('VIEWPORT', True)
    sample('RENDER', False)
    if cpu_reference is not None:
        np.testing.assert_allclose(last_preview, cpu_reference, rtol=0, atol=1)
        if args.viewport_lighting == 'STUDIO':
            assert np.max(cpu_reference) > 10, cpu_reference
        else:
            assert np.max(cpu_reference) == 0, cpu_reference
        report.update(query_samples=4, estimated_bytes=0, lighting=args.viewport_lighting,
                      cpu_rgb=cpu_reference.tolist(), gpu_rgb=last_preview.tolist())
        return
    bpy.data.objects['Hidden sun'].hide_render = True
    rendered = sample('RENDER', True)
    np.testing.assert_allclose(viewport, rendered, rtol=2e-6, atol=1e-7)
    job = lpe_query.build_request(ctx, view, region)
    query = lpe_query.Query()
    try:
        with patch.object(query, 'launch_cpu') as fallback:
            query.launch(ctx, job)
            assert query.gpu and query.gpu.submit(query, job) is None
            bpy.data.objects['Hidden sun'].hide_render = False
            while query.gpu:
                assert time.monotonic() < deadline
                query.advance_gpu(ctx, job)
                time.sleep(.005)
            fallback.assert_called_once()
            assert not query.meta and query.reason == 'Scene or projection requires the CPU query', query.reason
    finally:
        query.stop()
    report.update(query_samples=4, estimated_bytes=0, visibility_modes=True, lights=['Visible sun'],
                  visibility_rgb_max_error=float(np.max(np.abs(viewport - rendered))),
                  first_batch_visibility_rechecked=True)


def check_tiled_photons(owner, spec, deadline):
    from cycles.lpe_query_worker import QueryFilm
    fx, fy = spec['rect'][:2]
    width, height = spec['frame_size']
    # Four spatial tiles per sample packet. The raw requests are one-shot references.
    job = dict(spec, rect=(min(fx, width-64), min(fy, height-16), 64, 16), samples=3)
    baseline = _cycles.viewport_debug_state(owner)['allocated_bytes']
    rt = lpe_query.Query()
    rt.launch(bpy.context, job)
    rt.show_packet = lambda meta, images: setattr(rt, 'meta', meta)
    runner = rt.gpu
    try:
        while not rt.meta.get('done'):
            error = runner.step(rt, bpy.context, job)
            assert not error and time.monotonic() < deadline, error
            time.sleep(.003)
        batches = list(lpe_query.query_batches(job))
        rounds = 1 + (job['samples'] - 1) // job['photon_interval']
        assert runner.photon_builds == rounds, (runner.photon_builds, rounds)
        assert runner.photon_reuses == len(batches) - rounds, (runner.photon_reuses, batches)
        ref = QueryFilm(job, scene)
        for x, y, w, h, start, count in batches:
            ticket = _cycles.query_gpu_submit(owner, job['frame_size'], (x, y, w, h), start, count)
            packet = _cycles.query_gpu_poll(ticket)
            while packet is None:
                assert time.monotonic() < deadline
                time.sleep(.003)
                packet = _cycles.query_gpu_poll(ticket)
            error, _, _, data = packet
            assert not error, error
            ref.add(data)
        # Compare each pixel of both light families and each captured path.
        family_error = [0., 0.]
        energy = [0., 0.]
        for key in runner.film.routes.keys() | ref.routes.keys():
            actual, expected = runner.film.routes.get(key, {}), ref.routes.get(key, {})
            family = int(key[1])
            for px in actual.keys() | expected.keys():
                base = expected.get(px, 0.)
                family_error[family] += np.abs(actual.get(px, 0.) - base).sum()
                energy[family] += np.abs(base).sum()
        relative = [float(e / max(1e-12, v)) for e, v in zip(family_error, energy)]
        assert min(energy) > 0 and max(relative) < .01, (energy, relative)
        assert np.allclose(runner.film.beauty, ref.beauty, atol=1e-4, rtol=.01)
        report['tiled'] = dict(batches=len(batches), builds=runner.photon_builds,
                               reused=runner.photon_reuses, interval=job['photon_interval'],
                               family_rgb_error=relative)
    finally:
        rt.stop()

    # Clear while a multi-tile map is still live. The UI may disappear while IPR is idle.
    rt = lpe_query.Query()
    rt.launch(bpy.context, job)
    runner = rt.gpu
    try:
        assert runner.submit(rt, job) is None
        packet = _cycles.query_gpu_poll(runner.ticket, True)
        while packet is None:
            assert time.monotonic() < deadline
            time.sleep(.003)
            packet = _cycles.query_gpu_poll(runner.ticket, True)
        assert not packet[0] and packet[4] == 1
        assert _cycles.viewport_debug_state(owner)['allocated_bytes'] > baseline
    finally:
        rt.stop()
    while _cycles.viewport_debug_state(owner)['allocated_bytes'] != baseline:
        assert time.monotonic() < deadline, 'Stopped query retained device allocations'
        time.sleep(.005)
    report['tiled']['stop_released_workspace'] = True


def check_photon_ipr(owner, display, dims, deadline):
    assert scene.cycles.caustics_method == 'PHOTON'
    authored = (scene.cycles.photon_cache_order, scene.cycles.photon_caustics_sampling_budget,
                scene.cycles.photon_caustics_separate_sampling, scene.cycles.photon_caustics_samples)
    assert authored[2], authored
    before = _cycles.viewport_debug_state(owner)
    print('Resident photon viewport ready', before['sample'], dims, flush=True)
    texture = _cycles.viewport_debug_display(owner, display)
    w, h = dims
    lpe_query._runtime.target = key
    engine.register_query_viewport(SimpleNamespace(session=owner), bpy.context)
    assert engine._query_viewports[key][0] == owner and lpe_query.detected_gpu_ipr(bpy.context) == 2, (
        engine._query_viewports[key], space.shading.type, scene.cycles.preview_pause, before)
    if args.dlss:
        # Match the real UI selection on the input raster. A query submitted
        # on the displayed texture can otherwise retry forever during upscale.
        ctx = bpy.context
        output = dims
        dims = lpe_query.viewport_resolution(ctx, region)
        assert _cycles.query_gpu_input_size(owner) == dims
        assert all(a < b for a, b in zip(dims, output)), (dims, output)
        props = lpe_query.settings(ctx)
        props.samples, props.limit, props.visibility = 4, 10, 'VIEWPORT'
        lpe_query._runtime.rect = ((.47, .46), (.54, .53))
        props.device = 'CPU'
        cpu = lpe_query.build_request(ctx, view, region)
        assert cpu['frame_size'] == output
        props.device = 'GPU'
        gpu = lpe_query.build_request(ctx, view, region)
        assert gpu['frame_size'] == dims and lpe_query.compatible_viewport(ctx, gpu) == owner
        report['dlss'] = dict(mode=args.dlss, input=dims, output=output,
                              cpu_selection=cpu['rect'], gpu_selection=gpu['rect'])
        w, h = dims
    found = False
    for fx, fy in ((.5,.5), (.58,.43), (.65,.35), (.4,.4), (.47,.25), (.52,.60), (.75,.3)):
        job = dict(rect=(int(w*fx)-4, int(h*fy)-4, 8, 8), frame_size=dims,
                   scene=scene.name, layer=bpy.context.view_layer.name, samples=4, limit=10,
                   device='GPU', view={}, photon_interval=scene.cycles.photon_caustics_update_interval)
        if args.dlss:
            x, y, dx, dy = job['rect']
            lpe_query._runtime.rect = ((x / w, y / h), ((x + dx) / w, (y + dy) / h))
            ui_job = lpe_query.build_request(bpy.context, view, region)
            assert ui_job['rect'] == job['rect'] and ui_job['frame_size'] == dims, ui_job
            job = ui_job
        rt = lpe_query.Query()
        rt.launch(bpy.context, job)
        assert rt.gpu and rt.backend == 'GPU' and rt.process is None
        runner = rt.gpu
        packets = []
        first_families = set()
        def publish(meta, images):
            if not packets:
                first_families.update(bool(photon) for (_, photon), pixels in runner.film.routes.items()
                                      if any(value.sum() > 0 for value in pixels.values()))
            rt.meta = meta
            packets.append(meta['samples'])
        rt.show_packet = publish
        try:
            while not rt.meta.get('done'):
                error = runner.step(rt, bpy.context, job)
                assert not error and time.monotonic() < deadline, (error, job, rt.meta)
                time.sleep(.005)
            film = runner.film
            print('Completed GPU query crop', job['rect'], packets, first_families, flush=True)
            assert packets[0] == [1., 1.] and packets[-1] == [4., 4.], packets
            # A private combined film, independent route reconstruction and separate family counts.
            summed = np.zeros_like(film.beauty[0])
            photon_energy = regular_energy = 0.
            for (route, photon), values in film.routes.items():
                if photon:
                    assert any(vertex[3] & 256 for vertex in route) and route[0][0] in {'LIGHT', 'WORLD'}, route
                for pixel, value in values.items():
                    summed[pixel] += value
                    if photon:
                        photon_energy += value.sum()
                    else:
                        regular_energy += value.sum()
            if first_families == {False, True} and photon_energy > 0 and regular_energy > 0:
                # The monkey's artistic indirect clamp can differ from per-route estimates.
                rgb = film.beauty.sum(axis=0)
                residual = float(np.abs(summed - rgb).sum() / max(1e-12, rgb.sum()))
                report.update(query_samples=4, query_backend=rt.backend, packets=packets,
                              roi=job['rect'], photon_energy=float(photon_energy), native_energy=float(regular_energy),
                              first_packet_has_both=True, path_residual=residual, estimated_bytes=rt.gpu_bytes, rows=rt.meta['rows'])
                # Repeat the same private seed and crop, with event grouping enabled.
                # Compare every linear RGB pixel independently of ranking and display transforms.
                from collections import defaultdict
                def grouped_images(result):
                    by_route = defaultdict(lambda: np.zeros_like(result.beauty[0]))
                    for (route, photon), pixels in result.routes.items():
                        key = tuple((kind, name, mat, obj) for kind, name, mat, _, obj in route)
                        for px, rgb in pixels.items():
                            by_route[key][px] += rgb
                    return by_route
                expected = grouped_images(film)
                modes = []
                for total in (True, False, False, True):
                    trial = lpe_query.Query()
                    spec = dict(job, total_light=total)
                    trial.launch(bpy.context, spec)
                    trial.show_packet = lambda meta, images: setattr(trial, 'meta', meta)
                    start_time = time.perf_counter()
                    try:
                        while not trial.meta.get('done'):
                            error = trial.gpu.step(trial, bpy.context, spec)
                            assert not error and time.monotonic() < deadline, (error, spec)
                            time.sleep(.005)
                        elapsed = time.perf_counter() - start_time
                        actual = grouped_images(trial.gpu.film)
                        difference = sum(np.abs(expected[k] - actual[k]).sum() for k in set(expected) | set(actual))
                        energy = sum(np.abs(v).sum() for v in expected.values())
                        assert energy > 0 and difference / energy < .01, (total, difference / energy)
                        if total:
                            assert all(v[3] == 0 for route, _ in trial.gpu.film.routes for v in route)
                        modes.append(dict(total_light=total, seconds=elapsed, rows=trial.meta['candidates'],
                                          rgb_error=float(difference / energy)))
                    finally:
                        trial.stop()
                report['modes'] = modes
                check_tiled_photons(owner, job, deadline)
                found = True
                break
        finally:
            rt.stop()
    assert found, 'No positive photon and ordinary contributions in the probed scene regions'
    after = _cycles.viewport_debug_state(owner)
    assert before['allocated_bytes'] == after['allocated_bytes'] and before['resets'] == after['resets'], (before, after)
    assert texture['checksum'] == _cycles.viewport_debug_display(owner, display)['checksum']
    assert authored == (scene.cycles.photon_cache_order, scene.cycles.photon_caustics_sampling_budget,
                        scene.cycles.photon_caustics_separate_sampling, scene.cycles.photon_caustics_samples)
    report['viewport_bytes'] = before['allocated_bytes']
    print('Joint photon and regular query', report, flush=True)


class QueryIPR(bpy.types.RenderEngine):
    bl_idname = 'CYCLES_QUERY_IPR_TEST'
    bl_label = 'Headless contribution query'

    def view_draw(self, context, depsgraph):
        # RNA exposes RENDERED shading only for engines with a viewport draw callback.
        pass

    def render(self, _):
        dg = graph
        print("Starting resident IPR", flush=True)
        owner = runner = None
        try:
            owner = _cycles.create(self.as_pointer(), prefs_root, bpy.data.as_pointer(), view.id_data.as_pointer(),
                                   region.as_pointer(), space.as_pointer(), space.region_3d.as_pointer(), False)
            _cycles.reset(owner, bpy.data.as_pointer(), dg.as_pointer())
            display = _cycles.viewport_debug_display(owner)
            dg.update()
            assert _cycles.sync(owner, dg.as_pointer()) is None
            deadline = time.monotonic() + 600
            follow = None
            received_at = None
            first_sample = None
            dims = lpe_query.viewport_resolution(bpy.context, region, gpu=False)
            last_log = time.monotonic()
            while True:
                state = _cycles.viewport_debug_state(owner)
                shown = _cycles.viewport_debug_display(owner, display)
                assert not state['error'] and time.monotonic() < deadline, (state, shown)
                if not state['resets']:
                    assert _cycles.sync(owner, dg.as_pointer()) is None
                    dg.update()
                if args.lt_scene:
                    if state['progress'] != 1 or shown['texture_size'] != dims:
                        time.sleep(.01)
                        continue
                    w, h = dims
                    rect = (w // 2 - 20, h // 2 - 20, 40, 40)
                    ticket = _cycles.query_gpu_submit(owner, dims, rect, 0, 2)
                    packet = _cycles.query_gpu_poll(ticket)
                    while packet is None:
                        assert time.monotonic() < deadline
                        time.sleep(.01)
                        packet = _cycles.query_gpu_poll(ticket)
                    error, _, size, data = packet
                    assert not error, error
                    paths = [path for path, photon, entries in data[0]
                             if not photon and entries and any(v[2] > 0 and v[2] & 256 for v in path)]
                    print('LT_IPR', paths[:3], flush=True)
                    assert paths and all(not (path[0][2] & 256) for path in paths)
                    report.update(query_samples=2, estimated_bytes=size, lt_paths=len(paths))
                    return
                if args.visibility:
                    if state['progress'] == 1 and shown['texture_size'] == dims:
                        with bpy.context.temp_override(window=bpy.context.window, area=view, region=region):
                            check_visibility_ipr(owner, dims, deadline)
                        return
                    time.sleep(.01)
                    continue
                if args.photon_scene:
                    if time.monotonic() - last_log >= 30:
                        print('Viewport progress', state['sample'], state['progress'], shown['texture_size'], flush=True)
                        last_log = time.monotonic()
                    # A coarse viewport stage can report 100% while the final
                    # resolution has published just its first sample. Measure
                    # allocation deltas only after the requested samples finish.
                    if (state['progress'] == 1 and state['sample'] >= scene.cycles.preview_samples and
                            shown['texture_size'] == dims):
                        with bpy.context.temp_override(window=bpy.context.window, area=view, region=region):
                            check_photon_ipr(owner, display, dims, deadline)
                        return
                    time.sleep(.01)
                    continue
                if follow is None and state['sample'] >= 1 and shown['texture_size'] == dims:
                    assert state['sample'] < 256, state
                    first_sample = state['sample']
                    follow = _cycles.query_gpu_submit(owner, dims, (dims[0]//2-4, dims[1]//2-4, 8, 8), 32, 8)
                if follow is not None and received_at is None:
                    packet = _cycles.query_gpu_poll(follow)
                    if packet is not None:
                        assert not packet[0] and packet[-1][0], packet[:3]
                        received_at = state['sample']
                if state['progress'] == 1 and received_at is not None:
                    break
                time.sleep(.005)
            print('Resident viewport ready', state, shown, flush=True)
            w, h = shown['texture_size']
            assert min(w, h) >= 8, shown
            job = dict(rect=(w//2-4, h//2-4, 8, 8), frame_size=(w, h),
                       scene=scene.name, layer=bpy.context.view_layer.name, samples=32,
                       limit=6, device='GPU', view={})
            engine._query_viewports[key] = (owner, scene.session_uid, job['layer'], _cycles.query_gpu_ready(owner))
            assert lpe_query.detected_gpu_ipr(bpy.context) == 1
            lpe_query._runtime.target = key
            runner = lpe_query.LiveGPUQuery(owner, job, scene)
            rt = SimpleNamespace(paused=False, gpu_bytes=0, meta={})
            def publish(meta, images):
                assert images.shape[1:] == (8, 8, 4)
                rt.meta = meta
            rt.show_packet = publish
            # Viewport callbacks normally convey navigation from the graphics context.
            # Hold navigation on an otherwise idle session with no authored LPE graph.
            _cycles.viewport_debug_display(owner, display, False, True)
            assert runner.step(rt, bpy.context, job) is None and runner.ticket is not None
            time.sleep(.15)
            assert _cycles.query_gpu_poll(runner.ticket) is None
            _cycles.viewport_debug_display(owner, display, False, False)
            polls = 0
            while not rt.meta.get('done'):
                error = runner.step(rt, bpy.context, job)
                assert not error and time.monotonic() < deadline, (error, shown, rt.meta)
                if runner.ticket:
                    polls += 1
                time.sleep(.01)
            print('Query finished', rt.meta['samples'], flush=True)
            assert rt.meta['samples'][0] == 32 and rt.meta['rows'], rt.meta
            assert any(row['path'][0][0] in {'LIGHT', 'WORLD'} for row in rt.meta['rows'])
            after = _cycles.viewport_debug_state(owner)
            shown_after = _cycles.viewport_debug_display(owner, display)
            assert not after['error'] and after['resets'] == state['resets']
            assert after['sample'] == state['sample'] and shown_after['checksum'] == shown['checksum']
            assert after['allocated_bytes'] == state['allocated_bytes'], (state, after)
            assert polls >= 4
            # The displayed sample counter restarts at each progressive resolution.
            assert max(first_sample, received_at) < after['sample'] and after['sample'] >= 256, after
            report.update(device=args.device, crop=job['rect'], size=(w, h), query_samples=32,
                          native_samples_before=first_sample, native_samples_after=after['sample'],
                          query_completed_at_native_sample=received_at,
                          estimated_bytes=rt.gpu_bytes, resident_bytes=state['allocated_bytes'], rows=rt.meta['rows'])
            runner.close()
            runner = None

            # A compatible session is available. An explicit CPU override must win.
            from unittest.mock import patch
            probe = lpe_query.Query()
            with patch.object(probe, 'launch_cpu') as launch_cpu:
                probe.launch(bpy.context, dict(job, device='CPU'))
                launch_cpu.assert_called_once()
                assert probe.backend == 'CPU' and probe.gpu is None
            probe.launch(bpy.context, job)
            assert probe.gpu and not probe.process
            while not probe.meta:
                probe.advance_gpu(bpy.context, job)
                assert probe.gpu and time.monotonic() < deadline, probe.reason
                time.sleep(.01)
            assert 0 < probe.meta['samples'][0] < job['samples']
            retained, icons = json.dumps(probe.meta), tuple(probe.icons)
            # Stop the render thread while its owner remains registered. Both an already
            # queued ticket and a later submission must reach a terminal result.
            _cycles.viewport_debug_display(owner, display, False, True)
            query_args = (owner, (w, h), job['rect'], 0, 1)
            replaced = _cycles.query_gpu_submit(*query_args)
            pending = _cycles.query_gpu_submit(*query_args)
            assert _cycles.query_gpu_poll(replaced)[0] == 'Viewport query superseded'
            assert _cycles.query_gpu_poll(pending) is None
            _cycles.viewport_debug_display(owner, display, False, None, True)
            for ticket in (pending, _cycles.query_gpu_submit(*query_args)):
                assert _cycles.query_gpu_poll(ticket)[0] == 'Viewport session closed'
            assert not _cycles.query_gpu_ready(owner)
            report['stopped_session_rejected_queries'] = True
            engine._query_viewports.pop(key)
            _cycles.free(owner)
            owner = None
            probe.advance_gpu(bpy.context, job)
            assert probe.stopped and probe.message == 'Unfinished' and not probe.gpu and not probe.process
            assert retained == json.dumps(probe.meta) and icons == tuple(probe.icons)
            report.update(samples_retained_on_close=probe.meta['samples'][0],
                          images_retained_on_close=len(icons))
        except Exception:
            report['error'] = traceback.format_exc()
            print(report['error'], flush=True)
        finally:
            if runner:
                runner.close()
            engine._query_viewports.pop(key, None)
            engine._query_input_sizes.pop(key[2], None)
            lpe_query._runtime.target = None
            if owner:
                _cycles.free(owner)
            self.end_result(self.begin_result(0, 0, 32, 32))


prefs_root = bpy.context.preferences.as_pointer()
bpy.utils.register_class(QueryIPR)
try:
    scene.render.engine = QueryIPR.bl_idname
    graph = bpy.context.evaluated_depsgraph_get()
    bpy.ops.render.render()
finally:
    scene.render.engine = 'CYCLES'
    bpy.utils.unregister_class(QueryIPR)
args.output_dir.mkdir(exist_ok=True, parents=True)
(args.output_dir / ('ipr_' + args.device + '.json')).write_text(json.dumps(report, indent=2), encoding='utf8')
assert 'query_samples' in report and 'error' not in report, report
print('Resident IPR query passed:', args.device, report['estimated_bytes'], flush=True)
