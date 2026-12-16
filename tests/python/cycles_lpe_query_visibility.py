# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check the contribution query's viewport/render visibility and exact crop pixels."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

import bpy
import numpy as np
from cycles import engine, lpe_query, lpe_query_worker


class ContributionVisibility(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        self.scene = bpy.context.scene
        self.layer = bpy.context.view_layer
        self.scene.render.engine = 'CYCLES'
        self.scene.render.film_transparent = True
        self.scene.world = None
        bpy.ops.object.camera_add(location=(0, 0, 5))
        self.scene.camera = bpy.context.object
        bpy.ops.mesh.primitive_plane_add(size=6)
        self.card = bpy.context.object
        self.card.name = 'Query emitter'
        self.group = bpy.data.collections.new('Lights')
        self.scene.collection.children.link(self.group)
        for collection in list(self.card.users_collection):
            collection.objects.unlink(self.card)
        self.group.objects.link(self.card)
        material = bpy.data.materials.new('Emission')
        material.use_nodes = True
        tree = material.node_tree
        tree.links.new(tree.nodes.new('ShaderNodeEmission').outputs[0],
                       tree.nodes.get('Material Output').inputs['Surface'])
        self.card.data.materials.append(material)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
        self.region = next(r for r in self.area.regions if r.type == 'WINDOW')
        self.space = self.area.spaces.active

    def sample(self, visibility, space=None, rect=(28, 28, 8, 8), size=(64, 64), samples=1, view=None):
        self.layer.update()
        packet = Path(self.folder.name) / 'result.npz'
        job = dict(scene=self.scene.name, layer=self.layer.name, limit=6, threads=1,
                   frame_size=size, rect=rect, samples=samples, output=str(packet), visibility=visibility)
        if view is not None:
            job['view'] = view
        if visibility == 'VIEWPORT':
            job['viewport_hidden'] = sorted(lpe_query.viewport_hidden(self.layer, space))
            if space:
                job['viewport_lighting'] = lpe_query.viewport_lighting(space)
        lpe_query_worker.run(job)
        with np.load(packet) as output:
            meta = json.loads(str(output['meta']))
            self.assertEqual(meta['samples'][0], samples)
            self.assertTrue(meta['done'])
        return {vertex[1] for row in meta['rows'] for vertex in row['path']}

    def test_object_and_collection(self):
        def check(view, render):
            self.assertEqual(self.card.name in self.sample('VIEWPORT'), view)
            self.assertEqual(self.card.name in self.sample('RENDER'), render)

        check(True, True)
        self.card.hide_set(True, view_layer=self.layer)
        check(False, True)
        self.assertTrue(self.card.hide_get(view_layer=self.layer))
        self.card.hide_set(False, view_layer=self.layer)
        self.group.hide_render = True
        check(True, False)
        self.group.hide_render = False
        self.layer.layer_collection.children[self.group.name].hide_viewport = True
        check(False, True)
        # A second visible collection path keeps the object visible.
        self.scene.collection.objects.link(self.card)
        check(True, True)

    def test_visibility_selector_icons(self):
        controls = lpe_query.settings(bpy.context)
        items = controls.bl_rna.properties['visibility'].enum_items
        self.assertEqual(items['VIEWPORT'].icon, 'RESTRICT_VIEW_OFF')
        self.assertEqual(items['RENDER'].icon, 'RESTRICT_RENDER_OFF')
        for mode in ('VIEWPORT', 'RENDER'):
            controls.visibility = mode
            self.assertEqual(controls.visibility, mode)

    def test_choice_buttons_draw_labels(self):
        class Layout:
            def __init__(self):
                self.boxes = []
                self.rows = []
                self.labels = []
                self.buttons = []

            def box(self):
                box = Layout()
                self.boxes.append(box)
                return box

            def column(self, *, align):
                return self

            def row(self, *, align):
                row = Layout()
                self.rows.append((align, row))
                return row

            def label(self, *, text):
                self.labels.append(text)

            def operator(self, *args, **kwargs):
                pass

            def prop(self, *args, **kwargs):
                pass

            def separator(self):
                pass

            def prop_enum(self, data, name, value, *, text, icon):
                self.buttons.append((name, value, text, icon))

        controls = lpe_query.settings(bpy.context)
        controls.mode = 'EVENTS'
        layout = Layout()
        idle = SimpleNamespace(selecting=False, paused=False, target=None, message='', backend='', icons=[])
        with (bpy.context.temp_override(area=self.area, region=self.region),
              patch.object(lpe_query, '_runtime', idle),
              patch.object(lpe_query, 'detected_gpu_ipr', return_value=0)):
            lpe_query.QueryPanel.draw(SimpleNamespace(layout=layout), bpy.context)

        sampling, ranking = layout.boxes
        self.assertEqual(sampling.labels, ['Query Visibility'])
        self.assertFalse(sampling.buttons or ranking.buttons)
        self.assertEqual([(align, row.buttons) for align, row in sampling.rows + ranking.rows], [
            (True, [('visibility', 'VIEWPORT', 'Viewport', 'RESTRICT_VIEW_OFF'),
                    ('visibility', 'RENDER', 'Render', 'RESTRICT_RENDER_OFF')]),
            (True, [('device', 'CPU', 'CPU', 'NONE'), ('device', 'GPU', 'GPU', 'NONE')]),
            (True, [('mode', 'EVENTS', 'Detailed Paths', 'NONE'), ('mode', 'TOTAL', 'Total Light', 'NONE')]),
            (True, [('detail', 'SHORT', 'Compact', 'NONE'), ('detail', 'FULL', 'Detailed', 'NONE')]),
        ])

    def test_local_view_and_instance_source(self):
        instance = bpy.data.objects.new('Visible collection instance', None)
        instance.instance_type = 'COLLECTION'
        instance.instance_collection = self.group
        self.scene.collection.objects.link(instance)
        self.card.hide_set(True, view_layer=self.layer)
        self.assertIn(self.card.name, self.sample('VIEWPORT'))
        instance.hide_set(True, view_layer=self.layer)
        self.assertNotIn(self.card.name, self.sample('VIEWPORT'))
        instance.hide_set(False, view_layer=self.layer)
        self.card.hide_set(False, view_layer=self.layer)
        with bpy.context.temp_override(area=self.area, region=self.region):
            bpy.ops.object.select_all(action='DESELECT')
            self.scene.camera.select_set(True)
            self.layer.objects.active = self.scene.camera
            self.assertEqual(bpy.ops.view3d.localview(frame_selected=False), {'FINISHED'})
            try:
                self.assertFalse(self.card.visible_get(view_layer=self.layer, viewport=self.space))
                self.assertNotIn(self.card.name, self.sample('VIEWPORT', self.space))
                self.assertIn(self.card.name, self.sample('RENDER'))
            finally:
                bpy.ops.view3d.localview(frame_selected=False)

    def test_local_collections(self):
        with bpy.context.temp_override(area=self.area, region=self.region):
            self.space.use_local_collections = True
            # Master collection is index 0. The test adds one direct child collection.
            index = list(self.layer.layer_collection.children.keys()).index(self.group.name) + 1
            self.assertEqual(bpy.ops.object.hide_collection(collection_index=index, toggle=True), {'FINISHED'})
            self.assertFalse(self.card.visible_get(view_layer=self.layer, viewport=self.space))
            self.assertNotIn(self.card.name, self.sample('VIEWPORT', self.space))
            self.assertIn(self.card.name, self.sample('RENDER'))

    def test_geometry_nodes_render_visibility(self):
        inner = bpy.data.node_groups.new('Proxy controls', 'GeometryNodeTree')
        inner.interface.new_socket(name='Enabled', in_out='OUTPUT', socket_type='NodeSocketBool')
        inner.interface.new_socket(name='Unrelated', in_out='OUTPUT', socket_type='NodeSocketBool')
        inner_out = inner.nodes.new('NodeGroupOutput')
        condition = inner.nodes.new('GeometryNodeIsViewport')
        inner.links.new(condition.outputs[0], inner_out.inputs['Enabled'])

        tree = bpy.data.node_groups.new('Viewport proxy', 'GeometryNodeTree')
        for direction in ('INPUT', 'OUTPUT'):
            tree.interface.new_socket(name='Geometry', in_out=direction, socket_type='NodeSocketGeometry')
        geometry = tree.nodes.new('NodeGroupInput').outputs['Geometry']
        output = tree.nodes.new('NodeGroupOutput').inputs['Geometry']
        controls = tree.nodes.new('GeometryNodeGroup')
        controls.node_tree = inner
        switch = tree.nodes.new('GeometryNodeSwitch')
        switch.input_type = 'GEOMETRY'
        tree.links.new(geometry, switch.inputs['True'])
        tree.links.new(controls.outputs['Enabled'], switch.inputs['Switch'])
        modifier = self.card.modifiers.new('Viewport proxy', 'NODES')
        modifier.node_group = tree
        tree.links.new(geometry, output)
        self.assertTrue(lpe_query.render_geometry_matches(self.layer, self.space))
        tree.links.new(switch.outputs[0], output)
        self.assertFalse(lpe_query.render_geometry_matches(self.layer, self.space))
        self.assertIn(self.card.name, self.sample('VIEWPORT'))
        self.assertNotIn(self.card.name, self.sample('RENDER'))
        tree.links.new(controls.outputs['Unrelated'], switch.inputs['Switch'])
        self.assertTrue(lpe_query.render_geometry_matches(self.layer, self.space))
        tree.links.new(controls.outputs['Enabled'], switch.inputs['Switch'])
        condition.mute = True
        self.assertTrue(lpe_query.render_geometry_matches(self.layer, self.space))
        condition.mute = False
        branch = tree.nodes.new('GeometryNodeSwitch')
        branch.input_type = 'GEOMETRY'
        tree.links.new(switch.outputs[0], branch.inputs['True'])
        tree.links.new(geometry, branch.inputs['False'])
        tree.links.new(branch.outputs[0], output)
        self.assertTrue(lpe_query.render_geometry_matches(self.layer, self.space))
        branch.inputs['Switch'].default_value = True
        self.assertFalse(lpe_query.render_geometry_matches(self.layer, self.space))
        tree.links.new(geometry, switch.inputs['False'])
        self.assertTrue(lpe_query.render_geometry_matches(self.layer, self.space))

    def test_rendered_view_lighting(self):
        self.card.data.materials.clear()
        self.card.data.materials.append(bpy.data.materials.new('Matte receiver'))
        bpy.ops.object.light_add(type='SUN')
        sun = bpy.context.object
        sun.name = 'Scene sun'
        sun.data.energy = 2
        self.space.shading.type = 'RENDERED'
        self.space.shading.use_scene_world_render = True
        self.space.shading.use_scene_lights_render = False
        self.assertFalse(self.sample('VIEWPORT', self.space))
        self.assertIn(sun.name, self.sample('VIEWPORT'))  # Image Editor, global view-layer visibility.
        self.assertIn(sun.name, self.sample('RENDER', self.space))
        self.space.shading.use_scene_lights_render = True
        self.assertIn(sun.name, self.sample('VIEWPORT', self.space))

    def test_geometry_nodes_external_geometry(self):
        def geometry_modifier(ob):
            tree = bpy.data.node_groups.new(ob.name, 'GeometryNodeTree')
            for direction in ('INPUT', 'OUTPUT'):
                tree.interface.new_socket(name='Geometry', in_out=direction, socket_type='NodeSocketGeometry')
            ob.modifiers.new('Geometry', 'NODES').node_group = tree
            return tree, tree.nodes.new('NodeGroupOutput').inputs[0]

        self.card.hide_set(True, view_layer=self.layer)
        self.card.hide_render = True
        source, output = geometry_modifier(self.card)
        switch = source.nodes.new('GeometryNodeSwitch')
        switch.input_type = 'GEOMETRY'
        source.links.new(source.nodes.new('GeometryNodeIsViewport').outputs[0], switch.inputs['Switch'])
        source.links.new(source.nodes.new('NodeGroupInput').outputs[0], switch.inputs['True'])
        source.links.new(switch.outputs[0], output)
        bpy.ops.mesh.primitive_plane_add()
        proxy = bpy.context.object
        reader, geometry = geometry_modifier(proxy)
        info = reader.nodes.new('GeometryNodeObjectInfo')
        info.inputs['Object'].default_value = self.card
        reader.links.new(info.outputs['Geometry'], geometry)
        self.layer.update()
        self.assertFalse(lpe_query.render_geometry_matches(self.layer, self.space))
        self.assertIn(proxy.name, self.sample('VIEWPORT'))
        self.assertNotIn(proxy.name, self.sample('RENDER'))
        collection = reader.nodes.new('GeometryNodeCollectionInfo')
        self.card.hide_viewport = True
        collection.inputs['Collection'].default_value = self.group
        reader.links.new(collection.outputs[0], geometry)
        self.assertFalse(lpe_query.render_geometry_matches(self.layer, self.space))
        group_input = reader.interface.new_socket(name='Source', in_out='INPUT', socket_type='NodeSocketCollection')
        getattr(proxy.modifiers[0].properties.inputs, group_input.identifier).value = self.group
        reroute = reader.nodes.new('NodeReroute')
        reader.links.new(reader.nodes.new('NodeGroupInput').outputs['Source'], reroute.inputs[0])
        reader.links.new(reroute.outputs[0], collection.inputs['Collection'])
        self.assertFalse(lpe_query.render_geometry_matches(self.layer, self.space))
        self.card.modifiers.clear()
        self.assertTrue(lpe_query.render_geometry_matches(self.layer, self.space))

    def test_camera_view_clipping_and_focus(self):
        original = self.scene.camera
        original.data.dof.use_dof = True
        bpy.ops.object.camera_add(location=(0, 0, 5))
        local = bpy.context.object
        local.data.clip_end = 2
        self.scene.camera = original
        self.space.use_local_camera, self.space.camera = True, local
        self.space.region_3d.view_perspective = 'CAMERA'
        lpe_query._runtime.rect = ((.45, .45), (.55, .55))
        with bpy.context.temp_override(area=self.area, region=self.region):
            view = lpe_query.build_request(bpy.context, self.area, self.region)['view']
            self.assertEqual(view['clip'], (local.data.clip_start, 2))
            self.assertFalse(view['use_dof'])
            self.space.region_3d.view_perspective = 'PERSP'
            free = lpe_query.build_request(bpy.context, self.area, self.region)['view']
            self.assertTrue(free['use_dof'])
            self.assertEqual(free['clip'], (original.data.clip_start, original.data.clip_end))
        # Headless regions do not draw their camera transform. Preserve the actual request's
        # optics and use a centered projection of the selected camera.
        view.update(matrix=[list(row) for row in local.matrix_world], type='PERSP', lens=25,
                    scale=1, shift=(0, 0))
        self.assertNotIn(self.card.name, self.sample('VIEWPORT', view=view))
        self.assertFalse(self.scene.camera.data.dof.use_dof)
        self.assertEqual(self.scene.camera.parent, local)
        self.assertEqual(self.scene.camera.data.lens, local.data.lens)

    def test_viewport_queries_sample_animated_geometry_at_shutter_times(self):
        self.card.scale *= .075
        for frame, x in ((1, -2), (2, 1), (3, 4)):
            self.card.location.x = x
            self.card.keyframe_insert(data_path='location', frame=frame)
        self.scene.frame_set(2)
        self.scene.render.motion_blur_shutter = 2
        rect = (31, 31, 2, 2)
        self.assertNotIn(self.card.name, self.sample('VIEWPORT', rect=rect))
        self.scene.render.use_motion_blur = True
        for mode in ('RENDER', 'VIEWPORT'):
            self.assertIn(self.card.name, self.sample(mode, rect=rect, samples=64), mode)

    def test_camera_view_retains_camera_motion(self):
        camera = self.scene.camera
        self.card.scale *= .075
        for frame, x in ((1, -2), (2, 1), (3, 4)):
            camera.location.x = x
            camera.keyframe_insert(data_path='location', frame=frame)
        self.scene.frame_set(2)
        self.scene.render.motion_blur_shutter = 2
        self.space.region_3d.view_perspective = 'CAMERA'
        lpe_query._runtime.rect = ((.45, .45), (.55, .55))
        with bpy.context.temp_override(area=self.area, region=self.region):
            view = lpe_query.build_request(bpy.context, self.area, self.region)['view']
        view.update(matrix=[list(row) for row in camera.matrix_world], type='PERSP',
                    lens=camera.data.lens, scale=1, shift=(0, 0))
        rect = (31, 31, 2, 2)
        self.assertNotIn(self.card.name, self.sample('RENDER', rect=rect, view=view))
        self.scene.camera = camera
        self.scene.render.use_motion_blur = True
        self.assertIn(self.card.name, self.sample('RENDER', rect=rect, samples=64, view=view))

    def test_free_view_samples_scene_aperture(self):
        camera = self.scene.camera
        camera.data.dof.focus_distance = 1
        camera.data.dof.aperture_fstop = .1
        self.card.scale *= .05
        self.card.location.x = .45
        self.layer.update()
        self.space.region_3d.view_perspective = 'PERSP'
        lpe_query._runtime.rect = ((.45, .45), (.55, .55))
        for enabled in (False, True):
            self.scene.camera = camera
            camera.data.dof.use_dof = enabled
            with bpy.context.temp_override(area=self.area, region=self.region):
                view = lpe_query.build_request(bpy.context, self.area, self.region)['view']
            view.update(matrix=[list(row) for row in camera.matrix_world], type='PERSP',
                        lens=camera.data.lens, scale=1, shift=(0, 0))
            paths = self.sample('VIEWPORT', rect=(31, 31, 2, 2), samples=256, view=view)
            self.assertEqual(self.card.name in paths, enabled)

    def test_multires_effective_levels(self):
        self.layer.objects.active = self.card
        modifier = self.card.modifiers.new('Detail', 'MULTIRES')
        bpy.ops.object.multires_subdivide(modifier=modifier.name)
        modifier.levels, modifier.render_levels = 0, 1
        self.assertFalse(lpe_query.render_geometry_matches(self.layer, self.space))
        render = self.scene.render
        render.use_simplify = True
        render.simplify_subdivision = render.simplify_subdivision_render = 0
        self.assertTrue(lpe_query.render_geometry_matches(self.layer, self.space))
        render.use_simplify = False
        modifier.levels = 1
        self.assertTrue(lpe_query.render_geometry_matches(self.layer, self.space))

    def test_screw_render_steps_change_the_sampled_silhouette(self):
        self.scene.camera.data.type = 'ORTHO'
        self.scene.camera.data.ortho_scale = 2.2
        mesh = bpy.data.meshes.new('Radial profile')
        mesh.from_pydata([(0, 0, 0), (1, 0, 0)], [(0, 1)], [])
        mesh.materials.append(self.card.data.materials[0])
        self.card.data = mesh
        screw = self.card.modifiers.new('Revolved emitter', 'SCREW')
        screw.steps, screw.render_steps = 4, 32
        self.layer.update()
        self.assertFalse(lpe_query.render_geometry_matches(self.layer, self.space))
        rect = (49, 49, 2, 2)
        self.assertNotIn(self.card.name, self.sample('VIEWPORT', rect=rect))
        self.assertIn(self.card.name, self.sample('RENDER', rect=rect))
        screw.steps = screw.render_steps
        self.assertTrue(lpe_query.render_geometry_matches(self.layer, self.space))

    def test_free_view_ignores_animated_framing_and_keeps_optics(self):
        camera = self.scene.camera
        self.card.scale *= .05
        for frame, lens, focus in ((1, 50, 1), (2, 90, 3)):
            camera.data.shift_x = .4
            camera.data.keyframe_insert(data_path='shift_x', frame=frame)
            camera.data.lens = lens
            camera.data.keyframe_insert(data_path='lens', frame=frame)
            camera.data.dof.focus_distance = focus
            camera.data.keyframe_insert(data_path='dof.focus_distance', frame=frame)
        self.scene.frame_set(1)
        view = dict(matrix=[list(row) for row in camera.matrix_world], type='PERSP',
                    lens=50., scale=1., shift=(0, 0), clip=(.1, 100), camera=camera.name_full,
                    use_dof=False, camera_view=False)
        self.assertIn(self.card.name, self.sample('VIEWPORT', rect=(31, 31, 2, 2), view=view))
        self.scene.frame_set(2)
        data = self.scene.camera.evaluated_get(self.layer.depsgraph).data
        self.assertAlmostEqual(data.shift_x, 0)
        self.assertAlmostEqual(data.lens, 90)
        self.assertAlmostEqual(data.lens / data.sensor_width, 50 / 36, places=5)
        self.assertAlmostEqual(data.dof.focus_distance, 3)

    def test_render_result_layer_selection_sampling_and_writeback(self):
        import _cycles
        runtime = lpe_query._runtime
        runtime.clear(False)
        self.addCleanup(runtime.clear, False)
        empty = self.scene.view_layers.new('Empty')
        empty.layer_collection.children[self.group.name].exclude = True
        self.scene.render.resolution_x = self.scene.render.resolution_y = 32
        self.scene.render.resolution_percentage = 100
        self.scene.render.use_compositing = False
        self.scene.cycles.samples = 2
        bpy.ops.render.render()
        bpy.context.window.view_layer = empty
        self.area.type = 'IMAGE_EDITOR'
        space = self.area.spaces.active
        space.image = bpy.data.images['Render Result']
        region = next(r for r in self.area.regions if r.type == 'WINDOW')
        runtime.rect = ((.45, .45), (.55, .55))
        with bpy.context.temp_override(area=self.area, region=region):
            self.assertEqual(space.image_user.multilayer_layer, 0)
            job = lpe_query.build_request(bpy.context, self.area, region)
            self.assertEqual(job['layer'], self.layer.name)
            self.assertEqual(_cycles.query_render_source(self.scene.as_pointer(),
                             space.image.as_pointer(), 1, space.image_user.as_pointer()), (empty.name, ''))
            for layer in (self.layer, empty):
                spec = dict(job, layer=layer.name, samples=2, threads=1)
                runtime.launch_cpu(bpy.context, spec)
                self.assertEqual(runtime.process.wait(timeout=60), 0)
                runtime.read_preview()
                self.assertEqual(runtime.meta['samples'][0], 2)
                rows = runtime.meta['rows']
                if layer == self.layer:
                    self.assertEqual(rows[0]['path'][0][1], self.card.name)
                    status = bpy.ops.cycles.query_add(index=0, serial=runtime.serial,
                                                      version=runtime.meta['version'])
                    self.assertEqual(status, {'FINISHED'})
                    self.assertIsNotNone(self.layer.lpe_node_tree)
                    self.assertIsNone(empty.lpe_node_tree)
                else:
                    self.assertEqual(rows, [])
                runtime.stop()
        self.assertTrue(self.layer.use and empty.use)
        self.assertEqual(bpy.context.window.view_layer, empty)

        # A newly composited result has an extra entry before both layer names.
        tree = bpy.data.node_groups.new('Composite preview', 'CompositorNodeTree')
        self.scene.compositing_node_group = tree
        tree.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
        tree.links.new(tree.nodes.new('CompositorNodeRLayers').outputs['Image'],
                       tree.nodes.new('NodeGroupOutput').inputs[0])
        self.scene.render.use_compositing = True
        bpy.ops.render.render()
        def displayed(index):
            return _cycles.query_render_source(self.scene.as_pointer(), space.image.as_pointer(),
                                              index, space.image_user.as_pointer())
        self.assertIsNone(displayed(0))
        self.assertEqual([displayed(1), displayed(2)], [(self.layer.name, ''), (empty.name, '')])
        self.assertIsNone(displayed(3))

    def test_region_mode_and_private_worker(self):
        runtime = lpe_query._runtime
        runtime.clear(False)
        self.addCleanup(runtime.clear, False)
        runtime.rect = ((.45, .45), (.55, .55))
        props = lpe_query.settings(bpy.context)
        props.samples = 1
        self.scene.render.resolution_x = self.scene.render.resolution_y = 32
        self.scene.render.resolution_percentage = 100
        self.scene.render.threads_mode, self.scene.render.threads = 'FIXED', 2
        self.card.hide_set(True, view_layer=self.layer)
        self.layer.update()
        with bpy.context.temp_override(area=self.area, region=self.region):
            self.assertEqual(lpe_query.build_request(bpy.context, self.area, self.region)['visibility'], 'VIEWPORT')
        self.scene.cycles.samples = 1
        bpy.ops.render.render()
        self.area.type = 'IMAGE_EDITOR'
        self.area.spaces.active.image = bpy.data.images['Render Result']
        self.region = next(r for r in self.area.regions if r.type == 'WINDOW')
        with bpy.context.temp_override(area=self.area, region=self.region):
            self.assertEqual(lpe_query.build_request(bpy.context, self.area, self.region)['visibility'], 'RENDER')
            for mode, expected in (('VIEWPORT', False), ('RENDER', True)):
                props.visibility = mode
                job = lpe_query.build_request(bpy.context, self.area, self.region)
                self.assertEqual(job['visibility'], mode)
                runtime.launch_cpu(bpy.context, job)
                self.assertEqual(runtime.process.wait(timeout=60), 0,
                                 (Path(runtime.folder.name) / 'worker.log').read_text(errors='replace'))
                runtime.read_preview()
                self.assertTrue(runtime.meta['done'])
                self.assertEqual(any(v[1] == self.card.name for row in runtime.meta['rows'] for v in row['path']),
                                 expected)
                runtime.stop()
        self.assertTrue(self.card.hide_get(view_layer=self.layer))

    def test_retained_query_binds_original_objects_and_materials(self):
        runtime = lpe_query._runtime
        runtime.clear(False)
        self.addCleanup(runtime.clear, False)
        job = dict(scene=self.scene.name, layer=self.layer.name, samples=2, threads=1, limit=6,
                   frame_size=(32, 32), rect=(15, 15, 2, 2), visibility='RENDER')
        runtime.launch_cpu(bpy.context, job)
        self.assertEqual(runtime.process.wait(timeout=60), 0)
        runtime.clear()
        options = dict(index=0, serial=runtime.serial, version=runtime.meta['version'])
        self.assertEqual(runtime.meta['rows'][0]['path'][0][1], self.card.name)
        material = self.card.data.materials[0]
        old_object, old_material = self.card.name, material.name
        self.card.name = 'Renamed emitter'
        material.name = 'Renamed material'
        self.scene.collection.objects.link(bpy.data.objects.new(old_object, None))
        bpy.data.materials.new(old_material)
        for by_material, node_type, original in ((False, 'LPENodeObject', self.card),
                                                 (True, 'LPENodeMaterial', material)):
            self.assertEqual(bpy.ops.cycles.query_add(material=by_material, **options), {'FINISHED'})
            node = next(n for n in self.layer.lpe_node_tree.nodes if n.bl_idname == node_type)
            self.assertEqual(lpe_query.item_socket(node).default_value, original)
        bpy.data.objects.remove(self.card, do_unlink=True)
        self.assertEqual(bpy.ops.cycles.query_add(material=False, **options), {'CANCELLED'})

    def test_retained_query_rejects_same_name_destination(self):
        runtime = lpe_query._runtime
        runtime.clear(False)
        self.addCleanup(runtime.clear, False)
        job = dict(scene=self.scene.name, layer=self.layer.name, samples=2, threads=1, limit=6,
                   frame_size=(32, 32), rect=(15, 15, 2, 2), visibility='RENDER')
        runtime.launch_cpu(bpy.context, job)
        self.assertEqual(runtime.process.wait(timeout=60), 0)
        runtime.clear()
        options = dict(index=0, serial=runtime.serial, version=runtime.meta['version'])
        self.layer.name = 'Original'
        replacement = self.scene.view_layers.new(job['layer'])
        self.assertEqual(bpy.ops.cycles.query_add(**options), {'CANCELLED'})
        self.assertIsNone(replacement.lpe_node_tree)
        self.scene.name = 'Original'
        other = bpy.data.scenes.new(job['scene'])
        other.view_layers[0].name = job['layer']
        with bpy.context.temp_override(scene=other, view_layer=other.view_layers[0]):
            self.assertEqual(bpy.ops.cycles.query_add(**options), {'CANCELLED'})
            self.assertIsNone(other.view_layers[0].lpe_node_tree)

    def test_query_display_white_balance(self):
        import OpenImageIO as oiio
        scene = self.scene
        scene.render.resolution_x = scene.render.resolution_y = 32
        scene.render.resolution_percentage = 100
        scene.cycles.samples = 1
        scene.render.use_compositing = False
        scene.render.dither_intensity = 0
        scene.render.threads_mode, scene.render.threads = 'FIXED', 2
        scene.view_settings.view_transform = 'Standard'
        scene.view_settings.white_balance_temperature = 2500
        material = self.card.data.materials[0]
        emission = next(n for n in material.node_tree.nodes if n.type == 'EMISSION')
        emission.inputs['Color'].default_value = (.4, .4, .4, 1)
        scene.render.filepath = str(Path(self.folder.name) / 'grey.png')
        bpy.ops.render.render()
        self.area.type = 'IMAGE_EDITOR'
        self.area.spaces.active.image = bpy.data.images['Render Result']
        region = next(r for r in self.area.regions if r.type == 'WINDOW')
        runtime = lpe_query._runtime
        runtime.clear(False)
        self.addCleanup(runtime.clear, False)
        runtime.target = lpe_query.target_id(bpy.context.window, self.area, region)
        runtime.rect = ((.45, .45), (.55, .55))
        lpe_query.settings(bpy.context).samples = 1
        job = dict(rect=(0, 0, 1, 1), layer=self.layer.name)
        for enabled in (False, True):
            scene.view_settings.use_white_balance = enabled
            lpe_query.tick()
            self.assertTrue(runtime.pending, runtime.message)
            runtime.pending = time.monotonic() - .01
            lpe_query.tick()
            self.assertIsNotNone(runtime.process, runtime.message)
            self.assertEqual(runtime.process.wait(timeout=60), 0)
            with np.load(runtime.request['output']) as packet:
                query_rgb = packet['images'][0, 1, 1, :3] / 255
            lpe_query.tick()
            bpy.ops.render.render(write_still=True)
            with closing(oiio.ImageInput.open(scene.render.filepath)) as image:
                rendered = np.asarray(image.read_image())[16, 16, :3]
            np.testing.assert_allclose(query_rgb, rendered, atol=1.1 / 255)
            film = lpe_query_worker.QueryFilm(job, scene)
            source = np.full((1, 3), .4, dtype=np.float32)
            preview = film.preview(source)[0, 0, :3] / 255
            np.testing.assert_allclose(preview, rendered, atol=1.1 / 255)
            np.testing.assert_array_equal(source, np.full_like(source, .4))

    def test_query_render_result_eye(self):
        import OpenImageIO as oiio
        scene = self.scene
        render = scene.render
        render.resolution_x = render.resolution_y = 32
        render.resolution_percentage = 100
        render.use_compositing = False
        render.use_multiview = True
        render.image_settings.views_format = 'INDIVIDUAL'
        scene.cycles.samples = 2
        left = scene.camera
        left.name = 'Shot_L'
        bpy.ops.object.camera_add(location=(10, 0, 5))
        right = bpy.context.object
        right.name = 'Shot_R'
        runtime = lpe_query._runtime
        runtime.clear(False)
        self.addCleanup(runtime.clear, False)
        self.card.scale *= .12
        for mode in ('MULTIVIEW', 'STEREO_3D'):
            render.views_format = mode
            for view, suffix in zip(render.views, ('_L', '_R')):
                if mode == 'MULTIVIEW':
                    view.camera_suffix = suffix
                view.file_suffix = suffix
            if mode == 'MULTIVIEW':
                scene.camera = right
            else:
                scene.camera = left
                left.data.stereo.interocular_distance = 2
                left.data.stereo.convergence_mode = 'PARALLEL'
                left.data.stereo.pivot = 'CENTER'
                self.card.location.x = -1
            render.filepath = str(Path(self.folder.name) / (mode + '.png'))
            bpy.ops.render.render(write_still=True)
            self.area.type = 'IMAGE_EDITOR'
            space = self.area.spaces.active
            space.image = bpy.data.images['Render Result']
            region = next(r for r in self.area.regions if r.type == 'WINDOW')
            runtime.rect = ((.46, .46), (.54, .54))
            with bpy.context.temp_override(area=self.area, region=region):
                for view, suffix, expected in (('left', '_L', True), ('right', '_R', False)):
                    image_path = str(Path(self.folder.name) / (mode + suffix + '.png'))
                    with closing(oiio.ImageInput.open(image_path)) as image:
                        self.assertEqual(np.asarray(image.read_image())[16, 16, 0] > .5, expected)
                    if view == 'right':
                        # The editor's eye index is read-only in RNA. Put the right eye first
                        # in a real Render Result to exercise selection through the editor.
                        render.views['left'].use = False
                        bpy.ops.render.render()
                    job = lpe_query.build_request(bpy.context, self.area, region)
                    self.assertEqual(job['render_view'], view)
                    spec = dict(job, samples=2, threads=1)
                    runtime.launch_cpu(bpy.context, spec)
                    self.assertEqual(runtime.process.wait(timeout=60), 0,
                                     (Path(runtime.folder.name) / 'worker.log').read_text(errors='replace'))
                    runtime.read_preview()
                    self.assertEqual(runtime.meta['samples'][0], 2)
                    self.assertEqual(any(v[1] == self.card.name for row in runtime.meta['rows']
                                         for v in row['path']), expected, (mode, view))
                    runtime.stop()
                    if mode == 'MULTIVIEW' and view == 'left':
                        render.views['left'].camera_suffix = '_R'
                        changed = lpe_query.build_request(bpy.context, self.area, region)
                        self.assertGreater(changed['visibility_revision'], job['visibility_revision'])
                        self.assertIsNone(runtime.snapshot)
                        render.views['left'].camera_suffix = '_L'
            runtime.clear(False)
            render.views['left'].use = True

    def test_resident_session_matches_requested_visibility(self):
        ctx = bpy.context
        key = lpe_query.target_id(ctx.window, self.area, self.region)
        self.space.shading.type = 'RENDERED'
        self.space.shading.use_scene_world_render = self.space.shading.use_scene_lights_render = True
        owner = 7
        engine._query_viewports[key] = owner, self.scene.session_uid, self.layer.name, 2
        self.addCleanup(engine._query_viewports.pop, key, None)
        prior = lpe_query._runtime.target
        self.addCleanup(setattr, lpe_query._runtime, 'target', prior)
        lpe_query._runtime.target = key
        with ctx.temp_override(area=self.area, region=self.region):
            job = dict(scene=self.scene.name, layer=self.layer.name, view={},
                       frame_size=lpe_query.viewport_resolution(ctx, self.region))
            def check(visibility, expected):
                self.layer.update()
                self.assertEqual(lpe_query.compatible_viewport(ctx, dict(job, visibility=visibility)), expected)
            self.card.hide_set(True, view_layer=self.layer)
            check('VIEWPORT', owner)
            check('RENDER', None)
            self.group.hide_render = True
            check('RENDER', owner)
            self.card.hide_set(False, view_layer=self.layer)
            check('VIEWPORT', owner)
            check('RENDER', None)
            self.group.hide_render = False
            check('RENDER', owner)
            self.scene.render.use_motion_blur = True
            check('RENDER', None)
            check('VIEWPORT', None)
            self.layer.use_motion_blur = False
            check('VIEWPORT', owner)
            self.scene.render.use_motion_blur = False
            self.space.region_3d.view_perspective = 'PERSP'
            self.scene.camera.data.dof.use_dof = True
            lpe_query._runtime.rect = ((.45, .45), (.55, .55))
            job = lpe_query.build_request(ctx, self.area, self.region)
            check('VIEWPORT', None)

    def test_switch_running_query_keeps_region(self):
        runtime = lpe_query._runtime
        runtime.clear(False)
        self.addCleanup(runtime.clear, False)
        self.scene.render.resolution_x = self.scene.render.resolution_y = 32
        self.scene.render.resolution_percentage = 100
        self.scene.render.threads_mode, self.scene.render.threads = 'FIXED', 2
        self.card.hide_set(True, view_layer=self.layer)
        self.layer.update()
        self.sample('RENDER')
        self.area.type = 'IMAGE_EDITOR'
        self.area.spaces.active.image = bpy.data.images['Render Result']
        region = next(r for r in self.area.regions if r.type == 'WINDOW')
        runtime.target = lpe_query.target_id(bpy.context.window, self.area, region)
        runtime.rect = ((.25, .25), (.75, .75))
        props = lpe_query.settings(bpy.context)
        props.device, props.visibility, props.samples = 'CPU', 'VIEWPORT', 65536
        def start_pending():
            lpe_query.tick()
            self.assertTrue(runtime.pending, runtime.message)
            runtime.pending = time.monotonic() - .01
            lpe_query.tick()
            self.assertIsNotNone(runtime.process, runtime.message)
        start_pending()
        first, rect = runtime.process, runtime.request['rect']
        self.assertIsNone(first.poll())
        props.visibility, props.samples = 'RENDER', 1
        start_pending()
        self.assertIsNotNone(first.poll())
        self.assertEqual(runtime.request['rect'], rect)
        self.assertEqual(runtime.process.wait(timeout=60), 0)
        lpe_query.tick()
        self.assertTrue(runtime.meta['done'])
        self.assertTrue(any(v[1] == self.card.name for row in runtime.meta['rows'] for v in row['path']))

    def test_published_gpu_sequence_retains_results_after_visibility_edit(self):
        from unittest.mock import Mock
        runtime = lpe_query._runtime
        runtime.clear(False)
        self.addCleanup(runtime.clear, False)
        self.space.shading.type = 'RENDERED'
        runtime.target = lpe_query.target_id(bpy.context.window, self.area, self.region)
        runtime.rect = ((.25, .25), (.75, .75))
        props = lpe_query.settings(bpy.context)
        props.device, props.visibility = 'GPU', 'RENDER'
        with bpy.context.temp_override(area=self.area, region=self.region):
            job = lpe_query.build_request(bpy.context, self.area, self.region)
        runtime.request = job
        runtime.signature = (json.dumps(job), self.scene.frame_current_final, runtime.scene_revision)
        runtime.gpu = Mock(revision=5)
        runtime.meta = dict(version=4, done=False, rows=[])
        self.card.hide_set(True, view_layer=self.layer)
        self.layer.update()
        runtime.visibility_dirty = True
        lpe_query.tick()
        self.assertTrue(runtime.stopped)
        self.assertEqual(runtime.message, 'Unfinished')
        self.assertEqual(runtime.meta['version'], 4)

    def test_every_selected_pixel_is_sampled(self):
        for rect in ((63, 8, 4, 3), (64, 112, 4, 3), (60, 8, 3, 3), (125, 7, 1, 1),
                     (1919, 1079, 1, 1)):
            with self.subTest(rect=rect):
                self.sample('RENDER', rect=rect, size=(1920, 1080))
        for size in (640, 1080, 1920, 2160, 3840):
            for edge in range(size + 1):
                ratio = lpe_query_worker.pixel_border(edge, size)
                self.assertEqual(int(np.float32(ratio * size)), edge)

    def test_render_result_region_intersection(self):
        self.sample('RENDER')
        self.area.type = 'IMAGE_EDITOR'
        self.area.spaces.active.image = bpy.data.images['Render Result']
        region = next(r for r in self.area.regions if r.type == 'WINDOW')
        r = self.scene.render
        r.use_border, r.use_crop_to_border = True, False
        r.border_min_x = r.border_min_y = .25
        r.border_max_x = r.border_max_y = .75
        rt = lpe_query._runtime
        rt.clear(False)
        self.addCleanup(rt.clear, False)
        rt.target = lpe_query.target_id(bpy.context.window, self.area, region)
        rt.rect = ((.125, .25), (.375, .75))
        with bpy.context.temp_override(area=self.area, region=region):
            job = lpe_query.build_request(bpy.context, self.area, region)
            self.assertEqual(job['rect'], (16, 16, 8, 32))
            self.assertTrue(job['clipped_to_render_region'])
            self.assertIn(self.card.name, self.sample('RENDER', rect=job['rect']))
            # Restore scene border after sample() used it for its private render.
            r.use_crop_to_border = True
            r.border_min_x = r.border_min_y = .25
            r.border_max_x = r.border_max_y = .75
            rt.rect = ((0, 0), (1, 1))
            job = lpe_query.build_request(bpy.context, self.area, region)
            self.assertEqual(job['rect'], (16, 16, 32, 32))
            self.assertNotIn('clipped_to_render_region', job)
            r.use_crop_to_border = False
            rt.rect = ((0, 0), (.125, .125))
            lpe_query.tick()
            rt.pending = time.monotonic() - .01
            lpe_query.tick()
            self.assertEqual(rt.message, 'Selection is outside the render region')
            self.assertFalse(rt.process or rt.gpu or rt.pending)


if __name__ == '__main__':
    unittest.main(argv=[__file__])
