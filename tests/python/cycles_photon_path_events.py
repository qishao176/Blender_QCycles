# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0

"""Measure Photon Path outputs at the end of a controlled light path."""

import argparse
from math import pi
from pathlib import Path
import sys
from types import SimpleNamespace

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_photon_caustics import configure_scene, material
from cycles_photon_receiver import attach_capture
from cycles_sss_passes import render


def run(args):
    folder = args.output_dir
    folder.mkdir(parents=True, exist_ok=True)
    scene, lamp, receiver = configure_scene(SimpleNamespace(
        device=args.device, samples=4, resolution=32, light_type='SUN'))
    bpy.data.objects.remove(scene.objects['Glass Caster'], do_unlink=True)
    scene.objects['Caustic Light'].rotation_euler = (0, 0, 0)
    lamp.angle = 0
    lamp.energy = 20
    scene.camera.location = (4, 0, 3)
    scene.camera.rotation_euler = (pi, 0, 0)
    scene.camera.data.ortho_scale = 1
    receiver.scale = (.16, .16, .16)
    receiver.location = (4, 0, 4)
    receiver.rotation_euler.x = pi
    scene.render.use_compositing = False
    scene.render.use_persistent_data = True
    image = scene.render.image_settings
    image.media_type = 'MULTI_LAYER_IMAGE'
    image.file_format = 'OPEN_EXR_MULTILAYER'
    image.color_depth = '32'
    bpy.context.view_layer.cycles.use_pass_caustics = True
    c = scene.cycles
    c.caustics_method = 'PHOTON'
    c.photon_caustics_count = 32768
    c.photon_caustics_radius = .15
    c.photon_caustics_footprint = args.footprint
    c.gaussian_surface_support = .15
    c.photon_caustics_separate_sampling = False
    c.use_photon_cache = c.use_photon_guiding = c.use_photon_adaptive_radius = False
    c.photon_caustics_noise_strength = c.photon_caustics_ellipse_noise_strength = 0
    c.diffuse_bounces = 1

    def plane(name, location, angle, shader):
        bpy.ops.mesh.primitive_plane_add(size=2.5, location=location, rotation=(0, angle, 0))
        obj = bpy.context.object
        obj.name = name
        obj.cycles.is_caustics_caster = True
        obj.data.materials.append(material(name, shader, (1, 1, 1)))
        return obj

    # Sun travels down, turns right at the first mirror and up at the second.
    # The camera sees only the underside of the receiver above the second mirror.
    plane('Mirror A', (0, 0, 0), pi / 4, 'ShaderNodeBsdfAnisotropic')
    mirror = plane('Mirror B', (4, 0, 0), -pi / 4, 'ShaderNodeBsdfAnisotropic')
    graph = receiver.active_material.node_tree
    surface = next(n for n in graph.nodes if n.type == 'OUTPUT_MATERIAL').inputs['Surface']
    capture, _ = attach_capture(graph, surface.links[0].from_socket, surface, transmission=0)
    gain = capture.inputs['Capture Gain']
    path = graph.nodes.new('ShaderNodePhotonPath')

    def check(case, expected):
        # The node is read by light-side shading. Compare the entire captured image
        # against unit gain with identical geometry, BSDF sampling and seed.
        unit = render(folder, case + '_unit')['Caustics']
        assert np.isfinite(unit).all() and unit.sum() > 1, (case, unit.sum())
        for name, value in expected.items():
            link = graph.links.new(path.outputs[name], gain)
            actual = render(folder, case + '_' + name.replace(' ', '_'))['Caustics']
            graph.links.remove(link)
            error = float(np.abs(actual - unit * value).sum() / unit.sum())
            print('PHOTON_EVENT', case, name, float(actual.sum() / unit.sum()), error, flush=True)
            assert error < 5e-4, (case, name, value, error)

    check('two_mirrors', {'Is Glossy Ray': 1, 'Glossy Depth': 2, 'Is Singular Ray': 1,
                          'Is Diffuse Ray': 0, 'Diffuse Depth': 0, 'Is Camera Ray': 0,
                          'Is Transparent Ray': 0, 'Is Transmission Ray': 0,
                          'Reflection Depth': 2, 'Transmission Depth': 0})
    # An intervening smooth refraction starts a new run at mirror B.
    middle = plane('Between mirrors', (2, 0, 0), -pi / 2, 'ShaderNodeBsdfGlass')
    middle.active_material.cycles.caustics_reflective = False
    check('mirror_glass_mirror', {'Is Glossy Ray': 1, 'Glossy Depth': 1, 'Diffuse Depth': 0,
                                  'Is Transmission Ray': 0, 'Is Transparent Ray': 0,
                                  'Reflection Depth': 2, 'Transmission Depth': 1})
    middle.hide_render = True
    sheet = plane('Glass A', (4, 0, 1.5), pi, 'ShaderNodeBsdfGlass')
    sheet.active_material.cycles.caustics_reflective = False
    glass = next(n for n in sheet.active_material.node_tree.nodes if n.type == 'BSDF_GLASS')
    check('smooth_refraction', {'Is Glossy Ray': 0, 'Glossy Depth': 0, 'Is Singular Ray': 1,
                                'Is Diffuse Ray': 0, 'Reflection Depth': 2, 'Transmission Depth': 1,
                                'Is Transparent Ray': 0, 'Is Transmission Ray': 1, 'Photon Depth': 3})

    # Transparent crossings and refractions are distinct even when the ray direction
    # at normal incidence is the same. Only the latter increments transmission depth.
    clear = plane('Clear', (4, 0, 2.5), pi, 'ShaderNodeBsdfTransparent')
    check('glass_then_clear', {'Is Transparent Ray': 1, 'Is Transmission Ray': 0,
                               'Transmission Depth': 1, 'Transmission Length': 2.5, 'Photon Depth': 3})
    clear.location.z = 1
    check('clear_then_glass', {'Is Transparent Ray': 0, 'Is Transmission Ray': 1,
                               'Transmission Depth': 1, 'Photon Depth': 3})
    clear.hide_render = True
    for roughness in (.001, .15):
        glass.inputs['Roughness'].default_value = roughness
        check('rough_refraction_' + str(roughness), {
            'Is Glossy Ray': 0, 'Glossy Depth': 0, 'Is Diffuse Ray': 1, 'Diffuse Depth': 1,
            'Is Transmission Ray': 1, 'Is Transparent Ray': 0,
            'Transmission Depth': 1, 'Is Singular Ray': 0})
        if roughness == .001:
            check('rough_segment', {'Diffuse Length': 2.5, 'Transmission Length': 2.5})
    sheet.active_material.cycles.photon_caustics_zero_roughness = True
    check('forced_smooth', {'Is Diffuse Ray': 0, 'Is Singular Ray': 1, 'Is Glossy Ray': 0})
    sheet.active_material.cycles.photon_caustics_zero_roughness = False
    second = sheet.copy()
    scene.collection.objects.link(second)
    second.location.z = 2.5
    check('two_rough_refractions', {'Diffuse Depth': 2, 'Transmission Depth': 2, 'Photon Depth': 4})
    second.hide_render = sheet.hide_render = True
    mirror.active_material = material('Rough mirror', 'ShaderNodeBsdfGlass', (1, 1, 1), .12)
    mirror.active_material.cycles.caustics_refractive = False
    check('rough_reflection', {'Is Glossy Ray': 0, 'Glossy Depth': 0, 'Is Diffuse Ray': 1,
                               'Is Transparent Ray': 0, 'Is Transmission Ray': 0,
                               'Diffuse Depth': 1, 'Reflection Depth': 2, 'Transmission Depth': 0})
    print('PASS photon path events', args.device, args.footprint, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
    parser.add_argument('--footprint', choices=('FIXED', 'GAUSSIAN_SURFACE_DENSITY'), default='FIXED')
    parser.add_argument('--output-dir', required=True, type=Path)
    run(parser.parse_args(sys.argv[sys.argv.index('--') + 1:]))
