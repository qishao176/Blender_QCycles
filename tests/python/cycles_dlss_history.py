# SPDX-License-Identifier: Apache-2.0
"""Opt-in static F12 DLSS history test on the unmodified Cornell_off.blend.

Run with --debug-cycles --log cycles --log-level debug -P this.py -- DIR 41 128 512.
Set CYCLES_DLSS_TEST_HISTORY_SPP before starting Blender. Set
CYCLES_DLSS_TEST_HISTORY_RESET=1 for the same batches without RR history, or
CYCLES_DLSS_TEST_HISTORY_CUMULATIVE=1 to reconstruct all samples at each boundary.
Leave all three unset for the existing progressive F12 control.
"""
from pathlib import Path
import json
import os
import sys
import time

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import read_passes

output, seed, *budgets = sys.argv[sys.argv.index('--') + 1:]
folder = Path(output).resolve()
folder.mkdir(exist_ok=True, parents=True)
batch = int(os.getenv('CYCLES_DLSS_TEST_HISTORY_SPP', '0'))
reset = 'CYCLES_DLSS_TEST_HISTORY_RESET' in os.environ
cumulative = 'CYCLES_DLSS_TEST_HISTORY_CUMULATIVE' in os.environ
assert not (cumulative and reset)
mode = ('reset' if reset else 'reuse') + str(batch) if batch else 'baseline'
if cumulative:
    mode = 'sum' + str(batch)
scene = bpy.context.scene
c = scene.cycles
r = scene.render
assert not c.caustics_reflective and not c.caustics_refractive
assert c.caustics_method == 'MNEE' and c.denoiser == 'DLSS' and c.use_denoising
assert not c.use_adaptive_sampling and not c.dlss_denoise_passes
assert not r.use_motion_blur and not r.use_border and r.resolution_percentage == 100
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type = 'OPTIX'
prefs.refresh_devices()
for dev in prefs.devices:
    dev.use = dev.type == 'OPTIX' and '5070' in dev.name
assert sum(dev.use for dev in prefs.devices) == 1
c.seed = int(seed)
c.dlss_render_density = 50
c.use_auto_tile = False
c.dlss_animation_first_samples = c.samples = 2
r.resolution_x = r.resolution_y = 160
assert bpy.ops.render.render() == {'FINISHED'}
r.resolution_x = r.resolution_y = 1024
for budget in budgets:
    c.dlss_animation_first_samples = c.samples = int(budget)
    assert c.samples >= batch
    tag = f'{mode}_{budget}_{seed}'
    dst = folder / (tag + '.exr')
    assert not dst.exists(), dst
    r.filepath = str(dst)
    print('HISTORY START', tag, flush=True)
    start = time.perf_counter()
    cpu = time.process_time()
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    info = dict(mode=mode, seed=c.seed, batch=batch, reset=reset, spp=c.samples,
                wall=time.perf_counter() - start, cpu=time.process_time() - cpu)
    print('HISTORY END', tag, info, flush=True)
    passes = read_passes(dst)
    assert passes['Combined'].shape == (1024, 1024, 3)
    assert np.any(passes['Combined'] != passes['Noisy Image'])
    assert not np.any(passes['Caustics'])
    dst.with_suffix('.json').write_text(json.dumps(info, indent=2))
    r.image_settings.media_type = 'IMAGE'
    r.image_settings.file_format = 'PNG'
    r.image_settings.color_depth = '8'
    bpy.data.images['Render Result'].save_render(str(dst.with_suffix('.png')), scene=scene)
    r.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    r.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    r.image_settings.color_depth = '32'
    r.image_settings.exr_codec = 'ZIP'
