# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: Apache-2.0

"""Check per-interface attenuation without dropping light paths on Principled glass."""

import argparse
from math import pi
from pathlib import Path
import sys
from types import SimpleNamespace

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_photon_caustics import configure_scene
from cycles_sss_passes import render


def run(args, method):
    folder = args.output_dir / method
    folder.mkdir(parents=True, exist_ok=True)
    scene, lamp, receiver = configure_scene(SimpleNamespace(
        device=args.device, samples=4, resolution=48, light_type='POINT', light_radius=0))
    bpy.data.objects.remove(scene.objects['Glass Caster'], do_unlink=True)
    scene.objects['Caustic Light'].location = (0, 0, 4)
    # The camera sees the floor directly, with the caster behind the camera.
    scene.camera.location = (0, 0, 1)
    scene.camera.rotation_euler = (0, 0, 0)
    scene.camera.data.type = 'PERSP'
    scene.camera.data.lens = 18
    scene.render.use_compositing = False
    scene.render.use_persistent_data = True
    image = scene.render.image_settings
    image.media_type = 'MULTI_LAYER_IMAGE'
    image.file_format = 'OPEN_EXR_MULTILAYER'
    image.color_depth = '32'
    image.exr_codec = 'ZIP'
    bpy.context.view_layer.cycles.use_pass_caustics = True
    c = scene.cycles
    c.caustics_method = 'PHOTON' if method == 'GAUSSIAN_SURFACE_DENSITY' else method
    c.photon_caustics_count = c.light_tracing_paths = 32768
    c.photon_caustics_separate_sampling = False
    c.use_photon_cache = c.use_photon_guiding = c.use_photon_adaptive_radius = False
    c.photon_caustics_noise_strength = 0
    c.photon_caustics_radius = .15
    if method == 'GAUSSIAN_SURFACE_DENSITY':
        c.photon_caustics_footprint = method
        c.gaussian_surface_support = .15
        bpy.context.view_layer.cycles.use_pass_gaussian_surface = True
    c.diffuse_bounces = 1
    # Exclude longer paths due to internal reflections in the slab.
    lamp.cycles.max_bounces = 2
    mat = bpy.data.materials.new('Partial glass')
    mat.use_nodes = True
    mat.cycles.caustics_reflective = False
    mat.cycles.caustics_refractive = True
    tree = mat.node_tree
    bsdf = tree.nodes.get('Principled BSDF')
    bsdf.inputs['Roughness'].default_value = 0
    bsdf.inputs['Base Color'].default_value = (1, 1, 1, 1)
    bsdf.inputs['IOR'].default_value = 1.45
    transmission = bsdf.inputs['Transmission Weight']
    for interfaces in (1, 2):
        if interfaces == 1:
            bpy.ops.mesh.primitive_plane_add(size=6, location=(0, 0, 2))
        else:
            bpy.ops.mesh.primitive_cube_add(size=6, location=(0, 0, 2))
            bpy.context.object.scale.z = .06
        obj = bpy.context.object
        obj.cycles.is_caustics_caster = True
        obj.data.materials.append(mat)
        for w in (1, .99, .75, .5, .25, 0):
            transmission.default_value = w
            if w == .25:
                # Exercise a linked weight with a different, unused socket default.
                transmission.default_value = 1
                path = tree.nodes.new('ShaderNodePhotonPath')
                scale = tree.nodes.new('ShaderNodeMath')
                scale.operation = 'MULTIPLY'
                scale.inputs[1].default_value = w
                tree.links.new(path.outputs['Is Photon Ray'], scale.inputs[0])
                link = tree.links.new(scale.outputs[0], transmission)
            passes = render(folder, f'{interfaces}_interfaces_{w}')
            if w == .25:
                tree.links.remove(link)
                tree.nodes.remove(scale)
                tree.nodes.remove(path)
            pixels = passes['Caustics']
            if method == 'GAUSSIAN_SURFACE_DENSITY':
                np.testing.assert_allclose(passes['Gaussian Radiance'], pixels, atol=1e-5, rtol=1e-5)
            if w == 1:
                reference = pixels
                assert reference.sum() > 1
            expected = reference * (w ** interfaces)
            error = np.abs(pixels - expected).sum(dtype=np.float64) / max(expected.sum(), 1)
            print('TRANSMISSION', method, interfaces, w, float(pixels.sum() / reference.sum()),
                  'pixel error', error, flush=True)
            assert error < .0005, (method, interfaces, w, error)
            if w:
                assert np.array_equal(pixels > 0, reference > 0)
            else:
                assert not np.any(pixels)
        if interfaces == 1:
            bpy.data.objects.remove(obj, do_unlink=True)

    # Include paths with additional internal reflections. Their two transmissions must
    # still contribute exactly a quarter at half weight, even for rough interfaces.
    scene.render.use_persistent_data = False
    lamp.cycles.max_bounces = 1024
    mat.cycles.caustics_reflective = True
    for roughness in (0, .15):
        # LT only propagates singular paths. Use its existing caster override for
        # rough input, while the photon estimator samples the actual rough glass.
        mat.cycles.photon_caustics_zero_roughness = method == 'LIGHT_TRACING' and roughness > 0
        bsdf.inputs['Roughness'].default_value = roughness
        transmission.default_value = 1
        full = render(folder, f'reflections_full_{roughness}')['Caustics']
        assert full.sum() > 1
        if roughness == 0:
            assert full.sum() > reference.sum() * 1.01, 'No internal reflection contribution'
        transmission.default_value = .5
        half = render(folder, f'reflections_half_{roughness}')['Caustics']
        error = np.abs(half - full * .25).sum(dtype=np.float64) / full.sum()
        print('INTERNAL_REFLECTION', method, roughness, float(half.sum() / full.sum()),
              'pixel error', error, flush=True)
        assert error < .0005, (method, roughness, error)

    # Native camera-side diffuse reflection still participates in normal direct lighting.
    mat.cycles.photon_caustics_zero_roughness = False
    bsdf.inputs['Roughness'].default_value = 0
    receiver.hide_render = True
    scene.camera.location.z = 3
    transmission.default_value = .5
    mixed = render(folder, 'camera_mixed')['Combined']
    lamp.cycles.is_caustics_light = False
    native = render(folder, 'camera_reference')['Combined']
    assert native.sum() > 1
    np.testing.assert_allclose(mixed, native, atol=1e-5, rtol=1e-5)

    # Put the receiver on the lamp side of a single sheet so only reflections reach it.
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.ops.mesh.primitive_plane_add(size=6, location=(0, 0, 2))
    sheet = bpy.context.object
    sheet.cycles.is_caustics_caster = True
    sheet.data.materials.append(mat)
    receiver.hide_render = False
    receiver.location.z = 6
    receiver.rotation_euler.x = scene.camera.rotation_euler.x = pi
    lamp.cycles.is_caustics_light = True
    # LT does not project transparent closures, including perfectly smooth thin walls.
    bsdf.inputs['Roughness'].default_value = .15 if method != 'LIGHT_TRACING' else 0
    for thin in ((False, True) if method != 'LIGHT_TRACING' else (False,)):
        bsdf.inputs['Thin Wall'].default_value = thin
        transmission.default_value = 1
        full = render(folder, f'reflect_only_full_{thin}')['Caustics']
        transmission.default_value = .5
        half = render(folder, f'reflect_only_half_{thin}')['Caustics']
        assert full.sum() > 1
        print('REFLECTION_ONLY', method, thin, float(half.sum() / full.sum()), flush=True)
        np.testing.assert_allclose(half, full, atol=1e-5, rtol=1e-5)
    print('TRANSMISSION_PASSED', args.device, method, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    run(args, 'PHOTON')
    if args.device != 'CPU':
        run(args, 'LIGHT_TRACING')
