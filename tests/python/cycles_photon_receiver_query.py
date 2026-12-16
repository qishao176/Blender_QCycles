# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Transparent photon receiver with overlapping spotlights at a fixed total emission budget.

Run in Blender with -- --device CPU|CUDA|OPTIX --output-dir DIR.
Add --benchmark to measure warmed renders with and without the light query index.
"""
import argparse
import json
import math
from pathlib import Path
import statistics
import sys
import time

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_photon_motion_volume import setup
from cycles_sss_passes import render


def scene_setup(args):
    scene, mirror, floor, first, tree, _, _ = setup(args)
    floor.hide_render = True
    mirror.visible_camera = False
    scene.camera.location.z = 3.1
    scene.camera.data.ortho_scale = 2
    scene.render.resolution_x = scene.render.resolution_y = args.resolution
    scene.render.use_persistent_data = True
    scene.render.use_compositing = False
    cycles = scene.cycles
    cycles.photon_caustics_separate_sampling = False
    cycles.photon_caustics_update_interval = args.samples
    cycles.photon_caustics_radius = args.radius
    cycles.use_photon_guiding = cycles.use_photon_area_guiding = False
    cycles.use_photon_adaptive_radius = False
    cycles.photon_caustics_noise_strength = 0
    bpy.ops.mesh.primitive_plane_add(size=10, location=(0, 0, 3.45))
    sheet = bpy.context.object
    sheet.name = 'Measurement'
    sheet.cycles.is_caustics_caster = False
    material = bpy.data.materials.new('Transparent receiver')
    material.use_nodes = True
    sheet.data.materials.append(material)
    graph = material.node_tree
    graph.nodes.clear()
    mix = graph.nodes.new('ShaderNodeMixShader')
    graph.links.new(graph.nodes.new('ShaderNodePhotonPath').outputs['Is Photon Receiver Evaluation'],
                    mix.inputs[0])
    graph.links.new(graph.nodes.new('ShaderNodeBsdfTransparent').outputs[0], mix.inputs[1])
    graph.links.new(graph.nodes.new('ShaderNodeBsdfDiffuse').outputs[0], mix.inputs[2])
    graph.links.new(mix.outputs[0], graph.nodes.new('ShaderNodeOutputMaterial').inputs['Surface'])

    lamps = []
    first.data.type = 'SPOT'
    first.data.spot_size = math.radians(28)
    first.data.spot_blend = .25
    first.data.energy = 240.0 / args.lights
    for i in range(args.lights):
        lamp = first if i == 0 else first.copy()
        if i:
            lamp.data = first.data.copy()
            scene.collection.objects.link(lamp)
        angle = 2 * math.pi * i / args.lights
        lamp.location = (.25 * math.cos(angle), .25 * math.sin(angle), 2.5)
        lamp.rotation_euler = (0, 0, 0)
        lamp.data.color = (1, .2, .15) if i % 2 == 0 else (.1, .3, 1)
        lamps.append(lamp)

    # Keep the benchmark focused on light lookup. Accuracy mode also checks real per-light LPEs.
    if args.benchmark:
        bpy.context.view_layer.lpe_node_tree = None
    else:
        tree.nodes.clear()
        output = tree.nodes.new('LPENodeOutput')
        output.path_items.clear()
        for group, name in enumerate(('Warm', 'Cool')):
            source = tree.nodes.new('LPENodeLight')
            for i, lamp in enumerate(lamps[group::2]):
                if i:
                    source.path_items.new('Light')
                item_input(source, i).default_value = lamp
            output.path_items.new(name)
            tree.links.new(source.outputs['Photon'], item_input(output, group))
        assert not tree.state_error, tree.state_error
    return scene


def run(args):
    assert args.lights >= 2
    args.output_dir.mkdir(parents=True, exist_ok=True)
    scene = scene_setup(args)
    report = {'lights': args.lights, 'photons_per_round': args.photons, 'samples': args.samples,
              'resolution': args.resolution, 'radius': args.radius, 'device': args.device}
    if args.benchmark:
        times = {False: [], True: []}
        for repeat in range(args.repeats):
            # Alternate order and warm both configurations to exclude first-use compilation.
            for indexed in ((False, True) if repeat % 2 == 0 else (True, False)):
                scene.cycles.use_photon_query_index = indexed
                bpy.ops.render.render()
                start = time.perf_counter()
                bpy.ops.render.render()
                times[indexed].append(time.perf_counter() - start)
        reference = None
        for indexed in (False, True):
            scene.cycles.use_photon_query_index = indexed
            caustics = render(args.output_dir, 'timed_' + str(indexed))['Caustics']
            assert caustics.sum() > 0
            if reference is not None:
                error = np.abs(caustics - reference).sum(dtype=np.float64) / reference.sum(dtype=np.float64)
                assert error < .001, error
            reference = caustics
        report['seconds'] = {str(k): v for k, v in times.items()}
        report['median_seconds'] = {str(k): statistics.median(v) for k, v in times.items()}
    else:
        # Ensure toggling the setting alone reaches an already evaluated persistent Scene.
        bpy.context.evaluated_depsgraph_get()
        for indexed in (False, True, False):
            scene.cycles.use_photon_query_index = indexed
            evaluated = scene.evaluated_get(bpy.context.evaluated_depsgraph_get())
            assert evaluated.cycles.use_photon_query_index == indexed
        channels = ('Caustics', 'LPE_Warm', 'LPE_Cool')
        report['relative_error'] = {}
        for mode in ('full', 'capped', 'reconstructed'):
            scene.cycles.photon_caustics_gather_max = 3 if mode == 'capped' else 0
            scene.cycles.use_photon_adaptive_radius = mode == 'reconstructed'
            scene.cycles.photon_reconstruction_method = 'REGIONAL'
            scene.cycles.use_photon_cell_statistics = True
            outputs = []
            for indexed in (False, True):
                scene.cycles.use_photon_query_index = indexed
                image = render(args.output_dir, mode + ('_indexed' if indexed else '_spatial'))
                outputs.append(image)
                assert all(image[key].sum() > 0 for key in channels)
                warm, cool, all_lights = image['LPE_Warm'], image['LPE_Cool'], image['Caustics']
                assert warm[:, :, 0].sum() > warm[:, :, 2].sum()
                assert cool[:, :, 2].sum() > cool[:, :, 0].sum()
                assert np.abs(warm + cool - all_lights).sum() / all_lights.sum() < 1e-5
            for key in channels:
                reference, candidate = (image[key] for image in outputs)
                if mode == 'capped':
                    # Independent insertion orders can select different photons at a pixel.
                    # Each light's image integral must still match the exhaustive estimator.
                    base = exhaustive[key].sum(dtype=np.float64)
                    error = max(abs(image[key].sum(dtype=np.float64) / base - 1) for image in outputs)
                    if key == 'Caustics':
                        difference = np.abs(reference - exhaustive[key]).sum(dtype=np.float64) / base
                        assert difference > .001, ('gather cap did not bind', difference)
                    tolerance = .045
                else:
                    error = np.abs(candidate - reference).sum(dtype=np.float64) / reference.sum(dtype=np.float64)
                    tolerance = .001
                report['relative_error'][mode + '_' + key] = float(error)
                assert error < tolerance, (mode, key, error, tolerance)
            if mode == 'full':
                exhaustive = outputs[0]
    (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('PASS receiver light query', json.dumps(report), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--lights', type=int, default=8)
    parser.add_argument('--resolution', type=int, default=32)
    parser.add_argument('--samples', type=int, default=16)
    parser.add_argument('--radius', type=float, default=.3)
    parser.add_argument('--photons', type=int, default=16384)
    parser.add_argument('--benchmark', action='store_true')
    parser.add_argument('--repeats', type=int, default=5)
    run(parser.parse_args(sys.argv[sys.argv.index('--') + 1:]))
