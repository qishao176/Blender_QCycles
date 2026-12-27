# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: Apache-2.0

"""Compare selected shadows with native Cycles renders of the same scene.

Run with --background --factory-startup --python-exit-code 1 -P this.py -- --device CPU.
Use CUDA or OPTIX to also exercise the four-hit GPU shadow intersection buffer.
"""

import argparse
from pathlib import Path
import sys
import tempfile

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_lpe_state_limits import connect
from cycles_sss_passes import close, material, render, setup


def run(directory, device):
    scene, _, _, _, light, ground = setup(device)
    sphere = next(o for o in scene.objects if o.type == 'MESH' and o != ground)
    bpy.data.objects.remove(sphere, do_unlink=True)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
    scene.render.resolution_x = scene.render.resolution_y = 24
    scene.render.use_persistent_data = True
    scene.cycles.samples = 4
    scene.cycles.max_bounces = 1
    scene.cycles.diffuse_bounces = 0
    scene.cycles.transparent_max_bounces = 16
    ground.visible_camera = True
    ground.location.z = 0
    scene.camera.location = (0, 0, 4)
    scene.camera.rotation_euler = (0, 0, 0)
    light.location = (0, 0, 6)
    light.data.type = 'POINT'
    light.data.shadow_soft_size = 0
    layer = bpy.context.view_layer
    layer.lightgroups.add(name='Selected')
    light.lightgroup = 'Selected'

    def sheet(z, mat):
        # Keep the quad's shared edge away from the diagonal of pixel centers.
        bpy.ops.mesh.primitive_plane_add(size=6, location=(0.137, -0.28, z))
        obj = bpy.context.object
        obj.visible_camera = False
        obj.data.materials.append(mat)
        return obj

    color_a = (0.25, 0.5, 1.0)
    color_b = (0.8, 0.6, 0.4)
    mat_a, shader_a, output_a = material('First', 'ShaderNodeBsdfTransparent', color_a)
    mat_b, _, _ = material('Second', 'ShaderNodeBsdfTransparent', color_b)
    a, b = sheet(1, mat_a), sheet(3, mat_b)
    tree = bpy.data.node_groups.new('Transparent shadows', 'LPENodeTree')
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = light
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()

    def add_shadow(name, casters, by_material=False, mask=False):
        node = tree.nodes.new('LPENodeMaterial' if by_material else 'LPENodeObject')
        for index, caster in enumerate(casters):
            if index:
                node.path_items.new(caster.name)
            item_input(node, index).default_value = caster
        receiver = tree.nodes.new('LPENodeObject')
        item_input(receiver).default_value = ground
        tree.links.new(source.outputs['Total Light'], node.inputs['Light Path'])
        tree.links.new(node.outputs['Shadow'], receiver.inputs['Light Path'])
        connect(tree, output, name, receiver.outputs['Total Light'])
        if mask:
            connect(tree, output, name + 'Mask', receiver.outputs['Mask'])

    groups = {'A': [a], 'B': [b], 'Both': [a, b]}
    for name, casters in groups.items():
        add_shadow(name, casters, mask=True)
    add_shadow('MaterialA', [mat_a], by_material=True)
    connect(tree, output, 'Light', source.outputs['Total Light'])
    assert not tree.state_error, tree.state_error

    def check(label):
        # Reference renders have no LPE graph at all. Change only shadow visibility
        # for the selected casters. Other sheets, including opaque ones, stay in place.
        layer.lpe_node_tree = None
        native = render(directory, label + '_native')
        expected = {}
        for name, casters in groups.items():
            for obj in casters:
                obj.visible_shadow = False
            try:
                ref = render(directory, label + '_without_' + name)['Combined_Selected']
            finally:
                for obj in casters:
                    obj.visible_shadow = True
            ratio = np.divide(native['Combined_Selected'], ref, out=np.ones_like(ref), where=ref > 0)
            expected[name] = np.clip(ratio, 0, 1)

        layer.lpe_node_tree = tree
        observed = render(directory, label + '_observed')
        for name, values in native.items():
            close(observed[name], values, label + ' changed native ' + name)
        close(observed['LPE_Light'], native['Combined_Selected'], label + ' duplicate light contribution')
        for name, ratio in expected.items():
            close(observed['LPE_' + name], ratio, label + ' visibility ' + name)
            close(observed['LPE_' + name + 'Mask'], 1 - ratio.mean(axis=2), label + ' mask ' + name)
        close(observed['LPE_MaterialA'], expected['A'], label + ' material selection')
        print('PASS', label, observed['LPE_Both'].mean(axis=(0, 1)), flush=True)
        return observed

    first = check('two_colors')
    for name, color in [('A', color_a), ('B', color_b), ('Both', np.multiply(color_a, color_b))]:
        values = first['LPE_' + name]
        close(values, np.broadcast_to(color, values.shape), 'Known RGB transmittance ' + name)
    # With light MIS off these native renders use exactly the same direct light samples.
    light.data.type = 'AREA'
    light.data.size = 2
    light.rotation_euler = (0, 0, 0)
    light.data.cycles.use_multiple_importance_sampling = False
    scene.cycles.samples = 16
    a.location.x = 3
    penumbra = check('soft_shadow')['LPE_A'][:, :, 0]
    assert np.any((penumbra > 0.3) & (penumbra < 0.95))
    a.location.x = 0.137
    light.data.type = 'POINT'
    light.data.shadow_soft_size = 0
    light.data.cycles.use_multiple_importance_sampling = True
    scene.cycles.samples = 4
    a.location.z, b.location.z = 3, 1
    check('reverse')
    shader_a.inputs['Color'].default_value = (0, 0.5, 1, 1)
    check('zero_channel')
    light.data.shadow_color = (0.75, 0.25, 0)
    check('tinted')
    shader_a.inputs['Color'].default_value = (0, 0, 0, 1)
    check('black_tinted')
    light.data.shadow_color = (0, 0, 0)
    check('black')
    shader_a.inputs['Color'].default_value = (*color_a, 1)
    scene.cycles.sample_clamp_direct = 0.01
    check('direct_clamp')
    scene.cycles.sample_clamp_direct = 0
    mat_a.use_transparent_shadow = False
    close(check('opaque_a')['LPE_B'], 1, 'Removing B cannot reveal the light behind A')
    mat_b.use_transparent_shadow = False
    close(check('opaque_pair')['LPE_Both'], 0, 'Only removing both opaque sheets reveals the light')
    a.cycles.use_nested_dielectric = True
    mat_a.cycles.nested_dielectric_priority = 2
    close(check('nested_disabled')['LPE_B'], 1, 'Nested A must still block the reference without B')
    a.cycles.use_nested_dielectric = False
    mat_a.cycles.nested_dielectric_priority = 0
    mat_a.use_transparent_shadow = mat_b.use_transparent_shadow = True

    # Exercise per-hit shader evaluation, including fully opaque texels.
    nodes = mat_a.node_tree.nodes
    links = mat_a.node_tree.links
    principled = nodes.new('ShaderNodeBsdfPrincipled')
    checker = nodes.new('ShaderNodeTexChecker')
    checker.inputs['Scale'].default_value = 7
    checker.inputs['Color1'].default_value = (0.3, 0.3, 0.3, 1)
    checker.inputs['Color2'].default_value = (1, 1, 1, 1)
    links.new(checker.outputs['Color'], principled.inputs['Alpha'])
    links.new(principled.outputs[0], output_a.inputs['Surface'])
    textured = check('principled_alpha')['LPE_A']
    assert textured.min() < 0.01 and textured.max() > 0.65
    links.new(shader_a.outputs[0], output_a.inputs['Surface'])

    # Excluding a sheet must also reset the depth and bounce budget seen by later hits.
    depth = nodes.new('ShaderNodeLightPath')
    links.new(depth.outputs['Transparent Depth'], shader_a.inputs['Color'])
    check('depth')
    nodes.remove(depth)
    shader_a.inputs['Color'].default_value = (*color_a, 1)
    scene.cycles.transparent_max_bounces = 1
    check('bounce_limit')
    scene.cycles.transparent_max_bounces = 16

    receiver = ground.data.materials[0].node_tree
    surface = next(n for n in receiver.nodes if n.type == 'OUTPUT_MATERIAL').inputs['Surface']
    diffuse = surface.links[0].from_socket
    mix = receiver.nodes.new('ShaderNodeMixShader')
    mix.inputs[0].default_value = 0.4
    receiver.links.new(diffuse, mix.inputs[1])
    receiver.links.new(receiver.nodes.new('ShaderNodeBsdfTransparent').outputs[0], mix.inputs[2])
    receiver.links.new(mix.outputs[0], surface)
    check('transparent_receiver')
    receiver.links.new(diffuse, surface)

    # Two overlapping closed shells exercise the shadow medium stack as well as
    # repeated intersections with the same selected object. No participating media.
    originals = [a.data, b.data]
    for obj, mat, priority in ((a, mat_a, 1), (b, mat_b, 2)):
        bpy.ops.mesh.primitive_cube_add(size=2)
        cube = bpy.context.object
        obj.data = cube.data
        bpy.data.objects.remove(cube, do_unlink=True)
        obj.data.materials.append(mat)
        obj.scale = (3, 3, 1.2)
        obj.location.z = 2.5 if obj == a else 1.8
        obj.cycles.use_nested_dielectric = True
        mat.cycles.nested_dielectric_priority = priority
    check('nested_shells')
    for obj, mat, mesh, z in zip((a, b), (mat_a, mat_b), originals, (3, 1)):
        obj.cycles.use_nested_dielectric = False
        mat.cycles.nested_dielectric_priority = 0
        obj.data = mesh
        obj.scale = (1, 1, 1)
        obj.location.z = z

    # AO uses a separate shadow state. It must remain independent of the shadow rules.
    layer.use_pass_ambient_occlusion = True
    independent = material('Independent', 'ShaderNodeBsdfTransparent', (0.9, 0.85, 0.95))[0]
    for i in range(7):
        sheet(1.2 + i * 0.25, independent)
        if i in (1, 2, 6):
            check('sheets_%d' % (3 + i))
    blocker = sheet(0.5, ground.data.materials[0])
    close(check('unselected_opaque')['LPE_Both'], 1, 'An independent blocker remains in the reference')
    bpy.data.objects.remove(blocker, do_unlink=True)

    # Removing the transparency restriction must not silently enable unsupported
    # participating media. Rendering should recover once the medium is gone.
    volume = nodes.new('ShaderNodeVolumeAbsorption')
    links.new(volume.outputs[0], output_a.inputs['Volume'])
    try:
        bpy.ops.render.render()
    except RuntimeError as error:
        assert 'without participating media' in str(error), str(error)
    else:
        raise AssertionError('A participating medium must still be rejected')
    finally:
        nodes.remove(volume)

    # Exercise both halves of the pending rule mask, including bit 63.
    scene.render.use_persistent_data = False
    scene.cycles.samples = 1
    output.path_items.clear()
    for i in range(64):
        add_shadow('Rule%d' % i, [b if i % 2 else a])
    assert tree.state_count == 64 and not tree.state_error, (tree.state_count, tree.state_error)
    full = render(directory, 'all_rules')
    for i in range(64):
        values = full['LPE_Rule%d' % i]
        close(values, np.broadcast_to(color_b if i % 2 else color_a, values.shape), 'Rule %d' % i)
    print('PASS: selected transparent shadows and native pass isolation', device, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CPU')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory), args.device)
