# SPDX-License-Identifier: Apache-2.0
"""Blender -b -t 4 -P cycles_dlss_progressive.py -- <output-dir> [fixture.blend]."""
from pathlib import Path
import sys

import bpy
import numpy as np

args = sys.argv[sys.argv.index('--') + 1:]
out = Path(args[0]).resolve()
out.mkdir(exist_ok=True, parents=True)
if len(args) > 1:
    bpy.ops.wm.open_mainfile(filepath=str(Path(args[1]).resolve()), load_ui=False)
s = bpy.context.scene
p = bpy.context.preferences.addons['cycles'].preferences
p.compute_device_type = 'OPTIX'
p.refresh_devices()
for d in p.devices:
    d.use = d.type == 'OPTIX'
assert p.has_dlss_gpu_devices()
s.render.engine = 'CYCLES'
c = s.cycles
assert not c.dlss_progressive
c.device = 'GPU'
from cycles.properties import enum_denoiser
assert 'DLSS' in {entry[0] for entry in enum_denoiser(c, bpy.context)}
c.denoiser = 'DLSS'
assert c.denoiser == 'DLSS' and not c.dlss_progressive
c.dlss_progressive = True
assert c.denoiser == 'DLSS'
c.dlss_progressive = False
assert c.denoiser == 'DLSS'
c.use_denoising = True
c.dlss_animation_first_samples = c.samples = 8
c.use_adaptive_sampling = False
s.render.resolution_percentage = 100
s.render.resolution_x = 640
s.render.resolution_y = 360
s.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
s.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import read_passes
s.render.image_settings.color_depth = '32'
s.render.use_compositing = False
s.render.use_sequencer = False
s.render.use_persistent_data = True
if len(args) == 1:
    bpy.ops.preferences.addon_enable(module='Qcycles_guide')
    c.preview_denoiser = 'DLSS'
    c.dlss_progressive = False
    s.gz_guide_use_photons = True
    assert c.caustics_method == 'PHOTON' and not c.dlss_progressive
    cases = [('MNEE', density) for density in (100, 50, 25, 1)]
else:
    c.use_auto_tile = False
    c.photon_caustics_separate_sampling = True
    c.light_tracing_paths = c.photon_caustics_count = 16384
    c.photon_caustics_sampling_budget = 'INDEPENDENT'
    c.photon_caustics_samples = 12
    c.photon_cache_order = 'BEFORE'
    cases = [('LIGHT_TRACING', 100), ('PHOTON', 100), ('LIGHT_TRACING', 25), ('PHOTON', 25)]
for method, density in cases:
    c.caustics_method = method
    if len(args) > 1 and density < 100:
        bpy.context.view_layer.lpe_node_tree.nodes.clear()
        bpy.context.view_layer.cycles.pass_debug_sample_count = False
        c.photon_caustics_separate_sampling = False
        c.photon_cache_order = 'SIMULTANEOUS'
    c.dlss_render_density = density
    name = f'{method}_{density}'
    s.render.filepath = str(out / (name + '.exr'))
    assert c.denoiser == 'DLSS' and not c.dlss_progressive
    print('CHECK', name, c.denoiser, 'viewport progressive', c.dlss_progressive, flush=True)
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    passes = read_passes(s.render.filepath)
    rgb = passes['Combined']
    noisy = passes['Noisy Image']
    assert rgb.shape == noisy.shape == (360, 640, 3)
    assert rgb.mean() > 0 and np.any(rgb != noisy)
    if len(args) > 1:
        assert passes['Caustics'].sum() > 0
    print('PASS', name, float(rgb.mean()), float(noisy.mean()),
          float(passes.get('Caustics', np.zeros(1)).sum()), flush=True)
    if density == 100:
        c.use_denoising = False
        s.render.filepath = str(out / (name + '_raw.exr'))
        assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
        reference = read_passes(s.render.filepath)
        delta = float(np.max(np.abs(reference['Combined'] - noisy)))
        print('CHECK raw', method, delta, flush=True)
        np.testing.assert_allclose(reference['Combined'], noisy, atol=3e-5, rtol=1e-4)
        if len(args) > 1:
            np.testing.assert_allclose(reference['Caustics'], passes['Caustics'], atol=3e-5, rtol=1e-4)
        c.use_denoising = True
    if density == 25:
        np.testing.assert_array_equal(noisy[::2, ::2], noisy[1::2, 1::2])
