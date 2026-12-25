# SPDX-License-Identifier: Apache-2.0
"""Run with python cycles_dlss_f12.py <blender executable> on an OptiX/DLSS machine.

Use a separate render window. Checking only the saved EXR misses a raw preview
followed by a single reconstruction after the last sample.
"""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import traceback
from types import SimpleNamespace


# Output percentage, DLSS density, time limit, subset offset and length.
# The scheduler always completes at least one sample before checking the deadline.
EARLY_TIMEOUT = 0.0001
CASES = ((150, 100, 0, 0, 0), (150, 100, 60, 0, 0), (150, 100, 0, 1, 3),
         (150, 65, 0, 0, 0), (75, 100, 0, 0, 0), (150, 100, EARLY_TIMEOUT, 0, 0))
SAMPLES = 5


def check_history(block, expected):
    # Check the actual NGX reset flags for both the sample and integrated histories.
    modes = re.findall(r'DLSS temporal spp .*? history (\w+)', block)
    assert modes == expected, (modes, expected)
    steps = re.split(r'DLSS temporal spp \d+/\d+[^\n]*', block)
    for i, mode in enumerate(modes):
        flags = re.findall(r'DLSS RR progressive .*? result 1 reset ([01])', steps[i])
        integrated = re.findall(r'DLSS integrated spp \d+/\d+ history (\w+)', steps[i])
        calls = [mode] + integrated
        assert flags == ['1' if m == 'reset' else '0' for m in calls], (i, calls, flags)
    assert 'DLSS RR progressive' not in steps[-1] and 'DLSS grid' not in block
    if len(expected) > 1:
        slow = ['frame'] if expected[0] == 'frame' else ['reset', 'sample']
        assert re.findall(r'DLSS integrated spp \d+/\d+ history (\w+)', block) == slow


def run(executable):
    with tempfile.TemporaryDirectory() as folder:
        command = [executable, '--factory-startup', '--disable-autoexec', '--debug-cycles',
                   '--log', 'cycles', '--log-level', 'debug', '--python-exit-code', '1',
                   '-P', str(Path(__file__).resolve()), '--', folder]
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                timeout=600, encoding='utf8', errors='replace')
    log = result.stdout
    if result.returncode or 'F12_TEST_COMPLETE' not in log:
        raise RuntimeError(log[-5000:])
    for i, (_, _, limit, _, length) in enumerate(CASES):
        block = log.split(f'F12_BEGIN {i}', 1)[1].split(f'F12_END {i}', 1)[0]
        calls = re.findall(r'DLSS temporal spp (\d+)/(\d+)', block)
        previews = re.findall(r'DLSS F12 preview sample (\d+)', block)
        count = length or SAMPLES
        completed = 1 if limit == EARLY_TIMEOUT else count
        assert calls == [(str(n), str(count)) for n in range(1, completed + 1)], (i, calls)
        expected = ['reset'] + ['sample'] * (completed - 1)
        check_history(block, expected)
        # Display refreshes may coalesce, but neither endpoint may be skipped.
        assert previews and previews[0] == '1' and previews[-1] == str(completed), (i, previews)
        assert 'Perform copy to GPUDisplay work' not in block, i
        assert 'DLSS temporal Combined published' in block, i
        print('F12 PASS', CASES[i], 'previews', previews)
    animation = log.split('F12_ANIMATION_BEGIN', 1)[1].split('F12_TEST_COMPLETE', 1)[0]
    frames = re.split(r'DLSS animation frame \d+ samples \d+ reuse \d+', animation)[1:]
    assert len(frames) == 4, animation[-3000:]
    for i, block in enumerate(frames):
        expected = (['reset', 'sample', 'sample', 'sample'] if i in (0, 2) else
                    ['frame', 'sample', 'sample'])
        check_history(block, expected)
        assert block.count('DLSS animation observation frame') == 1
        projected = re.findall(r'DLSS joint sample \d+ planes \d+ reproject (\d)', block)
        assert projected == ['1' if m == 'frame' else '0' for m in expected], projected
    print('Animated preview and final frame histories passed')


def render(folder):
    import bpy
    import numpy as np
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from cycles_photon_caustics import configure_scene
    from cycles_sss_passes import read_passes

    assert '--factory-startup' in sys.argv and not bpy.app.background
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ctx = bpy.context
    main = ctx.window_manager.windows[0]
    area = next(a for a in main.screen.areas if a.type == 'VIEW_3D')
    with ctx.temp_override(window=main, area=area):
        scene, _, _ = configure_scene(SimpleNamespace(device='OPTIX', samples=SAMPLES,
                                                      resolution=640, light_type='POINT'), reset=False)
        ctx.view_layer.cycles.use_pass_caustics = True
    scene.camera.data.type = 'PERSP'
    ctx.preferences.view.show_splash = False
    ctx.preferences.view.render_display_type = 'WINDOW'
    r = scene.render
    r.resolution_y = 360
    r.use_persistent_data = r.use_compositing = r.use_sequencer = False
    r.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    r.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    r.image_settings.color_depth = '32'
    c = scene.cycles
    c.caustics_method = 'LIGHT_TRACING'
    c.photon_caustics_separate_sampling = c.use_auto_tile = True
    c.photon_cache_order = 'BEFORE'
    c.photon_caustics_sampling_budget = 'INDEPENDENT'
    c.photon_caustics_samples = 2
    c.light_tracing_paths = 16384
    c.use_denoising = True
    c.denoiser = 'DLSS'
    c.dlss_denoise_passes = False
    c.samples = 11
    scene.view_layers[0].samples = 7
    c.dlss_animation_first_samples = SAMPLES
    yield 1
    for i, (percent, density, limit, offset, length) in enumerate(CASES):
        print('F12_BEGIN', i, flush=True)
        r.resolution_percentage = percent
        c.dlss_render_density = density
        c.time_limit = limit
        c.use_sample_subset = bool(length)
        c.sample_offset = offset
        c.sample_subset_length = length or SAMPLES
        check_count = bool(length) or limit == EARLY_TIMEOUT
        scene.view_layers[0].cycles.pass_debug_sample_count = check_count
        r.filepath = str(folder / f'render_{i}.exr')
        with ctx.temp_override(window=main):
            assert 'RUNNING_MODAL' in bpy.ops.render.render('INVOKE_DEFAULT', write_still=True)
        start = time.monotonic()
        yield .25
        while bpy.app.is_job_running('RENDER'):
            assert time.monotonic() - start < 300
            yield .25
        passes = read_passes(r.filepath, scene.view_layers[0].name)
        combined = passes['Combined']
        assert combined.shape == (360 * percent // 100, 640 * percent // 100, 3)
        assert passes['Caustics'].sum() > 0
        assert combined.mean() > 0 and np.any(combined != passes['Noisy Image'])
        if check_count:
            # The public pass is the completed fraction of the requested sample budget.
            expected = 1 / SAMPLES if limit == EARLY_TIMEOUT else 1
            np.testing.assert_allclose(passes['Debug Sample Count'], expected, atol=1e-6)
        print('F12_END', i, flush=True)
        for window in list(ctx.window_manager.windows):
            if window != main:
                with ctx.temp_override(window=window):
                    bpy.ops.wm.window_close()
        yield .5
    print('F12_ANIMATION_BEGIN', flush=True)
    scene.frame_start, scene.frame_end = 1, 4
    scene.frame_set(1)
    camera = scene.camera
    camera.keyframe_insert('location', frame=1)
    camera.location.x += 0.1
    camera.keyframe_insert('location', frame=2)
    second = camera.copy()
    second.animation_data_clear()
    scene.collection.objects.link(second)
    scene.timeline_markers.new('Start', frame=1).camera = camera
    scene.timeline_markers.new('Cut', frame=3).camera = second
    c.time_limit = 0
    c.dlss_denoise_passes = True
    c.dlss_animation_first_samples = 4
    c.dlss_animation_next_samples = 3
    r.filepath = str(folder / 'animated_')
    with ctx.temp_override(window=main):
        assert 'RUNNING_MODAL' in bpy.ops.render.render('INVOKE_DEFAULT', animation=True)
    start = time.monotonic()
    yield .25
    while bpy.app.is_job_running('RENDER'):
        assert time.monotonic() - start < 300
        yield .25
    for frame in range(1, 5):
        passes = read_passes(folder / f'animated_{frame:04}.exr', scene.view_layers[0].name)
        assert passes['Combined'].shape == (540, 960, 3)
        assert np.any(passes['Combined'] != passes['Noisy Image'])
    print('F12_TEST_COMPLETE', flush=True)


if __name__ == '__main__':
    if '--' not in sys.argv:
        run(sys.argv[1])
    else:
        import bpy
        steps = render(Path(sys.argv[-1]))

        def advance():
            try:
                return next(steps)
            except StopIteration:
                pass
            except Exception:
                traceback.print_exc()
            bpy.ops.wm.quit_blender()

        # Create the scene while the startup script still has an active window.
        bpy.app.timers.register(advance, first_interval=next(steps))
