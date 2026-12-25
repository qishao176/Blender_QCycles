# SPDX-License-Identifier: Apache-2.0
"""Run on LightTracing_Suzanne1.blend via blender -b -P this.py -- output method spp seed modes...
Modes are off/per (DLSS with either value of a retired file property), ref (no denoising).
Final DLSS must merge both stored preferences, ignoring saved tile and light budgets.
Add multi before the modes for two caustic spots and a non-caustic fill.
Use the animation mode with multi to exercise 150% output and a moving camera.
The samples argument sets the subsequent-frame budget. Test with 1 and 3.
Use --log cycles --log-level debug
and verify the temporal batch count in addition to the EXR assertions.
"""
import os
from pathlib import Path
import sys
import time

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_state_limits import connect
from cycles_lpe_path_segment import select, whole_event
from cycles_sss_passes import read_passes

folder, method, samples, seed, *modes = sys.argv[sys.argv.index('--') + 1:]
multi = 'multi' in modes
if multi:
    modes.remove('multi')
out = Path(folder).resolve()
out.mkdir(exist_ok=True, parents=True)
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type = 'OPTIX'
prefs.refresh_devices()
gpu = next(d for d in prefs.devices if d.type == 'OPTIX' and '5070' in d.name)
for d in prefs.devices:
    d.use = d.id == gpu.id
assert prefs.has_dlss_gpu_devices()
s = bpy.context.scene
s.render.engine = 'CYCLES'
s.render.resolution_percentage = 100
s.render.resolution_x, s.render.resolution_y = 640, 360
s.render.use_compositing = s.render.use_sequencer = False
s.render.use_persistent_data = True
s.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
s.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
s.render.image_settings.color_depth = '32'
# Lossy DWAA/DWAB compress each pass separately, invalidating linear identities.
s.render.image_settings.exr_codec = 'ZIP'
s.render.use_motion_blur = os.getenv('TEST_DLSS_SHUTTER') == '1'
c = s.cycles
c.device = 'GPU'
c.caustics_reflective = c.caustics_refractive = True
c.caustics_method = method
if method == 'PHOTON':
    # Independent GPU fits diverge even with the same seed. Keep the light proposal fixed.
    c.use_photon_guiding = False
c.denoiser = 'DLSS'
c.dlss_denoise_passes = os.environ.get('TEST_DLSS_PASSES') == '1'
c.dlss_render_density = float(os.environ.get('TEST_DLSS_DENSITY', 65))
c.seed = int(seed)
c.use_animated_seed = False
c.sampling_pattern = 'AUTOMATIC'
c.dlss_animation_first_samples = c.samples = int(samples)
c.use_auto_tile = os.environ.get('TEST_AUTO_TILE') == '1'
if c.use_auto_tile:
    c.tile_size = int(os.environ.get('TEST_TILE_SIZE', '2048'))
c.use_adaptive_sampling = False
c.photon_caustics_separate_sampling = os.environ.get('TEST_SEPARATE', '1') == '1'
c.photon_caustics_sampling_budget = 'INDEPENDENT'
c.photon_caustics_samples = int(os.environ.get("TEST_LIGHT_SAMPLES", c.samples))
c.use_photon_cache = os.environ.get('TEST_PHOTON_CACHE', '1') == '1'
c.photon_cache_order = os.environ.get("TEST_LIGHT_ORDER", "BEFORE")
print("BUDGET", method, c.samples, c.photon_caustics_samples, c.photon_cache_order,
      "separate", c.photon_caustics_separate_sampling, "tiled", c.use_auto_tile, flush=True)
c.light_tracing_paths = c.photon_caustics_count = 32768
layer = bpy.context.view_layer
layer.cycles.use_pass_caustics = True
layer.cycles.pass_debug_sample_count = True
tree = bpy.data.node_groups.new('DLSS Temporal', 'LPENodeTree')
layer.lpe_node_tree = tree
node = tree.nodes.new('LPENodeOutput')
node.path_items.clear()
lamp = next(o for o in s.objects if o.type == 'LIGHT' and o.data.cycles.is_caustics_light)
lamps = {'Lamp': lamp}
if multi:
    from mathutils import Vector
    for key, offset, scale, color in [('Rim', (-1.1, .4, 0), .35, (.45, .75, 1)),
                                      ('Fill', (0, -2, .5), .2, (1, .5, .25))]:
        ob = lamp.copy()
        ob.data = lamp.data.copy()
        ob.name = key
        s.collection.objects.link(ob)
        ob.location += Vector(offset)
        ob.rotation_euler = (s.objects['Cube'].location - ob.location).to_track_quat('-Z', 'Y').to_euler()
        ob.data.energy *= scale
        ob.data.color = color
        ob.data.cycles.is_caustics_light = key != 'Fill'
        lamps[key] = ob
for key, ob in lamps.items():
    source = select(tree, ob, 'Total Light', match='DEFAULT')
    connect(tree, node, key, whole_event(tree, source, 'CAUSTICS'))
    connect(tree, node, key + 'Scene', whole_event(tree, source, 'CAUSTICS', count=0))
    connect(tree, node, key + 'Total', source)
connect(tree, node, 'World', tree.nodes.new('LPENodeWorld').outputs['Total Light'])
layer.update()
assert not tree.state_error, tree.state_error
animation = modes == ['animation']
if animation:
    c.use_denoising = True
    c.dlss_animation_first_samples = 4
    c.dlss_animation_next_samples = int(samples)
    c.dlss_denoise_passes = True
    c.dlss_render_density = 100
    s.frame_start, s.frame_end = 1, 4
    s.frame_set(1)
    s.camera.keyframe_insert('location', frame=1)
    s.camera.location.x += .12
    s.camera.keyframe_insert('location', frame=4)
    s.render.resolution_percentage = 150
    s.render.filepath = str(out / 'shot_')
    start = time.perf_counter()
    assert bpy.ops.render.render(animation=True) == {'FINISHED'}
    elapsed = time.perf_counter() - start
    modes = [f'shot_{i:04}' for i in range(1, 5)]

baseline = None
for mode in modes:
    if animation:
        label = mode
        p = read_passes(out / (label + '.exr'))
        assert p['Combined'].shape == (540, 960, 3)
    else:
        assert mode in ('off', 'ref', 'per')
        label = f'{method}_{samples}_{seed}_{mode}'
        c.use_denoising = mode != 'ref'
        # Old files may still contain this IDProperty. It must not affect the render.
        assert not hasattr(c, 'dlss_denoise_caustics')
        c['dlss_denoise_caustics'] = mode == 'per'
        layer.update()
        assert not tree.state_error, tree.state_error
        print('LPE STATES', label, tree.state_count, tree.state_limit, flush=True)
        print('LEGACY FILE FLAG', label, mode == 'per', flush=True)
        s.render.filepath = str(out / (label + '.exr'))
        print('BEGIN', label, flush=True)
        start = time.perf_counter()
        assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
        elapsed = time.perf_counter() - start
        p = read_passes(s.render.filepath)
    assert p['Caustics'].mean() > 0
    raw = p['Combined' if mode == 'ref' or c.dlss_denoise_passes else 'Noisy Image']
    caustics = sum(p['LPE_' + k] for k in lamps)
    scene = sum(p['LPE_' + k + 'Scene'] for k in lamps) + p['LPE_World']
    assert np.allclose(p['Debug Sample Count'], 1.0), np.unique(p['Debug Sample Count'])
    print('PARTITION', label, float(np.abs(caustics - p['Caustics']).max()),
          float(np.abs(scene + caustics - raw).max()), flush=True)
    for k in lamps:
        light, ordinary, total = (p['LPE_' + k + suffix] for suffix in ('', 'Scene', 'Total'))
        print('LPE', label, k, float(light.mean()), float(ordinary.mean()), float(total.mean()),
              float(np.abs(total - light - ordinary).max()), flush=True)
        assert ordinary.mean() > 0 and (np.max(np.abs(light)) == 0 if k == 'Fill' else light.mean() > 0)
        np.testing.assert_allclose(total, light + ordinary, atol=5e-5, rtol=2e-4)
    np.testing.assert_allclose(p['Caustics'], caustics, atol=5e-5, rtol=2e-4)
    np.testing.assert_allclose(raw, scene + caustics, atol=5e-5, rtol=2e-4)
    print('RESULT', label, elapsed, float(p['Combined'].mean()), float(p['Caustics'].mean()), flush=True)
    if animation or mode == 'ref':
        continue
    if baseline is None:
        baseline = p
    for name in ('Noisy Image', 'Caustics', 'Debug Sample Count', *(k for k in p if k.startswith('LPE_'))):
        if c.dlss_denoise_passes and name not in ('Noisy Image', 'Debug Sample Count'):
            continue
        print('DIFF', label, name, np.abs(p[name] - baseline[name]).max(), flush=True)
        np.testing.assert_allclose(p[name], baseline[name], atol=1e-4, rtol=2e-4)

if not animation and os.environ.get('TEST_SAVE_BLEND_DIR'):
    save_dir = Path(os.environ['TEST_SAVE_BLEND_DIR'])
    save_dir.mkdir(exist_ok=True, parents=True)
    c.use_denoising = True
    c.dlss_progressive = True
    del c["dlss_denoise_caustics"]
    s.render.filepath = '//multi_light_preview.exr'
    bpy.ops.wm.save_as_mainfile(filepath=str(save_dir / f'{method}_MultiLight_Suzanne.blend'))
