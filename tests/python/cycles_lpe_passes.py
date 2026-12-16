# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: Apache-2.0

"""Numerical checks for native LPE illumination outputs (CPU by default)."""

import argparse
from pathlib import Path
import sys
import tempfile

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import setup, render, contribution, close, material


def item_input(node, index=0):
    identifier = 'Item_%d' % node.path_items[index].identifier
    return next(socket for socket in node.inputs if socket.identifier == identifier)


def available_passes(scene):
    node = scene.compositing_node_group.nodes.get('Render Layers')
    return {s.name for s in node.outputs if not s.is_unavailable}


def run(directory, device):
    scene, mat, shader, shader_output, light, ground = setup(device)
    scene.compositing_node_group.nodes.get('Render Layers').scene = scene
    # Cycles adds one internally: one GI bounce allows sphere -> ground -> light.
    scene.cycles.max_bounces = 1
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
    sphere = next(ob for ob in scene.objects
                  if ob.type == 'MESH' and mat in ob.data.materials[:])
    for polygon in sphere.data.polygons:
        polygon.use_smooth = False
    bpy.context.view_layer.lightgroups.add(name='LPEReference')
    light.lightgroup = 'LPEReference'
    baseline = render(directory, 'baseline')

    tree = bpy.data.node_groups.new('LPE Render Test', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()

    def add_pass(name, socket):
        output.path_items.new(name)
        tree.links.new(socket, item_input(output, len(output.path_items) - 1))
        assert 'LPE_' + name in available_passes(scene), name

    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = light
    add_pass('Key', source.outputs['Total Light'])
    add_pass('KeyAgain', source.outputs['Total Light'])
    empty = tree.nodes.new('LPENodeLight')
    add_pass('Empty', empty.outputs['Total Light'])

    surface = tree.nodes.new('LPENodeObject')
    item_input(surface).default_value = sphere
    add_pass('SurfaceSSS', surface.outputs['SSS'])
    add_pass('SurfaceDiffuse', surface.outputs['Diffuse'])

    by_material = tree.nodes.new('LPENodeMaterial')
    item_input(by_material).default_value = mat
    add_pass('MaterialSSS', by_material.outputs['SSS'])

    direct = tree.nodes.new('LPENodeObject')
    item_input(direct).default_value = sphere
    tree.links.new(source.outputs['Total Light'], direct.inputs['Light Path'])
    add_pass('DirectSSS', direct.outputs['SSS'])

    bounce = tree.nodes.new('LPENodeObject')
    item_input(bounce).default_value = ground
    tree.links.new(source.outputs['Total Light'], bounce.inputs['Light Path'])
    indirect = tree.nodes.new('LPENodeObject')
    item_input(indirect).default_value = sphere
    tree.links.new(bounce.outputs['Diffuse'], indirect.inputs['Light Path'])
    add_pass('IndirectSSS', indirect.outputs['SSS'])

    def check(passes, compare_baseline=False):
        if compare_baseline:
            close(passes['Combined'], baseline['Combined'], 'LPE must not change Combined')
        close(passes['LPE_Key'], passes['Combined_LPEReference'], 'Selected light must match light group')
        close(passes['LPE_KeyAgain'], passes['LPE_Key'], 'One light may feed multiple AOVs')
        close(passes['LPE_Empty'], 0, 'Empty light selection must stay black')
        sss = contribution(passes, 'SSS', 'Direct') + contribution(passes, 'SSS', 'Indirect')
        close(passes['LPE_SurfaceSSS'], sss, 'Object SSS selection must include indirect illumination')
        close(passes['LPE_MaterialSSS'], sss, 'Material selection must agree with object selection')
        close(passes['LPE_SurfaceDiffuse'],
              contribution(passes, 'Diffuse', 'Direct') + contribution(passes, 'Diffuse', 'Indirect'),
              'Diffuse selection must exclude SSS')
        close(passes['LPE_DirectSSS'], contribution(passes, 'SSS', 'Direct'), 'Ordered L -> sphere is direct')
        close(passes['LPE_IndirectSSS'], contribution(passes, 'SSS', 'Indirect'), 'Ordered L -> ground -> sphere is indirect')
        assert passes['LPE_Key'].max() > 0.001
        assert passes['LPE_IndirectSSS'].max() > 0.0001

    check(render(directory, 'lpe'), compare_baseline=True)

    # Camera transparency must not consume an unselected scattering event.
    bpy.ops.mesh.primitive_plane_add(size=8, location=(0, -2, 1), rotation=(np.pi / 2, 0, 0))
    foreground = bpy.context.object
    foreground.data.materials.append(material('Transparent Foreground', 'ShaderNodeBsdfTransparent', (0.7, 0.8, 0.9))[0])
    transparent = render(directory, 'lpe_transparent')
    check(transparent)

    # The graph must work without enabling the old lighting passes.
    layer = bpy.context.view_layer
    for family in ('diffuse', 'subsurface', 'glossy', 'transmission'):
        for component in ('direct', 'indirect', 'color'):
            setattr(layer, 'use_pass_%s_%s' % (family, component), False)
    layer.use_pass_emit = False
    layer.use_pass_environment = False
    layer.cycles.use_pass_volume_direct = False
    layer.cycles.use_pass_volume_indirect = False
    for group in list(layer.lightgroups):
        layer.lightgroups.remove(group)
    layer.update_render_passes()
    standalone = render(directory, 'lpe_without_builtin_passes')
    close(standalone['Combined'], transparent['Combined'], 'LPE-only configuration must preserve Combined')
    for name in transparent:
        if name.startswith('LPE_'):
            close(standalone[name], transparent[name], 'LPE must not depend on enabled builtin passes: ' + name)

    # Mixed colored closures exercise the stochastic event classifier and its spectral correction.
    nodes = mat.node_tree.nodes
    diffuse = nodes.new('ShaderNodeBsdfDiffuse')
    diffuse.inputs['Color'].default_value = (0.2, 0.5, 0.8, 1)
    glossy = nodes.new('ShaderNodeBsdfAnisotropic')
    glossy.inputs['Color'].default_value = (0.9, 0.2, 0.1, 1)
    glossy.inputs['Roughness'].default_value = 0.35
    mix = nodes.new('ShaderNodeMixShader')
    mix.inputs[0].default_value = 0.5
    mat.node_tree.links.new(diffuse.outputs[0], mix.inputs[1])
    mat.node_tree.links.new(glossy.outputs[0], mix.inputs[2])
    mat.node_tree.links.new(mix.outputs[0], shader_output.inputs['Surface'])
    scene.cycles.samples = 256
    for family in ('diffuse', 'glossy'):
        for component in ('direct', 'indirect', 'color'):
            setattr(layer, 'use_pass_%s_%s' % (family, component), True)
    add_pass('SurfaceGlossy', surface.outputs['Glossy'])
    add_pass('DirectDiffuse', direct.outputs['Diffuse'])
    add_pass('DirectGlossy', direct.outputs['Glossy'])
    bpy.context.view_layer.lpe_node_tree = None
    mixed_baseline = render(directory, 'mixed_baseline')
    bpy.context.view_layer.lpe_node_tree = tree
    mixed = render(directory, 'mixed_lpe')
    close(mixed['Combined'], mixed_baseline['Combined'], 'Mixed BSDF classification must not change Combined')
    for family in ('Diffuse', 'Glossy'):
        actual = mixed['LPE_Surface' + family] - mixed['LPE_Direct' + family]
        expected = contribution(mixed, family, 'Indirect')
        assert expected.sum() > 0.01, family
        np.testing.assert_allclose(actual.sum(axis=(0, 1)), expected.sum(axis=(0, 1)),
                                   rtol=0.12, atol=0.001,
                                   err_msg='Mixed BSDF indirect contribution: ' + family)

    output.path_items[0].name = 'Renamed'
    assert 'LPE_Renamed' in available_passes(scene)
    assert 'LPE_Key' not in available_passes(scene)
    output.path_items.remove(output.path_items[0])
    assert 'LPE_Renamed' not in available_passes(scene)
    bpy.context.view_layer.lpe_node_tree = None
    assert not any(name.startswith('LPE_') for name in available_passes(scene))
    print('Native LPE illumination tests passed:', device, flush=True)


def run_world(directory, device):
    scene, mat, shader, shader_output, light, ground = setup(device)
    layer = bpy.context.view_layer
    scene.compositing_node_group.nodes['Render Layers'].scene = scene
    scene.cycles.max_bounces = 1
    scene.render.film_transparent = False
    # World and lamp coexist, so matching all emitters by accident cannot pass.
    layer.lightgroups.add(name='WorldReference')
    scene.world.lightgroup = 'WorldReference'
    sphere = next(ob for ob in scene.objects
                  if ob.type == 'MESH' and mat in ob.data.materials[:])
    tree = bpy.data.node_groups.new('World LPE Test', 'LPENodeTree')
    layer.lpe_node_tree = tree
    world = tree.nodes.new('LPENodeWorld')
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()

    def add_pass(name, socket):
        output.path_items.new(name)
        tree.links.new(socket, item_input(output, len(output.path_items) - 1))

    add_pass('World', world.outputs['Total Light'])
    for event in ('SSS', 'Diffuse'):
        add_pass('World' + event, world.outputs[event])
    direct = tree.nodes.new('LPENodeObject')
    item_input(direct).default_value = sphere
    tree.links.new(world.outputs['Total Light'], direct.inputs['Light Path'])
    add_pass('WorldDirect', direct.outputs['SSS'])
    bounce = tree.nodes.new('LPENodeObject')
    item_input(bounce).default_value = ground
    tree.links.new(world.outputs['Total Light'], bounce.inputs['Light Path'])
    indirect = tree.nodes.new('LPENodeObject')
    item_input(indirect).default_value = sphere
    tree.links.new(bounce.outputs['Diffuse'], indirect.inputs['Light Path'])
    add_pass('WorldIndirect', indirect.outputs['SSS'])

    def check(passes):
        close(passes['LPE_World'], passes['Combined_WorldReference'],
              'World selection must match the world light group, excluding lamps')
        close(passes['LPE_WorldSSS'], passes['LPE_WorldDirect'],
              'World SSS is the scatter nearest the source')
        close(passes['LPE_WorldDiffuse'], passes['LPE_WorldIndirect'],
              'World diffuse includes ground bounce illumination')
        close(passes['LPE_World'], passes['Environment'] +
              passes['LPE_WorldDirect'] + passes['LPE_WorldIndirect'],
              'World selection must partition into background, direct, and indirect paths')
        assert passes['LPE_WorldDirect'].max() > 0.0001
        assert passes['LPE_WorldIndirect'].max() > 0.00001

    for method in ('AUTOMATIC', 'NONE'):
        scene.world.cycles.sampling_method = method
        layer.lpe_node_tree = None
        baseline = render(directory, 'world_baseline_' + method)
        layer.lpe_node_tree = tree
        passes = render(directory, 'world_lpe_' + method)
        close(passes['Combined'], baseline['Combined'], 'World LPE must not change Combined')
        check(passes)

    # The rendered world is the layer override, never an arbitrary World datablock.
    override = scene.world.copy()
    override.node_tree.nodes['Background'].inputs['Color'].default_value = (0.7, 0.2, 0.1, 1)
    override.cycles.sampling_method = 'AUTOMATIC'
    layer.world_override = override
    check(render(directory, 'world_override'))
    scene.render.film_transparent = True
    transparent = render(directory, 'world_transparent')
    check(transparent)
    for family in ('diffuse', 'subsurface', 'glossy', 'transmission'):
        for component in ('direct', 'indirect', 'color'):
            setattr(layer, 'use_pass_%s_%s' % (family, component), False)
    layer.use_pass_emit = False
    layer.use_pass_environment = False
    layer.cycles.use_pass_volume_direct = False
    layer.cycles.use_pass_volume_indirect = False
    for group in list(layer.lightgroups):
        layer.lightgroups.remove(group)
    layer.update_render_passes()
    standalone = render(directory, 'world_standalone')
    close(standalone['Combined'], transparent['Combined'], 'Standalone World must preserve Combined')
    for name in transparent:
        if name.startswith('LPE_'):
            close(standalone[name], transparent[name],
                  'Transparent World LPE must not depend on the Environment pass: ' + name)

    # Render Layers declarations must follow the selected layer's binding.
    second = scene.view_layers.new('No LPE')
    render_layers = scene.compositing_node_group.nodes['Render Layers']
    render_layers.layer = second.name
    assert not any(name.startswith('LPE_') for name in available_passes(scene))
    render_layers.layer = layer.name
    assert 'LPE_World' in available_passes(scene)
    second_tree = bpy.data.node_groups.new('Second Layer LPE', 'LPENodeTree')
    second_world = second_tree.nodes.new('LPENodeWorld')
    second_output = second_tree.nodes.new('LPENodeOutput')
    second_output.path_items[0].name = 'SecondWorld'
    second_tree.links.new(second_world.outputs['Total Light'], item_input(second_output))
    second.lpe_node_tree = second_tree
    second.lightgroups.add(name='WorldReference')
    bpy.context.window.view_layer = second
    passes = render(directory, 'world_second_layer')
    assert 'LPE_World' not in passes
    close(passes['LPE_SecondWorld'], passes['Combined_WorldReference'],
          'Second view layer must use its own LPE tree and World')
    bpy.context.window.view_layer = layer
    scene.view_layers.remove(second)
    bpy.data.node_groups.remove(second_tree)

    layer.world_override = None
    scene.world = None
    passes = render(directory, 'world_absent')
    for name, pixels in passes.items():
        if name.startswith('LPE_'):
            close(pixels, 0, 'Missing world must select no light: ' + name)
    print('Native LPE world tests passed:', device, flush=True)


def run_masks_math(directory, device):
    scene, mat, shader, shader_output, light, ground = setup(device)
    layer = bpy.context.view_layer
    scene.compositing_node_group.nodes['Render Layers'].scene = scene
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
    light.data.energy = 0
    sphere = next(ob for ob in scene.objects
                  if ob.type == 'MESH' and mat in ob.data.materials[:])
    tree = bpy.data.node_groups.new('Mask Math LPE Test', 'LPENodeTree')
    layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()

    def add_pass(name, socket):
        output.path_items.new(name)
        tree.links.new(socket, item_input(output, len(output.path_items) - 1))

    surface = tree.nodes.new('LPENodeObject')
    item_input(surface).default_value = sphere
    by_material = tree.nodes.new('LPENodeMaterial')
    item_input(by_material).default_value = mat
    empty = tree.nodes.new('LPENodeObject')
    add_pass('ObjectMask', surface.outputs['Mask'])
    add_pass('MaterialMask', by_material.outputs['Mask'])
    add_pass('EmptyMask', empty.outputs['Mask'])
    power = tree.nodes.new('ShaderNodeMath')
    power.operation = 'POWER'
    power.inputs[1].default_value = 2
    tree.links.new(surface.outputs['Mask'], power.inputs[0])
    add_pass('SquaredMask', power.outputs[0])
    render_layers = scene.compositing_node_group.nodes['Render Layers']
    assert render_layers.outputs['LPE_ObjectMask'].type == 'VALUE'
    passes = render(directory, 'masks_in_dark')
    close(passes['Combined'], 0, 'The mask reference scene has no illumination')
    mask = passes['LPE_ObjectMask']
    assert mask.max() > 0.99
    assert np.any((mask > 0) & (mask < 1)), 'Mask edges must be antialiased'
    close(mask, passes['LPE_MaterialMask'], 'Matching object and material share coverage')
    close(passes['LPE_EmptyMask'], 0, 'Empty mask selection is black')
    close(passes['LPE_SquaredMask'], mask ** 2,
          'Nonlinear Math operates after sample accumulation')


    # A partly transparent surface must reduce coverage rather than lighting the mask.
    transparent = mat.node_tree.nodes.new('ShaderNodeBsdfTransparent')
    mix_shader = mat.node_tree.nodes.new('ShaderNodeMixShader')
    mix_shader.inputs[0].default_value = 0.5
    mat.node_tree.links.new(transparent.outputs[0], mix_shader.inputs[1])
    mat.node_tree.links.new(shader.outputs[0], mix_shader.inputs[2])
    mat.node_tree.links.new(mix_shader.outputs[0], shader_output.inputs['Surface'])
    passes = render(directory, 'masks_transparent')
    coverage = passes['LPE_ObjectMask']
    close(coverage, passes['LPE_MaterialMask'], 'Transparent object/material coverage agrees')
    assert 0 < coverage.sum() < mask.sum()
    close(passes['LPE_SquaredMask'], coverage ** 2, 'Transparent mask math stays post-accumulation')
    print('Native LPE mask and math tests passed:', device, flush=True)


def run_reflection_mask(directory, device):
    scene, mat, shader, shader_output, light, ground = setup(device)
    from mathutils import Vector
    scene.cycles.samples = 256
    scene.cycles.max_bounces = 2
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
    light.data.energy = 0
    sphere = next(ob for ob in scene.objects
                  if ob.type == 'MESH' and mat in ob.data.materials[:])
    sphere.location = (0, 1, 1.1)
    sphere.scale = (0.7, 0.7, 0.7)
    sphere.visible_camera = False
    ground.location.z = 0
    ground.visible_camera = True
    ground.data.materials.clear()
    mirror, glossy, _ = material('Rough Mirror', 'ShaderNodeBsdfAnisotropic', (0.6, 0.6, 0.6))
    glossy.inputs['Roughness'].default_value = 0.23
    ground.data.materials.append(mirror)
    scene.camera.location = (0, -6, 4)
    scene.camera.rotation_euler = (Vector((0, 0, 0)) - scene.camera.location).to_track_quat('-Z', 'Y').to_euler()
    scene.camera.data.ortho_scale = 4
    # No direct emission sampling: a unit-emission target is an exact reference
    # for the BSDF-transport coverage estimator, including rough reflection.
    mat.cycles.emission_sampling = 'NONE'
    layer = bpy.context.view_layer
    tree = bpy.data.node_groups.new('Reflected Influence Mask', 'LPENodeTree')
    layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    target = tree.nodes.new('LPENodeObject')
    item_input(target).default_value = sphere
    material_target = tree.nodes.new('LPENodeMaterial')
    item_input(material_target).default_value = mat
    reflector = tree.nodes.new('LPENodeObject')
    item_input(reflector).default_value = ground
    tree.links.new(target.outputs['Total Light'], reflector.inputs['Light Path'])
    path_mask = tree.nodes.new('LPENodeMask')
    tree.links.new(reflector.outputs['Glossy'], path_mask.inputs['Light Path'])

    def add_pass(name, socket):
        output.path_items.new(name)
        target_socket = item_input(output, len(output.path_items) - 1)
        tree.links.new(socket, target_socket)
        assert item_input(output, len(output.path_items) - 1).type == 'VALUE'

    add_pass('ObjectInfluence', target.outputs['Mask'])
    add_pass('MaterialInfluence', material_target.outputs['Mask'])
    add_pass('OrderedInfluence', reflector.outputs['Mask'])
    add_pass('GlossyInfluence', path_mask.outputs['Mask'])
    # The same coverage path is commonly authored with a Light/World seed.
    # Alpha describes the selected surfaces even when the source is unlit.
    for source_type in ('Light', 'World'):
        seed = tree.nodes.new('LPENode' + source_type)
        if source_type == 'Light':
            item_input(seed).default_value = light
        seeded_target = tree.nodes.new('LPENodeObject')
        item_input(seeded_target).default_value = sphere
        seeded_reflector = tree.nodes.new('LPENodeObject')
        item_input(seeded_reflector).default_value = ground
        tree.links.new(seed.outputs['Total Light'], seeded_target.inputs['Light Path'])
        tree.links.new(seeded_target.outputs['Total Light'], seeded_reflector.inputs['Light Path'])
        seeded_mask = tree.nodes.new('LPENodeMask')
        tree.links.new(seeded_reflector.outputs['Glossy'], seeded_mask.inputs['Light Path'])
        add_pass(source_type + 'SeededInfluence', seeded_mask.outputs['Mask'])
    dark = render(directory, 'rough_reflection_mask_dark')
    mask = dark['LPE_GlossyInfluence']
    assert mask.ndim == 2, 'A mask must stay a single float channel in the EXR'
    assert mask.max() > 0.01, 'An object hidden from the camera must appear through its reflection'
    close(dark['Combined'], 0, 'Influence coverage does not need illumination')
    for name in ('ObjectInfluence', 'MaterialInfluence', 'OrderedInfluence',
                 'LightSeededInfluence', 'WorldSeededInfluence'):
        close(dark['LPE_' + name], mask, 'Equivalent reflected path masks must agree')
    emission = mat.node_tree.nodes.new('ShaderNodeEmission')
    emission.inputs['Color'].default_value = (1, 1, 1, 1)
    emission.inputs['Strength'].default_value = 1
    mat.node_tree.links.new(emission.outputs[0], shader_output.inputs['Surface'])
    reference = render(directory, 'rough_reflection_mask_reference')
    close(reference['LPE_GlossyInfluence'], reference['Combined'].mean(axis=2),
          'Path mask must match a unit-opacity target transported through the rough mirror')
    close(mask, reference['LPE_GlossyInfluence'], 'Target emission does not change influence alpha')
    emission.inputs['Strength'].default_value = 7
    changed = render(directory, 'rough_reflection_mask_bright')
    close(mask, changed['LPE_GlossyInfluence'], 'Illumination changes must not scale the mask')
    assert not layer.use_pass_cryptomatte_object and not layer.use_pass_cryptomatte_material
    print('Reflected LPE influence mask tests passed:', device, flush=True)


def run_instances(directory, device):
    scene, mat, shader, shader_output, light, ground = setup(device)
    scene.cycles.max_bounces = 0
    sphere = next(ob for ob in scene.objects
                  if ob.type == 'MESH' and mat in ob.data.materials[:])
    diffuse = mat.node_tree.nodes.new('ShaderNodeBsdfDiffuse')
    mat.node_tree.links.new(diffuse.outputs[0], shader_output.inputs['Surface'])
    sphere.scale = (0.55,) * 3
    # Isolate identity partitioning from cross-instance GI. Separate influence
    # masks may otherwise overlap when one copy reflects onto the other.
    sphere.visible_diffuse = False
    collection = bpy.data.collections.new('Instanced Mesh')
    collection.objects.link(sphere)
    for owner in list(sphere.users_collection):
        if owner != collection:
            owner.objects.unlink(sphere)

    def instance(name, collection, location, owner):
        obj = bpy.data.objects.new(name, None)
        obj.instance_type = 'COLLECTION'
        obj.instance_collection = collection
        obj.location = location
        owner.objects.link(obj)
        return obj

    left = instance('Left Instance', collection, (-0.7, 0, 0), scene.collection)
    nested = bpy.data.collections.new('Nested Instance')
    instance('Nested Child', collection, (0, 0, 0), nested)
    right = instance('Right Instance', nested, (0.7, 0, 0), scene.collection)
    empty = bpy.data.objects.new('Empty Without Instances', None)
    scene.collection.objects.link(empty)
    tree = bpy.data.node_groups.new('Instance LPE Test', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    for name, obj in (('Left', left), ('Right', right), ('Source', sphere), ('Empty', empty)):
        node = tree.nodes.new('LPENodeObject')
        item_input(node).default_value = obj
        for channel in ('Mask', 'Total Light'):
            output.path_items.new(name + channel)
            tree.links.new(node.outputs[channel], item_input(output, len(output.path_items) - 1))
    passes = render(directory, 'instance_selection')
    for channel in ('Mask', 'Total Light'):
        a = passes['LPE_Left' + channel]
        b = passes['LPE_Right' + channel]
        assert a.max() > 0.01 and b.max() > 0.01, 'Each empty must select its rendered instances'
        assert np.max(np.abs(a - b)) > 0.01, 'Copies of one source mesh must remain distinguishable'
        close(a + b, passes['LPE_Source' + channel], 'Instance roots partition the source copies')
        close(passes['LPE_Empty' + channel], 0, 'An ordinary empty has no rendered geometry')
    assert passes['LPE_LeftMask'].ndim == 2
    print('Native LPE instance tests passed:', device, flush=True)


def run_event_counts(directory, device):
    scene, mat, _, shader_output, key, _ = setup(device)
    diffuse = mat.node_tree.nodes.new('ShaderNodeBsdfDiffuse')
    mat.node_tree.links.new(diffuse.outputs[0], shader_output.inputs['Surface'])
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
    scene.cycles.max_bounces = 2
    scene.cycles.samples = 128
    key.data.color = (1, 0, 0)
    fill = key.copy()
    fill.data = key.data.copy()
    scene.collection.objects.link(fill)
    fill.data.color = (0, 1, 0)

    tree = bpy.data.node_groups.new('Exact Event Count', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = key

    def add_pass(name, socket):
        output.path_items.new(name)
        tree.links.new(socket, item_input(output, len(output.path_items) - 1))

    def counted(name, count, event='DIFFUSE', upstream=None):
        node = tree.nodes.new('LPENodeEvent')
        assert len(node.inputs) == len(node.outputs) == 1
        node.event, node.count = event, count
        if upstream:
            tree.links.new(upstream, node.inputs[0])
        add_pass(name, node.outputs[0])
        return node

    diffuse_bins = [counted('D' + str(n), n) for n in range(4)]
    key_two = counted('KeyTwo', 2, upstream=source.outputs['Total Light'])
    counted('NoGloss', 0, 'GLOSSY', key_two.outputs[0])
    counted('AnyTwo', 2, 'TOTAL')
    merged = tree.nodes.new('LPENodeMerge')
    tree.links.new(diffuse_bins[2].outputs[0], merged.inputs[0])
    tree.links.new(key_two.outputs[0], merged.inputs[0])
    add_pass('Union', merged.outputs[0])
    additive = tree.nodes.new('LPENodeMerge')
    additive.mode = 'ADD'
    tree.links.new(diffuse_bins[2].outputs[0], additive.inputs[0])
    tree.links.new(key_two.outputs[0], additive.inputs[0])
    add_pass('Add', additive.outputs[0])
    assert not tree.state_error, tree.state_error
    passes = render(directory, 'event_counts')
    bins = [passes['LPE_D' + str(n)] for n in range(4)]
    close(bins[0], 0, 'No camera-visible emitters')
    assert all(image.sum() > .01 for image in bins[1:])
    close(bins[1], contribution(passes, 'Diffuse', 'Direct'), 'One diffuse event is direct light')
    close(bins[2] + bins[3], contribution(passes, 'Diffuse', 'Indirect'), 'Two and three diffuse events are indirect')
    close(sum(bins), passes['Combined'], 'Exact counts partition all light')
    close(passes['LPE_AnyTwo'], bins[2], 'All scattering is diffuse')
    close(passes['LPE_Union'], bins[2], 'Overlapping counted paths contribute once')
    close(passes['LPE_Add'], bins[2] + passes['LPE_KeyTwo'], 'Add retains both overlapping counted contributions')
    close(passes['LPE_KeyTwo'][..., 0], bins[2][..., 0], 'Selected red source')
    close(passes['LPE_KeyTwo'][..., 1:], 0, 'Exclude the green source')
    assert bins[2][..., 1].sum() > .01, 'An unconnected Event must include both lights'
    close(passes['LPE_NoGloss'], passes['LPE_KeyTwo'], 'Chained counts must both match')

    key_two.count = 1
    changed = render(directory, 'changed_event_count')
    close(changed['LPE_KeyTwo'][..., 0], bins[1][..., 0], 'Changing count updates the sampled path')
    close(changed['LPE_Union'], bins[2] + changed['LPE_KeyTwo'], 'Disjoint counts both contribute')
    close(changed['LPE_Add'], changed['LPE_Union'], 'Both modes agree for disjoint counts')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', default='CPU', choices=['CPU', 'CUDA', 'OPTIX'])
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    with tempfile.TemporaryDirectory() as directory:
        run_event_counts(Path(directory), args.device)
        run(Path(directory), args.device)
        run_world(Path(directory), args.device)
        run_masks_math(Path(directory), args.device)
        run_reflection_mask(Path(directory), args.device)
        run_instances(Path(directory), args.device)
