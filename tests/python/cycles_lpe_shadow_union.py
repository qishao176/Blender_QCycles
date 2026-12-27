# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Caster union, serial caster selections and duplicate/overlap shadow coverage."""
import argparse
from pathlib import Path
import sys
import tempfile

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_sss_passes import render, close

parser = argparse.ArgumentParser()
parser.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CPU')
parser.add_argument('--world', action='store_true')
parser.add_argument('--sky', action='store_true', help='Use a spatially varying World shader')
parser.add_argument('--transparent', action='store_true', help='Use two closed, tinted transparent casters')
parser.add_argument('--check-disabled', action='store_true',
                    help='Check neutral shadows when explicit World sampling is disabled')
args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.cycles.samples = 32
scene.cycles.use_denoising = False
scene.cycles.use_adaptive_sampling = False
scene.cycles.seed = 23
scene.render.resolution_x = scene.render.resolution_y = 64
scene.render.resolution_percentage = 100
scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
scene.render.image_settings.color_depth = '32'
scene.render.use_compositing = False
if args.device != 'CPU':
    prefs = bpy.context.preferences.addons['cycles'].preferences
    prefs.compute_device_type = args.device
    prefs.get_device_list(args.device)
    for device in prefs.devices:
        device.use = device.type == args.device
    scene.cycles.device = 'GPU'
material = bpy.data.materials.new('Opaque diffuse')
material.use_nodes = True
material.node_tree.nodes.clear()
diffuse = material.node_tree.nodes.new('ShaderNodeBsdfDiffuse')
output = material.node_tree.nodes.new('ShaderNodeOutputMaterial')
material.node_tree.links.new(diffuse.outputs[0], output.inputs[0])
bpy.ops.mesh.primitive_plane_add(size=20)
receiver = bpy.context.object
receiver_material = material.copy()
receiver.data.materials.append(receiver_material)
if args.transparent:
    material.name = 'Colored transparent shell'
    transparent = material.node_tree.nodes.new('ShaderNodeBsdfTransparent')
    transparent.inputs['Color'].default_value = (0.2, 0.5, 0.8, 1)
    material.node_tree.links.new(transparent.outputs[0], output.inputs['Surface'])
casters = []
for x in (-0.7, 0.7):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8, radius=0.8, location=(x, 0, 0.9))
    bpy.context.object.data.materials.append(material)
    casters.append(bpy.context.object)
bpy.ops.object.light_add(type='AREA', location=(0, -3, 6))
light = bpy.context.object
light.rotation_euler = (Vector((0, 0, 0)) - light.location).to_track_quat('-Z', 'Y').to_euler()
light.data.energy, light.data.shape, light.data.size = 1000, 'DISK', 2
bpy.ops.object.camera_add(location=(6, -8, 7))
camera = bpy.context.object
camera.rotation_euler = (Vector((0, 0, 0)) - camera.location).to_track_quat('-Z', 'Y').to_euler()
camera.data.type, camera.data.ortho_scale = 'ORTHO', 7
scene.camera = camera
tree = bpy.data.node_groups.new('Shadow union regression', 'LPENodeTree')
bpy.context.view_layer.lpe_node_tree = tree
source = tree.nodes.new('LPENodeLight')
item_input(source).default_value = light
if args.world:
    tree.nodes.remove(source)
    source = tree.nodes.new('LPENodeWorld')
    light.data.energy = 0
    scene.world = bpy.data.worlds.new('Unused black world')
    scene.world.use_nodes = True
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
    world = bpy.data.worlds.new('Constant world override')
    world.use_nodes = True
    world.node_tree.nodes['Background'].inputs['Color'].default_value = (0.7, 0.4, 0.2, 1)
    world.cycles.sampling_method = 'AUTOMATIC'
    if args.sky:
        sky = world.node_tree.nodes.new('ShaderNodeTexSky')
        world.node_tree.links.new(sky.outputs[0], world.node_tree.nodes['Background'].inputs['Color'])
    bpy.context.view_layer.world_override = world
output = tree.nodes.new('LPENodeOutput')
output.path_items.clear()


def select(objects, upstream):
    node = tree.nodes.new('LPENodeObject')
    for index, ob in enumerate(objects):
        if index:
            node.path_items.new(ob.name)
        item_input(node, index).default_value = ob
    tree.links.new(upstream, node.inputs['Light Path'])
    return node


single = select(casters, source.outputs[0])
a, b = [select([ob], source.outputs[0]) for ob in casters]
merge = tree.nodes.new('LPENodeMerge')
tree.links.new(a.outputs['Shadow'], merge.inputs[0])
tree.links.new(b.outputs['Shadow'], merge.inputs[0])
serial = select([casters[1]], a.outputs['Shadow'])
duplicate = tree.nodes.new('LPENodeMerge')
tree.links.new(merge.outputs[0], duplicate.inputs[0])
tree.links.new(a.outputs['Shadow'], duplicate.inputs[0])
# A distinct node selecting the same object also must not duplicate coverage.
overlap = select([casters[0]], source.outputs[0])
tree.links.new(overlap.outputs['Shadow'], duplicate.inputs[0])
for index, (name, socket) in enumerate((('Selected', single.outputs['Shadow']),
                                      ('Merged', merge.outputs[0]),
                                      ('Serial', serial.outputs['Shadow']),
                                      ('Duplicate', duplicate.outputs[0]))):
    node = select([receiver], socket)
    output.path_items.new(name)
    tree.links.new(node.outputs['Total Light'], item_input(output, index))
material_caster = tree.nodes.new('LPENodeMaterial')
item_input(material_caster).default_value = material
tree.links.new(source.outputs[0], material_caster.inputs['Light Path'])
for name, caster_socket, material_receiver in (
        ('MaterialCasters', material_caster.outputs['Shadow'], False),
        ('MaterialReceiver', single.outputs['Shadow'], True),
        ('MaterialBoth', material_caster.outputs['Shadow'], True)):
    if material_receiver:
        node = tree.nodes.new('LPENodeMaterial')
        item_input(node).default_value = receiver_material
        tree.links.new(caster_socket, node.inputs['Light Path'])
    else:
        node = select([receiver], caster_socket)
    output.path_items.new(name)
    tree.links.new(node.outputs['Total Light'], item_input(output, len(output.path_items) - 1))
assert tree.state_error == '', tree.state_error
assert tree.state_count == 7, tree.state_count
with tempfile.TemporaryDirectory() as temporary:
    passes = render(Path(temporary), 'shadow_union')
    reference = passes['LPE_Selected']
    assert reference.min() < 0.95 and reference.max() > 0.99, (reference.min(), reference.max())
    if args.transparent:
        assert np.max(reference[:, :, 2] - reference[:, :, 0]) > 0.05
    for name in ('Merged', 'Serial', 'Duplicate', 'MaterialCasters', 'MaterialReceiver', 'MaterialBoth'):
        close(passes['LPE_' + name], reference, 'Shadow caster union ' + name)
    if args.world:
        # Scene.world and the view-layer override must resolve to the same source.
        scene.world = world
        bpy.context.view_layer.world_override = None
        direct_world = render(Path(temporary), 'scene_world')
        close(direct_world['LPE_Selected'], reference, 'Effective world selection')
        source.mute = True
        close(render(Path(temporary), 'muted_world')['LPE_Selected'], 1.0, 'Muted world')
        source.mute = False
        global_source = tree.nodes.new('LPENodeTotalLighting')
        for link in list(source.outputs['Total Light'].links):
            tree.links.new(global_source.outputs['Total Light'], link.to_socket)
        global_world = render(Path(temporary), 'global_world')
        close(global_world['LPE_Selected'], reference, 'Global lighting includes the effective world')
        global_source.mute = True
        close(render(Path(temporary), 'muted_global')['LPE_Selected'], 1.0, 'Muted global source')
        for link in list(global_source.outputs['Total Light'].links):
            tree.links.new(source.outputs['Total Light'], link.to_socket)
    if args.world and args.check_disabled:
        world.cycles.sampling_method = 'NONE'
        disabled = render(Path(temporary), 'world_sampling_disabled')
        close(disabled['LPE_Selected'], 1.0, 'World without explicit samples')
        assert disabled['Combined'].max() > 0.01
print('PASS: merged, serial and overlapping casters match one selection, one state per output', args.device)
