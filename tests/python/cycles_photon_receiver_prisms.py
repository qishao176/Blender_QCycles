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
from cycles_photon_receiver import alpha, attach_capture, relative_error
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
    transparent = new('ShaderNodeBsdfTransparent')
    surface = new('ShaderNodeOutputMaterial').inputs['Surface']
    capture, _ = attach_capture(tree, transparent.outputs[0], surface)
    return obj, capture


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
    c.photon_caustics_footprint = args.footprint
    if args.footprint == 'GAUSSIAN_SURFACE_DENSITY':
        c.gaussian_surface_support = .055
        bpy.context.view_layer.cycles.use_pass_gaussian_surface = True
    c.photon_caustics_radius = .055
    c.photon_caustics_scatter = c.photon_caustics_noise_strength = 0
    c.use_photon_guiding = c.use_photon_area_guiding = c.use_photon_adaptive_radius = False
    first = prism('Prism A', [(-.18, 3.20), (.18, 3.38), (-.18, 3.38)], 1.50, 8)
    second = prism('Prism B', [(-1.1, .75), (1.1, .75), (1.1, 1.75)], 1.57, 15)
    card, capture = receiver()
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
    if getattr(args, 'refraction', False):
        # Measure the same beam on the actual glass, then from below the prisms.
        # No straight-through card is present in this fixture.
        card.hide_render = True
        second.visible_camera = True
        c.samples = 12
        c.photon_caustics_update_interval = 2
        c.use_auto_tile = c.use_photon_cache = False
        bpy.context.view_layer.cycles.use_pass_caustics = True
        output.path_items.clear()
        publish('Glass', select(second, after_first, 'Total Light'))
        publish('GlassEntry', transmission_count(select(second, after_first, 'Total Light'), 2))
        publish('FloorAB', end)
        publish('FloorFourInterfaces', transmission_count(end, 4))
        publish('Photon', source.outputs['Photon'])
        publish('Total', source.outputs['Total Light'])
        assert not tree.state_error, tree.state_error
        graph = second.active_material.node_tree
        surface = graph.nodes['Material Output'].inputs['Surface']
        shader = graph.nodes['Principled BSDF'].outputs[0]
        camera = scene.camera
        camera.location.z = .55
        base = render(folder, 'glass_unconnected')
        meter, _ = attach_capture(graph, shader, surface, transmission=0)
        gain, straight, refract, boost = meter.inputs
        assert not refract.default_value and boost.default_value == 0
        gain.default_value = 0
        refract.default_value = True
        measured = {'unconnected': base}
        for tag, amount, extra in (('zero', 0, 0), ('unit', 1, 0), ('boost', 1, .5)):
            gain.default_value, boost.default_value = amount, extra
            camera.location.z = .55
            measured['floor_' + tag] = render(folder, 'floor_' + tag)
            camera.location.z = 2.1
            if tag == 'unit':
                bpy.ops.wm.save_as_mainfile(filepath=str(folder / 'glass_meter.blend'), copy=True)
            measured['face_' + tag] = render(folder, 'face_' + tag)
        refract.default_value = False
        camera.location.z = .55
        measured['blocked'] = render(folder, 'blocked')
        report = {tag: {key: float(rgb.sum(dtype=np.float64)) for key, rgb in pic.items()
                        if key.startswith('LPE_') or key in ('Combined', 'Caustics')}
                  for tag, pic in measured.items()}
        floor_ref = base['LPE_FloorFourInterfaces']
        face = measured['face_unit']
        delta = face['LPE_Photon'] - measured['face_zero']['LPE_Photon']
        report['errors'] = errors = {}
        for tag, factor in (('zero', 1), ('unit', 1), ('boost', 2.25)):
            floor_img = measured['floor_' + tag]['LPE_FloorFourInterfaces']
            errors[tag] = relative_error(floor_img, factor * floor_ref)
        for key in ('Combined', 'Caustics', 'LPE_Total'):
            errors[key] = relative_error(face[key] - measured['face_zero'][key], delta)
        errors['entry'] = relative_error(measured['face_boost']['LPE_GlassEntry'], face['LPE_GlassEntry'])
        (folder / 'refraction.json').write_text(json.dumps(report, indent=2), encoding='utf8')
        print('PRISM REFRACTION', args.device, args.footprint, report, flush=True)
        assert floor_ref.sum() > 1 and face['LPE_GlassEntry'].sum() > 1 and delta.sum() > 1
        assert not measured['face_zero']['LPE_Glass'].any()
        assert not measured['blocked']['LPE_FloorAB'].any()
        assert max(errors.values()) < .005, errors
        return
    measurements = {}
    cases = (('white', 1.0, 1.0), ('half', 1.0, .5), ('signed', -.5, 1.25), ('closed', 1.0, 0.0))
    for name, gain, transmission in cases:
        capture.inputs['Capture Gain'].default_value = gain
        capture.inputs['Transmission Gain'].default_value = transmission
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
    for name, gain, transmission in cases:
        image = measurements[name]
        assert relative_error(image['LPE_CardA'], gain * white['LPE_CardA']) < .005, name
        assert relative_error(image['LPE_CardTwoInterfaces'], gain * white['LPE_CardA']) < .005, name
        assert np.max(np.abs(image['LPE_CardAB'])) < 1e-6, name
        # Compare against the bright baseline even when the expected result is black.
        for key in ('LPE_FloorAB', 'LPE_FloorFourInterfaces'):
            error = np.abs(image[key] - transmission * white['LPE_FloorAB']).sum(dtype=np.float64)
            assert error / np.abs(white['LPE_FloorAB']).sum(dtype=np.float64) < .005, (name, key)
    assert relative_error(isolated['LPE_CardA'], white['LPE_CardA']) < .005
    assert relative_error(isolated['Combined'], isolated['LPE_CardA']) < .005
    if args.footprint == 'GAUSSIAN_SURFACE_DENSITY':
        assert relative_error(isolated['Gaussian Radiance'], isolated['LPE_CardA']) < .005
    assert np.max(alpha(folder / 'closed_no_floor.exr')) == 0

    # CardA is the direct route to the camera. With a floor there are also
    # camera-side paths through the second prism, with a diffuse floor bounce.
    # Isolate all measurements at fixed transmission, including negative gain.
    beauty = folder / 'beauty'
    beauty.mkdir(exist_ok=True)
    bpy.context.view_layer.cycles.use_pass_caustics = True
    publish('PrismPhoton', source.outputs['Photon'])
    publish('PrismTotal', source.outputs['Total Light'])
    assert not tree.state_error, tree.state_error
    checks = {}
    measurements['closed_no_floor'] = isolated
    for name, gain, transmission in (*cases, ('closed_no_floor', 1.0, 0.0)):
        floor.hide_render = name == 'closed_no_floor'
        capture.inputs['Transmission Gain'].default_value = transmission
        capture.inputs['Capture Gain'].default_value = gain
        p = render(beauty, name)
        capture.inputs['Capture Gain'].default_value = 0
        q = render(beauty, name + '_zero')
        meter = p['LPE_PrismPhoton'] - q['LPE_PrismPhoton']
        assert not q['LPE_CardA'].any()
        assert relative_error(p['Combined'], measurements[name]['Combined']) < 5e-5
        for channel in ('Combined', 'LPE_PrismTotal', 'Caustics'):
            assert relative_error(p[channel] - q[channel], meter) < 5e-5, (name, channel)
        if args.footprint == 'GAUSSIAN_SURFACE_DENSITY':
            assert relative_error(p['Gaussian Radiance'] - q['Gaussian Radiance'], meter) < 5e-5
        direct = p['LPE_CardA']
        indirect = meter - direct
        if name == 'closed_no_floor':
            assert relative_error(meter, direct) < 5e-5
        else:
            assert np.abs(indirect).sum() > 1
        checks[name] = dict(direct=float(direct.sum(dtype=np.float64)),
                            indirect=float(indirect.sum(dtype=np.float64)),
                            total=float(meter.sum(dtype=np.float64)),
                            combined_error=relative_error(p['Combined'] - q['Combined'], meter))
        if name == 'white':
            reference = meter
        elif name != 'closed_no_floor':
            assert relative_error(meter, gain * reference) < 5e-5
        if args.device == 'CPU' and name == 'closed':
            # With transmission off every photon route ends on the card.
            # Independently reconstruct direct and indirect contributions with
            # the actual per-event contribution query before grouping them.
            import _cycles
            from cycles.lpe_query_worker import QueryFilm
            capture.inputs['Capture Gain'].default_value = gain
            w, h = scene.render.resolution_x, scene.render.resolution_y
            job = dict(scene=scene.name, layer=bpy.context.view_layer.name,
                       rect=(0, 0, w, h), frame_size=(w, h), samples=c.samples,
                       limit=10, total_light=False)
            film = QueryFilm(job, scene)
            _cycles.query_begin(False)
            try:
                render(beauty, 'query')
            finally:
                film.add(_cycles.query_take(True))
            assert np.all(film.counts > 0)
            sets = [np.zeros((w * h, 3), np.float64) for _ in range(2)]
            paths = []
            for (route, photon), pixels in film.routes.items():
                if not photon:
                    continue
                assert route[1][1] == route[2][1] == first.name and route[3][1] == card.name, route
                through_floor = any(v[1] == floor.name for v in route)
                for px, rgb in pixels.items():
                    sets[int(through_floor)][px] += rgb / film.counts[1, px]
                paths.append(dict(route=route, floor=through_floor,
                                  energy=float(sum(rgb.sum() / film.counts[1, px]
                                                   for px, rgb in pixels.items()))))
            assert any(v['floor'] for v in paths) and any(not v['floor'] for v in paths)
            for image, expected in zip(sets, (direct, indirect)):
                assert relative_error(image.reshape(h, w, 3)[::-1], expected) < 5e-5
            (beauty / 'paths.json').write_text(json.dumps(paths, indent=2), encoding='utf-8')
    (beauty / 'checks.json').write_text(json.dumps(checks, indent=2), encoding='utf-8')
    print('PRISM_BEAUTY', args.device, args.footprint, checks, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
    parser.add_argument('--footprint', choices=('FIXED', 'GAUSSIAN_SURFACE_DENSITY'), default='FIXED')
    parser.add_argument('--refraction', action='store_true')
    parser.add_argument('--output-dir', type=Path, required=True)
    run(parser.parse_args(sys.argv[sys.argv.index('--') + 1:]))
