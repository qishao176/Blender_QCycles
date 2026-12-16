# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Nested occurrence selectors, GN collection host, curves and emissive sources."""
import argparse
from pathlib import Path
import sys
import tempfile

import bpy
from mathutils import Vector
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_sss_passes import render, close


def settings(device):
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.samples = 64
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    scene.cycles.seed = 19
    scene.cycles.device = 'CPU' if device == 'CPU' else 'GPU'
    scene.render.resolution_x = scene.render.resolution_y = 64
    scene.render.resolution_percentage = 100
    scene.render.use_compositing = False
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    scene.world = None
    if device != 'CPU':
        prefs = bpy.context.preferences.addons['cycles'].preferences
        prefs.compute_device_type = device
        prefs.get_device_list(device)
        for entry in prefs.devices:
            entry.use = entry.type == device
        scene.cycles.device = 'GPU'
    if scene.camera is None:
        bpy.ops.object.camera_add()
        scene.camera = bpy.context.object
    scene.camera.location = (7, -10, 8)
    scene.camera.rotation_euler = (-scene.camera.location).to_track_quat('-Z', 'Y').to_euler()
    scene.camera.data.type = 'ORTHO'
    scene.camera.data.ortho_scale = 10
    return scene


def area_light():
    bpy.ops.object.light_add(type='AREA', location=(1, -4, 7))
    light = bpy.context.object
    light.data.energy = 1500
    light.data.size = 4
    light.rotation_euler = (-light.location).to_track_quat('-Z', 'Y').to_euler()


def graph():
    tree = bpy.data.node_groups.new('Instance/emission test', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    return tree, output


def selection(tree, data):
    node = tree.nodes.new('LPENodeMaterial' if isinstance(data, bpy.types.Material) else 'LPENodeObject')
    item_input(node).default_value = data
    return node


def emit_output(tree, output, name, socket):
    if any(link.to_node == output for link in tree.links):
        output.path_items.new(name)
    index = len(output.path_items) - 1
    output.path_items[index].name = name
    tree.links.new(socket, item_input(output, index))


def check_fixture(directory, device):
    fixture = Path(__file__).resolve().parents[2] / 'doc/debug/Untitled.blend'
    bpy.ops.wm.open_mainfile(filepath=str(fixture), use_scripts=False)
    scene = settings(device)
    scene.cycles.max_bounces = 1
    area_light()
    tree, output = graph()
    for name in ('Plane', 'Cube'):
        node = selection(tree, bpy.data.objects[name])
        emit_output(tree, output, name, node.outputs['Total Light'])
    passes = render(directory, 'gn_fixture')
    print('FIXTURE PASSES', sorted(passes), flush=True)
    assert passes['LPE_Plane'].max() > 0.01
    close(passes['LPE_Plane'], passes['LPE_Cube'], 'GN host selects generated collection instances')
    print('PASS: supplied geometry-node collection fixture', device, flush=True)


def check_nested(directory, device):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = settings(device)
    scene.cycles.max_bounces = 1
    area_light()
    bpy.ops.mesh.primitive_cube_add(size=1.5)
    cube = bpy.context.object
    leaf = bpy.data.collections.new('Leaf')
    for collection in list(cube.users_collection):
        collection.objects.unlink(cube)
    leaf.objects.link(cube)
    selections = [('Source', cube)]
    for name, x in (('Left', -2), ('Right', 2)):
        middle = bpy.data.objects.new(name + ' middle', None)
        middle.instance_type, middle.instance_collection = 'COLLECTION', leaf
        branch = bpy.data.collections.new(name + ' branch')
        branch.objects.link(middle)
        root = bpy.data.objects.new(name + ' root', None)
        root.instance_type, root.instance_collection = 'COLLECTION', branch
        root.location.x = x
        scene.collection.objects.link(root)
        selections.extend(((name, root), (name + 'Middle', middle)))
    tree, output = graph()
    for name, ob in selections:
        node = selection(tree, ob)
        emit_output(tree, output, name, node.outputs['Total Light'])
    collection = tree.nodes.new('LPENodeCollection')
    collection.inputs['Collection'].default_value = scene.collection
    collection_target = tree.nodes.new('LPENodeObject')
    tree.links.new(collection.outputs['Objects'], item_input(collection_target))
    emit_output(tree, output, 'CollectionRoots', collection_target.outputs['Total Light'])
    passes = render(directory, 'nested')
    for side in ('Left', 'Right'):
        a = passes['LPE_' + side]
        assert a.max() > 0.01
        close(a, passes['LPE_' + side + 'Middle'], 'Intermediate occurrence ancestry ' + side)
    close(passes['LPE_Left'] + passes['LPE_Right'], passes['LPE_Source'], 'Sibling occurrences remain separate')
    close(passes['LPE_CollectionRoots'], passes['LPE_Source'], 'Collection selects nested empty roots')
    print('PASS: nested collection ancestry and sibling isolation', device, flush=True)


def check_geometry_hosts(directory, device):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = settings(device)
    scene.cycles.max_bounces = 1
    area_light()
    bpy.ops.mesh.primitive_cube_add(size=1.5)
    cube = bpy.context.object
    leaf = bpy.data.collections.new('GN leaf')
    for collection in list(cube.users_collection):
        collection.objects.unlink(cube)
    leaf.objects.link(cube)
    selections = [('Source', cube)]
    for kind, x in (('Mesh', -2), ('PointCloud', 2)):
        middle = bpy.data.objects.new(kind + ' nested empty', None)
        middle.instance_type, middle.instance_collection = 'COLLECTION', leaf
        branch = bpy.data.collections.new(kind + ' nested collection')
        branch.objects.link(middle)
        data = bpy.data.meshes.new(kind) if kind == 'Mesh' else bpy.data.pointclouds.new(kind)
        host = bpy.data.objects.new(kind, data)
        scene.collection.objects.link(host)
        host.location.x = x
        group = bpy.data.node_groups.new(kind + ' collection instances', 'GeometryNodeTree')
        group.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
        info = group.nodes.new('GeometryNodeCollectionInfo')
        info.inputs['Collection'].default_value = branch
        output = group.nodes.new('NodeGroupOutput')
        group.links.new(info.outputs['Instances'], output.inputs['Geometry'])
        host.modifiers.new('Nested instances', 'NODES').node_group = group
        selections.extend(((kind, host), (kind + 'Middle', middle)))
    tree, output = graph()
    for name, ob in selections:
        node = selection(tree, ob)
        emit_output(tree, output, name, node.outputs['Total Light'])
    passes = render(directory, 'geometry_hosts')
    for kind in ('Mesh', 'PointCloud'):
        assert passes['LPE_' + kind].max() > 0.01
        close(passes['LPE_' + kind], passes['LPE_' + kind + 'Middle'],
              'GN host and nested empty select the same occurrence: ' + kind)
    close(passes['LPE_Mesh'] + passes['LPE_PointCloud'], passes['LPE_Source'],
          'GN hosts do not leak across identical leaf sources')
    print('PASS: mesh and point-cloud GN hosts with nested collection instances', device, flush=True)

    collection = tree.nodes.new('LPENodeCollection')
    collection.inputs['Collection'].default_value = scene.collection
    collection_target = tree.nodes.new('LPENodeObject')
    tree.links.new(collection.outputs['Objects'], item_input(collection_target))
    emit_output(tree, output, 'CollectionHosts', collection_target.outputs['Total Light'])
    passes = render(directory, 'collection_hosts')
    close(passes['LPE_CollectionHosts'], passes['LPE_Source'],
          'Collection Objects uses the same accepted hosts and descendant selection as Object')
    print('PASS: Collection Objects matches direct mesh/point-cloud host selection', device, flush=True)


def emission_material(name, color):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    material.node_tree.nodes.clear()
    emit = material.node_tree.nodes.new('ShaderNodeEmission')
    emit.inputs['Color'].default_value = (*color, 1)
    emit.inputs['Strength'].default_value = 4
    output = material.node_tree.nodes.new('ShaderNodeOutputMaterial')
    material.node_tree.links.new(emit.outputs[0], output.inputs[0])
    return material


def check_emission(directory, device):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    settings(device)
    bpy.ops.mesh.primitive_plane_add(size=12)
    receiver = bpy.context.object
    red, blue = emission_material('Red', (1, 0, 0)), emission_material('Blue', (0, 0, 1))
    mesh = bpy.data.meshes.new('Two material emitter')
    mesh.from_pydata([(-2, -1, 3), (0, -1, 3), (2, -1, 3), (-2, 1, 3), (0, 1, 3), (2, 1, 3)], [],
                     [(0, 1, 4, 3), (1, 2, 5, 4)])
    mesh.materials.append(red)
    mesh.materials.append(blue)
    mesh.polygons[1].material_index = 1
    emitter = bpy.data.objects.new('Emitter', mesh)
    source_collection = bpy.data.collections.new('Emitter and light instances')
    source_collection.objects.link(emitter)
    lamp = bpy.data.objects.new('Excluded green lamp', bpy.data.lights.new('Green lamp', 'POINT'))
    lamp.data.energy, lamp.data.color = 500, (0, 1, 0)
    lamp.location = (0, 0, 2)
    source_collection.objects.link(lamp)
    host = bpy.data.objects.new('Emission instance host', None)
    host.instance_type, host.instance_collection = 'COLLECTION', source_collection
    bpy.context.scene.collection.objects.link(host)
    tree, output = graph()
    sources = []
    for name, data in (('Object', emitter), ('Red', red), ('Blue', blue)):
        source = selection(tree, data)
        sources.append(source)
        emit_output(tree, output, name, source.outputs['Emission'])
        target = selection(tree, receiver)
        tree.links.new(source.outputs['Emission'], target.inputs['Light Path'])
        emit_output(tree, output, name + 'Diffuse', target.outputs['Diffuse'])
    union = tree.nodes.new('LPENodeMerge')
    for source in sources[:2]:
        tree.links.new(source.outputs['Emission'], union.inputs[0])
    emit_output(tree, output, 'EmissionUnion', union.outputs[0])
    instance_source = selection(tree, host)
    emit_output(tree, output, 'InstanceEmission', instance_source.outputs['Emission'])
    lamp_source = tree.nodes.new('LPENodeLight')
    item_input(lamp_source).default_value = lamp
    emit_output(tree, output, 'Lamp', lamp_source.outputs['Total Light'])
    world = bpy.data.worlds.new('World source')
    world.use_nodes = True
    bpy.context.scene.world = world
    world.node_tree.nodes['Background'].inputs['Color'].default_value = (.2, .3, .4, 1)
    world_source = tree.nodes.new('LPENodeWorld')
    emit_output(tree, output, 'World', world_source.outputs['Total Light'])
    counted = {}
    for name, count, upstream in (
            ('AllEmission', 1, None), ('NonEmission', 0, None), ('TwoEmissions', 2, None),
            ('RedEmission', 1, sources[1].outputs['Emission']),
            ('LampEmission', 1, lamp_source.outputs['Total Light'])):
        event = tree.nodes.new('LPENodeEvent')
        event.event, event.count = 'EMISSION', count
        if upstream:
            tree.links.new(upstream, event.inputs[0])
        counted[name] = event.outputs[0]
        emit_output(tree, output, name, event.outputs[0])
    merged = tree.nodes.new('LPENodeMerge')
    tree.links.new(counted['AllEmission'], merged.inputs[0])
    tree.links.new(counted['NonEmission'], merged.inputs[0])
    emit_output(tree, output, 'AllSources', merged.outputs[0])
    bpy.ops.mesh.primitive_cube_add(size=1.2, location=(2, 0, .6))
    cube = selection(tree, bpy.context.object)
    all_red = sources[1].outputs['Emission']
    tree.links.new(all_red, cube.inputs['Light Path'])
    cube_red = cube.outputs['Total Light']
    emit_output(tree, output, 'CubeRed', cube_red)

    def merge_pass(name, mode, *inputs):
        node = tree.nodes.new('LPENodeMerge')
        node.mode = mode
        for socket in inputs:
            tree.links.new(socket, node.inputs[0])
        emit_output(tree, output, name, node.outputs[0])
        return node.outputs[0]

    red_union = merge_pass('SubsetFirst', 'UNION', cube_red, all_red)
    merge_pass('SubsetLast', 'UNION', all_red, cube_red)
    red_sum = merge_pass('RedPlusSubset', 'ADD', all_red, cube_red)
    merge_pass('RedUnionPlusSubset', 'ADD', red_union, cube_red)
    merge_pass('UnionOfSum', 'UNION', red_sum, all_red)
    emit_event = tree.nodes.new('LPENodeEvent')
    emit_event.event, emit_event.count = 'EMISSION', 1
    tree.links.new(red_sum, emit_event.inputs[0])
    emit_output(tree, output, 'FilteredSum', emit_event.outputs[0])
    passes = render(directory, 'emission')
    assert passes['LPE_CubeRed'].max() > .001
    for name in ('SubsetFirst', 'SubsetLast', 'UnionOfSum'):
        close(passes['LPE_' + name], passes['LPE_Red'], 'Union preserves indirect emission: ' + name)
    for name in ('RedPlusSubset', 'RedUnionPlusSubset', 'FilteredSum'):
        close(passes['LPE_' + name], passes['LPE_Red'] + passes['LPE_CubeRed'], 'Additive overlap: ' + name)
    close(passes['LPE_AllEmission'], passes['LPE_Object'], 'All emitting geometry')
    assert passes['LPE_Lamp'].max() > .01 and passes['LPE_World'].max() > .01
    close(passes['LPE_NonEmission'], passes['LPE_Lamp'] + passes['LPE_World'], 'Analytic lamp and world')
    close(passes['LPE_TwoEmissions'], 0, 'A light contribution has one endpoint')
    close(passes['LPE_RedEmission'], passes['LPE_Red'], 'Retain the material source filter')
    close(passes['LPE_LampEmission'], 0, 'An analytic lamp has no material emission event')
    close(passes['LPE_AllSources'], passes['Combined'], 'Disjoint endpoint filters reconstruct all lighting')
    assert passes['Combined'][:, :, 1].max() > 0.01, 'Nested green lamp must actually illuminate the scene'
    close(passes['LPE_EmissionUnion'], passes['LPE_Object'], 'Overlapping object/material emitters are a union')
    close(passes['LPE_InstanceEmission'], passes['LPE_Object'], 'Object instance excludes nested light objects')
    for suffix in ('', 'Diffuse'):
        a, b, whole = [passes['LPE_' + name + suffix] for name in ('Red', 'Blue', 'Object')]
        assert a.max() > 0.01 and b.max() > 0.01
        close(a + b, whole, 'Per-face material emission partition ' + suffix)
        assert np.max(a[:, :, 2]) < 1e-5 and np.max(b[:, :, 0]) < 1e-5
    print('PASS: surface emission, material attribution and indirect receiver contribution', device, flush=True)


def check_curve(directory, device):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    settings(device)
    area_light()
    curve = bpy.data.curves.new('Extruded reflector', 'CURVE')
    curve.dimensions = '2D'
    curve.fill_mode = 'BOTH'
    curve.extrude = 0.1
    poly = curve.splines.new('POLY')
    poly.points.add(3)
    for point, co in zip(poly.points, ((-2, -2, 0, 1), (2, -2, 0, 1), (2, 2, 0, 1), (-2, 2, 0, 1))):
        point.co = co
    poly.use_cyclic_u = True
    ob = bpy.data.objects.new('Curve', curve)
    bpy.context.scene.collection.objects.link(ob)
    tree, output = graph()
    node = selection(tree, ob)
    emit_output(tree, output, 'Curve', node.outputs['Diffuse'])
    collection = tree.nodes.new('LPENodeCollection')
    collection.inputs['Collection'].default_value = bpy.context.scene.collection
    collection_target = tree.nodes.new('LPENodeObject')
    tree.links.new(collection.outputs['Objects'], item_input(collection_target))
    emit_output(tree, output, 'CollectionCurve', collection_target.outputs['Diffuse'])
    passes = render(directory, 'curve')
    assert passes['LPE_Curve'].max() > 0.01
    close(passes['LPE_CollectionCurve'], passes['LPE_Curve'], 'Collection accepts the same curve geometry')
    print('PASS: extruded curve reflector', device, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CPU')
    parser.add_argument('--fixture', action='store_true')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    with tempfile.TemporaryDirectory() as directory:
        directory = Path(directory)
        if args.fixture:
            check_fixture(directory, args.device)
        check_nested(directory, args.device)
        check_geometry_hosts(directory, args.device)
        check_emission(directory, args.device)
        check_curve(directory, args.device)
