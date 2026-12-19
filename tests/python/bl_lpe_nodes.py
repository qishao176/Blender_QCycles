# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Native LPE authoring tests. Requires a Blender built with LPENodeTree."""

from pathlib import Path
import tempfile
import unittest
import runpy

import bpy


ITEM_NODES = ('Light', 'Object', 'Material', 'Output', 'SceneEdit')
ALL_NODES = ITEM_NODES + ('TotalLighting', 'World', 'ShadowCatcher', 'Event', 'Mask', 'Collection',
                         'Merge', 'Viewer', 'LightOverride', 'LightOffset', 'LightHSL', 'LightBrightnessContrast')
CHANNELS = ('Total Light', 'Diffuse', 'SSS', 'Glossy', 'Transmission', 'Transparent', 'Volume')


def item_inputs(node):
    return [socket for socket in node.inputs if socket.identifier.startswith('Item_')]


class LPENodeTests(unittest.TestCase):
    def setUp(self):
        self.tree = bpy.data.node_groups.new('LPE Test', 'LPENodeTree')
        self.ids = []

    def tearDown(self):
        bpy.data.node_groups.remove(self.tree)
        for collection, data in reversed(self.ids):
            collection.remove(data)

    def node(self, suffix):
        node = self.tree.nodes.new('LPENode' + suffix)
        if suffix == 'Output':
            node.path_items.new('Path')
        return node

    def test_output_starts_empty_and_event_has_two_filter_families(self):
        output = self.tree.nodes.new('LPENodeOutput')
        self.assertEqual(len(output.path_items), 0)
        self.assertEqual(item_inputs(output), [])
        self.assertEqual(len(output.inputs), 1)
        event = self.tree.nodes.new('LPENodeEvent')
        self.assertEqual((event.mode, event.count_mode), ('PATH_COUNT', 'EXACT'))
        self.assertEqual(event.bl_rna.properties['mode'].enum_items.keys(), ['PATH_COUNT', 'PATH_SEGMENT'])
        self.assertEqual(event.bl_rna.properties['count_mode'].enum_items.keys(), ['EXACT', 'AT_LEAST_ONCE'])
        self.assertEqual(output.inputs[0].bl_idname, 'NodeSocketVirtual')
        self.tree.links.new(event.outputs[0], output.inputs[0], handle_dynamic_sockets=True)
        self.assertEqual(len(output.path_items), 1)
        self.assertTrue(item_inputs(output)[0].is_linked)
        self.assertEqual(output.inputs[-1].bl_idname, 'NodeSocketVirtual')

    def test_light_edit_parameters_support_animation(self):
        scene = bpy.context.scene
        layer = bpy.context.view_layer
        previous_tree, previous_frame = layer.lpe_node_tree, scene.frame_current
        layer.lpe_node_tree = self.tree
        cases = {
            'LightOverride': {'color': ((1, 0, 0), (0, 0, 1)), 'power': (200, 800),
                              'exposure': (-1, 2), 'temperature': (2000, 8000),
                              'use_temperature': (False, True)},
            'LightOffset': {'hue': (0.2, 0.8), 'saturation': (0.5, 1.5),
                            'value': (0.25, 1.5), 'factor': (0, 1)},
            'LightHSL': {'hue': (0.2, 0.8), 'saturation': (0.5, 1.5),
                         'lightness': (0.25, 1.5), 'factor': (0, 1)},
            'LightBrightnessContrast': {'brightness': (-0.2, 0.2),
                                         'contrast': (-0.5, 0.5), 'factor': (0, 1)},
        }
        try:
            for kind, properties in cases.items():
                node = self.node(kind)
                node.name = kind
                for prop, values in properties.items():
                    self.assertTrue(node.bl_rna.properties[prop].is_animatable)
                    for frame, value in zip((1, 3), values):
                        setattr(node, prop, value)
                        self.assertTrue(node.keyframe_insert(prop, frame=frame))
            driven = self.node('LightOffset')
            driven.name = 'Driven'
            driven.driver_add('value').driver.expression = 'frame / 10.0'
            for index, frame in enumerate((1, 3)):
                scene.frame_set(frame)
                evaluated = self.tree.evaluated_get(bpy.context.evaluated_depsgraph_get())
                for kind, properties in cases.items():
                    for prop, values in properties.items():
                        actual = getattr(evaluated.nodes[kind], prop)
                        expected = values[index]
                        if isinstance(expected, tuple):
                            for a, b in zip(actual, expected):
                                self.assertAlmostEqual(a, b)
                        else:
                            self.assertAlmostEqual(actual, expected)
                self.assertAlmostEqual(evaluated.nodes['Driven'].value, frame / 10, places=6)
        finally:
            layer.lpe_node_tree = previous_tree
            scene.frame_set(previous_frame)

    def test_native_shadow_catcher_outputs(self):
        shadow = self.node('ShadowCatcher')
        self.assertEqual(len(shadow.inputs), 0)
        self.assertEqual(shadow.outputs['Shadow'].type, 'RGBA')
        self.assertEqual(shadow.outputs['Shadow Mask'].type, 'VALUE')
        output = self.node('Output')
        self.tree.links.new(shadow.outputs['Shadow Mask'], item_inputs(output)[0])
        self.assertEqual(item_inputs(output)[0].type, 'VALUE')
        self.assertEqual(self.tree.state_error, '')
        self.assertEqual(self.tree.state_count, 0)

    def test_event_endpoint_filters_have_independent_terminals(self):
        output = self.node('Output')
        merge = self.node('Merge')
        self.tree.links.new(merge.outputs[0], item_inputs(output)[0])
        for count in (0, 1):
            node = self.node('Event')
            self.assertIn('CAUSTICS', node.bl_rna.properties['event'].enum_items.keys())
            node.event, node.count = 'EMISSION', count
            self.tree.links.new(node.outputs[0], merge.inputs[0])
        self.assertEqual(self.tree.state_error, '')
        self.assertEqual(self.tree.state_count, 2)

    def test_viewer_is_an_independent_ipr_root(self):
        world = self.node('World')
        output = self.node('Output')
        self.tree.links.new(world.outputs['Total Light'], item_inputs(output)[0])
        output.output_mode = 'RENDER_ONLY'
        self.assertEqual(self.tree.state_count, 1)
        self.assertEqual(self.tree.state_count_viewport, 0)
        viewer = self.node('Viewer')
        self.tree.links.new(world.outputs['Total Light'], viewer.inputs[0])
        self.assertEqual(self.tree.state_count_viewport, 1)
        viewer.mute = True
        self.assertEqual(self.tree.state_count_viewport, 0)
        output.output_mode = 'ALWAYS'
        self.assertEqual(self.tree.state_count_viewport, 1)
        output.output_mode = 'RENDER_ONLY'
        self.assertEqual(self.tree.state_count_viewport, 0)


    def test_output_defaults_to_render_only(self):
        output = self.node('Output')
        self.assertEqual(output.output_mode, 'RENDER_ONLY')
        self.assertEqual(output.bl_rna.properties['output_mode'].default, 'RENDER_ONLY')
        view = bpy.context.preferences.view
        language, translated = view.language, view.use_translate_interface
        try:
            view.language, view.use_translate_interface = 'zh_HANS', True
            self.assertEqual(bpy.app.translations.pgettext_iface('Render Only'), '仅渲染')
            self.assertEqual(bpy.app.translations.pgettext_iface('Render Only', 'NodeTree'), '仅渲染')
            self.assertEqual(bpy.app.translations.pgettext_iface('Total Lighting', 'NodeTree'), '总光照')
        finally:
            view.language, view.use_translate_interface = language, translated
        world = self.node('World')
        self.tree.links.new(world.outputs['Total Light'], item_inputs(output)[0])
        self.assertEqual(self.tree.state_count, 1)
        self.assertEqual(self.tree.state_count_viewport, 0)

    def test_compiled_edit_buckets_are_shared_and_count_all_lights(self):
        data = bpy.data.lights.new('Budget Light', 'POINT')
        self.ids.append((bpy.data.lights, data))
        source = self.node('Light')
        lights = []
        for i in range(3):
            obj = bpy.data.objects.new('Budget Light %d' % i, data)
            self.ids.append((bpy.data.objects, obj))
            lights.append(obj)
            if i: source.path_items.new('Light')
            item_inputs(source)[i].default_value = obj
        output = self.node('Output')
        manager = self.node('SceneEdit')
        # A typed source needs a scattering prefix and a terminal per light.
        self.tree.links.new(source.outputs['Diffuse'], item_inputs(manager)[0])
        self.tree.links.new(manager.outputs[0], item_inputs(output)[0])
        # Three typed buckets plus three full-light buckets for the scene delta.
        self.assertEqual(self.tree.state_count, 9)
        self.assertEqual(self.tree.state_count_viewport, 9)
        output.path_items.new('Alias')
        self.tree.links.new(manager.outputs[0], item_inputs(output)[1])
        self.assertEqual(self.tree.state_count, 9)
        viewer = self.node('Viewer')
        self.tree.links.new(manager.outputs[0], viewer.inputs[0])
        self.assertEqual(self.tree.state_count_viewport, 9)
        viewer.mute = True
        self.assertEqual(self.tree.state_count_viewport, 9)  # Scene Edit still affects lighting.
        item_inputs(source)[2].default_value = None
        self.assertEqual(self.tree.state_count, 6)
        self.assertEqual(self.tree.state_count_viewport, 6)
        source.mute = True
        self.assertEqual(self.tree.state_count, 0)
        self.assertEqual(self.tree.state_count_viewport, 0)
        collection = bpy.data.collections.new('Budget Collection')
        self.ids.append((bpy.data.collections, collection))
        selection = self.node('Collection')
        selection.inputs[0].default_value = collection
        for socket in item_inputs(source): socket.default_value = None
        self.tree.links.new(selection.outputs['Lights'], item_inputs(source)[0])
        source.mute = False
        self.assertEqual(self.tree.state_count, 0)
        # No redraw or depsgraph evaluation between these edits and the count.
        collection.objects.link(lights[0])
        self.assertEqual(self.tree.state_count, 3)
        collection.objects.link(lights[1])
        self.assertEqual(self.tree.state_count, 6)
        collection.objects.unlink(lights[0])
        self.assertEqual(self.tree.state_count, 3)


    def test_viewport_catalog_and_display_only_selection(self):
        import _cycles
        from cycles import viewport
        area = bpy.context.screen.areas[0]
        old_type = area.type
        layer = bpy.context.view_layer
        old_tree = layer.lpe_node_tree
        try:
            layer.lpe_node_tree = self.tree
            area.type = 'VIEW_3D'
            with bpy.context.temp_override(area=area):
                settings = area.spaces.active.shading.cycles
                world = self.node('World')
                output = self.node('Output')
                self.tree.links.new(world.outputs['Total Light'], item_inputs(output)[0])
                self.assertEqual(_cycles.lpe_viewport_outputs(self.tree.as_pointer()), [])
                output.output_mode = 'ALWAYS'
                name = 'LPE_' + item_inputs(output)[0].name
                self.assertEqual(_cycles.lpe_viewport_outputs(self.tree.as_pointer()), [name])
                viewport.display_items(settings, bpy.context)
                settings.display_pass = 'N:CAUSTICS'
                self.assertEqual(settings.render_pass, 'CAUSTICS')
                self.assertNotIn(name, [item[0] for item in viewport.display_items(settings, bpy.context)])
                settings.lpe_overlay = name
                self.assertEqual(settings.render_pass, 'CAUSTICS')  # No native pass change/reset.
                self.assertEqual(settings.lpe_overlay_output, name)
                viewer = self.node('Viewer')
                self.tree.links.new(world.outputs['Total Light'], viewer.inputs[0])
                viewport.sync_viewer(bpy.context)
                self.assertEqual(settings.lpe_overlay_output, 'LPE Viewer')
                viewer.mute = True
                viewport.sync_viewer(bpy.context)
                self.assertEqual(settings.lpe_overlay_output, name)
                output.output_mode = 'RENDER_ONLY'
                viewport.sync_viewer(bpy.context)
                self.assertEqual(_cycles.lpe_viewport_outputs(self.tree.as_pointer()), [])
                self.assertEqual(settings.lpe_overlay_output, '')
                self.assertEqual(settings.lpe_display_output, '')
                self.assertEqual(viewport.catalog(bpy.context), {name: False})
                items = viewport.display_items(settings, bpy.context)
                self.assertTrue(any(item[1] == 'LPE Channels — Uncached' for item in items))
                settings.display_pass = 'N:CAUSTICS'
                self.assertEqual(settings.lpe_display_output, '')
                self.assertEqual(settings.render_pass, 'CAUSTICS')
                self.assertEqual(self.tree.state_count_viewport, 0)
        finally:
            layer.lpe_node_tree = old_tree
            area.type = old_type

    def test_native_types_and_standard_sockets(self):
        self.assertEqual(self.tree.type, 'LPE')
        for name in ALL_NODES:
            node = self.node(name)
            self.assertIsInstance(node, bpy.types.NodeInternal)
            self.assertTrue(type(node).is_registered_node_type())
        for name, socket_type in (('Light', 'NodeSocketObject'), ('Object', 'NodeSocketObject'),
                                  ('Material', 'NodeSocketMaterial')):
            node = next(n for n in self.tree.nodes if n.bl_idname == 'LPENode' + name)
            self.assertEqual(len(item_inputs(node)), 1)
            self.assertEqual(item_inputs(node)[0].bl_idname, socket_type)
            self.assertEqual(tuple(s.name for s in node.outputs if s.type == 'RGBA'),
                             CHANNELS + (('Emission', 'Caustics', 'Shadow')
                                         if name in {'Object', 'Material'} else ('Photon',)))
            self.assertTrue(all(s.bl_idname == 'NodeSocketColor' for s in node.outputs if s.name != 'Mask'))
            if name in {'Object', 'Material'}:
                self.assertEqual(node.outputs['Mask'].bl_idname, 'NodeSocketFloat')
            self.assertEqual(node.inputs[-1].bl_idname, 'NodeSocketVirtual')
        world = next(n for n in self.tree.nodes if n.bl_idname == 'LPENodeWorld')
        global_source = next(n for n in self.tree.nodes if n.bl_idname == 'LPENodeTotalLighting')
        self.assertFalse(global_source.inputs)
        self.assertEqual(tuple(s.identifier for s in global_source.outputs),
                         CHANNELS + ('Emission', 'Caustics', 'Photon'))
        self.assertFalse(world.inputs)
        self.assertEqual(tuple(s.name for s in world.outputs), CHANNELS + ('Photon',))
        self.assertTrue(all(s.bl_idname == 'NodeSocketColor' for s in world.outputs))

    def test_caster_caustics_edge(self):
        light, caster, receiver, mirror, output = (
            self.node(name) for name in ('Light', 'Object', 'Object', 'Object', 'Output'))
        self.tree.links.new(light.outputs['Total Light'], caster.inputs['Light Path'])
        self.tree.links.new(caster.outputs['Caustics'], item_inputs(output)[0])
        self.assertEqual(self.tree.state_error, '')
        self.assertEqual(self.tree.state_count, 3)  # implicit receiver, caster, source
        self.tree.links.new(caster.outputs['Caustics'], receiver.inputs['Light Path'])
        self.tree.links.new(receiver.outputs['Total Light'], item_inputs(output)[0])
        self.assertEqual(self.tree.state_error, '')
        self.assertEqual(self.tree.state_count, 3)
        self.tree.links.new(receiver.outputs['Total Light'], mirror.inputs['Light Path'])
        self.tree.links.new(mirror.outputs['Glossy'], item_inputs(output)[0])
        self.assertEqual(self.tree.state_error, '')
        self.assertEqual(self.tree.state_count, 4)
        self.tree.links.new(receiver.outputs['Mask'], item_inputs(output)[0])
        self.assertIn('Caustics', self.tree.state_error)
        self.assertTrue(caster.bl_rna.properties['shadow_caustics'].is_hidden)

    def test_ordered_caustics_edges(self):
        light, a, b, receiver, output = (
            self.node(name) for name in ('Light', 'Object', 'Object', 'Object', 'Output'))
        self.tree.links.new(light.outputs['Total Light'], a.inputs['Light Path'])
        self.tree.links.new(a.outputs['Caustics'], b.inputs['Light Path'])
        self.tree.links.new(b.outputs['Caustics'], item_inputs(output)[0])
        self.assertEqual(self.tree.state_error, '')
        self.assertEqual(self.tree.state_count, 4)  # receiver, B+, A+, source
        self.tree.links.new(b.outputs['Caustics'], receiver.inputs['Light Path'])
        self.tree.links.new(receiver.outputs['Total Light'], item_inputs(output)[0])
        self.assertEqual(self.tree.state_error, '')
        self.assertEqual(self.tree.state_count, 4)
        self.tree.links.new(a.outputs['Total Light'], b.inputs['Light Path'])
        self.assertIn('Caustics', self.tree.state_error)

    def test_material_caustics_edges(self):
        light, material, obj, receiver, output = (
            self.node(name) for name in ('Light', 'Material', 'Object', 'Material', 'Output'))
        self.tree.links.new(light.outputs['Total Light'], material.inputs['Light Path'])
        self.tree.links.new(material.outputs['Caustics'], item_inputs(output)[0])
        self.assertEqual(self.tree.state_error, '')
        self.assertEqual(self.tree.state_count, 3)
        self.tree.links.new(material.outputs['Caustics'], obj.inputs['Light Path'])
        self.tree.links.new(obj.outputs['Caustics'], receiver.inputs['Light Path'])
        self.tree.links.new(receiver.outputs['Diffuse'], item_inputs(output)[0])
        self.assertEqual(self.tree.state_error, '')
        self.assertEqual(self.tree.state_count, 4)
        self.tree.links.new(receiver.outputs['Mask'], item_inputs(output)[0])
        self.assertIn('Caustics', self.tree.state_error)

    def test_other_trees_reject_lpe_nodes(self):
        other = bpy.data.node_groups.new('Other', 'GeometryNodeTree')
        try:
            for name in ALL_NODES:
                with self.assertRaises(RuntimeError):
                    other.nodes.new('LPENode' + name)
        finally:
            bpy.data.node_groups.remove(other)

    def test_invalid_shadow_viewer_status_and_recovery(self):
        light = self.node('Light')
        caster = self.node('Object')
        receiver = self.node('Object')
        viewer = self.node('Viewer')
        self.tree.links.new(light.outputs['Total Light'], caster.inputs['Light Path'])
        for _ in range(3):
            self.tree.links.new(caster.outputs['Shadow'], viewer.inputs[0])
            self.assertIn('Shadow requires', self.tree.state_error)
            self.assertEqual(self.tree.state_count, -1)
            self.assertEqual(self.tree.state_count_viewport, -1)
            self.tree.links.new(caster.outputs['Shadow'], receiver.inputs['Light Path'])
            self.tree.links.new(receiver.outputs['Total Light'], viewer.inputs[0])
            self.assertEqual(self.tree.state_error, '')
        self.tree.nodes.remove(receiver)
        self.tree.links.new(caster.outputs['Shadow'], viewer.inputs[0])
        self.assertIn('Shadow requires', self.tree.state_error)

    def test_collection_and_merge_sockets(self):
        collection = self.node('Collection')
        self.assertEqual(collection.inputs['Collection'].type, 'COLLECTION')
        self.assertEqual([socket.type for socket in collection.outputs], ['OBJECT', 'OBJECT'])
        merge = self.node('Merge')
        self.assertTrue(merge.inputs['Paths'].is_multi_input)
        self.assertEqual(merge.mode, 'UNION')
        self.assertEqual(merge.outputs[0].type, 'RGBA')
        self.assertEqual(self.node('LightHSL').lightness, 1)
        brightness = self.node('LightBrightnessContrast')
        self.assertEqual(brightness.brightness, 0)
        self.assertEqual(brightness.contrast, 0)

    def test_merge_state_sharing(self):
        source = self.node('Light')
        a, b = self.node('Object'), self.node('Object')
        merge = self.node('Merge')
        output = self.node('Output')
        for node in (a, b):
            self.tree.links.new(source.outputs['Total Light'], node.inputs['Light Path'])
        self.tree.links.new(a.outputs['Glossy'], merge.inputs[0])
        self.tree.links.new(b.outputs['Diffuse'], merge.inputs[0])
        self.tree.links.new(merge.outputs[0], item_inputs(output)[0])
        self.assertEqual(self.tree.state_count, 3)
        self.assertEqual(self.tree.state_error, '')
        merge.mute = True
        self.assertEqual(self.tree.state_count, 2)
        merge.mute = False
        self.assertEqual(self.tree.state_count, 3)
        other_source = self.node('Light')
        self.tree.links.new(other_source.outputs['Total Light'], b.inputs['Light Path'])
        self.assertEqual(self.tree.state_error, '')
        self.assertEqual(self.tree.state_count, 4)

    def test_light_operations_before_or_without_manager(self):
        source = self.node('Light')
        hsv = self.node('LightOffset')
        edit = self.node('SceneEdit')
        output = self.node('Output')
        self.tree.links.new(source.outputs[0], hsv.inputs[0])
        self.tree.links.new(hsv.outputs[0], item_inputs(output)[0])
        self.assertIn('Light Edit chain', self.tree.state_error)
        self.tree.links.new(hsv.outputs[0], item_inputs(edit)[0])
        self.tree.links.new(edit.outputs[0], item_inputs(output)[0])
        self.assertEqual(self.tree.state_error, '')

    def test_merge_bare_lights_shares_one_state(self):
        a, b = self.node('Light'), self.node('Light')
        merge = self.node('Merge')
        output = self.node('Output')
        for source in (a, b):
            self.tree.links.new(source.outputs['Total Light'], merge.inputs[0])
        self.tree.links.new(merge.outputs[0], item_inputs(output)[0])
        self.assertEqual(self.tree.state_error, '')
        self.assertEqual(self.tree.state_count, 1)

    def test_native_link_viewer_cycles_outputs(self):
        area = bpy.context.screen.areas[0]
        old_type = area.type
        try:
            area.type = 'NODE_EDITOR'
            area.spaces.active.tree_type = 'LPENodeTree'
            area.spaces.active.pin = True
            area.spaces.active.node_tree = self.tree
            light = self.node('Light')
            self.tree.nodes.active = light
            with bpy.context.temp_override(area=area):
                self.assertEqual(bpy.ops.node.link_viewer(), {'FINISHED'})
                viewer = next(n for n in self.tree.nodes if n.bl_idname == 'LPENodeViewer')
                self.assertEqual(viewer.inputs[0].links[0].from_socket, light.outputs[0])
                self.assertEqual(bpy.ops.node.link_viewer(), {'FINISHED'})
                self.assertEqual(viewer.inputs[0].links[0].from_socket, light.outputs[1])
                self.assertEqual(len([n for n in self.tree.nodes if n.bl_idname == 'LPENodeViewer']), 1)
        finally:
            area.type = old_type

    def test_update_lighting_checks_view_layer_tree(self):
        layer = bpy.context.view_layer
        previous = layer.lpe_node_tree
        node = self.node('SceneEdit')
        copied = self.tree.copy()
        try:
            layer.lpe_node_tree = self.tree
            with self.assertRaisesRegex(RuntimeError, 'Select the view layer'):
                bpy.ops.node.lpe_apply(node_identifier=node.node_identifier,
                                                tree_uid=copied.session_uid)
        finally:
            layer.lpe_node_tree = previous
            bpy.data.node_groups.remove(copied)

    def test_compositor_auto_default(self):
        scene = bpy.data.scenes.new('Compositor Default')
        try:
            self.assertTrue(scene.render.use_auto_compositing)
            scene.render.use_auto_compositing = False
            self.assertFalse(scene.render.use_auto_compositing)
        finally:
            bpy.data.scenes.remove(scene)

    def test_removed_post_result_interfaces(self):
        output = self.node('Output')
        self.assertEqual(len(output.path_items), 1)
        self.assertFalse(hasattr(output.path_items[0], 'operations'))
        self.assertFalse(hasattr(bpy.types, 'LPELightOperation'))
        self.assertFalse(hasattr(bpy.context.scene.render, 'lpe_edit_available'))
        self.assertFalse(self.node('Viewer').use_denoising)
        for kind in ('ShaderNodeMix', 'ShaderNodeMixRGB'):
            with self.assertRaises(RuntimeError):
                self.tree.nodes.new(kind)

    def test_viewer_activation(self):
        first = self.node('Viewer')
        self.assertTrue(first.active)
        second = self.node('Viewer')
        self.assertFalse(first.active)
        self.assertTrue(second.active)
        first.active = True
        self.assertTrue(first.active)
        self.assertFalse(second.active)
        source = self.node('Light')
        self.tree.links.new(source.outputs['Total Light'], first.inputs[0])
        self.assertEqual(self.tree.state_count, 1)

    def test_view_layer_binding_owns_tree(self):
        scene = bpy.data.scenes.new('LPE Scene')
        users = self.tree.users
        try:
            layer = scene.view_layers[0]
            second = scene.view_layers.new('Independent')
            layer.lpe_node_tree = self.tree
            self.assertEqual(layer.lpe_node_tree, self.tree)
            self.assertIsNone(second.lpe_node_tree)
            self.assertEqual(self.tree.users, users + 1)
            second.lpe_node_tree = self.tree
            self.assertEqual(self.tree.users, users + 2)
            scene.view_layers.remove(second)
            self.assertEqual(self.tree.users, users + 1)
            layer.lpe_node_tree = None
            self.assertEqual(self.tree.users, users)
        finally:
            bpy.data.scenes.remove(scene)

    @unittest.skipUnless(bpy.app.build_options.cycles, 'Cycles compiler required')
    def test_live_state_budget_without_render(self):
        tree = self.tree
        source = self.node('Light')
        output = self.node('Output')
        entry = tree.nodes.new('GeometryNodeRepeatInput')
        end = tree.nodes.new('GeometryNodeRepeatOutput')
        end.repeat_items.new('RGBA', 'Path')
        entry.pair_with_output(end)
        entry.inputs['Iterations'].default_value = 3
        tree.links.new(source.outputs['Total Light'], entry.inputs['Path'])
        a, b = self.node('Object'), self.node('Object')
        tree.links.new(entry.outputs['Path'], a.inputs['Light Path'])
        tree.links.new(a.outputs['Total Light'], b.inputs['Light Path'])
        add = tree.nodes.new('LPENodeMerge')
        tree.links.new(entry.outputs['Path'], add.inputs[0])
        tree.links.new(b.outputs['Total Light'], add.inputs[0])
        tree.links.new(add.outputs[0], end.inputs['Path'])
        link = tree.links.new(end.outputs['Path'], item_inputs(output)[0])
        self.assertEqual(tree.state_count, 13)
        self.assertEqual(tree.state_limit, 64)
        self.assertTrue(tree.state_count_is_exact)
        self.assertEqual(tree.state_error, '')
        for count, expected in ((7, 57), (8, 73), (3, 13)):
            entry.inputs['Iterations'].default_value = count
            self.assertEqual(tree.state_count, expected)
        copied = tree.copy()
        try:
            copy_entry = next(node for node in copied.nodes if node.bl_idname == 'GeometryNodeRepeatInput')
            copy_entry.inputs['Iterations'].default_value = 2
            self.assertEqual(copied.state_count, 7)
            self.assertEqual(tree.state_count, 13)
        finally:
            bpy.data.node_groups.remove(copied)
        output.mute = True
        self.assertEqual(tree.state_count, 0)
        output.mute = False
        self.assertEqual(tree.state_count, 13)
        tree.links.remove(link)
        self.assertEqual(tree.state_count, 0)
        entry.inputs['Iterations'].default_value = 1025
        tree.links.new(end.outputs['Path'], item_inputs(output)[0])
        self.assertEqual(tree.state_count, -1)
        self.assertIn('1024', tree.state_error)
        self.assertFalse(tree.state_count_is_exact)
        entry.inputs['Iterations'].default_value = 3
        self.assertEqual(tree.state_count, 13)
        manager = self.node('SceneEdit')
        tree.links.new(source.outputs['Total Light'], item_inputs(manager)[0])
        tree.links.new(manager.outputs[0], item_inputs(output)[0])
        self.assertEqual(tree.state_count, 0)
        # An unassigned Light selector has no active sampling edge.
        self.assertTrue(tree.state_count_is_exact)
        self.assertEqual(tree.state_error, '')

    def test_editor_follows_window_context_synchronously(self):
        window = bpy.context.window
        previous_scene = window.scene
        area = window.screen.areas[0]
        previous_type = area.type
        scene = bpy.data.scenes.new('LPE Context Switch')
        second_tree = bpy.data.node_groups.new('Other LPE Context', 'LPENodeTree')
        try:
            scene.view_layers[0].lpe_node_tree = self.tree
            other_layer = scene.view_layers.new('Other LPE Layer')
            other_layer.lpe_node_tree = second_tree
            area.type = 'NODE_EDITOR'
            space = area.spaces.active
            space.tree_type = 'LPENodeTree'
            space.pin = False
            window.scene = scene
            self.assertEqual(space.node_tree, self.tree)
            window.view_layer = other_layer
            self.assertEqual(space.node_tree, second_tree)
            space.pin = True
            window.view_layer = scene.view_layers[0]
            self.assertEqual(space.node_tree, second_tree)
            space.pin = False
            window.view_layer = other_layer
            window.view_layer = scene.view_layers[0]
            self.assertEqual(space.node_tree, self.tree)
            window.scene = previous_scene
            self.assertEqual(space.node_tree, window.view_layer.lpe_node_tree)
        finally:
            window.scene = previous_scene
            area.type = previous_type
            bpy.data.scenes.remove(scene)
            bpy.data.node_groups.remove(second_tree)

    def test_items_rename_reorder_delete(self):
        for name in ITEM_NODES:
            with self.subTest(node=name):
                node = self.node(name)
                for _ in range(5):
                    node.path_items.new('Extra')
                self.assertEqual(len(node.path_items), 6)
                self.assertEqual(len({i.name for i in node.path_items}), 6)
                identifiers = [s.identifier for s in item_inputs(node)]
                first_id = node.path_items[0].identifier
                node.path_items[0].name = 'Renamed'
                self.assertEqual(item_inputs(node)[0].identifier, identifiers[0])
                node.path_items.move(0, 5)
                self.assertEqual(node.path_items[5].identifier, first_id)
                self.assertEqual(item_inputs(node)[5].identifier, identifiers[0])
                node.path_items.remove(node.path_items[2])
                self.assertEqual(len(item_inputs(node)), 5)
                node.path_items.clear()
                self.assertFalse(item_inputs(node))
                node.path_items.new('New')
                self.assertGreater(node.path_items[0].identifier, first_id)

    def test_selector_names_follow_input(self):
        light_data = bpy.data.lights.new('Input Light Data', 'POINT')
        self.ids.append((bpy.data.lights, light_data))
        light = bpy.data.objects.new('Input Light', light_data)
        self.ids.append((bpy.data.objects, light))
        material = bpy.data.materials.new('Input Material')
        self.ids.append((bpy.data.materials, material))
        for suffix, data in (('Light', light), ('Object', light), ('Material', material)):
            node = self.node(suffix)
            identifier = item_inputs(node)[0].identifier
            item_inputs(node)[0].default_value = data
            self.assertEqual(node.path_items[0].name, data.name)
            self.assertEqual(item_inputs(node)[0].identifier, identifier)
            node.path_items.new('Extra')
            item_inputs(node)[1].default_value = data
            self.assertNotEqual(node.path_items[0].name, node.path_items[1].name)

    def test_repeat_defaults(self):
        node = self.tree.nodes.new('GeometryNodeRepeatOutput')
        node.repeat_items.new('RGBA', 'Path')
        self.assertEqual(node.inputs[0].bl_idname, 'NodeSocketColor')
        self.assertEqual(node.outputs[0].bl_idname, 'NodeSocketColor')
        entry = self.tree.nodes.new('GeometryNodeRepeatInput')
        self.assertTrue(entry.pair_with_output(node))
        self.assertEqual(entry.paired_output, node)
        copied_tree = self.tree.copy()
        try:
            self.assertEqual(copied_tree.nodes[entry.name].paired_output,
                             copied_tree.nodes[node.name])
        finally:
            bpy.data.node_groups.remove(copied_tree)

    def test_repeat_zone_add_operator(self):
        area = bpy.context.screen.areas[0]
        old_type = area.type
        try:
            area.type = 'NODE_EDITOR'
            area.spaces.active.tree_type = 'LPENodeTree'
            area.spaces.active.pin = True
            area.spaces.active.node_tree = self.tree
            region = next(region for region in area.regions if region.type == 'WINDOW')
            with bpy.context.temp_override(area=area, region=region):
                result = bpy.ops.node.add_zone(input_node_type='GeometryNodeRepeatInput',
                                              output_node_type='GeometryNodeRepeatOutput',
                                              add_default_geometry_link=False,
                                              use_transform=False)
            self.assertEqual(result, {'FINISHED'})
            entry = next(n for n in self.tree.nodes if n.bl_idname == 'GeometryNodeRepeatInput')
            self.assertEqual(entry.paired_output.bl_idname, 'GeometryNodeRepeatOutput')
            self.assertEqual(len(self.tree.links), 1)
            self.assertEqual(self.tree.links[0].from_node, entry)
            self.assertEqual(self.tree.links[0].to_node, entry.paired_output)
        finally:
            area.type = old_type

    def test_native_id_drop_operators(self):
        area = bpy.context.screen.areas[0]
        old_type = area.type
        light_data = bpy.data.lights.new('Dropped light', 'AREA')
        curve_data = bpy.data.curves.new('Dropped curve', 'CURVE')
        point_data = bpy.data.pointclouds.new('Dropped point cloud')
        self.ids.extend(((bpy.data.lights, light_data), (bpy.data.curves, curve_data),
                         (bpy.data.pointclouds, point_data)))
        objects = [bpy.data.objects.new(data.name, data) for data in (light_data, curve_data, point_data)]
        self.ids.extend((bpy.data.objects, ob) for ob in objects)
        collection = bpy.data.collections.new('Dropped collection')
        material = bpy.data.materials.new('Dropped material')
        self.ids.extend(((bpy.data.collections, collection), (bpy.data.materials, material)))
        try:
            area.type = 'NODE_EDITOR'
            area.spaces.active.tree_type = 'LPENodeTree'
            area.spaces.active.pin = True
            area.spaces.active.node_tree = self.tree
            region = next(region for region in area.regions if region.type == 'WINDOW')
            with bpy.context.temp_override(area=area, region=region):
                for ob in objects:
                    self.assertEqual(bpy.ops.node.add_object(session_uid=ob.session_uid), {'FINISHED'})
                    node = self.tree.nodes.active
                    self.assertEqual(node.bl_idname, 'LPENodeLight' if ob.type == 'LIGHT' else 'LPENodeObject')
                    self.assertEqual(item_inputs(node)[0].default_value, ob)
                    self.assertEqual(node.path_items[0].name, ob.name)
                self.assertEqual(bpy.ops.node.add_collection(session_uid=collection.session_uid), {'FINISHED'})
                self.assertEqual(self.tree.nodes.active.bl_idname, 'LPENodeCollection')
                self.assertEqual(self.tree.nodes.active.inputs['Collection'].default_value, collection)
                self.assertEqual(bpy.ops.node.add_material(session_uid=material.session_uid), {'FINISHED'})
                self.assertEqual(self.tree.nodes.active.bl_idname, 'LPENodeMaterial')
                self.assertEqual(item_inputs(self.tree.nodes.active)[0].default_value, material)
        finally:
            area.type = old_type

    def test_lpe_add_menu_reaches_repeat_zone(self):
        # Exercise the actual menu with native operator RNA collections. Node
        # creation alone cannot catch draw-time settings.new()/settings.add() errors.
        ui_path = Path(__file__).resolve().parents[2] / 'scripts/startup/bl_ui/space_node.py'
        namespace = runpy.run_path(str(ui_path))
        operators = []
        menu_labels = []

        class Layout:
            def operator(self, identifier, **kwargs):
                operators.append(identifier)
                menu_labels.append(kwargs.get('text'))
                category, name = identifier.split('.')
                props = bpy.context.window_manager.operator_properties_last(
                    category.upper() + '_OT_' + name)
                if hasattr(props, 'settings'):
                    props.settings.clear()
                return props

        namespace['draw_lpe_nodes'](namespace['NODE_MT_add'], Layout())
        self.assertIn('Total Lighting', menu_labels)
        self.assertIn('node.add_zone', operators)
        last_node = bpy.context.window_manager.operator_properties_last('NODE_OT_add_node')
        self.assertNotIn(last_node.type, {'ShaderNodeMix', 'ShaderNodeMixRGB'})
        zone = bpy.context.window_manager.operator_properties_last('NODE_OT_add_zone')
        self.assertEqual(zone.input_node_type, 'GeometryNodeRepeatInput')
        self.assertEqual(zone.output_node_type, 'GeometryNodeRepeatOutput')

    def test_float_output_slots(self):
        source = self.node('Object')
        output = self.node('Output')
        self.tree.links.new(source.outputs['Mask'], item_inputs(output)[0])
        self.assertEqual(item_inputs(output)[0].type, 'VALUE')
        self.tree.links.new(source.outputs['Mask'], output.inputs[-1], handle_dynamic_sockets=True)
        self.assertEqual(item_inputs(output)[1].type, 'VALUE')
        copied = self.tree.copy()
        try:
            self.assertTrue(all(s.type == 'VALUE' for s in item_inputs(copied.nodes[output.name])))
        finally:
            bpy.data.node_groups.remove(copied)
        self.tree.links.new(source.outputs['Total Light'], item_inputs(output)[0])
        self.assertEqual(item_inputs(output)[0].type, 'RGBA')

    def test_view_layer_binding_blend_roundtrip(self):
        scene = bpy.data.scenes.new('LPE Scene Roundtrip')
        self.node('Output')
        scene.view_layers[0].lpe_node_tree = self.tree
        scene.view_layers.new('Unbound')
        # New scenes initialize their layer collections lazily; partial library writing
        # copies scenes without a Main and therefore requires synchronized view layers.
        for view_layer in scene.view_layers:
            view_layer.update()
        scene_name = scene.name
        loaded_tree = None
        try:
            with tempfile.TemporaryDirectory() as temp:
                path = str(Path(temp) / 'scene_lpe.blend')
                bpy.data.libraries.write(path, {scene}, fake_user=True)
                bpy.data.scenes.remove(scene)
                scene = None
                with bpy.data.libraries.load(path, link=False) as (_source, dest):
                    dest.scenes = [scene_name]
                scene = dest.scenes[0]
                loaded_tree = scene.view_layers[0].lpe_node_tree
                self.assertIsNone(scene.view_layers['Unbound'].lpe_node_tree)
                self.assertIsNotNone(loaded_tree)
                self.assertEqual(loaded_tree.bl_idname, 'LPENodeTree')
                self.assertEqual(len(loaded_tree.nodes), 1)
                self.assertEqual(loaded_tree.nodes[0].bl_idname, 'LPENodeOutput')
        finally:
            if scene is not None:
                bpy.data.scenes.remove(scene)
            if loaded_tree is not None and loaded_tree != self.tree:
                bpy.data.node_groups.remove(loaded_tree)

    def test_links_survive_item_changes(self):
        light = self.node('Light')
        edit = self.node('SceneEdit')
        output = self.node('Output')
        self.tree.links.new(light.outputs['SSS'], item_inputs(edit)[0])
        self.tree.links.new(edit.outputs[0], item_inputs(output)[0])
        edit.path_items.new('Second')
        output.path_items.new('Second')
        edit.path_items[0].name = 'Skin'
        output.path_items[0].name = 'Skin'
        edit.path_items.move(0, 1)
        output.path_items.move(0, 1)
        self.assertEqual(len(self.tree.links), 2)
        links = list(self.tree.links)
        self.assertTrue(all(link.is_valid for link in links))
        self.assertEqual(links[0].to_socket.name, 'Skin')
        self.assertEqual(links[1].from_socket.name, 'Skin')
        self.assertEqual(links[1].to_socket.name, 'Skin')
        self.assertEqual(links[1].from_socket.identifier, links[0].to_socket.identifier)
        edit.path_items.remove(edit.path_items[1])
        self.assertEqual(len(self.tree.links), 0)

    def test_edit_defaults_and_no_light_mutation(self):
        lamp = bpy.data.lights.new('Source', 'POINT')
        self.ids.append((bpy.data.lights, lamp))
        obj = bpy.data.objects.new('Source', lamp)
        self.ids.append((bpy.data.objects, obj))
        light = self.node('Light')
        item_inputs(light)[0].default_value = obj
        override = self.node('LightOverride')
        offset = self.node('LightOffset')
        edit = self.node('SceneEdit')
        self.assertEqual(tuple(override.color), (1, 1, 1))
        self.assertEqual(override.temperature, 6500)
        self.assertFalse(override.use_temperature)
        self.assertEqual((offset.hue, offset.saturation, offset.value, offset.factor), (0.5, 1, 1, 1))
        for node, defaults in (
                (override, {'temperature': 6500, 'power': 1000, 'exposure': 0}),
                (offset, {'hue': 0.5, 'saturation': 1, 'value': 1, 'factor': 1})):
            for name, expected in defaults.items():
                self.assertEqual(node.bl_rna.properties[name].default, expected)
                self.assertEqual(getattr(node, name), expected)
        self.assertNotIn('mode', edit.bl_rna.properties)
        self.assertTrue(edit.use_custom_color)
        self.assertEqual(edit.bl_label, 'Light Edit')
        self.assertFalse(hasattr(edit, "additional_samples"))
        self.assertFalse(hasattr(edit, "mix_operation"))
        energy = lamp.energy
        override.power = energy + 100
        override.exposure = 2
        override.color = (0.5, 0.25, 1)
        self.assertEqual(lamp.energy, energy)
        self.assertEqual(tuple(lamp.color), (1, 1, 1))

    def test_copy_has_independent_storage_and_shared_ids(self):
        material = bpy.data.materials.new('LPE Material')
        self.ids.append((bpy.data.materials, material))
        node = self.node('Material')
        item_inputs(node)[0].default_value = material
        node.path_items.new('Second')
        original_ids = [s.identifier for s in item_inputs(node)]
        copied_tree = self.tree.copy()
        try:
            copied = copied_tree.nodes[node.name]
            self.assertEqual([s.identifier for s in item_inputs(copied)], original_ids)
            self.assertEqual(item_inputs(copied)[0].default_value, material)
            copied.path_items[0].name = 'Copy Only'
            copied.path_items.remove(copied.path_items[1])
            self.assertEqual(len(node.path_items), 2)
            self.assertNotEqual(node.path_items[0].name, 'Copy Only')
        finally:
            bpy.data.node_groups.remove(copied_tree)

    def test_blend_roundtrip(self):
        for name in ALL_NODES:
            node = self.node(name)
            if name in ITEM_NODES:
                node.path_items.new('Saved')
            elif name == 'Event':
                node.event, node.count = 'CAUSTICS', 0
                node.count_mode = 'AT_LEAST_ONCE'
                node.segment_event = 'TRANSMISSION'
                node.segment_repetition = 'ONE_OR_MORE'
            elif name == 'Merge':
                node.mode = 'ADD'
        output = next(n for n in self.tree.nodes if n.bl_idname == 'LPENodeOutput')
        light = next(n for n in self.tree.nodes if n.bl_idname == 'LPENodeLight')
        override = next(n for n in self.tree.nodes if n.bl_idname == 'LPENodeLightOverride')
        entry = self.tree.nodes.new('GeometryNodeRepeatInput')
        repeat = self.tree.nodes.new('GeometryNodeRepeatOutput')
        repeat.repeat_items.new('RGBA', 'Path')
        entry.pair_with_output(repeat)
        entry.inputs['Iterations'].default_value = 3
        override.power = 4321
        override.use_temperature = True
        viewer = next(n for n in self.tree.nodes if n.bl_idname == 'LPENodeViewer')
        viewer.use_denoising = True
        self.tree.links.new(light.outputs['SSS'], item_inputs(output)[1])
        mask_source = next(n for n in self.tree.nodes if n.bl_idname == 'LPENodeObject')
        self.tree.links.new(mask_source.outputs['Mask'], item_inputs(output)[0])
        tree_name = self.tree.name
        identifiers = [s.identifier for s in item_inputs(output)]
        with tempfile.TemporaryDirectory() as temp:
            path = str(Path(temp) / 'lpe.blend')
            bpy.data.libraries.write(path, {self.tree}, fake_user=True)
            bpy.data.node_groups.remove(self.tree)
            with bpy.data.libraries.load(path, link=False) as (source, dest):
                self.assertIn(tree_name, source.node_groups)
                dest.node_groups = [tree_name]
            self.tree = dest.node_groups[0]
        event = next(n for n in self.tree.nodes if n.bl_idname == 'LPENodeEvent')
        self.assertEqual((event.event, event.count), ('CAUSTICS', 0))
        self.assertEqual((event.count_mode, event.segment_event, event.segment_repetition),
                         ('AT_LEAST_ONCE', 'TRANSMISSION', 'ONE_OR_MORE'))
        merge = next(n for n in self.tree.nodes if n.bl_idname == 'LPENodeMerge')
        self.assertEqual(merge.mode, 'ADD')
        self.assertEqual(len(self.tree.nodes), len(ALL_NODES) + 2)
        self.assertEqual(len(self.tree.links), 2)
        self.assertTrue(self.tree.links[0].is_valid)
        output = next(n for n in self.tree.nodes if n.bl_idname == 'LPENodeOutput')
        self.assertEqual([s.identifier for s in item_inputs(output)], identifiers)
        self.assertEqual(output.path_items[1].name, 'Saved')
        self.assertEqual(item_inputs(output)[0].type, 'VALUE')
        viewer = next(n for n in self.tree.nodes if n.bl_idname == 'LPENodeViewer')
        self.assertTrue(viewer.use_denoising)
        override = next(n for n in self.tree.nodes if n.bl_idname == 'LPENodeLightOverride')
        self.assertEqual(override.power, 4321)
        self.assertTrue(override.use_temperature)
        entry = next(n for n in self.tree.nodes if n.bl_idname == 'GeometryNodeRepeatInput')
        self.assertEqual(entry.paired_output.bl_idname, 'GeometryNodeRepeatOutput')
        self.assertEqual(entry.inputs['Iterations'].default_value, 3)
        output.path_items.new('After Load')
        self.assertGreater(output.path_items[2].identifier, output.path_items[1].identifier)


if __name__ == '__main__':
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(LPENodeTests))
    if not result.wasSuccessful():
        raise RuntimeError('Native LPE tests failed')
