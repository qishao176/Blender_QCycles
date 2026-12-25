# SPDX-License-Identifier: Apache-2.0
"""Blender -b --factory-startup --disable-autoexec LightTracing_Suzanne1.blend
--python-exit-code 1 -P cycles_dlss_tiled.py -- output_dir

Check the actual camera raster, optical passes, and forced full-frame DLSS on a single OptiX GPU.
Uses the Suzanne fixture's zero-radius spotlight and glass caster, without saving the file.
"""
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_state_limits import connect
from cycles_lpe_path_segment import select, whole_event
from cycles_sss_passes import read_passes

out = Path(sys.argv[sys.argv.index('--') + 1]).resolve()
out.mkdir(parents=True, exist_ok=True)
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type = 'OPTIX'
prefs.refresh_devices()
gpu = next(d for d in prefs.devices if d.type == 'OPTIX')
for d in prefs.devices:
    d.use = d.id == gpu.id
assert prefs.has_dlss_gpu_devices()
s = bpy.context.scene
s.render.engine = 'CYCLES'
s.render.resolution_percentage = 100
s.render.use_compositing = s.render.use_sequencer = False
s.render.use_persistent_data = False
s.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
s.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
s.render.image_settings.color_depth = '32'
c = s.cycles
c.device = 'GPU'
c.caustics_reflective = c.caustics_refractive = True
c.use_denoising = True
c.denoiser = 'DLSS'
c.dlss_progressive = False
c.seed = 41
c.dlss_animation_first_samples = c.samples = 8
c.use_adaptive_sampling = False
c.photon_caustics_separate_sampling = True
c.photon_caustics_sampling_budget = 'INDEPENDENT'
c.photon_caustics_samples = 12
c.light_tracing_paths = c.photon_caustics_count = 32768
layer = bpy.context.view_layer
layer.use_pass_diffuse_direct = layer.use_pass_diffuse_indirect = True
layer.use_pass_glossy_direct = layer.use_pass_glossy_indirect = True
layer.use_pass_transmission_direct = layer.use_pass_transmission_indirect = True
layer.cycles.use_pass_caustics = True
layer.cycles.pass_debug_sample_count = True
tree = bpy.data.node_groups.new('DLSS Test', 'LPENodeTree')
layer.lpe_node_tree = tree
out_node = tree.nodes.new('LPENodeOutput')
out_node.path_items.clear()
lamp = next(o for o in s.objects if o.type == 'LIGHT' and o.data.cycles.is_caustics_light)
source = select(tree, lamp, 'Total Light', match='DEFAULT')
connect(tree, out_node, 'Lamp', whole_event(tree, source, 'CAUSTICS'))


def render(method, density, tile_size, order):
    c.caustics_method = method
    c.use_auto_tile = bool(tile_size)
    c.tile_size = tile_size or 2048
    c.photon_cache_order = order
    c.dlss_render_density = density
    ref = density == 100
    s.render.resolution_x, s.render.resolution_y = (320, 180) if ref else (640, 360)
    name = f'{method}_{density}_{tile_size}_{order}'
    s.render.filepath = str(out / (name + '.exr'))
    layer.update()
    assert not tree.state_error, tree.state_error
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    p = read_passes(s.render.filepath)
    assert p['Combined'].shape == (s.render.resolution_y, s.render.resolution_x, 3)
    assert p['Caustics'].mean() > 0 and p['LPE_Lamp'].mean() > 0
    np.testing.assert_allclose(p['Caustics'], p['LPE_Lamp'], atol=5e-5, rtol=2e-4)
    assert np.any(p['Combined'] != p['Noisy Image'])
    print('RESULT', name, float(p['Combined'].mean()), float(p['Caustics'].mean()),
          float(p['LPE_Lamp'].mean()), flush=True)
    return p


for method in ('LIGHT_TRACING', 'PHOTON'):
    ref = render(method, 100, 0, 'BEFORE')
    one = render(method, 25, 0, 'BEFORE')
    for tile_size, order in ((0, 'BEFORE'), (128, 'BEFORE'), (128, 'AFTER'), (256, 'BEFORE')):
        test = one if not tile_size else render(method, 25, tile_size, order)
        for name in ('Noisy Image', 'Caustics', 'LPE_Lamp', 'Debug Sample Count',
                     'Diffuse Direct', 'Diffuse Indirect', 'Glossy Direct', 'Glossy Indirect',
                     'Transmission Direct', 'Transmission Indirect'):
            np.testing.assert_array_equal(test[name][::2, ::2], test[name][1::2, 1::2])
            np.testing.assert_allclose(test[name][::2, ::2], ref[name], atol=5e-5, rtol=2e-4)
        # Saved tile sizes and order must not change the DLSS raster.
        np.testing.assert_allclose(test['Combined'].mean(), one['Combined'].mean(), rtol=.025)
