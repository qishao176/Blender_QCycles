# SPDX-License-Identifier: GPL-2.0-or-later
"""Private contribution renderer. Light Tracing requires a single NVIDIA device."""
from collections import defaultdict
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import threading
import time

import bpy
import numpy as np
import _cycles
from mathutils import Matrix


class QueryFilm:
    def __init__(self, job, scene):
        self.job = job
        x, y, self.width, self.height = job['rect']
        self.origin = (x, y)
        self.routes = defaultdict(dict)
        self.counts = np.zeros((2, self.height * self.width), dtype=np.float64)
        self.beauty = np.zeros((2, self.height * self.width, 3), dtype=np.float64)
        self.types = {o.name: o.type for o in scene.objects}
        self.types.update({o.name: o.type for o in bpy.data.objects})
        world = scene.view_layers[job['layer']].world_override or scene.world
        self.world = world.name if world else None
        self.separate = scene.cycles.photon_caustics_separate_sampling
        self.processor, self.luma = _cycles.query_display_processor(scene.as_pointer())
        self.version = 0

    def add(self, batch):
        rows, objects, materials, world_index = batch
        for path, photon, entries in rows:
            coords = np.asarray(entries)
            x = coords[:, 0].astype(int) - self.origin[0]
            y = coords[:, 1].astype(int) - self.origin[1]
            flat = y * self.width + x
            if np.any((x < 0) | (x >= self.width) | (y < 0) | (y >= self.height)):
                raise ValueError('Contribution query pixel outside crop')
            if path == ((-1, -1, -1),):
                self.counts[photon, flat] += coords[:, 2]
                continue
            if not path:
                self.beauty[photon, flat] += coords[:, 2:]
                continue
            chain = []
            for index, shader, event in reversed(path):
                name = objects.get(index, '')
                kind = self.types.get(name, 'OBJECT')
                if not chain and event == 0 and self.world is not None and index == world_index:
                    kind, name = 'WORLD', self.world
                material = '' if kind in {'LIGHT', 'WORLD'} else materials.get(shader, '')
                chain.append((kind, name, material, event, index))
            values = self.routes[tuple(chain), photon]
            for pixel, rgb in zip(flat, coords[:, 2:]):
                if pixel in values:
                    values[pixel] += rgb
                else:
                    values[pixel] = rgb.copy()
        return bool(rows)

    def preview(self, pixels):
        rgb = np.array(pixels.reshape(self.height, self.width, 3), dtype=np.float32, order='C', copy=True)
        _cycles.query_display_apply(self.processor, rgb)
        rgba = np.empty((self.height, self.width, 4), dtype=np.uint8)
        rgba[:, :, :3] = np.clip(np.nan_to_num(rgb) * 255 + .5, 0, 255)
        rgba[:, :, 3] = 255
        return rgba

    def packet(self, done=False):
        denom = np.maximum(self.counts, 1)
        # The estimators can have different sample counts during a motion-blurred render.
        # Normalize each family first. Rank and expand only the requested routes.
        total_light = self.job.get('total_light', False)
        energies = defaultdict(float)
        for (chain, photon), values in self.routes.items():
            indices = np.fromiter(values, dtype=np.intp)
            rgb = np.asarray(list(values.values()))
            divisor = denom[int(bool(photon) and self.separate), indices]
            energy = float(((rgb @ self.luma) / divisor).sum())
            energies[chain, False if total_light else photon] += energy
        ranking = [(energy, chain, photon) for (chain, photon), energy in energies.items()]
        ranking.sort(key=lambda v: (-v[0], v[1], v[2]))
        total = sum(max(row[0], 0) for row in ranking)
        images = [self.preview((self.beauty / denom[:, :, None]).sum(axis=0))]
        results = []
        for energy, chain, photon in ranking[:self.job['limit']]:
            if energy <= 0:
                break
            image = np.zeros_like(self.beauty[0])
            for family in ((False, True) if total_light else (photon,)):
                values = self.routes.get((chain, family))
                if values:
                    indices = np.fromiter(values, dtype=np.intp)
                    rgb = np.asarray(list(values.values()))
                    image[indices] += rgb / denom[int(bool(family) and self.separate), indices, None]
            images.append(self.preview(image))
            results.append({'path': chain, 'photon': photon, 'total_light': total_light, 'share': energy / total})
        self.version += 1
        meta = dict(version=self.version, done=done, rows=results, candidates=len(ranking),
                    samples=self.counts.mean(axis=1).tolist())
        return meta, np.stack(images)

    def publish(self, done=False):
        meta, images = self.packet(done)
        target = Path(self.job['output'])
        temp = target.with_suffix('.tmp')
        with temp.open('wb') as stream:
            np.savez(stream, meta=json.dumps(meta), images=images)
        # Windows can briefly deny replacement while the UI reads the previous batch.
        for attempt in range(6):
            try:
                os.replace(temp, target)
                break
            except PermissionError:
                if attempt == 5:
                    if done:
                        # A reader may still hold the previous packet. This job's final
                        # filename is new, so it can be published without replacing it.
                        os.replace(temp, target.with_suffix('.done.npz'))
                    else:
                        temp.unlink()
                    return
                time.sleep(.02 * (attempt + 1))


def pixel_border(edge, extent):
    # RNA stores this as a float and the render pipeline truncates border * extent.
    # The nearest float can land just below the selected integer pixel.
    value = np.float32(edge / extent)
    if float(value) * extent < edge:
        value = np.nextafter(value, np.float32(1.0))
    return float(value)


@contextmanager
def query_visibility(layer, hidden, lighting):
    if hidden is None:
        yield
        return
    from cycles import engine
    # The private file's space-local isolation may not survive a save/load. Transfer
    # its effective visibility to view-layer bases, leaving instance source data intact.
    hidden = set(hidden)
    collection_eyes = []
    object_eyes = []
    try:
        collections = [layer.layer_collection]
        while collections:
            collection = collections.pop()
            collections.extend(collection.children)
            if collection.hide_viewport:
                collection_eyes.append(collection)
                collection.hide_viewport = False
        for ob in layer.objects:
            was_hidden = ob.hide_get(view_layer=layer)
            is_hidden = ob.name_full in hidden
            if was_hidden != is_hidden:
                object_eyes.append((ob, was_hidden))
                ob.hide_set(is_hidden, view_layer=layer)
        layer.update()
        engine._query_view_layer = layer
        engine._query_view_lighting = tuple(lighting) if lighting is not None else None
        yield
    finally:
        engine._query_view_layer = None
        engine._query_view_lighting = None
        for ob, was_hidden in object_eyes:
            ob.hide_set(was_hidden, view_layer=layer)
        for collection in collection_eyes:
            collection.hide_viewport = True


def free_view_optics(camera, source, view):
    # A free view has its own framing. Keep the source's evaluated depth of field across
    # the shutter without letting its action, NLA or drivers overwrite the view projection.
    camera.animation_data_clear()
    properties = [(prop, prop) for prop in (
        'dof.use_dof', 'dof.focus_distance', 'dof.aperture_fstop', 'dof.aperture_blades',
        'dof.aperture_rotation', 'dof.aperture_ratio', 'clip_start', 'clip_end')]
    if view['type'] == 'PERSP':
        properties += [('lens', 'lens'), ('sensor_width', 'lens')]
    for target, origin in properties:
        driver = camera.driver_add(target).driver
        variable = driver.variables.new()
        variable.name = 'value'
        variable.targets[0].id_type = 'CAMERA'
        variable.targets[0].id = source
        variable.targets[0].data_path = origin
        if target == 'sensor_width':
            driver.expression = f'value * {36 / view["lens"]!r}'
        else:
            driver.type = 'AVERAGE'


def run(job):
    scene = bpy.data.scenes[job['scene']]
    layer = scene.view_layers[job['layer']]
    bpy.context.window.scene = scene
    bpy.context.window.view_layer = layer
    # Background rendering traverses every render-enabled layer, even with render(layer=...).
    # This private copy must contribute samples and device ID mappings from exactly one layer.
    for candidate in scene.view_layers:
        candidate.use = candidate == layer
    scene.render.engine = 'CYCLES'
    c = scene.cycles
    c.device = 'CPU'
    if c.caustics_method == 'LIGHT_TRACING':
        prefs = bpy.context.preferences.addons['cycles'].preferences
        backend, identifier = job.get('lt_device', (prefs.compute_device_type, None))
        if backend not in {'CUDA', 'OPTIX'}:
            raise RuntimeError('Light Tracing requires CUDA or OptiX')
        prefs.compute_device_type = backend
        devices = prefs.get_devices_for_type(backend)
        selected = next((d for d in devices if d.type == backend and
                         (d.id == identifier if identifier else d.use)), None)
        if selected is None:
            raise RuntimeError('Selected Light Tracing GPU is unavailable')
        for device in devices:
            device.use = device.id == selected.id
        c.device = 'GPU'
        if 'view' in job:
            c.light_tracing_paths = c.light_tracing_preview_paths
    c.integrator_method = 'PATH_TRACING'
    c.use_sample_subset = False
    c.samples = job['samples']
    c.use_adaptive_sampling = c.use_denoising = False
    c.time_limit = 0
    # Query raw events. Independent denoising also removes SIMULTANEOUS from the
    # dynamic order enum, even when the saved scene does not use tiling.
    c.use_photon_denoising = c.use_photon_pass_denoising = False
    c.use_auto_tile = c.use_photon_cache = False
    c.photon_cache_order = 'SIMULTANEOUS'
    c.photon_caustics_sampling_budget = 'SHARED'
    layer.samples = 0
    scene.render.use_compositing = scene.render.use_sequencer = False
    # Only the private preview packet is an output of a diagnostic render.
    # The copied scene may still refer to the artist's absolute delivery path.
    scene.render.image_settings.media_type = 'IMAGE'
    scene.render.image_settings.file_format = 'PNG'
    scene.render.use_render_cache = False
    scene.render.filepath = str(Path(job['output']).with_suffix('.png'))
    render_view = job.get('render_view')
    scene.render.use_multiview = bool(render_view)
    if render_view:
        if render_view not in scene.render.views:
            raise ValueError('The selected render view no longer exists: ' + render_view)
        # Run Blender's own per-view camera selection and stereo transforms across the shutter.
        for candidate in scene.render.views:
            candidate.use = candidate.name == render_view
    scene.render.threads_mode = 'FIXED'
    scene.render.threads = job['threads']
    width, height = job['frame_size']
    scene.render.resolution_x, scene.render.resolution_y = width, height
    scene.render.resolution_percentage = 100
    if 'view' in job:
        v = job['view']
        source = next((ob for ob in bpy.data.objects if ob.name_full == v['camera']), None)
        # Keep camera animation and the full focus settings (including bone targets).
        cam = source.data.copy() if source else bpy.data.cameras.new('Contribution query view')
        ob = bpy.data.objects.new('Contribution query view', cam)
        scene.collection.objects.link(ob)
        if source and v['camera_view']:
            # A camera view can be zoomed/panned but must still move with its camera
            # across the shutter, including any constraints or animated parents.
            layer.update()
            ob.parent = source
            evaluated = source.evaluated_get(layer.depsgraph)
            ob.matrix_parent_inverse = evaluated.matrix_world.inverted_safe()
            ob.cycles.use_motion_blur = evaluated.cycles.use_motion_blur
            ob.cycles.motion_steps = evaluated.cycles.motion_steps
        transform = Matrix(v['matrix'])
        near, far = v['clip']
        if near < 0:
            # Free orthographic views clip symmetrically around the view origin.
            # A Blender camera expresses the same interval with two positive distances.
            offset = cam.clip_start - near
            transform = transform @ Matrix.Translation((0, 0, offset))
            near, far = cam.clip_start, far + offset
        ob.matrix_world = transform
        cam.type = v['type']
        cam.sensor_fit = 'HORIZONTAL'
        if source and v['type'] == 'PERSP':
            # Frame the selected view while retaining the physical focal length and aperture.
            cam.sensor_width = 36 * source.evaluated_get(layer.depsgraph).data.lens / v['lens']
        else:
            cam.sensor_width = 36
            cam.lens = v['lens']
        cam.ortho_scale = v['scale']
        cam.shift_x, cam.shift_y = v['shift']
        cam.clip_start, cam.clip_end = near, far
        if source and not v['camera_view'] and source.data.animation_data:
            free_view_optics(cam, source.data, v)
        # Camera cuts in the private copy must not replace the user's query viewpoint.
        for marker in scene.timeline_markers:
            if marker.camera:
                marker.camera = None
        scene.camera = ob
        scene.render.pixel_aspect_x = scene.render.pixel_aspect_y = 1
    x, y, w, h = job['rect']
    scene.render.use_border = scene.render.use_crop_to_border = True
    scene.render.border_min_x, scene.render.border_max_x = pixel_border(x, width), pixel_border(x + w, width)
    scene.render.border_min_y, scene.render.border_max_y = pixel_border(y, height), pixel_border(y + h, height)
    # Different shutter corrections can require two BVH states for a final-camera query.
    # Alternate short sample subsets in that case. A static IPR uses one joint camera path.
    split_motion = (scene.render.use_motion_blur and layer.use_motion_blur and c.caustics_method == 'PHOTON' and
                    c.use_relative_motion_blur != c.use_photon_motion_blur_correction)
    c.photon_caustics_separate_sampling = split_motion
    if split_motion:
        c.use_sample_subset = True
        # Recreate the final-camera session for each shutter subset: a persistent render can
        # retain the previous subset length when switching the two estimator trajectories.
        scene.render.use_persistent_data = False
    screen = QueryFilm(job, scene)
    stop = threading.Event()
    errors = []

    def publish_batches():
        try:
            gate = Path(job['output']).with_suffix('.pause')
            last_batch = 0.
            paused = False
            while not stop.wait(.08):
                requested = gate.exists()
                if requested != paused:
                    _cycles.query_pause(requested)
                    paused = requested
                now = time.monotonic()
                if not split_motion and now - last_batch >= .5:
                    if screen.add(_cycles.query_take(False)):
                        screen.publish()
                    last_batch = now
        except Exception as error:
            errors.append(error)
        finally:
            _cycles.query_pause(False)

    with query_visibility(layer, job.get('viewport_hidden'), job.get('viewport_lighting')):
        _cycles.query_begin(job.get('total_light', False))
        publisher = threading.Thread(target=publish_batches)
        publisher.start()
        try:
            start = 0
            while start < c.samples:
                count = min(1 if start == 0 else 8, c.samples - start) if split_motion else c.samples
                if split_motion:
                    c.sample_offset, c.sample_subset_length = start, count
                status = bpy.ops.render.render(scene=scene.name, layer=layer.name)
                if 'FINISHED' not in status:
                    raise RuntimeError('Contribution render was cancelled')
                start += count
                if split_motion and start < c.samples:
                    screen.add(_cycles.query_take(False))
                    screen.publish()
        finally:
            stop.set()
            publisher.join()
            screen.add(_cycles.query_take(True))
    if errors:
        raise errors[0]
    if not screen.counts.any():
        raise RuntimeError('Contribution render produced no samples')
    screen.publish(done=True)


if __name__ == '__main__':
    run(json.loads(Path(sys.argv[sys.argv.index('--') + 1]).read_text(encoding='utf8')))
