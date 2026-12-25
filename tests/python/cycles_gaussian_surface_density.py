# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: Apache-2.0
"""Scene-linear surface-density tests. Every measurement comes from a real multilayer EXR.

blender -b --factory-startup --python-exit-code 1 -P cycles_gaussian_surface_density.py -- \
    --output-dir DIR --device CPU --suite smoke

Run reference and regression suites with a pre-change executable too. No user scenes
are opened. The camera looks at the receiver from below the optics so the single
receiver BSDF, pass sums and native PT indirect component are directly measurable.
"""

import argparse
import json
import math
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_photon_caustics import configure_scene, material
from cycles_sss_passes import read_passes

METHOD = 'GAUSSIAN_SURFACE_DENSITY'
CASES = {
    'A': 'glass_floor',
    'B': 'glass_then_mirror',
    'C': 'rough_glossy',
    'D': 'two_lights',
    'E': 'ordered_transmission',
    'F': 'dispersive_prism',
    'G': 'thin_edge',
    'H': 'occluded_sheet',
    'I': 'moving_optics',
    'J': 'legacy_controls',
}
ALBEDO = (0.65, 0.65, 0.65)
DIAGNOSTICS = ('Flux', 'Surface Density', 'Radiance', 'Confidence', 'Support Count',
               'Nearest Distance', 'Condition', 'Anisotropy', 'Rejected Count', 'Roughness',
               'Query', 'Low Confidence', 'No Support', 'Geometry Rejected', 'Invalid Cache',
               'Incompatible')


def glass_box(name, center, size, *, ior=1.5):
    bpy.ops.mesh.primitive_cube_add(size=1, location=center)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = size
    obj.cycles.is_caustics_caster = True
    mat = material(name, 'ShaderNodeBsdfGlass', (1, 1, 1))
    next(n for n in mat.node_tree.nodes if n.type == 'BSDF_GLASS').inputs['IOR'].default_value = ior
    obj.data.materials.append(mat)
    return obj


def wedge(scene):
    caster = scene.objects['Glass Caster']
    mesh = bpy.data.meshes.new('Dispersive wedge')
    xy = [(-.085, -.55), (.085, -.55), (.085, .55), (-.085, .55)]
    mesh.from_pydata([(x, y, 2 + x * math.tan(math.radians(30))) for x, y in xy] +
                     [(x, y, 2.14) for x, y in xy], [],
                     [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5),
                      (2, 3, 7, 6), (3, 0, 4, 7)])
    mesh.update()
    caster.data = mesh
    caster.location = (0, 0, 0)
    mat = bpy.data.materials.new('Abbe 6')
    mat.use_nodes = True
    mat.cycles.caustics_refractive = True
    bsdf = mat.node_tree.nodes['Principled BSDF']
    for key, value in (('IOR', 1.5), ('Transmission Weight', 1), ('Roughness', 0),
                       ('Base Color', (1, 1, 1, 1)), ('Transmission Dispersion Scale', 1),
                       ('Transmission Dispersion Abbe Number', 6)):
        bsdf.inputs[key].default_value = value
    mesh.materials.append(mat)
    return caster


def attach_outputs(lights, chain, with_lpe):
    layer = bpy.context.view_layer
    layer.cycles.use_pass_caustics = True
    for light in lights:
        layer.lightgroups.add(name=light.name).use_pass_photon = True
        light.lightgroup = light.name
    if not with_lpe:
        return
    tree = bpy.data.node_groups.new('Gaussian attribution', 'LPENodeTree')
    layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()

    def publish(name, socket):
        output.path_items.new(name)
        tree.links.new(socket, item_input(output, len(output.path_items) - 1))

    def select(objects, socket):
        for obj in objects:
            node = tree.nodes.new('LPENodeObject')
            item_input(node).default_value = obj
            tree.links.new(socket, node.inputs['Light Path'])
            socket = node.outputs['Caustics']
        return socket

    for light in lights:
        source = tree.nodes.new('LPENodeLight')
        item_input(source).default_value = light
        publish(light.name, source.outputs['Photon'])
        publish(light.name + 'Total', source.outputs['Total Light'])
        if light == lights[0]:
            publish('Chain', select(chain, source.outputs['Photon']))
            if len(chain) > 1:
                publish('Reversed', select(reversed(chain), source.outputs['Photon']))
                event = tree.nodes.new('LPENodeEvent')
                event.event, event.count = 'TRANSMISSION', 4 if chain[1].name == 'Plate' else 2
                tree.links.new(select(chain, source.outputs['Photon']), event.inputs[0])
                publish('Counted', event.outputs[0])
    assert not tree.state_error, tree.state_error


def match_transport(case, lights, *, photon):
    """Select the same bounce counts in native PT and the estimator's replay.

    The isolated scene has one visible ground. Select two specular transmissions
    through the glass, four for the extra plate. B has a mirror on the light side,
    C has a glossy receiver. Exclude longer paths such as internal reflections.
    """
    layer = bpy.context.view_layer
    if not layer.lpe_node_tree:
        layer.lpe_node_tree = bpy.data.node_groups.new('Native optical paths', 'LPENodeTree')
    tree = layer.lpe_node_tree
    output = next((n for n in tree.nodes if n.bl_idname == 'LPENodeOutput'), None)
    if output is None:
        output = tree.nodes.new('LPENodeOutput')
        output.path_items.clear()
    for light in lights:
        source = tree.nodes.new('LPENodeLight')
        item_input(source).default_value = light
        previous = source.outputs['Photon' if photon else 'Total Light']
        for event, number in (('TRANSMISSION', 4 if case == 'E' else 2),
                              ('GLOSSY', int(case in {'B', 'C'})),
                              ('DIFFUSE', int(case != 'C'))):
            count = tree.nodes.new('LPENodeEvent')
            count.event, count.count = event, number
            tree.links.new(previous, count.inputs[0])
            previous = count.outputs[0]
        output.path_items.new('Matched' + light.name)
        tree.links.new(previous, item_input(output, len(output.path_items) - 1))
        if photon and case in {'F', 'G'}:
            # A selected two-transmission path and the complete light contribution
            # are different observables. At high sample counts the device tracer can
            # also report rare third intersections on these closed, thin meshes.
            for number in range(1, 5):
                count = tree.nodes.new('LPENodeEvent')
                count.event, count.count = 'TRANSMISSION', number
                tree.links.new(source.outputs['Photon'], count.inputs[0])
                output.path_items.new(f'Transmission{number}')
                tree.links.new(count.outputs[0], item_input(output, len(output.path_items) - 1))
    assert not tree.state_error, tree.state_error
    assert tree.state_count <= 64, tree.state_count


def matched_radiance(passes):
    return passes['LPE_MatchedKey'] + passes.get('LPE_MatchedFill', 0)


def check_transmission_partition(passes, extra_transmissions=None):
    """Independently verify the selected optical path and every measured photon."""
    counts = [passes[f'LPE_Transmission{i}'] for i in range(1, 5)]
    full = passes['Caustics']
    selected = matched_radiance(passes)
    np.testing.assert_allclose(selected, counts[1], atol=5e-6, rtol=6e-5)
    other = counts[0] + counts[2] + counts[3]
    if extra_transmissions is not None:
        # The translated thin-slab test also records zero and five through ten
        # transmissions in separate renders. Ordinary fixtures still require
        # the original four measured bins to exhaust their entire photon pass.
        assert set(extra_transmissions) == {'reference', 0, 5, 6, 7, 8, 9, 10}
        np.testing.assert_allclose(extra_transmissions['reference'], full, atol=5e-6, rtol=6e-5)
        rest = [extra_transmissions[i] for i in (0, 5, 6, 7, 8, 9, 10)]
        assert all(np.isfinite(v).all() and v.min() >= 0 for v in rest)
        other = other + sum(rest)
        counts = rest[:1] + counts + rest[1:]
    np.testing.assert_allclose(sum(counts), full, atol=5e-6, rtol=6e-5)
    np.testing.assert_allclose(selected + other, full, atol=5e-6, rtol=6e-5)
    return {'by_count': [stats(v) for v in counts],
            'selected_max_error': max_error(selected, counts[1]),
            'partition_max_error': max_error(sum(counts), full),
            'other_absolute_fraction': integrate(np.abs(other)) / max(1e-12, integrate(np.abs(full)))}


def fixture(args, case, method=METHOD, *, with_lpe=True, diagnostics=True):
    sun = case in {'F', 'G'}
    scene, lamp, receiver = configure_scene(SimpleNamespace(
        device=args.device, samples=args.samples, resolution=args.resolution,
        light_type='SUN' if sun else 'POINT', light_radius=.12))
    scene.render.use_persistent_data = True
    scene.render.use_compositing = False
    scene.render.threads_mode = 'FIXED'
    scene.render.threads = args.threads
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    scene.render.image_settings.exr_codec = 'ZIP'
    scene.render.film_transparent = False
    c = scene.cycles
    c.use_auto_tile = False
    c.caustics_method = 'MNEE' if method == 'PT' else 'PHOTON' if method == METHOD else method
    c.diffuse_bounces = 1
    c.photon_caustics_separate_sampling = False
    c.use_photon_cache = False
    c.photon_caustics_count = args.photons
    c.photon_caustics_update_interval = args.interval
    c.photon_caustics_gather_max = 0
    c.photon_caustics_footprint = METHOD if method == METHOD else 'DIFFERENTIAL'
    c.photon_caustics_scatter = c.photon_caustics_differential_scatter = 0.0
    c.photon_caustics_noise_strength = c.photon_caustics_ellipse_noise_strength = 0.0
    c.use_photon_guiding = c.use_photon_area_guiding = c.use_photon_adaptive_radius = False
    c.use_photon_query_index = True
    c.seed = args.seed
    c.photon_caustics_radius = args.support
    layer = bpy.context.view_layer
    layer.use_pass_diffuse_direct = layer.use_pass_diffuse_indirect = layer.use_pass_diffuse_color = True
    layer.use_pass_glossy_direct = layer.use_pass_glossy_indirect = layer.use_pass_glossy_color = True
    if method == METHOD:
        c.gaussian_surface_support = args.support
        c.gaussian_surface_neighbors = args.neighbors
        layer.cycles.use_pass_gaussian_surface = diagnostics
    camera = scene.camera
    camera.location = (0, 0, .55)
    camera.rotation_euler = (0, 0, 0)
    camera.data.type = 'ORTHO'
    camera.data.ortho_scale = 2.4
    camera.data.clip_start = .001
    key = scene.objects['Caustic Light']
    key.name = 'Key'
    key.location = (0, 0, 4.6)
    key.rotation_euler = (0, 0, 0)
    caster = scene.objects['Glass Caster']
    # BMesh may enumerate otherwise identical sphere faces in different orders.
    # Finite light emission samples triangle IDs. Keep both IDs and winding stable
    # for independent invocations of the pre-change and current executables.
    source = caster.data
    sphere = bpy.data.meshes.new('Ordered glass sphere')
    sphere.from_pydata([tuple(v.co) for v in source.vertices], [],
                       sorted(tuple(f.vertices) for f in source.polygons), shade_flat=False)
    sphere.materials.append(source.materials[0])
    sphere.update()
    caster.data = sphere
    caster.location = (0, 0, 1.45)
    lights, chain = [key], [caster]
    if case == 'B':
        key.location.z = 5.2
        caster.location.z = 3.1
        bpy.ops.mesh.primitive_plane_add(size=2.6, location=(0, 0, 1.5),
                                         rotation=(0, math.radians(67.5), 0))
        mirror = bpy.context.object
        mirror.name = 'Mirror'
        mirror.cycles.is_caustics_caster = True
        mirror.data.materials.append(material('Ideal mirror', 'ShaderNodeBsdfAnisotropic', (1, 1, 1)))
        chain.append(mirror)
        camera.location.x = 1.5
        camera.location.z = .22
        camera.data.ortho_scale = 2.3
    elif case == 'C':
        receiver.data.materials[0] = material('First rough reflection', 'ShaderNodeBsdfAnisotropic',
                                              (.65, .5, .32), .36)
    elif case == 'D':
        key.data.color = (1.0, 0.0, 0.0)
        key.location.x = -.68
        fill = key.copy()
        fill.data = key.data.copy()
        fill.name = 'Fill'
        fill.data.color = (0.0, 0.0, 1.0)
        fill.data.energy *= .7
        fill.location.x = .68
        scene.collection.objects.link(fill)
        lights.append(fill)
    elif case == 'E':
        chain.append(glass_box('Plate', (0, 0, .72), (1.5, 1.5, .08), ior=1.4))
    elif case == 'F':
        lamp.angle = .045
        chain = [wedge(scene)]
        camera.location.x = -.86
        camera.data.ortho_scale = 1.35
        c.caustics_reflective = False
    elif case == 'G':
        bpy.data.objects.remove(caster, do_unlink=True)
        chain = [glass_box('Narrow glass', (0, 0, 1), (.060, 1.12, .08))]
        lamp.angle = .018
        camera.data.ortho_scale = 1.0
        c.caustics_reflective = False
    elif case == 'H':
        # A second, separate receiver catches the whole beam just above this camera.
        # A large spatial-only filter would leak it onto the underlying sheet.
        bpy.ops.mesh.primitive_plane_add(size=12, location=(0, 0, .015))
        blocker = bpy.context.object
        blocker.name = 'Occluding receiver'
        blocker.data.materials.append(receiver.data.materials[0])
        camera.location.z = .0075
    elif case == 'J':
        camera.data.type = 'PERSP'
        camera.data.lens = 10.0

    if method == 'PT':
        # Disable shadow-caustics participation, including MNEE, but leave native
        # glossy and refractive paths enabled. Only the ground is visible.
        for light in lights:
            light.data.cycles.is_caustics_light = False
        for obj in chain:
            obj.cycles.is_caustics_caster = False
        receiver.cycles.is_caustics_receiver = False
        with_lpe = False
    attach_outputs(lights, chain, with_lpe)
    if getattr(args, 'matched', False):
        match_transport(case, lights, photon=(method != 'PT'))
    bpy.context.view_layer.update()
    return scene, receiver, lights, chain


def integrate(values):
    return float(np.sum(values, dtype=np.float64))


def max_error(left, right):
    return float(np.max(np.abs(left - right)))


def relative_error(left, right):
    return integrate(np.abs(left - right)) / max(1e-12, integrate(np.abs(right)))


def stats(values):
    return {'sum': integrate(values), 'peak': float(values.max()), 'mean': float(values.mean()),
            'min': float(values.min()), 'nonzero': int(np.count_nonzero(values))}


def reference_component(p):
    return (p['Diffuse Indirect'] * p['Diffuse Color'] +
            p['Glossy Indirect'] * p['Glossy Color'])


def image_errors(actual, expected):
    a, b = actual.astype(np.float64), expected.astype(np.float64)
    peak = float(np.max(b))
    return {'mae': float(np.abs(a - b).mean()), 'rmse': float(np.sqrt(np.mean((a - b)**2))),
            'relative_l1': relative_error(a, b) if integrate(np.abs(b)) else None,
            'reference_peak': peak, 'reference_integral': integrate(b),
            'peak_error': float(a.max() - peak),
            'peak_relative_error': float(a.max() / peak - 1) if peak > 0 else None,
            'energy_relative_error': integrate(a) / integrate(b) - 1 if integrate(b) else None}


def measure(args, case, name, *, save=False, reference=False, extra_transmissions=None):
    directory = args.output_dir / case
    directory.mkdir(parents=True, exist_ok=True)
    scene = bpy.context.scene
    scene.render.filepath = str((directory / (name + '.exr')).resolve())
    if save:
        bpy.ops.wm.save_as_mainfile(filepath=str(directory / (name + '.blend')), copy=True)
    print('GSD_BEGIN', case, name, flush=True)
    start = time.perf_counter()
    outcome = bpy.ops.render.render(write_still=True)
    elapsed = time.perf_counter() - start
    print('GSD_END', case, name, elapsed, flush=True)
    assert outcome == {'FINISHED'}, outcome
    p = read_passes(scene.render.filepath)
    gaussian = scene.cycles.caustics_method == 'PHOTON' and scene.cycles.photon_caustics_footprint == METHOD
    rad = reference_component(p) if reference else p.get('Caustics', p.get('Gaussian Radiance', p['Combined']))
    report = {
        'case': CASES[case], 'name': name, 'build': bpy.app.build_hash.decode(),
        'build_time': bpy.app.build_time.decode(), 'seconds': elapsed,
        'device': args.device, 'samples': scene.cycles.samples, 'seed': scene.cycles.seed,
        'far_origin_precision': getattr(scene.cycles, 'use_far_origin_precision', False),
        'resolution': list(rad.shape[:2][::-1]), 'photons_per_round': scene.cycles.photon_caustics_count,
        'interval': scene.cycles.photon_caustics_update_interval,
        'support_limit': (scene.cycles.gaussian_surface_support if gaussian
                          else scene.cycles.photon_caustics_radius),
        'neighbors': scene.cycles.gaussian_surface_neighbors if gaussian else None,
        'frame': scene.frame_current,
        'method': ('PT' if reference else 'VCM' if name == 'vcm' else
                   METHOD if gaussian else scene.cycles.caustics_method),
        'footprint': scene.cycles.photon_caustics_footprint,
        'file': scene.render.filepath, 'rendered': True, 'passes': {k: stats(v) for k, v in p.items()},
        'integral': integrate(rad), 'peak': float(rad.max()),
        'zero_fraction': float(np.mean(np.max(np.abs(rad), axis=2) <= 1e-8)),
        'rgb_sum': np.sum(rad, axis=(0, 1), dtype=np.float64).tolist(),
    }
    if 'Gaussian Query' in p:
        report['gaussian'] = {
            'dispatched': bool(p['Gaussian Query'].max() > 0),
            'incident_flux': integrate(p['Gaussian Flux']),
            'query_fraction': float(p['Gaussian Query'].mean()),
            'unsupported_fraction': float(np.mean(p['Gaussian Support Count'] <= 0)),
            'confidence': float(p['Gaussian Confidence'].mean()),
            'support': float(p['Gaussian Support Count'].mean()),
            'density_integral': integrate(p['Gaussian Surface Density']),
            'max_anisotropy': float(p['Gaussian Anisotropy'].max()),
            'max_condition': float(p['Gaussian Condition'].max()),
            'radiance_caustics_max': max_error(p['Gaussian Radiance'], rad),
        }
    groups = [v for k, v in p.items() if k.startswith('lg_') and k.endswith('_Photon')]
    if groups and 'Caustics' in p:
        report['group_max_error'] = max_error(sum(groups), p['Caustics'])
    if 'LPE_Key' in p:
        report['lpe_max_error'] = max_error(p['LPE_Key'] + p.get('LPE_Fill', 0), p['Caustics'])
        report['lpe_total_error'] = max_error(
            p['LPE_KeyTotal'] + p.get('LPE_FillTotal', 0), p['Combined'])
    if 'LPE_MatchedKey' in p:
        matched = matched_radiance(p)
        report['matched'] = stats(matched)
        if case == 'H':
            assert not np.any(matched)
        elif not reference or scene.cycles.samples >= 8192:
            assert matched.max() > 0
        if not reference and case in {'G', 'F'}:
            report['transmissions'] = check_transmission_partition(p, extra_transmissions)
    if args.reference_dir and not reference:
        ref = read_passes(str(args.reference_dir / case / 'pt.exr'))
        report['pt_combined'] = image_errors(p['Combined'], ref['Combined'])
        report['pt_indirect'] = image_errors(rad, reference_component(ref))
        if 'LPE_MatchedKey' in p and 'LPE_MatchedKey' in ref:
            report['pt_matched'] = image_errors(matched_radiance(p), matched_radiance(ref))
    if args.baseline_dir:
        old = read_passes(str(args.baseline_dir / case / (name + '.exr')))
        assert old.keys() == p.keys(), (old.keys(), p.keys())
        report['baseline'] = {key: image_errors(value, old[key]) for key, value in p.items()}
        for key, value in p.items():
            # Bounded gather can select different candidates when parallel hash
            # insertion order differs. Its test compares the integrated estimator.
            if name in {'limited', 'lt', 'fg', 'vcm'}:
                if key in {'Caustics', 'Combined'} and integrate(old[key]) > 1e-5:
                    assert abs(integrate(value) / integrate(old[key]) - 1.0) < .04, key
            else:
                np.testing.assert_allclose(value, old[key], rtol=1e-4, atol=1e-5, err_msg=name + ' ' + key)
    (directory / (name + '.json')).write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('GSD_MEASURE', case, name, report['rgb_sum'], report.get('gaussian'), flush=True)
    return p


def check_channels(p, case, *, diagnostics=True):
    rad = p['Caustics']
    close = lambda a, b: np.testing.assert_allclose(a, b, atol=5e-6, rtol=6e-5, err_msg=case)
    if diagnostics:
        assert all('Gaussian ' + n in p for n in DIAGNOSTICS), sorted(p)
        assert p['Gaussian Query'].mean() > .95
        assert p['Gaussian Invalid Cache'].max() == 0
        assert p['Gaussian Confidence'].min() >= 0 and p['Gaussian Confidence'].max() <= 1.0001
        assert p['Gaussian Condition'].max() <= 1024.1
        assert p['Gaussian Query'].max() <= 1.0001
        assert p['Gaussian Support Count'].min() >= 0
        close(p['Gaussian Radiance'], rad)
        if case == 'H':
            assert p['Gaussian Support Count'].max() == rad.max() == 0
            assert p['Gaussian Geometry Rejected'].max() > 0
            assert p['Gaussian No Support'].max() > 0
        else:
            assert p['Gaussian Support Count'].max() > 0
            assert p['Gaussian Surface Density'].max() > 0 and rad.max() > 0
            assert p['Gaussian Confidence'].max() > 0
            if case == 'C':
                close(p['Gaussian Roughness'], .36)
            else:
                close(p['Gaussian Surface Density'] * (ALBEDO[0] / math.pi), rad)
    else:
        assert not any(k.startswith('Gaussian ') for k in p)
    for light in (('Key', 'Fill') if case == 'D' else ('Key',)):
        close(p['LPE_' + light], p['lg_' + light + '_Photon'])
        close(p['LPE_' + light + 'Total'], p['Combined_' + light])
    close(p['LPE_Key'] + p.get('LPE_Fill', 0), rad)
    close(p['LPE_KeyTotal'] + p.get('LPE_FillTotal', 0), p['Combined'])
    if case != 'H':
        assert p['LPE_Chain'].max() > 0, case
    if case in {'B', 'E'}:
        assert p['LPE_Counted'].max() > 0, case
        assert integrate(p['LPE_Chain']) > integrate(p['LPE_Reversed']), case
    if case == 'D':
        assert p['LPE_Key'][:, :, 0].max() > 0 and p['LPE_Fill'][:, :, 2].max() > 0
        assert np.max(np.abs(p['LPE_Key'][:, :, 1:])) == 0
        assert np.max(np.abs(p['LPE_Fill'][:, :, :2])) == 0


def run_regression(args):
    case = 'J'
    for name in ('pt', 'fixed', 'ellipse', 'limited', 'guide', 'lt', 'fg', 'vcm_fallback', 'vcm'):
        if name == 'vcm' and args.device != 'CPU':
            continue  # Native VCM requires CPU on this branch.
        if name in {'lt', 'fg'} and args.device == 'CPU':
            continue
        method = 'PT' if name == 'pt' else 'LIGHT_TRACING' if name in {'lt', 'fg'} else 'PHOTON'
        scene, _, _, _ = fixture(args, case, method, with_lpe=not name.startswith('vcm'))
        c = scene.cycles
        if name.startswith('vcm'):
            from cycles.engine import use_vcm, vcm_fallback_reason
            if name == 'vcm':
                scene.objects['Key'].data.shadow_soft_size = 0
                c.samples = min(16, args.samples)
            c.integrator_method = 'VCM'
            c.vcm_paths_per_round = min(16384, args.photons)
            bpy.context.view_layer.update()
            actual_vcm = use_vcm(scene, bpy.context.view_layer)
            assert actual_vcm == (name == 'vcm'), vcm_fallback_reason(scene, bpy.context.view_layer)
            print('VCM_NATIVE', name, actual_vcm, flush=True)
        if name in {'lt', 'fg'}:
            c.light_tracing_reflections = name == 'fg'
            c.light_tracing_paths = args.photons
        if name == 'fixed':
            c.photon_caustics_footprint = 'FIXED'
        if name == 'limited':
            c.photon_caustics_gather_max = 8
        if name == 'guide':
            c.use_photon_guiding = True
            c.photon_caustics_update_interval = 1
            c.samples = max(36, c.samples)
            scene.objects['Key'].data.shadow_soft_size = 0
        p = measure(args, case, name, save=True, reference=name == 'pt')
        assert not any(key.startswith('Gaussian ') for key in p)
        assert p['Combined'].max() > 0, name
        if name in {'lt', 'fg'}:
            # The existing projection writes Total Light and Caustics, not the
            # photon-map LPE selector or the Photon component of a light group.
            # Compare all these channels against the pre-change EXR as well.
            np.testing.assert_allclose(p['LPE_KeyTotal'], p['Combined'], atol=5e-6, rtol=6e-5)
            assert p['Caustics'].max() > 0
            assert p['LPE_Key'].max() == p['lg_Key_Photon'].max() == 0
        elif name not in {'pt', 'vcm', 'vcm_fallback'}:
            check_channels(p, case, diagnostics=False)


def checks(args):
    scene, receiver, lights, _ = fixture(args, 'A')
    c = scene.cycles
    base = measure(args, 'A', 'joint')
    check_channels(base, 'A')
    # Both Gaussian controls affect the fit, without changing stored light paths.
    c.gaussian_surface_support = args.support * .5
    narrow = measure(args, 'A', 'half_support')
    check_channels(narrow, 'A')
    assert relative_error(narrow['Caustics'], base['Caustics']) > .001
    c.gaussian_surface_support = args.support
    c.gaussian_surface_neighbors = 4 if args.neighbors != 4 else 32
    neighbors = measure(args, 'A', 'changed_neighbors')
    check_channels(neighbors, 'A')
    assert relative_error(neighbors['Caustics'], base['Caustics']) > .001
    c.gaussian_surface_neighbors = args.neighbors
    # Controls of either old surface kernel must have no effect on this branch.
    c.photon_caustics_radius = .41
    c.photon_caustics_differential_scatter = 2
    c.photon_caustics_ellipse_noise_strength = 2
    c.use_photon_spectral_differentials = False
    c.photon_caustics_gather_max = 1
    c.photon_caustics_scatter = 2
    c.photon_caustics_noise_strength = 3
    c.use_photon_adaptive_radius = True
    c.photon_reconstruction_method = 'ELLIPSE_COVERAGE'
    c.use_photon_neural_bandwidth = True
    c.use_photon_query_index = False
    altered = measure(args, 'A', 'unrelated_controls')
    check_channels(altered, 'A')
    assert relative_error(altered['Caustics'], base['Caustics']) < 5e-5
    lights[0].data.cycles.photon_strength = .5
    half = measure(args, 'A', 'half_flux')
    check_channels(half, 'A')
    for key in ('Gaussian Surface Density', 'Gaussian Radiance', 'Caustics', 'LPE_Key', 'lg_Key_Photon'):
        assert relative_error(half[key], base[key] * .5) < 5e-5, key
    assert relative_error(half['Gaussian Support Count'], base['Gaussian Support Count']) < 1e-5
    assert relative_error(base['Combined'] - half['Combined'], half['Caustics']) < 5e-5
    lights[0].data.cycles.photon_strength = 1
    receiver.data.materials[0] = material('Half reflectance', 'ShaderNodeBsdfDiffuse', (.325,) * 3)
    albedo = measure(args, 'A', 'half_albedo')
    assert relative_error(albedo['Gaussian Surface Density'], base['Gaussian Surface Density']) < 5e-5
    assert relative_error(albedo['Gaussian Radiance'], base['Gaussian Radiance'] * .5) < 5e-5
    receiver.data.materials[0] = material('Restored', 'ShaderNodeBsdfDiffuse', ALBEDO)
    c.photon_caustics_separate_sampling = True
    for order in ('SIMULTANEOUS', 'BEFORE', 'AFTER'):
        c.photon_cache_order = order
        c.use_photon_cache = order != 'SIMULTANEOUS'
        separate = measure(args, 'A', order.lower())
        check_channels(separate, 'A')
        assert relative_error(separate['Caustics'], base['Caustics']) < 5e-5, order
    bpy.context.view_layer.cycles.use_pass_gaussian_surface = False
    no_debug = measure(args, 'A', 'no_debug')
    check_channels(no_debug, 'A', diagnostics=False)
    assert relative_error(no_debug['Combined'], separate['Combined']) < 5e-5
    # Keep Persistent Data active while replacing both the film and estimator.
    bpy.context.view_layer.cycles.use_pass_gaussian_surface = True
    c.use_photon_adaptive_radius = False
    c.photon_caustics_gather_max = 0
    c.photon_caustics_radius = args.support
    c.photon_caustics_scatter = c.photon_caustics_noise_strength = 0
    for mode in ('FIXED', 'DIFFERENTIAL'):
        c.photon_caustics_footprint = mode
        legacy = measure(args, 'A', 'toggle_' + mode.lower())
        check_channels(legacy, 'A', diagnostics=False)
        assert relative_error(legacy['Caustics'], base['Caustics']) > .001
    c.photon_caustics_footprint = METHOD
    restored = measure(args, 'A', 'toggle_restored')
    check_channels(restored, 'A')
    assert relative_error(restored['Caustics'], base['Caustics']) < 5e-5


def temporal(args):
    scene, _, _, _ = fixture(args, 'I')
    c = scene.cycles
    c.samples = max(24, args.samples)
    c.photon_caustics_update_interval = 3
    full = measure(args, 'I', 'full')
    check_channels(full, 'I')
    total = c.samples
    split = total // 2
    if split % 3 == 0:
        split -= 1
    c.use_sample_subset = True
    parts = []
    for start, count in ((0, split), (split, total - split)):
        c.sample_offset = start
        c.sample_subset_length = count
        parts.append(measure(args, 'I', 'subset_' + str(start)))
    for key in ('Combined', 'Gaussian Surface Density', 'Gaussian Radiance', 'Gaussian Query',
                'Gaussian Support Count', 'Gaussian Confidence', 'Caustics', 'LPE_Key', 'lg_Key_Photon'):
        composed = (parts[0][key] * split + parts[1][key] * (total - split)) / total
        error = relative_error(composed, full[key])
        print('DISJOINT', key, error, flush=True)
        assert error < 5e-5, (key, error)
    c.use_sample_subset = False
    c.sample_offset = 0
    restarted = measure(args, 'I', 'round_rewind')
    assert relative_error(restarted['Caustics'], full['Caustics']) < 5e-5
    for interval in (1, 4, 8):
        c.photon_caustics_update_interval = interval
        p = measure(args, 'I', 'reuse_' + str(interval))
        check_channels(p, 'I')
        ratio = integrate(p['Caustics']) / integrate(full['Caustics'])
        print('REUSE_ENERGY', interval, ratio, flush=True)
        assert abs(ratio - 1) < .06, (interval, ratio)


def detector_groups(args):
    from cycles_photon_receiver_query import scene_setup
    from cycles_sss_passes import render

    scene = scene_setup(SimpleNamespace(device=args.device, samples=args.samples, photons=args.photons,
                                        radius=.18, resolution=32, lights=8, benchmark=False))
    scene.cycles.caustics_method = 'PHOTON'
    scene.cycles.photon_caustics_footprint = METHOD
    scene.cycles.gaussian_surface_support = .18
    layer = bpy.context.view_layer
    layer.cycles.use_pass_gaussian_surface = True
    scene.render.film_transparent = True
    for name in ('Warm', 'Cool'):
        layer.lightgroups.add(name=name).use_pass_photon = True
    for ob in scene.objects:
        if ob.type == 'LIGHT':
            ob.lightgroup = 'Warm' if ob.data.color.r > ob.data.color.b else 'Cool'
    for indexed in (False, True):
        scene.cycles.use_photon_query_index = indexed
        p = render(args.output_dir, 'eight_lamps_' + ('indexed' if indexed else 'spatial'))
        assert p['LPE_Warm'].max() > 0 and p['LPE_Cool'].max() > 0
        assert p['Gaussian Query'].max() == 1 and p['Gaussian Support Count'].max() > 0
        assert p['Gaussian Surface Density'].max() > 0 and 0 < p['Gaussian Confidence'].max() <= 1.0001
        for channel in ('Combined', 'Gaussian Radiance'):
            np.testing.assert_allclose(p[channel], p['Caustics'], atol=5e-6, rtol=6e-5)
        for name in ('Warm', 'Cool'):
            for key in ('Combined_' + name, 'lg_' + name + '_Photon'):
                np.testing.assert_allclose(p[key], p['LPE_' + name], atol=5e-6, rtol=6e-5)
        np.testing.assert_allclose(p['LPE_Warm'] + p['LPE_Cool'], p['Caustics'], atol=5e-6, rtol=6e-5)
        if indexed:
            for key in ('Caustics', 'LPE_Warm', 'LPE_Cool'):
                assert relative_error(p[key], baseline[key]) < 5e-5, key
        else:
            baseline = p
    print('EIGHT_LAMP_DETECTOR_PASSED', args.device, flush=True)


def independent_budget(args):
    scene, _, lights, casters = fixture(args, 'A')
    c = scene.cycles
    # A different Sobol sequence length changes camera jitter. Hold that length
    # fixed and compare the exact nine-sample prefix in every schedule.
    c.samples = 17
    c.use_sample_subset = True
    c.sample_offset = 0
    c.sample_subset_length = 9
    base = measure(args, 'A', 'shared_prefix')
    check_channels(base, 'A')
    c.use_sample_subset = False
    c.photon_caustics_separate_sampling = True
    c.photon_caustics_sampling_budget = 'INDEPENDENT'
    c.photon_caustics_samples = 9
    for name, tile, cache, order in (('alternate', False, False, 'SIMULTANEOUS'),
                                      ('compact_first', False, True, 'BEFORE'),
                                      ('compact_last', False, True, 'AFTER'),
                                      ('tiled', True, True, 'BEFORE')):
        c.use_auto_tile = tile
        if tile:
            c.tile_size = 32
        c.photon_cache_order = order
        c.use_photon_cache = cache
        p = measure(args, 'A', name)
        check_channels(p, 'A')
        for key in (*('Gaussian ' + label for label in DIAGNOSTICS), 'Caustics', 'LPE_Key', 'lg_Key_Photon'):
            np.testing.assert_allclose(p[key], base[key], rtol=1e-4, atol=1e-5, err_msg=name + ' ' + key)
        print('INDEPENDENT_BUDGET', name, relative_error(p['Caustics'], base['Caustics']), flush=True)

    c.use_auto_tile = c.use_photon_cache = c.photon_caustics_separate_sampling = False
    c.use_sample_subset = True
    c.sample_subset_length = 9
    for name, owner, prop in (('no_light', lights[0].data.cycles, 'is_caustics_light'),
                              ('no_caster', casters[0].cycles, 'is_caustics_caster')):
        setattr(owner, prop, False)
        inactive = measure(args, 'A', name)
        assert not inactive['Gaussian Query'].any() and not inactive['Caustics'].any()
        assert inactive['Combined'].max() > 0
        setattr(owner, prop, True)
    active = measure(args, 'A', 'reactivated')
    check_channels(active, 'A')
    assert relative_error(active['Caustics'], base['Caustics']) < 5e-5


def view_layer_diagnostics(args):
    """Change the active diagnostic layer without changing either layer's radiance."""
    scene, receiver, lights, _ = fixture(args, 'D')
    first = bpy.context.view_layer
    other = scene.view_layers.new('Diagnostic layer')
    other.lpe_node_tree = first.lpe_node_tree
    for light in lights:
        group = other.lightgroups.get(light.name) or other.lightgroups.add(name=light.name)
        group.use_pass_photon = True
    layers = (first, other)
    material_values = (('Density material check', .23), ('Alternate material check', .41))
    for layer, (label, value) in zip(layers, material_values):
        slot = layer.aovs.add()
        slot.name = label
        slot.type = 'VALUE'
        output = receiver.active_material.node_tree.nodes.new('ShaderNodeOutputAOV')
        output.aov_name = label
        output.inputs['Value'].default_value = value
        layer.cycles.use_pass_caustics = True
        layer.update_render_passes()

    initial = {}
    report = {}
    for name, flags in (('main', (True, False)), ('other', (False, True)), ('both', (True, True)),
                        ('legacy', (True, True)), ('off', (False, False)), ('restored', (True, False))):
        scene.cycles.photon_caustics_footprint = 'FIXED' if name == 'legacy' else METHOD
        for layer, flag in zip(layers, flags):
            layer.cycles.use_pass_gaussian_surface = flag
        measure(args, 'D', name, save=True)
        report[name] = {}
        for i, layer in enumerate(layers):
            p = read_passes(scene.render.filepath, layer.name)
            enabled = flags[i] and name != 'legacy'
            check_channels(p, 'D', diagnostics=enabled)
            label, value = material_values[i]
            assert material_values[1 - i][0] not in p
            np.testing.assert_allclose(p[label], value, atol=2e-6)
            errors = {}
            if name == 'main':
                initial[i] = p
            elif name != 'legacy':
                for key in ('Combined', 'Caustics', 'LPE_Key', 'LPE_Fill', 'Combined_Key', 'Combined_Fill'):
                    errors[key] = relative_error(p[key], initial[i][key])
                    assert errors[key] < 5e-5, (layer.name, name, key, errors)
            report[name][layer.name] = dict(diagnostics=enabled, material=label, mean=float(p[label].mean()),
                                            caustics=integrate(p['Caustics']), changes=errors)
    (args.output_dir / 'layers.json').write_text(json.dumps(report, indent=2), encoding='utf-8')


def receiver_threshold(args):
    """Exercise the native microfacet cutoff, spatial roughness, and a persistent restart."""
    scene, receiver, _, _ = fixture(args, 'C')
    scene.cycles.diffuse_bounces = 3
    scene.cycles.blur_glossy = 0
    tree = receiver.active_material.node_tree
    shader = next(n for n in tree.nodes if n.bl_idname == 'ShaderNodeBsdfAnisotropic')
    rough = shader.inputs['Roughness']
    initial = None

    def check_active(p, query):
        np.testing.assert_array_equal(query, 1.0)
        assert p['Caustics'].max() > 0 and p['Gaussian Support Count'].max() > 0
        assert not np.any(p['Gaussian Invalid Cache'])
        for key in ('Gaussian Radiance', 'LPE_Key', 'lg_Key_Photon'):
            np.testing.assert_allclose(p[key], p['Caustics'], atol=5e-6, rtol=6e-5)
        # A given incoming flux remains independent of the camera-side BSDF.
        for key in ('Gaussian Surface Density', 'Gaussian Flux', 'Gaussian Support Count'):
            assert relative_error(p[key], initial[key]) < 5e-5, key

    for i, value in enumerate((.36, 0, .001, .0036, .0039, .006, .02, .08, .15, .5, 1)):
        rough.default_value = value
        p = measure(args, 'C', 'rough_step_' + str(i), save=True)
        if initial is None:
            initial = p
        query = p['Gaussian Query']
        # The isotropic shader stores alpha_x = alpha_y = roughness^2. Use the same
        # criterion as alpha_is_almost_specular(), including small nonzero inputs.
        if value ** 4 <= 2e-10:
            assert not np.any(query) and not np.any(p['Caustics'])
            assert all(not np.any(p['Gaussian ' + k]) for k in DIAGNOSTICS)
        else:
            check_active(p, query)
            np.testing.assert_allclose(p['Gaussian Roughness'], value, atol=5e-6)
        print('ROUGH_RECEIVER', value, float(query.mean()), integrate(p['Gaussian Surface Density']),
              integrate(p['Caustics']), flush=True)

    # Keep the mesh, object, material and shader ID shared by both halves.
    position = tree.nodes.new('ShaderNodeNewGeometry')
    separate = tree.nodes.new('ShaderNodeSeparateXYZ')
    side = tree.nodes.new('ShaderNodeMath')
    side.operation = 'GREATER_THAN'
    side.inputs[1].default_value = 0
    scale = tree.nodes.new('ShaderNodeMath')
    scale.operation = 'MULTIPLY_ADD'
    scale.inputs[1].default_value = .4
    scale.inputs[2].default_value = .2
    tree.links.new(position.outputs['Position'], separate.inputs[0])
    tree.links.new(separate.outputs['X'], side.inputs[0])
    tree.links.new(side.outputs[0], scale.inputs[0])
    link = tree.links.new(scale.outputs[0], rough)
    p = measure(args, 'C', 'rough_split', save=True)
    check_active(p, p['Gaussian Query'])
    mid = p['Gaussian Roughness'].shape[1] // 2
    np.testing.assert_allclose(p['Gaussian Roughness'][:, :mid - 2], .2, atol=5e-6)
    np.testing.assert_allclose(p['Gaussian Roughness'][:, mid + 2:], .6, atol=5e-6)
    assert relative_error(p['Caustics'], initial['Caustics']) > .1
    tree.links.remove(link)
    rough.default_value = .36
    restored = measure(args, 'C', 'rough_restored')
    check_channels(restored, 'C')
    assert relative_error(restored['Caustics'], initial['Caustics']) < 5e-5


def mixed_receiver(args):
    scene, receiver, _, _ = fixture(args, 'A')
    tree = bpy.context.view_layer.lpe_node_tree
    output = next(n for n in tree.nodes if n.bl_idname == 'LPENodeOutput')
    caster = next(n for n in tree.nodes if n.bl_idname == 'LPENodeObject')
    obj = tree.nodes.new('LPENodeObject')
    item_input(obj).default_value = receiver
    tree.links.new(caster.outputs['Caustics'], obj.inputs['Light Path'])
    for label in ('Diffuse', 'Glossy'):
        output.path_items.new('Mixed' + label)
        tree.links.new(obj.outputs[label], item_input(output, len(output.path_items) - 1))
    assert not tree.state_error, tree.state_error
    material_nodes = receiver.active_material.node_tree
    diffuse = next(n for n in material_nodes.nodes if n.type == 'BSDF_DIFFUSE')
    out = next(n for n in material_nodes.nodes if n.type == 'OUTPUT_MATERIAL')
    glossy = material_nodes.nodes.new('ShaderNodeBsdfAnisotropic')
    glossy.inputs['Color'].default_value = (.65, .5, .32, 1)
    glossy.inputs['Roughness'].default_value = .36
    mix = material_nodes.nodes.new('ShaderNodeMixShader')
    material_nodes.links.new(diffuse.outputs[0], mix.inputs[1])
    material_nodes.links.new(glossy.outputs[0], mix.inputs[2])
    material_nodes.links.new(mix.outputs[0], out.inputs['Surface'])
    results = []
    for name, weight in (('diffuse', 0), ('glossy', 1), ('mixture', .35)):
        mix.inputs[0].default_value = weight
        p = measure(args, 'C', name, save=True)
        results.append(p)
        np.testing.assert_allclose(p['LPE_MixedDiffuse'] + p['LPE_MixedGlossy'], p['Caustics'],
                                   atol=5e-6, rtol=6e-5)
        np.testing.assert_allclose(p['Caustics'], p['Gaussian Radiance'], atol=5e-6, rtol=6e-5)
    a, b, mixed = results
    assert not a['LPE_MixedGlossy'].any() and not b['LPE_MixedDiffuse'].any()
    assert min(mixed['LPE_MixedDiffuse'].max(), mixed['LPE_MixedGlossy'].max()) > 0
    assert relative_error(a['Gaussian Surface Density'], b['Gaussian Surface Density']) < 5e-5
    for key in ('Gaussian Radiance', 'Caustics', 'LPE_MixedDiffuse', 'LPE_MixedGlossy'):
        error = relative_error(mixed[key], .65 * a[key] + .35 * b[key])
        print('MIXED_LOBE', key, error, flush=True)
        assert error < 5e-5, key


def tilted_receiver(args):
    from mathutils import Matrix, Euler

    def render_at(distance):
        scene, _, _, _ = fixture(args, 'A')
        rotation = Euler((.38, .3, .23)).to_matrix().to_4x4()
        transform = Matrix.Translation((distance, -distance, distance)) @ rotation
        for obj in scene.objects:
            obj.matrix_world = transform @ obj.matrix_world
        bpy.context.view_layer.update()
        result = measure(args, 'A', 'tilted_' + str(distance), save=True)
        check_channels(result, 'A')
        return result

    origin = render_at(0)
    for distance in (100, 1000):
        shifted = render_at(distance)
        ratio = integrate(shifted['Caustics']) / integrate(origin['Caustics'])
        print('RIGID_OFFSET', distance, ratio, flush=True)
        assert abs(ratio - 1) < .04, (distance, ratio)


def bent_receiver(args):
    # Face IDs guard against leaking between disconnected films. Adjacent
    # triangles of a continuous sheet must still share evidence across edges.
    scene, receiver, _, _ = fixture(args, 'A')
    scene.cycles.gaussian_surface_support = .09
    mat = receiver.active_material

    def render_grid(n, amplitude, name):
        axis = np.linspace(-1.5, 1.5, n + 1)
        vertices = [(x, y, amplitude * (1 - math.cos(2.8 * x))) for y in axis for x in axis]
        faces = [(k, k + 1, k + n + 2, k + n + 1) for j in range(n) for i in range(n)
                 for k in (j * (n + 1) + i,)]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(vertices, [], faces, shade_flat=False)
        mesh.update()
        mesh.materials.append(mat)
        receiver.data = mesh
        bpy.context.view_layer.update()
        p = measure(args, 'A', name, save=True)
        check_channels(p, 'A')
        return p['Caustics']

    single = render_grid(1, 0, 'plane')
    subdivided = render_grid(64, 0, 'tessellated')
    coarse = render_grid(64, .15, 'bent')
    fine = render_grid(128, .15, 'bent_fine')
    plane_error = relative_error(subdivided, single)
    curved_error = relative_error(fine, coarse)
    print('TESSELLATION', plane_error, curved_error, flush=True)
    assert plane_error < .001 and curved_error < .03
    assert relative_error(coarse, single) > .01


def transport(args):
    # A link applies at the first caster seen from the lamp. Hiding the final
    # indirect receiver from that lamp must not erase its reflected caustic.
    scene, receiver, lights, chain = fixture(args, 'A')
    first = measure(args, 'A', 'linked_reference')
    links = bpy.data.collections.new('Lamp-adjacent objects')
    links.objects.link(receiver)
    lights[0].light_linking.receiver_collection = links
    excluded = measure(args, 'A', 'linked_floor_only')
    assert not excluded['Caustics'].any() and not excluded['LPE_Key'].any()
    links.objects.unlink(receiver)
    links.objects.link(chain[0])
    caster = measure(args, 'A', 'linked_glass_only')
    links.objects.link(receiver)
    links.collection_objects[1].light_linking.link_state = 'EXCLUDE'
    indirect = measure(args, 'A', 'excluded_floor')
    for image in (caster, indirect):
        check_channels(image, 'A')
        assert relative_error(image['Caustics'], first['Caustics']) < 5e-5
    lights[0].light_linking.receiver_collection = None

    # Turn off camera-facing caustic output and all LPE writers. The Gaussian
    # density still has its own output and the builder still sees full paths.
    layer = bpy.context.view_layer
    layer.cycles.use_pass_caustics = False
    layer.lpe_node_tree = None
    standalone = measure(args, 'A', 'diagnostics_only')
    assert 'Caustics' not in standalone and 'LPE_Key' not in standalone
    for key in ('Combined', 'Gaussian Surface Density', 'Gaussian Radiance', 'Gaussian Confidence'):
        assert relative_error(standalone[key], first[key]) < 5e-5, key

    # The default output exposure applies to radiance, never to shape or incident flux.
    scene.cycles.film_exposure = 2.0
    exposed = measure(args, 'A', 'exposure')
    for key in ('Gaussian Flux', 'Gaussian Surface Density', 'Gaussian Support Count', 'Gaussian Confidence'):
        assert relative_error(exposed[key], first[key]) < 5e-5, key
    assert relative_error(exposed['Gaussian Radiance'], first['Gaussian Radiance'] * 2) < 5e-5

    # Group membership must never be used as a substitute for an emitter key.
    scene, _, lights, _ = fixture(args, 'D')
    lights[1].lightgroup = lights[0].lightgroup
    shared = measure(args, 'D', 'shared_light_group')
    np.testing.assert_allclose(shared['LPE_Key'] + shared['LPE_Fill'], shared['lg_Key_Photon'],
                               atol=5e-6, rtol=6e-5)
    assert shared['LPE_Key'][:, :, 0].max() > 0 and shared['LPE_Fill'][:, :, 2].max() > 0
    assert not shared['LPE_Key'][:, :, 1:].any() and not shared['LPE_Fill'][:, :, :2].any()
    assert not np.any(shared.get('lg_Fill_Photon', 0))

    # The camera looks through a delta interface before hitting the rough surface.
    # Additional diffuse bounces must not claim a second physical query.
    scene, _, _, _ = fixture(args, 'C')
    scene.cycles.diffuse_bounces = 3
    bpy.ops.mesh.primitive_plane_add(size=6, location=(0, 0, .3))
    interface = bpy.context.object
    interface.name = 'Camera delta interface'
    interface.cycles.is_caustics_caster = True
    interface.data.materials.append(material('Clear interface', 'ShaderNodeBsdfGlass', (1, 1, 1)))
    p = measure(args, 'C', 'delta_then_rough', save=True)
    q = p['Gaussian Query']
    assert q.mean() > .85 and q.max() <= 1 and p['Gaussian Radiance'].max() > 0
    # Reflected camera rays can reach the caster and return to the receiver.
    np.testing.assert_allclose(p['Gaussian Roughness'], .36 * q, atol=5e-6)
    np.testing.assert_allclose(p['Gaussian Radiance'], p['Caustics'], atol=5e-6, rtol=6e-5)
    bpy.data.objects.remove(interface, do_unlink=True)
    bpy.ops.mesh.primitive_plane_add(size=4, location=(2.65, 0, .76))
    ceiling = bpy.context.object
    ceiling.data.materials.append(material('Ceiling', 'ShaderNodeBsdfDiffuse', (.5,) * 3))
    p = measure(args, 'C', 'second_receiver', save=True)
    np.testing.assert_allclose(p['Gaussian Query'], 1)
    np.testing.assert_allclose(p['Gaussian Roughness'], .36, atol=5e-6)

    # Both sheets belong to ONE mesh with one material and identical normals.
    # Their separation is inside the normal bandwidth of many Gaussian records.
    scene, receiver, _, _ = fixture(args, 'H')
    bpy.data.objects.remove(scene.objects['Occluding receiver'], do_unlink=True)
    planes = bpy.data.meshes.new('Parallel faces')
    planes.from_pydata([(x, y, z) for z in (0, .001) for x, y in
                        ((-6, -6), (6, -6), (6, 6), (-6, 6))], [],
                       [(0, 1, 2, 3), (4, 5, 6, 7)])
    planes.materials.append(receiver.active_material)
    receiver.data = planes
    scene.camera.location.z = .0005
    scene.camera.data.clip_start = .0001
    sheets = measure(args, 'H', 'same_object', save=True)
    check_channels(sheets, 'H')

    # Signed, spectrally transported flux must remain attributable per source.
    for case in ('A', 'F'):
        scene, _, lights, _ = fixture(args, case)
        positive = measure(args, case, 'positive')
        lights[0].data.energy *= -1
        negative = measure(args, case, 'subtractive')
        for key in ('Gaussian Surface Density', 'Caustics', 'LPE_Key', 'lg_Key_Photon'):
            assert relative_error(negative[key], -positive[key]) < 5e-5, (case, key)


def path_segments(args):
    """In the same frame some camera rays reach the floor via a delta mirror."""
    from cycles_lpe_path_segment import add_segment_outputs, check_partition, connect, segment, select
    from cycles_photon_motion_volume import setup
    from mathutils import Vector

    scene, mirror, receiver, lamp, tree, _, _ = setup(args)
    scene.cycles.photon_caustics_footprint = METHOD
    scene.cycles.gaussian_surface_support = .1
    scene.render.use_compositing = False
    scene.render.resolution_x = scene.render.resolution_y = args.resolution
    scene.render.threads_mode = 'FIXED'
    scene.render.threads = args.threads
    layer = bpy.context.view_layer
    layer.cycles.use_pass_gaussian_surface = True
    layer.lightgroups.add(name='Key').use_pass_photon = True
    lamp.lightgroup = 'Key'
    tree.nodes.clear()
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    key = select(tree, lamp, 'Photon')
    caster = select(tree, mirror, 'Caustics', key, match='CASTER')
    route = select(tree, receiver, 'Diffuse', caster)
    connect(tree, output, 'ABC_Exact', route)
    add_segment_outputs(tree, output, route)
    for label in ('Glossy', 'Diffuse', 'Transmission'):
        connect(tree, output, label, segment(tree, route, label.upper(), 'ONE_OR_MORE'))
    connect(tree, output, 'All', segment(tree, key))
    assert not tree.state_error, tree.state_error
    bpy.ops.mesh.primitive_plane_add(size=2.3, location=(-1.8, 0, 1.55),
                                     rotation=(0, -math.radians(72), 0))
    relay = bpy.context.object
    relay.name = 'Camera relay'
    relay.data.materials.append(mirror.data.materials[0])
    scene.camera.location = (-1.8, 0, .3)
    scene.camera.rotation_euler = Vector((0, 0, 1)).to_track_quat('-Z', 'Y').to_euler()
    scene.camera.data.ortho_scale = 4
    scene.render.use_persistent_data = True
    for order in ('SIMULTANEOUS', 'BEFORE', 'AFTER'):
        scene.cycles.photon_caustics_separate_sampling = order != 'SIMULTANEOUS'
        scene.cycles.photon_cache_order = order
        p = measure(args, 'E', 'segments_' + order.lower(), save=(order == 'SIMULTANEOUS'))
        report = check_partition(p)
        for key in ('Gaussian Radiance', 'lg_Key_Photon', 'LPE_All', 'LPE_ABC_ZeroPlus'):
            np.testing.assert_allclose(p[key], p['Caustics'], atol=3e-6, rtol=5e-5)
        np.testing.assert_allclose(p['LPE_Glossy'], p['LPE_ABC_OnePlus'], atol=3e-6, rtol=5e-5)
        assert not p['LPE_Diffuse'].any() and not p['LPE_Transmission'].any()
        np.testing.assert_allclose(p['Gaussian Query'], 1)
        print('PATH_SEGMENT', order, report, flush=True)


def attribution(args):
    path_segments(args)
    # A larger Key support changes the broad phase for both lamps. It may
    # change Key's fit, never Fill's distribution or the material's own AOV.
    scene, receiver, lights, _ = fixture(args, 'D')
    slot = bpy.context.view_layer.aovs.add()
    slot.name = 'Floor Weight'
    slot.type = 'VALUE'
    output = receiver.active_material.node_tree.nodes.new('ShaderNodeOutputAOV')
    output.aov_name = slot.name
    output.inputs['Value'].default_value = .37
    base = measure(args, 'D', 'per_light', save=True)
    lights[0].data.cycles.photon_radius_scale = 2
    scaled = measure(args, 'D', 'larger_key')
    for p in (base, scaled):
        check_channels(p, 'D')
        np.testing.assert_allclose(p['Floor Weight'], .37, atol=1e-6)
    assert relative_error(scaled['LPE_Key'], base['LPE_Key']) > .001
    assert abs(integrate(scaled['LPE_Key']) / integrate(base['LPE_Key']) - 1) < .05
    for key in ('LPE_Fill', 'Combined_Fill', 'lg_Fill_Photon'):
        assert relative_error(scaled[key], base[key]) < 5e-5

    # Camera-feedback emission proposals remain independent of surface fitting.
    scene, _, lights, _ = fixture(args, 'A')
    lights[0].data.shadow_soft_size = 0
    c = scene.cycles
    c.photon_caustics_update_interval = 1
    c.samples = 64
    c.photon_caustics_count = 8192
    native = measure(args, 'A', 'native_emission')
    c.use_photon_guiding = True
    guided = measure(args, 'A', 'guided_emission', save=True)
    repeat = measure(args, 'A', 'guided_restart')
    c.use_photon_guiding = False
    restored = measure(args, 'A', 'restored_emission')
    for p in (native, guided, repeat, restored):
        check_channels(p, 'A')
        assert relative_error(p['Diffuse Direct'], native['Diffuse Direct']) < 5e-5
    assert relative_error(guided['Caustics'], native['Caustics']) > .001
    ratio = integrate(guided['Caustics']) / integrate(native['Caustics'])
    repeat_error = relative_error(repeat['Caustics'], guided['Caustics'])
    assert abs(ratio - 1) < .05 and repeat_error < .002, (ratio, repeat_error)
    assert relative_error(restored['Caustics'], native['Caustics']) < 5e-5
    print('GUIDED_FIT', ratio, repeat_error, flush=True)


def shutter(args):
    """Separate co-moving caustic flux from the native direct-light pass."""
    from mathutils import Vector
    from cycles_photon_motion_volume import setup
    for kind in ('POINT', 'SPOT', 'AREA', 'SUN', 'DEFORM'):
        scene, mirror, receiver, light, *_ = setup(args)
        scene.render.resolution_x = scene.render.resolution_y = args.resolution
        scene.render.threads_mode = 'FIXED'
        scene.render.threads = args.threads
        c = scene.cycles
        c.seed = args.seed
        c.photon_caustics_footprint = METHOD
        c.gaussian_surface_support = .18
        c.gaussian_surface_neighbors = args.neighbors
        bpy.context.view_layer.cycles.use_pass_gaussian_surface = True
        scene.render.use_motion_blur = True
        scene.render.motion_blur_shutter = 1
        scene.frame_set(2)
        light.data.type = 'AREA' if kind == 'DEFORM' else kind
        source = light.data
        light.rotation_euler = (0, 0, 0)
        if source.type == 'SUN':
            source.energy, source.angle = 3, .03
            light.rotation_euler.y = -math.atan(.75)
            receiver.scale *= .15
            receiver.location.x = scene.camera.location.x = 3
        elif source.type == 'AREA':
            source.size = .5
        else:
            source.shadow_soft_size = .1
        a = measure(args, 'I', kind + '_still')
        if kind == 'DEFORM':
            mirror.shape_key_add(name='Reference')
            delta = mirror.shape_key_add(name='Shift')
            for pt in delta.data:
                pt.co.x += 6
            mirror.location.x = -3
            origins = [(obj, obj.location.copy()) for obj in (receiver, light, scene.camera)]
            for frame, amount in ((1, 0), (3, 1)):
                delta.value = amount
                delta.keyframe_insert(data_path='value', frame=frame)
                for obj, origin in origins:
                    obj.location = origin + Vector((6 * amount - 3, 0, 0))
                    obj.keyframe_insert(data_path='location', frame=frame)
        else:
            parent = bpy.data.objects.new('Optical assembly', None)
            scene.collection.objects.link(parent)
            for obj in (mirror, receiver, light, scene.camera):
                obj.parent = parent
            for frame, angle in ((1, -.25), (3, .25)):
                parent.rotation_euler.y = angle
                parent.keyframe_insert(data_path='rotation_euler', frame=frame)
        scene.frame_set(2)
        b = measure(args, 'I', kind + '_moving', save=True)
        c.photon_caustics_footprint = 'FIXED'
        legacy = measure(args, 'I', kind + '_fixed')
        c.photon_caustics_footprint = METHOD
        again = measure(args, 'I', kind + '_reset')
        for p in (a, b, again):
            assert p['Gaussian Query'].max() > 0 and p['Caustics'].max() > 0
            assert not p['Gaussian Invalid Cache'].any()
            # The receiver is a single plane. Motion must not open a false
            # geometric boundary at the edge between its two triangles.
            assert not p['Gaussian Geometry Rejected'].any(), kind
            np.testing.assert_allclose(p['Gaussian Radiance'], p['Caustics'], atol=8e-6, rtol=6e-5)
            np.testing.assert_allclose(p['LPE_Caustic'], p['Caustics'], atol=8e-6, rtol=6e-5)
        ratio = integrate(b['Caustics']) / integrate(a['Caustics'])
        repeat = relative_error(again['Caustics'], b['Caustics'])
        direct = relative_error(b['Diffuse Direct'], legacy['Diffuse Direct'])
        movement = relative_error(b['Diffuse Direct'], a['Diffuse Direct'])
        print('SHUTTER', kind, ratio, repeat, direct, movement, flush=True)
        assert abs(ratio - 1) < .005 and repeat < 1e-4 and direct < 1e-5, kind


def fallback(args):
    """Follow sparse, BSDF-ineligible and disabled states in one persistent session."""
    scene, _, lamps, chain = fixture(args, 'A')
    c = scene.cycles
    c.samples = 4
    c.photon_caustics_count = 1024
    c.gaussian_surface_support = .02
    sparse = measure(args, 'A', 'sparse', save=True)
    assert sparse['Gaussian Low Confidence'].max() > 0 and sparse['Caustics'].max() > 0
    assert sparse['Gaussian No Support'].mean() > .5
    assert sparse['Gaussian Confidence'].mean() < .05
    assert not sparse['Gaussian Invalid Cache'].any()
    # A zero bounce budget removes radiance, never the incident light map.
    c.diffuse_bounces = 0
    disabled = measure(args, 'A', 'zero_diffuse')
    for key in ('Gaussian Surface Density', 'Gaussian Support Count', 'Gaussian Flux'):
        assert relative_error(disabled[key], sparse[key]) < 5e-5, key
    assert disabled['Gaussian Incompatible'].max() > 0
    for key in ('Gaussian Radiance', 'Caustics', 'LPE_Key', 'lg_Key_Photon'):
        assert not disabled[key].any(), key
    c.diffuse_bounces = 1
    c.photon_caustics_count = args.photons
    c.gaussian_surface_support = args.support
    active = measure(args, 'A', 'active')
    check_channels(active, 'A')
    # Scene validation hands these paths back to native PT when no participating
    # lamp or caster remains. Neither disabled state may retain a previous film.
    for name, owner, attr in (('no_light', lamps[0].data.cycles, 'is_caustics_light'),
                              ('no_caster', chain[0].cycles, 'is_caustics_caster')):
        setattr(owner, attr, False)
        empty = measure(args, 'A', name)
        for key in ('Gaussian Query', 'Gaussian Surface Density', 'Gaussian Support Count', 'Caustics'):
            assert not empty[key].any(), key
        c.caustics_method = 'MNEE'
        native = measure(args, 'A', 'native_' + name)
        assert relative_error(empty['Combined'], native['Combined']) < 5e-5
        setattr(owner, attr, True)
        c.caustics_method = 'PHOTON'
        restored = measure(args, 'A', 'restored_' + name)
        check_channels(restored, 'A')
        for key in ('Caustics', 'Combined', 'Gaussian Surface Density', 'Gaussian Confidence'):
            assert relative_error(restored[key], active[key]) < 5e-5, key


def spectral_camera(lights, chain):
    """Activate a spectral camera prefix while preserving achromatic light paths."""
    mat = bpy.data.materials.new('Spectral identity')
    mat.cycles.caustics_refractive = True
    shader = mat.node_tree.nodes['Principled BSDF']
    for socket, value in (('Base Color', (1, 1, 1, 1)), ('Roughness', 0), ('IOR', 1),
                          ('Transmission Weight', 1), ('Transmission Dispersion Scale', 1)):
        shader.inputs[socket].default_value = value
    light_path = mat.node_tree.nodes.new('ShaderNodeLightPath')
    mat.node_tree.links.new(light_path.outputs['Is Camera Ray'], shader.inputs['Transmission Dispersion Scale'])
    bpy.ops.mesh.primitive_plane_add(size=6, location=(0, 0, .30))
    sheet = bpy.context.object
    sheet.cycles.is_caustics_caster = True
    sheet.data.materials.append(mat)
    links = bpy.data.collections.new('Prism only')
    links.objects.link(chain[0])
    lights[0].light_linking.receiver_collection = links


def wavelength(args):
    """Exercise a real, reproducible upper endpoint of the legacy wavelength CDF.

    Run with CYCLES_PHOTON_WAVELENGTH_LEGACY=1. For automatic blue noise, seed
    31997204 gives round 0 jitter == 1.0f and round 1 jitter == 0.830963016f.
    Check the unmodified renderer, including the first map after rejection.
    """
    assert os.getenv('CYCLES_PHOTON_WAVELENGTH_LEGACY'), 'Enable the built-in legacy wavelength RNG'
    assert not args.matched, 'The empty round intentionally has no matched contribution'
    for case in ('F', 'A'):
        scene, _, lights, chain = fixture(args, case)
        c = scene.cycles
        c.seed = 31997204
        c.samples = 1
        c.use_animated_seed = c.use_pixel_jitter = False
        c.photon_caustics_update_interval = 1
        p = measure(args, case, 'endpoint', save=True)
        query = p['Gaussian Query']
        assert query.max() > 0
        if case == 'A':
            check_channels(p, case)
            assert not p['Gaussian Invalid Cache'].any()
            assert p['Caustics'].max() > 0
            # A valid RGB light map must never leak into an invalid camera
            # wavelength, including the support and incident flux passes.
            spectral_camera(lights, chain)
            p = measure(args, case, 'eye_endpoint', save=True)
            query = p['Gaussian Query']
            assert query.max() > 0
        for name in ('Gaussian Flux', 'Gaussian Surface Density', 'Gaussian Radiance',
                     'Gaussian Confidence', 'Gaussian Support Count', 'Gaussian Condition',
                     'Caustics', 'lg_Key_Photon', 'LPE_Key'):
            assert not p[name].any(), name
        np.testing.assert_array_equal(p['Gaussian Invalid Cache'], query)
        if case == 'A':
            continue
        # The first round remains in the film denominator, the next one is valid.
        c.samples = 2
        both = measure(args, case, 'recovery', save=True)
        assert both['Caustics'].max() > 0 and both['Gaussian Support Count'].max() > 0
        np.testing.assert_array_equal(both['Gaussian Invalid Cache'], .5 * query)
        for name in ('Gaussian Radiance', 'lg_Key_Photon', 'LPE_Key'):
            np.testing.assert_allclose(both['Caustics'], both[name], atol=5e-6, rtol=6e-5)
        c.use_sample_subset = True
        c.sample_offset = 1
        c.sample_subset_length = 1
        valid = measure(args, case, 'valid_only')
        assert not valid['Gaussian Invalid Cache'].any()
        for name in ('Gaussian Flux', 'Gaussian Surface Density', 'Gaussian Support Count',
                     'Gaussian Radiance', 'lg_Key_Photon', 'LPE_Key', 'Caustics'):
            assert relative_error(both[name], .5 * valid[name]) < 5e-5, name
        print('ENDPOINT_DENOMINATOR', integrate(both['Caustics']) / integrate(valid['Caustics']), flush=True)


def mixed_wavelength(args):
    """An invalid spectral suffix cannot discard another lamp's valid RGB map."""
    scene, _, lights, _ = fixture(args, 'D')
    prism = wedge(scene)
    slab = glass_box('Achromatic slab', (.55, 0, 1.2), (.4, .94, .07))
    for light, optic in zip(lights, (prism, slab)):
        light.data.type = 'SUN'
        light.data.angle = .045
        light.data.energy = 3
        light.data.color = (1, 1, 1)
        selection = bpy.data.collections.new(light.name + ' optics')
        selection.objects.link(optic)
        light.light_linking.receiver_collection = selection
    scene.camera.location.x = -.15
    scene.camera.data.ortho_scale = 2.5
    c = scene.cycles
    c.caustics_reflective = False
    c.seed = 31997204
    c.use_animated_seed = c.use_pixel_jitter = False
    c.photon_caustics_update_interval = 1
    c.samples = 2
    c.use_sample_subset = True
    c.sample_subset_length = 1
    endpoint = measure(args, 'D', 'mixed_endpoint', save=True)
    c.sample_offset = 1
    valid = measure(args, 'D', 'mixed_valid')
    c.use_sample_subset = False
    both = measure(args, 'D', 'mixed_recovery')
    for p in (endpoint, valid, both):
        print('MIXED_WAVELENGTH', integrate(p['LPE_Key']), integrate(p['LPE_Fill']), flush=True)
        for name in ('Key', 'Fill'):
            np.testing.assert_allclose(p['LPE_' + name], p['lg_' + name + '_Photon'], atol=5e-6, rtol=6e-5)
        np.testing.assert_allclose(p['LPE_Key'] + p['LPE_Fill'], p['Caustics'], atol=5e-6, rtol=6e-5)
        np.testing.assert_allclose(p['Gaussian Radiance'], p['Caustics'], atol=5e-6, rtol=6e-5)
        assert not p['Gaussian Invalid Cache'].any()
    assert not endpoint['LPE_Key'].any() and endpoint['LPE_Fill'].max() > 0
    assert valid['LPE_Key'].max() > 0 and valid['LPE_Fill'].max() > 0
    for name in ('Gaussian Flux', 'Gaussian Radiance', 'Gaussian Support Count', 'Gaussian Surface Density',
                 'Caustics', 'LPE_Key', 'LPE_Fill'):
        assert relative_error(both[name], .5 * (endpoint[name] + valid[name])) < 5e-5, name


def spectral_pair(args):
    # Two differently tagged primaries share the same dispersive object.
    scene, _, lamps, _ = fixture(args, 'D')
    wedge(scene)
    for i, obj in enumerate(lamps):
        obj.data.type = 'SUN'
        obj.data.angle = .045
        obj.data.energy = (3.0, 2.1)[i]
        obj.rotation_euler.y = .025 * i
    scene.camera.location.x = -.86
    scene.camera.data.ortho_scale = 1.35
    scene.cycles.samples = max(64, args.samples)
    scene.cycles.caustics_reflective = False
    scene.cycles.photon_caustics_update_interval = 1
    p = measure(args, 'D', 'spectral_pair', save=True)
    check_channels(p, 'D')
    assert not p['Caustics'][:, :, 1].any()
    lamps[1].data.cycles.photon_strength = .25
    scaled = measure(args, 'D', 'spectral_pair_scaled')
    check_channels(scaled, 'D')
    for key, factor in (('Key', 1.0), ('Fill', .25)):
        err = relative_error(scaled['LPE_' + key], factor * p['LPE_' + key])
        print('SPECTRAL_PAIR', key, err, flush=True)
        assert err < 5e-5


def spectral(args):
    """Keep PT's signed D65 response, the emitter color and one wavelength PDF."""
    scene, _, lights, chain = fixture(args, 'F')
    scene.cycles.samples = max(args.samples, 64)
    scene.cycles.photon_caustics_update_interval = 1
    lamp = lights[0].data

    def shot(name, color, *, eye=False):
        lamp.color = color
        p = measure(args, 'F', name, save=(name in {'broadband', 'eye_broadband'}))
        if not eye:
            check_channels(p, 'F')
        else:
            # The camera prefix now includes an observer response, so radiance
            # cannot be recovered from density by just applying albedo / pi.
            for channel in ('LPE_Key', 'lg_Key_Photon', 'Gaussian Radiance'):
                np.testing.assert_allclose(p['Caustics'], p[channel], atol=5e-6, rtol=6e-5)
        print('SPECTRAL', name, p['Caustics'].sum(axis=(0, 1), dtype=np.float64), flush=True)
        return p['Caustics']

    white = shot('broadband', (1, 1, 1))
    assert white.min() < 0 and integrate(white) > 0
    primaries = []
    for i, name in enumerate(('red', 'green', 'blue')):
        color = tuple(float(j == i) for j in range(3))
        primary = shot(name, color)
        assert not np.delete(primary, i, axis=2).any()
        assert primary.min() >= 0 and primary.max() > 0
        assert abs(integrate(primary) / integrate(white[..., i]) - 1) < .08
        primaries.append(primary)
    warm = shot('warm', (1, .4, .4))
    # This linear combination also checks continuity near equal RGB values.
    linearity = relative_error(warm, .4 * white + .6 * primaries[0])
    print('SPECTRAL_LINEARITY', linearity, flush=True)
    assert linearity < .005

    # A unit-IOR interface activates the spectral camera prefix. The light link
    # prevents the sheet alone from becoming a second, direct source of photons.
    spectral_camera(lights, chain)
    for name, color, base in (('broadband', (1, 1, 1), white), ('red', (1, 0, 0), primaries[0]),
                              ('warm', (1, .4, .4), warm)):
        eye = shot('eye_' + name, color, eye=True)
        ratio = integrate(eye) / integrate(base)
        print('SPECTRAL_EYE', name, ratio, flush=True)
        assert abs(ratio - 1) < .12
        if name == 'red':
            assert not eye[..., 1:].any()


def deep_outputs(scene, names):
    scene.cycles.deep_simple_mode = False
    scene.render.use_compositing = True
    compositor = bpy.data.node_groups.new('Deep surface caustics', 'CompositorNodeTree')
    scene.compositing_node_group = compositor
    layers = compositor.nodes.new('CompositorNodeRLayers')
    bpy.context.view_layer.update_render_passes()
    nodes = {}
    for name in names:
        node = compositor.nodes.new('CompositorNodeOutputFile')
        node.format.media_type = 'DEEP_EXR'
        node.format.color_mode = 'RGBA'
        node.format.color_depth = '32'
        node.deep_output_mode = 'CONTRIBUTION'
        item = node.file_output_items.new('RGBA', name)
        compositor.links.new(layers.outputs[name], node.inputs[item.name])
        nodes[name] = node
    return nodes


def compare_deep(node, ref):
    import OpenImageIO as oiio
    path, = Path(node.directory).rglob('*.exr')
    reader = oiio.ImageInput.open(str(path))
    spec = reader.spec()
    assert spec.deep
    red, green, blue, alpha, depth = [spec.channelindex(k) for k in 'RGBAZ']
    assert min(red, green, blue, alpha, depth) >= 0
    data = reader.read_native_deep_image()
    reader.close()
    flat = np.zeros((spec.height * spec.width, 3))
    depths, opacity = [], []
    for pixel in range(len(flat)):
        trans = 1.
        for i in range(data.samples(pixel)):
            a = data.deep_value(pixel, alpha, i)
            rgb = np.array([data.deep_value(pixel, ch, i) for ch in (red, green, blue)])
            flat[pixel] += trans * rgb
            if np.any(rgb):
                depths.append(data.deep_value(pixel, depth, i))
                opacity.append(a)
            trans *= 1. - a
    flat = flat.reshape(ref.shape)
    np.testing.assert_allclose(flat, ref, atol=3e-4, rtol=3e-5)
    return dict(reference=integrate(ref), deep=integrate(flat), max_abs=max_error(flat, ref),
                relative_l1=relative_error(flat, ref), samples=len(depths),
                z=[min(depths), max(depths)] if depths else None, alpha_max=max(opacity, default=0.))


def surface_deep(args):
    """Recompose actual surface Deep RGB layers, including the two emitter routes."""
    scene, _, _, _ = fixture(args, 'D')
    nodes = deep_outputs(scene, ('Image', 'Caustics', 'LPE_Key', 'LPE_Fill', 'lg_Key_Photon', 'lg_Fill_Photon'))
    for name, node in nodes.items():
        node.directory = str(args.output_dir / 'D' / ('deep_' + name))
    p = measure(args, 'D', 'deep_flat', save=True)
    check_channels(p, 'D')
    for name, node in nodes.items():
        r = compare_deep(node, p['Combined' if name == 'Image' else name])
        print('SURFACE_DEEP', name, r['max_abs'], r['relative_l1'], flush=True)


def receiver_deep(args):
    """Separate a transparent emitter measurement from its opaque background in depth."""
    from cycles_gaussian_surface_query import query_scene
    from cycles_photon_receiver import alpha

    scene, mirror, capture = query_scene(args)
    scene.render.use_border = scene.render.use_crop_to_border = False
    tree = bpy.data.node_groups.new('Receiver paths', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    out = tree.nodes.new('LPENodeOutput')
    out.path_items.clear()
    for i, name in enumerate(('Key', 'Fill')):
        source = tree.nodes.new('LPENodeLight')
        item_input(source).default_value = scene.objects[name]
        caster = tree.nodes.new('LPENodeObject')
        item_input(caster).default_value = mirror
        meter = tree.nodes.new('LPENodeObject')
        item_input(meter).default_value = scene.objects['Meter']
        caster.route_match = 'CASTER'
        meter.route_match = source.route_match = 'EXACT'
        tree.links.new(source.outputs['Photon'], caster.inputs['Light Path'])
        tree.links.new(caster.outputs['Glossy'], meter.inputs['Light Path'])
        out.path_items.new('Meter' + name)
        tree.links.new(meter.outputs['Diffuse'], item_input(out, i))
    assert not tree.state_error, tree.state_error
    nodes = deep_outputs(scene, ('Image', 'Caustics', 'LPE_MeterKey', 'LPE_MeterFill', 'Combined_Key',
                                 'Combined_Fill', 'lg_Key_Photon', 'lg_Fill_Photon'))
    report = {}
    for mode in ('rear', 'isolated', 'zero'):
        scene.objects['Rear'].hide_render = mode != 'rear'
        scene.render.film_transparent = mode != 'rear'
        capture.inputs['Capture Gain'].default_value = 0 if mode == 'zero' else .75
        base = 'meter_' + mode
        for name, node in nodes.items():
            node.directory = str(args.output_dir / 'D' / (base + '_' + name))
        p = measure(args, 'D', base, save=True)
        row = report[mode] = {}
        for name, node in nodes.items():
            r = row[name] = compare_deep(node, p['Combined' if name == 'Image' else name])
            assert (r['samples'] > 0) == (mode != 'zero'), (mode, name, r)
            if mode != 'zero' and (mode == 'isolated' or name.startswith('LPE_')):
                np.testing.assert_allclose(r['z'], [.2, .2], atol=2e-5)
                assert r['alpha_max'] < 1e-5
            print('RECEIVER_DEEP', mode, name, r, flush=True)
        np.testing.assert_allclose(p['Gaussian Radiance'], p['Caustics'], atol=1e-5, rtol=5e-5)
        if mode == 'rear':
            np.testing.assert_allclose(row['Caustics']['z'], [.2, .95], atol=2e-5)
        else:
            assert not alpha(args.output_dir / 'D' / (base + '.exr')).any()
            np.testing.assert_allclose(p['LPE_MeterKey'] + p['LPE_MeterFill'], p['Combined'], atol=1e-5, rtol=5e-5)
            np.testing.assert_allclose(p['Combined'], p['Caustics'], atol=1e-5, rtol=5e-5)
    (args.output_dir / 'receiver_deep.json').write_text(json.dumps(report, indent=2), encoding='utf-8')


def run(args):
    args.output_dir = args.output_dir.resolve()
    args.output_dir.mkdir(exist_ok=True, parents=True)
    settings = bpy.context.scene.cycles
    assert settings.bl_rna.properties['caustics_method'].default == 'MNEE'
    assert settings.bl_rna.properties['photon_caustics_footprint'].default == 'DIFFERENTIAL'
    assert settings.bl_rna.properties['photon_caustics_gather_max'].default == 0
    if args.suite not in {'reference', 'regression'}:
        assert METHOD not in settings.bl_rna.properties['caustics_method'].enum_items
        choices = settings.bl_rna.properties['photon_caustics_footprint'].enum_items
        assert [(v.identifier, v.value) for v in choices] == [('FIXED', 0), ('DIFFERENTIAL', 1), (METHOD, 2)]
        assert abs(settings.gaussian_surface_support - .05) < 1e-7
        assert settings.gaussian_surface_neighbors == 16
        assert not bpy.context.view_layer.cycles.use_pass_gaussian_surface
    if args.suite == 'layers':
        view_layer_diagnostics(args)
        return
    if args.suite == 'threshold':
        receiver_threshold(args)
        return
    if args.suite == 'shutter':
        shutter(args)
        return
    if args.suite == 'fallback':
        fallback(args)
        return
    if args.suite == 'wavelength':
        wavelength(args)
        mixed_wavelength(args)
        return
    if args.suite == 'spectral':
        spectral(args)
        spectral_pair(args)
        return
    if args.suite == 'deep':
        surface_deep(args)
        receiver_deep(args)
        return
    if args.suite == 'attribution':
        attribution(args)
        return
    if args.suite == 'advanced':
        independent_budget(args)
        mixed_receiver(args)
        tilted_receiver(args)
        bent_receiver(args)
        return
    if args.suite == 'temporal':
        temporal(args)
        return
    if args.suite == 'comparison':
        for case in args.cases or 'AGJ':
            for mode in ('FIXED', 'DIFFERENTIAL', METHOD):
                scene, _, _, _ = fixture(args, case, mode if mode == METHOD else 'PHOTON', diagnostics=False)
                if mode != METHOD:
                    scene.cycles.photon_caustics_footprint = mode
                passes = measure(args, case, 'surface' if mode == METHOD else mode.lower(), save=True)
                check_channels(passes, case, diagnostics=False)
        return
    if args.suite == 'transport':
        transport(args)
        return
    if args.suite == 'capture':
        import cycles_photon_capture
        import cycles_photon_transmission
        cycles_photon_capture.run(args, method=METHOD)
        cycles_photon_transmission.run(args, METHOD)
        detector_groups(args)
        return
    if args.suite == 'regression':
        run_regression(args)
        return
    if args.suite == 'checks':
        checks(args)
        return
    reference = args.suite == 'reference'
    if not reference:
        assert not bpy.context.view_layer.cycles.use_pass_gaussian_surface
    cases = args.cases or ('ADH' if args.suite == 'smoke' else ''.join(CASES))
    for case in cases:
        scene, receiver, lights, chain = fixture(args, case, 'PT' if reference else METHOD)
        if reference:
            p = measure(args, case, 'pt', save=True, reference=True)
            assert p['Caustics'].max() == 0
            if case != 'H':
                assert reference_component(p).max() > 0, case
            continue
        p = measure(args, case, 'surface', save=True)
        check_channels(p, case)
        if case == 'I':
            original = scene.camera.location.copy()
            scene.camera.location.x += .24
            moved = measure(args, case, 'camera')
            assert relative_error(moved['Caustics'], p['Caustics']) > .15
            scene.camera.location = original
            scene.frame_set(2)
            chain[0].location.x += .25
            glass = measure(args, case, 'glass')
            assert relative_error(glass['Caustics'], p['Caustics']) > .15
            chain[0].location.x -= .25
            scene.frame_set(1)
            restored = measure(args, case, 'restored')
            check_channels(restored, case)
            assert relative_error(restored['Caustics'], p['Caustics']) < 5e-5
        if case == 'F':
            profile = p['Caustics'].sum(axis=0, dtype=np.float64)
            centers = np.arange(profile.shape[0]) @ profile / profile.sum(axis=0)
            assert abs(centers[0] - centers[2]) > .15, centers
        if case == 'G':
            scene.cycles.photon_caustics_footprint = 'FIXED'
            fixed = measure(args, case, 'fixed')
            check_channels(fixed, case, diagnostics=False)


def parse_args(*, viewport=False):
    parser = argparse.ArgumentParser()
    if viewport:
        parser.add_argument('--viewport-mode', choices=('native', 'progressive', 'realtime'), default='native')
        parser.add_argument('--memory-guard', action='store_true',
                            help='Test recovery with the 8 MiB GPU viewport photon memory guard')
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
    parser.add_argument('--suite', choices=('smoke', 'matrix', 'reference', 'regression', 'checks',
                                           'capture', 'transport', 'comparison', 'temporal', 'advanced',
                                           'attribution', 'deep', 'spectral', 'wavelength', 'fallback', 'shutter',
                                           'threshold', 'layers'),
                        default='smoke')
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--baseline-dir', type=Path)
    parser.add_argument('--reference-dir', type=Path)
    parser.add_argument('--matched', action='store_true',
                        help="Also isolate matching optical bounce counts in PT and photon LPEs")
    parser.add_argument('--cases', default='')
    parser.add_argument('--seed', type=int, default=17)
    parser.add_argument('--threads', type=int, default=6)
    parser.add_argument('--resolution', type=int, default=48)
    parser.add_argument('--samples', type=int, default=8)
    parser.add_argument('--photons', type=int, default=8192)
    parser.add_argument('--interval', type=int, default=2)
    parser.add_argument('--support', type=float, default=.05)
    parser.add_argument('--neighbors', type=int, default=16)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    if args.matched and args.suite not in {'smoke', 'matrix', 'reference', 'comparison'}:
        parser.error("--matched requires smoke, matrix, reference or comparison")
    return args


if __name__ == '__main__':
    options = parse_args()
    run(options)
    print('GAUSSIAN_SURFACE_PASSED', options.suite, options.device, flush=True)
