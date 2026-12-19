# SPDX-License-Identifier: Apache-2.0
"""Run in a private Blender UI instance with LightTracing_Suzanne1.blend.

Use --factory-startup --debug-cycles --log cycles --log-level debug -P this.py -- ipr.
Count actual emission rounds between LIMIT markers, excluding navigation previews.
"""
import sys
import traceback

import bpy

assert '--factory-startup' in sys.argv and sys.argv[-2:] == ['--', 'ipr']
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type = 'OPTIX'
prefs.refresh_devices()
for device in prefs.devices:
    device.use = device.type == 'OPTIX'

scene = bpy.context.scene
scene.render.engine = 'CYCLES'
c = scene.cycles
c.device = 'GPU'
c.caustics_reflective = c.caustics_refractive = True
c.use_preview_denoising = c.dlss_progressive = True
c.preview_denoiser = 'DLSS'
c.preview_samples = 6
c.dlss_preview_density = 50
c.use_preview_adaptive_sampling = False
c.photon_caustics_separate_sampling = True
c.photon_caustics_sampling_budget = 'INDEPENDENT'
c.light_tracing_preview_paths = c.photon_caustics_count = 8192
c.light_tracing_preview_interval = c.photon_caustics_update_interval = 1
area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
space = area.spaces.active
space.shading.use_scene_lights_render = space.shading.use_scene_world_render = True
space.region_3d.view_perspective = 'CAMERA'
space.shading.cycles.render_pass = 'COMBINED'


def stages():
    for method in ('PHOTON', 'LIGHT_TRACING'):
        c.caustics_method = method
        for limit in (11, 2, 5):
            print('LIMIT', method, c.preview_samples, limit, flush=True)
            c.photon_caustics_samples = limit
            if space.shading.type != 'RENDERED':
                space.shading.type = 'RENDERED'
            yield 6 if limit == 11 else 3
    print('LIMIT end', flush=True)
    space.shading.type = 'SOLID'
    yield 1


steps = stages()


def advance():
    try:
        delay = next(steps)
        area.tag_redraw()
        return delay
    except StopIteration:
        pass
    except Exception:
        traceback.print_exc()
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(advance, first_interval=1)
