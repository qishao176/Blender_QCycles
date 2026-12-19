# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Native per-instance light override regression."""
import argparse
from pathlib import Path
import sys
import tempfile
import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import setup, render, read_passes, close
from cycles_lpe_passes import item_input


def shared_instances(directory, device):
    for base_power, target_power in ((0, 900), (500, 0)):
        scene, material, shader, shader_output, key, ground = setup(device)
        scene.render.use_persistent_data = True
        key.data.energy = base_power
        other = key.copy()
        scene.collection.objects.link(other)
        other.location.x += 4
        tree = bpy.data.node_groups.new('Shared light instance override', 'LPENodeTree')
        bpy.context.view_layer.lpe_node_tree = tree
        source = tree.nodes.new('LPENodeLight')
        item_input(source).default_value = key
        override = tree.nodes.new('LPENodeLightOverride')
        override.power = target_power
        manager = tree.nodes.new('LPENodeSceneEdit')
        output = tree.nodes.new('LPENodeOutput')
        output.path_items.new('Override')
        tree.links.new(source.outputs[0], override.inputs[0])
        tree.links.new(override.outputs[0], item_input(manager))
        tree.links.new(manager.outputs[0], item_input(output))
        virtual = render(directory, 'shared_virtual_%d' % target_power)
        assert other.data == key.data and key.data.energy == base_power
        bpy.context.view_layer.lpe_node_tree = None
        key.data = key.data.copy()
        key.data.energy = target_power
        explicit = render(directory, 'shared_explicit_%d' % target_power)
        close(virtual['Combined'], explicit['Combined'], 'Independent shared-light instance emission')
    print('PASS: shared-light zero-to-positive and positive-to-zero native overrides:', device, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CPU')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    with tempfile.TemporaryDirectory() as directory:
        shared_instances(Path(directory), args.device)
