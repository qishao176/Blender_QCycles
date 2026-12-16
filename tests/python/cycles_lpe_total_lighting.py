# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Numerical checks for the Total Lighting source, run inside Blender."""

import argparse
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_instance_emission import emission_material
from cycles_lpe_passes import item_input
from cycles_photon_motion_volume import setup
from cycles_sss_passes import render, setup as setup_sss


def equal(actual, expected, name):
    error = np.abs(actual - expected).sum(dtype=np.float64) / max(
        np.abs(expected).sum(dtype=np.float64), 1.0)
    assert error < 5e-5, (name, error)


def event(tree, kind, upstream=None):
    selector = tree.nodes.new('LPENodeEvent')
    selector.event, selector.count = kind, 1
    if upstream is not None:
        tree.links.new(upstream, selector.inputs['Light Path'])
    return selector.outputs[0]


def connect(tree, output, name, socket):
    output.path_items.new(name)
    tree.links.new(socket, item_input(output, len(output.path_items) - 1))


def graph(tree, lights):
    tree.nodes.clear()
    total = tree.nodes.new('LPENodeTotalLighting')
    assert not total.inputs
    assert [s.name for s in total.outputs] == [
        'Total Light', 'Diffuse', 'SSS', 'Glossy', 'Transmission', 'Transparent',
        'Volume', 'Emission', 'Caustics', 'Photon']
    selected = []
    for light in lights:
        node = tree.nodes.new('LPENodeLight')
        item_input(node).default_value = light
        selected.append(node)
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    return total, selected, output


def check_scattering_channels(args):
    scene, _, _, _, lamp, ground = setup_sss(args.device)
    scene.cycles.samples = args.samples
    scene.render.film_transparent = False
    ground.hide_render = True
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 1
    fill = lamp.copy()
    fill.data = lamp.data.copy()
    scene.collection.objects.link(fill)
    fill.location.x *= -1
    lamp.data.color, fill.data.color = (1, .1, .02), (.05, .15, 1)

    # Each edge of the camera sees World through a specific closure. The SSS sphere
    # at the center also receives both analytic lamps.
    for x, kind in ((-1.2, 'ShaderNodeBsdfGlass'), (1.2, 'ShaderNodeBsdfTransparent')):
        bpy.ops.mesh.primitive_plane_add(size=.73)
        plane = bpy.context.object
        plane.parent = scene.camera
        plane.location = (x, 0, -2)
        mat = bpy.data.materials.new(kind)
        mat.use_nodes = True
        closure = mat.node_tree.nodes.new(kind)
        mat.node_tree.links.new(closure.outputs[0], mat.node_tree.nodes['Material Output'].inputs['Surface'])
        plane.data.materials.append(mat)
    bpy.ops.mesh.primitive_cube_add(size=.7)
    medium = bpy.context.object
    medium.parent = scene.camera
    medium.location = (0, 1.15, -2.5)
    mat = bpy.data.materials.new('Volume receiver')
    mat.use_nodes = True
    mat.node_tree.nodes.clear()
    scatter = mat.node_tree.nodes.new('ShaderNodeVolumeScatter')
    scatter.inputs['Density'].default_value = 1
    surface = mat.node_tree.nodes.new('ShaderNodeOutputMaterial')
    mat.node_tree.links.new(scatter.outputs[0], surface.inputs['Volume'])
    medium.data.materials.append(mat)

    tree = bpy.data.node_groups.new('Scattering sources', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    total, lights, output = graph(tree, (lamp, fill))
    world = tree.nodes.new('LPENodeWorld')
    channels = ('SSS', 'Transmission', 'Transparent', 'Volume')
    for label, source in zip(('All', 'Red', 'Blue', 'World'), (total, *lights, world)):
        for channel in channels:
            connect(tree, output, label + channel, source.outputs[channel])
    assert not tree.state_error, tree.state_error
    passes = render(args.output_dir, 'scattering_sources')
    for channel in channels:
        references = [passes['LPE_' + name + channel] for name in ('Red', 'Blue', 'World')]
        expected = sum(references)
        assert expected.max() > .001, channel
        equal(passes['LPE_All' + channel], expected, 'wildcard scattering ' + channel)


def run(args):
    args.output_dir.mkdir(parents=True, exist_ok=True)
    scene, _, receiver, red, tree, _, _ = setup(args)
    scene.cycles.use_photon_guiding = False
    scene.cycles.use_photon_cache = False
    scene.render.film_transparent = False
    blue = red.copy()
    blue.data = red.data.copy()
    scene.collection.objects.link(blue)
    red.data.color, blue.data.color = (1, .04, .015), (.015, .04, 1)
    blue.location.x += .95
    blue.data.energy *= 1.6
    total, lights, output = graph(tree, (red, blue))
    for prefix, source in zip(('All', 'Red', 'Blue'), (total, *lights)):
        for name in ('Total Light', 'Diffuse', 'Glossy', 'Photon', 'Caustics'):
            # Light nodes expose the caustic component through an Event selector.
            socket = (event(tree, 'CAUSTICS', source.outputs['Total Light'])
                      if name == 'Caustics' and source != total else source.outputs[name])
            connect(tree, output, prefix + name.replace(' Light', ''), socket)
    connect(tree, output, 'UnconnectedCaustic', event(tree, 'CAUSTICS'))
    bypassed = event(tree, 'DIFFUSE')
    bypassed.node.mute = True
    connect(tree, output, 'BypassedEvent', bypassed)
    for mode in ('UNION', 'ADD'):
        merge = tree.nodes.new('LPENodeMerge')
        merge.mode = mode
        tree.links.new(total.outputs['Diffuse'], merge.inputs[0])
        tree.links.new(lights[0].outputs['Diffuse'], merge.inputs[0])
        connect(tree, output, mode, merge.outputs[0])
    assert not tree.state_error, tree.state_error
    passes = render(args.output_dir, 'two_colored_lamps')
    equal(passes['LPE_BypassedEvent'], passes['LPE_AllTotal'], 'Muted event uses all lights')
    for name in ('Total', 'Diffuse', 'Glossy', 'Photon', 'Caustics'):
        a, b = (passes['LPE_' + label + name] for label in ('Red', 'Blue'))
        # A nonzero, distinguishable signal on each side guards against an empty sum
        # or accidentally binding both source selectors to the same lamp.
        assert a[:, :, 0].sum() > 3 * a[:, :, 2].sum() > 0, name
        assert b[:, :, 2].sum() > 3 * b[:, :, 0].sum() > 0, name
        equal(passes['LPE_All' + name], a + b, 'all lamps ' + name)
    equal(passes['LPE_AllTotal'], passes['Combined'], 'analytic sources in beauty')
    equal(passes['LPE_AllPhoton'], passes['Caustics'], 'physical photon pass')
    equal(passes['LPE_UnconnectedCaustic'], passes['LPE_AllCaustics'], 'default event source')
    equal(passes['LPE_UNION'], passes['LPE_AllDiffuse'], 'wildcard union with its red subset')
    equal(passes['LPE_ADD'], passes['LPE_AllDiffuse'] + passes['LPE_RedDiffuse'], 'explicit addition')
    assert np.abs(passes['LPE_AllDiffuse'] - passes['LPE_AllPhoton']).sum() > 1

    card = receiver.copy()
    card.data = receiver.data.copy()
    card.active_material = receiver.active_material.copy()
    card.location.z = 3.25
    scene.collection.objects.link(card)
    shader = card.active_material.node_tree
    surface = shader.nodes['Material Output'].inputs['Surface']
    diffuse = surface.links[0].from_socket
    mix = shader.nodes.new('ShaderNodeMixShader')
    signal = shader.nodes.new('ShaderNodePhotonPath').outputs['Is Photon Receiver Evaluation']
    shader.links.new(signal, mix.inputs[0])
    shader.links.new(shader.nodes.new('ShaderNodeBsdfTransparent').outputs[0], mix.inputs[1])
    shader.links.new(diffuse, mix.inputs[2])
    shader.links.new(mix.outputs[0], surface)
    detector = tree.nodes.new('LPENodeObject')
    item_input(detector).default_value = card
    tree.links.new(total.outputs['Photon'], detector.inputs['Light Path'])
    connect(tree, output, 'Card', detector.outputs['Total Light'])
    measured = render(args.output_dir, 'transparent_measurement')
    assert measured['LPE_Card'].max() > .01
    equal(measured['LPE_AllTotal'], measured['Combined'], 'wildcard beauty excludes the measurement')
    for channel in ('Photon', 'Caustics'):
        equal(measured['LPE_All' + channel], measured['Caustics'], 'measurement in ' + channel)
        equal(measured['LPE_All' + channel], measured['LPE_Red' + channel] + measured['LPE_Blue' + channel],
              'measurement source attribution ' + channel)
    bpy.data.objects.remove(card, do_unlink=True)

    # Expose a direct camera view of World and a small emissive surface as well as
    # their contributions to the diffuse receiver. Analytic lights remain active.
    receiver.scale.x = receiver.scale.y = .12
    # A localized HDR sun can also emit World photons. The tilted beam reaches
    # the mirror around the edges of the finite receiver.
    world_data = scene.world
    width, height = 256, 128
    pixels = np.ones((height, width, 4), dtype=np.float32)
    pixels[:, :, :3] = (.06, .3, .1)
    pixels[107:110, 125:130, :3] = (300, 800, 200)
    image = bpy.data.images.new('World sun', width=width, height=height, float_buffer=True)
    image.pixels.foreach_set(pixels.ravel())
    image.pack()
    world_data.cycles.is_caustics_light = True
    world_data.cycles.sample_map_resolution = width
    sky = world_data.node_tree.nodes.new('ShaderNodeTexEnvironment')
    sky.image = image
    background = world_data.node_tree.nodes.get('Background')
    world_data.node_tree.links.new(sky.outputs['Color'], background.inputs['Color'])
    background.inputs['Strength'].default_value = .8
    bpy.ops.mesh.primitive_plane_add(size=.35, location=(.31, -.13, 2.2))
    emitter = bpy.context.object
    emitter.data.materials.append(emission_material('Green mesh emitter', (.025, 1, .1)))
    bpy.context.view_layer.use_pass_emit = True
    total, lights, output = graph(tree, (red, blue))
    world = tree.nodes.new('LPENodeWorld')
    mesh = tree.nodes.new('LPENodeObject')
    item_input(mesh).default_value = emitter
    for label, source in zip(('Red', 'Blue', 'World'), (*lights, world)):
        connect(tree, output, label, source.outputs['Total Light'])
        connect(tree, output, label + 'Photon', source.outputs['Photon'])
    for label, socket in (
            ('All', total.outputs['Total Light']), ('AllPhoton', total.outputs['Photon']),
            ('AllEmission', total.outputs['Emission']), ('Mesh', mesh.outputs['Emission']),
            ('DefaultEmission', event(tree, 'EMISSION')),
            ('ExplicitEmission', event(tree, 'EMISSION', total.outputs['Total Light'])),
            ('DefaultDiffuse', event(tree, 'DIFFUSE')),
            ('ExplicitDiffuse', event(tree, 'DIFFUSE', total.outputs['Total Light']))):
        connect(tree, output, label, socket)
    assert not tree.state_error, tree.state_error
    passes = render(args.output_dir, 'lamps_world_and_mesh')
    assert passes['LPE_World'].max() > .01 and passes['LPE_Mesh'].max() > .01
    assert passes['LPE_WorldPhoton'].max() > .001
    assert passes['Emission'].max() > .01
    assert (passes['LPE_Mesh'] - passes['Emission']).max() > .001
    equal(passes['LPE_All'], passes['Combined'], 'total includes all endpoint types')
    equal(passes['LPE_All'], sum(passes['LPE_' + label] for label in ('Red', 'Blue', 'World', 'Mesh')),
          'disjoint source attribution')
    equal(passes['LPE_AllPhoton'], sum(passes['LPE_' + label + 'Photon'] for label in ('Red', 'Blue', 'World')),
          'photon source attribution')
    for label in ('AllEmission', 'DefaultEmission', 'ExplicitEmission'):
        equal(passes['LPE_' + label], passes['LPE_Mesh'], 'mesh endpoint ' + label)
    equal(passes['LPE_DefaultDiffuse'], passes['LPE_ExplicitDiffuse'], 'Diffuse event default source')
    assert passes['LPE_DefaultDiffuse'].max() > .01
    check_scattering_channels(args)
    print('Total Lighting render checks passed on', args.device)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
    parser.add_argument('--samples', type=int, default=32)
    parser.add_argument('--photons', type=int, default=16384)
    run(parser.parse_args(sys.argv[sys.argv.index('--') + 1:]))
