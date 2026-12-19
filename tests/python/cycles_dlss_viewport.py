# SPDX-License-Identifier: Apache-2.0
"""Run in an isolated Blender GUI process with --factory-startup and the LT direct fixture.
The script closes its own instance when done. Inspect the Cycles debug log for RR and samples.
"""
import bpy
import sys
import traceback

ctx = bpy.context
assert '--factory-startup' in sys.argv and '--' in sys.argv
bpy.ops.preferences.addon_enable(module='Qcycles_guide')
p = ctx.preferences.addons['cycles'].preferences
p.compute_device_type = 'OPTIX'
p.refresh_devices()
for d in p.devices:
    d.use = d.type == 'OPTIX'
s = ctx.scene
c = s.cycles
s.render.engine = 'CYCLES'
c.device = 'GPU'
c.preview_samples = 16
c.use_preview_denoising = True
c.preview_denoiser = 'DLSS'
assert not c.dlss_progressive and not c.dlss_reduce_navigation
c.preview_denoising_upscale_quality = 'NONE'
c.dlss_preview_density = 50
c.dlss_navigation_density = 15
c.light_tracing_preview_interval = 4
c.light_tracing_preview_paths = 16384
c.photon_caustics_count = 16384
c.caustics_method = 'MNEE'
area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
space = area.spaces.active
rv = space.region_3d
region = next(r for r in area.regions if r.type == 'WINDOW')
space.shading.use_scene_lights_render = space.shading.use_scene_world_render = True
space.shading.cycles.render_pass = 'COMBINED'
rv.view_perspective = 'CAMERA'
rv.view_camera_zoom = 0


def stages():
    print('STAGE realtime', flush=True)
    space.shading.type = 'RENDERED'
    yield 6
    print('STAGE progressive', flush=True)
    c.dlss_progressive = True
    yield 4
    print('STAGE LT', flush=True)
    c.caustics_method = 'LIGHT_TRACING'
    yield 4
    print('STAGE moved', flush=True)
    rv.view_camera_zoom = 12
    yield 3
    print('STAGE photon', flush=True)
    s.gz_guide_use_photons = True
    assert c.dlss_progressive and c.caustics_method == 'PHOTON'
    yield 4
    if '--enable-event-simulate' in sys.argv:
        print('STAGE orbit', flush=True)
        x, y = region.x + region.width // 2, region.y + region.height // 2
        event = ctx.window.event_simulate
        event(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
        event(type='MIDDLEMOUSE', value='PRESS', x=x, y=y)
        yield .2
        for dx in (10, 28, 53, 70):
            event(type='MOUSEMOVE', value='NOTHING', x=x + dx, y=y)
            yield .25
        print('STAGE settle', flush=True)
        event(type='MIDDLEMOUSE', value='RELEASE', x=x + 70, y=y)
        yield 4
    print('STAGE manual override', flush=True)
    c.dlss_progressive = False
    yield 2
    assert not c.dlss_progressive
    print('STAGE end', flush=True)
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
