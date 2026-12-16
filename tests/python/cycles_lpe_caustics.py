# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0

"""Native MNEE contribution capture without expanding a repeat chain."""
import argparse
from pathlib import Path
import sys
import tempfile

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_sss_passes import setup, render, close


def run(directory, device):
    scene, material, shader, shader_output, light, ground = setup(device)
    scene.cycles.samples = 256
    scene.cycles.max_bounces = 8
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
    sphere = next(obj for obj in scene.objects if obj.type == 'MESH' and obj != ground)
    glass = material.node_tree.nodes.new('ShaderNodeBsdfGlass')
    glass.inputs['Color'].default_value = (1, 1, 1, 1)
    glass.inputs['Roughness'].default_value = 0
    glass.inputs['IOR'].default_value = 1.45
    material.node_tree.links.new(glass.outputs[0], shader_output.inputs['Surface'])
    sphere.cycles.is_caustics_caster = True
    material.cycles.caustics_refractive = True
    ground.cycles.is_caustics_receiver = True
    ground.visible_camera = True
    light.data.type = 'POINT'
    light.data.shadow_soft_size = 0.05
    light.data.cycles.is_caustics_light = True
    scene.camera.data.ortho_scale = 4.5
    baseline = render(directory, 'caustics_baseline')
    tree = bpy.data.node_groups.new('Native Shadow Caustics', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = light
    caster = tree.nodes.new('LPENodeObject')
    item_input(caster).default_value = sphere
    tree.links.new(source.outputs['Total Light'], caster.inputs['Light Path'])
    receivers = []
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()

    def emit(name, socket):
        output.path_items.new(name)
        tree.links.new(socket, item_input(output, len(output.path_items) - 1))

    emit('Total', source.outputs['Total Light'])
    for name, incoming in (('AnyCaster', source.outputs['Total Light']),
                           ('SelectedCaster', caster.outputs['Transmission'])):
        receiver = tree.nodes.new('LPENodeObject')
        receiver.shadow_caustics = True
        item_input(receiver).default_value = ground
        tree.links.new(incoming, receiver.inputs['Light Path'])
        emit(name, receiver.outputs['Diffuse'])
        receivers.append(receiver)
    assert tree.state_count == 7, (tree.state_count, tree.state_error)
    passes = render(directory, 'caustics_selected')
    close(passes['Combined'], baseline['Combined'], 'LPE must not alter native caustic sampling')
    close(passes['LPE_Total'], passes['Combined'], 'Total captures implicit MNEE vertices')
    caustics = passes['LPE_AnyCaster']
    assert caustics.max() > 0.0001, 'Reference scene must produce native shadow caustics'
    close(passes['LPE_SelectedCaster'], caustics, 'A sphere entry/exit chain uses one repeating caster state')
    item_input(caster).default_value = ground
    passes = render(directory, 'caustics_wrong_caster')
    close(passes['LPE_SelectedCaster'], 0, 'Non-caster selection must reject the manifold chain')
    light.data.cycles.is_caustics_light = False
    passes = render(directory, 'caustics_disabled')
    close(passes['LPE_AnyCaster'], 0, 'Native light caustic setting remains authoritative')
    close(passes['LPE_Total'], passes['Combined'], 'Ordinary lighting remains valid')
    print('Native MNEE LPE tests passed:', device, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', default='CPU', choices=['CPU', 'CUDA', 'OPTIX'])
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    with tempfile.TemporaryDirectory() as temporary:
        run(Path(temporary), args.device)
