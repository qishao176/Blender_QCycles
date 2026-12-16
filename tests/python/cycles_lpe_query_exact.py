# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Compare detailed query rows with their authored passes, including repeated caster hits."""

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import bpy
import _cycles
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles import lpe_query
from cycles_photon_caustics import configure_scene, material
from cycles_photon_motion_volume import setup
from cycles_sss_passes import render


def query_and_replay(directory, scene, descriptions, photon, device='CPU'):
    layer = bpy.context.view_layer
    layer.lpe_node_tree = None
    origin = 0
    samples = scene.cycles.samples
    if device == 'CPU':
        _cycles.query_begin()
        reference = render(directory, 'query')
        rows, objects, materials, _ = _cycles.query_take(True)
    else:
        from cycles import engine
        from unittest.mock import patch
        # A centered crop contains both filtered and unoccluded shadow connections.
        origin = 12
        samples = 8
        scene.cycles.samples = samples
        scene.cycles.sampling_pattern = 'TABULATED_SOBOL'
        scene.cycles.seed = 17
        scene.render.use_persistent_data = True
        scene.render.use_border = scene.render.use_crop_to_border = True
        scene.render.border_min_x = scene.render.border_min_y = origin / 32
        scene.render.border_max_x = scene.render.border_max_y = (origin + 8) / 32
        packet = []
        original = engine.render

        def sample(render_engine, depsgraph):
            original(render_engine, depsgraph)
            ticket = _cycles.query_gpu_submit(render_engine.session, (32, 32),
                                               (origin, origin, 8, 8), 0, samples)
            error, _, _, data = _cycles.query_gpu_poll(ticket)
            assert not error, error
            packet.extend(data)

        with patch.object(engine, 'render', sample):
            reference = render(directory, 'resident_query')
        rows, objects, materials, _ = packet
        # The resident query hashes the production seed. Replay its exact sequence.
        scene.cycles.seed = 57015348  # hash_uint2(17, 0x51e527)
    passes = {}
    for path, family, entries in rows:
        if family != photon or not path or path[0][2] < 0:
            continue
        sequence = list(reversed(path))
        key = tuple((objects.get(obj), event) for obj, _, event in sequence)
        if key not in descriptions:
            continue
        height, width = reference['Combined'].shape[:2]
        expected = np.zeros((height, width, 3))
        for x, y, r, g, b in entries:
            expected[height - 1 - (y - origin), x - origin] += np.array((r, g, b)) / samples
        assert expected.max() > 0, key
        row = {'photon': photon, 'path': [
            (scene.objects[objects[obj]].type, objects[obj], materials.get(sh, ''), event, obj)
            for obj, sh, event in sequence]}
        for by_material in (False, True):
            old_nodes = set(layer.lpe_node_tree.nodes) if layer.lpe_node_tree else set()
            lpe_query.write_route(layer, row, by_material)
            node = next(n for n in layer.lpe_node_tree.nodes
                        if n not in old_nodes and n.bl_idname == 'LPENodeOutput')
            passes[node.path_items[0].name] = (key, expected)
    assert {key for key, _ in passes.values()} == descriptions, passes.keys()
    actual = render(directory, 'replay')
    for name, (key, expected) in passes.items():
        np.testing.assert_allclose(actual['LPE_' + name], expected, atol=4e-5, rtol=2e-4, err_msg=str(key))


def run(directory, shadow_device):
    args = SimpleNamespace(device='CPU', samples=128, photons=32768)
    scene, mirror, receiver, lamp, _, _, _ = setup(args)
    bpy.data.objects.remove(mirror, do_unlink=True)
    receiver.location.z = -1
    receiver.rotation_euler.x = 0
    scene.camera.location.z = -.5
    scene.camera.rotation_euler = (0, 0, 0)
    scene.cycles.photon_caustics_separate_sampling = False
    scene.cycles.use_photon_guiding = False
    scene.cycles.max_bounces = scene.cycles.glossy_bounces = scene.cycles.transmission_bounces = 12
    bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, .5))
    glass = bpy.context.object
    glass.name = 'Glass slab'
    glass.scale = (5, 5, .25)
    glass.cycles.is_caustics_caster = True
    mat = material('Slab', 'ShaderNodeBsdfGlass', (1, 1, 1))
    mat.node_tree.nodes.get('Glass BSDF').inputs['IOR'].default_value = 2.5
    glass.data.materials.append(mat)
    source, end = (lamp.name, 0), (receiver.name, 1)
    transmit, reflect = (glass.name, 256 | 8), (glass.name, 256 | 4)
    query_and_replay(directory, scene, {(source, transmit, transmit, end),
                                        (source, transmit, reflect, reflect, transmit, end)}, True)

    scene, _, receiver = configure_scene(SimpleNamespace(
        device='CPU', samples=128, resolution=32, light_type='POINT', light_radius=.05))
    scene.cycles.caustics_method = 'MNEE'
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    caster = ('Glass Caster', 256 | 8)
    query_and_replay(directory, scene, {(('Caustic Light', 0), caster, caster, (receiver.name, 1))}, False)

    args.device = shadow_device
    scene, mirror, receiver, lamp, _, _, _ = setup(args)
    bpy.data.objects.remove(mirror, do_unlink=True)
    scene.cycles.caustics_method = 'MNEE' if shadow_device == 'CPU' else 'PHOTON'
    scene.cycles.photon_caustics_separate_sampling = False
    lamp.data.cycles.is_caustics_light = False
    # Hide the filter from the camera. Only direct shadow rays on one side cross it.
    bpy.ops.mesh.primitive_plane_add(size=4, location=(2, 0, 3.5))
    sheet = bpy.context.object
    sheet.name = 'Shadow filter'
    sheet.visible_camera = False
    sheet.data.materials.append(material('Filter', 'ShaderNodeBsdfTransparent', (.5, .75, 1)))
    source, end = (lamp.name, 0), (receiver.name, 1)
    query_and_replay(directory, scene, {(source, end), (source, (sheet.name, 16), end)}, False, shadow_device)
    print('Detailed query caster and transparent-shadow passes match their linear RGB rows')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as temp:
        run(Path(temp), sys.argv[sys.argv.index('--') + 1] if '--' in sys.argv else 'CPU')
