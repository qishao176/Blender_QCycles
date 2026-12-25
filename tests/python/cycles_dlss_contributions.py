# SPDX-License-Identifier: Apache-2.0
"""F12 EXR contribution regression. Run with -b --factory-startup -P this.py -- output."""
from pathlib import Path
import sys
import time
import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_state_limits import connect
from cycles_lpe_path_segment import select
from cycles_sss_passes import read_passes

out = Path(sys.argv[sys.argv.index('--') + 1]).resolve()
out.mkdir(exist_ok=True, parents=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type = 'OPTIX'
prefs.refresh_devices()
gpu = next(d for d in prefs.devices if d.type == 'OPTIX' and '5070' in d.name)
for dev in prefs.devices:
    dev.use = dev.id == gpu.id
s = bpy.context.scene
s.render.engine = 'CYCLES'
s.render.resolution_x, s.render.resolution_y = 640, 360
s.render.resolution_percentage = 100
s.render.use_compositing = s.render.use_sequencer = False
s.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
s.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
s.render.image_settings.color_depth = '32'
c = s.cycles
c.device = 'GPU'
c.dlss_animation_first_samples = c.samples = 32
c.seed = 41
c.use_adaptive_sampling = c.use_auto_tile = False
c.denoiser = 'DLSS'
c.use_denoising = True
c.dlss_render_density = 65
c.caustics_method = 'MNEE'
layer = bpy.context.view_layer
for family in ('diffuse', 'glossy', 'transmission', 'subsurface'):
    for part in ('direct', 'indirect', 'color'):
        setattr(layer, f'use_pass_{family}_{part}', True)
layer.use_pass_emit = layer.use_pass_environment = True
layer.cycles.use_pass_volume_direct = layer.cycles.use_pass_volume_indirect = True
layer.cycles.use_pass_caustics = True
tree = bpy.data.node_groups.new('Lights', 'LPENodeTree')
layer.lpe_node_tree = tree
node = tree.nodes.new('LPENodeOutput')
node.path_items.clear()


def surface(name, color, metal, rough):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    shader = mat.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value = (*color, 1)
    shader.inputs['Metallic'].default_value = metal
    shader.inputs['Roughness'].default_value = rough
    bpy.context.object.data.materials.append(mat)


bpy.ops.mesh.primitive_plane_add(size=200)
surface('Ground', (.36, .37, .39), 0, .7)
for x, color, metal, rough in [(-1.12, (.75, .13, .05), 0, .48), (1.12, (.68, .77, .85), 1, .13)]:
    bpy.ops.mesh.primitive_uv_sphere_add(segments=80, ring_count=48, location=(x, 0, 1))
    bpy.ops.object.shade_smooth()
    surface('Metal' if metal else 'Clay', color, metal, rough)
bpy.ops.object.camera_add(location=(0, -8.6, 3.8))
s.camera = bpy.context.object
s.camera.rotation_euler = (Vector((0, 0, .95)) - s.camera.location).to_track_quat('-Z', 'Y').to_euler()
s.camera.data.lens = 55
names = []
for name, pos, rgb, power in [('Key', (-3, -3, 5), (1, .74, .5), 480),
                              ('Fill', (4, -2, 3), (.46, .65, 1), 240),
                              ('Rim', (1, 3, 4), (.95, .96, 1), 360)]:
    bpy.ops.object.light_add(type='AREA', location=pos)
    ob = bpy.context.object
    ob.name = name
    ob.rotation_euler = (Vector((0, 0, .8)) - ob.location).to_track_quat('-Z', 'Y').to_euler()
    ob.data.color, ob.data.energy, ob.data.size = rgb, power, 2.5
    layer.lightgroups.add(name=name)
    ob.lightgroup = name
    names.append(name)
    connect(tree, node, name, select(tree, ob, 'Total Light', match='DEFAULT'))
layer.update()
assert not tree.state_error, tree.state_error
assert not c.dlss_denoise_passes
for mode in ('off', 'joint', 'native'):
    c.dlss_denoise_passes = mode != 'off'
    c.dlss_render_density = 100 if mode == 'native' else 65
    s.render.filepath = str(out / (mode + '.exr'))
    start = time.perf_counter()
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    print('TIME', mode, time.perf_counter() - start, flush=True)
    p = read_passes(s.render.filepath)
    layers = sum((p[f + ' Direct'] + p[f + ' Indirect']) * p[f + ' Color']
                 for f in ('Diffuse', 'SSS', 'Glossy', 'Transmission'))
    layers += sum(p[k] for k in ('Emission', 'Environment', 'Caustics', 'Volume Direct', 'Volume Indirect'))
    groups = sum(p['Combined_' + k] for k in names)
    lpe = sum(p['LPE_' + k] for k in names)
    for label, v in [('layers', layers), ('groups', groups), ('lpe', lpe)]:
        for key in ('Combined', 'Noisy Image'):
            diff = np.abs(v - p[key])
            print('COMPARE', mode, label, key, float(diff.sum() / np.abs(p[key]).sum()), float(diff.max()), flush=True)
            if key == ('Noisy Image' if mode == 'off' else 'Combined'):
                assert diff.sum() < 5e-5 * np.abs(p[key]).sum(), (mode, label)
    for name in names:
        assert p['Combined_' + name].mean() > 0
        np.testing.assert_allclose(p['Combined_' + name], p['LPE_' + name], rtol=2e-4, atol=3e-5)
    if mode == 'off':
        raw = p
    if mode == 'joint':
        print('STABILITY', *(float(np.abs(p[k] - raw[k]).max()) for k in ('Combined', 'Noisy Image')), flush=True)
        np.testing.assert_allclose(p['Noisy Image'], raw['Noisy Image'], atol=3e-5, rtol=2e-4)
        s.render.filepath = '//TwoSpheres.exr'
        bpy.ops.wm.save_as_mainfile(filepath=str(out / 'TwoSpheres.blend'))

# Even an explicit 16 px tile and the rounded final strip must meet NGX's 32 px minimum.
c.tile_size = 16
c.use_auto_tile = True
s.render.resolution_x, s.render.resolution_y = 96, 64
c.dlss_animation_first_samples = c.samples = 2
c.dlss_render_density = 65
s.render.filepath = str(out / 'tiny.exr')
assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
tiny = read_passes(s.render.filepath)
assert tiny['Combined'].shape == (64, 96, 3) and tiny['Combined'].mean() > 0
print('SMALL TILE PASS', tiny['Combined'].shape, flush=True)
c.use_auto_tile = False

# Deep capture uses the original samples even when DLSS is selected in the UI.
import OpenImageIO as oiio
s.render.resolution_x, s.render.resolution_y = 160, 90
c.dlss_animation_first_samples = c.samples = 8
s.render.image_settings.media_type = 'DEEP_EXR'
s.render.image_settings.file_format = 'DEEP_EXR'
c.deep_simple_mode = True
c.dlss_render_density = 65
for enabled in (False, True):
    c.use_denoising = c.dlss_denoise_passes = enabled
    s.render.filepath = str(out / ('dlss_deep.exr' if enabled else 'raw_deep.exr'))
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    image = oiio.ImageInput.open(s.render.filepath)
    spec = image.spec()
    assert spec.deep and (spec.width, spec.height) == (160, 90)
    channels = [spec.channelindex(ch) for ch in ('R', 'G', 'B', 'A', 'Z', 'ZBack')]
    assert min(channels) >= 0
    data = image.read_native_deep_image()
    image.close()
    counts = [data.samples(i) for i in range(160 * 90)]
    values = np.array([[data.deep_value(i, ch, j) for ch in channels]
                       for i, n in enumerate(counts) for j in range(n)])
    assert len(values) and np.isfinite(values).all()
    if not enabled:
        ref_counts, ref_values = counts, values
    else:
        assert counts == ref_counts
        print('DEEP', len(values), np.max(np.abs(ref_values - values), axis=0), flush=True)
        np.testing.assert_allclose(values, ref_values, atol=2e-5, rtol=2e-5)
