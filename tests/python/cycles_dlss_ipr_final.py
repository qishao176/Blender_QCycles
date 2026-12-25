# SPDX-License-Identifier: Apache-2.0
"""Dedicated Blender UI process. --factory-startup scene.blend -P this.py -- output spp density

TEST_DLSS_LIGHT_SAMPLES overrides the independent viewport caustic budget.
TEST_DLSS_VIEW_SCALE=2 requests a twice-as-wide camera frame in a large viewport.
For an IPR-only sweep set TEST_DLSS_SEEDS and TEST_DLSS_BUDGETS to comma-separated lists.
"""
import math
import os
from pathlib import Path
import sys
import time
import traceback
import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d

assert not bpy.app.background and '--factory-startup' in sys.argv
folder, samples, density = sys.argv[sys.argv.index('--') + 1:]
out = Path(folder).resolve()
out.mkdir(exist_ok=True, parents=True)
ctx = bpy.context
s = ctx.scene
c = s.cycles
prefs = ctx.preferences.addons['cycles'].preferences
prefs.compute_device_type = 'OPTIX'
prefs.refresh_devices()
for d in prefs.devices:
    d.use = d.type == 'OPTIX' and '5070' in d.name
assert sum(d.use for d in prefs.devices) == 1
ctx.preferences.view.show_splash = False
ctx.preferences.view.render_display_type = 'WINDOW'
s.render.engine = 'CYCLES'
s.render.use_compositing = s.render.use_sequencer = False
s.render.use_persistent_data = False
s.render.preview_pixel_size = '1'
scale = int(os.environ.get('TEST_DLSS_VIEW_SCALE', '1'))
width, height = 768 * scale, 432 * scale
s.render.resolution_x, s.render.resolution_y, s.render.resolution_percentage = width, height, 100
s.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
s.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
s.render.image_settings.color_depth = '32'
c.use_denoising = c.use_preview_denoising = c.dlss_progressive = True
c.use_preview_adaptive_sampling = c.use_adaptive_sampling = False
c.denoiser = c.preview_denoiser = 'DLSS'
c.dlss_denoise_passes = False
c.dlss_reduce_navigation = False
c.device = 'GPU'
c.use_auto_tile = c.use_animated_seed = False
c.use_photon_guiding = os.environ.get('TEST_DLSS_GUIDING') == '1'
if os.environ.get('TEST_DLSS_MATCH_QUALITY') == '1':
    c.preview_denoising_quality = c.denoising_quality
print('QUALITY', c.denoising_quality, c.preview_denoising_quality, 'guiding', c.use_photon_guiding,
      'cache', c.use_photon_cache, flush=True)
c.dlss_preview_density = c.dlss_render_density = float(density)
c.dlss_animation_first_samples = c.samples = c.preview_samples = int(samples)
c.seed = int(os.environ.get('TEST_DLSS_SEED', 41))
c.caustics_reflective = c.caustics_refractive = True
c.light_tracing_reflections = True
c.light_tracing_preview_interval = c.photon_caustics_update_interval = 1
c.light_tracing_preview_paths = c.light_tracing_paths = c.photon_caustics_count = 32768
c.photon_caustics_separate_sampling = True
c.photon_caustics_sampling_budget = 'INDEPENDENT'
c.photon_caustics_samples = int(os.environ.get('TEST_DLSS_LIGHT_SAMPLES', samples))
c.photon_cache_order = 'BEFORE'
ctx.view_layer.cycles.use_pass_caustics = True
main = ctx.window
area = next(a for a in main.screen.areas if a.type == 'VIEW_3D')
space = area.spaces.active
space.shading.type = 'SOLID'
space.shading.use_scene_lights_render = space.shading.use_scene_world_render = True
space.shading.cycles.render_pass = 'COMBINED'
space.overlay.show_overlays = False
space.show_gizmo = False
space.use_local_camera = True
space.camera = s.camera
region = next(r for r in area.regions if r.type == 'WINDOW')
rv = space.region_3d
rv.view_perspective = 'CAMERA'
rv.view_camera_offset = (0, 0)


def steps():
    global area, region, space, rv
    yield 1
    with ctx.temp_override(window=main, area=area, region=region):
        bpy.ops.screen.screen_full_area(use_hide_panels=True)
    yield .8
    area = next(a for a in main.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    space = area.spaces.active
    rv = space.region_3d
    assert region.width >= width and region.height >= height
    zoom = width / min(region.width, region.height * 16 / 9)
    rv.view_camera_zoom = 50 * (2 * math.sqrt(zoom) - math.sqrt(2))
    # Cycles truncates the viewport border. On odd-sized windows a centered
    # frame can otherwise be displaced by half a pixel from the EXR.
    rv.view_camera_offset = tuple((n % 2) * .49 / (2 * zoom * n)
                                  for n in (region.width, region.height))
    yield .6
    pts = [location_3d_to_region_2d(region, rv, s.camera.matrix_world @ v)
           for v in s.camera.data.view_frame(scene=s)]
    print('CAMERA', region.x, region.y, region.width, region.height,
          [(round(p.x, 2), round(p.y, 2)) for p in pts], flush=True)
    assert abs(max(p.x for p in pts) - min(p.x for p in pts) - width) < .1
    mode_list = os.getenv('TEST_DLSS_METHODS', 'LIGHT_TRACING,PHOTON').split(',')
    seeds = os.getenv('TEST_DLSS_SEEDS', str(c.seed)).split(',')
    budgets = os.getenv('TEST_DLSS_BUDGETS', str(c.photon_caustics_samples)).split(',')
    sweep = len(seeds) * len(budgets) > 1 or bool(os.getenv('TEST_DLSS_BUDGETS'))
    if sweep:
        assert os.environ.get('TEST_DLSS_IPR_ONLY') and os.environ.get('CYCLES_DLSS_TEST_VIEWPORT_RGBA')
    for seed, budget, method in ((int(n), int(b), m) for n in seeds for b in budgets for m in mode_list):
        current = out / f'ipr_{seed}_{budget}' if sweep else out
        current.mkdir(exist_ok=True)
        if sweep and (current / (method + '_IPR.rgba')).exists():
            continue
        c.seed = seed
        c.photon_caustics_samples = budget
        c.caustics_method = method
        if os.environ.get('TEST_DLSS_SAVE_COPIES') == '1':
            s.render.use_border = False
            s.render.filepath = '//' + method + '_F12.exr'
            bpy.ops.wm.save_as_mainfile(filepath=str(out / (method + '_128.blend')), copy=True)
        s.render.use_border = True
        s.render.border_min_x = s.render.border_min_y = 0
        s.render.border_max_x = s.render.border_max_y = 1
        print('START IPR', method, c.preview_samples, c.dlss_preview_density, flush=True)
        print('BUDGET IPR', c.seed, c.photon_caustics_samples, width, height, flush=True)
        wall, cpu = time.monotonic(), time.process_time()
        space.shading.type = 'RENDERED'
        capture = os.environ.get("CYCLES_DLSS_TEST_VIEWPORT_RGBA")
        if capture:
            path = Path(capture)
            assert not path.exists(), 'Stale viewport readback'
            for _ in range(180 * scale * scale):
                yield .5
                if path.exists() and path.stat().st_size == width * height * 16:
                    break
            else:
                raise RuntimeError("No complete viewport readback")
            print('PROCESS IPR', method, time.monotonic() - wall, time.process_time() - cpu, flush=True)
            yield .5
            path.replace(current / (method + '_IPR.rgba'))
        else:
            yield 9 + int(samples) * .1
        if not sweep or seed == 41:
            bpy.ops.screen.screenshot(filepath=str(current / (method + '_IPR.png')))
        print('END IPR', method, flush=True)
        space.shading.type = 'SOLID'
        s.render.use_border = False
        yield 1
        if os.environ.get("TEST_DLSS_IPR_ONLY"):
            continue
        for mode in (('full', 'tiles') if os.environ.get('TEST_DLSS_VERIFY_TILES') else ('full',)):
            c.use_auto_tile = mode == 'tiles'
            c.tile_size = 384
            name = method + '_' + mode
            s.render.filepath = str(out / (name + '.exr'))
            print('START F12', name, c.samples, c.dlss_render_density, flush=True)
            wall, cpu = time.monotonic(), time.process_time()
            with ctx.temp_override(window=main):
                assert 'RUNNING_MODAL' in bpy.ops.render.render('INVOKE_DEFAULT', write_still=True)
            start = time.monotonic()
            shot = 0
            yield .5
            while bpy.app.is_job_running('RENDER'):
                windows = [w for w in ctx.window_manager.windows if w != main]
                if (mode == 'tiles' or os.environ.get('TEST_DLSS_LIVE')) and windows and time.monotonic() > start + 2 + shot and shot < 60:
                    with ctx.temp_override(window=windows[-1]):
                        bpy.ops.screen.screenshot(filepath=str(out / (name + f'_live_{shot:02d}.png')))
                    shot += 1
                assert time.monotonic() - start < 180
                yield .3
            print('PROCESS F12', name, time.monotonic() - wall, time.process_time() - cpu, flush=True)
            yield .6
            assert Path(s.render.filepath).exists()
            windows = [w for w in ctx.window_manager.windows if w != main]
            if windows:
                with ctx.temp_override(window=windows[-1]):
                    bpy.ops.screen.screenshot(filepath=str(out / (name + '_F12.png')))
                    bpy.ops.wm.window_close()
            s.render.image_settings.media_type = 'IMAGE'
            s.render.image_settings.file_format = 'PNG'
            s.render.image_settings.color_depth = '8'
            bpy.data.images['Render Result'].save_render(str(out / (name + '.png')), scene=s)
            s.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
            s.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
            s.render.image_settings.color_depth = '32'
            print('END F12', name, time.monotonic() - start, flush=True)
            yield 1
        c.use_auto_tile = False
    print('UI TEST DONE', flush=True)


stages = steps()


def advance():
    try:
        with ctx.temp_override(window=main):
            delay = next(stages)
        area.tag_redraw()
        return delay
    except StopIteration:
        pass
    except Exception:
        traceback.print_exc()
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(advance, first_interval=1)
