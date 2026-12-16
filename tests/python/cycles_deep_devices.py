# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Deep EXR output on the requested Cycles backend, including native LPE edits."""
import argparse
from pathlib import Path
import sys
import unittest

import bpy
import OpenImageIO as oiio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from deep_exr_output_tests import DeepExrOutputTests
from cycles_lpe_passes import item_input

parser = argparse.ArgumentParser()
parser.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CPU')
args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])


class DeepDeviceTests(DeepExrOutputTests):
    def setUp(self):
        super().setUp()
        if args.device != 'CPU':
            prefs = bpy.context.preferences.addons['cycles'].preferences
            prefs.compute_device_type = args.device
            prefs.get_device_list(args.device)
            assert any(d.type == args.device for d in prefs.devices)
            for device in prefs.devices:
                device.use = device.type == args.device
            self.scene.cycles.device = 'GPU'

    def test_direct_deep_animation_uses_frame_paths(self):
        self.scene.render.use_compositing = False
        self.scene.render.use_persistent_data = True
        self.scene.render.image_settings.file_format = 'DEEP_EXR'
        self.scene.render.filepath = str(self.output_root / 'animation_')
        self.scene.frame_start, self.scene.frame_end = 1, 2
        bpy.ops.render.render(animation=True)
        for frame in (1, 2):
            path = self.scene.render.frame_path(frame=frame)
            image = oiio.ImageInput.open(path)
            self.assertIsNotNone(image, path)
            self.assertTrue(image.spec().deep)
            image.close()
        # Reuse the same render session for ordinary output after disabling Deep.
        self.scene.render.image_settings.file_format = 'OPEN_EXR'
        self.scene.render.filepath = str(self.output_root / 'ordinary.exr')
        bpy.ops.render.render(write_still=True)
        image = oiio.ImageInput.open(self.scene.render.filepath)
        self.assertIsNotNone(image)
        self.assertFalse(image.spec().deep)
        image.close()

    def test_direct_deep_with_lpe_override(self):
        self.scene.render.use_compositing = False
        self.scene.render.image_settings.file_format = 'DEEP_EXR'
        self.scene.render.image_settings.color_depth = '32'
        self.scene.render.filepath = str(self.output_root / 'direct.exr')
        light = next(ob for ob in self.scene.objects if ob.type == 'LIGHT')
        tree = bpy.data.node_groups.new('LPE Deep', 'LPENodeTree')
        bpy.context.view_layer.lpe_node_tree = tree
        source = tree.nodes.new('LPENodeLight')
        item_input(source).default_value = light
        override = tree.nodes.new('LPENodeLightOverride')
        override.color = (0, 0, 1)
        override.power = 800
        manager = tree.nodes.new('LPENodeSceneEdit')
        tree.links.new(source.outputs[0], override.inputs[0])
        tree.links.new(override.outputs[0], item_input(manager))
        bpy.ops.render.render(write_still=True)
        image = oiio.ImageInput.open(self.scene.render.filepath)
        self.assertIsNotNone(image)
        try:
            spec = image.spec()
            self.assertTrue(spec.deep)
            data = image.read_native_deep_image()
            rgb = [spec.channelindex(name) for name in ('R', 'G', 'B')]
            z, back = [spec.channelindex(name) for name in ('Z', 'ZBack')]
            blue_sum = 0
            for pixel in range(spec.width * spec.height):
                for sample in range(data.samples(pixel)):
                    self.assertGreaterEqual(data.deep_value(pixel, back, sample),
                                            data.deep_value(pixel, z, sample))
                    values = [data.deep_value(pixel, channel, sample) for channel in rgb]
                    self.assertAlmostEqual(values[0], 0, places=5)
                    self.assertAlmostEqual(values[1], 0, places=5)
                    blue_sum += values[2]
            self.assertGreater(blue_sum, 0.01)
        finally:
            image.close()
        self.assertEqual(tuple(light.data.color), (1, 1, 1))


suite = unittest.TestSuite(DeepDeviceTests(name) for name in (
    'test_render_region_coordinates_and_display_window',
    'test_deep_rgba_half_channels_honor_color_depth',
    'test_mixed_surface_volume_deep_rgb_matches_flat_output',
    'test_direct_deep_with_lpe_override',
    'test_direct_deep_animation_uses_frame_paths',
))
result = unittest.TextTestRunner(verbosity=2).run(suite)
if not result.wasSuccessful():
    raise RuntimeError('Deep device regression failed: ' + args.device)
