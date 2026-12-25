# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: Apache-2.0
"""Check contribution discovery, grouping and native LPE replay for Gaussian receivers.

Use blender -b --factory-startup -t 6 --python-exit-code 1 -P <this script> --
  --output-dir DIR --device CPU|CUDA|OPTIX
"""

import json
from pathlib import Path
import sys
from unittest.mock import patch

import bpy
import _cycles
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles import engine, lpe_query
from cycles.lpe_query_worker import QueryFilm
from cycles_gaussian_surface_density import METHOD, attach_outputs, parse_args
from cycles_photon_motion_volume import setup
from cycles_photon_receiver import attach_capture, relative_error
from cycles_sss_passes import render


def query_scene(args):
    scene, mirror, receiver, key, _, _, _ = setup(args)
    layer = bpy.context.view_layer
    layer.lpe_node_tree = None
    scene.render.use_compositing = False
    scene.render.use_persistent_data = True
    c = scene.cycles
    c.use_auto_tile = c.use_photon_cache = c.use_photon_adaptive_radius = False
    c.use_photon_guiding = c.use_photon_area_guiding = False
    c.photon_caustics_footprint = METHOD
    c.gaussian_surface_support = .18
    c.photon_caustics_separate_sampling = False
    c.photon_caustics_update_interval = args.interval
    c.sampling_pattern = 'TABULATED_SOBOL'
    c.seed = 17
    layer.cycles.use_pass_gaussian_surface = True
    key.name = 'Key'
    key.data.cycles.max_bounces = 1
    fill = key.copy()
    fill.data = key.data.copy()
    fill.name = 'Fill'
    scene.collection.objects.link(fill)
    fill.data.energy *= .625
    fill.data.color = (.12, .25, 1)
    key.data.color = (1, .18, .09)
    key.location.x, fill.location.x = -.25, .25
    mirror.visible_camera = False
    scene.camera.location.z = 3.05
    receiver.name = 'Rear'
    card = receiver.copy()
    card.data = receiver.data.copy()
    scene.collection.objects.link(card)
    card.name = 'Meter'
    card.location.z = 3.25
    card.cycles.is_caustics_caster = False
    mat = bpy.data.materials.new('Transparent meter')
    mat.use_nodes = True
    card.active_material = mat
    graph = mat.node_tree
    graph.nodes.clear()
    capture, _ = attach_capture(graph, graph.nodes.new('ShaderNodeBsdfTransparent').outputs[0],
                                graph.nodes.new('ShaderNodeOutputMaterial').inputs['Surface'])
    capture.inputs['Capture Gain'].default_value = .75
    attach_outputs([key, fill], [mirror], False)
    scene.render.use_border = scene.render.use_crop_to_border = True
    scene.render.border_min_x = scene.render.border_min_y = 12 / 32
    scene.render.border_max_x = scene.render.border_max_y = 20 / 32
    return scene, mirror, capture


def acquire(args, name, total):
    scene = bpy.context.scene
    job = dict(rect=(12, 12, 8, 8), frame_size=(32, 32), layer=bpy.context.view_layer.name,
               scene=scene.name, samples=args.samples, limit=10, total_light=total)
    film = QueryFilm(job, scene)
    if args.device == 'CPU':
        _cycles.query_begin(total)
        try:
            render(args.output_dir, name)
        finally:
            film.add(_cycles.query_take(True))
    else:
        native = engine.render
        batches = []

        def query(owner, graph):
            native(owner, graph)
            ticket = _cycles.query_gpu_submit(owner.session, job['frame_size'], job['rect'],
                                               0, args.samples, total)
            error, _, _, data = _cycles.query_gpu_poll(ticket)
            assert not error, error
            batches.append(data)

        # Issue the actual native query on the resident scene before Cycles releases it.
        with patch.object(engine, 'render', query):
            render(args.output_dir, name)
        assert len(batches) == 1
        film.add(batches[0])
    meta, images = film.packet(True)
    assert np.all(film.counts[0] == args.samples), film.counts
    assert len(images) == len(meta['rows']) + 1
    assert 0 < len(meta['rows']) <= job['limit']
    shares = [row['share'] for row in meta['rows']]
    assert shares == sorted(shares, reverse=True) and abs(sum(shares) - 1) < 1e-6
    job['limit'] = 2
    top, subset = film.packet(True)
    assert top['rows'] == meta['rows'][:2] and np.array_equal(subset, images[:len(subset)])
    (args.output_dir / (name + '.json')).write_text(json.dumps(meta, indent=2), encoding='utf-8')
    np.save(args.output_dir / (name + '_previews.npy'), images)
    values = {}
    for (chain, photon), pixels in film.routes.items():
        flat = np.zeros_like(film.beauty[0])
        for i, rgb in pixels.items():
            flat[i] += rgb
        values[chain, photon] = flat.reshape(8, 8, 3)[::-1] / args.samples
    combined = film.beauty.sum(axis=0).reshape(8, 8, 3)[::-1] / args.samples
    print('QUERY', name, meta, flush=True)
    assert relative_error(sum(values.values()), combined) < 5e-5
    return values, combined, meta


def run(args):
    args.output_dir.mkdir(parents=True, exist_ok=True)
    scene, mirror, capture = query_scene(args)
    layer = bpy.context.view_layer
    report = dict(device=args.device, samples=args.samples, checks={})

    def match(name, actual, expected):
        error = relative_error(actual, expected)
        report['checks'][name] = error
        print('QUERY_MATCH', name, error, flush=True)
        assert error < 5e-5, (name, error)

    detail, combined, meta = acquire(args, 'detailed', False)
    grouped, group_combined, total_meta = acquire(args, 'total', True)
    report['rows'] = meta['rows']
    report['total_rows'] = total_meta['rows']
    assert all(not v[3] for chain, _ in grouped for v in chain)
    match('combined_modes', group_combined, combined)
    match('sum_paths', sum(detail.values()), combined)
    def receiver(path):
        return 'Rear' if any(v[1] == 'Rear' for v in path) else 'Meter'

    for light in ('Key', 'Fill'):
        for obj in ('Meter', 'Rear'):
            def selected(routes):
                return [rgb for (path, photon), rgb in routes.items()
                        if photon and path[0][1] == light and receiver(path) == obj]
            values = selected(detail)
            assert values and sum(values).max() > 0, (light, obj)
            match('group_' + light + '_' + obj, sum(selected(grouped)), sum(values))
    for path, photon in detail:
        if photon:
            assert path[1][1] == mirror.name and path[1][3] == 256 | 4
            events = [(v[1], v[3]) for v in path[2:]]
            assert events in ([('Meter', 1)], [('Meter', 256 | 16), ('Rear', 1), ('Meter', 16)]), path
    # GPU queries have a private hash of the production seed. Reproduce it
    # with Tabulated Sobol for a pixelwise, independent offline comparison.
    if args.device != 'CPU':
        scene.cycles.seed = 57015348  # hash_uint2(17, 0x51e527)

    def write_routes(rows, name):
        layer.lpe_node_tree = None
        replay = {}
        for row in rows:
            if row['path'][1][1] != mirror.name:
                continue
            for material in (False, True):
                before = set(layer.lpe_node_tree.nodes) if layer.lpe_node_tree else set()
                lpe_query.write_route(layer, row, material)
                node = next(n for n in layer.lpe_node_tree.nodes
                            if n not in before and n.bl_idname == 'LPENodeOutput')
                replay[node.path_items[0].name] = (row['path'], material)
        return replay, render(args.output_dir, name)

    replay, p = write_routes(meta['rows'], 'replay')
    assert len(replay) == 8, replay
    assert p['Gaussian Support Count'].max() > 0
    match('combined', combined, p['Combined'])
    match('caustics', sum(rgb for (_, photon), rgb in detail.items() if photon), p['Caustics'])
    match('gaussian', p['Gaussian Radiance'], p['Caustics'])
    for light in ('Key', 'Fill'):
        for photons in (True, False):
            result = sum(v for (route, photon), v in detail.items()
                         if route[0][1] == light and (photon or not photons))
            name = 'lg_' + light + '_Photon' if photons else 'Combined_' + light
            match(name, result, p[name])
    for channel, (route, material) in replay.items():
        key = ('mat_' if material else 'obj_') + route[0][1] + '_' + receiver(route)
        match(key, p['LPE_' + channel], detail[route, True])

    total_routes, q = write_routes(total_meta['rows'], 'total_replay')
    assert len(total_routes) == 8, total_routes
    for channel, (route, material) in total_routes.items():
        key = ('total_mat_' if material else 'total_obj_') + route[0][1] + '_' + receiver(route)
        expected = sum(v for (path, photon), v in grouped.items() if route == path)
        match(key, q['LPE_' + channel], expected)

    layer.lpe_node_tree = None
    scene.cycles.seed = 17
    # A persistent scene must invalidate the contribution query and photon
    # evidence when only per-light depth changes. Admit one camera bounce on
    # the rear receiver. A second path now visits Meter, Rear, Meter in the
    # same order but with the light/camera boundary on the opposite side.
    lights = (scene.objects['Key'], scene.objects['Fill'])
    for lamp in lights:
        lamp.data.cycles.max_bounces = 2
    relay, relay_image, relay_meta = acquire(args, 'indirect', False)
    relay_total, total_image, relay_total_meta = acquire(args, 'indirect_total', True)
    match('indirect_modes', total_image, relay_image)
    report['indirect_rows'] = relay_meta['rows']
    report['indirect_total_rows'] = relay_total_meta['rows']
    if args.device != 'CPU':
        scene.cycles.seed = 57015348
    for is_total, signals, rows in ((False, relay, relay_meta['rows']),
                                    (True, relay_total, relay_total_meta['rows'])):
        selected_rows = []
        for row in rows:
            path = row['path']
            if len(path) != 5 or path[1][1] != mirror.name or path[2][1] != 'Meter':
                continue
            if not is_total and path[2][3] & 256:
                continue
            assert path[3][1] == 'Rear' and path[4][1] == 'Meter', path
            if not is_total:
                assert [v[3] for v in path[1:]] == [256 | 4, 1, 1, 16]
            selected_rows.append(row)
        prefix = 'indirect_total_' if is_total else 'indirect_'
        channels, p = write_routes(selected_rows, prefix + 'replay')
        assert len(channels) == 4, channels
        match(prefix + 'combined', relay_image, p['Combined'])
        match(prefix + 'photons', sum(v for (_, photon), v in relay.items() if photon), p['Caustics'])
        for name, (route, material) in channels.items():
            expected = sum(v for (path, _), v in signals.items() if route == path)
            assert expected.max() > 0
            match(prefix + ('mat_' if material else 'obj_') + route[0][1],
                  p['LPE_' + name], expected)
    layer.lpe_node_tree = None
    scene.cycles.seed = 17
    for lamp in lights:
        lamp.data.cycles.max_bounces = 1
    restored, restored_image, _ = acquire(args, 'restored', False)
    assert restored.keys() == detail.keys()
    match('depth_restored', restored_image, combined)
    for i, route in enumerate(detail):
        match('depth_restored_path_%d' % i, restored[route], detail[route])

    capture.inputs['Capture Gain'].default_value = 0
    zero, residual, _ = acquire(args, 'zero_gain', False)
    assert not any(photon and receiver(path) == 'Meter' for path, photon in zero)
    match('meter_delta', combined - residual,
          sum(v for (path, photon), v in detail.items() if photon and receiver(path) == 'Meter'))
    mirror.hide_render = True
    empty, _, _ = acquire(args, 'no_caster', False)
    assert not any(photon for path, photon in empty)
    report.update(zero_gain_removed=True, no_caster_removed=True)
    # Leave a real two-lamp scene for cycles_lpe_query_ipr.py --photon-scene.
    mirror.hide_render = False
    capture.inputs['Capture Gain'].default_value = .75
    scene.render.use_border = scene.render.use_crop_to_border = False
    scene.cycles.photon_caustics_separate_sampling = True
    scene.cycles.photon_caustics_sampling_budget = 'INDEPENDENT'
    scene.cycles.photon_caustics_samples = 8
    scene.cycles.photon_cache_order = 'BEFORE'
    area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
    space = area.spaces.active
    space.camera = scene.camera
    space.shading.use_scene_lights_render = space.shading.use_scene_world_render = True
    layer.update()
    # A background RegionView3D has no GL context for update(). Align the scene
    # with its existing camera transform, leaving all relative transforms intact.
    transform = space.region_3d.view_matrix.inverted() @ scene.camera.matrix_world.inverted()
    for obj in scene.objects:
        if not obj.parent:
            obj.matrix_world = transform @ obj.matrix_world
    layer.update()
    bpy.ops.wm.save_as_mainfile(filepath=str(args.output_dir / 'query_ipr.blend'), copy=True)
    (args.output_dir / 'query.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('GAUSSIAN_CONTRIBUTION_QUERY_PASSED', args.device, len(report['checks']), flush=True)


if __name__ == '__main__':
    run(parse_args())
