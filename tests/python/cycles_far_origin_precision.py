# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: Apache-2.0
"""Rigidly translate an entire glass caustic, including the camera and the light.

Run with --suite matrix --cases surface,fixed,differential --samples 192 --photons 131072
--resolution 96. Run the same script with --cases pt --samples 262144 for independent
camera paths. Use --suite regression to measure an executable predating the setting.
Use --cases sources for all six light profiles, or --cases parallel for the zero-spread area.
Run --cases nodes --samples 8 --photons 8192 to verify the joint material and query path.
Use --cases axes_off and --cases axes_on with --resolution 64 --samples 8 --photons 32768
--interval 2 to compare six translations, including a full 0..10 transmission partition.
"""

import json
from pathlib import Path
import sys

import bpy
from mathutils import Euler, Matrix
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_gaussian_surface_density import (
    METHOD, check_channels, fixture, image_errors, integrate, item_input, matched_radiance,
    measure, parse_args, relative_error,
)


def translate_scene(scene, distance):
    transform = (Matrix.Translation((distance, -distance, distance)) @
                 Euler((.38, .3, .23)).to_matrix().to_4x4())
    for obj in scene.objects:
        obj.matrix_world = transform @ obj.matrix_world
    bpy.context.view_layer.update()


def run_sources(args):
    """A zero-spread area projects a point, with exactly one direction and a unit PDF."""
    args.output_dir = args.output_dir.resolve()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    args.matched = True
    rows = []
    kinds = ('parallel',) if args.cases == 'parallel' else ('point', 'sphere', 'spot', 'area', 'parallel', 'sun')
    for kind in kinds:
        origin = {}
        for distance in (0, 10000):
            scene, _, lights, _ = fixture(args, 'A')
            obj = lights[0]
            if kind in {'area', 'parallel'}:
                obj.data.type = 'AREA'
                obj.data.size = 2.4 if kind == 'parallel' else .4
                obj.data.spread = 0 if kind == 'parallel' else np.deg2rad(100)
                obj.data.energy = 20
            elif kind == 'sun':
                obj.data.type = 'SUN'
                obj.data.angle = .02
                obj.data.energy = 2
            elif kind == 'spot':
                obj.data.type = 'SPOT'
                obj.data.shadow_soft_size = .15
                obj.data.spot_blend = .15
                obj.data.spot_size = np.deg2rad(90)
            else:
                obj.data.shadow_soft_size = 0 if kind == 'point' else .25
            obj.data.cycles.is_caustics_light = True
            translate_scene(scene, distance)
            assert not scene.cycles.use_far_origin_precision
            for label, enabled in (('off', False), ('on', True)):
                scene.cycles.use_far_origin_precision = enabled
                name = f'{kind}_{distance}_{label}'
                p = measure(args, 'A', name, save=True)
                if not distance:
                    origin[enabled] = p
                if kind == 'parallel' and distance and not enabled:
                    # The old angular rejection can remove the entire beam. A supported
                    # reference is required for the corrected and near-origin renders.
                    assert np.isfinite(p['Caustics']).all()
                    np.testing.assert_allclose(p['LPE_Key'], p['Caustics'], atol=5e-6, rtol=6e-5)
                    np.testing.assert_allclose(p['lg_Key_Photon'], p['Caustics'], atol=5e-6, rtol=6e-5)
                    np.testing.assert_allclose(p['Gaussian Radiance'], p['Caustics'], atol=5e-6, rtol=6e-5)
                else:
                    check_channels(p, 'A')
                ref = origin[enabled]
                row = dict(name=name, device=args.device, precision=enabled, caustics=integrate(p['Caustics']),
                           matched=integrate(matched_radiance(p)), combined=integrate(p['Combined']),
                           support=integrate(p['Gaussian Support Count']), flux=integrate(p['Gaussian Flux']),
                           confidence=float(p['Gaussian Confidence'].mean()),
                           density=integrate(p['Gaussian Surface Density']),
                           delta=image_errors(p['Caustics'], ref['Caustics']),
                           optical=image_errors(matched_radiance(p), matched_radiance(ref)))
                rows.append(row)
                print('FAR_ORIGIN_SOURCE', name, row['caustics'], row['optical']['energy_relative_error'], flush=True)
                if distance and kind == 'parallel' and enabled:
                    for key in ('delta', 'optical'):
                        assert abs(row[key]['energy_relative_error']) < .1, row
        (args.output_dir / 'sources.json').write_text(json.dumps(rows, indent=2, allow_nan=False), encoding='utf-8')
    print('FAR_ORIGIN_SOURCES_PASSED', args.device, len(rows), flush=True)


def configure(args, method, distance):
    native = method == 'pt'
    scene, _, lights, _ = fixture(args, 'A', method='PT' if native else
                                  METHOD if method == 'surface' else 'PHOTON')
    c = scene.cycles
    if args.suite != 'regression':
        assert not c.bl_rna.properties['use_far_origin_precision'].default
        assert not c.use_far_origin_precision
    if method in {'fixed', 'differential'}:
        c.photon_caustics_footprint = method.upper()
    translate_scene(scene, distance)

    # Classify actual paths through the closed sphere. Never remove odd transmission
    # paths from the render or assume that the six bins exhaust all deeper paths.
    tree = bpy.context.view_layer.lpe_node_tree
    output = next(n for n in tree.nodes if n.bl_idname == 'LPENodeOutput')
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = lights[0]
    for count in range(6):
        event = tree.nodes.new('LPENodeEvent')
        event.event, event.count = 'TRANSMISSION', count
        tree.links.new(source.outputs['Total Light' if native else 'Photon'], event.inputs[0])
        output.path_items.new('ByDepth' + str(count))
        tree.links.new(event.outputs[0], item_input(output, len(output.path_items) - 1))
    bpy.context.view_layer.update()
    assert not tree.state_error and tree.state_count <= 64
    assert scene.render.use_persistent_data
    return scene


def read_result(args, method, distance, label, enabled, save):
    native = method == 'pt'
    name = f'{method}_{distance}_{label}'
    if args.suite != 'regression':
        assert bpy.context.scene.cycles.use_far_origin_precision == enabled
    p = measure(args, 'A', name, save=save, reference=native)
    if native:
        assert not np.any(p['Caustics'])
    else:
        check_channels(p, 'A', diagnostics=method == 'surface')
    total = p['Combined'] if native else p['Caustics']
    matched = matched_radiance(p)
    assert np.isfinite(total).all() and np.isfinite(matched).all()
    parts = [p['LPE_ByDepth' + str(n)] for n in range(6)]
    assert all(np.isfinite(v).all() and v.min() >= 0 for v in parts)
    remainder = total.astype(np.float64) - sum(v.astype(np.float64) for v in parts)
    assert remainder.min() > -5e-5, remainder.min()
    energy = integrate(total)
    assert energy > 0 and integrate(matched) > 0
    row = dict(method=method, distance=distance, name=name, enabled=enabled,
               energy=energy, matched=integrate(matched), peak=float(matched.max()),
               by_depth=[integrate(v) for v in parts], remainder=integrate(remainder),
               odd=integrate(sum(parts[1::2])), combined=integrate(p['Combined']),
               caustics=integrate(p['Caustics']), file='A/' + name + '.exr')
    if method == 'surface':
        row.update(support=integrate(p['Gaussian Support Count']),
                   confidence=float(p['Gaussian Confidence'].mean()),
                   density=integrate(p['Gaussian Surface Density']),
                   query=integrate(p['Gaussian Query']))
        assert row['support'] > 0 and row['density'] > 0
        assert not np.any(p['Gaussian Invalid Cache'])
    return row, p


def repeat_error(p, old):
    keys = ('Combined', 'Caustics', 'LPE_MatchedKey', 'Gaussian Surface Density',
            'Gaussian Radiance', 'Gaussian Support Count', 'Gaussian Confidence')
    assert p.keys() == old.keys()
    errors = {k: relative_error(p[k], old[k]) for k in keys if k in p}
    assert max(errors.values()) < .001, errors
    return errors


def run_nodes(args):
    """Check the material sockets, native query and light ownership in one translated scene."""
    from cycles_gaussian_surface_query import acquire, query_scene
    from cycles_sss_passes import render

    args.output_dir = args.output_dir.resolve()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    scene, mirror, capture = query_scene(args)
    scene.cycles.use_far_origin_precision = True
    layer = bpy.context.view_layer
    layer.update()
    shift = Matrix.Translation((10000, -10000, 10000))
    for obj in scene.objects:
        obj.matrix_world = shift @ obj.matrix_world

    graph = mirror.active_material.node_tree
    path = graph.nodes.new('ShaderNodePhotonPath')
    factor = graph.nodes.new('ShaderNodeMath')
    factor.operation = 'MULTIPLY'
    factor.inputs[1].default_value = 1
    shader = next(node for node in graph.nodes if node.bl_idname == 'ShaderNodeBsdfAnisotropic')
    graph.links.new(path.outputs['Is Photon Ray'], factor.inputs[0])
    graph.links.new(factor.outputs[0], shader.inputs['Color'])
    layer.update()

    stats = dict(device=args.device, checks={})

    def match(name, pixels, expected):
        error = float(relative_error(pixels, expected))
        assert error < 5e-5, (name, error)
        stats['checks'][name] = error

    detail, beauty, meta = acquire(args, 'detail', False)
    total, total_beauty, groups = acquire(args, 'total', True)
    stats.update(detail_rows=len(meta['rows']), total_rows=len(groups['rows']))
    match('combined_modes', beauty, total_beauty)
    lights = ('Key', 'Fill')
    meter = {}

    def select(routes, key, receiver):
        values = [pixels for (chain, photon), pixels in routes.items()
                  if photon and chain[0][1] == key and
                  ('Rear' if any(v[1] == 'Rear' for v in chain) else 'Meter') == receiver]
        assert values and sum(values).max() > 0
        return sum(values)

    for key in lights:
        meter[key] = select(detail, key, 'Meter')
        match(key + '_sensor', select(total, key, 'Meter'), meter[key])
        match(key + '_rear', select(total, key, 'Rear'), select(detail, key, 'Rear'))

    # Match the seed of the resident GPU query for the independent film replay.
    if args.device != 'CPU':
        scene.cycles.seed = 57015348
    tree = bpy.data.node_groups.new('Precision and photon nodes', 'LPENodeTree')
    layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    for key in lights:
        source = tree.nodes.new('LPENodeLight')
        item_input(source).default_value = scene.objects[key]
        for suffix, channel in (('', 'Photon'), ('Total', 'Total Light')):
            output.path_items.new(key + suffix)
            tree.links.new(source.outputs[channel], item_input(output, len(output.path_items) - 1))
    layer.update()
    assert not tree.state_error
    bpy.ops.wm.save_as_mainfile(filepath=str(args.output_dir / 'nodes.blend'), copy=True)
    full = render(args.output_dir, 'full')
    match('film_beauty', full['Combined'], beauty)
    match('film_photons', full['Caustics'], sum(v for (_, photon), v in detail.items() if photon))
    match('radiance', full['Gaussian Radiance'], full['Caustics'])
    assert full['Gaussian Support Count'].max() > 0 and not np.any(full['Gaussian Invalid Cache'])
    capture.inputs['Capture Gain'].default_value = 0
    zero = render(args.output_dir, 'zero')
    for key in lights:
        for channel in ('LPE_' + key, 'lg_' + key + '_Photon', 'Combined_' + key, 'LPE_' + key + 'Total'):
            match(channel, full[channel] - zero[channel], meter[key])
    for channel in ('Combined', 'Caustics', 'Gaussian Radiance'):
        match(channel, full[channel] - zero[channel], sum(meter.values()))
    stats['meter'] = {key: integrate(p) for key, p in meter.items()}
    stats['caustics'] = integrate(full['Caustics'])
    capture.inputs['Capture Gain'].default_value = .75
    factor.inputs[1].default_value = .5
    half = render(args.output_dir, 'half')
    match('photon_path_half', half['Caustics'], full['Caustics'] * .5)
    match('combined_half', full['Combined'] - half['Combined'], full['Caustics'] * .5)
    (args.output_dir / 'nodes.json').write_text(json.dumps(stats, indent=2, allow_nan=False), encoding='utf-8')
    print('FAR_ORIGIN_NODES_PASSED', stats, flush=True)


def slab_depths(args, name):
    """Measure the rest of a ten-bounce slab partition without exceeding 64 LPE states."""
    from cycles_sss_passes import render

    layer = bpy.context.view_layer
    saved = layer.lpe_node_tree
    folder = args.output_dir / 'G'
    folder.mkdir(parents=True, exist_ok=True)
    assert bpy.context.scene.cycles.transmission_bounces == 10
    extra = {}
    for start, counts in ((0, (0, 5, 6, 7)), (8, (8, 9, 10))):
        tree = bpy.data.node_groups.new('Translated slab depths', 'LPENodeTree')
        layer.lpe_node_tree = tree
        try:
            light = tree.nodes.new('LPENodeLight')
            item_input(light).default_value = bpy.context.scene.objects['Key']
            output = tree.nodes.new('LPENodeOutput')
            output.path_items.clear()
            for count in counts:
                event = tree.nodes.new('LPENodeEvent')
                event.event, event.count = 'TRANSMISSION', count
                tree.links.new(light.outputs['Photon'], event.inputs[0])
                output.path_items.new('T' + str(count))
                tree.links.new(event.outputs[0], item_input(output, len(output.path_items) - 1))
            layer.update()
            assert not tree.state_error and tree.state_count <= 64
            pixels = render(folder, f'{name}_depth_{start}')
            if start == 0:
                extra['reference'] = pixels['Caustics']
            else:
                np.testing.assert_allclose(pixels['Caustics'], extra['reference'], atol=5e-6, rtol=6e-5)
            for count in counts:
                extra[count] = pixels['LPE_T' + str(count)]
        finally:
            layer.lpe_node_tree = saved
            layer.update()
            bpy.data.node_groups.remove(tree)
    return extra


def run_axes(args):
    """Keep the camera, source, caster and receiver rigid at six world positions."""
    args.matched = True
    args.output_dir = args.output_dir.resolve()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    enabled = args.cases == 'axes_on'
    positions = [('base', (0, 0, 0)), ('x', (10000, 0, 0)), ('y', (0, -10000, 0)),
                 ('z', (0, 0, 10000)), ('all', (10000, -10000, 10000)), ('neg', (-10000, 10000, -10000))]
    rows = []
    for case in 'ACEGH':
        for name, position in positions:
            scene, _, _, _ = fixture(args, case)
            assert not scene.cycles.use_far_origin_precision
            scene.cycles.use_far_origin_precision = enabled
            transform = Matrix.Translation(position) @ Euler((.38, .3, .23)).to_matrix().to_4x4()
            for obj in scene.objects:
                obj.matrix_world = transform @ obj.matrix_world
            bpy.context.view_layer.update()
            extra = slab_depths(args, name) if case == 'G' else None
            p = measure(args, case, name, save=name == 'all', extra_transmissions=extra)
            rad = matched_radiance(p)
            if name == 'base':
                original = p
            if case == 'H':
                assert not np.any(rad) and not np.any(p['Caustics']) and not np.any(p['Gaussian Support Count'])
            else:
                check_channels(p, case)
            assert not np.any(p['Gaussian Invalid Cache'])
            row = dict(case=case, orientation=name, d=position, matched=integrate(rad), caustics=integrate(p['Caustics']),
                       trans=image_errors(rad, matched_radiance(original)),
                       full=image_errors(p['Caustics'], original['Caustics']),
                       invalid=integrate(p['Gaussian Invalid Cache']), wrong=integrate(p['Gaussian Geometry Rejected']),
                       support=integrate(p['Gaussian Support Count']), density=integrate(p['Gaussian Surface Density']))
            if extra:
                row['depths'] = [integrate(p[f'LPE_Transmission{i}'] if 1 <= i <= 4 else extra[i]) for i in range(11)]
            rows.append(row)
            print('AXIS_TEST', case, name, row['matched'], row['trans']['energy_relative_error'],
                  row['caustics'], flush=True)
        (args.output_dir / 'axes.json').write_text(json.dumps(rows, indent=2, allow_nan=False), encoding='utf-8')
    print('AXES_TESTED', len(rows), flush=True)


def run(args):
    if args.cases in {'axes_off', 'axes_on'}:
        return run_axes(args)
    if args.cases in {'sources', 'parallel'}:
        return run_sources(args)
    if args.cases == 'nodes':
        return run_nodes(args)
    args.matched = True
    args.output_dir = args.output_dir.resolve()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    old = args.suite == 'regression'
    distances = (0, 10000) if args.suite == 'smoke' else (0, 100, 1000, 10000)
    methods = (args.cases or 'surface').split(',')
    rows = []
    for method in methods:
        assert method in {'pt', 'fixed', 'differential', 'surface'}
        origin = {}
        for distance in distances:
            scene = configure(args, method, distance)
            samples = {}
            for enabled in ((False,) if old else (False, True)):
                if enabled:
                    scene.cycles.use_far_origin_precision = True
                label = 'on' if enabled else 'off'
                row, p = read_result(args, method, distance, label, enabled, True)
                if distance == 0:
                    origin[enabled] = p
                row['translation'] = image_errors(matched_radiance(p), matched_radiance(origin[enabled]))
                row['total_translation'] = image_errors(
                    p['Caustics'], origin[enabled]['Caustics']) if method != 'pt' else None
                samples[enabled] = row, p
                rows.append(row)
                print('FAR_ORIGIN', name_for_log(row), flush=True)
            if old:
                continue
            off, original = samples[False]
            on, corrected = samples[True]
            on['vs_off'] = image_errors(matched_radiance(corrected), matched_radiance(original))
            if distance != 10000:
                continue

            if method == 'surface':
                # No save or scene reload between these edits. A stale light map may
                # otherwise pass a cold-start comparison even with the wrong setting.
                for label, enabled in (('restored', False), ('reenabled', True)):
                    scene.cycles.use_far_origin_precision = enabled
                    row, p = read_result(args, method, distance, label, enabled, False)
                    row['replay'] = repeat_error(p, samples[enabled][1])
                    rows.append(row)
                for enabled in (False, True):
                    saved = args.output_dir / 'A' / (samples[enabled][0]['name'] + '.blend')
                    bpy.ops.wm.open_mainfile(filepath=str(saved), load_ui=False, use_scripts=False)
                    assert bpy.context.scene.cycles.use_far_origin_precision == enabled
                    label = 'reopened_on' if enabled else 'reopened_off'
                    row, p = read_result(args, method, distance, label, enabled, False)
                    row['replay'] = repeat_error(p, samples[enabled][1])
                    rows.append(row)

            if args.seed == 17 and (method != 'pt' or args.samples >= 32768):
                # Compare the matched LPE and the complete estimate independently.
                # A brighter but still incorrectly classified contribution cannot pass.
                error = abs(on['translation']['energy_relative_error'])
                assert error < .035 and error < abs(off['translation']['energy_relative_error']), (on, off)
                assert on['odd'] < .1 * off['odd'] + .0001 * off['matched'], (on, off)
                if method != 'pt':
                    assert abs(on['total_translation']['energy_relative_error']) < .035, on
        (args.output_dir / 'precision.json').write_text(
            json.dumps(dict(device=args.device, samples=args.samples, resolution=args.resolution,
                            photons=args.photons, rows=rows), indent=2, allow_nan=False), encoding='utf-8')
    print('FAR_ORIGIN_PRECISION_PASSED', args.device, len(rows), flush=True)


def name_for_log(row):
    return (row['name'], row['matched'], row['odd'], row['translation']['energy_relative_error'])


if __name__ == '__main__':
    run(parse_args())
