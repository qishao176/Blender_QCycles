# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0

"""Check shader AOV names against private LPE buffers using multilayer EXR pixels.

blender -b --factory-startup --python-exit-code 1 -P tests/python/cycles_lpe_aov_names.py -- --device CPU
"""

import argparse
from pathlib import Path
import sys
import tempfile

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_sss_passes import close, material, read_passes, render, setup


# Keep both the preferred name and the first numbered alternative occupied.
NAMES = (
    'Control', '__LPE_raw_test', '__LPE_union_test', '__LPE_mask_test', '__LPE_edit_test',
    '__LPE_shadow_test', '__LPE_raw_0', '__LPE_raw_0_001', '__LPE_union_0', '__LPE_union_0_001',
    '__LPE_mask_0', '__LPE_mask_0_001', '__LPE_edit_0', '__LPE_edit_0_001',
    '__LPE_edit_global_0', '__LPE_edit_global_0_001',
    '__LPE_shadow_0_reference', '__LPE_shadow_0_001_blocked',
)


def make_tree(light, sphere, ground):
    tree = bpy.data.node_groups.new('AOV name regression', 'LPENodeTree')
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()

    def emit(name, socket):
        output.path_items.new(name)
        tree.links.new(socket, item_input(output, len(output.path_items) - 1))

    def select(obj, upstream=None):
        node = tree.nodes.new('LPENodeObject')
        item_input(node).default_value = obj
        if upstream:
            tree.links.new(upstream, node.inputs['Light Path'])
        return node

    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = light
    total = source.outputs['Total Light']
    emit('Raw', total)
    emit('Mask', select(sphere).outputs['Mask'])
    caster = select(sphere, total)
    receiver = select(ground, caster.outputs['Shadow'])
    emit('Shadow', receiver.outputs['Total Light'])
    union = tree.nodes.new('LPENodeMerge')
    tree.links.new(caster.outputs['Diffuse'], union.inputs[0])
    tree.links.new(select(ground, total).outputs['Diffuse'], union.inputs[0])
    emit('Union', union.outputs[0])
    manager = tree.nodes.new('LPENodeSceneEdit')
    tree.links.new(caster.outputs['Diffuse'], item_input(manager))
    emit('Edit', manager.outputs[0])
    return tree


def run(directory, device, persistent):
    scene, original, _, _, light, ground = setup(device)
    scene.render.use_persistent_data = persistent
    scene.cycles.samples = 8
    ground.visible_camera = True
    sphere = next(obj for obj in scene.objects if obj.active_material == original)
    mat, _, _ = material('AOV surface', 'ShaderNodeBsdfDiffuse', (0.7, 0.4, 0.2))
    sphere.active_material = mat
    layer = bpy.context.view_layer
    tree = make_tree(light, sphere, ground)
    entries = []
    for i, name in enumerate(NAMES):
        slot = layer.aovs.add()
        slot.type = 'COLOR' if i % 2 else 'VALUE'
        node = mat.node_tree.nodes.new('ShaderNodeOutputAOV')
        value = (i + 1) / 32
        node.inputs['Value'].default_value = value
        node.inputs['Color'].default_value = (value, value / 2, value / 4, 1)
        entries.append((slot, node))

    def capture(label, graph, collision):
        layer.lpe_node_tree = graph
        names = NAMES if collision else tuple(f'Plain_{i}' for i in range(len(entries)))
        for (slot, node), name in zip(entries, names):
            slot.name = name
            node.aov_name = name
        layer.update_render_passes()
        layer.update()
        if graph:
            assert not tree.state_error, tree.state_error
        passes = render(directory, label)
        for i, ((slot, node), name) in enumerate(zip(entries, names)):
            assert slot.is_valid and slot.name == node.aov_name == name, name
            pixels = passes.pop(name)
            close(pixels.max(), (i + 1) / 32, label + ' ' + name)
            passes[f'AOV_{i}'] = pixels
        assert passes['Combined'].max() > 0.1
        if graph:
            for output in ('Raw', 'Union', 'Edit', 'Mask'):
                assert passes['LPE_' + output].max() > 0.01, output
            shadow = passes['LPE_Shadow']
            assert shadow.min() < 0.95 and shadow.max() > 0.99
        return passes

    def compare(actual, reference):
        assert actual.keys() == reference.keys(), actual.keys() ^ reference.keys()
        for key, pixels in actual.items():
            close(pixels, reference[key], key)

    plain = capture('plain', None, False)
    compare(capture('prefixes', None, True), plain)
    baseline = capture('baseline', tree, False)
    compare(capture('collisions', tree, True), baseline)
    # An unregistered shader output must not resolve to the numbered scalar mask.
    orphan = mat.node_tree.nodes.new('ShaderNodeOutputAOV')
    orphan.aov_name = '__LPE_mask_0_002'
    orphan.inputs['Value'].default_value = 0.75
    compare(capture('orphan', tree, True), baseline)
    compare(capture('detached', None, True), plain)
    compare(capture('reattached', tree, True), baseline)
    compare(capture('restored', tree, False), baseline)

    # A second layer reuses the same shader with a different order and no matcher.
    other = scene.view_layers.new('Reordered')
    for i in reversed(range(len(entries))):
        slot = other.aovs.add()
        slot.type = entries[i][0].type
        slot.name = NAMES[i]
    other.update_render_passes()
    compare(capture('two_layers', tree, True), baseline)
    reordered = read_passes(scene.render.filepath, other.name)
    for i, name in enumerate(NAMES):
        close(reordered[name].max(), (i + 1) / 32, 'Reordered ' + name)
    assert not any(name.startswith('LPE_') for name in reordered)
    print('PASS: LPE and shader AOV name isolation', device, 'persistent', persistent, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CPU')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    with tempfile.TemporaryDirectory() as tmp:
        for persistent in (False, True):
            run(Path(tmp), args.device, persistent)
