# SPDX-License-Identifier: Apache-2.0
"""Run with blender -b --factory-startup -P this.py -- output.

Use a nonzero signal for each lighting family. Compare the actual EXR pixels
with and without joint reconstruction, including a one-sample animation frame.
"""
import os
from pathlib import Path
import sys

import bpy
import numpy as np
import OpenImageIO as oiio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_path_segment import select
from cycles_lpe_state_limits import connect
from cycles_sss_passes import read_passes, setup

out = Path(sys.argv[sys.argv.index('--') + 1]).resolve()
out.mkdir(parents=True, exist_ok=True)
scene, mat, sss, output, lamp, ground = setup('OPTIX')
r, c = scene.render, scene.cycles
r.resolution_x, r.resolution_y, r.resolution_percentage = 192, 128, 150
r.film_transparent = False
r.image_settings.exr_codec = 'ZIP'
r.use_persistent_data = True
scene.camera.data.type = 'PERSP'
scene.camera.data.lens = 43
ground.visible_camera = True
ground.scale = (.025, .025, .025)
layer = bpy.context.view_layer
layer.use_pass_ambient_occlusion = True
layer.cycles.pass_debug_sample_count = layer.cycles.use_pass_volume_majorant = True
layer.cycles.use_pass_volume_scatter = layer.cycles.use_pass_volume_transmit = True
layer.lightgroups.add(name='Key')
lamp.lightgroup = 'Key'
group = layer.lightgroups['Key']
families = ('Diffuse', 'Glossy', 'Transmission', 'SSS')
for family in ('diffuse', 'glossy', 'transmission', 'subsurface', 'volume'):
    setattr(group, 'use_pass_' + family + '_all', True)
    setattr(group, 'use_pass_' + family + '_combined', True)
shader = mat.node_tree.nodes.new('ShaderNodeBsdfPrincipled')
shader.inputs['Base Color'].default_value = (.75, .52, .4, 1)
shader.inputs['Roughness'].default_value = .24
shader.inputs['Subsurface Weight'].default_value = .35
shader.inputs['Transmission Weight'].default_value = .4
shader.inputs['Emission Color'].default_value = (.1, .25, .4, 1)
shader.inputs['Emission Strength'].default_value = .3
mat.node_tree.links.new(shader.outputs[0], output.inputs['Surface'])
bpy.ops.mesh.primitive_cube_add(size=4)
fog = bpy.data.materials.new('Fog')
fog.use_nodes = True
nodes = fog.node_tree.nodes
nodes.remove(nodes['Principled BSDF'])
volume = nodes.new('ShaderNodeVolumeScatter')
volume.inputs['Density'].default_value = .08
fog.node_tree.links.new(volume.outputs[0], nodes['Material Output'].inputs['Volume'])
bpy.context.object.data.materials.append(fog)
tree = bpy.data.node_groups.new('Lighting', 'LPENodeTree')
layer.lpe_node_tree = tree
node = tree.nodes.new('LPENodeOutput')
node.path_items.clear()
connect(tree, node, 'Key', select(tree, lamp, 'Total Light', match='DEFAULT'))
layer.update()
assert not tree.state_error, tree.state_error
c.denoiser = 'DLSS'
c.use_denoising = True
c.dlss_render_density = 100
c.volume_bounces = 3
c.samples = 17
layer.samples = 11
c.dlss_animation_first_samples = 8
c.dlss_animation_next_samples = 1
c.use_adaptive_sampling = True
scene.frame_start, scene.frame_end = 1, 2
scene.camera.keyframe_insert('location', frame=1)
scene.camera.location.x += .04
scene.camera.keyframe_insert('location', frame=2)
scene.frame_set(1)


def lighting_passes(path):
    passes = read_passes(path)
    # The majorant diagnostic is a scalar Z plane in a separate EXR part.
    image = oiio.ImageInput.open(str(path))
    try:
        part = 0
        while image.seek_subimage(part, 0):
            channels = list(image.spec().channelnames)
            key = layer.name + '.Volume Majorant.Z'
            if key in channels:
                i = channels.index(key)
                pixels = image.read_image(part, 0, i, i + 1, oiio.FLOAT)
                assert np.isfinite(pixels).all()
                passes['Volume Majorant'] = pixels
                break
            part += 1
    finally:
        image.close()
    return passes


def render(label, joint):
    c.dlss_denoise_passes = joint
    r.filepath = str(out / (label + '_'))
    assert bpy.ops.render.render(animation=True) == {'FINISHED'}
    return [lighting_passes(out / f'{label}_{frame:04}.exr') for frame in (1, 2)]


channels = [f'{family} {part}' for family in families for part in ('Direct', 'Indirect', 'Color')]
channels += ['Emission', 'Environment', 'Volume Direct', 'Volume Indirect',
             'Volume Scatter', 'Volume Transmit', 'Volume Majorant', 'Ambient Occlusion',
             'Combined_Key', 'LPE_Key']
raw = render('raw', False)
joint = render('joint', True)
for index, (before, after) in enumerate(zip(raw, joint), 1):
    np.testing.assert_allclose(after['Debug Sample Count'], 1)
    np.testing.assert_allclose(before['Noisy Image'], after['Noisy Image'], atol=3e-5, rtol=2e-4)
    np.testing.assert_allclose(after['LPE_Key'], after['Combined_Key'], atol=5e-5, rtol=2e-4)
    changed = []
    for name in channels + sorted(k for k in after if k.startswith('lg_Key_')):
        delta = np.abs(after[name] - before[name]).mean()
        signal = np.abs(after[name]).mean()
        print('LIGHTING', index, name, 'mean', float(signal), 'delta', float(delta), flush=True)
        if signal > 0 and delta > 0:
            changed.append(name)
    assert not set(channels) - set(changed), set(channels) - set(changed)
    for family in ('Diff', 'Glos', 'Trans', 'SSS', 'Vol'):
        key = 'lg_Key_' + family
        np.testing.assert_allclose(after[key], after[key + '_Dir'] + after[key + '_Ind'],
                                   atol=5e-5, rtol=2e-4)
    layers = sum((after[f + ' Direct'] + after[f + ' Indirect']) * after[f + ' Color']
                 for f in families)
    layers += sum(after[k] for k in ('Emission', 'Environment', 'Volume Direct', 'Volume Indirect'))
    error = np.abs(layers - after['Combined']).sum() / np.abs(after['Combined']).sum()
    print('LIGHTING_SUM', index, len(changed), float(error), flush=True)
    assert error < 5e-5, error


# Hold the sample budget and raw Film fixed while explicitly invalidating RR
# and joint histories. This distinguishes temporal reuse from spatial filtering.
os.environ['CYCLES_DLSS_TEST_HISTORY_RESET'] = '1'
try:
    fresh = render('fresh', True)
finally:
    del os.environ['CYCLES_DLSS_TEST_HISTORY_RESET']
np.testing.assert_allclose(fresh[1]['Noisy Image'], joint[1]['Noisy Image'], atol=3e-5, rtol=2e-4)
for name in ['Combined', *channels]:
    diff = np.abs(fresh[1][name] - joint[1][name]).mean()
    print('HISTORY_DELTA', name, float(diff), flush=True)
    assert diff > 0, name

# Shadow Catcher is a multiplicative ratio with an independent noisy output.
ground.is_shadow_catcher = True
c.dlss_animation_first_samples = 4
for label, enabled in [('raw', False), ('joint', True), ('approximate', True)]:
    layer.cycles.use_pass_shadow_catcher = label != 'approximate'
    c.dlss_denoise_passes = enabled
    r.filepath = str(out / f'shadow_{label}.exr')
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    passes = read_passes(r.filepath)
    assert passes['Combined'].mean() > 0
    if label == 'raw':
        original = passes['Noisy Shadow Catcher']
        np.testing.assert_allclose(passes['Shadow Catcher'], original, atol=1e-5)
    elif label == 'joint':
        np.testing.assert_allclose(passes['Noisy Shadow Catcher'], original, atol=3e-5, rtol=2e-4)
        assert np.abs(passes['Shadow Catcher'] - original).mean() > 1e-5
    print('SHADOW', label, float(passes['Combined'].mean()), flush=True)


ground.is_shadow_catcher = False
layer.cycles.use_pass_shadow_catcher = True
c.dlss_render_density = 65
c.dlss_animation_first_samples = 2
r.filepath = str(out / 'empty_catcher.exr')
assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
passes = read_passes(r.filepath)
for name in ('Shadow Catcher', 'Noisy Shadow Catcher'):
    np.testing.assert_allclose(passes[name], 1)
print('EMPTY CATCHER PASS', flush=True)
