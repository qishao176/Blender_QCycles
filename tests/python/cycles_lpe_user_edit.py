# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Regression for the supplied Light -> Override -> Light Edit -> Output file."""
import argparse
from pathlib import Path
import sys
import tempfile
import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import render, read_passes, close
from cycles_lpe_passes import item_input


def run(directory, device, filename):
    bpy.ops.wm.open_mainfile(filepath=str(filename))
    scene = bpy.context.scene
    scene.cycles.samples = 32
    scene.cycles.use_denoising = False
    scene.cycles.use_adaptive_sampling = False
    scene.render.resolution_percentage = 15
    scene.render.use_compositing = False
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    if device != 'CPU':
        prefs = bpy.context.preferences.addons['cycles'].preferences
        prefs.compute_device_type = device
        prefs.get_device_list(device)
        for d in prefs.devices:
            d.use = d.type == device
        scene.cycles.device = 'GPU'
    else:
        scene.cycles.device = 'CPU'
    tree = bpy.context.view_layer.lpe_node_tree
    source = next(n for n in tree.nodes if n.bl_idname == 'LPENodeLight')
    override = next(n for n in tree.nodes if n.bl_idname == 'LPENodeLightOverride')
    manager = next(n for n in tree.nodes if n.bl_idname == 'LPENodeSceneEdit')
    output = next(n for n in tree.nodes if n.bl_idname == 'LPENodeOutput')
    edited_name = 'LPE_' + output.path_items[0].name
    output.path_items.new('SamplingReference')
    tree.links.new(source.outputs['Total Light'], item_input(output, len(output.path_items) - 1))
    light = item_input(source).default_value.data
    names = ('color', 'energy', 'exposure', 'temperature', 'use_temperature')
    original = {name: tuple(light.color) if name == 'color' else getattr(light, name) for name in names}
    edited = render(directory, 'virtual_edited')
    assert tuple(light.color) == original['color'] and light.energy == original['energy']
    for name, value in (('color', tuple(override.color)), ('energy', override.power),
                        ('exposure', override.exposure), ('temperature', override.temperature),
                        ('use_temperature', override.use_temperature)):
        setattr(light, name, value)
    manager.mute = override.mute = True
    explicit = render(directory, 'native_explicit')
    for name in edited.keys() & explicit.keys():
        if not name.startswith('LPE_'):
            close(edited[name], explicit[name], 'Supplied scene native equivalence: ' + name)
    for name, value in original.items():
        setattr(light, name, value)
    manager.mute = override.mute = False
    override.color = (0.1, 0.8, 0.2)
    cached = render(directory, 'green_virtual')
    path = directory / 'cached.exr'
    def apply():
        return bpy.ops.node.lpe_apply(tree_uid=tree.session_uid,
                                     node_identifier=manager.node_identifier,
                                     item_identifier='Item_%d' % manager.path_items[0].identifier)
    assert apply() == {'FINISHED'}
    light = item_input(source).default_value.data
    np.testing.assert_allclose(light.color[:], (0.1, 0.8, 0.2), atol=1e-6)
    assert override.mute
    bpy.data.images['Render Result'].save_render(str(path), scene=scene)
    close(read_passes(path)['Combined'], cached['Combined'], 'Apply preserves the edited Combined')
    assert apply() == {'FINISHED'}
    bpy.data.images['Render Result'].save_render(str(path), scene=scene)
    close(read_passes(path)['Combined'], cached['Combined'], 'Repeated Apply is idempotent')
    print('Supplied scene Combined and Apply regression passed:', device, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CPU')
    parser.add_argument('--file', type=Path, default=Path(__file__).resolve().parents[1] / 'LPE/Untitled.blend')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory), args.device, args.file)
