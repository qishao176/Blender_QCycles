# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Actual Render Layers sockets before any render, and first-render Deep/flat outputs."""
from pathlib import Path
import sys
import tempfile
import unittest

import bpy
import numpy as np
import OpenImageIO as oiio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import setup

SUFFIXES = {lobe + component for lobe in ('Diff', 'Glos', 'Trans', 'SSS', 'Vol')
            for component in ('', '_Dir', '_Ind')}


def compositor(scene):
    scene.use_nodes = True
    tree = bpy.data.node_groups.new(scene.name + ' compositor', 'CompositorNodeTree')
    scene.compositing_node_group = tree
    node = tree.nodes.new('CompositorNodeRLayers')
    node.scene = scene
    return tree, node


def enable(layer):
    for group in layer.lightgroups:
        for lobe in ('diffuse', 'glossy', 'transmission', 'subsurface', 'volume'):
            setattr(group, 'use_pass_' + lobe + '_all', True)


def light(scene, name, group=''):
    ob = bpy.data.objects.new(name, bpy.data.lights.new(name, 'AREA'))
    scene.collection.objects.link(ob)
    ob.lightgroup = group
    return ob


def available(node):
    return {s.name for s in node.outputs if not s.is_unavailable}


class LightgroupPrerenderTests(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        self.scene = bpy.context.scene
        self.scene.render.engine = 'CYCLES'
        self.layer = bpy.context.view_layer
        self.tree, self.node = compositor(self.scene)

    def assert_group(self, node, name, present=True):
        expected = {'lg_' + name + '_' + suffix for suffix in SUFFIXES}
        if present:
            self.assertTrue(expected <= available(node), expected - available(node))
        else:
            self.assertFalse(expected & available(node))

    def test_assignment_updates_existing_node_without_render_or_manual_refresh(self):
        self.layer.lightgroups.add(name='Key')
        self.layer.lightgroups.add(name='Fill')
        enable(self.layer)
        self.assert_group(self.node, 'Key')
        ob = light(self.scene, 'Late light', 'Key')
        self.assert_group(self.node, 'Key')
        ob.lightgroup = 'Fill'
        self.assert_group(self.node, 'Key')
        self.assert_group(self.node, 'Fill')
        self.layer.lightgroups["Fill"].use_pass_subsurface_direct = False
        self.assertNotIn('lg_Fill_SSS_Dir', available(self.node))
        self.layer.lightgroups["Fill"].use_pass_subsurface_direct = True
        self.assert_group(self.node, 'Fill')

    def test_group_added_after_assignment_and_removed(self):
        light(self.scene, 'Early light', 'Key')
        group = self.layer.lightgroups.add(name='Key')
        self.assert_group(self.node, 'Key', False)
        enable(self.layer)
        self.assert_group(self.node, 'Key')
        self.layer.lightgroups.remove(group)
        self.assert_group(self.node, 'Key', False)

    def test_world_assignment_replacement_and_view_layer_override(self):
        for name in ('Sky', 'Override'):
            self.layer.lightgroups.add(name=name)
        enable(self.layer)
        sky = bpy.data.worlds.new('Sky')
        sky.lightgroup = 'Sky'
        self.scene.world = sky
        self.assert_group(self.node, 'Sky')
        other = bpy.data.worlds.new('Override')
        other.lightgroup = 'Override'
        self.layer.world_override = other
        self.assert_group(self.node, 'Sky')
        self.assert_group(self.node, 'Override')
        other.lightgroup = ''
        self.assert_group(self.node, 'Override')
        self.layer.world_override = None
        self.assert_group(self.node, 'Sky')

    def test_inactive_scene_options_and_shared_light(self):
        other = bpy.data.scenes.new('Other')
        other.render.engine = 'CYCLES'
        _, node = compositor(other)
        layer = other.view_layers[0]
        self.layer.lightgroups.add(name='Key')
        layer.lightgroups.add(name='Key')
        ob = light(self.scene, 'Shared light')
        other.collection.objects.link(ob)
        enable(self.layer)
        enable(layer)  # Context still points to the first scene.
        ob.lightgroup = 'Key'
        self.assert_group(self.node, 'Key')
        self.assert_group(node, 'Key')
        layer.lightgroups["Key"].use_pass_diffuse_direct = False
        self.assertNotIn('lg_Key_Diff_Dir', available(node))
        self.assertIn('lg_Key_Diff_Dir', available(self.node))

    def test_same_group_names_on_two_layers_have_independent_components(self):
        other = self.scene.view_layers.new("Second")
        other_node = self.tree.nodes.new("CompositorNodeRLayers")
        other_node.scene, other_node.layer = self.scene, other.name
        for layer in (self.layer, other):
            for name in ("Key", "Fill"):
                layer.lightgroups.add(name=name)
        self.layer.lightgroups["Key"].use_pass_diffuse_direct = True
        self.layer.lightgroups["Fill"].use_pass_subsurface_indirect = True
        other.lightgroups["Key"].use_pass_photon = True

        self.assertEqual({n for n in available(self.node) if n.startswith("lg_")},
                         {"lg_Key_Diff_Dir", "lg_Fill_SSS_Ind"})
        self.assertEqual({n for n in available(other_node) if n.startswith("lg_")},
                         {"lg_Key_Photon"})
        self.assertEqual(bpy.context.window.view_layer, self.layer)

    def test_collection_instance_inherits_group(self):
        self.layer.lightgroups.add(name='Key')
        enable(self.layer)
        collection = bpy.data.collections.new('Instance source')
        collection.objects.link(bpy.data.objects.new('Lamp', bpy.data.lights.new('Lamp', 'POINT')))
        ob = bpy.data.objects.new('Instance', None)
        ob.instance_type, ob.instance_collection = 'COLLECTION', collection
        self.scene.collection.objects.link(ob)
        ob.lightgroup = 'Key'
        self.assert_group(self.node, 'Key')

    def test_mesh_only_group_has_declared_subpasses(self):
        self.layer.lightgroups.add(name='Mesh')
        enable(self.layer)
        bpy.ops.mesh.primitive_cube_add()
        bpy.context.object.lightgroup = 'Mesh'
        self.assertIn('Combined_Mesh', available(self.node))
        self.assert_group(self.node, 'Mesh')

    def test_live_switches_and_rename_before_render(self):
        group = self.layer.lightgroups.add(name='Empty')
        for family, short in (('diffuse', 'Diff'), ('glossy', 'Glos'),
                              ('transmission', 'Trans'), ('subsurface', 'SSS'), ('volume', 'Vol')):
            all_key = 'use_pass_' + family + '_all'
            setattr(group, all_key, False)
            for component, suffix in (('combined', ''), ('direct', '_Dir'), ('indirect', '_Ind')):
                key = 'use_pass_' + family + '_' + component
                name = 'lg_Empty_' + short + suffix
                setattr(group, key, True)
                self.assertIn(name, available(self.node))
                setattr(group, key, False)
                self.assertNotIn(name, available(self.node))
            setattr(group, all_key, True)
            self.assertTrue({'lg_Empty_' + short + s for s in ('', '_Dir', '_Ind')} <= available(self.node))
        # Match the native pass contract: disabling a linked socket retains it
        # as unavailable, and reenabling restores the link.
        output = self.tree.nodes.new('CompositorNodeOutputFile')
        item = output.file_output_items.new('RGBA', 'lg_Empty_Diff_Dir')
        output['cycles_lightgroup_split_generated_items'] = [item.name]
        self.tree.links.new(self.node.outputs['lg_Empty_Diff_Dir'], output.inputs[item.name])
        group.use_pass_diffuse_direct = False
        self.assertNotIn('lg_Empty_Diff_Dir', available(self.node))
        self.assertEqual(len(output.inputs[item.name].links), 1)
        group.use_pass_diffuse_direct = True
        self.assertEqual(len(output.inputs[item.name].links), 1)
        group.name = 'Renamed'
        self.assert_group(self.node, 'Renamed')
        self.assert_group(self.node, 'Empty', False)
        self.assertIn('Combined_Renamed', available(self.node))
        self.assertNotIn('Combined_Empty', available(self.node))
        group.use_pass_diffuse_all = False
        self.assertNotIn('lg_Renamed_Diff', available(self.node))
        self.assertIn('lg_Renamed_SSS', available(self.node))

    def test_rename_updates_all_nodes_for_selected_layer(self):
        group = self.layer.lightgroups.add(name='Key')
        enable(self.layer)
        lamp = light(self.scene, 'Assigned light', 'Key')
        duplicate = self.tree.nodes.new('CompositorNodeRLayers')
        duplicate.scene = self.scene
        other = self.scene.view_layers.new('Other layer')
        other.lightgroups.add(name='Other')
        enable(other)
        other_node = self.tree.nodes.new('CompositorNodeRLayers')
        other_node.scene = self.scene
        other_node.layer = other.name
        group.name = 'Renamed'
        self.assertEqual(lamp.lightgroup, 'Renamed')
        for node in (self.node, duplicate):
            self.assert_group(node, 'Renamed')
            self.assert_group(node, 'Key', False)
        self.assert_group(other_node, 'Other')
        self.assert_group(other_node, 'Renamed', False)

    def test_first_render_can_use_prewired_subpass_with_deep_beauty(self):
        scene, _, _, _, key, _ = setup('CPU')
        layer = bpy.context.view_layer
        scene.render.use_compositing = True
        scene.render.image_settings.media_type = 'IMAGE'
        scene.render.image_settings.file_format = 'DEEP_EXR'
        tree, node = compositor(scene)
        layer.lightgroups.add(name='Key')
        enable(layer)
        key.lightgroup = 'Key'
        self.assert_group(node, 'Key')
        output = tree.nodes.new('CompositorNodeOutputFile')
        output.format.media_type = 'MULTI_LAYER_IMAGE'
        output.format.file_format = 'OPEN_EXR_MULTILAYER'
        output.format.color_depth = '32'
        item = output.file_output_items.new('RGBA', 'lg_Key_SSS_Dir')
        tree.links.new(node.outputs['lg_Key_SSS_Dir'], output.inputs[item.name])
        tree.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
        group_output = tree.nodes.new('NodeGroupOutput')
        tree.links.new(node.outputs['Image'], group_output.inputs[0])
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output.directory = str(root / 'groups')
            scene.render.filepath = str(root / 'beauty.exr')
            bpy.ops.render.render(write_still=True)
            deep = oiio.ImageInput.open(scene.render.filepath)
            self.assertIsNotNone(deep)
            self.assertTrue(deep.spec().deep)
            deep.close()
            files = list((root / 'groups').rglob('*.exr'))
            self.assertEqual(len(files), 1)
            image = oiio.ImageInput.open(str(files[0]))
            self.assertFalse(image.spec().deep)
            self.assertTrue(any('lg_Key_SSS_Dir' in name for name in image.spec().channelnames))
            pixels = np.asarray(image.read_image(format=oiio.FLOAT))
            self.assertGreater(float(pixels[:, :, :3].max()), 0.001)
            image.close()
            self.assertEqual(len(output.inputs[item.name].links), 1)


if __name__ == '__main__':
    unittest.main(argv=[__file__])
