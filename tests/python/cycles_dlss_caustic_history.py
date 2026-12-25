# SPDX-License-Identifier: Apache-2.0
"""Static F12 control for the Cornell scenes saved by cycles_dlss_cornell.py.

Check shared DLSS sampling with saved independent caustic and tiling preferences.
Use -- DIR 512 128 41 on each solver. Set TEST_DLSS_PASSES=1 to also process light passes.
"""
import json
import os
from pathlib import Path
import sys
import time

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import read_passes

directory, side, samples, *seeds = sys.argv[sys.argv.index('--') + 1:]
folder = Path(directory).resolve()
folder.mkdir(exist_ok=True, parents=True)
side, samples = map(int, (side, samples))
assert seeds and samples > 0
s = bpy.context.scene
r, c = s.render, s.cycles
solver = dict(PHOTON='photon', LIGHT_TRACING='lt')[c.caustics_method]
assert c.caustics_reflective and c.caustics_refractive
assert c.denoiser == 'DLSS' and c.use_denoising
assert not c.use_adaptive_sampling and not r.use_motion_blur and not r.use_border
assert not c.use_auto_tile and r.resolution_percentage == 100
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type = 'OPTIX'
prefs.refresh_devices()
for dev in prefs.devices:
    dev.use = dev.type == 'OPTIX' and '5070' in dev.name
assert sum(dev.use for dev in prefs.devices) == 1
c.dlss_render_density = 50
c.photon_cache_order = 'AFTER'
c.use_auto_tile = True
c.tile_size = 128
c.photon_caustics_separate_sampling = True
c.photon_caustics_sampling_budget = 'INDEPENDENT'
c.dlss_denoise_passes = os.getenv('TEST_DLSS_PASSES') == '1'
mode = 'passes' if c.dlss_denoise_passes else 'raw'
c.dlss_animation_first_samples = c.samples = c.photon_caustics_samples = 2
r.resolution_x = r.resolution_y = 160
assert bpy.ops.render.render() == {'FINISHED'}
r.resolution_x = r.resolution_y = side
c.dlss_animation_first_samples = samples
c.samples, c.photon_caustics_samples = samples, 3
for seed in map(int, seeds):
    c.seed = seed
    tag = f'{solver}_{mode}_{samples}_{seed}'
    dst = folder / (tag + '.exr')
    assert not dst.exists(), dst
    r.filepath = str(dst)
    print('HISTORY START', tag, flush=True)
    cpu, start = time.process_time(), time.perf_counter()
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    info = dict(mode=mode, seed=seed, solver=solver, spp=samples,
                side=side, density=c.dlss_render_density, requested_rounds=c.photon_caustics_samples,
                guiding=c.use_photon_guiding,
                paths=c.light_tracing_paths if solver == 'lt' else c.photon_caustics_count,
                wall=time.perf_counter() - start, cpu=time.process_time() - cpu)
    print('HISTORY END', tag, json.dumps(info), flush=True)
    passes = read_passes(dst)
    assert passes['Combined'].shape == (side, side, 3)
    assert np.any(passes['Combined'] != passes['Noisy Image'])
    assert passes['Caustics'].mean() > 0
    assert np.isfinite(passes['Caustics']).all()
    info.update(caustics=float(passes['Caustics'].mean()), beauty=float(passes['Combined'].mean()))
    dst.with_suffix('.json').write_text(json.dumps(info, indent=2))
