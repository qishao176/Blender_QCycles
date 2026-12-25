# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Light linking through a transparent sheet and reconstruction across volume boundaries."""
import argparse
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_photon_motion_volume import setup
from cycles_sss_passes import render


def fixture(device):
    scene, mirror, receiver, lamp, *_ = setup(
        SimpleNamespace(device=device, samples=64, photons=32768))
    bpy.context.view_layer.lpe_node_tree = None
    scene.cycles.use_photon_guiding = False
    scene.cycles.use_photon_adaptive_radius = False
    scene.cycles.photon_caustics_gather_max = 0
    return scene, mirror, receiver, lamp


def linked_mirror(device, out):
    scene, mirror, _, lamp = fixture(device)
    bpy.ops.mesh.primitive_plane_add(size=30, location=(0, 0, .5))
    sheet = bpy.context.object
    sheet.cycles.is_caustics_caster = True
    material = bpy.data.materials.new('Transparent sheet')
    material.use_nodes = True
    material.cycles.caustics_refractive = True
    nodes = material.node_tree.nodes
    material.node_tree.links.new(nodes.new('ShaderNodeBsdfTransparent').outputs[0],
                                 nodes.get('Material Output').inputs['Surface'])
    sheet.data.materials.append(material)
    reference = render(out, 'all_linked')['Caustics']
    assert reference.max() > 0
    totals = {'unrestricted': float(reference.sum(dtype=np.float64))}
    for receiver in (mirror, sheet):
        receivers = bpy.data.collections.new(receiver.name)
        receivers.objects.link(receiver)
        lamp.light_linking.receiver_collection = receivers
        image = render(out, 'link_' + receiver.name)['Caustics']
        np.testing.assert_allclose(image, reference if receiver == mirror else 0,
                                   atol=1e-5, rtol=5e-5)
        totals[receiver.name] = float(image.sum(dtype=np.float64))
    return totals


def fog(name, x):
    bpy.ops.mesh.primitive_cube_add(size=1, location=(x, 0, 1.5))
    ob = bpy.context.object
    ob.name = name
    ob.scale = (.48, .7, 2.4)
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    nodes.clear()
    scatter = nodes.new('ShaderNodeVolumeScatter')
    scatter.inputs['Density'].default_value = .5
    material.node_tree.links.new(scatter.outputs[0], nodes.new('ShaderNodeOutputMaterial').inputs['Volume'])
    ob.data.materials.append(material)
    return ob


def volume_boundary(device, out):
    scene, _, receiver, lamp = fixture(device)
    receiver.hide_render = True
    scene.cycles.volume_bounces = 1
    scene.cycles.diffuse_bounces = 0
    scene.cycles.photon_caustics_radius = .5
    lamp.data.type = 'AREA'
    lamp.data.size = .36
    lamp.data.spread = 0
    lamp.data.energy = 20
    lamp.location = (-.22, 0, 3)
    lamp.rotation_euler = (0, 0, 0)
    camera = scene.camera
    camera.location = (.15, -2, 1.4)
    camera.rotation_euler = Vector((0, 1, 0)).to_track_quat('-Z', 'Y').to_euler()
    camera.data.type = 'ORTHO'
    camera.data.ortho_scale = .16
    scene.render.resolution_x = scene.render.resolution_y = 40
    fog('Lit fog', -.26)
    fog('Sealed fog', .26)
    bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 1))
    wall = bpy.context.object
    wall.scale = (.02, 10, 8)
    totals = {}
    for adaptive in (False, True):
        scene.cycles.use_photon_adaptive_radius = adaptive
        for indexed in (False, True):
            scene.cycles.use_photon_query_index = indexed
            image = render(out, f'sealed_{adaptive}_{indexed}')['Caustics']
            assert not np.any(image), (adaptive, indexed, image.max())
            totals[f'sealed_{adaptive}_{indexed}'] = float(image.sum(dtype=np.float64))

    camera.location.x = -.22
    totals['lit'] = float(render(out, 'lit')['Caustics'].sum(dtype=np.float64))
    assert totals['lit'] > 0
    # A camera moving along Y and photons moving along Z enter the two media
    # in opposite orders. Their shared interior must still receive light.
    second = fog('Overlapping lit fog', -.26)
    second.scale = (.47, 1.1, 2)
    totals['overlap'] = float(render(out, 'overlap')['Caustics'].sum(dtype=np.float64))
    assert totals['overlap'] > 0
    return totals


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--device', choices=('CPU', 'OPTIX', 'CUDA'), required=True)
    p.add_argument('--output-dir', type=Path, required=True)
    args = p.parse_args(sys.argv[sys.argv.index('--') + 1:])
    args.output_dir.mkdir(exist_ok=True, parents=True)
    result = {'device': args.device, 'linking': linked_mirror(args.device, args.output_dir),
              'fog': volume_boundary(args.device, args.output_dir)}
    (args.output_dir / 'report.json').write_text(json.dumps(result, indent=2))
    print('PHOTON_RECEIVERS_PASSED', args.device, flush=True)
