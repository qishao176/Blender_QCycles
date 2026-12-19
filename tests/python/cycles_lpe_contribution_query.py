# SPDX-License-Identifier: GPL-2.0-or-later
"""Standalone CPU query regression. Run with -b --factory-startup -t 4 --python-exit-code 1."""
import argparse
import ast
import inspect
import textwrap
import json
from pathlib import Path
import sys
import time

import bpy
import numpy as np
import _cycles

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import render
from cycles_lpe_passes import item_input
from cycles_photon_motion_volume import setup
from cycles import lpe_query, lpe_query_worker
from types import SimpleNamespace


def stress(directory, device='CPU'):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    s.render.engine = 'CYCLES'
    s.cycles.samples = 8192
    s.cycles.device = 'CPU'
    s.cycles.use_adaptive_sampling = s.cycles.use_denoising = False
    s.cycles.use_light_tree = False
    s.cycles.max_bounces = 1
    s.cycles.light_sampling_threshold = 0
    s.render.resolution_x = s.render.resolution_y = 16
    s.render.resolution_percentage = 100
    s.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    s.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    s.render.image_settings.color_depth = '32'
    s.render.use_border = s.render.use_crop_to_border = True
    s.render.border_min_x = s.render.border_min_y = 7/16
    s.render.border_max_x = s.render.border_max_y = 9/16
    bpy.ops.object.camera_add(location=(0, 0, 5), rotation=(0, 0, 0))
    s.camera = bpy.context.object
    bpy.ops.mesh.primitive_plane_add(size=20)
    mat = bpy.data.materials.new('White')
    mat.use_nodes = True
    out = mat.node_tree.nodes.get('Material Output')
    diffuse = mat.node_tree.nodes.new('ShaderNodeBsdfDiffuse')
    mat.node_tree.links.new(diffuse.outputs[0], out.inputs['Surface'])
    bpy.context.object.data.materials.append(mat)
    for i in range(300):
        lamp = bpy.data.lights.new(f'Source{i:03}', 'POINT')
        lamp.energy = 8 if i == 299 else 1
        lamp.shadow_soft_size = 0
        obj = bpy.data.objects.new(lamp.name, lamp)
        s.collection.objects.link(obj)
        obj.location = (0, 0, 2)
    if device == 'CPU':
        _cycles.query_begin()
        passes = render(directory, '300_lights')
        rows, objects, materials, world = _cycles.query_take(True)
    else:
        from cycles import engine
        from unittest.mock import patch
        prefs = bpy.context.preferences.addons['cycles'].preferences
        prefs.compute_device_type = device
        prefs.get_device_list(device)
        for entry in prefs.devices:
            entry.use = entry.type == device
        s.cycles.device = 'GPU'
        s.render.use_persistent_data = True
        rows, objects = [], {}
        native_render = engine.render
        beauty = np.zeros((2, 2, 3))
        def inspect_resident(render_engine, depsgraph):
            native_render(render_engine, depsgraph)
            for start in range(0, s.cycles.samples, 128):
                ticket = _cycles.query_gpu_submit(render_engine.session, (16, 16), (7, 7, 2, 2), start, 128)
                message, revision, size, data = _cycles.query_gpu_poll(ticket)
                assert not message, message
                rows.extend(data[0])
                objects.update(data[1])
                for path, photon, entries in data[0]:
                    if not path:
                        for x, y, r, g, b in entries:
                            beauty[8-y, x-7] += (r, g, b)
        with patch.object(engine, 'render', inspect_resident):
            render(directory, 'resident_300_' + device)
        passes = {'Combined': beauty / s.cycles.samples}
    light_totals = {}
    per_pixel = {}
    image = np.zeros((2, 2, 3))
    for path, photon, entries in rows:
        if not path or path[0][2] < 0:
            continue
        light = objects[path[-1][0]]
        light_totals[light] = light_totals.get(light, 0) + sum(r+g+b for x,y,r,g,b in entries)
        for x,y,r,g,b in entries:
            per_pixel.setdefault((x, y), set()).add(light)
            image[8-y, x-7] += (r,g,b)
    assert len(per_pixel) == 4 and all(len(lights) == 300 for lights in per_pixel.values())
    assert len(light_totals) == 300, len(light_totals)
    assert max(light_totals, key=light_totals.get) == 'Source299'
    np.testing.assert_allclose(image/s.cycles.samples, passes['Combined'], atol=2e-4, rtol=2e-4)
    print('Query: all 300 lights at each pixel; brightest = Source299; max linear RGB error',
          float(np.max(abs(image/s.cycles.samples - passes['Combined']))), flush=True)
    return s


def progressive_clear(scene):
    rt = lpe_query._runtime
    window = bpy.context.window
    area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
    area.type = 'IMAGE_EDITOR'
    area.spaces.active.image = bpy.data.images['Render Result']
    region = next(r for r in area.regions if r.type == 'WINDOW')
    scene.render.use_border = False
    scene.render.threads_mode, scene.render.threads = 'FIXED', 4
    props = lpe_query.settings(bpy.context)
    assert props.device == 'CPU'
    props.samples, props.limit, props.device = 65536, 10, 'GPU'
    rt.clear(False)
    rt.target = lpe_query.target_id(window, area, region)
    rt.rect = ((.25, .25), (.75, .75))
    try:
        deadline = time.monotonic() + 60
        updates = []
        while time.monotonic() < deadline:
            lpe_query.tick()
            if not rt.target or (rt.process is None and not rt.pending):
                raise RuntimeError(rt.message)
            if rt.meta and (not updates or rt.meta['version'] > updates[-1]):
                updates.append(rt.meta['version'])
            if len(updates) == 2:
                break
            time.sleep(.05)
        assert len(updates) == 2, rt.message
        assert not rt.meta['done'] and 0 < rt.meta['samples'][0] < props.samples
        assert rt.request['threads'] == 2 and rt.extent == (8, 8) and rt.backend == 'CPU fallback'
        process = rt.process
        assert bpy.ops.cycles.query_play() == {'FINISHED'} and rt.paused
        time.sleep(.8)
        lpe_query.tick()
        paused_at = rt.meta['samples'][0]
        time.sleep(.65)
        lpe_query.tick()
        assert rt.meta['samples'][0] == paused_at and rt.process is process
        assert bpy.ops.cycles.query_play() == {'FINISHED'} and not rt.paused
        deadline = time.monotonic() + 15
        while rt.meta['samples'][0] <= paused_at and time.monotonic() < deadline:
            time.sleep(.08)
            lpe_query.tick()
        assert rt.meta['samples'][0] > paused_at and rt.process is process
        print('Query: pause/resume held at', paused_at, 'spp then continued in the same worker', flush=True)
        bpy.ops.cycles.query_clear()
        assert rt.process is None and process.poll() is not None
        assert rt.target is None and rt.message == 'Unfinished'
        assert len(rt.meta['rows']) == 10 and len(rt.icons) == 11
        frozen = json.dumps(rt.meta)
        lpe_query.tick()
        assert frozen == json.dumps(rt.meta)
        result = bpy.ops.cycles.query_add(index=0, material=False, version=rt.meta['version'], serial=rt.serial)
        assert result == {'FINISHED'}
        row = rt.meta['rows'][0]
        snapshot = json.dumps(row)
        # Publish a new ranking after the UI has drawn its buttons.
        rt.meta['rows'].reverse()
        rt.meta['version'] += 1
        same = bpy.ops.cycles.query_add(index=0, material=False, version=rt.meta['version'] - 1,
                                        serial=rt.serial, route=snapshot)
        assert same == {'FINISHED'}
        outputs = [n for n in bpy.context.view_layer.lpe_node_tree.nodes if n.bl_idname == 'LPENodeOutput']
        def route_from_output(output):
            route = []
            socket = item_input(output).links[0].from_socket
            while True:
                node = socket.node
                data = item_input(node).default_value if node.path_items else None
                route.append((node.bl_idname, socket.identifier, data.name if data else None))
                upstream = node.inputs.get('Light Path')
                if not upstream or not upstream.links:
                    return route
                socket = upstream.links[0].from_socket
        assert route_from_output(outputs[-1]) == route_from_output(outputs[-2])
        # An authored pass can already have the name the next query output would choose.
        tree = bpy.context.view_layer.lpe_node_tree
        lamp = bpy.data.objects[row['path'][0][1]].data
        assert outputs[-1]["cycles_query_light"] == lamp
        collision = 'Light_%d.002' % lamp.session_uid
        outputs[-1].path_items.new(collision)
        lpe_query.write_route(bpy.context.view_layer, row, False)
        assert not tree.state_error
        assert any(item.name == 'Light_%d.003' % lamp.session_uid for node in tree.nodes
                   if node.bl_idname == 'LPENodeOutput' for item in node.path_items)
        print('Query: stopped live worker after snapshots', updates, 'at', rt.meta['samples'][0],
              'spp; retained ten rows, images and working LPE output', flush=True)
    finally:
        rt.clear(False)
        area.type = 'VIEW_3D'
        props.samples, props.limit, props.device = 256, 6, 'CPU'


def viewport_restart(scene):
    from mathutils import Matrix
    from unittest.mock import patch
    rt = lpe_query._runtime
    win = bpy.context.window
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    props = lpe_query.settings(bpy.context)
    props.samples = 16
    with bpy.context.temp_override(window=win, area=area, region=region):
        space = area.spaces.active
        space.shading.type = 'RENDERED'
        rv = space.region_3d
        rv.view_perspective = 'PERSP'
        rt.clear(False)
        rt.target = lpe_query.target_id(win, area, region)
        w, h = region.width, region.height
        rt.rect = ((.5, .5), (.5 + 2/w, .5 + 2/h))
        try:
            lpe_query.tick()
            first, rect = rt.signature, tuple(rt.rect)
            assert first and rt.pending, rt.message
            rt.pending = time.monotonic()
            lpe_query.tick()
            first_process = rt.process
            assert first_process is not None
            # Headless Blender has no GPU context to recompute RegionView3D's draw matrices.
            # Feed a rotated view transform through the same timer and production worker.
            job = lpe_query.build_request(bpy.context, area, region)
            matrix = Matrix.Rotation(.4, 4, 'Z') @ Matrix(job['view']['matrix'])
            job['view']['matrix'] = [list(row) for row in matrix]
            import copy
            with patch.object(lpe_query, 'build_request', side_effect=lambda *args: copy.deepcopy(job)):
                lpe_query.tick()
                assert rt.signature != first and rt.rect == rect and rt.pending, rt.message
                assert first_process.poll() is not None and not rt.meta
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline and rt.message != 'Completed':
                    lpe_query.tick()
                    if not rt.target or (not rt.pending and rt.process is None):
                        break
                    time.sleep(.04)
            assert rt.meta.get('done') and rt.meta['samples'][0] == 16, rt.message
            print('Query: rotated IPR view, new CPU worker finished the same screen rectangle', flush=True)
        finally:
            rt.clear(False)
            space.shading.type = 'SOLID'
            props.samples = 256


def check_panel_icons():
    # Blender validates icon enums at draw time. Check every draw branch, including Pause/Resume.
    for panel in (lpe_query.CYCLES_PT_query_image, lpe_query.CYCLES_PT_query_node):
        draw = ast.parse(textwrap.dedent(inspect.getsource(panel.draw)))
        for call in ast.walk(draw):
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
                continue
            for keyword in call.keywords:
                if keyword.arg == 'icon' and isinstance(keyword.value, ast.Constant):
                    method = bpy.types.UILayout.bl_rna.functions[call.func.attr]
                    assert keyword.value.value in method.parameters['icon'].enum_items.keys(), (
                        panel.__name__, keyword.value.value)
    print('Contribution Query panel icons match UILayout RNA', flush=True)


def check_query_controls():
    from unittest.mock import Mock, patch

    # Every pixel/sample combination is visited once, including retries at a map boundary.
    job = dict(rect=(3, 5, 35, 17), samples=19, photon_interval=5)
    coverage = np.zeros((19, 17, 35), dtype=np.uint8)
    for batch in lpe_query.query_batches(job):
        x, y, w, h, start, n = batch
        assert w * h <= 256 and (start != 0 or n == 1) and start // 5 == (start + n - 1) // 5
        for x, y, w, h, start, n in lpe_query.split_query_batch(batch) or [batch]:
            coverage[start:start+n, y-5:y-5+h, x-3:x-3+w] += 1
    assert (coverage == 1).all()
    assert lpe_query.split_query_batch((1, 1, 1, 1, 0, 1)) is None

    handler = lpe_query.CYCLES_OT_query_select_window
    rt = lpe_query.Query()
    wm = Mock()
    contexts = [SimpleNamespace(window=Mock(), window_manager=wm) for _ in range(2)]
    with patch.object(lpe_query, '_runtime', rt), patch.object(lpe_query, 'redraw'):
        for action in ('ESC', 'RIGHTMOUSE', 'clear', 'release'):
            rt.selecting, rt.selection_token = True, object()
            handles = [SimpleNamespace() for _ in contexts]
            for handle, ctx in zip(handles, contexts):
                assert handler.invoke(handle, ctx, None) == {'RUNNING_MODAL'}
                ctx.window.cursor_modal_set.assert_called_once_with('CROSSHAIR')
            if action == 'clear':
                rt.clear(False)
            elif action == 'release':
                ctx = contexts[0]
                region = SimpleNamespace(width=32, height=32, x=0, y=0, as_pointer=lambda: 3)
                area = SimpleNamespace(type='VIEW_3D', regions=[region], as_pointer=lambda: 2)
                ctx.window.screen.areas = [area]
                rt.drag = [lpe_query.target_id(ctx.window, area, region), (1, 2), (1, 2)]
                with patch.object(lpe_query, 'target_under', return_value=None):
                    assert handler.modal(handles[0], ctx, SimpleNamespace(
                        type='LEFTMOUSE', value='RELEASE', mouse_x=7, mouse_y=8)) == {'FINISHED'}
                assert rt.rect == [(1/32, 2/32), (7/32, 8/32)]
            else:
                assert handler.modal(handles[0], contexts[0], SimpleNamespace(type=action)) == {'CANCELLED'}
            assert not rt.selecting and not rt.cursor_windows
            for ctx in contexts:
                ctx.window.cursor_modal_restore.assert_called_once()
                ctx.window.reset_mock()
    layout = Mock()
    runtime = lpe_query.Query()
    runtime.icons = [1, 2]
    runtime.meta = dict(version=1, rows=[dict(share=.5, photon=False, path=[('LIGHT', 'Lamp', '', 0, 0)])])
    props = SimpleNamespace(detail='FULL', mode='EVENTS', device='CPU',
                            bl_rna=lpe_query.settings(bpy.context).bl_rna)
    context = SimpleNamespace(region=SimpleNamespace(width=720), preferences=bpy.context.preferences,
                              scene=bpy.context.scene, view_layer=bpy.context.view_layer)
    with patch.object(lpe_query, '_runtime', runtime), patch.object(lpe_query, 'settings', return_value=props):
        lpe_query.QueryPanel.draw(SimpleNamespace(layout=layout), context)
    column = layout.box.return_value.column.return_value
    choices = column.row.return_value.prop_enum.call_args_list
    enum_names = list(dict.fromkeys(call.args[1] for call in choices))
    expected = ['visibility', 'mode', 'detail']
    if context.scene.cycles.caustics_method != 'LIGHT_TRACING':
        expected.insert(1, 'device')
    assert enum_names == expected, enum_names
    split = layout.box.return_value.split
    split.assert_called_once_with(factor=.5)
    assert split.return_value.column.call_count == 2
    hint = 'Photon contribution queries can be slower on GPU than CPU.'
    for device in ('CPU', 'GPU'):
        props.device = device
        column.reset_mock()
        with patch.object(lpe_query, '_runtime', runtime), patch.object(lpe_query, 'settings', return_value=props), \
                patch.object(lpe_query, 'detected_gpu_ipr', return_value=2):
            lpe_query.QueryPanel.draw(SimpleNamespace(layout=layout), context)
        assert not any(call.kwargs.get('text') == hint for call in column.label_multiline.call_args_list)
    print('Query layout, selection cursor, cancellation, release and sample coverage passed', flush=True)


def check_photon_worker(directory):
    from unittest.mock import patch
    scene = bpy.context.scene
    assert scene.cycles.caustics_method == 'PHOTON'
    publish = lpe_query_worker.QueryFilm.publish
    for split_motion in (False, True):
        scene.render.use_motion_blur = split_motion
        scene.cycles.use_relative_motion_blur = False
        scene.cycles.use_photon_motion_blur_correction = True
        scene.cycles.photon_caustics_separate_sampling = True
        scene.cycles.photon_caustics_sampling_budget = 'INDEPENDENT'
        scene.cycles.photon_cache_order = 'BEFORE'
        output = directory / ('shutter.npz' if split_motion else 'joint.npz')
        snapshots = []
        def inspect_packet(film, done=False):
            publish(film, done)
            if film.counts.any():
                families = {bool(p) for (_, p), pixels in film.routes.items() if any(rgb.sum() > 0 for rgb in pixels.values())}
                snapshots.append((film.counts.mean(axis=1).tolist(), sorted(families)))
        with patch.object(lpe_query_worker.QueryFilm, 'publish', inspect_packet):
            lpe_query_worker.run(dict(scene=scene.name, layer=bpy.context.view_layer.name, samples=4,
                limit=10, threads=4, frame_size=(160, 96), rect=(64, 34, 32, 24), output=str(output)))
        print('Joint CPU query', split_motion, snapshots, flush=True)
        assert snapshots and snapshots[0][1] == [False, True], snapshots
        assert snapshots[-1][0] == [4., 4.], snapshots
        if split_motion:
            assert snapshots[0][0] == [1., 1.], snapshots
    (directory / 'cpu.json').write_text(json.dumps(snapshots))


def check_total_query(directory):
    from collections import defaultdict
    from unittest.mock import patch

    scene = bpy.context.scene
    scene.render.use_motion_blur = False
    reference = None
    results = []
    job = dict(scene=scene.name, layer=bpy.context.view_layer.name, samples=32, limit=10,
               threads=4, frame_size=(160, 96), rect=(73, 40, 12, 12), output=str(directory / 'mode.npz'))
    for index, total in enumerate((False, True, False, False, True)):
        film_data = {}
        def capture(film, done=False):
            if not done:
                return
            meta, images = film.packet(True)
            routes = defaultdict(lambda: np.zeros_like(film.beauty[0]))
            for (chain, photon), values in film.routes.items():
                assert not total or all(event == 0 for _, _, _, event, _ in chain)
                order = tuple((kind, name, mat, instance) for kind, name, mat, _, instance in chain)
                for pixel, value in values.items():
                    routes[order][pixel] += value / max(1, film.counts[int(photon and film.separate), pixel])
            film_data.update(meta=meta, routes=routes)
        start = time.perf_counter()
        with patch.object(lpe_query_worker.QueryFilm, 'publish', capture):
            lpe_query_worker.run(dict(job, total_light=total))
        duration = time.perf_counter() - start
        routes = film_data['routes']
        meta = film_data['meta']
        if reference is None:
            reference = routes
        keys = set(reference) | set(routes)
        residual = sum(np.abs(reference[k] - routes[k]).sum() for k in keys)
        energy = sum(np.abs(reference[k]).sum() for k in keys)
        assert energy > 0 and residual / energy < .005, (total, residual / energy)
        if total:
            assert len(routes) == meta['candidates']
            assert all(row['total_light'] and not row['photon'] for row in meta['rows'])
        results.append(dict(total_light=total, warmup=index == 0, seconds=duration, rows=meta['candidates'],
                            rgb_error=residual / energy))
    assert results[0]['rows'] > results[1]['rows'], results
    row = meta['rows'][0]
    grouped = dict(row, total_light=True, photon=False,
                   path=[(kind, obj, mat, 0, instance) for kind, obj, mat, event, instance in row['path']])
    for by_material in (False, True):
        lpe_query.write_route(bpy.context.view_layer, grouped, by_material)
        tree = bpy.context.view_layer.lpe_node_tree
        assert not tree.state_error and any(link.from_socket.name == 'Total Light' for link in tree.links)
    (directory / 'grouped.json').write_text(json.dumps(results, indent=2))
    print('Event grouping timings and energy', results, flush=True)


def check_cpu_snapshot():
    ctx = bpy.context
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete()
    scene = ctx.scene
    scene.world = None
    scene.render.engine = 'CYCLES'
    bpy.ops.mesh.primitive_plane_add(size=8)
    plane = ctx.object
    mat = bpy.data.materials.new('Query diffuse')
    mat.use_nodes = True
    plane.data.materials.append(mat)
    bpy.ops.object.camera_add(location=(0, 0, 3))
    scene.camera = ctx.object
    bpy.ops.object.light_add(type='SUN')
    sun = ctx.object.data
    sun.energy = 1.0
    ctx.view_layer.update()
    rt = lpe_query._runtime
    rt.target = (1, 1, 1)
    job = dict(scene=scene.name, layer=ctx.view_layer.name, samples=4, limit=6, threads=2,
               device='CPU', frame_size=(32, 32), rect=(14, 14, 4, 4))
    def sample():
        rt.launch(ctx, dict(job))
        assert rt.process.wait(timeout=60) == 0
        rt.read_preview()
        return len(rt.meta['rows'])
    # In GUI sessions the add-on registers this handler at startup.
    bpy.app.handlers.depsgraph_update_post.append(lpe_query.invalidate_query_scene)
    try:
        assert sample() > 0
        snapshot, epoch = rt.snapshot, rt.scene_revision
        plane.select_set(True)
        ctx.view_layer.update()
        assert rt.snapshot == snapshot and rt.scene_revision == epoch
        sun.energy = 0
        ctx.view_layer.update()
        assert rt.snapshot is None and rt.scene_revision > epoch
        assert sample() == 0
        epoch = rt.scene_revision
        mat.node_tree.nodes.get('Principled BSDF').inputs['Roughness'].default_value = .1
        ctx.view_layer.update()
        assert rt.snapshot is None and rt.scene_revision > epoch
        print('Same-frame lighting edit updated the CPU query, selection preserved the snapshot')
    finally:
        bpy.app.handlers.depsgraph_update_post.remove(lpe_query.invalidate_query_scene)
        rt.clear(False)


def check_packet_publication(directory):
    from unittest.mock import patch

    output = directory / 'busy-preview.npz'
    job = dict(output=str(output), rect=(0, 0, 1, 1), limit=1, layer=bpy.context.view_layer.name)
    film = lpe_query_worker.QueryFilm(job, bpy.context.scene)
    rt = lpe_query.Query()
    rt.request = job
    film.publish()
    replace = lpe_query_worker.os.replace

    def busy_previous(src, dst):
        if dst == output:
            raise PermissionError('Previous preview is open')
        replace(src, dst)

    with patch.object(lpe_query_worker.os, 'replace', busy_previous):
        film.publish()
        film.publish(done=True)
    with patch.object(rt, 'show_packet') as show:
        rt.read_preview()
        meta, images = show.call_args.args
        assert meta['done'] and meta['version'] == 3
        assert images.shape == (1, 1, 1, 4)
    rt.remove_preview_files()
    try:
        _cycles.query_gpu_submit(object(), (1, 1), (0, 0, 1, 1), 0, 1)
    except TypeError:
        pass
    else:
        raise AssertionError('Invalid query owner was accepted')


def check_query_outputs(directory):
    from cycles_sss_passes import setup
    scene, _, _, _, light, _ = setup('CPU')
    layer = bpy.context.view_layer
    scene.cycles.samples = 4
    scene.render.resolution_x = scene.render.resolution_y = 48
    scene.render.resolution_percentage = 100
    scene.render.use_compositing = False
    light.name = '审查灯' * 6
    light.data.name = '独立灯光数据' * 3
    row = dict(path=[('LIGHT', light.name, '', 0, 0)], photon=False, total_light=True)
    lpe_query.write_route(layer, row, False)
    output = next(n for n in layer.lpe_node_tree.nodes if n.bl_idname == 'LPENodeOutput')
    assert len(output.path_items) == 1, list(output.path_items)
    name = output.path_items[0].name
    assert output["cycles_query_light"] == light.data
    assert name == 'Light_%d' % light.data.session_uid
    assert len(('LPE_' + name).encode('utf8')) <= 63
    light.data.name = '重命名的灯光'
    assert output["cycles_query_light"].name == light.data.name
    assert render(directory, 'query_long_light')['LPE_' + name].max() > 0

    # A cropped diagnostic must never replace a finished frame, even when the
    # scene uses Cycles' direct writer (which also runs without write_still).
    scene.render.image_settings.media_type = 'DEEP_EXR'
    frame = directory / 'artist_output.exr'
    scene.render.filepath = str(frame)
    scene.render.use_compositing = True
    scene.use_nodes = True
    compositor = bpy.data.node_groups.new('Query output isolation', 'CompositorNodeTree')
    scene.compositing_node_group = compositor
    layers = compositor.nodes.new('CompositorNodeRLayers')
    files = compositor.nodes.new('CompositorNodeOutputFile')
    delivery = directory / 'artist_compositor'
    files.directory = str(delivery)
    files.format.media_type = 'IMAGE'
    files.format.file_format = 'PNG'
    item = files.file_output_items.new('RGBA', 'Beauty')
    compositor.links.new(layers.outputs['Image'], files.inputs[item.name])
    compositor.interface.new_socket('Image', in_out='OUTPUT', socket_type='NodeSocketColor')
    compositor.links.new(layers.outputs['Image'], compositor.nodes.new('NodeGroupOutput').inputs[0])
    bpy.ops.render.render()
    original = frame.read_bytes()
    deliveries = {path: path.read_bytes() for path in delivery.rglob('*.png')}
    assert original and deliveries
    packet = directory / 'private_query.npz'
    lpe_query_worker.run(dict(scene=scene.name, layer=layer.name, samples=4, threads=2,
                              limit=4, frame_size=(48, 48), rect=(20, 20, 8, 8), output=str(packet)))
    assert frame.read_bytes() == original and packet.exists()
    assert {path: path.read_bytes() for path in delivery.rglob('*.png')} == deliveries


def main(directory):
    directory.mkdir(exist_ok=True, parents=True)
    check_query_outputs(directory)
    check_panel_icons()
    check_query_controls()
    check_packet_publication(directory)
    from cycles_lpe_query_indirect import indirect
    results = indirect(directory, False) + indirect(directory, True)
    (directory / 'indirect.json').write_text(json.dumps(results, indent=2))
    s = stress(directory)
    layer = bpy.context.view_layer
    assert lpe_query.settings(bpy.context).limit == 6
    assert lpe_query.settings(bpy.context).samples == 256
    output = directory / 'screen.npz'
    job = dict(scene=s.name, layer=layer.name, samples=256, limit=10, threads=4,
               frame_size=(16, 16), rect=(7, 7, 2, 2), output=str(output))
    lpe_query_worker.run(job)
    with np.load(output, allow_pickle=False) as data:
        meta = json.loads(str(data['meta']))
        assert meta['done'] and len(meta['rows']) == 10 and meta['samples'][0] == 256, meta
        assert data['images'].shape == (11, 2, 2, 4)
    for material in (False, True):
        lpe_query.write_route(layer, meta['rows'][0], material)
        assert not layer.lpe_node_tree.state_error
    rt = lpe_query._runtime
    rt.request = {'output': str(output)}
    rt.read_preview()
    rt.meta['done'] = False
    old = rt.meta.copy()
    bpy.ops.cycles.query_clear()
    assert rt.meta == old and rt.icons and rt.target is None and rt.message == 'Unfinished'

    progressive_clear(s)
    viewport_restart(s)

    s, mirror, receiver, lamp, tree, caster, target = setup(SimpleNamespace(
        samples=32, photons=8192, device='CPU'))
    s.render.use_motion_blur = True
    s.cycles.use_photon_motion_blur_correction = True
    for obj in (mirror, receiver, lamp, s.camera):
        x = obj.location.x
        for frame, offset in ((1, -1), (3, 1)):
            obj.location.x = x + offset
            obj.keyframe_insert(data_path='location', frame=frame)
    s.frame_set(2)
    _cycles.query_begin()
    passes = render(directory, 'moving_photon')
    rows, objects, materials, world = _cycles.query_take(True)
    image = np.zeros_like(passes['Caustics'], dtype=np.float64)
    for path, photon, entries in rows:
        if not photon or not path or path[0][2] < 0:
            continue
        assert any(event & 256 for _,_,event in path)
        for x,y,r,g,b in entries:
            image[image.shape[0]-1-y, x] += (r,g,b)
    assert image.max() > 0
    np.testing.assert_allclose(image/32, passes['Caustics'], atol=3e-5, rtol=1e-4)
    print('Query: moving photon paths match Caustics', flush=True)
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'doc/branch_guide/data'))
    from lpe_query_caustic_shutter import render_route
    _cycles.query_begin()
    reference = render_route(directory, 'MNEE', 'rig', True, True)
    rows, objects, materials, world = _cycles.query_take(True)
    image = np.zeros_like(reference, dtype=np.float64)
    for path, photon, entries in rows:
        if not path or photon or path[0][2] != 1 or not any(v[2] & 256 for v in path):
            continue
        if any(not (v[2] & 256) or objects[v[0]] != 'Glass Caster' for v in path[1:-1]):
            continue
        for x, y, r, g, b in entries:
            image[16-y, x-14] += (r, g, b)
    np.testing.assert_allclose(image/256, reference, atol=3e-5, rtol=1e-4)
    print('Query: co-moving MNEE contribution matches authored LPE', flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--output-dir', type=Path, required=True)
    p.add_argument('--stress-device', choices=('CPU', 'OPTIX', 'CUDA'))
    p.add_argument('--photon-worker', action='store_true')
    p.add_argument('--query-modes', action='store_true')
    p.add_argument('--cpu-snapshot', action='store_true')
    args = p.parse_args(sys.argv[sys.argv.index('--')+1:])
    args.output_dir.mkdir(exist_ok=True, parents=True)
    if args.cpu_snapshot:
        check_cpu_snapshot()
    elif args.photon_worker:
        check_photon_worker(args.output_dir)
    elif args.query_modes:
        check_total_query(args.output_dir)
    elif args.stress_device:
        stress(args.output_dir, args.stress_device)
    else:
        main(args.output_dir)
