# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0

"""Numerical checks for collection selection, path union and volume filtering."""
import argparse
import colorsys
from pathlib import Path
import sys
import tempfile

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_sss_passes import setup, render, read_passes, close


def make_tree(name):
    tree = bpy.data.node_groups.new(name, 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()

    def emit(name, socket):
        output.path_items.new(name)
        tree.links.new(socket, item_input(output, len(output.path_items) - 1))

    return tree, output, emit


def run_collections(directory, device):
    scene, mat, shader, shader_output, light, ground = setup(device)
    sphere = next(obj for obj in scene.objects if obj.type == 'MESH' and obj != ground)
    parent = bpy.data.collections.new('LPE Parent')
    child = bpy.data.collections.new('LPE Child')
    scene.collection.children.link(parent)
    parent.children.link(child)
    parent.objects.link(light)
    child.objects.link(light)  # Duplicate membership must not duplicate light energy.
    child.objects.link(sphere)
    parent.objects.link(ground)
    tree, output, emit = make_tree('Collection Selection')
    collection = tree.nodes.new('LPENodeCollection')
    collection.inputs[0].default_value = parent
    lights = tree.nodes.new('LPENodeLight')
    reroute = tree.nodes.new('NodeReroute')
    tree.links.new(collection.outputs['Lights'], reroute.inputs[0])
    tree.links.new(reroute.outputs[0], item_input(lights))
    objects = tree.nodes.new('LPENodeObject')
    tree.links.new(collection.outputs['Objects'], item_input(objects))
    explicit_light = tree.nodes.new('LPENodeLight')
    item_input(explicit_light).default_value = light
    explicit_objects = tree.nodes.new('LPENodeObject')
    item_input(explicit_objects).default_value = sphere
    explicit_objects.path_items.new('Ground')
    item_input(explicit_objects, 1).default_value = ground
    emit('CollectionLight', lights.outputs['Total Light'])
    emit('ExplicitLight', explicit_light.outputs['Total Light'])
    emit('CollectionObjects', objects.outputs['Total Light'])
    emit('ExplicitObjects', explicit_objects.outputs['Total Light'])
    passes = render(directory, 'collection_selection')
    close(passes['LPE_CollectionLight'], passes['LPE_ExplicitLight'], 'Recursive light set')
    close(passes['LPE_CollectionObjects'], passes['LPE_ExplicitObjects'], 'Recursive object set')
    assert passes['LPE_CollectionLight'].max() > 0.01
    child.objects.unlink(sphere)
    item_input(explicit_objects).default_value = None
    passes = render(directory, 'collection_updated')
    close(passes['LPE_CollectionObjects'], passes['LPE_ExplicitObjects'], 'Collection edits resync')
    print('LPE collections passed:', device, flush=True)


def run_union(directory, device):
    scene, mat, shader, shader_output, light, ground = setup(device)
    sphere = next(obj for obj in scene.objects if obj.type == 'MESH' and obj != ground)
    glossy = mat.node_tree.nodes.new('ShaderNodeBsdfAnisotropic')
    glossy.inputs['Roughness'].default_value = 0.25
    mat.node_tree.links.new(glossy.outputs[0], shader_output.inputs['Surface'])
    tree, output, emit = make_tree('Path Union')
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = light
    a, b = tree.nodes.new('LPENodeObject'), tree.nodes.new('LPENodeObject')
    item_input(a).default_value = sphere
    item_input(b).default_value = ground
    for node in (a, b):
        tree.links.new(source.outputs['Total Light'], node.inputs['Light Path'])
    merge = tree.nodes.new('LPENodeMerge')
    tree.links.new(a.outputs['Glossy'], merge.inputs[0])
    tree.links.new(b.outputs['Diffuse'], merge.inputs[0])
    emit('Union', merge.outputs[0])
    assert tree.state_count == 3
    emit('A', a.outputs['Glossy'])
    emit('B', b.outputs['Diffuse'])
    assert tree.state_count == 7
    passes = render(directory, 'union_disjoint')
    close(passes['LPE_Union'], passes['LPE_A'] + passes['LPE_B'], 'Disjoint path union')
    # Different selector nodes overlap on the same object and same event.
    item_input(b).default_value = sphere
    for link in list(tree.links):
        if link.from_node == b:
            target = link.to_socket
            tree.links.remove(link)
            tree.links.new(b.outputs['Glossy'], target)
    passes = render(directory, 'union_overlap')
    close(passes['LPE_Union'], passes['LPE_A'], 'Union must not double count overlap')
    close(passes['LPE_A'], passes['LPE_B'], 'Both selectors cover the same paths')
    print('LPE path union passed:', device, flush=True)


def run_light_instances(directory, device):
    scene, mat, shader, shader_output, light, ground = setup(device)
    asset = bpy.data.collections.new('Light Asset')
    asset.objects.link(light)
    for owner in list(light.users_collection):
        if owner != asset:
            owner.objects.unlink(light)
    roots = []
    layer = bpy.context.view_layer
    for name, x in (('Left', 0), ('Right', 2)):
        layer.lightgroups.add(name=name)
        root = bpy.data.objects.new(name + ' Rig', None)
        root.instance_type = 'COLLECTION'
        root.instance_collection = asset
        root.location.x = x
        root.lightgroup = name
        scene.collection.objects.link(root)
        roots.append(root)
    selection = bpy.data.collections.new('Selected Rig')
    selection.objects.link(roots[0])
    tree, output, emit = make_tree('Instanced Collection Lights')
    collection = tree.nodes.new('LPENodeCollection')
    collection.inputs[0].default_value = selection
    source = tree.nodes.new('LPENodeLight')
    tree.links.new(collection.outputs['Lights'], item_input(source))
    emit('Selected', source.outputs['Total Light'])
    manager = tree.nodes.new('LPENodeSceneEdit')
    tree.links.new(source.outputs['Total Light'], item_input(manager))
    emit('Edited', manager.outputs[0])
    passes = render(directory, 'instanced_collection_light')
    close(passes['LPE_Selected'], passes['Combined_Left'], 'Select one rig without including its shared-source sibling')
    close(passes['LPE_Edited'], passes['Combined_Left'], 'Instance-aware edit buckets')
    assert passes['Combined_Left'].max() > 0.01
    assert passes['Combined_Right'].max() > 0.01
    operation = tree.nodes.new('LPENodeLightOffset')
    operation.value = 1.1
    tree.links.new(source.outputs[0], operation.inputs[0])
    tree.links.new(operation.outputs[0], item_input(manager))
    try:
        bpy.ops.node.lpe_apply(tree_uid=tree.session_uid, node_identifier=output.node_identifier,
                              item_identifier='Item_%d' % output.path_items[1].identifier, output_scope=True)
    except RuntimeError as error:
        assert 'some light instances' in str(error), error
    else:
        raise AssertionError('Applying one shared-source instance must not affect another rig silently')
    assert light.data.energy == 500
    print('Instanced collection lights passed:', device, flush=True)


def run_volume(directory, device):
    scene, mat, shader, shader_output, light, ground = setup(device)
    for obj in list(scene.objects):
        if obj.type == 'MESH':
            bpy.data.objects.remove(obj, do_unlink=True)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
    bpy.ops.mesh.primitive_cube_add(size=3)
    cube = bpy.context.object
    volume = bpy.data.materials.new('Single Medium')
    volume.use_nodes = True
    volume.node_tree.nodes.clear()
    out = volume.node_tree.nodes.new('ShaderNodeOutputMaterial')
    scatter = volume.node_tree.nodes.new('ShaderNodeVolumeScatter')
    scatter.inputs['Density'].default_value = 0.3
    volume.node_tree.links.new(scatter.outputs[0], out.inputs['Volume'])
    cube.data.materials.append(volume)
    tree, output, emit = make_tree('Single Volume Identity')
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = light
    obj = tree.nodes.new('LPENodeObject')
    item_input(obj).default_value = cube
    material = tree.nodes.new('LPENodeMaterial')
    item_input(material).default_value = volume
    emit('Source', source.outputs['Volume'])
    emit('Object', obj.outputs['Volume'])
    emit('Material', material.outputs['Volume'])
    passes = render(directory, 'single_volume_identity')
    expected = passes['Volume Direct'] + passes['Volume Indirect']
    assert expected.max() > 0.01
    for name in ('Source', 'Object', 'Material'):
        close(passes['LPE_' + name], expected, 'Single medium identity: ' + name)
    print('LPE single volume passed:', device, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', default='CPU', choices=['CPU', 'CUDA', 'OPTIX'])
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    with tempfile.TemporaryDirectory() as path:
        directory = Path(path)
        run_collections(directory, args.device)
        run_union(directory, args.device)
        run_light_instances(directory, args.device)
        run_volume(directory, args.device)
