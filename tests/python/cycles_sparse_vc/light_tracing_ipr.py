# SPDX-License-Identifier: Apache-2.0
"""Exercise the rendered viewport on LightTracing_Suzanne.blend without saving changes."""
import os
from pathlib import Path
import sys
import time
import traceback

import _cycles
import bpy
import numpy as np

crop = "--crop" in sys.argv
radius_check = "--radius-check" in sys.argv
out = Path(bpy.data.filepath).parent / ("ipr_radius" if radius_check else "ipr_crop" if crop else "ipr")
if '--pixel' in sys.argv:
    out = out.with_name("ipr_" + Path(bpy.data.filepath).stem)
out.mkdir(exist_ok=True)
os.environ["CYCLES_PHOTON_TEST_PREVIEW_FILE"] = str(out / "preview")
ctx = bpy.context
scene = ctx.scene
c = scene.cycles
if radius_check:
    c.light_tracing_reflections = True
assert c.integrator_method == 'PATH_TRACING' and c.caustics_method == 'LIGHT_TRACING'
prefs = ctx.preferences.addons["cycles"].preferences
backend = 'CUDA' if '--cuda' in sys.argv else 'OPTIX'
prefs.compute_device_type = backend
prefs.get_device_list(backend)
for d in prefs.devices:
    d.use = d.type == backend and '5070' in d.name
assert sum(d.use for d in prefs.devices) == 1
c.device = 'GPU'
c.preview_samples = 11
c.use_preview_denoising = False
c.use_preview_adaptive_sampling = True
c.light_tracing_preview_paths = 32768
c.light_tracing_preview_interval = 4
scene.render.preview_pixel_size = '2'
if crop:
    scene.render.use_border = True
    scene.render.border_min_x = scene.render.border_min_y = .10
    scene.render.border_max_x = scene.render.border_max_y = .90
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')
space = area.spaces.active
space.use_local_camera = True
space.camera = scene.camera
space.shading.use_scene_lights_render = space.shading.use_scene_world_render = True
space.shading.cycles.render_pass = 'COMBINED'
rv = space.region_3d
rv.view_perspective = 'CAMERA'
rv.view_camera_offset = (0, 0)
rv.view_camera_zoom = 0
ctx.view_layer.update()
# Headless Blender does not have the OpenGL context used by RegionView3D.update().
# Place the entire static fixture in the current view, keeping all relative transforms.
transform = rv.view_matrix.inverted() @ scene.camera.matrix_world.inverted()
for obj in scene.objects:
    if not obj.parent:
        obj.matrix_world = transform @ obj.matrix_world
ctx.view_layer.update()
np.testing.assert_allclose(rv.view_matrix, scene.camera.matrix_world.inverted(), atol=1e-5)
errors = []


class ProjectionViewport(bpy.types.RenderEngine):
    bl_idname = 'CYCLES_TEST_PROJECTION_VIEW'
    bl_label = 'Light Tracing viewport test'

    def render(self, _):
        owner = None
        try:
            owner = _cycles.create(self.as_pointer(), ctx.preferences.as_pointer(),
                                   bpy.data.as_pointer(), area.id_data.as_pointer(),
                                   region.as_pointer(), space.as_pointer(), rv.as_pointer(), False)
            _cycles.reset(owner, bpy.data.as_pointer(), graph.as_pointer())
            display = _cycles.viewport_debug_display(owner)

            def capture(label):
                previous = _cycles.viewport_debug_state(owner)['resets']
                updates = _cycles.viewport_debug_display(owner, display)['updates']
                def sync_updates(_, evaluated):
                    # A Blender redraw sees the changed IDs before the graph clears them.
                    if evaluated.as_pointer() == graph.as_pointer():
                        _cycles.sync(owner, graph.as_pointer())

                scene.update_tag()
                if label == "unmarked":
                    bpy.app.handlers.depsgraph_update_post.append(sync_updates)
                try:
                    graph.update()
                finally:
                    if sync_updates in bpy.app.handlers.depsgraph_update_post:
                        bpy.app.handlers.depsgraph_update_post.remove(sync_updates)
                assert graph.scene_eval.cycles.light_tracing_preview_interval == c.light_tracing_preview_interval
                start = time.monotonic()
                synced = _cycles.viewport_debug_state(owner)['resets'] > previous
                while True:
                    if not synced:
                        _cycles.sync(owner, graph.as_pointer())
                    state = _cycles.viewport_debug_state(owner)
                    synced = state['resets'] > previous
                    shown = _cycles.viewport_debug_display(owner, display)
                    assert not state['error'], state
                    if (state['resets'] > previous and state['progress'] == 1 and
                            state['sample'] == c.preview_samples and shown['updates'] > updates):
                        break
                    if time.monotonic() - start > (900 if not previous else 6):
                        raise RuntimeError((label, state, shown))
                    time.sleep(.005)
                assert state['device'].upper() == backend and state['native_pass'].lower() == 'combined'
                w, h = shown['texture_size']
                pixels = _cycles.viewport_debug_display(owner, display, True)
                rgb = np.frombuffer(pixels, np.float16).reshape(h, w, 4)[::-1, :, :3].astype(np.float32)
                assert np.isfinite(rgb).all() and rgb.max() > 0
                print("IPR", label, state['device'], w, h, state['sample'], state['resets'],
                      shown['updates'] - updates, rgb.sum(), flush=True)
                np.save(out / (label + '.npy'), rgb)
                return rgb

            on = capture("interval4")
            if radius_check:
                previous_radius = c.photon_caustics_radius
                c.light_tracing_radius = .5*previous_radius
                smaller = capture("narrow")
                assert c.photon_caustics_radius == previous_radius
                c.light_tracing_radius = previous_radius
                again = capture("reset_radius")
                change = np.linalg.norm(smaller-on)
                repeat = np.linalg.norm(again-on)
                print("RADIUS_IPR",previous_radius,change,repeat,flush=True)
                assert change > 1e-3 and repeat < .003*change
                ProjectionViewport.passed = True
                return
            c.light_tracing_preview_interval = 5
            same = capture("interval5")
            c.light_tracing_preview_interval = 12
            pt = capture("before_first_round")
            c.light_tracing_preview_interval = 4
            rv.view_camera_zoom = 12
            moved = capture("moved")
            rv.view_camera_zoom = 0
            restored = capture("restored")
            lamp = 'A Point' if '--pixel' in sys.argv else 'Light'
            scene.objects[lamp].data.cycles.is_caustics_light = False
            off = capture("unmarked")
            norm = np.linalg.norm
            delta = norm(on - pt)
            assert delta > .001 * norm(on)
            print('CHECK delta, same rounds, restored, unmarked', delta, norm(same - on) / delta,
                  norm(restored - on) / delta, norm(off - pt) / delta, flush=True)
            assert moved.shape != on.shape or norm(moved - on) > .01 * norm(on)
            for a, b in ((on, same), (on, restored), (pt, off)):
                assert norm(a - b) < .003 * delta
            if crop:
                # Border rounding is in the full view before the pixel-size divider.
                ref = out.parent / "ipr"
                projection = np.load(ref / "interval4.npy") - np.load(ref / "unmarked.npy")
                h, w = on.shape[:2]
                y, x = ((n - m) // 2 for n, m in zip(projection.shape, (h, w)))
                assert x > 0 and y > 0
                error = min(norm(projection[i:i+h, j:j+w] - (on - off)) / delta
                            for i in range(y-1, y+2) for j in range(x-1, x+2))
                print("CHECK cropped projection", error, flush=True)
                assert error < .003
            ProjectionViewport.passed = True
        except Exception:
            errors.append(traceback.format_exc())
        finally:
            if owner:
                _cycles.free(owner)
            self.end_result(self.begin_result(0, 0, 32, 32))


bpy.utils.register_class(ProjectionViewport)
try:
    scene.render.engine = ProjectionViewport.bl_idname
    graph = ctx.evaluated_depsgraph_get()
    bpy.ops.render.render()
    assert getattr(ProjectionViewport, 'passed', False), errors
finally:
    scene.render.engine = 'CYCLES'
    bpy.utils.unregister_class(ProjectionViewport)
