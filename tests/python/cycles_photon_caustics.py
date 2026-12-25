# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Opt-in photon-caustics integration checks, run inside Blender.

Example:
  blender -b --factory-startup --python-exit-code 1 --python cycles_photon_caustics.py -- \
      --output-dir /tmp/photon-caustics --mode smoke

Creates its own small scene. It never opens or overwrites user blend files.
EXR measurements are scene-linear; PNGs are provided for visual inspection.
The regression mode checks flux scaling and explicit rejection of unsupported emitters.
It is not a certification of all caustic paths or a performance benchmark.
"""

import argparse
import json
from pathlib import Path
import sys
import time

import bpy
from mathutils import Vector
import numpy as np


def arguments():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--mode', choices=('baseline', 'smoke', 'regression'), default='smoke')
    parser.add_argument('--samples', type=int, default=64)
    parser.add_argument('--photons', type=int, default=131072)
    parser.add_argument('--resolution', type=int, default=128)
    parser.add_argument('--light-type', choices=('POINT', 'SPOT', 'SUN'), default='POINT')
    parser.add_argument('--light-radius', type=float, default=0.0)
    parser.add_argument('--soft-falloff', choices=('on', 'off'), default='on')
    parser.add_argument('--normalize', choices=('on', 'off'), default='on')
    parser.add_argument('--adaptive', choices=('on', 'off'), default='off')
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='OPTIX')
    return parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])


def material(name, shader_type, color, roughness=0.0):
    mat = bpy.data.materials.new(name)
    # Photon fixtures opt in explicitly; production material defaults are off.
    mat.cycles.caustics_reflective = mat.cycles.caustics_refractive = True
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    nodes.clear()
    shader = nodes.new(shader_type)
    shader.inputs['Color'].default_value = (*color, 1.0)
    if 'Roughness' in shader.inputs:
        shader.inputs['Roughness'].default_value = roughness
    if 'IOR' in shader.inputs:
        shader.inputs['IOR'].default_value = 1.5
    out = nodes.new('ShaderNodeOutputMaterial')
    mat.node_tree.links.new(shader.outputs[0], out.inputs['Surface'])
    return mat


def configure_scene(args, *, reset=True):
    if reset:
        bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU' if args.device == 'CPU' else 'GPU'
    if args.device != 'CPU':
        prefs = bpy.context.preferences.addons['cycles'].preferences
        prefs.compute_device_type = args.device
        prefs.get_device_list(args.device)
        available = [d for d in prefs.devices if d.type == args.device]
        if not available:
            raise RuntimeError('This test requires a ' + args.device + ' device')
        for device in prefs.devices:
            device.use = device == available[0]
    scene.cycles.samples = args.samples
    # Historical numerical fixtures use exhaustive fixed kernels. Production
    # default is differential; dedicated tests exercise both kernels and gather limits.
    scene.cycles.photon_caustics_footprint = getattr(args, 'footprint', 'FIXED')
    scene.cycles.photon_caustics_gather_max = getattr(args, 'gather_max', 0)
    scene.cycles.use_adaptive_sampling = getattr(args, 'adaptive', 'off') in ('on', True)
    scene.cycles.use_denoising = False
    scene.cycles.seed = 17
    scene.cycles.max_bounces = 12
    scene.cycles.diffuse_bounces = 4
    scene.cycles.glossy_bounces = 6
    scene.cycles.transmission_bounces = 10
    scene.cycles.blur_glossy = 0.0
    scene.cycles.sample_clamp_direct = 0.0
    scene.cycles.sample_clamp_indirect = 0.0
    scene.cycles.caustics_reflective = True
    scene.cycles.caustics_refractive = True
    scene.render.resolution_x = args.resolution
    scene.render.resolution_y = args.resolution
    scene.render.resolution_percentage = 100
    scene.render.image_settings.color_mode = 'RGBA'
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'None'
    world = bpy.data.worlds.new('Black World')
    world.use_nodes = True
    world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0.0
    scene.world = world

    bpy.ops.mesh.primitive_plane_add(size=12)
    receiver = bpy.context.object
    receiver.name = 'Caustic Receiver'
    receiver.data.materials.append(material('Receiver Diffuse', 'ShaderNodeBsdfDiffuse', (0.65, 0.65, 0.65)))
    receiver.cycles.is_caustics_receiver = True

    bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=32, radius=0.6, location=(0, 0, 1.0))
    caster = bpy.context.object
    caster.name = 'Glass Caster'
    caster.data.materials.append(material('Ideal Glass', 'ShaderNodeBsdfGlass', (1, 1, 1)))
    for polygon in caster.data.polygons:
        polygon.use_smooth = True
    caster.cycles.is_caustics_caster = True

    light_data = bpy.data.lights.new('Caustic Light', args.light_type)
    light_data.energy = 3.0 if args.light_type == 'SUN' else 250.0
    if args.light_type == 'SUN':
        light_data.angle = 0.05
    else:
        light_data.shadow_soft_size = getattr(args, 'light_radius', 0.0)
        light_data.use_soft_falloff = getattr(args, 'soft_falloff', 'on') in ('on', True)
        light_data.normalize = getattr(args, 'normalize', 'on') in ('on', True)
    light_data.cycles.is_caustics_light = True
    light = bpy.data.objects.new('Caustic Light', light_data)
    scene.collection.objects.link(light)
    light.location = (-0.8, -0.3, 4.0)
    light.rotation_euler = (Vector((0, 0, 1)) - light.location).to_track_quat('-Z', 'Y').to_euler()

    camera_data = bpy.data.cameras.new('Camera')
    camera = bpy.data.objects.new('Camera', camera_data)
    scene.collection.objects.link(camera)
    camera.location = (3.5, -5.5, 4.0)
    camera.rotation_euler = (Vector((0.1, 0.0, 0.25)) - camera.location).to_track_quat('-Z', 'Y').to_euler()
    camera_data.type = 'ORTHO'
    camera_data.ortho_scale = 3.6
    camera_data.lens = 50
    scene.camera = camera
    return scene, light_data, receiver


def render_case(scene, directory, name):
    scene.render.image_settings.media_type = 'IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR'
    scene.render.image_settings.color_depth = '32'
    scene.render.filepath = str(directory / (name + '.exr'))
    start = time.monotonic()
    bpy.ops.render.render(write_still=True)
    elapsed = time.monotonic() - start
    image = bpy.data.images.load(scene.render.filepath, check_existing=False)
    pixels = np.empty(len(image.pixels), dtype=np.float32)
    image.pixels.foreach_get(pixels)
    rgb = pixels.reshape(-1, 4)[:, :3].copy()
    bpy.data.images.remove(image)
    if not np.isfinite(rgb).all() or float(rgb.sum()) <= 0:
        raise AssertionError(name + ': invalid or black render')
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_depth = '8'
    bpy.data.images['Render Result'].save_render(str(directory / (name + '.png')), scene=scene)
    luminance = rgb @ np.array((0.2126, 0.7152, 0.0722), dtype=np.float32)
    return rgb, {'seconds': elapsed, 'rgb_sum': rgb.sum(axis=0).astype(float).tolist(),
                 'luminance_mean': float(luminance.mean()), 'luminance_max': float(luminance.max())}


def main():
    args = arguments()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    scene, light, receiver = configure_scene(args)
    report = {'version': bpy.app.version_string, 'build_hash': bpy.app.build_hash.decode(),
              'mode': args.mode, 'device': args.device, 'light_type': args.light_type,
              'light_radius': args.light_radius, 'soft_falloff': args.soft_falloff,
              'normalize': args.normalize, 'adaptive': args.adaptive,
              'samples': args.samples, 'photons': args.photons, 'cases': {}}
    has_photons = hasattr(scene.cycles, 'caustics_method')
    if args.mode != 'baseline' and not has_photons:
        raise AssertionError('Photon caustics RNA is not installed in this Blender')
    if has_photons:
        scene.cycles.caustics_method = 'MNEE'
    native, report['cases']['native'] = render_case(scene, args.output_dir, 'native')
    if args.mode != 'baseline':
        scene.cycles.caustics_method = 'PHOTON'
        scene.cycles.photon_caustics_count = args.photons
        scene.cycles.photon_caustics_radius = 0.08
        bpy.ops.wm.save_as_mainfile(filepath=str(args.output_dir / 'photon_scene.blend'))
        photon, report['cases']['photon'] = render_case(scene, args.output_dir, 'photon')
        report['photon_native_relative_l1'] = float(np.abs(photon - native).sum() / np.abs(native).sum())
        if report['photon_native_relative_l1'] < 1.0e-6:
            raise AssertionError('Photon mode did not change the native image; check fallback diagnostics')
        if args.mode == 'regression':
            light.energy *= 2
            doubled, report['cases']['photon_2x'] = render_case(scene, args.output_dir, 'photon_2x')
            relative_error = float(np.abs(doubled - 2 * photon).sum() / np.abs(2 * photon).sum())
            report['flux_scaling_relative_l1'] = relative_error
            tolerance = 0.08 if scene.cycles.use_adaptive_sampling else 1.0e-4
            if relative_error > tolerance:
                raise AssertionError('Flux scaling error exceeds ' + str(tolerance) + ': ' + str(relative_error))
            light.energy *= 0.5
            # Unsupported Photon configurations must fail explicitly, never change solvers.
            scene.render.use_motion_blur = True
            scene.cycles.rolling_shutter_type = 'TOP'
            try:
                render_case(scene, args.output_dir, 'unsupported_rolling_shutter')
            except RuntimeError as error:
                report['unsupported_configuration_rejected'] = 'Photon' in str(error)
                report['unsupported_configuration_error'] = str(error)
            else:
                report['unsupported_configuration_rejected'] = False
            if not report['unsupported_configuration_rejected']:
                raise AssertionError('Unsupported Photon configuration was not rejected explicitly')
            scene.render.use_motion_blur = False
            scene.cycles.rolling_shutter_type = 'NONE'
            scene.cycles.caustics_method = 'MNEE'
            _, report['cases']['explicit_manifold'] = render_case(scene, args.output_dir, 'explicit_manifold')
    (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print('PHOTON_CAUSTICS_TEST_RESULT ' + json.dumps(report))


if __name__ == '__main__':
    main()
