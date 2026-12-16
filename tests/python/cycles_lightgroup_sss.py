# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Per-lightgroup SSS radiance, selective passes and LPE coexistence."""
import argparse
from pathlib import Path
import sys
import tempfile

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import setup, render, close, contribution, set_sss_passes
from cycles_lpe_passes import item_input


abbreviations = {'diffuse': 'Diff', 'glossy': 'Glos', 'transmission': 'Trans', 'subsurface': 'SSS', 'volume': 'Vol'}


def run(directory, device):
    scene, _, shader, _, key, _ = setup(device)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
    layer = bpy.context.view_layer
    fill = key.copy()
    fill.data = key.data.copy()
    fill.location.x *= -1
    fill.rotation_euler = (-fill.location).to_track_quat('-Z', 'Y').to_euler()
    fill.data.energy = 300
    scene.collection.objects.link(fill)
    for group, light in (('Key', key), ('Fill', fill)):
        layer.lightgroups.add(name=group)
        light.lightgroup = group
    layer.lightgroups.add(name='Empty')
    families = ('diffuse', 'glossy', 'transmission', 'subsurface', 'volume')
    for group in layer.lightgroups:
        for family in families:
            setattr(group, 'use_pass_' + family + '_all', True)

    for method in ('BURLEY', 'RANDOM_WALK', 'RANDOM_WALK_SKIN'):
        shader.falloff = method
        passes = render(directory, method)
        for group in ('Key', 'Fill'):
            for family in families:
                close(passes['lg_' + group + '_' + abbreviations[family]],
                      passes['lg_' + group + '_' + abbreviations[family] + '_Dir'] + passes['lg_' + group + '_' + abbreviations[family] + '_Ind'],
                      method + ' group lobe reconstruction ' + family)
            close(sum(passes['lg_' + group + '_' + abbreviations[family]] for family in families),
                  passes['Combined_' + group], method + ' group Combined reconstruction')
            close(passes['lg_' + group + '_Diff'], 0, 'SSS must not leak into group diffuse')
            assert passes['lg_' + group + '_SSS_Dir'].max() > 0.001
            assert passes['lg_' + group + '_SSS_Ind'].max() > 0.0001
        for component in ('Direct', 'Indirect'):
            close(sum(passes['lg_' + group + '_SSS_' + {'Direct': 'Dir', 'Indirect': 'Ind'}[component]]
                      for group in ('Key', 'Fill')),
                  contribution(passes, 'SSS', component), 'Grouped SSS equals global radiance')
        close(passes['lg_Empty_SSS'], 0, 'Empty group has a declared black subpass')
        close(passes['Combined_Key'] + passes['Combined_Fill'], passes['Combined'], 'All light groups')

    # Only direct SSS is enabled; no implicit lobe outputs should be registered.
    for group in layer.lightgroups:
        for family in families:
            setattr(group, 'use_pass_' + family + '_all', False)
        group.use_pass_subsurface_direct = True
    scene.cycles.max_bounces = 0
    direct = render(directory, 'sss_direct_only')
    assert 'lg_Key_SSS_Dir' in direct and 'lg_Key_SSS_Ind' not in direct
    assert 'lg_Key_SSS' not in direct and 'lg_Key_Diff' not in direct
    close(direct['SSS Indirect'], 0, 'Internal SSS steps are not GI bounces')
    set_sss_passes(False)
    grouped_only = render(directory, 'without_global_sss')
    assert 'SSS Direct' not in grouped_only
    close(grouped_only['lg_Key_SSS_Dir'], direct['lg_Key_SSS_Dir'],
          'Group SSS must not require global SSS passes')
    set_sss_passes(True)

    # Native LPE render overrides must feed the grouped subpasses as well.
    tree = bpy.data.node_groups.new('LPE with grouped SSS', 'LPENodeTree')
    layer.lpe_node_tree = tree
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = key
    override = tree.nodes.new('LPENodeLightOverride')
    override.power = 900
    override.color = (0.2, 0.4, 1)
    manager = tree.nodes.new('LPENodeSceneEdit')
    output = tree.nodes.new('LPENodeOutput')
    output.path_items[0].name = 'Edited'
    tree.links.new(source.outputs[0], override.inputs[0])
    tree.links.new(override.outputs[0], item_input(manager))
    tree.links.new(manager.outputs[0], item_input(output))
    edited = render(directory, 'lpe_grouped')
    layer.lpe_node_tree = None
    key.data.energy, key.data.color = override.power, override.color[:]
    key.data.exposure = 0
    key.data.use_temperature = False
    native = render(directory, 'native_grouped')
    for name in ('Combined', 'Combined_Key', 'Combined_Fill',
                 'lg_Key_SSS_Dir', 'lg_Fill_SSS_Dir'):
        close(edited[name], native[name], 'LPE override ' + name)
    close(edited['LPE_Edited'], edited['Combined_Key'], 'LPE and group agree')
    # A collection-only light inherits its group from the instancer, and World
    # contributes SSS using the same raw-radiance convention as physical lights.
    collection = bpy.data.collections.new('Instanced lights')
    for owner in list(key.users_collection):
        owner.objects.unlink(key)
    collection.objects.link(key)
    key.lightgroup = ''
    instance = bpy.data.objects.new('Light instance', None)
    instance.instance_type = 'COLLECTION'
    instance.instance_collection = collection
    instance.lightgroup = 'Key'
    scene.collection.objects.link(instance)
    layer.lightgroups.add(name='World').use_pass_subsurface_direct = True
    scene.world.lightgroup = 'World'
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0.2
    instanced = render(directory, 'world_and_instance')
    for group in ('Key', 'Fill', 'World'):
        assert instanced['lg_' + group + '_SSS_Dir'].max() > 0.001, group
    close(sum(instanced['lg_' + group + '_SSS_Dir'] for group in ('Key', 'Fill', 'World')),
          contribution(instanced, 'SSS', 'Direct'), 'Instance and World SSS equals global')
    print('PASS: grouped SSS, selective channels and LPE override', device, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CPU')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    with tempfile.TemporaryDirectory() as temporary:
        run(Path(temporary), args.device)
