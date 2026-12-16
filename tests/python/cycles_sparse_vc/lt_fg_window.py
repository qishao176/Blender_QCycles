# SPDX-License-Identifier: Apache-2.0
"""Run on an lt_fg_pixel copy, in a dedicated window with factory settings."""
import bpy
import sys
from pathlib import Path
import time
import traceback
import numpy as np
import OpenImageIO as oiio

source = Path(bpy.data.filepath)
interval = int(sys.argv[sys.argv.index('--interval') + 1]) if '--interval' in sys.argv else 2
backend = 'CUDA' if '--cuda' in sys.argv else 'OPTIX'
out = source.parent / ('window_' + source.stem + ('_i%d' % interval if '--interval' in sys.argv else '') +
                       ('_cuda' if backend == 'CUDA' else ''))
out.mkdir(exist_ok=True)
ctx = bpy.context
scene = ctx.scene
c = scene.cycles
prefs = ctx.preferences.addons['cycles'].preferences
prefs.compute_device_type = backend
prefs.get_device_list(backend)
for d in prefs.devices:
    d.use = d.type == backend and '5070' in d.name
assert sum(d.use for d in prefs.devices) == 1
c.device = 'GPU'
c.preview_samples = 32
c.use_preview_denoising = c.use_preview_adaptive_sampling = False
c.light_tracing_preview_interval = interval
c.light_tracing_preview_paths = 32768
scene.render.preview_pixel_size = '2'
ctx.preferences.view.show_splash = False
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
space = area.spaces.active
space.overlay.show_overlays = space.show_gizmo = False
space.shading.use_scene_world_render = space.shading.use_scene_lights_render = True
space.region_3d.view_perspective = 'CAMERA'
space.region_3d.view_camera_zoom = -10
space.shading.type = 'RENDERED'
shift = scene.camera.data.shift_x
images = {}
start = time.monotonic()


def tick():
    global start
    try:
        label = ('on', 'moved', 'restored', 'off')[len(images)]
        path = out / (label + '.png')
        bpy.ops.screen.screenshot(filepath=str(path))
        f = oiio.ImageInput.open(str(path))
        pixels = np.asarray(f.read_image(format=oiio.FLOAT))[:, :, :3]
        f.close()
        x, y = area.x + area.width // 2, len(pixels) - area.y - area.height // 2
        side = min(area.width, area.height) // 4
        rgb = pixels[y-side:y+side, x-side:x+side]
        print('WINDOW', label, rgb.mean(), rgb.std(), flush=True)
        images[label] = rgb.copy()
        if label == 'on':
            scene.camera.data.shift_x = shift + .21
        elif label == 'moved':
            scene.camera.data.shift_x = shift
        elif label == 'restored':
            scene.objects['A Point'].data.cycles.is_caustics_light = False
        else:
            diffs = [float(np.abs(images['on'] - images[k]).mean()) for k in ('moved','restored','off')]
            print('WINDOW differences', diffs, flush=True)
            assert min(diffs[0], diffs[2]) > .001 and diffs[1] < .01 * diffs[2]
            print('WINDOW PASS', source.stem, flush=True)
            bpy.ops.wm.quit_blender()
            return None
        area.tag_redraw()
        return 5
    except Exception:
        traceback.print_exc()
        bpy.ops.wm.quit_blender()
        return None


bpy.app.timers.register(tick, first_interval=10)
