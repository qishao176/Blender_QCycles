# SPDX-License-Identifier: GPL-2.0-or-later
"""Progressive contribution query shared by the LPE and Image Editor sidebars."""
import atexit
from concurrent.futures import ThreadPoolExecutor
import itertools
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time

import bpy
import bpy.utils.previews
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, EnumProperty, IntProperty, PointerProperty, StringProperty
from bpy.types import Operator, Panel, PropertyGroup
from bpy.app.translations import pgettext_iface as tr


EVENTS = {1: 'Diffuse', 2: 'SSS', 4: 'Glossy', 8: 'Transmission', 16: 'Transparent', 32: 'Volume'}
_runtime = None
_previews = None
_handlers = []


def capture_route_ids():
    # Cycles reports display names, and the worker's session UIDs belong to another process.
    # Bind names to foreground IDs at synchronization time. Preserve ambiguity across edits.
    result = {}
    for kind, data in (('OBJECT', bpy.data.objects), ('MATERIAL', bpy.data.materials)):
        ids = {}
        for item in data:
            ids[item.name] = None if item.name in ids else item.session_uid
        result[kind] = ids
    return result


class Query:
    def __init__(self):
        self.target = None
        self.rect = None
        self.drag = None
        self.selecting = False
        self.selection_token = None
        self.cursor_windows = []
        self.paused = False
        self.stopped = False
        self.signature = None
        self.pending = 0
        self.process = None
        self.folder = None
        self.snapshot = None
        self.snapshot_ids = self.route_ids = None
        self.display_key = None
        self.display_revision = 0
        self.scene_uid = None
        self.source_layer = None
        self.scene_revision = 0
        self.source_area_type = None
        self.visibility_dirty = True
        self.visibility_key = None
        self.visible_state = None
        self.visibility_revision = 0
        self.meta = {}
        self.icons = []
        self.message = ''
        self.extent = (0, 0)
        self.scene = self.layer = ''
        self.stamp = None
        self.serial = 0
        self.gpu = None
        self.gpu_bytes = 0
        self.backend = ''
        self.reason = ''
        self.request = {}

    def stop(self):
        if self.gpu:
            self.gpu.close()
            self.gpu = None
        if self.process is not None:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait()
            self.process = None

    def end_selection(self):
        self.selecting, self.drag, self.selection_token = False, None, None
        for window in self.cursor_windows:
            try:
                window.cursor_modal_restore()
            except ReferenceError:
                pass  # The window closed while the selection was active.
        self.cursor_windows.clear()

    def clear(self, preserve=True, *, read_latest=True):
        self.end_selection()
        if preserve and read_latest and self.process and self.request:
            self.read_preview()
        self.stop()
        self.target = self.rect = self.drag = self.signature = None
        self.visibility_key = self.visible_state = self.source_area_type = None
        self.pending = 0
        self.selecting = self.paused = self.stopped = False
        if self.folder:
            self.folder.cleanup()
            self.folder = self.snapshot = None
        self.snapshot_ids = None
        self.request = {}
        if preserve and self.meta:
            self.message = 'Completed' if self.meta['done'] else 'Unfinished'
        else:
            self.meta.clear()
            self.source_layer = None
            self.route_ids = None
            self.icons.clear()
            self.message = ''
            _previews.clear()
        redraw()

    def restart(self):
        self.stop()
        self.stopped = False
        self.pending = time.monotonic() + .3
        self.message = 'Paused' if self.paused else 'Waiting for view'
        self.stamp = None
        self.remove_preview_files()
        self.request = {}
        self.meta = {}
        self.icons.clear()
        _previews.clear()
        redraw()

    def remove_preview_files(self):
        if self.request.get('output'):
            output = Path(self.request['output'])
            output.unlink(missing_ok=True)
            output.with_suffix('.done.npz').unlink(missing_ok=True)

    def launch_cpu(self, context, request):
        self.scene_uid = context.scene.session_uid
        self.source_layer = context.scene.view_layers[request['layer']]
        if self.folder is None:
            self.folder = tempfile.TemporaryDirectory(prefix='cycles-lpe-query-')
        directory = Path(self.folder.name)
        if self.snapshot is None:
            snapshot = directory / 'query.blend'
            # Replacing the finished copy avoids a .blend1 backup for each lighting edit.
            staging = directory / 'writing.blend'
            if 'FINISHED' not in bpy.ops.wm.save_as_mainfile(
                    filepath=str(staging), copy=True, compress=False, relative_remap=True):
                raise RuntimeError('Could not save contribution query scene')
            staging.replace(snapshot)
            self.snapshot = snapshot
            self.snapshot_ids = capture_route_ids()
        self.route_ids = self.snapshot_ids
        self.remove_preview_files()
        self.serial += 1
        output = directory / ('preview-%d.npz' % self.serial)
        spec = directory / 'query.json'
        request['output'] = str(output)
        worker_job = dict(request)
        if context.scene.cycles.caustics_method == 'LIGHT_TRACING':
            # The background copy has independent preferences. Carry the selected
            # adapter across without enabling other GPUs or changing user settings.
            prefs = context.preferences.addons[__package__].preferences
            backend = prefs.compute_device_type
            gpu = next((d for d in prefs.get_devices_for_type(backend)
                        if d.type == backend and d.use), None) if backend in {'CUDA', 'OPTIX'} else None
            if gpu is None:
                raise RuntimeError(tr('Select a CUDA or OptiX GPU and use GPU Compute', 'CyclesPhotonCaustics'))
            worker_job['lt_device'] = (backend, gpu.id)
            self.backend = backend
        if request.get('visibility') == 'VIEWPORT':
            space = context.space_data if 'view' in request else None
            layer = context.scene.view_layers[request['layer']]
            worker_job['viewport_hidden'] = sorted(viewport_hidden(layer, space))
        spec.write_text(json.dumps(worker_job), encoding='utf8')
        with (directory / 'worker.log').open('w', encoding='utf8') as log:
            self.process = subprocess.Popen(
                [bpy.app.binary_path, '-b', str(self.snapshot), '-t', str(request['threads']),
                 '--python-exit-code', '1', '-P', str(Path(__file__).with_name('lpe_query_worker.py')),
                 '--', str(spec)], stdout=log, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.scene, self.layer = request['scene'], request['layer']
        self.request = request
        self.pending = 0
        self.message = 'Sampling'
        redraw()

    def launch(self, context, request):
        self.scene_uid = context.scene.session_uid
        self.source_layer = context.scene.view_layers[request['layer']]
        owner = compatible_viewport(context, request) if request.get('device') == 'GPU' else None
        self.gpu_bytes = 0
        self.reason = ''
        if owner is None:
            self.backend = 'CPU fallback' if request.get('device') == 'GPU' else 'CPU'
            self.launch_cpu(context, request)
            return
        self.serial += 1
        self.scene, self.layer = request['scene'], request['layer']
        self.request = request
        self.route_ids = capture_route_ids()
        self.gpu = LiveGPUQuery(owner, request, context.scene)
        self.backend, self.message, self.pending = 'GPU', 'Sampling', 0
        redraw()

    def advance_gpu(self, context, job, reason=None):
        if reason is None:
            reason = self.gpu.step(self, context, job)
        if reason:
            started = self.gpu.revision is not None
            self.stop()
            self.reason = reason
            if started or reason == 'Viewport session closed':
                # Preserve the published sample sequence until the artist starts a new query.
                self.stopped = True
                self.pending = 0
                self.paused = False
                self.message = 'Unfinished'
                redraw()
                return
            self.backend = 'CPU fallback'
            self.snapshot = None
            self.launch_cpu(context, job)
        elif self.meta.get('done'):
            self.stop()
            self.message = 'Completed'
            redraw()

    def read_preview(self):
        if 'output' not in self.request:
            return
        output = Path(self.request['output'])
        final = output.with_suffix('.done.npz')
        if final.exists():
            output = final
        import numpy as np
        try:
            stamp = (output, output.stat().st_mtime_ns)
            if self.stamp == stamp:
                return
            with np.load(output, allow_pickle=False) as packet:
                meta = json.loads(str(packet['meta']))
                images = packet['images']
        except FileNotFoundError:
            return
        self.show_packet(meta, images)
        self.stamp = stamp

    def show_packet(self, meta, images):
        import numpy as np
        icons = []
        for i, image in enumerate(images):
            key = str(i)
            preview = _previews[key] if key in _previews else _previews.new(key)
            height, width = image.shape[:2]
            preview.image_size = width, height
            preview.image_pixels = image.view(np.int32).reshape(-1).tolist()
            icons.append(preview.icon_id)
        self.icons, self.meta = icons, meta
        redraw()


def query_render_source(context, area):
    if not area or area.type != 'IMAGE_EDITOR':
        return context.view_layer, ''
    import _cycles
    space = area.spaces.active
    if not space.image or space.image.type != 'RENDER_RESULT':
        return None, ''
    user = space.image_user
    source = _cycles.query_render_source(context.scene.as_pointer(), space.image.as_pointer(),
                                         user.multilayer_layer, user.as_pointer())
    if not source:
        return None, ''
    name, view = source
    return context.scene.view_layers.get(name), view


def query_display_key(scene):
    view = scene.view_settings
    balance = (view.white_balance_temperature, view.white_balance_tint) if view.use_white_balance else None
    curves = None
    if view.use_curve_mapping:
        mapping = view.curve_mapping
        curves = (mapping.tone, mapping.extend, tuple(mapping.black_level), tuple(mapping.white_level),
                  tuple(tuple((point.handle_type, *point.location) for point in curve.points)
                        for curve in mapping.curves))
    return (scene.display_settings.display_device, view.view_transform, view.look,
            view.exposure, view.gamma, balance, curves)


def detected_gpu_ipr(context):
    from .engine import _query_viewports
    if not _query_viewports:
        return False
    layer, render_view = query_render_source(context, context.area)
    if (not layer or render_view or context.scene.cycles.preview_pause or
            (context.scene.render.use_motion_blur and layer.use_motion_blur)):
        return False
    active = {(window, area): ready for (window, area, _), (_, uid, name, ready) in _query_viewports.items()
              if ready and uid == context.scene.session_uid and name == layer.name}
    if not active:
        return 0
    return max((active.get((window.as_pointer(), area.as_pointer()), 0)
                for window in context.window_manager.windows for area in window.screen.areas
                if area.type == 'VIEW_3D' and valid_source(area)), default=0)


def viewport_hidden(layer, space):
    options = dict(view_layer=layer)
    if space is not None:
        options['viewport'] = space
    return frozenset(ob.name_full for ob in layer.objects if not ob.visible_get(**options))


def viewport_lighting(space):
    shading = space.shading if space else None
    if not shading or shading.use_scene_world_render:
        return (shading.use_scene_lights_render if shading else True, True, '', 0.0, 1.0, 1.0)
    return (shading.use_scene_lights_render, False, shading.selected_studio_light.path,
            shading.studiolight_rotate_z, shading.studiolight_intensity, shading.studiolight_background_alpha)


def render_visible(layer):
    # Objects linked in multiple collections render if any included path enables them.
    visible = set()
    pending = [layer.layer_collection]
    while pending:
        entry = pending.pop()
        if entry.exclude or entry.collection.hide_render:
            continue
        visible.update(ob for ob in entry.collection.objects if not ob.hide_render)
        pending.extend(entry.children)
    return visible


def geometry_depends_on_viewport(modifier, dependencies):
    tree = modifier.node_group
    if not tree:
        return False
    # Follow only the actual modifier output and exported attribute fields. At group
    # boundaries the interface identifier selects the individual input or output.
    def active_output(group):
        return next((n for n in group.nodes if n.type == 'GROUP_OUTPUT' and n.is_active_output), None)

    output = active_output(tree)
    if not output:
        return False
    links = {}
    def sources(socket):
        group = socket.id_data
        if group not in links:
            inputs = {}
            for link in group.links:
                if (link.is_valid and not link.is_muted and link.to_socket.enabled and
                        not link.to_socket.is_unavailable and not link.from_socket.is_unavailable):
                    inputs.setdefault(link.to_socket, []).append(link.from_socket)
            links[group] = inputs
        return links[group].get(socket, ())

    def track_geometry_input(socket, parents):
        # Follow constant ID sockets through reroutes and group/modifier interfaces.
        # A computed selector with unknown dependencies needs a render dependency graph.
        visited = set()
        while (socket, parents) not in visited:
            visited.add((socket, parents))
            connected = sources(socket)
            if not connected:
                target = getattr(socket, 'default_value', None)
                break
            source, = connected
            node = source.node
            if node.type == 'REROUTE':
                socket = node.inputs[0]
            elif node.type == 'GROUP_INPUT' and parents:
                socket = next(s for s in parents[-1].inputs if s.identifier == source.identifier)
                parents = parents[:-1]
            elif node.type == 'GROUP_INPUT':
                prop = getattr(modifier.properties.inputs, source.identifier, None)
                if not prop or prop.type != 'VALUE':
                    return False
                target = prop.value
                break
            elif node.bl_idname in {'GeometryNodeInputObject', 'GeometryNodeInputCollection'} and not node.mute:
                target = node.object if source.type == 'OBJECT' else node.collection
                break
            else:
                return False
        else:
            return False
        if target:
            dependencies.append(target)
        return True

    geometry = next((s for s in output.inputs if s.type == 'GEOMETRY'), None)
    attributes = getattr(modifier.properties, 'outputs', None)
    pending = []
    for socket in output.inputs:
        exported = getattr(attributes, socket.identifier, None)
        if socket == geometry or getattr(exported, 'attribute_name', ''):
            pending.extend((src, ()) for src in sources(socket))
    visited = set()
    while pending:
        source, parents = pending.pop()
        if (source, parents) in visited:
            continue
        visited.add((source, parents))
        node = source.node
        if node.mute:
            inputs = [link.from_socket for link in node.internal_links if link.to_socket == source]
        elif node.bl_idname == 'GeometryNodeIsViewport':
            return True
        elif ((node.bl_idname == 'GeometryNodeObjectInfo' and source.type == 'GEOMETRY') or
              node.bl_idname == 'GeometryNodeCollectionInfo'):
            socket = node.inputs['Object' if node.bl_idname == 'GeometryNodeObjectInfo' else 'Collection']
            if not track_geometry_input(socket, parents):
                return True
            inputs = node.inputs
        elif node.type == 'GROUP':
            inner = active_output(node.node_tree) if node.node_tree else None
            inputs = [s for s in inner.inputs if s.identifier == source.identifier] if inner else []
            parents += (node,)
        elif node.type == 'GROUP_INPUT':
            inputs = [s for s in parents[-1].inputs if s.identifier == source.identifier] if parents else []
            parents = parents[:-1]
        elif node.bl_idname == 'GeometryNodeSwitch':
            condition, off, on = (node.inputs[name] for name in ('Switch', 'False', 'True'))
            if not sources(condition):
                inputs = [on if condition.default_value else off]
            elif (sources(on) == sources(off) and
                  (sources(on) or getattr(on, 'default_value', None) == getattr(off, 'default_value', None))):
                inputs = [on]
            else:
                inputs = node.inputs
        else:
            inputs = node.inputs
        pending.extend((src, parents) for socket in inputs for src in sources(socket))
    return False


def modifiers_match_render(ob, render, dependencies):
    for modifier in ob.modifiers:
        if modifier.show_viewport != modifier.show_render:
            return False
        if not modifier.show_render:
            continue
        if modifier.type == 'SCREW' and modifier.steps != modifier.render_steps:
            return False
        if modifier.type in {'SUBSURF', 'MULTIRES'}:
            sculpt = modifier.type == 'MULTIRES' and ob.mode == 'SCULPT'
            preview = modifier.sculpt_levels if sculpt else modifier.levels
            final = modifier.render_levels
            if render.use_simplify:
                if not sculpt:
                    preview = min(preview, render.simplify_subdivision)
                final = min(final, render.simplify_subdivision_render)
            if preview != final:
                return False
        if modifier.type == 'NODES' and geometry_depends_on_viewport(modifier, dependencies):
            return False
    return True


def render_geometry_matches(layer, space):
    visible = render_visible(layer)
    for ob in layer.objects:
        if ob.visible_get(view_layer=layer, viewport=space) != (ob in visible):
            return False
    # Instance sources can belong to an unlinked collection: checking only layer
    # bases misses their viewport/render switches and their geometry modifiers.
    pending = list(visible)
    seen = set()
    collections = set()
    while pending:
        source = pending.pop()
        if source in seen:
            continue
        seen.add(source)
        if isinstance(source, bpy.types.Collection):
            # Geometry Nodes can access source geometry even when its layer base is hidden.
            if source.hide_render != source.hide_viewport or any(
                    child.hide_render != child.hide_viewport for child in source.objects):
                return False
            pending.extend(source.children)
            pending.extend(source.objects)
            continue
        ob = source
        if (ob.show_instancer_for_viewport != ob.show_instancer_for_render or
                not modifiers_match_render(ob, layer.id_data.render, pending)):
            return False
        instanced = [ob.instance_collection] if ob.instance_type == 'COLLECTION' and ob.instance_collection else []
        while instanced:
            collection = instanced.pop()
            if collection in collections:
                continue
            collections.add(collection)
            if collection.hide_render != collection.hide_viewport:
                return False
            if collection.hide_render:
                continue
            instanced.extend(collection.children)
            for child in collection.objects:
                if child.hide_render != child.hide_viewport:
                    return False
                if not child.hide_render:
                    pending.append(child)
    return True


def viewport_camera(scene, space, rv):
    camera = space.camera if rv.view_perspective == 'CAMERA' and space.use_local_camera else scene.camera
    return camera if camera and camera.type == 'CAMERA' else None


def viewport_clip(space, rv):
    if rv.view_perspective == 'ORTHO':
        return (-space.clip_end * .5, space.clip_end * .5)
    return (space.clip_start, space.clip_end)


def compatible_viewport(ctx, job, check_geometry=True, owner_only=None):
    from .engine import _query_viewports
    scene = ctx.scene
    target_layer = scene.view_layers[job['layer']]
    if job.get('render_view') or scene.cycles.preview_pause or (
            scene.render.use_motion_blur and target_layer.use_motion_blur):
        return None
    mode = job.get('visibility', 'VIEWPORT' if 'view' in job else 'RENDER')
    entries = sorted(_query_viewports.items(), key=lambda entry: (not entry[1][3], entry[0] != _runtime.target))
    for key, (owner, uid, layer, _) in entries:
        if uid != scene.session_uid or layer != job['layer'] or (owner_only and owner != owner_only):
            continue
        source_view = 'view' in job and key == _runtime.target
        if 'view' in job and not source_view and not job['view'].get('projection'):
            continue
        if 'view' not in job and (not scene.camera or scene.cycles.use_overscan):
            continue
        for window in ctx.window_manager.windows:
            if window.as_pointer() != key[0] or window.view_layer != target_layer:
                continue
            area = next((a for a in window.screen.areas if a.as_pointer() == key[1]), None)
            if not area or not valid_source(area) or area.type != 'VIEW_3D':
                continue
            space = area.spaces.active
            w, h = job['frame_size']
            region = next((r for r in area.regions if r.as_pointer() == key[2]), None)
            if region is None or viewport_resolution(ctx, region) != (w, h):
                continue
            with ctx.temp_override(window=window, area=area, region=region):
                rv = ctx.region_data or space.region_3d
                depsgraph = ctx.evaluated_depsgraph_get()
            view = job.get('view')
            if view is None or 'clip' in view:
                camera = viewport_camera(scene, space, rv)
                if rv.view_perspective == 'CAMERA' and camera:
                    if camera.name_full != (view['camera'] if view else scene.camera.name_full):
                        continue
                    camera = camera.evaluated_get(depsgraph)
                    native_clip = (camera.data.clip_start, camera.data.clip_end)
                else:
                    native_clip = viewport_clip(space, rv)
                    if view is None or view.get('use_dof'):
                        continue
                if view is not None and tuple(view['clip']) != native_clip:
                    continue
            if source_view and mode == 'VIEWPORT':
                return owner
            if viewport_lighting(space) != tuple(job.get('viewport_lighting', viewport_lighting(None))):
                continue
            if not source_view:
                if 'view' in job:
                    from mathutils import Matrix
                    transform = Matrix(job['view']['matrix']).inverted()
                    projection = job['view']['projection']
                else:
                    if rv.view_perspective != 'CAMERA' or scene.camera.data.type not in {'PERSP', 'ORTHO'}:
                        continue
                    camera = scene.camera.evaluated_get(depsgraph)
                    projection = camera.calc_matrix_camera(depsgraph, x=w, y=h,
                        scale_x=scene.render.pixel_aspect_x, scale_y=scene.render.pixel_aspect_y)
                    transform = camera.matrix_world.normalized().inverted()
                if (max(abs(rv.view_matrix[i][j] - transform[i][j]) for i in range(4) for j in range(4)) >= 1e-5 or
                    max(abs(rv.window_matrix[i][j] - projection[i][j]) for i in (0, 1, 3) for j in range(4)) >= 1e-5):
                    continue
            if check_geometry:
                if mode == 'RENDER':
                    if not render_geometry_matches(target_layer, space):
                        continue
                elif viewport_hidden(target_layer, space) != _runtime.visible_state:
                    continue
            return owner
    return None


def query_batches(job):
    x0, y0, width, height = job['rect']
    stride = min(width, 32)
    stripe_height = max(1, 256 // stride)
    start = 0
    while start < job['samples']:
        count = min(1 if start == 0 else 8, job['samples'] - start)
        interval = job.get('photon_interval')
        if interval:
            count = min(count, interval - start % interval)
        for y in range(0, height, stripe_height):
            for x in range(0, width, stride):
                yield (x0+x, y0+y, min(stride, width-x), min(stripe_height, height-y), start, count)
        start += count


def split_query_batch(batch):
    x, y, w, h, start, count = batch
    if count > 1:
        n = count // 2
        return (x, y, w, h, start, n), (x, y, w, h, start+n, count-n)
    if w >= h and w > 1:
        n = w // 2
        return (x, y, n, h, start, count), (x+n, y, w-n, h, start, count)
    if h > 1:
        n = h // 2
        return (x, y, w, n, start, count), (x, y+n, w, h-n, start, count)
    return None


class LiveGPUQuery:
    streams = itertools.count(1)

    def __init__(self, owner, job, scene):
        from .lpe_query_worker import QueryFilm
        self.owner = owner
        self.stream = next(self.streams)
        self.photon_builds = self.photon_reuses = 0
        self.film = QueryFilm(job, scene)
        self.ticket = None
        self.batches = query_batches(job)
        self.batch = next(self.batches)
        self.retry = []
        self.revision = None
        self.published = 0.
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='Cycles query results')
        self.fold = None
        self.wait_started = None
        self.next_try = 0.
        self.poll_delay = .01

    def close(self):
        import _cycles
        from .engine import _query_viewports
        self.ticket = None
        # A released viewport session no longer owns any query memory.
        if self.stream and any(entry[0] == self.owner for entry in _query_viewports.values()):
            _cycles.query_gpu_release(self.owner, self.stream)
        self.stream = 0
        self.executor.shutdown(wait=False, cancel_futures=True)

    def accumulate(self, data, publish, done):
        # Plain sample data and an OCIO processor created on the main thread.
        self.film.add(data)
        return self.film.packet(done) if publish else None

    def submit(self, rt, job):
        import _cycles
        if rt.paused or time.monotonic() < self.next_try:
            return None
        x, y, w, h, start, count = self.batch
        rx, ry, rw, rh = job['rect']
        last_slice = (x + w == rx + rw and y + h == ry + rh and start + count == job['samples'])
        self.ticket = _cycles.query_gpu_submit(self.owner, job['frame_size'], (x, y, w, h),
                                              start, count, job.get('total_light', False),
                                              self.stream, last_slice)
        self.poll_delay = .01
        return None if self.ticket is not None else 'Viewport session closed'

    def step(self, rt, context, job):
        import _cycles
        if compatible_viewport(context, job, check_geometry=False, owner_only=self.owner) != self.owner:
            from .engine import _query_viewports
            if self.revision is None and any(entry[0] == self.owner for entry in _query_viewports.values()):
                return 'Scene or projection requires the CPU query'
            return 'Viewport session closed'
        if self.fold is not None:
            if not self.fold.done():
                return None
            preview = self.fold.result()
            self.fold = None
            if preview is not None:
                rt.show_packet(*preview)
                if rt.meta.get('done'):
                    return None
        if self.ticket is None:
            return self.submit(rt, job)
        packet = _cycles.query_gpu_poll(self.ticket, True)
        if packet is None:
            self.poll_delay = min(.03, self.poll_delay * 1.5)
            return None
        self.ticket = None
        error, revision, rt.gpu_bytes, data, builds, reuses = packet
        self.photon_builds += builds
        self.photon_reuses += reuses
        if error in {'Viewport GPU scene is not resident', 'Viewport projection does not match the selection'}:
            # Progressive viewport startup can briefly use a coarser raster.
            now = time.monotonic()
            if self.wait_started is None:
                self.wait_started = now
            if error == 'Viewport GPU scene is not resident' or now - self.wait_started < 2:
                self.next_try = now + .1
                return None
        else:
            self.wait_started = None
        if error == 'GPU query event buffer full':
            split = split_query_batch(self.batch)
            if split:
                self.batch, later = split
                self.retry.append(later)
                return None
        if error or (self.revision is not None and self.revision != revision):
            return error or 'Viewport scene changed'
        # The scene may have changed after selection and before its first completed
        # batch. Check evaluated visibility once before accepting this GPU sequence.
        if self.revision is None and compatible_viewport(context, job, owner_only=self.owner) != self.owner:
            return 'Scene or projection requires the CPU query'
        self.revision = revision
        self.batch = self.retry.pop() if self.retry else next(self.batches, None)
        done = self.batch is None
        if done:
            self.stream = 0  # The last successful slice already released its workspace.
        now = time.monotonic()
        publish = done or rt.paused or now - self.published >= .4
        if publish:
            self.published = now
        self.fold = self.executor.submit(self.accumulate, data, publish, done)
        # Fold the previous tile on the CPU while the viewport schedules one more short slice.
        return None if done else self.submit(rt, job)


def redraw():
    wm = bpy.context.window_manager
    if wm:
        for window in wm.windows:
            for area in window.screen.areas:
                if area.type in {'VIEW_3D', 'IMAGE_EDITOR', 'NODE_EDITOR'}:
                    area.tag_redraw()


def target_id(window, area, region):
    return window.as_pointer(), area.as_pointer(), region.as_pointer()


def valid_source(area):
    space = area.spaces.active
    return ((area.type == 'VIEW_3D' and space.shading.type == 'RENDERED') or
            (area.type == 'IMAGE_EDITOR' and space.image and space.image.type == 'RENDER_RESULT'))


def target_under(context, event):
    for area in context.window.screen.areas:
        if not valid_source(area):
            continue
        for region in area.regions:
            x, y = event.mouse_x - region.x, event.mouse_y - region.y
            if region.type == 'WINDOW' and 0 <= x < region.width and 0 <= y < region.height:
                return area, region, (x, y)
    return None


def crop_interval(a, b, size):
    lo, hi = sorted((a * size, b * size))
    first = min(size - 1, max(0, math.floor(lo + 1e-6)))
    return first, min(size, max(first + 1, math.ceil(hi - 1e-6)))


def region_coordinate(area, region, point):
    if area.type == 'IMAGE_EDITOR':
        return tuple(region.view2d.region_to_view(*point))
    return point[0] / region.width, point[1] / region.height


def settings(context):
    return context.window_manager.cycles_contribution_query


def viewport_resolution(context, region, *, gpu=True):
    # The selection stays normalized. Convert it once to the camera grid of
    # the resident GPU, before quantizing its bounds and tiling the request.
    if gpu:
        from .engine import _query_input_sizes
        raster = _query_input_sizes.get(region.as_pointer())
        if raster:
            return raster
    size = context.scene.render.preview_pixel_size
    if size == 'AUTO':
        divisor = 2 if context.preferences.system.pixel_size > 1.5 else 1
    else:
        divisor = int(size)
    return max(1, region.width // divisor), max(1, region.height // divisor)


def build_request(context, area, region):
    scene = context.scene
    space = area.spaces.active
    controls = settings(context)
    rt = _runtime
    rt.source_area_type = area.type
    visibility = controls.visibility
    view_space = space if area.type == 'VIEW_3D' else None
    layer, render_view = query_render_source(context, area)
    if layer is None:
        return None
    # Color-management edits notify the display without tagging the scene depsgraph.
    display_key = query_display_key(scene)
    if rt.display_key != display_key:
        rt.display_key = display_key
        rt.display_revision += 1
        rt.snapshot = None
    # Changing a view's camera suffix need not tag any object's geometry or transform.
    # The worker resolves the camera from this mapping in the saved scene.
    eyes = None
    if render_view and scene.render.use_multiview:
        eyes = (scene.render.views_format, scene.camera.session_uid if scene.camera else None,
                tuple((v.name, v.use, v.camera_suffix) for v in scene.render.views),
                tuple((obj.name_full, obj.session_uid) for obj in scene.objects if obj.type == 'CAMERA'))
    scope = (scene.session_uid, layer.name, layer.as_pointer(), eyes, visibility, controls.device,
             view_space.as_pointer() if view_space else 0,
             bool(view_space and view_space.local_view),
             bool(view_space and view_space.use_local_collections))
    if rt.visibility_dirty or rt.visibility_key != scope:
        if visibility == 'VIEWPORT':
            state = viewport_hidden(layer, view_space)
        else:
            state = frozenset(ob.name_full for ob in render_visible(layer))
            if controls.device == 'GPU':
                # Changing only an eye can make a previously equivalent GPU scene
                # diverge from final visibility without changing any render flag.
                state = state, viewport_hidden(layer, view_space)
        if state != rt.visible_state or rt.visibility_key != scope:
            rt.visibility_revision += 1
            rt.snapshot = None
        rt.visible_state, rt.visibility_key, rt.visibility_dirty = state, scope, False
    job = dict(scene=scene.name, layer=layer.name, samples=controls.samples,
               limit=controls.limit, device=controls.device, total_light=controls.mode == 'TOTAL',
               visibility=visibility, visibility_revision=rt.visibility_revision, display_revision=rt.display_revision)
    if render_view:
        job['render_view'] = render_view
    if view_space and visibility == 'VIEWPORT':
        job['viewport_lighting'] = viewport_lighting(view_space)
    if scene.cycles.caustics_method == 'LIGHT_TRACING':
        job['device'] = 'GPU'
        job['lt_backend'] = context.preferences.addons[__package__].preferences.compute_device_type
    if scene.cycles.caustics_method == 'PHOTON':
        job['photon_interval'] = max(1, scene.cycles.photon_caustics_update_interval)
    threads = getattr(os, 'process_cpu_count', os.cpu_count)() or 1
    if scene.render.threads_mode == 'FIXED':
        threads = min(threads, scene.render.threads)
    job['threads'] = max(1, threads - 2)
    (x1, y1), (x2, y2) = _runtime.rect
    border = None
    if area.type == 'IMAGE_EDITOR':
        r = scene.render
        width = max(1, r.resolution_x * r.resolution_percentage // 100)
        height = max(1, r.resolution_y * r.resolution_percentage // 100)
        if r.use_border:
            import numpy as np
            # Blender multiplies the RNA border by the frame extent in single precision.
            bx, by = int(np.float32(r.border_min_x * width)), int(np.float32(r.border_min_y * height))
            ex, ey = int(np.float32(r.border_max_x * width)), int(np.float32(r.border_max_y * height))
            border = (bx, by, ex, ey)
            if r.use_crop_to_border:
                x1, x2 = (bx + x1 * (ex - bx)) / width, (bx + x2 * (ex - bx)) / width
                y1, y2 = (by + y1 * (ey - by)) / height, (by + y2 * (ey - by)) / height
    else:
        rv = context.region_data or space.region_3d
        width, height = viewport_resolution(context, region, gpu=job['device'] == 'GPU')
        matrix = rv.window_matrix
        aspect = region.height / region.width
        persp = rv.is_perspective
        camera = viewport_camera(scene, space, rv)
        data = camera.evaluated_get(context.evaluated_depsgraph_get()).data if camera else None
        job['view'] = dict(matrix=[list(row) for row in rv.view_matrix.inverted()],
                           projection=[list(row) for row in matrix],
                           type='PERSP' if persp else 'ORTHO', lens=18 * matrix[0][0],
                           scale=2 / matrix[0][0],
                           shift=(.5 * matrix[0][2], .5 * matrix[1][2] * aspect) if persp else
                                 (-.5 * matrix[0][3], -.5 * matrix[1][3] * aspect),
                           clip=(data.clip_start, data.clip_end) if data else viewport_clip(space, rv),
                           camera=camera.name_full if camera else None, use_dof=bool(data and data.dof.use_dof),
                           camera_view=rv.view_perspective == 'CAMERA')
    x, xend = crop_interval(x1, x2, width)
    y, yend = crop_interval(y1, y2, height)
    if border:
        bx, by, ex, ey = border
        if x < bx or y < by or xend > ex or yend > ey:
            job['clipped_to_render_region'] = True
            x, y, xend, yend = max(x, bx), max(y, by), min(xend, ex), min(yend, ey)
    job.update(frame_size=(width, height), rect=(x, y, max(0, xend - x), max(0, yend - y)))
    return job


def tick():
    rt = _runtime
    if not rt or not rt.target:
        return .15
    try:
        for window in bpy.context.window_manager.windows:
            if window.as_pointer() != rt.target[0]:
                continue
            for area in window.screen.areas:
                if area.as_pointer() != rt.target[1] or not valid_source(area):
                    continue
                region = next((r for r in area.regions if r.as_pointer() == rt.target[2]), None)
                if not region:
                    continue
                with bpy.context.temp_override(window=window, area=area, region=region):
                    if rt.stopped:
                        return .15
                    job = build_request(bpy.context, area, region)
                    if job is None:
                        message = 'Select a rendered view layer to query contributions'
                        if rt.message != message:
                            rt.restart()
                            rt.signature, rt.extent, rt.pending = None, (0, 0), 0
                            rt.backend = rt.reason = ''
                            rt.message = message
                        return .15
                    sig = (json.dumps(job), bpy.context.scene.frame_current_final, rt.scene_revision)
                    if sig != rt.signature:
                        scene_fields = {'visibility_revision', 'viewport_lighting'}
                        if (rt.gpu and rt.gpu.revision is not None and rt.signature and
                                rt.signature[1] == sig[1] and
                                any(rt.request.get(k) != job.get(k) for k in scene_fields) and
                                all(rt.request.get(k) == v for k, v in job.items() if k not in scene_fields)):
                            rt.advance_gpu(bpy.context, job, 'Viewport scene changed')
                            return .15
                        changed_mode = any(rt.request.get(key) != job.get(key)
                                           for key in ('device', 'visibility', 'visibility_revision'))
                        if (rt.gpu and not changed_mode and
                                compatible_viewport(bpy.context, job, check_geometry=False,
                                                    owner_only=rt.gpu.owner) != rt.gpu.owner):
                            rt.advance_gpu(bpy.context, job)
                            return .15
                        if rt.signature and (sig[1] != rt.signature[1] or job['scene'] != rt.scene):
                            rt.snapshot = None
                        rt.signature = sig
                        rt.extent = job['rect'][2:]
                        rt.restart()
                    if rt.pending and not rt.paused and time.monotonic() >= rt.pending:
                        if all(job['rect'][2:]):
                            rt.launch(bpy.context, job)
                        else:
                            rt.backend, rt.pending = '', 0
                            rt.message = 'Selection is outside the render region'
                            redraw()
                    if rt.gpu:
                        rt.advance_gpu(bpy.context, job)
                    if rt.process:
                        rt.read_preview()
                        code = rt.process.poll()
                        if code is not None:
                            rt.read_preview()
                            rt.process = None
                            rt.message = 'Completed'
                            if code or not rt.meta.get('done'):
                                lines = (Path(rt.folder.name) / 'worker.log').read_text(
                                    encoding='utf8', errors='replace').splitlines()
                                rt.message = next((line for line in reversed(lines) if 'Error:' in line and
                                                   'Error: script failed, file:' not in line),
                                                  'GPU query did not complete' if job.get('lt_backend') else
                                                  'CPU query did not complete')
                            redraw()
                return rt.gpu.poll_delay if rt.gpu and not rt.paused else .12
        rt.clear()
    except Exception as exc:
        rt.clear(read_latest=False)
        rt.message = str(exc)
        redraw()
    return .15


class CYCLES_PG_contribution_query(PropertyGroup):
    def get_visibility(self):
        # Follow the selected editor until the artist explicitly pins one of the two modes.
        return self.get('visibility', int(not _runtime or _runtime.source_area_type != 'VIEW_3D'))

    def set_visibility(self, value):
        self['visibility'] = value

    visibility: EnumProperty(
        name='Query Visibility',
        description="QCycles: Choose which object visibility settings to use for the query",
        items=(
            ('VIEWPORT', 'Viewport', 'QCycles: Use viewport object and collection visibility, including local view',
             'RESTRICT_VIEW_OFF', 0),
            ('RENDER', 'Render', 'QCycles: Use final render object and collection visibility',
             'RESTRICT_RENDER_OFF', 1)),
        get=get_visibility, set=set_visibility)
    device: EnumProperty(
        name='Query Device',
        description="QCycles: Choose the device for the contribution query",
        items=(('CPU', 'CPU', 'QCycles: Run the query in a separate CPU worker'),
               ('GPU', 'GPU', 'QCycles: Use a compatible NVIDIA viewport, otherwise use CPU')),
        default='CPU')
    samples: IntProperty(
        name='Query Samples', min=1, soft_max=4096, default=256,
        description="QCycles: Number of samples per pixel in the query region")
    limit: IntProperty(
        name='Sampling Results', min=1, max=10, default=6,
        description="QCycles: Maximum number of paths to show")
    mode: EnumProperty(
        name='Query Mode',
        description="QCycles: Rank individual paths or group them by route",
        items=(('EVENTS', 'Detailed Paths', 'QCycles: Rank each scattering event sequence separately'),
               ('TOTAL', 'Total Light', 'QCycles: Group all events on the same ordered object and material route')),
        default='EVENTS')
    detail: EnumProperty(
        name='Event Detail',
        description="QCycles: Choose how much path detail to show",
        items=(('SHORT', 'Compact', 'QCycles: Show abbreviated events'),
               ('FULL', 'Detailed', 'QCycles: Show all event details')),
        default='SHORT')


class CYCLES_OT_query_select_window(Operator):
    bl_description = "QCycles: Drag to select pixels for a contribution query"
    bl_idname = 'cycles.query_select_window'
    bl_label = 'Select Contribution Query Region'
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        self.selection_token = _runtime.selection_token
        context.window.cursor_modal_set('CROSSHAIR')
        _runtime.cursor_windows.append(context.window)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        if _runtime and self.selection_token is _runtime.selection_token:
            _runtime.end_selection()
            redraw()

    def modal(self, context, event):
        rt = _runtime
        if not rt or not rt.selecting or self.selection_token is not rt.selection_token:
            return {'CANCELLED'}
        if event.type in {'ESC', 'RIGHTMOUSE'}:
            rt.end_selection()
            redraw()
            return {'CANCELLED'}
        hit = target_under(context, event)
        if not rt.drag:
            if hit and event.type == 'LEFTMOUSE' and event.value == 'PRESS':
                area, region, point = hit
                rt.drag = [target_id(context.window, area, region), point, point]
                redraw()
                return {'RUNNING_MODAL'}
            return {'PASS_THROUGH'}
        target, first, _ = rt.drag
        if context.window.as_pointer() != target[0]:
            return {'PASS_THROUGH'}
        area = next((a for a in context.window.screen.areas if a.as_pointer() == target[1]), None)
        region = next((r for r in area.regions if r.as_pointer() == target[2]), None) if area else None
        if not region:
            rt.end_selection()
            return {'CANCELLED'}
        point = (min(region.width, max(0, event.mouse_x - region.x)),
                 min(region.height, max(0, event.mouse_y - region.y)))
        rt.drag[2] = point
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            coords = [region_coordinate(area, region, p) for p in (first, point)]
            if any(max(p[i] for p in coords) < 0 or min(p[i] for p in coords) > 1 for i in (0, 1)):
                rt.end_selection()
                redraw()
                return {'CANCELLED'}
            rt.clear(False)
            rt.target = target
            rt.rect = [tuple(max(0., min(1., v)) for v in p) for p in coords]
            redraw()
            return {'FINISHED'}
        redraw()
        return {'RUNNING_MODAL'}


class CYCLES_OT_query_region(Operator):
    bl_description = "QCycles: Select the contribution query area"
    bl_idname = 'cycles.query_region'
    bl_label = 'Sampling Region'

    def invoke(self, context, event):
        if _runtime.selecting:
            _runtime.end_selection()
            redraw()
            return {'FINISHED'}
        targets = [(w, a) for w in context.window_manager.windows for a in w.screen.areas if valid_source(a)]
        if not targets:
            self.report({'INFO'}, tr('Open a rendered 3D View or Render Result to select pixels'))
            return {'CANCELLED'}
        _runtime.selecting, _runtime.drag = True, None
        _runtime.selection_token = object()
        targets.append((context.window, context.area))
        visited = set()
        for window, area in targets:
            if window.as_pointer() in visited:
                continue
            visited.add(window.as_pointer())
            region = next(r for r in area.regions if r.type == 'WINDOW')
            with context.temp_override(window=window, area=area, region=region):
                bpy.ops.cycles.query_select_window('INVOKE_DEFAULT')
        redraw()
        return {'FINISHED'}


class CYCLES_OT_query_play(Operator):
    bl_description = "QCycles: Start or pause sampling in the selected area"
    bl_idname = 'cycles.query_play'
    bl_label = 'Start Contribution Query'

    def invoke(self, context, event):
        rt = _runtime
        if not rt.target:
            return bpy.ops.cycles.query_region('INVOKE_DEFAULT')
        return self.execute(context)

    def execute(self, context):
        rt = _runtime
        if not rt.target:
            return {'CANCELLED'}
        if rt.meta.get('done') or not (rt.pending or rt.process or rt.gpu):
            rt.paused = False
            rt.snapshot = None
            rt.restart()
        else:
            rt.paused = not rt.paused
            if rt.process and rt.request:
                gate = Path(rt.request['output']).with_suffix('.pause')
                if rt.paused:
                    gate.touch()
                else:
                    gate.unlink(missing_ok=True)
            rt.message = 'Paused' if rt.paused else 'Sampling'
        redraw()
        return {'FINISHED'}


class CYCLES_OT_query_clear(Operator):
    bl_description = "QCycles: Clear the selected area and query results"
    bl_idname = 'cycles.query_clear'
    bl_label = 'Clear Region'

    def execute(self, context):
        _runtime.clear()
        return {'FINISHED'}


def overlay():
    import gpu
    from gpu_extras.batch import batch_for_shader
    ctx = bpy.context
    rt = _runtime
    if not rt or not ctx.region or ctx.region.type != 'WINDOW':
        return
    key = target_id(ctx.window, ctx.area, ctx.region)
    if rt.drag and key == rt.drag[0]:
        (x1, y1), (x2, y2) = rt.drag[1:]
    elif rt.rect and key == rt.target:
        if ctx.area.type == 'IMAGE_EDITOR':
            (x1, y1), (x2, y2) = [ctx.region.view2d.view_to_region(*p, clip=False) for p in rt.rect]
        else:
            (x1, y1), (x2, y2) = [(u * ctx.region.width, v * ctx.region.height) for u, v in rt.rect]
    else:
        return
    pts = []
    x1, x2 = sorted((x1, x2))
    y1, y2 = sorted((y1, y2))
    for x in range(max(0, int(x1)), min(ctx.region.width, int(x2)), 10):
        for y in (y1, y2):
            pts.extend(((x, y), (min(x + 6, x2), y)))
    for y in range(max(0, int(y1)), min(ctx.region.height, int(y2)), 10):
        for x in (x1, x2):
            pts.extend(((x, y), (x, min(y + 6, y2))))
    if pts:
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
        batch = batch_for_shader(shader, 'LINES', {'pos': pts})
        shader.bind()
        shader.uniform_float('color', (.15, 1., .25, 1.))
        batch.draw(shader)

def item_socket(node, index=0):
    identifier = 'Item_%d' % node.path_items[index].identifier
    return next(sock for sock in node.inputs if sock.identifier == identifier)


def resolve(data, name, ids=None):
    if ids is None:
        matches = [item for item in data if item.name == name]
    else:
        uid = ids.get(name)
        matches = [item for item in data if item.session_uid == uid]
    if len(matches) != 1:
        raise ValueError(tr('Missing or ambiguous datablock') + ': ' + name)
    return matches[0]


def unique_output_name(tree, base):
    used = {socket.name for node in tree.nodes if node.bl_idname == 'LPENodeOutput'
            for socket in node.inputs if socket.identifier.startswith('Item_')}
    # RenderPass.name also contains the four-byte public LPE_ prefix.
    for index in itertools.count():
        suffix = f'.{index:03d}' if index else ''
        name = base.encode('utf8')[:59 - len(suffix)].decode('utf8', 'ignore') + suffix
        if name not in used:
            return name


def write_route(layer, row, material, source_ids=None):
    object_ids = source_ids['OBJECT'] if source_ids is not None else None
    material_ids = source_ids['MATERIAL'] if source_ids is not None else None
    specs = []
    for i, (kind, obj, mat, event, instance) in enumerate(row['path']):
        if i == 0 and kind == 'WORLD':
            specs.append(('LPENodeWorld', None, 'Photon' if row['photon'] else 'Total Light'))
        elif i == 0 and kind == 'LIGHT':
            specs.append(('LPENodeLight', resolve(bpy.data.objects, obj, object_ids),
                          'Photon' if row['photon'] else 'Total Light'))
        else:
            data = (resolve(bpy.data.materials, mat, material_ids) if material else
                    resolve(bpy.data.objects, obj, object_ids))
            output = ('Emission' if i == 0 else 'Total Light' if row.get('total_light') else
                      EVENTS[event & 255])
            specs.append(('LPENodeMaterial' if material else 'LPENodeObject', data, output))
    tree = layer.lpe_node_tree
    fresh = tree is None
    if fresh:
        tree = bpy.data.node_groups.new('Light Paths', 'LPENodeTree')
        layer.lpe_node_tree = tree
    made = []
    try:
        if not tree.is_editable:
            raise ValueError(tr('The current LPE tree is read-only'))
        y = min((n.location.y - max(n.dimensions.y, 140) for n in tree.nodes), default=0) - 64
        socket = None
        for i, (node_type, data, output) in enumerate(specs):
            node = tree.nodes.new(node_type)
            made.append(node)
            if not row.get('total_light'):
                node.route_match = 'CASTER' if row['path'][i][3] & 256 else 'EXACT'
            node.location = (i * 215, y)
            if data is not None:
                item_socket(node).default_value = data
            if socket is not None:
                tree.links.new(socket, node.inputs['Light Path'])
            socket = node.outputs[output]
        target = tree.nodes.new('LPENodeOutput')
        made.append(target)
        target.location = (len(specs) * 215, y)
        source = specs[0][1]
        if isinstance(source, bpy.types.Object) and source.type == 'LIGHT':
            # Generate the channel only once. The stored channel survives save/reload,
            # and the ID pointer resolves the artist-facing name even after a rename.
            lamp = source.data
            target["cycles_query_light"] = lamp
            base = "Light_%d" % lamp.session_uid
        else:
            base = target.name + ' ' + (source.name if source else 'World')
        target.path_items.new(unique_output_name(tree, base))
        tree.links.new(socket, item_socket(target))
        import _cycles
        budget = _cycles.lpe_state_budget(tree.as_pointer(), layer.id_data.as_pointer(), layer.as_pointer())
        if budget['error'] or budget['exceeded']:
            raise ValueError(budget['error'] or tr('LPE state budget exceeded'))
    except Exception:
        if fresh:
            layer.lpe_node_tree = None
            bpy.data.node_groups.remove(tree)
        else:
            for node in reversed(made):
                tree.nodes.remove(node)
        raise


class CYCLES_OT_query_add(Operator):
    bl_description = "QCycles: Add the selected contribution to the LPE node tree"
    bl_idname = 'cycles.query_add'
    bl_label = 'Add Light Path'
    bl_options = {'UNDO'}
    index: IntProperty()
    material: BoolProperty()
    version: IntProperty()
    serial: IntProperty()
    route: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        rt = _runtime
        layer = context.scene.view_layers.get(rt.layer)
        if (context.scene.name != rt.scene or context.scene.session_uid != rt.scene_uid or
                layer is None or layer != rt.source_layer or
                self.serial != rt.serial or not rt.meta or
                (not self.route and (self.version != rt.meta.get('version') or
                                     not 0 <= self.index < len(rt.meta.get('rows', []))))):
            self.report({'INFO'}, tr('Query result changed'))
            return {'CANCELLED'}
        try:
            # The rank and preview version can change between drawing the button and clicking it.
            row = json.loads(self.route) if self.route else rt.meta['rows'][self.index]
            write_route(layer, row, self.material, rt.route_ids)
        except (KeyError, RuntimeError, ValueError) as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        return {'FINISHED'}


def _draw_query_choices(layout, props, property_name):
    row = layout.row(align=True)
    for item in props.bl_rna.properties[property_name].enum_items:
        row.prop_enum(props, property_name, item.identifier, text=item.name, icon=item.icon)


class QueryPanel:
    bl_region_type = 'UI'
    bl_category = 'Contribution Query'
    bl_label = 'Contribution Query'

    def draw(self, context):
        rt = _runtime
        props = settings(context)
        layout = self.layout
        width = context.region.width / (20 * max(1., context.preferences.system.ui_scale))
        region = layout.column(align=True)
        tools = region.row(align=True)
        tools.operator('cycles.query_region', icon='SELECT_SET', depress=rt.selecting)
        tools.operator('cycles.query_clear', text='', icon='X')
        if rt.paused:
            text, icon = 'Resume Query', 'PLAY'
        elif rt.target and (rt.process or rt.pending or rt.gpu) and not rt.meta.get('done'):
            text, icon = 'Pause Query', 'PAUSE'
        else:
            text, icon = 'Start Query', 'PLAY'
        play = region if width < 15 else tools
        play.operator('cycles.query_play', text=text, icon=icon)
        if rt.selecting:
            region.label_multiline(text='Drag a box in the rendered view or Render Result', icon='EYEDROPPER')
        if rt.target:
            w, h = rt.extent
            region.label(text=f'{w} × {h}  ({w*h})', translate=False, icon='SELECT_SET')
            if rt.request.get('clipped_to_render_region'):
                region.label_multiline(text='Sampling the intersection with the render region', icon='INFO')
            if w*h > 1024:
                region.label_multiline(text='Over 1024 pixels. CPU evaluation may be slow.', icon='INFO')
        if rt.message:
            count = rt.meta.get('samples')
            suffix = (' · %.1f spp' % count[0]) if count else ''
            if count and count[1]:
                suffix += ' · %.1f %s' % (count[1], tr('Photon Samples'))
            region.label_multiline(text=tr(rt.message) + suffix, translate=False)

        sampling = layout.box().column(align=True)
        sampling.label(text='Query Visibility')
        _draw_query_choices(sampling, props, 'visibility')
        sampling.separator()
        if context.scene.cycles.caustics_method != 'LIGHT_TRACING':
            _draw_query_choices(sampling, props, 'device')
        sampling.prop(props, 'samples')
        if rt.backend:
            info = tr(rt.backend)
            if rt.backend == 'GPU' and rt.gpu_bytes:
                info += ' · ' + (tr('Estimated extra GPU memory: %.1f MiB') % (rt.gpu_bytes / 1048576))
            sampling.label_multiline(text=info, translate=False)
            if rt.reason:
                sampling.label_multiline(text=tr(rt.reason), translate=False)

        ranking = layout.box().column(align=True)
        ranking.prop(props, 'limit')
        _draw_query_choices(ranking, props, 'mode')
        if props.mode == 'EVENTS':
            _draw_query_choices(ranking, props, 'detail')
        if not rt.icons:
            return
        overview = layout.box()
        if len(context.scene.view_layers) > 1:
            overview.label(text=rt.layer, icon='RENDERLAYERS', translate=False)
        overview.label(text='Local Render')
        overview.template_icon(icon_value=rt.icons[0], scale=6)
        for i, row in enumerate(rt.meta['rows']):
            box = layout.box()
            header = box.row(align=True)
            header.template_icon(icon_value=rt.icons[i+1], scale=3)
            header.label(text='%.2f%%' % (row['share'] * 100), translate=False)
            paths = box.split(factor=.5) if width >= 24 else box.column()
            for use_material in (False, True):
                if use_material and width < 24:
                    paths.separator()
                part = paths.column(align=True)
                part.label(text='Material Path' if use_material else 'Object Path',
                           icon='MATERIAL' if use_material else 'OBJECT_DATA')
                for kind, obj, mat, event, _ in row['path']:
                    name = obj if not use_material or kind in {'LIGHT', 'WORLD'} else mat
                    label = name or tr('Unknown')
                    if kind == 'LIGHT':
                        lamp_object = bpy.data.objects.get(obj)
                        if (lamp_object and lamp_object.type == 'LIGHT' and lamp_object.data.name != obj and
                                (rt.route_ids is None or rt.route_ids['OBJECT'].get(obj) == lamp_object.session_uid)):
                            label += ' (' + lamp_object.data.name + ')'
                    if props.detail == 'FULL' and event:
                        family = tr(EVENTS.get(event & 255, 'Unknown'))
                        if event & 256:
                            family = tr('Caustics') + ' · ' + family
                        label += ' (' + family + ')'
                    part.label_multiline(text=label, translate=False)
                op = part.operator('cycles.query_add', icon='ADD',
                                   text='Add Material Path' if use_material else 'Add Object Path')
                op.index, op.material = i, use_material
                op.version, op.serial = rt.meta['version'], rt.serial
                op.route = json.dumps(dict(path=row['path'], photon=row['photon'],
                                           total_light=row.get('total_light', False)), ensure_ascii=False)


class CYCLES_PT_query_node(QueryPanel, Panel):
    bl_space_type = 'NODE_EDITOR'

    @classmethod
    def poll(cls, context):
        return context.scene.render.engine == 'CYCLES' and context.space_data.tree_type == 'LPENodeTree'


class CYCLES_PT_query_image(QueryPanel, Panel):
    bl_space_type = 'IMAGE_EDITOR'

    @classmethod
    def poll(cls, context):
        return context.scene.render.engine == 'CYCLES'


classes = (CYCLES_PG_contribution_query, CYCLES_OT_query_select_window, CYCLES_OT_query_region,
           CYCLES_OT_query_play, CYCLES_OT_query_clear, CYCLES_OT_query_add, CYCLES_PT_query_node, CYCLES_PT_query_image)


@persistent
def invalidate_query_scene(scene, depsgraph):
    rt = _runtime
    if (rt is None or not rt.target or scene.original.session_uid != rt.scene_uid or
            depsgraph.mode != 'VIEWPORT'):
        return
    rt.visibility_dirty = True
    # Selection alone tags the scene without any transform, geometry or shading change.
    # Read the evaluated graph here; saving/stopping/restarting stays on the debounced timer.
    if any(u.is_updated_transform or u.is_updated_geometry or u.is_updated_shading
           for u in depsgraph.updates):
        rt.snapshot = None
        if rt.backend != 'GPU':
            rt.scene_revision += 1


@persistent
def load_pre(_):
    if _runtime:
        _runtime.clear(False)


def register():
    global _runtime, _previews
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.cycles_contribution_query = PointerProperty(type=CYCLES_PG_contribution_query)
    _previews = bpy.utils.previews.new()
    _runtime = Query()
    if not bpy.app.background:
        for space in (bpy.types.SpaceView3D, bpy.types.SpaceImageEditor):
            _handlers.append((space, space.draw_handler_add(overlay, (), 'WINDOW', 'POST_PIXEL')))
        bpy.app.timers.register(tick, first_interval=.15, persistent=True)
        bpy.app.handlers.load_pre.append(load_pre)
        bpy.app.handlers.depsgraph_update_post.append(invalidate_query_scene)
        atexit.register(_runtime.stop)


def unregister():
    global _runtime, _previews
    if bpy.app.timers.is_registered(tick):
        bpy.app.timers.unregister(tick)
    if invalidate_query_scene in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(invalidate_query_scene)
    if load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(load_pre)
    for space, handler in _handlers:
        space.draw_handler_remove(handler, 'WINDOW')
    _handlers.clear()
    atexit.unregister(_runtime.stop)
    _runtime.clear(False)
    _runtime = None
    bpy.utils.previews.remove(_previews)
    _previews = None
    del bpy.types.WindowManager.cycles_contribution_query
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
