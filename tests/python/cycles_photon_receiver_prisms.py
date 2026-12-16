# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Measure and attenuate a dispersive beam between two closed triangular prisms.

Run in background Blender with -- --device CPU|CUDA|OPTIX --output-dir DIR.
"""
import argparse
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_photon_caustics import configure_scene
from cycles_photon_receiver import alpha, relative_error
from cycles_sss_passes import render


def prism(name, profile, ior, abbe):
    # The CCW triangle in XZ faces -Y. Extrude it to form a closed dielectric.
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(x, y, z) for y in (-.8, .8) for x, z in profile], [],
                     [(0, 1, 2), (5, 4, 3), (1, 0, 3, 4), (2, 1, 4, 5), (0, 2, 5, 3)])
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.cycles.is_caustics_caster = True
    obj.visible_camera = False
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    mat.cycles.caustics_refractive = True
    shader = mat.node_tree.nodes['Principled BSDF']
    for socket, value in (('IOR', ior), ('Transmission Weight', 1), ('Roughness', 0),
                          ('Base Color', (1, 1, 1, 1)), ('Transmission Dispersion Scale', 1),
                          ('Transmission Dispersion Abbe Number', abbe)):
        shader.inputs[socket].default_value = value
    mesh.materials.append(mat)
    return obj


def receiver():
    bpy.ops.mesh.primitive_plane_add(size=6, location=(0, 0, 2.15))
    obj = bpy.context.object
    obj.cycles.is_caustics_caster = False
    mat = bpy.data.materials.new('Camera clear, photon attenuator')
    obj.data.materials.append(mat)
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    new, link = tree.nodes.new, tree.links.new
    path = new('ShaderNodePhotonPath')
    color = new('ShaderNodeMixRGB')
    color.inputs[1].default_value = (1, 1, 1, 1)
    link(path.outputs['Is Photon Ray'], color.inputs[0])
    transparent = new('ShaderNodeBsdfTransparent')
    link(color.outputs[0], transparent.inputs[0])
    mix = new('ShaderNodeMixShader')
    link(path.outputs['Is Photon Receiver Evaluation'], mix.inputs[0])
    link(transparent.outputs[0], mix.inputs[1])
    link(new('ShaderNodeBsdfDiffuse').outputs[0], mix.inputs[2])
    link(mix.outputs[0], new('ShaderNodeOutputMaterial').inputs['Surface'])
    return obj, color.inputs[2]


def run(args):
    folder = args.output_dir
    folder.mkdir(parents=True, exist_ok=True)
    scene, sun, floor = configure_scene(SimpleNamespace(
        device=args.device, resolution=64, samples=32, light_type='SUN'))
    bpy.data.objects.remove(scene.objects['Glass Caster'], do_unlink=True)
    scene.render.resolution_y = 48
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    scene.render.film_transparent = True
    scene.render.use_compositing = False
    scene.render.use_persistent_data = True
    scene.camera.location = (-.3, 0, 5)
    scene.camera.rotation_euler = (0, 0, 0)
    scene.camera.data.type = 'ORTHO'
    scene.camera.data.ortho_scale = 2.6
    lamp = scene.objects['Caustic Light']
    lamp.rotation_euler = (0, 0, 0)
    sun.angle = 0
    c = scene.cycles
    c.caustics_method = 'PHOTON'
    c.caustics_reflective = False
    c.diffuse_bounces = 1
    c.photon_caustics_count = 32768
    c.photon_caustics_update_interval = 4
    c.photon_caustics_footprint = 'FIXED'
    c.photon_caustics_radius = .055
    c.photon_caustics_scatter = c.photon_caustics_noise_strength = 0
    c.use_photon_guiding = c.use_photon_area_guiding = c.use_photon_adaptive_radius = False
    first = prism('Prism A', [(-.18, 3.20), (.18, 3.38), (-.18, 3.38)], 1.50, 8)
    second = prism('Prism B', [(-1.1, .75), (1.1, .75), (1.1, 1.75)], 1.57, 15)
    card, tint = receiver()
    tree = bpy.data.node_groups.new('Mid-beam receiver', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = lamp
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()

    def select(obj, upstream, event):
        node = tree.nodes.new('LPENodeObject')
        item_input(node).default_value = obj
        tree.links.new(upstream, node.inputs['Light Path'])
        return node.outputs[event]

    def publish(name, socket):
        output.path_items.new(name)
        tree.links.new(socket, item_input(output, len(output.path_items) - 1))

    def transmission_count(socket, count):
        node = tree.nodes.new('LPENodeEvent')
        node.event, node.count = 'TRANSMISSION', count
        tree.links.new(socket, node.inputs[0])
        return node.outputs[0]

    after_first = select(first, source.outputs['Photon'], 'Caustics')
    after_both = select(second, after_first, 'Caustics')
    mid = select(card, after_first, 'Total Light')
    end = select(floor, after_both, 'Total Light')
    publish('CardA', mid)
    publish('CardAB', select(card, after_both, 'Total Light'))
    publish('CardTwoInterfaces', transmission_count(mid, 2))
    publish('FloorAB', end)
    publish('FloorFourInterfaces', transmission_count(end, 4))
    assert not tree.state_error, tree.state_error
    measurements = {}
    for name, factor in (('white', 1.0), ('half', .5), ('closed', 0.0)):
        tint.default_value = (factor, factor, factor, 1)
        measurements[name] = render(folder, name)
    floor.hide_render = True
    isolated = render(folder, 'closed_no_floor')
    white = measurements['white']
    report = {name: {key: float(rgb.sum(dtype=np.float64)) for key, rgb in result.items()
                     if key.startswith('LPE_')} for name, result in measurements.items()}
    assert white['LPE_CardA'].sum() > 1 and white['LPE_FloorAB'].sum() > 1, report
    # The slanted exit face of the first prism separates wavelengths on the card.
    profile = white['LPE_CardA'].sum(axis=0, dtype=np.float64)
    centers = (profile * np.arange(profile.shape[0])[:, None]).sum(axis=0) / profile.sum(axis=0)
    report['first_prism_rgb_centers_px'] = centers.tolist()
    (folder / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('PRISM RECEIVER', json.dumps(report), flush=True)
    assert abs(centers[0] - centers[2]) > .3, centers
    for name, factor in (('white', 1.0), ('half', .5), ('closed', 0.0)):
        image = measurements[name]
        assert relative_error(image['LPE_CardA'], white['LPE_CardA']) < .005, name
        assert relative_error(image['LPE_CardTwoInterfaces'], white['LPE_CardA']) < .005, name
        assert np.max(np.abs(image['LPE_CardAB'])) < 1e-6, name
        # Compare against the bright baseline even when the expected result is black.
        for key in ('LPE_FloorAB', 'LPE_FloorFourInterfaces'):
            error = np.abs(image[key] - factor * white['LPE_FloorAB']).sum(dtype=np.float64)
            assert error / np.abs(white['LPE_FloorAB']).sum(dtype=np.float64) < .005, (name, key)
    assert relative_error(isolated['LPE_CardA'], white['LPE_CardA']) < .005
    assert np.max(np.abs(isolated['Combined'])) < 1e-6
    assert np.max(alpha(folder / 'closed_no_floor.exr')) == 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
    parser.add_argument('--output-dir', type=Path, required=True)
    run(parser.parse_args(sys.argv[sys.argv.index('--') + 1:]))
