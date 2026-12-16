# SPDX-License-Identifier: Apache-2.0
"""Run the interactive render operator on the isolated mirror copy, without saving."""
from pathlib import Path
import bpy
import sys
import time

ctx = bpy.context
prefs = ctx.preferences.addons['cycles'].preferences
prefs.compute_device_type = 'OPTIX'
prefs.get_device_list('OPTIX')
for d in prefs.devices:
    d.use = d.type == 'OPTIX' and '5070' in d.name
assert sum(d.use for d in prefs.devices) == 1
s = ctx.scene
s.cycles.device = 'GPU'
s.cycles.samples = 512
s.cycles.light_tracing_paths = 65536
if '--tiles' in sys.argv:
    s.cycles.use_auto_tile = True
    s.cycles.tile_size = 256
    s.cycles.photon_caustics_separate_sampling = True
    s.cycles.photon_caustics_sampling_budget = 'INDEPENDENT'
    s.cycles.photon_caustics_samples = 64
    s.cycles.photon_cache_order = 'BEFORE'
    s.cycles.samples = 1024
    s.cycles.use_denoising = False
ctx.preferences.view.show_splash = False
ctx.preferences.view.render_display_type = 'WINDOW'
out = Path(bpy.data.filepath).parent/'f12'
if '--tiles' in sys.argv:
    out = out/sys.argv[sys.argv.index('--tiles')+1]
out.mkdir(parents=True, exist_ok=True)
started = None
last = None


def render():
    global started, last
    if started is None:
        print('INVOKE', bpy.ops.render.render('INVOKE_DEFAULT'), flush=True)
        started = time.monotonic()
        return .25
    running = bpy.app.is_job_running('RENDER')
    t = time.monotonic()
    if running or last is None:
        windows = list(ctx.window_manager.windows)
        if len(windows) > 1:
            window = windows[-1]
            with ctx.temp_override(window=window):
                bpy.ops.screen.screenshot(filepath=str(out / ('%05d.png' % int((t-started)*1000))))
        last = t if not running else None
        return .25
    print('INTERACTIVE render finished', flush=True)
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(render, first_interval=2)
