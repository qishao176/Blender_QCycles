# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Merge Paths preserves Light Edit scopes and does not add overlapping energy."""
import argparse
from pathlib import Path
import sys
import tempfile

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_lpe_stage3 import run_union
from cycles_sss_passes import setup, render, close


def run(directory, device):
    scene, _, _, _, first, _ = setup(device)
    second = first.copy()
    second.data = first.data.copy()
    second.location.x *= -1
    scene.collection.objects.link(second)
    tree = bpy.data.node_groups.new('Edited path union', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()

    def emit(name, socket):
        output.path_items.new(name)
        tree.links.new(socket, item_input(output, len(output.path_items) - 1))

    managers = []
    sources = []
    for light, factor in ((first, 0.5), (second, 1.5)):
        source = tree.nodes.new('LPENodeLight')
        item_input(source).default_value = light
        offset = tree.nodes.new('LPENodeLightOffset')
        offset.value = factor
        manager = tree.nodes.new('LPENodeSceneEdit')
        tree.links.new(source.outputs[0], offset.inputs[0])
        tree.links.new(offset.outputs[0], item_input(manager))
        managers.append(manager)
        sources.append(source)
    merge = tree.nodes.new('LPENodeMerge')
    tree.links.new(managers[0].outputs[0], merge.inputs[0])
    emit('Single', merge.outputs[0])
    emit('A', managers[0].outputs[0])
    assert not tree.state_error, tree.state_error
    passes = render(directory, 'merge_single_edit')
    close(passes['LPE_Single'], passes['LPE_A'], 'Single edited path passthrough')
    before = tree.state_count
    tree.links.new(managers[1].outputs[0], merge.inputs[0])
    assert tree.state_count == before, 'Merge must reuse the existing Light Edit requirements'
    emit('B', managers[1].outputs[0])
    nested = tree.nodes.new('LPENodeMerge')
    tree.links.new(merge.outputs[0], nested.inputs[0])
    tree.links.new(managers[0].outputs[0], nested.inputs[0])
    emit('Nested', nested.outputs[0])
    assert not tree.state_error, tree.state_error
    passes = render(directory, 'merge_two_edits')
    expected = passes['LPE_A'] + passes['LPE_B']
    close(passes['LPE_Single'], expected, 'Distinct edited lights form an exact union')
    close(passes['LPE_Nested'], expected, 'Nested duplicate must not add twice')
    assert expected.max() > 0.01
    # A merged output must retain the scopes needed to apply both upstream edits.
    while len(output.path_items) > 1:
        output.path_items.remove(output.path_items[-1])
    before_apply = render(directory, 'merge_apply_scope')
    close(before_apply['LPE_Single'], expected, 'Removing reference outputs keeps the union')
    assert bpy.ops.node.lpe_apply(tree_uid=tree.session_uid,
                                 node_identifier=output.node_identifier,
                                 item_identifier='Item_%d' % output.path_items[0].identifier,
                                 output_scope=True) == {'FINISHED'}
    after = render(directory, 'merge_applied')
    close(after['LPE_Single'], expected, 'Apply preserves the merged native result')
    disjoint = tree.nodes.new('LPENodeMerge')
    counters = []
    for count in (1, 2):
        counted = tree.nodes.new('LPENodeEvent')
        counted.event, counted.count = 'DIFFUSE', count
        counters.append(counted)
        tree.links.new(managers[0].outputs[0], counted.inputs[0])
        tree.links.new(counted.outputs[0], disjoint.inputs[0])
        emit('D' + str(count), counted.outputs[0])
    emit('CountUnion', disjoint.outputs[0])
    assert not tree.state_error, tree.state_error
    separated = render(directory, 'merge_edited_counts')
    close(separated['LPE_CountUnion'], separated['LPE_D1'] + separated['LPE_D2'],
          'Different exact counts on the same edited source are disjoint')

    counters[0].mode = 'PATH_COUNT'
    counters[0].count_mode = 'AT_LEAST_ONCE'
    assert 'overlapping' in tree.state_error, tree.state_error
    counters[1].count = 0
    assert not tree.state_error, tree.state_error
    partitioned = render(directory, 'merge_presence_and_zero')
    close(partitioned['LPE_CountUnion'], partitioned['LPE_D1'] + partitioned['LPE_D2'],
          'Presence and exact zero on the same edited source are disjoint')

    # An overlapping, separately authored edit is ambiguous; never silently sum it.
    item_input(sources[1]).default_value = first
    assert 'overlapping' in tree.state_error, tree.state_error
    print('PASS: Merge Paths after Light Edit, disjoint union, duplicate, Apply:', device, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CPU')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory), args.device)
        run_union(Path(directory), args.device)
