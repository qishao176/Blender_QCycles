# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Photon receiver evaluation on transparent surfaces, run inside Blender.

Use --mode benchmark with both builds to compare the same scene without a receiver
node. Regression checks explicit capture and the read-only Photon Path socket.
"""

import argparse
import json
from pathlib import Path
import statistics
import sys
import time

import bpy
from mathutils import Vector
import numpy as np
import OpenImageIO as oiio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_photon_motion_volume import setup
from cycles_sss_passes import render


def alpha(path):
    image = oiio.ImageInput.open(str(path))
    try:
        channel = list(image.spec().channelnames).index(bpy.context.view_layer.name + '.Combined.A')
        return np.asarray(image.read_image(0, 0, channel, channel + 1, oiio.FLOAT)).copy()
    finally:
        image.close()


def relative_error(actual, expected):
    return float(np.abs(actual - expected).sum(dtype=np.float64) /
                 max(np.abs(expected).sum(dtype=np.float64), 1e-10))


def attach_capture(graph, shader, surface, transmission=1.0):
    """Keep ordinary camera shading, add an explicit photon control to the material."""
    capture = graph.nodes.new('ShaderNodePhotonCapture')
    capture.inputs['Transmission Gain'].default_value = transmission
    add = graph.nodes.new('ShaderNodeAddShader')
    graph.links.new(shader, add.inputs[0])
    graph.links.new(capture.outputs['Shader'], add.inputs[1])
    graph.links.new(add.outputs[0], surface)
    return capture, add.outputs[0]


def run(args):
    args.output_dir.mkdir(parents=True, exist_ok=True)
    scene, mirror, rear, lamp, tree, caster_selection, output = setup(args)
    gaussian = args.footprint == 'GAUSSIAN_SURFACE_DENSITY'
    scene.cycles.photon_caustics_footprint = args.footprint
    scene.cycles.photon_caustics_ellipse_noise_strength = 0
    if gaussian:
        scene.cycles.gaussian_surface_support = scene.cycles.photon_caustics_radius
        bpy.context.view_layer.cycles.use_pass_gaussian_surface = True
    scene.render.resolution_x = scene.render.resolution_y = args.resolution
    scene.render.use_persistent_data = True
    scene.render.film_transparent = True
    scene.cycles.use_photon_guiding = False
    scene.cycles.photon_caustics_noise_strength = 0
    scene.cycles.use_photon_cache = False
    # Avoid observing the front of the card a second time via a camera-mirror reflection.
    mirror.visible_camera = False
    lamp.location.z = 1.5
    card = rear.copy()
    card.data = rear.data.copy()
    scene.collection.objects.link(card)
    card.name = 'Measurement card'
    card.location.z = 2
    card.active_material = rear.active_material.copy()
    material = card.active_material.node_tree
    surface = next(n for n in material.nodes if n.type == 'OUTPUT_MATERIAL').inputs['Surface']
    diffuse = next(n for n in material.nodes if n.type == 'BSDF_DIFFUSE')
    diffuse.inputs['Color'].default_value = (.65, .4, .2, 1)
    diffuse.inputs['Roughness'].default_value = .85
    transparent = material.nodes.new('ShaderNodeBsdfTransparent')
    source = next(n for n in tree.nodes if n.bl_idname == 'LPENodeLight')
    output.path_items.clear()
    def select_receiver(obj, name):
        selected = tree.nodes.new('LPENodeObject')
        item_input(selected).default_value = obj
        tree.links.new(source.outputs['Photon'], selected.inputs['Light Path'])
        output.path_items.new(name)
        tree.links.new(selected.outputs['Total Light'], item_input(output, len(output.path_items) - 1))
        return selected

    select_receiver(rear, 'Rear')
    select_receiver(card, 'Card')
    if args.mode == 'regression':
        output.path_items.new('Ordinary')
        tree.links.new(source.outputs['Total Light'], item_input(output, len(output.path_items) - 1))
        union = tree.nodes.new('LPENodeMerge')
        tree.links.new(source.outputs['Total Light'], union.inputs[0])
        tree.links.new(source.outputs['Photon'], union.inputs[0])
        output.path_items.new('Union')
        tree.links.new(union.outputs[0], item_input(output, len(output.path_items) - 1))
    assert not tree.state_error, tree.state_error
    report = {'device': args.device, 'samples': args.samples, 'photons': args.photons,
              'resolution': args.resolution, 'checks': {}}

    def save():
        (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')

    def check(name, passed, value):
        report['checks'][name] = float(value)
        save()
        assert passed, (name, value)

    def case(name):
        pixels = render(args.output_dir, name)
        pixels['Alpha'] = alpha(args.output_dir / (name + '.exr'))
        return pixels

    def match(name, actual, reference, tolerance=.022):
        error = relative_error(actual, reference)
        check(name, error < tolerance, error)

    if args.mode == 'benchmark':
        if args.timing_surface != 'opaque':
            # Both variants already transport light to the rear. Only the measured variant
            # evaluates the additional receiver and writes its contribution.
            card.cycles.is_caustics_caster = True
            material.links.new(transparent.outputs[0], surface)
            if args.timing_surface == 'measured':
                mix = material.nodes.new('ShaderNodeMixShader')
                signal = material.nodes.new('ShaderNodePhotonPath').outputs['Is Photon Receiver Evaluation']
                material.links.new(signal, mix.inputs[0])
                material.links.new(transparent.outputs[0], mix.inputs[1])
                material.links.new(diffuse.outputs[0], mix.inputs[2])
                attach_capture(material, mix.outputs[0], surface)
        bpy.ops.render.render()
        seconds = []
        for _ in range(args.repeats):
            start = time.perf_counter()
            bpy.ops.render.render()
            seconds.append(time.perf_counter() - start)
        pixels = case('ordinary')
        report.update(seconds=seconds, median_seconds=statistics.median(seconds),
                      build=bpy.app.build_hash.decode())
        key = 'LPE_Card' if args.timing_surface == 'opaque' else 'LPE_Rear'
        check('transport_energy', pixels[key].sum() > 0, pixels[key].sum())
        observed = pixels['LPE_Card'].sum(dtype=np.float64)
        check('measurement_energy', (observed > 0) == (args.timing_surface != 'transparent'), observed)
        save()
        return

    card.hide_render = True
    empty = case('absent')
    check('rear_receives_photons', empty['LPE_Rear'].sum() > 0, empty['LPE_Rear'].sum())
    card.hide_render = False
    physical = case('ordinary_rough_diffuse')
    check('physical_card_receives', physical['LPE_Card'].sum() > 0, physical['LPE_Card'].sum())
    match('physical_card_attribution', physical['LPE_Card'], physical['Caustics'])

    signal = material.nodes.new('ShaderNodePhotonPath').outputs['Is Photon Receiver Evaluation']
    mix = material.nodes.new('ShaderNodeMixShader')
    material.links.new(signal, mix.inputs[0])
    material.links.new(diffuse.outputs[0], mix.inputs[1])
    colored = material.nodes.new('ShaderNodeBsdfDiffuse')
    colored.inputs['Color'].default_value = (.05, .95, .85, 1)
    material.links.new(colored.outputs[0], mix.inputs[2])
    material.links.new(mix.outputs[0], surface)
    opaque = case('ordinary_and_measurement')
    match('opaque_energy_once', opaque['Caustics'], physical['Caustics'])
    match('opaque_lpe_once', opaque['LPE_Card'], physical['LPE_Card'])
    match('opaque_beauty_once', opaque['Combined'], physical['Combined'])

    material.links.new(transparent.outputs[0], mix.inputs[1])
    material.links.new(diffuse.outputs[0], mix.inputs[2])
    legacy = case('legacy_receiver_socket_without_capture')
    check('path_socket_alone_cannot_capture', legacy['LPE_Card'].max() == 0,
          legacy['LPE_Card'].max())
    # A Principled thin wall and a nonzero film no longer opt into a detector via a link.
    thin = material.nodes.new('ShaderNodeBsdfPrincipled')
    thin.inputs['Thin Wall'].default_value = True
    thin.inputs['Thin Film Thickness'].default_value = 300
    thin.inputs['Subsurface Weight'].default_value = 1
    material.links.new(thin.outputs[0], mix.inputs[2])
    legacy = case('legacy_thin_wall_without_capture')
    check('thin_wall_cannot_enable_capture', legacy['LPE_Card'].max() == 0,
          legacy['LPE_Card'].max())
    material.links.new(diffuse.outputs[0], mix.inputs[2])
    _, sensor = attach_capture(material, mix.outputs[0], surface)
    measured = case('transparent_rough_diffuse')
    match('rough_diffuse_response', measured['LPE_Card'], physical['LPE_Card'])
    match('rear_flux', measured['LPE_Rear'], empty['LPE_Rear'])
    match('caustics_sums_receivers', measured['Caustics'],
          measured['LPE_Card'] + measured['LPE_Rear'])
    match('transparent_beauty', measured['Combined'], empty['Combined'] + measured['LPE_Card'])
    match('total_light_includes_measurement', measured['LPE_Ordinary'],
          empty['LPE_Ordinary'] + measured['LPE_Card'])
    match('union_includes_measurement_once', measured['LPE_Union'], measured['LPE_Ordinary'], .0005)
    if gaussian:
        match('gaussian_all_receivers', measured['Gaussian Radiance'], measured['Caustics'], .0005)
        match('first_visible_density', measured['Gaussian Surface Density'],
              physical['Gaussian Surface Density'], .0005)
        assert 0 < measured['Gaussian Query'].max() <= 1.0001
    np.testing.assert_array_equal(measured['Alpha'], empty['Alpha'])

    # Keep ordinary transparent intersections, optical visibility and target geometry
    # identical to distinguish a Beauty write from an ordinary change in sampling.
    card.cycles.is_caustics_caster = True
    material.links.new(transparent.outputs[0], surface)
    passthrough = case('ordinary_transparent_caster')
    material.links.new(sensor, surface)
    instrumented = case('measured_transparent_caster')
    match('same_transparent_geometry_beauty', instrumented['Combined'],
          passthrough['Combined'] + instrumented['LPE_Card'], .0005)
    match('same_transparent_geometry_rear', instrumented['LPE_Rear'], passthrough['LPE_Rear'], .0005)
    np.testing.assert_array_equal(instrumented['Alpha'], passthrough['Alpha'])
    card.cycles.is_caustics_caster = False

    group = bpy.data.node_groups.new('Grouped receiver evaluation', 'ShaderNodeTree')
    group.interface.new_socket(name='Evaluate', in_out='OUTPUT', socket_type='NodeSocketFloat')
    group_output = group.nodes.new('NodeGroupOutput')
    grouped_signal = group.nodes.new('ShaderNodePhotonPath').outputs[signal.name]
    group.links.new(grouped_signal, group_output.inputs['Evaluate'])
    instance = material.nodes.new('ShaderNodeGroup')
    instance.node_tree = group
    material.links.new(instance.outputs['Evaluate'], mix.inputs[0])
    grouped = case('grouped_receiver')
    match('grouped_response', grouped['LPE_Card'], measured['LPE_Card'])
    match('grouped_beauty', grouped['Combined'], measured['Combined'])

    second = card.copy()
    scene.collection.objects.link(second)
    second.location.z = 2.7
    second_selection = select_receiver(second, 'Second')
    card.hide_render = True
    only_second = case('second_alone')
    card.hide_render = False
    two = case('two_transparent_receivers')
    match('two_receivers_first', two['LPE_Card'], measured['LPE_Card'])
    match('two_receivers_second', two['LPE_Second'], only_second['LPE_Second'])
    match('two_receivers_rear', two['LPE_Rear'], empty['LPE_Rear'])
    match('two_receivers_pass_sum', two['Caustics'], two['LPE_Card'] + two['LPE_Second'] + two['LPE_Rear'])
    output.path_items.remove(output.path_items[-1])
    tree.nodes.remove(second_selection)
    bpy.data.objects.remove(second, do_unlink=True)

    cycles = scene.cycles
    cycles.photon_caustics_sampling_budget = 'INDEPENDENT'
    cycles.photon_caustics_samples = max(1, args.samples // 2)
    independent = case('independent_budget')
    material.links.new(diffuse.outputs[0], surface)
    independent_physical = case('independent_ordinary')
    match('independent_card', independent['LPE_Card'], independent_physical['LPE_Card'])
    material.links.new(sensor, surface)
    cycles.use_photon_cache = True
    cycles.photon_cache_order = 'AFTER'
    replayed = case('compact_cache_after')
    for key in ('Caustics', 'LPE_Card', 'LPE_Rear', 'Combined'):
        match('replayed_' + key, replayed[key], independent[key])
    cycles.use_photon_cache = False
    cycles.use_auto_tile = False
    cycles.photon_caustics_separate_sampling = False
    cycles.photon_cache_order = 'SIMULTANEOUS'
    coupled = case('coupled')
    # Coupled estimation uses a different sample sequence. Compare the sensor to its own
    # physical reference using the same scheduler and camera samples.
    material.links.new(diffuse.outputs[0], surface)
    coupled_physical = case('coupled_ordinary')
    match('coupled_physical_card', coupled['LPE_Card'], coupled_physical['LPE_Card'])
    material.links.new(sensor, surface)
    cycles.photon_caustics_separate_sampling = True
    cycles.photon_caustics_sampling_budget = 'SHARED'
    cycles.photon_cache_order = 'BEFORE'

    rear.hide_render = True
    isolated = case('transparent_film')
    check('transparent_film_alpha', isolated['Alpha'].max() == 0, isolated['Alpha'].max())
    match('transparent_film_rgb', isolated['Combined'], isolated['LPE_Card'], .0005)
    match('transparent_film_keeps_measurement', isolated['LPE_Card'], measured['LPE_Card'])

    scene.camera.location.z = 3
    scene.camera.rotation_euler = Vector((0, 0, -1)).to_track_quat('-Z', 'Y').to_euler()
    adjacent = tree.nodes.new('LPENodeObject')
    item_input(adjacent).default_value = card
    tree.links.new(source.outputs['Photon'], caster_selection.inputs['Light Path'])
    tree.links.new(caster_selection.outputs['Caustics'], adjacent.inputs['Light Path'])
    for event in ('Diffuse', 'Transmission'):
        output.path_items.new(event)
        tree.links.new(adjacent.outputs[event], item_input(output, len(output.path_items) - 1))
    opposite = case('opposite_rough_diffuse')
    check('diffuse_wrong_side', opposite['LPE_Card'].max() == 0, opposite['LPE_Card'].max())
    translucent = material.nodes.new('ShaderNodeBsdfTranslucent')
    translucent.inputs['Color'].default_value = (.7, .45, .25, 1)
    material.links.new(translucent.outputs[0], mix.inputs[2])
    transmitted = case('thin_diffuse_transmission')
    check('diffuse_transmitted', transmitted['LPE_Card'].sum() > 0, transmitted['LPE_Card'].sum())
    match('translucent_diffuse_event', transmitted['LPE_Diffuse'], transmitted['LPE_Card'])
    check('translucent_transmission_event', transmitted['LPE_Transmission'].max() == 0,
          transmitted['LPE_Transmission'].max())
    mixed = material.nodes.new('ShaderNodeMixShader')
    mixed.inputs[0].default_value = .3
    material.links.new(diffuse.outputs[0], mixed.inputs[1])
    material.links.new(translucent.outputs[0], mixed.inputs[2])
    material.links.new(mixed.outputs[0], mix.inputs[2])
    weighted = case('mixed_reflection_transmission')
    match('only_transmitted_fraction_on_back', weighted['LPE_Card'], .3 * transmitted['LPE_Card'])
    material.links.new(translucent.outputs[0], mix.inputs[2])
    cycles.diffuse_bounces = 0
    no_reflection = case('capture_no_diffuse_bounces')
    match('capture_uses_transmission_budget', no_reflection['LPE_Card'], transmitted['LPE_Card'])
    cycles.transmission_bounces = 0
    no_transmission = case('capture_no_transmission_bounces')
    check('capture_exhausted_transmission_budget', no_transmission['LPE_Card'].max() == 0,
          no_transmission['LPE_Card'].max())

    if gaussian:
        report['passed'] = True
        save()
        return  # The following tests exercise the legacy differential reconstruction options.

    # Use the exact same sample stream and surface position on both sides of each
    # comparison. The floor behind the transparent card supplies independent physical
    # records and must never enter the card's reconstruction neighborhood.
    rear.hide_render = False
    scene.camera.location.z = 1
    scene.camera.rotation_euler = Vector((0, 0, 1)).to_track_quat('-Z', 'Y').to_euler()
    cycles.diffuse_bounces = 1
    cycles.transmission_bounces = 10
    cycles.photon_caustics_footprint = 'DIFFERENTIAL'
    cycles.photon_caustics_ellipse_noise_strength = 0
    cycles.photon_caustics_differential_scatter = 0
    material.links.new(diffuse.outputs[0], mix.inputs[2])
    material.links.new(diffuse.outputs[0], surface)
    raw = case('physical_original_footprint')
    cycles.use_photon_adaptive_radius = True
    cycles.photon_reconstruction_filter = 'PATH_NORMAL'
    cycles.use_photon_beam_continuity = True
    cycles.use_photon_cell_statistics = True
    for method in ('ELLIPSE_COVERAGE', 'REGIONAL'):
        cycles.photon_reconstruction_method = method
        material.links.new(diffuse.outputs[0], surface)
        reconstructed = case(method.lower() + '_physical')
        changed = relative_error(reconstructed['LPE_Card'], raw['LPE_Card'])
        check(method + '_modifies_reference_footprints', changed > .002, changed)
        material.links.new(sensor, surface)
        measured = case(method.lower() + '_measured')
        match(method + '_same_reconstructed_image', measured['LPE_Card'],
              reconstructed['LPE_Card'], tolerance=.0005)
    report['passed'] = True
    save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
    parser.add_argument('--footprint', choices=('FIXED', 'DIFFERENTIAL', 'GAUSSIAN_SURFACE_DENSITY'),
                        default='FIXED')
    parser.add_argument('--mode', choices=('benchmark', 'regression'), default='regression')
    parser.add_argument('--timing-surface', choices=('opaque', 'transparent', 'measured'), default='opaque')
    parser.add_argument('--samples', type=int, default=64)
    parser.add_argument('--photons', type=int, default=16384)
    parser.add_argument('--resolution', type=int, default=48)
    parser.add_argument('--repeats', type=int, default=5)
    parser.add_argument('--output-dir', type=Path, required=True)
    run(parser.parse_args(sys.argv[sys.argv.index('--') + 1:]))
