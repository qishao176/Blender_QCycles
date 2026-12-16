# SPDX-License-Identifier: GPL-2.0-or-later
"""CPU query oracle. Only the bounce card receives light directly."""
import argparse
import json
import math
from pathlib import Path
import sys
import time
import bpy
import numpy as np
import _cycles

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_sss_passes import render, material, contribution


def indirect(directory, glossy, device='CPU'):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    c = scene.cycles
    if device == 'CPU':
        c.device = 'CPU'
    else:
        from cycles import engine
        from unittest.mock import patch
        prefs = bpy.context.preferences.addons['cycles'].preferences
        prefs.compute_device_type = device
        prefs.get_device_list(device)
        assert any(d.type == device for d in prefs.devices)
        for entry in prefs.devices:
            entry.use = entry.type == device
        c.device = 'GPU'
        scene.render.use_persistent_data = True
    c.use_denoising = c.use_adaptive_sampling = False
    c.caustics_reflective = True
    c.blur_glossy = 0
    c.diffuse_bounces = c.glossy_bounces = c.max_bounces = 1 if glossy else 3
    c.sample_clamp_direct = c.sample_clamp_indirect = 0
    c.seed = 17
    scene.render.resolution_x, scene.render.resolution_y = 128, 96
    scene.render.resolution_percentage = 100
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    scene.render.use_border = scene.render.use_crop_to_border = True
    scene.render.border_min_y, scene.render.border_max_y = 44/96, 52/96
    bpy.ops.object.camera_add(location=(0, 0, 8 if glossy else 1), rotation=(0, 0, 0))
    scene.camera = bpy.context.object
    scene.camera.data.type = 'ORTHO'
    scene.camera.data.ortho_scale = 8

    def plane(name, location, tilt, shader):
        bpy.ops.mesh.primitive_plane_add(size=40, location=location, rotation=(tilt, 0, 0))
        ob = bpy.context.object
        ob.name = name
        mat, bsdf, _ = material(name + ' Mat', shader, (.75, .75, .75))
        if 'Roughness' in bsdf.inputs:
            bsdf.inputs['Roughness'].default_value = .12 if shader == 'ShaderNodeBsdfAnisotropic' else 0
        ob.data.materials.append(mat)
        return ob

    receiver = plane('Receiver', (0, 0, 0), -math.pi/4 if glossy else 0,
                     'ShaderNodeBsdfAnisotropic' if glossy else 'ShaderNodeBsdfDiffuse')
    card = plane('Bounce Card', (0, 4, 0) if glossy else (0, 0, 2),
                 math.pi/2 if glossy else math.pi, 'ShaderNodeBsdfDiffuse')
    linked = bpy.data.collections.new('Illuminate only bounce card')
    linked.objects.link(card)
    lights = []
    for name, x in (('Left', -2), ('Right', 2)):
        bpy.ops.object.light_add(type='POINT', location=(x, 3, 0) if glossy else (x, 0, 1.4))
        lamp = bpy.context.object
        lamp.name = name
        lamp.data.energy = 100
        lamp.data.shadow_soft_size = 0
        lamp.light_linking.receiver_collection = linked
        lights.append(lamp)
    family = 'Glossy' if glossy else 'Diffuse'
    layer = bpy.context.view_layer
    layer.use_pass_diffuse_direct = layer.use_pass_diffuse_indirect = layer.use_pass_diffuse_color = True
    layer.use_pass_glossy_direct = layer.use_pass_glossy_indirect = layer.use_pass_glossy_color = True
    tree = bpy.data.node_groups.new('Known indirect paths', 'LPENodeTree')
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    references = {}
    for lamp in lights:
        source = tree.nodes.new('LPENodeLight')
        item_input(source).default_value = lamp
        for depth in ((2,) if glossy else (2, 4)):
            surfaces = [(card, 'Diffuse'), (receiver, family)] * (depth//2)
            key = ((lamp.name, '', 0),) + tuple((obj.name, obj.active_material.name, 4 if event == 'Glossy' else 1)
                                                for obj, event in surfaces)
            prefix = lamp.name + str(depth)
            references[key] = prefix
            for mode in ('Object', 'Material'):
                socket = source.outputs['Total Light']
                for obj, event in surfaces:
                    node = tree.nodes.new('LPENode' + mode)
                    item_input(node).default_value = obj if mode == 'Object' else obj.active_material
                    tree.links.new(socket, node.inputs['Light Path'])
                    socket = node.outputs[event]
                output.path_items.new(prefix + mode)
                tree.links.new(socket, item_input(output, len(output.path_items)-1))

    results = []
    for side, center in (('Left', 32), ('Right', 96)):
        x0 = center-4
        scene.render.border_min_x, scene.render.border_max_x = x0/128, (x0+8)/128
        for spp in ((256, 1024) if device == 'CPU' else (64, 256)):
            c.samples = spp
            label = f'indirect_{family}_{side}_{spp}'
            layer.lpe_node_tree = None
            if device == 'CPU':
                _cycles.query_begin()
                baseline = render(directory, label + '_query')
                rows, objects, materials, world = _cycles.query_take(True)
            else:
                # Borrow the existing device after it has rendered the scene. The exact same
                # slice code runs asynchronously at an interactive batch boundary in the UI.
                native_render = engine.render
                packets = []
                def sample_on_resident_gpu(render_engine, depsgraph):
                    native_render(render_engine, depsgraph)
                    for offset in range(0, spp, 8):
                        start = time.perf_counter()
                        ticket = _cycles.query_gpu_submit(render_engine.session, (128, 96),
                                                          (x0, 44, 8, 8), offset, 8)
                        packet = _cycles.query_gpu_poll(ticket)
                        assert packet and not packet[0], packet[:3] if packet else packet
                        packets.append((packet, (time.perf_counter() - start) * 1000))
                with patch.object(engine, 'render', sample_on_resident_gpu):
                    original = render(directory, label + '_' + device)
                assert len(packets) == spp // 8
                rows, objects, materials = [], {}, {}
                for (_, revision, estimate, batch), elapsed in packets:
                    rows.extend(batch[0])
                    objects.update(batch[1])
                    materials.update(batch[2])
                    world = batch[3]
                baseline = {'Combined': np.zeros((8, 8, 3))}
                for path, photon, entries in rows:
                    if not path:
                        for x, y, r, g, b in entries:
                            baseline['Combined'][51-y, x-x0] += (r/spp, g/spp, b/spp)
                print('Resident', device, 'estimated bytes', estimate, flush=True)
                assert estimate > 0
            layer.lpe_node_tree = tree
            assert not tree.state_error, tree.state_error
            passes = render(directory, label + '_reference')
            if device != 'CPU':
                np.testing.assert_allclose(passes['Combined'], original['Combined'], atol=3e-5, rtol=1e-4)
            images = {key: np.zeros((8, 8, 3)) for key in references}
            for path, photon, entries in rows:
                if not path or path[0][2] < 0:
                    continue
                key = tuple((objects[ob], materials[sh] if ev else '', ev) for ob, sh, ev in reversed(path))
                assert not photon and key in images, (label, key, max(abs(r) + abs(g) + abs(b) for x, y, r, g, b in entries))
                for x, y, r, g, b in entries:
                    images[key][51-y, x-x0] += (r/spp, g/spp, b/spp)
            total = sum(images.values())
            maxerr = 0.
            for key, prefix in references.items():
                assert images[key].max() > 0, (label, prefix)
                for mode in ('Object', 'Material'):
                    ref = passes['LPE_' + prefix + mode]
                    if device == 'CPU':
                        np.testing.assert_allclose(images[key], ref, atol=3e-5, rtol=1e-4, err_msg=label + prefix)
                    else:
                        assert abs(images[key].sum() - ref.sum()) < .15 * max(passes['Combined'].sum(), 1e-8)
                    maxerr = max(maxerr, float(np.max(abs(images[key]-ref))))
            np.testing.assert_allclose(total, baseline['Combined'], atol=3e-5, rtol=1e-4)
            if device == 'CPU':
                np.testing.assert_allclose(total, contribution(passes, family, 'Indirect'), atol=3e-5, rtol=1e-4)
            assert not np.any(contribution(passes, family, 'Direct')), label
            dominant = max(images, key=lambda key: images[key].sum())
            assert dominant[0][0] == side, (label, dominant)
            share = images[dominant].sum()/total.sum()
            higher = sum(image.sum() for key, image in images.items() if len(key) == 5)/total.sum()
            results.append(dict(scene=family, side=side, spp=spp, path=references[dominant],
                                share=float(share), four_surface_share=float(higher), max_error=maxerr))
            if device != 'CPU':
                results[-1].update(estimated_bytes=estimate, batch_ms=[ms for packet, ms in packets])
    print('Query indirect:', results, flush=True)
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), required=True)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    args.output_dir.mkdir(exist_ok=True, parents=True)
    records = indirect(args.output_dir, False, args.device) + indirect(args.output_dir, True, args.device)
    (args.output_dir / ('indirect_' + args.device + '.json')).write_text(json.dumps(records, indent=2))
