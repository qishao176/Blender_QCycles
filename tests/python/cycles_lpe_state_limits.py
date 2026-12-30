# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: Apache-2.0

"""Render-boundary checks for the native LPE matcher budget."""

import argparse
from pathlib import Path
import sys
import tempfile

import bpy
import _cycles
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_sss_passes import setup, render


def graph(device):
    scene, mat, shader, shader_output, light, ground = setup(device)
    scene.cycles.samples = 1
    scene.render.use_persistent_data = True
    tree = bpy.data.node_groups.new('LPE Budget Test', 'LPENodeTree')
    bpy.context.view_layer.name = 'Budget Layer'
    bpy.context.view_layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = light
    return scene, tree, output, source, ground


def connect(tree, output, name, socket):
    output.path_items.new(name)
    tree.links.new(socket, item_input(output, len(output.path_items) - 1))


def rejected(directory, name, expected, breakdown, limit=64):
    scene = bpy.context.scene
    scene.render.filepath = str(directory / (name + '.exr'))
    complete = []

    def on_complete(*args):
        complete.append(True)

    bpy.app.handlers.render_complete.append(on_complete)
    try:
        print('EXPECT LPE REJECTION:', name, flush=True)
        try:
            bpy.ops.render.render(write_still=True)
        except RuntimeError as error:
            message = str(error)
            assert 'LPE:' in message and 'Budget Layer' in message, message
            assert f'requires {expected} matcher states; limit is {limit}' in message, message
            assert breakdown in message, message
            assert 'Reduce Repeat iterations or connected outputs' in message, message
        else:
            raise AssertionError('Oversized LPE graph was allowed to render')
        assert not complete, 'Rejected render must not report successful completion'
        assert not Path(scene.render.filepath).exists(), 'Rejected render must not write an image'
        print('LPE REJECTION VERIFIED:', name, flush=True)
    finally:
        bpy.app.handlers.render_complete.remove(on_complete)


def extended(directory, device):
    scene, tree, output, source, _ = graph(device)
    assert tree.state_limit == 64 and not tree.use_extended_states
    tree.use_extended_states = True
    assert tree.state_limit == 128
    output.output_mode = 'ALWAYS'
    scene.cycles.samples = 4
    light = item_input(source).default_value

    def add_light(i):
        node = tree.nodes.new('LPENodeLight')
        item_input(node).default_value = light
        connect(tree, output, 'Light%03d' % i, node.outputs['Total Light'])
        return node

    for i in range(1, 66):
        add_light(i)
    assert tree.state_count == 65
    passes = render(directory, 'extended_65')
    assert passes['LPE_Light001'].max() > 0
    # Different film addresses can see a different order of floating-point atomics.
    np.testing.assert_allclose(passes['LPE_Light065'], passes['LPE_Light001'], rtol=1e-6, atol=1e-7)
    tree.use_extended_states = False
    rejected(directory, 'extended_disabled', 65, 'lighting 65, masks 0, light edits 0')
    tree.use_extended_states = True
    for i in range(66, 129):
        add_light(i)
    budget = _cycles.lpe_state_budget(tree.as_pointer(), scene.as_pointer(),
                                      bpy.context.view_layer.as_pointer())
    assert budget['limit'] == budget['render'][0] == budget['viewport'][0] == 128, budget
    passes = render(directory, 'extended_128')
    for i in (64, 65, 96, 127, 128):
        np.testing.assert_allclose(passes['LPE_Light%03d' % i], passes['LPE_Light001'],
                                   rtol=1e-6, atol=1e-7)
    extra = add_light(129)
    rejected(directory, 'extended_129', 129, 'lighting 129, masks 0, light edits 0', limit=128)
    tree.nodes.remove(extra)
    assert tree.state_count == tree.state_limit == 128
    render(directory, 'extended_recovered')

    # Place one event counter on either side of the word boundary. The second
    # counter starts at bit 63 and must advance to bit 64 on direct lighting.
    scene, tree, output, source, _ = graph(device)
    assert tree.state_limit == 64
    tree.use_extended_states = True
    light = item_input(source).default_value
    for i in range(60):
        add_light(i)
    for name in ('Low', 'Crossing', 'High'):
        event = tree.nodes.new('LPENodeEvent')
        event.event = 'DIFFUSE'
        event.count = 1
        tree.links.new(source.outputs['Total Light'], event.inputs[0])
        connect(tree, output, name, event.outputs[0])
    assert tree.state_count == 69, tree.state_count
    passes = render(directory, 'extended_transition')
    assert passes['LPE_Low'].max() > 0
    for name in ('Crossing', 'High'):
        np.testing.assert_allclose(passes['LPE_' + name], passes['LPE_Low'], rtol=1e-6, atol=1e-7)


def run(directory, device):
    extended(directory, device)
    scene, tree, output, source, _ = graph(device)
    event = tree.nodes.new('LPENodeEvent')
    event.count = 62
    connect(tree, output, 'ExactCount', event.outputs[0])
    render(directory, 'event_count_64')
    connect(tree, output, 'Light', source.outputs['Total Light'])
    rejected(directory, 'event_count_65', 65, 'lighting 65, masks 0, light edits 0')
    event.count = 61
    render(directory, 'event_count_recovery')

    scene, tree, output, source, _ = graph(device)
    for i in range(32):
        event = tree.nodes.new('LPENodeEvent')
        event.mode = 'PATH_SEGMENT'
        tree.links.new(source.outputs['Total Light'], event.inputs[0])
        connect(tree, output, 'Segment%d' % i, event.outputs[0])
    assert tree.state_count == 64, tree.state_count
    render(directory, 'path_segment_64')
    connect(tree, output, 'OneMoreState', source.outputs['Total Light'])
    rejected(directory, 'path_segment_65', 65, 'lighting 65, masks 0, light edits 0')

    scene, tree, output, source, _ = graph(device)
    path = source.outputs['Total Light']
    for _ in range(260):
        reroute = tree.nodes.new('NodeReroute')
        tree.links.new(path, reroute.inputs[0])
        path = reroute.outputs[0]
    connect(tree, output, 'Rerouted', path)
    try:
        bpy.ops.render.render()
    except RuntimeError as error:
        assert 'maximum traversal depth' in str(error), error
    else:
        raise AssertionError('Oversized traversal was accepted')
    tree.links.new(source.outputs['Total Light'], item_input(output))
    render(directory, 'shortened_reroute')

    scene, tree, output, source, ground = graph(device)
    sphere = next(obj for obj in scene.objects if obj.type == 'MESH' and obj != ground)
    entry = tree.nodes.new('GeometryNodeRepeatInput')
    end = tree.nodes.new('GeometryNodeRepeatOutput')
    end.repeat_items.new('RGBA', 'Path')
    entry.pair_with_output(end)
    entry.inputs['Iterations'].default_value = 8
    tree.links.new(source.outputs['Total Light'], entry.inputs['Path'])
    upstream = entry.outputs['Path']
    for obj in (ground, sphere):
        selector = tree.nodes.new('LPENodeObject')
        item_input(selector).default_value = obj
        tree.links.new(upstream, selector.inputs['Light Path'])
        upstream = selector.outputs['Total Light']
    add = tree.nodes.new('LPENodeMerge')
    tree.links.new(entry.outputs['Path'], add.inputs[0])
    tree.links.new(upstream, add.inputs[0])
    tree.links.new(add.outputs[0], end.inputs['Path'])
    connect(tree, output, 'Repeated', end.outputs['Path'])
    rejected(directory, 'repeat_73', 73, 'lighting 73, masks 0, light edits 0')

    # Seven lengths use 63 states, a source-only output uses one more. Two outputs
    # of the exact same source share one raw path, not two matcher allocations.
    entry.inputs['Iterations'].default_value = 7
    connect(tree, output, 'Source', source.outputs['Total Light'])
    connect(tree, output, 'SameSource', source.outputs['Total Light'])
    for i in range(6):
        extra = tree.nodes.new('LPENodeLight')
        item_input(extra).default_value = item_input(source).default_value
        connect(tree, output, 'Extra%d' % i, extra.outputs['Total Light'])
    render(directory, 'exactly_64_after_fix')
    world = tree.nodes.new('LPENodeWorld')
    connect(tree, output, 'World', world.outputs['Total Light'])
    rejected(directory, 'lighting_65', 65, 'lighting 65, masks 0, light edits 0')
    tree.nodes.remove(world)
    render(directory, 'persistent_recovery')
    world = tree.nodes.new('LPENodeWorld')
    tree.links.new(world.outputs['Total Light'], item_input(output, len(output.path_items) - 1))
    rejected(directory, 'same_error_after_recovery', 65, 'lighting 65, masks 0, light edits 0')

    scene, tree, output, source, ground = graph(device)
    for i in range(65):
        node = tree.nodes.new('LPENodeObject')
        item_input(node).default_value = ground
        tree.links.new(source.outputs['Total Light'], node.inputs['Light Path'])
        connect(tree, output, 'Mask%d' % i, node.outputs['Mask'])
    rejected(directory, 'masks_65', 65, 'lighting 0, masks 65, light edits 0')

    scene, tree, output, source, ground = graph(device)
    for i in range(33):
        node = tree.nodes.new('LPENodeLight')
        item_input(node).default_value = item_input(source).default_value
        connect(tree, output, 'Diffuse%d' % i, node.outputs['Diffuse'])
    rejected(directory, 'typed_sources_66', 66, 'lighting 66, masks 0, light edits 0')

    scene, tree, output, source, ground = graph(device)
    original = item_input(source).default_value
    for i in range(64):
        light = original.copy()
        light.data = original.data.copy()
        scene.collection.objects.link(light)
        source.path_items.new('Light')
        item_input(source, len(source.path_items) - 1).default_value = light
    manager = tree.nodes.new('LPENodeSceneEdit')
    tree.links.new(source.outputs['Total Light'], item_input(manager))
    connect(tree, output, 'Edited', manager.outputs[0])
    rejected(directory, 'edit_instances_65', 65, 'lighting 0, masks 0, light edits 65')
    source.path_items.remove(source.path_items[-1])
    render(directory, 'edit_instances_64_after_fix')
    print('Native LPE state budget tests passed:', device, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', default='CPU', choices=['CPU', 'CUDA', 'OPTIX'])
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory), args.device)
