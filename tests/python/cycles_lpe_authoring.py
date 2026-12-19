# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Native authoring after removal of result editing, supplementary sampling and Mix."""
import argparse
from pathlib import Path
import sys
import tempfile

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_lpe_native_override import shared_instances
from cycles_sss_passes import setup, render, read_passes, close


def apply(tree, manager):
    return bpy.ops.node.lpe_apply(tree_uid=tree.session_uid,
                                 node_identifier=manager.node_identifier,
                                 item_identifier='Item_%d' % manager.path_items[0].identifier)


def native_apply(directory, device):
    scene, _, _, _, light, _ = setup(device)
    tree = bpy.data.node_groups.new('Authoring only', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = light
    override = tree.nodes.new('LPENodeLightOverride')
    override.color = (0.2, 0.4, 0.8)
    override.power = 700
    override.exposure = 1
    override.use_temperature = True
    override.temperature = 4300
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.new('Path')
    tree.links.new(source.outputs[0], override.inputs[0])
    tree.links.new(override.outputs[0], item_input(output))
    assert 'Light Edit chain' in tree.state_error, tree.state_error
    manager = tree.nodes.new('LPENodeSceneEdit')
    tree.links.new(override.outputs[0], item_input(manager))
    tree.links.new(manager.outputs[0], item_input(output))
    assert not tree.state_error, tree.state_error
    assert not hasattr(output.path_items[0], 'operations')
    assert not hasattr(manager, 'additional_samples')
    assert not hasattr(manager, 'cache_status')
    assert not hasattr(scene.render, 'lpe_edit_available')
    assert not hasattr(bpy.types, 'LPELightOperation')
    for kind in ('ShaderNodeMix', 'ShaderNodeMixRGB'):
        try:
            tree.nodes.new(kind)
        except RuntimeError:
            pass
        else:
            raise AssertionError(kind + ' must be unavailable in LPE')
    for kind in ('lpe_capture_viewport', 'lpe_update_lighting', 'lpe_stack_add'):
        try:
            getattr(bpy.ops.node, kind).get_rna_type()
        except (RuntimeError, KeyError):
            pass
        else:
            raise AssertionError(kind + ' must be removed')
    # A view-layer switch does not affect the node's independent default.
    viewer = tree.nodes.new('LPENodeViewer')
    assert viewer.use_denoising is False
    tree.nodes.remove(viewer)
    original_parameters = {name: getattr(light.data, name) for name in
                           ('energy', 'exposure', 'temperature', 'use_temperature')}
    original_parameters['color'] = tuple(light.data.color)
    source.mute = True
    assert apply(tree, manager) == {'FINISHED'}
    assert light.data.energy == original_parameters['energy'] and not override.mute
    source.mute = False
    assert apply(tree, manager) == {'FINISHED'}, 'Apply must work before the first render'
    assert light.data.energy == 700
    for name, value in original_parameters.items():
        setattr(light.data, name, value)
    override.mute = False
    original = light.data.energy
    bpy.context.view_layer.lightgroups.add(name='NativeLPE')
    light.lightgroup = 'NativeLPE'
    virtual = render(directory, 'native_virtual')
    assert 'Combined_NativeLPE' in virtual
    assert light.data.energy == original
    assert apply(tree, manager) == {'FINISHED'}
    assert light.data.energy == 700 and light.data.use_temperature
    assert override.mute
    actual = render(directory, 'native_applied')
    for name in ('Combined', 'Combined_NativeLPE', 'Diffuse Direct', 'Diffuse Indirect', 'SSS Direct', 'SSS Indirect',
                 'Glossy Direct', 'Glossy Indirect'):
        if name in virtual:
            close(actual[name], virtual[name], 'Native Apply ' + name)
    assert apply(tree, manager) == {'FINISHED'}
    assert light.data.energy == 700
    other = light.copy()
    scene.collection.objects.link(other)
    assert override.mute
    assert apply(tree, manager) == {'FINISHED'}  # Nothing pending on the shared data.
    tree.links.new(source.outputs[0], item_input(manager))
    assert apply(tree, manager) == {'FINISHED'}  # A passthrough does not write either.
    assert light.data == other.data and light.data.energy == 700
    tree.links.new(override.outputs[0], item_input(manager))
    override.mute = False
    override.power = 900
    # Include an independent target to catch partial writes on a rejected batch.
    unique = other.copy()
    unique.data = other.data.copy()
    unique.data.energy = 125
    unique.data.use_fake_user = True
    scene.collection.objects.link(unique)
    source.path_items.new('Independent')
    item_input(source, 1).default_value = unique

    def expect_shared_rejection():
        try:
            apply(tree, manager)
        except RuntimeError as error:
            assert light.data.name in str(error) and other.name in str(error), error
            assert light.name in str(error), error
        else:
            raise AssertionError('Writing shared light data must fail')
        assert light.data == other.data and light.data.energy == 700
        assert unique.data.energy == 125 and not override.mute

    expect_shared_rejection()
    source.path_items.new('Other')
    item_input(source, 2).default_value = other
    expect_shared_rejection()  # Selecting every owner still requires single-user data.
    other.data = other.data.copy()
    assert apply(tree, manager) == {'FINISHED'}
    assert light.data.energy == other.data.energy == unique.data.energy == 900
    # Apply works without any render or viewport as well.
    fresh = tree.nodes.new('LPENodeLightOverride')
    fresh.power = 1100
    tree.links.new(source.outputs[0], fresh.inputs[0])
    tree.links.new(fresh.outputs[0], item_input(manager))
    assert apply(tree, manager) == {'FINISHED'}
    assert light.data.energy == 1100 and fresh.mute
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = 'OPENIMAGEDENOISE'
    scene.cycles.denoising_use_gpu = False
    denoised = render(directory, 'native_final_denoising')
    assert np.isfinite(denoised['Combined']).all() and denoised['Combined'].max() > 0.01
    print('PASS: native parameter Apply and removed post-result APIs', device, flush=True)


def animated_override(directory, device):
    scene, _, _, _, light, _ = setup(device)
    tree = bpy.data.node_groups.new('Animated Light Edit', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = light
    override = tree.nodes.new('LPENodeLightOverride')
    manager = tree.nodes.new('LPENodeSceneEdit')
    tree.links.new(source.outputs[0], override.inputs[0])
    tree.links.new(override.outputs[0], item_input(manager))
    values = ((200, (1, 0.2, 0.1)), (800, (0.1, 0.3, 1)))
    for frame, (power, color) in enumerate(values, 1):
        override.power, override.color = power, color
        override.keyframe_insert('power', frame=frame)
        override.keyframe_insert('color', frame=frame)
    scene.frame_start, scene.frame_end = 1, 2
    scene.render.filepath = str(directory / 'animated_')
    # Exercise the render animation depsgraph, which need not flush its values
    # to the original node tree, rather than only calling frame_set in the UI.
    bpy.ops.render.render(animation=True)
    images = [read_passes(scene.render.frame_path(frame=frame)) for frame in (1, 2)]
    bpy.context.view_layer.lpe_node_tree = None
    for frame, (power, color) in enumerate(values, 1):
        scene.frame_set(frame)
        light.data.energy, light.data.color = power, color
        light.data.exposure = 0
        light.data.use_temperature = False
        reference = render(directory, 'explicit_frame_%d' % frame)
        for name in ('Combined', 'Diffuse Direct', 'Diffuse Indirect', 'Glossy Direct'):
            if name in reference:
                close(images[frame - 1][name], reference[name], 'Animated override ' + name)
    assert not np.allclose(images[0]['Combined'], images[1]['Combined'])
    print('PASS: animated Light Edit matches native lights in both rendered frames', device, flush=True)


def repeat_union(directory, device):
    scene, _, _, _, light, ground = setup(device)
    sphere = next(ob for ob in scene.objects if ob.type == 'MESH' and ob != ground)
    tree = bpy.data.node_groups.new('Repeated union', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = light
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.new('Repeated')

    def extend(socket):
        for ob in (sphere, ground):
            node = tree.nodes.new('LPENodeObject')
            item_input(node).default_value = ob
            tree.links.new(socket, node.inputs['Light Path'])
            socket = node.outputs[0]
        return socket

    start = tree.nodes.new('GeometryNodeRepeatInput')
    end = tree.nodes.new('GeometryNodeRepeatOutput')
    end.repeat_items.new('RGBA', 'Path')
    start.pair_with_output(end)
    start.inputs['Iterations'].default_value = 3
    tree.links.new(source.outputs[0], start.inputs['Path'])
    union = tree.nodes.new('LPENodeMerge')
    tree.links.new(start.outputs['Path'], union.inputs[0])
    tree.links.new(extend(start.outputs['Path']), union.inputs[0])
    tree.links.new(union.outputs[0], end.inputs['Path'])
    tree.links.new(end.outputs['Path'], item_input(output))
    explicit = tree.nodes.new('LPENodeMerge')
    socket = source.outputs[0]
    for _ in range(3):
        socket = extend(socket)
        tree.links.new(socket, explicit.inputs[0])
    output.path_items.new('Explicit')
    tree.links.new(explicit.outputs[0], item_input(output, 1))
    passes = render(directory, 'repeat_union')
    close(passes['LPE_Repeated'], passes['LPE_Explicit'],
          'Repeat is an explicit path union, not accumulated color')
    print('PASS: repeat path union', device, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CPU')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        native_apply(directory, args.device)
        animated_override(directory, args.device)
        repeat_union(directory, args.device)
        shared_instances(directory, args.device)
