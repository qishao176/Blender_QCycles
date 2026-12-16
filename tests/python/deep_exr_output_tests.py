# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: Apache-2.0

import math
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import bpy
import OpenImageIO as oiio


class DeepExrOutputTests(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        self._temporary_directory = tempfile.TemporaryDirectory()
        self.output_root = Path(self._temporary_directory.name)
        self.scene, self.file_output = self._create_scene()

    def tearDown(self):
        self._temporary_directory.cleanup()

    def _create_scene(self):
        scene = bpy.context.scene
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = 16
        scene.cycles.seed = 0
        scene.cycles.use_denoising = False
        scene.render.resolution_x = 16
        scene.render.resolution_y = 16
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = "PNG"

        bpy.ops.object.camera_add(location=(0.0, 0.0, 5.0))
        camera = bpy.context.object
        camera.data.lens = 50.0
        scene.camera = camera

        bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=1.4)
        sphere = bpy.context.object
        sphere.name = "DeepSurface"
        material = bpy.data.materials.new("DeepSurface")
        material.diffuse_color = (0.8, 0.2, 0.1, 1.0)
        sphere.data.materials.append(material)

        bpy.ops.object.light_add(type="AREA", location=(2.0, 2.0, 4.0))
        bpy.context.object.data.energy = 500.0
        bpy.context.object.data.shape = "DISK"
        bpy.context.object.data.size = 4.0

        scene.use_nodes = True
        node_tree = bpy.data.node_groups.new("DeepPrecedenceCompositor", "CompositorNodeTree")
        scene.compositing_node_group = node_tree
        node_tree.nodes.clear()

        render_layers = node_tree.nodes.new("CompositorNodeRLayers")
        file_output = node_tree.nodes.new("CompositorNodeOutputFile")
        file_output.format.media_type = "DEEP_EXR"
        file_output.format.color_mode = "RGBA"
        file_output.format.color_depth = "32"
        file_output.format.deep_merge_tolerance = 0.0
        file_output.format.deep_alpha_merge_tolerance = 0.0
        item = file_output.file_output_items.new("RGBA", "Deep")
        node_tree.links.new(render_layers.outputs["Image"], file_output.inputs[item.name])

        node_tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        group_output = node_tree.nodes.new("NodeGroupOutput")
        node_tree.links.new(render_layers.outputs["Image"], group_output.inputs[0])
        return scene, file_output

    def _render_deep(self, name, scene_tolerance, color_depth="32", node_tolerance=0.0):
        output_directory = self.output_root / name
        if output_directory.exists():
            shutil.rmtree(output_directory)
        output_directory.mkdir(parents=True)

        self.file_output.directory = str(output_directory)
        self.file_output.format.color_depth = color_depth
        self.file_output.format.deep_merge_tolerance = node_tolerance
        self.file_output.format.deep_alpha_merge_tolerance = node_tolerance
        image_settings = self.scene.render.image_settings
        image_settings.deep_merge_tolerance = scene_tolerance
        image_settings.deep_alpha_merge_tolerance = scene_tolerance
        bpy.ops.render.render()

        paths = sorted(output_directory.rglob("*.exr"))
        self.assertEqual(len(paths), 1, f"Expected one Deep EXR in {output_directory}")
        return paths[0]

    def _render_sample_counts(self, name, scene_tolerance, node_tolerance=0.0):
        path = self._render_deep(name, scene_tolerance, node_tolerance=node_tolerance)
        return self._sample_counts(path)

    def _sample_counts(self, path):
        image_input = oiio.ImageInput.open(str(path))
        self.assertIsNotNone(image_input, f"Unable to open {path}")
        try:
            spec = image_input.spec()
            self.assertTrue(spec.deep, f"Expected a Deep EXR: {path}")
            deep_data = image_input.read_native_deep_image()
            return [deep_data.samples(index) for index in range(spec.width * spec.height)]
        finally:
            image_input.close()

    def test_png_and_deep_item_overrides(self):
        node = self.file_output
        node.format.media_type = 'IMAGE'
        node.format.file_format = 'PNG'
        node.directory = str(self.output_root)
        node.file_name = 'mixed_'
        deep = node.file_output_items['Deep']
        deep.override_node_format = True
        deep.format.file_format = 'DEEP_EXR'
        deep.format.color_depth = '32'
        color = node.file_output_items.new('RGBA', 'Color')
        color.override_node_format = True
        color.format.file_format = 'PNG'
        tree = self.scene.compositing_node_group
        tree.links.new(tree.nodes['Render Layers'].outputs['Image'], node.inputs[color.name])
        bpy.ops.render.render()
        self.assertEqual(len(list(self.output_root.glob('*.png'))), 1)
        deep_path, = self.output_root.glob('*.exr')
        image = oiio.ImageInput.open(str(deep_path))
        try:
            self.assertTrue(image.spec().deep)
            data = image.read_native_deep_image()
            self.assertTrue(any(data.samples(i) for i in range(image.spec().width * image.spec().height)))
        finally:
            image.close()

        # Run Compositor may refresh flat outputs but never re-export cached Deep samples.
        flat_path, = self.output_root.glob('*.png')
        flat_path.unlink()
        os.utime(deep_path, (100, 100))
        timestamp = deep_path.stat().st_mtime_ns
        bpy.ops.node.compositor_run()
        self.assertTrue(flat_path.is_file())
        self.assertEqual(deep_path.stat().st_mtime_ns, timestamp)
        deep_path.unlink()
        bpy.ops.node.compositor_run()
        self.assertFalse(deep_path.exists())

    def test_saving_render_result_keeps_deep_output(self):
        scene = self.scene
        scene.render.use_compositing = False
        scene.render.image_settings.file_format = 'DEEP_EXR'
        target = self.output_root / 'render.exr'
        scene.render.filepath = str(target)
        bpy.ops.render.render(write_still=True)
        image = oiio.ImageInput.open(str(target))
        self.assertIsNotNone(image)
        try:
            self.assertTrue(image.spec().deep)
        finally:
            image.close()
        original = target.read_bytes()
        result = bpy.data.images['Render Result']
        result.save_render(str(target), scene=scene)
        self.assertEqual(target.read_bytes(), original)
        copy = self.output_root / 'copy.exr'
        result.save_render(str(copy), scene=scene)
        self.assertFalse(copy.exists())

    def test_interrupted_deep_replacement_keeps_completed_frame(self):
        scene = self.scene
        scene.render.use_compositing = False
        scene.cycles.samples = 1
        scene.render.image_settings.file_format = 'DEEP_EXR'
        target = self.output_root / 'frame.exr'
        scene.render.filepath = str(target)
        bpy.ops.render.render(write_still=True)
        original = target.read_bytes()
        counts = self._sample_counts(target)
        self.assertGreater(sum(counts), 0)

        # Many short scanlines give the monitor time to interrupt the real writer.
        scene.render.resolution_x, scene.render.resolution_y = 64, 4096
        snapshot = self.output_root / 'replace.blend'
        bpy.ops.wm.save_as_mainfile(filepath=str(snapshot), copy=True)
        command = [bpy.app.binary_path, '-b', str(snapshot), '-t', '2', '--python-exit-code', '1',
                   '--python-expr', 'import bpy; bpy.ops.render.render(write_still=True)']
        with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT) as worker:
            try:
                deadline = time.monotonic() + 90
                while time.monotonic() < deadline and worker.poll() is None:
                    partials = self.output_root.glob('.blender-deep-*.tmp')
                    if target.stat().st_size != len(original) or any(p.stat().st_size for p in partials):
                        worker.terminate()
                        break
                    time.sleep(.001)
                else:
                    self.fail('Could not interrupt the Deep writer during scanline output')
                self.assertNotEqual(worker.wait(timeout=15), 0)
            finally:
                if worker.poll() is None:
                    worker.kill()
                    worker.wait()
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(self._sample_counts(target), counts)
        # A normal retry publishes a full replacement alongside any abandoned staging file.
        scene.render.resolution_x = scene.render.resolution_y = 32
        bpy.ops.render.render(write_still=True)
        self.assertEqual(len(self._sample_counts(target)), 32 * 32)

    def test_deep_publish_failure_preserves_destination_directory(self):
        self.scene.render.use_compositing = False
        self.scene.render.image_settings.file_format = 'DEEP_EXR'
        target = self.output_root / 'frame.exr'
        target.mkdir()
        self.scene.render.filepath = str(target)
        # The suite runs with --debug-exit-on-error. Exercise the expected I/O error in
        # a normal background process so the render operator can return its report.
        snapshot = self.output_root / 'fail.blend'
        bpy.ops.wm.save_as_mainfile(filepath=str(snapshot), copy=True)
        result = subprocess.run([bpy.app.binary_path, '-b', str(snapshot), '-t', '2',
                                 '--python-exit-code', '1', '--python-expr',
                                 'import bpy; bpy.ops.render.render(write_still=True)'],
                                capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b'Failed to write Deep EXR', result.stdout + result.stderr)
        self.assertTrue(target.is_dir())
        self.assertEqual(set(self.output_root.iterdir()), {snapshot, target})

    def test_skipped_direct_deep_preserves_files_and_write_callbacks(self):
        scene = self.scene
        scene.render.use_compositing = False
        scene.render.image_settings.file_format = 'DEEP_EXR'
        scene.render.filepath = str(self.output_root / 'still.exr')
        callbacks = []

        def written(scene):
            callbacks.append(scene.frame_current)

        bpy.app.handlers.render_write.append(written)
        self.addCleanup(bpy.app.handlers.render_write.remove, written)
        # Prime the same render with a successful Deep write.
        bpy.ops.render.render(write_still=True)
        target = Path(scene.render.filepath)
        original = target.read_bytes()
        self.assertEqual(callbacks, [scene.frame_current])
        callbacks.clear()
        scene.render.engine = 'BLENDER_WORKBENCH'
        bpy.ops.render.render(write_still=True)
        self.assertEqual(target.read_bytes(), original)
        target.unlink()
        bpy.ops.render.render(write_still=True)
        self.assertFalse(target.exists())

        # The Cycles scene engine setting also applies to frames produced entirely by the VSE.
        scene.render.engine = 'CYCLES'
        editor = scene.sequence_editor_create()
        editor.strips.new_effect('Red', 'COLOR', 1, 1, length=2).color = (1, 0, 0)
        scene.frame_start, scene.frame_end = 1, 2
        scene.render.filepath = str(self.output_root / 'strip_')
        scene.render.use_placeholder = True
        scene.render.use_overwrite = True
        existing = Path(scene.render.frame_path(frame=1))
        existing.write_bytes(original)
        bpy.ops.render.render(animation=True)
        self.assertEqual(existing.read_bytes(), original)
        self.assertFalse(Path(scene.render.frame_path(frame=2)).exists())
        self.assertEqual(callbacks, [])

    def test_cancelled_deep_animation_keeps_existing_target(self):
        class CancelRender(bpy.types.RenderEngine):
            bl_idname = 'DEEP_CANCEL_TEST'
            bl_label = 'Deep cancellation test'

            def render(self, depsgraph):
                self.report({'ERROR'}, 'Frame failed before producing samples')

        bpy.utils.register_class(CancelRender)
        self.addCleanup(bpy.utils.unregister_class, CancelRender)
        scene = self.scene
        scene.render.engine = CancelRender.bl_idname
        scene.render.use_compositing = False
        scene.render.image_settings.file_format = 'DEEP_EXR'
        scene.frame_start = scene.frame_end = 1
        scene.render.filepath = str(self.output_root / 'aborted_')
        scene.render.use_placeholder = scene.render.use_overwrite = True
        path = Path(scene.render.frame_path(frame=1))
        # A pre-existing empty file may be another process's placeholder.
        path.touch()
        with self.assertRaisesRegex(RuntimeError, 'Frame failed before producing samples'):
            bpy.ops.render.render(animation=True)
        self.assertEqual(path.read_bytes(), b'')

    def test_flat_file_output_animation_writes_each_frame(self):
        scene, node = self.scene, self.file_output
        scene.frame_start, scene.frame_end = 1, 2
        scene.render.filepath = str(self.output_root / 'beauty_')
        node.directory = str(self.output_root / 'files')
        node.file_name = 'flat_'
        node.format.media_type = 'IMAGE'
        node.format.file_format = 'PNG'
        bpy.ops.render.render(animation=True)
        self.assertEqual({p.name for p in Path(node.directory).iterdir()},
                         {'flat_Deep0001.png', 'flat_Deep0002.png'})

    def test_render_region_coordinates_and_display_window(self):
        scene = self.scene
        scene.render.resolution_x = scene.render.resolution_y = 80
        scene.render.use_border = True
        scene.render.border_min_x, scene.render.border_max_x = 0.5, 0.75
        scene.render.border_min_y, scene.render.border_max_y = 0.25, 0.625
        scene.render.image_settings.file_format = 'DEEP_EXR'
        scene.render.image_settings.color_depth = '32'
        scene.cycles.samples = 4
        scene.camera.data.type = 'ORTHO'
        scene.camera.data.ortho_scale = 8
        scene.objects['DeepSurface'].hide_render = True
        bpy.ops.mesh.primitive_plane_add(size=100)
        bpy.ops.mesh.primitive_plane_add(size=100, location=(0, 50, 1))
        self._emissive_layer(scene.view_layers[0], (0, 1, 0))

        for simple in (True, False):
            scene.cycles.deep_simple_mode = simple
            scene.cycles.use_auto_tile = not simple
            scene.cycles.tile_size = 8
            if not simple:
                scene.view_layers[0].use_pass_emit = True
                tree = scene.compositing_node_group
                item = self.file_output.file_output_items.new('RGBA', 'Emission')
                tree.links.new(tree.nodes['Render Layers'].outputs['Emission'],
                               self.file_output.inputs[item.name])
            for crop in (True, False):
                with self.subTest(simple=simple, crop=crop):
                    scene.render.use_crop_to_border = crop
                    name = f'border_{simple}_{crop}'
                    direct = self.output_root / (name + '.exr')
                    scene.render.filepath = str(direct)
                    composited = self._render_deep(name, 0)
                    for path in (direct, composited):
                        reader = oiio.ImageInput.open(str(path))
                        self.assertIsNotNone(reader, str(path))
                        try:
                            spec = reader.spec()
                            self.assertTrue(spec.deep)
                            self.assertEqual((spec.width, spec.height), (20, 30))
                            self.assertEqual((spec.x, spec.y), (0, 0) if crop else (40, 30))
                            self.assertEqual((spec.full_width, spec.full_height),
                                             (20, 30) if crop else (80, 80))
                            samples = reader.read_native_deep_image()
                            self.assertTrue(all(samples.samples(i) for i in range(20 * 30)))
                            # The nearer plane covers only the upper half of the camera frame.
                            for row, expected_z in ((2, 4), (27, 5)):
                                pixel = row * 20 + 10
                                self.assertAlmostEqual(samples.deep_value(pixel, spec.channelindex('Z'), 0),
                                                       expected_z, places=3)
                                if not simple and path == composited:
                                    green = spec.channelindex('Emission.G')
                                    self.assertNotEqual(green, -1)
                                    self.assertAlmostEqual(samples.deep_value(pixel, green, 0), 1, places=3)
                        finally:
                            reader.close()

    def test_write_errors_reach_render_operator(self):
        blocker = self.output_root / 'regular_file'
        blocker.touch()
        self.file_output.directory = str(blocker)
        with self.assertRaisesRegex(RuntimeError, 'Failed to write Deep EXR.*regular_file'):
            bpy.ops.render.render()

        # Standalone execution skips this node before any write attempt.
        self.assertEqual(bpy.ops.node.compositor_run(), {'FINISHED'})

        self.scene.render.use_compositing = False
        self.scene.render.image_settings.file_format = 'DEEP_EXR'
        self.scene.render.filepath = str(blocker / 'result.exr')
        with self.assertRaisesRegex(RuntimeError, 'Failed to write Deep EXR.*regular_file'):
            bpy.ops.render.render(write_still=True)

    def test_zero_depth_tolerance_preserves_close_surfaces_in_direct_output(self):
        scene = self.scene
        scene.render.image_settings.file_format = 'DEEP_EXR'
        scene.camera.data.type = 'ORTHO'
        scene.camera.data.ortho_scale = 3
        scene.objects['DeepSurface'].hide_render = True
        material = bpy.data.materials.new('Half transparent')
        material.use_nodes = True
        tree = material.node_tree
        mix = tree.nodes.new('ShaderNodeMixShader')
        mix.inputs[0].default_value = 0.5
        tree.links.new(tree.nodes.new('ShaderNodeBsdfTransparent').outputs[0], mix.inputs[1])
        tree.links.new(tree.nodes.new('ShaderNodeEmission').outputs[0], mix.inputs[2])
        tree.links.new(mix.outputs[0], tree.nodes['Material Output'].inputs['Surface'])
        for z in (1.0, 1.005, 1.01):
            bpy.ops.mesh.primitive_plane_add(size=5, location=(0, 0, z))
            bpy.context.object.data.materials.append(material)

        for simple, alpha in ((True, 0.01), (False, 1.0)):
            with self.subTest(simple=simple):
                scene.cycles.deep_simple_mode = simple
                direct = self.output_root / f'direct_{simple}.exr'
                composited = self.output_root / f'composited_{simple}'
                scene.render.filepath = str(direct)
                self.file_output.directory = str(composited)
                for fmt in (scene.render.image_settings, self.file_output.format):
                    fmt.color_depth = '32'
                    fmt.deep_merge_tolerance = 0.0
                    fmt.deep_alpha_merge_tolerance = alpha
                bpy.ops.render.render(write_still=True)
                (node_file,) = composited.glob('*.exr')
                counts = self._sample_counts(node_file)
                self.assertGreater(min(counts), 1)
                self.assertEqual(self._sample_counts(direct), counts)

    def test_deep_format_switch_preserves_zero_tolerances(self):
        for fmt in (self.scene.render.image_settings, self.file_output.format):
            fmt.file_format = 'DEEP_EXR'
            fmt.deep_merge_tolerance = fmt.deep_alpha_merge_tolerance = 0.0
            fmt.file_format = 'PNG'
            fmt.file_format = 'DEEP_EXR'
            self.assertEqual((fmt.deep_merge_tolerance, fmt.deep_alpha_merge_tolerance), (0.0, 0.0))

    def test_deep_node_settings_override_scene_defaults_when_local(self):
        unmerged_counts = self._render_sample_counts("scene_unmerged", 0.0)
        scene_merged_counts = self._render_sample_counts("scene_merged", 1.0)

        self.assertTrue(
            any(count > 1 for count in unmerged_counts),
            "The generated scene must exercise pixels with multiple Deep samples",
        )
        self.assertEqual(
            scene_merged_counts,
            unmerged_counts,
            "A compositor node's local merge settings must own its Deep EXR output",
        )

    def test_deep_node_merge_is_not_reapplied_by_matching_scene_tolerance(self):
        node_only_counts = self._render_sample_counts("node_merge_only", 0.0, node_tolerance=0.1)
        matching_scene_counts = self._render_sample_counts(
            "node_and_scene_merge", 0.1, node_tolerance=0.1
        )

        self.assertEqual(
            matching_scene_counts,
            node_only_counts,
            "A compositor node's merge policy must be applied exactly once",
        )

    def test_unmapped_deep_file_output_does_not_write_fallback_layer(self):
        output_directory = self.output_root / "unmapped"
        output_directory.mkdir(parents=True)
        self.file_output.directory = str(output_directory)

        node_tree = self.scene.compositing_node_group
        for input_socket in self.file_output.inputs:
            for link in list(input_socket.links):
                node_tree.links.remove(link)

        bpy.ops.render.render()

        self.assertEqual(
            list(output_directory.rglob("*.exr")),
            [],
            "An unmapped Deep File Output must not write fallback view-layer data",
        )

    def _center_samples(self, path, channels):
        image = oiio.ImageInput.open(str(path))
        self.assertIsNotNone(image, str(path))
        try:
            spec = image.spec()
            self.assertTrue(spec.deep)
            data = image.read_native_deep_image()
            pixel = spec.width * (spec.height // 2) + spec.width // 2
            indices = [spec.channelindex(name) for name in channels]
            self.assertNotIn(-1, indices, spec.channelnames)
            return [
                tuple(data.deep_value(pixel, channel, i) for channel in indices)
                for i in range(data.samples(pixel))
            ]
        finally:
            image.close()

    def _emissive_layer(self, layer, color):
        material = bpy.data.materials.new("Emission override")
        material.use_nodes = True
        emission = material.node_tree.nodes.new("ShaderNodeEmission")
        emission.inputs["Color"].default_value = (*color, 1)
        material.node_tree.links.new(emission.outputs[0], material.node_tree.nodes["Material Output"].inputs["Surface"])
        layer.material_override = material

    def test_disabled_layer_and_muted_inputs(self):
        self.scene.render.use_persistent_data = True
        tree = self.scene.compositing_node_group
        layer = self.scene.view_layers.new("Green")
        self._emissive_layer(layer, (0, 1, 0))
        source = tree.nodes.new("CompositorNodeRLayers")
        source.scene = self.scene
        source.layer = layer.name
        output = tree.nodes.new("CompositorNodeOutputFile")
        output.format.media_type = "DEEP_EXR"
        color = output.file_output_items.new("RGBA", "Green")
        color_link = tree.links.new(source.outputs["Image"], output.inputs[color.name])

        self.file_output.directory = str(self.output_root / "original")
        destination = self.output_root / "disabled"
        output.directory = str(destination)
        layer.use = False
        bpy.ops.render.render()
        self.assertEqual(len(list((self.output_root / "original").rglob("*.exr"))), 1)
        self.assertFalse(list(destination.rglob("*.exr")))

        layer.use = True
        color_link.is_muted = True
        bpy.ops.render.render()
        self.assertFalse(list(destination.rglob("*.exr")))
        alpha = output.file_output_items.new("FLOAT", "Opacity")
        tree.links.new(source.outputs["Alpha"], output.inputs[alpha.name])
        bpy.ops.render.render()
        path, = destination.rglob("*.exr")
        image = oiio.ImageInput.open(str(path))
        self.assertIsNotNone(image)
        try:
            self.assertEqual(set(image.spec().channelnames), {"A", "Z", "ZBack"})
        finally:
            image.close()

        # Re-fetch the link after editing the socket collection.
        output.inputs["Green"].links[0].is_muted = False
        bpy.ops.render.render()
        samples = self._center_samples(path, ("Green.R", "Green.G", "Green.B", "Opacity.A"))
        self.assertTrue(any(g > 0.9 and r < 0.01 and b < 0.01 and a > 0.9 for r, g, b, a in samples))

    def test_cross_scene_deep_source_and_main_output(self):
        # Both scenes have the same view-layer name. Only the external layer is green.
        source_scene = bpy.data.scenes.new("External source")
        for obj in self.scene.objects:
            source_scene.collection.objects.link(obj)
        source_scene.camera = self.scene.camera
        source_scene.render.engine = "CYCLES"
        source_scene.render.pixel_aspect_y = 2
        source_scene.cycles.device = "CPU"
        source_scene.cycles.samples = 4
        source_scene.cycles.use_denoising = False
        source_layer = source_scene.view_layers[0]
        source_layer.name = self.scene.view_layers[0].name
        source_layer.use_pass_emit = True
        self._emissive_layer(source_layer, (0, 1, 0))
        self._emissive_layer(self.scene.view_layers[0], (1, 0, 0))
        tree = self.scene.compositing_node_group
        source = next(n for n in tree.nodes if n.bl_idname == "CompositorNodeRLayers")
        source.scene = source_scene
        source.layer = source_layer.name
        item = self.file_output.file_output_items.new("RGBA", "Emission")
        tree.links.new(source.outputs["Emission"], self.file_output.inputs[item.name])
        self.scene.render.image_settings.file_format = "DEEP_EXR"
        main_path = self.output_root / "main.exr"
        self.scene.render.filepath = str(main_path)

        path = self._render_deep("external", 0.0)
        for output, aspect in ((path, 0.5), (main_path, 1.0)):
            image = oiio.ImageInput.open(str(output))
            try:
                self.assertEqual(image.spec().get_float_attribute("PixelAspectRatio"), aspect)
            finally:
                image.close()
        for name in ("Deep", "Emission"):
            samples = self._center_samples(path, [f"{name}.{c}" for c in "RGB"])
            self.assertTrue(any(g > 0.9 and r < 0.01 and b < 0.01 for r, g, b in samples))
        samples = self._center_samples(main_path, ("R", "G", "B"))
        self.assertTrue(any(r > 0.9 and g < 0.01 and b < 0.01 for r, g, b in samples), samples)

    def _animate_with_camera(self, obj):
        self.scene.camera.data.type = "ORTHO"
        self.scene.camera.data.ortho_scale = 1
        for animated in (obj, self.scene.camera):
            center = animated.location.z
            for frame, offset in ((1, -2), (2, 0), (3, 2)):
                animated.location.z = center + offset
                animated.keyframe_insert(data_path="location", frame=frame)
        self.scene.frame_set(2)
        self.scene.render.motion_blur_shutter = 1
        self.scene.render.film_transparent = True
        self.scene.cycles.use_adaptive_sampling = False
        self.scene.cycles.samples = 64
        self.scene.cycles.deep_simple_mode = False

    def test_surface_depth_at_camera_shutter_time(self):
        for obj in list(self.scene.objects):
            if obj != self.scene.camera:
                bpy.data.objects.remove(obj, do_unlink=True)
        bpy.ops.mesh.primitive_plane_add(size=6)
        self._animate_with_camera(bpy.context.object)
        self._emissive_layer(self.scene.view_layers[0], (0, 1, 0))
        for blur, relative, simple in (
            (False, False, False), (True, False, False), (True, True, False), (True, False, True),
        ):
            with self.subTest(blur=blur, relative=relative, simple=simple):
                self.scene.render.use_motion_blur = blur
                self.scene.cycles.use_relative_motion_blur = relative
                self.scene.cycles.deep_simple_mode = simple
                path = self._render_deep(f"surface_{blur}_{relative}_{simple}", 0.0)
                samples = self._center_samples(path, ("Z", "ZBack", "A"))
                surfaces = [(z, back) for z, back, a in samples if a > 0]
                self.assertTrue(surfaces)
                for z, back in surfaces:
                    self.assertAlmostEqual(z, 5, delta=0.001)
                    self.assertAlmostEqual(back, 5, delta=0.001)

    def test_analytic_light_depth_at_camera_shutter_time(self):
        self.scene.objects["DeepSurface"].hide_render = True
        lamp = next(obj for obj in self.scene.objects if obj.type == "LIGHT")
        lamp.location = (0, 0, 0)
        lamp.rotation_euler.x = math.pi
        lamp.visible_camera = True
        self._animate_with_camera(lamp)
        self.scene.render.use_motion_blur = True
        self.scene.cycles.use_relative_motion_blur = True
        path = self._render_deep("lamp_motion", 0.0)
        samples = self._center_samples(path, ("Z", "ZBack", "R"))
        lights = [(z, back) for z, back, emission in samples if emission > 0.01]
        self.assertTrue(lights, samples)
        for z, back in lights:
            self.assertAlmostEqual(z, 5, delta=0.001)
            self.assertAlmostEqual(back, 5, delta=0.001)

    def test_volume_depth_interval_at_camera_shutter_time(self):
        self.scene.objects["DeepSurface"].hide_render = True
        bpy.ops.mesh.primitive_cube_add(size=2)
        volume = bpy.context.object
        material = bpy.data.materials.new("Absorption")
        material.use_nodes = True
        material.node_tree.nodes.clear()
        output = material.node_tree.nodes.new("ShaderNodeOutputMaterial")
        absorption = material.node_tree.nodes.new("ShaderNodeVolumeAbsorption")
        absorption.inputs["Color"].default_value = (0.1, 0.1, 0.1, 1)
        absorption.inputs["Density"].default_value = 0.5
        material.node_tree.links.new(absorption.outputs[0], output.inputs["Volume"])
        volume.data.materials.append(material)
        self._animate_with_camera(volume)
        self.scene.render.use_motion_blur = True
        path = self._render_deep("volume_motion", 0.0)
        samples = self._center_samples(path, ("Z", "ZBack", "A"))
        intervals = [(z, back) for z, back, a in samples if a > 0 and back > z]
        self.assertTrue(intervals, samples)
        self.assertAlmostEqual(min(z for z, back in intervals), 4, delta=0.001)
        self.assertAlmostEqual(max(back for z, back in intervals), 6, delta=0.001)

    def test_deep_exr_codec_defaults_to_zips(self):
        scene_format = self.scene.render.image_settings
        scene_format.file_format = "PNG"
        scene_format.exr_codec = "NONE"
        scene_format.file_format = "DEEP_EXR"
        self.assertEqual(scene_format.exr_codec, "ZIPS")

        file_output = self.scene.compositing_node_group.nodes.new("CompositorNodeOutputFile")
        file_output.format.media_type = "IMAGE"
        file_output.format.file_format = "PNG"
        file_output.format.exr_codec = "NONE"
        file_output.format.file_format = "DEEP_EXR"
        self.assertEqual(file_output.format.exr_codec, "ZIPS")

    def test_default_file_output_can_select_deep_without_media_switch(self):
        file_output = self.scene.compositing_node_group.nodes.new("CompositorNodeOutputFile")
        self.assertEqual(file_output.format.media_type, "MULTI_LAYER_IMAGE")
        self.assertEqual(file_output.format.file_format, "OPEN_EXR_MULTILAYER")

        # Exercise the same dynamic RNA enum used by the node's visible menu.
        file_output.format.file_format = "DEEP_EXR"
        self.assertEqual(file_output.format.file_format, "DEEP_EXR")
        self.assertEqual(file_output.deep_output_mode, "OCCLUSION")
        file_output.deep_output_mode = "CONTRIBUTION"
        file_output.format.file_format = "PNG"
        file_output.format.file_format = "OPEN_EXR_MULTILAYER"
        file_output.format.file_format = "DEEP_EXR"
        self.assertEqual(file_output.deep_output_mode, "CONTRIBUTION")

        # Per-input image overrides must not inherit the node's multilayer enum.
        item = file_output.file_output_items.new("RGBA", "Test")
        item.format.media_type = "IMAGE"
        with self.assertRaises(TypeError):
            item.format.file_format = "OPEN_EXR_MULTILAYER"

    def test_file_output_media_buttons_select_the_actual_format(self):
        node = self.scene.compositing_node_group.nodes.new("CompositorNodeOutputFile")
        for media_type, file_format in (
            ("DEEP_EXR", "DEEP_EXR"),
            ("IMAGE", "PNG"),
            ("MULTI_LAYER_IMAGE", "OPEN_EXR_MULTILAYER"),
            ("DEEP_EXR", "DEEP_EXR"),
        ):
            node.format.media_type = media_type
            self.assertEqual(node.format.file_format, file_format)
            self.assertEqual(node.format.media_type, media_type)

        self.assertEqual(node.format.exr_codec, "ZIPS")
        self.assertGreater(node.format.deep_merge_tolerance, 0.0)
        with self.assertRaises(TypeError):
            node.format.media_type = "VIDEO"

        # The PNG button must select PNG even after an advanced script selected
        # another single-image format through the unchanged file_format API.
        node.format.file_format = "JPEG"
        node.format.media_type = "IMAGE"
        self.assertEqual(node.format.file_format, "PNG")

    def test_existing_project_deep_node_ignores_disabled_legacy_toggle(self):
        self.scene.cycles["use_deep_output"] = False
        blend_path = self.output_root / "existing_project.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.wm.open_mainfile(filepath=str(blend_path))
        self.scene = bpy.context.scene
        self.assertNotIn(
            "use_deep_output",
            type(self.scene.cycles).bl_rna.properties.keys(),
            "Deep capture must not expose or deserialize a hidden user-controlled enable switch",
        )
        self.file_output = next(
            node
            for node in self.scene.compositing_node_group.nodes
            if node.bl_idname == "CompositorNodeOutputFile"
            and node.format.file_format == "DEEP_EXR"
        )
        self.assertEqual(self.file_output.format.media_type, "DEEP_EXR")

        sample_counts = self._render_sample_counts("existing_project", 0.0)
        self.assertTrue(
            any(count > 0 for count in sample_counts),
            "A valid Deep File Output node must capture samples after loading an existing project, "
            "regardless of the deprecated hidden toggle stored in the blend file",
        )

    def test_file_output_media_buttons_write_matching_files(self):
        for media_type, extension, is_deep in (
            ("IMAGE", ".png", False),
            ("MULTI_LAYER_IMAGE", ".exr", False),
            ("DEEP_EXR", ".exr", True),
        ):
            with self.subTest(media_type=media_type):
                directory = self.output_root / media_type
                self.file_output.directory = str(directory)
                self.file_output.format.media_type = media_type
                bpy.ops.render.render()
                paths = list(directory.rglob("*" + extension))
                self.assertEqual(len(paths), 1)
                image = oiio.ImageInput.open(str(paths[0]))
                self.assertIsNotNone(image)
                try:
                    self.assertEqual(image.spec().deep, is_deep)
                    if media_type == "IMAGE":
                        self.assertEqual(image.format_name(), "png")
                    else:
                        self.assertEqual(image.format_name(), "openexr")
                finally:
                    image.close()

    def test_simple_deep_preserves_opposite_world_z_surface_normals(self):
        from mathutils import Vector
        self.scene.objects["DeepSurface"].hide_render = True
        camera = self.scene.camera
        camera.location = (5, 0, 0)
        camera.rotation_euler = Vector((-1, 0, 0)).to_track_quat('-Z', 'Y').to_euler()
        camera.data.type = 'ORTHO'
        camera.data.ortho_scale = 2
        self.scene.render.resolution_x = self.scene.render.resolution_y = 5
        self.scene.cycles.deep_simple_mode = True
        self.scene.cycles.use_adaptive_sampling = False
        self.scene.cycles.samples = 32
        # Both panels face the camera and share a material. Their X/Y normals match,
        # but opposite Z components form a 90-degree crease inside the middle pixel.
        mesh = bpy.data.meshes.new("Folded surface")
        mesh.from_pydata([(abs(z), y, z) for z in (-2, 0, 2) for y in (-2, 2)],
                         [], [(0, 1, 3, 2), (2, 3, 5, 4)])
        obj = bpy.data.objects.new("Folded surface", mesh)
        self.scene.collection.objects.link(obj)
        mesh.materials.append(bpy.data.materials["DeepSurface"])
        path = self._render_deep("normal_hemispheres", 0.0)
        self.assertGreaterEqual(len(self._center_samples(path, ["Z"])), 2)

    def test_deep_rgba_half_channels_honor_color_depth(self):
        path = self._render_deep("half_channels", 0.0, color_depth="16")

        image_input = oiio.ImageInput.open(str(path))
        self.assertIsNotNone(image_input, f"Unable to open {path}")
        try:
            spec = image_input.spec()
            self.assertTrue(spec.deep, f"Expected a Deep EXR: {path}")
            channel_formats = {
                channel_name: (
                    spec.channelformats[spec.channelindex(channel_name)]
                    if spec.channelformats
                    else spec.format
                )
                for channel_name in ("R", "G", "B", "A", "Z", "ZBack")
            }
        finally:
            image_input.close()

        for channel_name in ("R", "G", "B", "A"):
            self.assertEqual(channel_formats[channel_name], oiio.HALF)
        for channel_name in ("Z", "ZBack"):
            self.assertEqual(channel_formats[channel_name], oiio.FLOAT)

    def test_shadow_catcher_deep_matches_native_matte(self):
        import numpy as np

        scene = self.scene
        scene.render.resolution_x = scene.render.resolution_y = 32
        scene.cycles.use_adaptive_sampling = False
        scene.render.image_settings.file_format = "OPEN_EXR"
        scene.render.image_settings.color_depth = '32'
        scene.render.image_settings.color_mode = 'RGBA'
        scene.render.filepath = str(self.output_root / "native.exr")
        scene.world = bpy.data.worlds.new("Catcher background")
        scene.world.color = (0.15, 0.3, 0.5)
        bpy.ops.mesh.primitive_plane_add(size=10, location=(0, 0, -1.5))
        bpy.context.object.is_shadow_catcher = True

        for transparent in (True, False):
            with self.subTest(transparent=transparent):
                scene.render.film_transparent = transparent
                directory = self.output_root / f"catcher-{transparent}"
                self.file_output.directory = str(directory)
                scene.render.use_compositing = True
                scene.render.image_settings.file_format = "OPEN_EXR"
                scene.render.filepath = str(self.output_root / "native.exr")
                self.assertEqual(bpy.ops.render.render(write_still=True), {'FINISHED'})
                paths = list(directory.rglob("*.exr"))
                self.assertEqual(len(paths), 1)
                flat = oiio.ImageBuf(scene.render.filepath).get_pixels(oiio.FLOAT)
                if transparent:
                    self.assertTrue(np.any((flat[:, :, 3] > 0) & (flat[:, :, 3] < 1)))
                node_path = paths[0]
                direct_path = self.output_root / f"direct-{transparent}.exr"
                scene.render.use_compositing = False
                scene.render.image_settings.file_format = "DEEP_EXR"
                scene.render.image_settings.color_depth = '32'
                scene.render.image_settings.deep_merge_tolerance = 0
                scene.render.image_settings.deep_alpha_merge_tolerance = 0
                scene.render.filepath = str(direct_path)
                self.assertEqual(bpy.ops.render.render(write_still=True), {'FINISHED'})
                for path in (node_path, direct_path):
                    deep = oiio.ImageBuf(str(path))
                    self.assertTrue(deep.spec().deep)
                    flattened = oiio.ImageBufAlgo.flatten(deep).get_pixels(oiio.FLOAT)
                    np.testing.assert_allclose(flattened[:, :, :4], flat, atol=2e-4, rtol=2e-4,
                                               err_msg=str(path))
                    data = deep.deepdata()
                    z_channel, alpha_channel = (deep.spec().channelindex(c) for c in ("Z", "A"))
                    found_shadow = False
                    for p in range(data.pixels):
                        samples = [(data.deep_value(p, z_channel, i), data.deep_value(p, alpha_channel, i))
                                   for i in range(data.samples(p))]
                        if samples and abs(samples[0][0] - 6.5) < 1e-4 and 0 < samples[0][1] < 0.999:
                            if not transparent:
                                self.assertGreater(samples[-1][0], 10.0)
                                self.assertAlmostEqual(samples[-1][1], 1.0, places=5)
                            found_shadow = True
                            break
                    self.assertTrue(found_shadow, "Expected a fractional shadow at the catcher's camera depth")

    def test_deep_writers_preserve_pixel_aspect_and_density(self):
        self.scene.render.pixel_aspect_x = 2
        self.scene.render.pixel_aspect_y = 1
        self.file_output.directory = str(self.output_root / "node")
        self.scene.render.image_settings.file_format = "OPEN_EXR"
        flat = self.output_root / "flat.exr"
        self.scene.render.filepath = str(flat)
        bpy.ops.render.render(write_still=True)
        paths = list((self.output_root / "node").rglob("*.exr"))
        self.assertEqual(len(paths), 1)

        direct = self.output_root / "direct.exr"
        self.scene.render.use_compositing = False
        self.scene.render.image_settings.file_format = "DEEP_EXR"
        self.scene.render.filepath = str(direct)
        bpy.ops.render.render(write_still=True)

        def pixel_info(path):
            image = oiio.ImageInput.open(str(path))
            try:
                spec = image.spec()
                return spec.get_float_attribute("PixelAspectRatio"), spec.get_float_attribute("XResolution")
            finally:
                image.close()

        expected = pixel_info(flat)
        self.assertEqual(expected[0], 2.0)
        self.assertGreater(expected[1], 0)
        for path in (paths[0], direct):
            self.assertEqual(pixel_info(path), expected, str(path))

    def test_mixed_surface_volume_deep_rgb_matches_flat_output(self):
        self.scene.render.resolution_x = 32
        self.scene.render.resolution_y = 32
        self.scene.cycles.samples = 128
        self.scene.view_layers[0].cycles.pass_debug_sample_count = True

        self.scene.objects["DeepSurface"].hide_render = True
        bpy.ops.mesh.primitive_plane_add(size=0.15, location=(0.0, 0.0, 0.0))
        surface = bpy.context.object
        surface.data.materials.append(bpy.data.materials["DeepSurface"])

        bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, -4.5))
        volume = bpy.context.object
        material = bpy.data.materials.new("DeepVolume")
        material.use_nodes = True
        material.node_tree.nodes.clear()
        output = material.node_tree.nodes.new("ShaderNodeOutputMaterial")
        principled_volume = material.node_tree.nodes.new("ShaderNodeVolumePrincipled")
        principled_volume.inputs["Color"].default_value = (0.1, 0.25, 0.8, 1.0)
        principled_volume.inputs["Density"].default_value = 0.35
        material.node_tree.links.new(principled_volume.outputs["Volume"], output.inputs["Volume"])
        volume.data.materials.append(material)

        node_tree = self.scene.compositing_node_group
        render_layers = next(
            node for node in node_tree.nodes if node.bl_idname == "CompositorNodeRLayers"
        )
        flat_output = node_tree.nodes.new("CompositorNodeOutputFile")
        flat_output.format.media_type = "IMAGE"
        flat_output.format.file_format = "OPEN_EXR"
        flat_output.format.color_mode = "RGBA"
        flat_output.format.color_depth = "32"
        flat_item = flat_output.file_output_items.new("RGBA", "Flat")
        node_tree.links.new(render_layers.outputs["Image"], flat_output.inputs[flat_item.name])

        deep_directory = self.output_root / "mixed_surface_volume" / "deep"
        flat_directory = self.output_root / "mixed_surface_volume" / "flat"
        deep_directory.mkdir(parents=True)
        flat_directory.mkdir(parents=True)
        self.file_output.directory = str(deep_directory)
        flat_output.directory = str(flat_directory)
        bpy.ops.render.render()

        deep_paths = sorted(deep_directory.rglob("*.exr"))
        flat_paths = sorted(flat_directory.rglob("*.exr"))
        self.assertEqual(len(deep_paths), 1, f"Expected one Deep EXR in {deep_directory}")
        self.assertEqual(len(flat_paths), 1, f"Expected one flat EXR in {flat_directory}")

        deep_input = oiio.ImageInput.open(str(deep_paths[0]))
        flat_input = oiio.ImageInput.open(str(flat_paths[0]))
        self.assertIsNotNone(deep_input, f"Unable to open {deep_paths[0]}")
        self.assertIsNotNone(flat_input, f"Unable to open {flat_paths[0]}")
        try:
            deep_spec = deep_input.spec()
            flat_spec = flat_input.spec()
            self.assertTrue(deep_spec.deep, f"Expected a Deep EXR: {deep_paths[0]}")
            self.assertEqual((deep_spec.width, deep_spec.height), (flat_spec.width, flat_spec.height))
            deep_data = deep_input.read_native_deep_image()
            flat_pixels = flat_input.read_image("float")
            deep_channels = {
                channel_name: deep_spec.channelindex(channel_name)
                for channel_name in ("R", "G", "B", "A", "Z", "ZBack")
            }
            flat_channels = {
                channel_name: flat_spec.channelindex(channel_name)
                for channel_name in ("R", "G", "B")
            }
        finally:
            deep_input.close()
            flat_input.close()

        mixed_pixel_errors = []
        worst_pixel = None
        for y in range(deep_spec.height):
            for x in range(deep_spec.width):
                pixel_index = y * deep_spec.width + x
                transparency = 1.0
                flattened_rgb = [0.0, 0.0, 0.0]
                has_fractional_surface = False
                has_contributing_volume = False
                for sample_index in range(deep_data.samples(pixel_index)):
                    alpha = float(deep_data.deep_value(pixel_index, deep_channels["A"], sample_index))
                    z = float(deep_data.deep_value(pixel_index, deep_channels["Z"], sample_index))
                    z_back = float(
                        deep_data.deep_value(pixel_index, deep_channels["ZBack"], sample_index)
                    )
                    has_fractional_surface = has_fractional_surface or (
                        abs(z_back - z) <= 1.0e-5 and 1.0e-5 < alpha < 1.0 - 1.0e-5
                    )
                    has_contributing_volume = has_contributing_volume or (
                        z_back > z + 1.0e-5 and alpha > 1.0e-5
                    )
                    for channel_index, channel_name in enumerate(("R", "G", "B")):
                        value = float(
                            deep_data.deep_value(
                                pixel_index, deep_channels[channel_name], sample_index
                            )
                        )
                        flattened_rgb[channel_index] += transparency * value
                    transparency *= 1.0 - alpha

                if has_fractional_surface and has_contributing_volume:
                    flat_rgb = [
                        float(flat_pixels[y, x, flat_channels[channel_name]])
                        for channel_name in ("R", "G", "B")
                    ]
                    error = max(
                        abs(deep_value - flat_value)
                        for deep_value, flat_value in zip(flattened_rgb, flat_rgb)
                    )
                    mixed_pixel_errors.append(error)
                    if worst_pixel is None or error > worst_pixel[0]:
                        worst_pixel = (error, x, y, flattened_rgb, flat_rgb)

        self.assertTrue(
            mixed_pixel_errors,
            "The generated scene must contain a fractional surface prefix and contributing volume tail",
        )
        self.assertLessEqual(
            max(mixed_pixel_errors),
            0.02,
            f"mixed pixels={len(mixed_pixel_errors)}, worst={worst_pixel}",
        )


if __name__ == "__main__":
    unittest.main(argv=[__file__])
