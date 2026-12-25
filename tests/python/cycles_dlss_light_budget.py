# SPDX-License-Identifier: Apache-2.0
"""F12 budget regression on LightTracing_Suzanne1.blend, using a persistent session.

Run Blender with --factory-startup --debug-cycles --log cycles --log-level debug,
the fixture and -P this.py -- output_dir PHOTON (or LIGHT_TRACING) BEFORE (or SIMULTANEOUS).
Only the master checkbox changes between renders. Confirm the executed light and camera
counts in the log. DLSS uses the camera budget regardless of the stored checkbox.
"""
import os
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import read_passes

folder, method, order = sys.argv[sys.argv.index('--') + 1:]
out = Path(folder).resolve()
out.mkdir(exist_ok=True, parents=True)
prefs = bpy.context.preferences.addons['cycles'].preferences
backend = os.environ.get('TEST_DLSS_DEVICE', 'OPTIX')
prefs.compute_device_type = backend
prefs.refresh_devices()
for d in prefs.devices:
    d.use = d.type == backend
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.render.use_motion_blur = os.environ.get('TEST_DLSS_SHUTTER') == '1'
scene.render.resolution_percentage = 100
scene.render.resolution_x = 480
scene.render.resolution_y = 270
scene.render.use_persistent_data = True
scene.render.use_compositing = scene.render.use_sequencer = False
image = scene.render.image_settings
image.media_type = 'MULTI_LAYER_IMAGE'
image.file_format = 'OPEN_EXR_MULTILAYER'
image.color_depth = '32'
image.exr_codec = 'ZIP'
layer = bpy.context.view_layer
layer.lpe_node_tree = None
layer.cycles.use_pass_caustics = True
layer.cycles.pass_debug_sample_count = False
c = scene.cycles
c.device = 'GPU'
c.caustics_method = method
if method == 'PHOTON':
    c.use_photon_guiding = False
c.caustics_reflective = c.caustics_refractive = True
c.samples = 9
c.dlss_animation_first_samples = 6
c.seed = 41
c.use_animated_seed = c.use_adaptive_sampling = False
c.denoiser = 'DLSS'
c.use_denoising = True
c.dlss_render_density = 65
c.dlss_denoise_passes = False
c.photon_caustics_count = c.light_tracing_paths = 16384
c.photon_caustics_update_interval = 1
c.use_photon_guiding = False
c.use_auto_tile = order == 'BEFORE'
c.tile_size = 1024
c.photon_cache_order = order
c.photon_caustics_sampling_budget = 'INDEPENDENT'
c.photon_caustics_samples = 3
images = []
for i, enabled in enumerate((True, False, True)):
    c.photon_caustics_separate_sampling = enabled
    print('SWITCH', method, order, enabled, 'expected', c.dlss_animation_first_samples, flush=True)
    scene.render.filepath = str(out / f'{method}_{order}_{i}.exr')
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    p = read_passes(scene.render.filepath)
    assert p['Caustics'].mean() > 0
    images.append(p['Caustics'])
np.testing.assert_allclose(images[0], images[1], atol=1e-4, rtol=2e-4)
np.testing.assert_allclose(images[0], images[2], atol=1e-4, rtol=2e-4)
print('SWITCH PASS', method, order, flush=True)
