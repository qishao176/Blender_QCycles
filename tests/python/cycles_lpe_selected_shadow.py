# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Selected Light -> Object Shadow -> receiver, with no native catcher flags."""
import argparse
from pathlib import Path
import sys
import tempfile
import bpy
import _cycles
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import setup, render, close
from cycles_lpe_passes import item_input


def check_disabled_sources(directory, scene, tree, source, caster_node, receiver, output, light, other):
    from cycles.lpe_query import write_route
    layer = bpy.context.view_layer
    layer.lightgroups.add(name='Other')
    other.lightgroup = 'Other'
    other_source = tree.nodes.new('LPENodeLight')
    item_input(other_source).default_value = other
    output.path_items.new('OtherDiffuse')
    tree.links.new(other_source.outputs['Diffuse'], item_input(output, 2))

    def neutral(name):
        passes = render(directory, name)
        close(passes['LPE_SelectedShadow'], 1.0, name + ' visibility')
        close(passes['LPE_ShadowMask'], 0.0, name + ' mask')
        assert passes['LPE_OtherDiffuse'].max() > 0.01
        close(passes['LPE_OtherDiffuse'], passes['Combined_Other'], name + ' independent light')
        return passes

    # Unused material slots and distant transparent surfaces must leave this shadow unchanged.
    bpy.ops.mesh.primitive_cube_add(size=1, location=(100, 100, 100))
    unused = bpy.context.object
    transparent = bpy.data.materials.new('Unused transparent material')
    transparent.use_nodes = True
    nodes = transparent.node_tree.nodes
    transparent.node_tree.links.new(nodes.new('ShaderNodeBsdfTransparent').outputs[0],
                                    nodes.get('Material Output').inputs['Surface'])
    caster = item_input(caster_node).default_value
    caster.data.materials.append(transparent)
    assert all(face.material_index == 0 for face in caster.data.polygons)
    unused_slot = render(directory, 'unused_transparent_slot')
    medium = nodes.new('ShaderNodeVolumeAbsorption')
    transparent.node_tree.links.new(medium.outputs[0], nodes['Material Output'].inputs['Volume'])
    unused_medium = render(directory, 'unused_volume_slot')
    close(unused_medium['LPE_SelectedShadow'], unused_slot['LPE_SelectedShadow'],
          'Unused volume slot preserves shadow')
    nodes.remove(medium)
    caster.data.materials.pop(index=1)
    original_slot = render(directory, 'without_unused_slot')
    close(unused_slot['Combined'], original_slot['Combined'], 'Unused slot preserves beauty')
    close(unused_slot['LPE_SelectedShadow'], original_slot['LPE_SelectedShadow'],
          'Unused transparent slot preserves shadow')

    unused.data.materials.append(transparent)

    unrelated = render(directory, 'unrelated_transparent_caster')
    for name in ('Combined', 'LPE_SelectedShadow', 'LPE_ShadowMask'):
        close(unrelated[name], original_slot[name], 'Unrelated transparent surface preserves ' + name)

    # Total Lighting must bind to visible lamps, World emission, and sampled mesh lights.
    # Unassigned emissive slots cannot illuminate the scene either.
    total = tree.nodes.new('LPENodeTotalLighting')
    tree.links.new(total.outputs['Total Light'], caster_node.inputs['Light Path'])
    light.hide_render = other.hide_render = True
    emission = bpy.data.materials.new('Sampled mesh emitter')
    emission.use_nodes = True
    emission_nodes = emission.node_tree.nodes
    emit = emission_nodes.new('ShaderNodeEmission')
    emit.inputs['Strength'].default_value = 20
    emission.node_tree.links.new(emit.outputs[0], emission_nodes['Material Output'].inputs['Surface'])
    caster.data.materials.append(emission)
    dark = render(directory, 'no_global_shadow_source')
    close(dark['Combined'], 0.0, 'Last lamp hidden and World dark')
    close(dark['LPE_SelectedShadow'], 1.0, 'No source gives neutral visibility')
    close(dark['LPE_ShadowMask'], 0.0, 'No source gives an empty shadow mask')

    light.hide_render = other.hide_render = False
    receiver_node = caster_node.outputs['Shadow'].links[0].to_node
    by_material = tree.nodes.new('LPENodeMaterial')
    item_input(by_material).default_value = emission
    tree.links.new(source.outputs['Total Light'], by_material.inputs['Light Path'])
    tree.links.new(by_material.outputs['Shadow'], receiver_node.inputs['Light Path'])
    neutral('unused_material_caster')
    tree.links.new(caster_node.outputs['Shadow'], by_material.inputs['Light Path'])
    tree.links.new(by_material.outputs['Total Light'], item_input(output))
    tree.links.new(by_material.outputs['Mask'], item_input(output, 1))
    neutral('unused_material_receiver')
    tree.nodes.remove(by_material)
    tree.links.new(caster_node.outputs['Shadow'], receiver_node.inputs['Light Path'])
    tree.links.new(receiver_node.outputs['Total Light'], item_input(output))
    tree.links.new(receiver_node.outputs['Mask'], item_input(output, 1))

    light.hide_render = other.hide_render = True
    caster.data.materials.pop(index=1)
    unused.hide_render = True
    bpy.ops.mesh.primitive_plane_add(size=2, location=light.location)
    emitter = bpy.context.object
    emitter.rotation_euler = light.rotation_euler
    emitter.data.materials.append(emission)
    mesh_only = render(directory, 'emissive_mesh_only')
    assert mesh_only['Combined'].max() > 0.01 and mesh_only['LPE_SelectedShadow'].min() < 0.9
    bpy.data.objects.remove(emitter, do_unlink=True)
    unused.hide_render = False
    light.hide_render = other.hide_render = False
    tree.links.new(source.outputs['Total Light'], caster_node.inputs['Light Path'])
    tree.nodes.remove(total)
    # The transparent shader may enable all-hits traversal globally even though the object
    # itself cannot intersect a shadow ray. The selected opaque caster still casts a shadow.
    unused.visible_shadow = False
    assert render(directory, 'non_shadow_visible_transparency')['LPE_SelectedShadow'].min() < 0.5
    unused.visible_shadow = True
    transparent.use_transparent_shadow = False
    assert render(directory, 'opaque_shadow_material')['LPE_SelectedShadow'].min() < 0.5
    transparent.use_transparent_shadow = True

    # Check binding against a restricted scene with unrelated lighting. Inactive rules
    # must remain neutral even in the presence of both a medium and a transparent shader.
    volume = scene.world.node_tree.nodes.new('ShaderNodeVolumeAbsorption')
    volume.inputs['Density'].default_value = 0.001
    scene.world.node_tree.links.new(volume.outputs[0], scene.world.node_tree.nodes['World Output'].inputs['Volume'])
    energy = light.data.energy
    light.data.energy = 0
    neutral('zero_power')
    light.data.energy = energy
    light.data.use_shadow = False
    neutral('disabled_light_shadows')
    light.data.use_shadow = True
    illumination = ('visible_diffuse', 'visible_glossy', 'visible_transmission', 'visible_volume_scatter')
    original_visibility = {key: getattr(light, key) for key in illumination}
    for key in illumination:
        setattr(light, key, False)
    neutral('camera_only_lamp')
    for key, value in original_visibility.items():
        setattr(light, key, value)
    world_source = tree.nodes.new('LPENodeWorld')
    tree.links.new(world_source.outputs['Total Light'], caster_node.inputs['Light Path'])
    world = scene.world
    bg = world.node_tree.nodes['Background'].inputs['Strength']
    old_power = bg.default_value
    bg.default_value = 1
    flags = world.cycles_visibility
    world_visibility = {key: getattr(flags, key) for key in ('diffuse', 'glossy', 'transmission', 'scatter')}
    for key in world_visibility:
        setattr(flags, key, False)
    neutral('camera_only_world')
    for key, value in world_visibility.items():
        setattr(flags, key, value)
    bg.default_value = old_power
    tree.nodes.remove(world_source)
    tree.links.new(source.outputs['Total Light'], caster_node.inputs['Light Path'])
    caster.visible_shadow = False
    neutral('disabled_caster_shadow_rays')
    caster.visible_shadow = True
    scene.world.node_tree.nodes.remove(volume)

    source.mute = True
    neutral('muted_light')
    source.mute = False
    item_input(source).default_value = None
    neutral('empty_source')
    selection = tree.nodes.new('LPENodeCollection')
    selected = bpy.data.collections.new('Selected lights')
    scene.collection.children.link(selected)
    selection.inputs[0].default_value = selected
    tree.links.new(selection.outputs['Lights'], item_input(source))
    neutral('empty_collection')
    selected.objects.link(light)
    original = next(collection for collection in light.users_collection if collection != selected)
    original.objects.unlink(light)
    selected_layer = layer.layer_collection.children[selected.name]
    selected_layer.exclude = True
    neutral('excluded_collection')
    selected_layer.exclude = False
    light.hide_render = True
    targets = []
    for i in range(64):
        target = tree.nodes.new('LPENodeObject')
        targets.append(target)
        item_input(target).default_value = receiver
        tree.links.new(caster_node.outputs['Shadow'], target.inputs['Light Path'])
        output.path_items.new('Hidden%d' % i)
        tree.links.new(target.outputs['Total Light'], item_input(output, len(output.path_items) - 1))
    assert tree.state_count > tree.state_limit
    budget = _cycles.lpe_state_budget(tree.as_pointer(), scene.as_pointer(), layer.as_pointer())
    assert budget['render'] == (2, 65, False) and not budget['exceeded'], budget
    route = {'path': [('LIGHT', other.name, '', 0, -1)], 'photon': False, 'total_light': True}
    original_nodes = set(tree.nodes)
    write_route(layer, route, False)
    added = set(tree.nodes) - original_nodes
    assert len(added) == 2
    query_output = next(node for node in added if node.bl_idname == 'LPENodeOutput')
    passes = neutral('hidden_light_state_budget')
    close(passes['LPE_' + query_output.path_items[0].name], passes['Combined_Other'], 'Query writeback')
    for node in added:
        tree.nodes.remove(node)
    light.hide_render = False
    bpy.data.objects.remove(unused, do_unlink=True)
    receiver.visible_camera = False
    hidden = render(directory, 'hidden_receiver_state_budget')
    close(hidden['LPE_SelectedShadow'], 1.0, 'Invisible receiver uses no shadow states')
    receiver.visible_camera = True
    try:
        bpy.ops.render.render()
    except RuntimeError as error:
        assert '64 LPE state budget' in str(error), str(error)
    else:
        raise AssertionError('Bound shadow rules must respect the 64-state limit')
    tree.use_extended_states = True
    extended = render(directory, 'extended_shadow_rules')
    close(extended['LPE_Hidden63'], extended['LPE_SelectedShadow'], 'High-word reference ray')
    tree.use_extended_states = False
    for target in targets:
        tree.nodes.remove(target)
    while len(output.path_items) > 2:
        output.path_items.remove(output.path_items[-1])
    original.objects.link(light)
    bpy.data.collections.remove(selected)
    tree.nodes.remove(selection)
    item_input(source).default_value = light
    tree.nodes.remove(other_source)


def run(directory, device):
    scene, material, shader, shader_output, light, receiver = setup(device)
    material.node_tree.nodes.remove(shader)
    diffuse = material.node_tree.nodes.new('ShaderNodeBsdfDiffuse')
    material.node_tree.links.new(diffuse.outputs[0], shader_output.inputs['Surface'])
    caster = next(o for o in scene.objects if o.type == 'MESH' and o != receiver)
    caster.visible_camera = False
    receiver.visible_camera = True
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
    scene.cycles.max_bounces = 1
    scene.cycles.diffuse_bounces = 0
    light.data.type = 'POINT'
    light.data.shadow_soft_size = 0
    layer = bpy.context.view_layer
    layer.lightgroups.add(name='Selected')
    light.lightgroup = 'Selected'
    other = light.copy()
    other.data = light.data.copy()
    other.lightgroup = ''
    other.location.x *= -1
    scene.collection.objects.link(other)
    baseline = render(directory, 'native_lighting_baseline')

    tree = bpy.data.node_groups.new('Attributed Shadow', 'LPENodeTree')
    layer.lpe_node_tree = tree
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = light
    a = tree.nodes.new('LPENodeObject')
    b = tree.nodes.new('LPENodeObject')
    item_input(a).default_value = caster
    item_input(b).default_value = receiver
    tree.links.new(source.outputs['Total Light'], a.inputs['Light Path'])
    tree.links.new(a.outputs['Shadow'], b.inputs['Light Path'])
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.new('SelectedShadow')
    tree.links.new(b.outputs['Total Light'], item_input(output))
    output.path_items.new('ShadowMask')
    tree.links.new(b.outputs['Mask'], item_input(output, 1))
    assert tree.state_count == 1 and not tree.state_error, tree.state_error
    assert not any(o.is_shadow_catcher for o in scene.objects if o.type == 'MESH')
    actual = render(directory, 'selected_shadow')
    close(actual['Combined'], baseline['Combined'], 'Shadow estimation does not change scene lighting')
    factor = actual['LPE_SelectedShadow']
    mask = actual['LPE_ShadowMask']
    assert mask.ndim == 2
    close(mask, 1 - np.clip(factor.mean(axis=2), 0, 1), 'Scalar shadow strength')
    assert factor.min() < 0.5 and factor.max() > 0.99
    caster.visible_shadow = False
    unoccluded = render(directory, 'without_caster_shadow')
    expected = np.divide(actual['Combined_Selected'], unoccluded['Combined_Selected'],
                         out=np.ones_like(factor), where=unoccluded['Combined_Selected'] > 0)
    close(factor, expected, 'Selected-light direct visibility ratio')
    close(unoccluded['LPE_SelectedShadow'], np.ones_like(factor), 'Disabled caster is neutral')

    caster.visible_shadow = True
    light.data.shadow_color = (1.0, 0.25, 0.0)
    tinted = render(directory, 'colored_shadow_lpe')
    layer.lpe_node_tree = None
    native_tint = render(directory, 'colored_shadow_native')
    assert np.max(native_tint['Combined'] - baseline['Combined']) > 0.01
    close(tinted['Combined'], native_tint['Combined'], 'Colored shadows preserve beauty')
    close(tinted['Combined_Selected'], native_tint['Combined_Selected'], 'Colored shadows preserve light groups')
    expected_tint = np.divide(native_tint['Combined_Selected'], unoccluded['Combined_Selected'],
                              out=np.ones_like(factor), where=unoccluded['Combined_Selected'] > 0)
    close(tinted['LPE_SelectedShadow'], expected_tint, 'Colored shadow visibility ratio')
    layer.lpe_node_tree = tree
    light.data.shadow_color = (0.0, 0.0, 0.0)
    source.path_items.new('Fill')
    item_input(source, 1).default_value = other
    other.data.use_shadow = False
    mixed = render(directory, 'shadow_casting_and_unshadowed_light')
    caster.visible_shadow = False
    mixed_reference = render(directory, 'both_lights_without_caster')
    # Both lights contribute to the denominator, including the one that never casts shadows.
    expected_mixed = np.divide(mixed['Combined'], mixed_reference['Combined'],
                               out=np.ones_like(factor), where=mixed_reference['Combined'] > 0)
    close(mixed['LPE_SelectedShadow'], expected_mixed, 'Mixed light selection visibility')
    caster.visible_shadow = True
    other.data.use_shadow = True
    source.path_items.remove(source.path_items[1])
    check_disabled_sources(directory, scene, tree, source, a, receiver, output, light, other)
    blocker = caster.copy()
    blocker.scale *= 1.5
    scene.collection.objects.link(blocker)
    overlapping = render(directory, 'other_blocker')
    close(overlapping['LPE_SelectedShadow'], np.ones_like(factor),
          'Removing A cannot remove a larger independent blocker')
    blocker.hide_render = True
    other.hide_render = True
    solo = render(directory, 'single_light_shadow')
    layer.lpe_node_tree = None
    receiver.is_shadow_catcher = True
    layer.cycles.use_pass_shadow_catcher = True
    native = render(directory, 'native_direct_reference')
    np.testing.assert_allclose(solo['LPE_SelectedShadow'], native['Shadow Catcher'], atol=3e-4, rtol=3e-4,
                               err_msg='Direct opaque case matches native shadow catcher')
    receiver.is_shadow_catcher = False
    layer.lpe_node_tree = tree
    light.data.type = 'AREA'
    light.data.size = 5
    light.location = (0, 0, 3)
    light.rotation_euler = (0, 0, 0)
    scene.cycles.samples = 1024
    soft = render(directory, 'area_shadow')['LPE_SelectedShadow']
    # Native references differ only in the shadow visibility of the selected caster.
    # The second, independently colored shadow must remain in the denominator both
    # inside the umbra and where the two penumbras overlap.
    scene.cycles.samples = 4096
    light.data.shadow_color = (0.3, 0.7, 1.0)
    blocker.hide_render = False
    for label, shift, mis in [('covered', 0.0, True), ('partial', 1.2, True),
                              ('partial_nee', 1.2, False)]:
        light.data.cycles.use_multiple_importance_sampling = mis
        blocker.location.x = caster.location.x + shift
        layer.lpe_node_tree = tree
        with_rule = render(directory, 'tinted_' + label)
        layer.lpe_node_tree = None
        with_caster = render(directory, 'tinted_' + label + '_native')
        caster.visible_shadow = False
        without_caster = render(directory, 'tinted_' + label + '_reference')
        caster.visible_shadow = True
        close(with_rule['Combined'], with_caster['Combined'], label + ' colored beauty')
        numerator = with_caster['Combined_Selected']
        denominator = without_caster['Combined_Selected']
        ratio = np.divide(numerator, denominator, out=np.ones_like(numerator), where=denominator > 0)
        if shift == 0:
            close(with_rule['LPE_SelectedShadow'], 1.0, 'Independent caster covers the selected caster')
        else:
            assert np.any((ratio[:, :, 0] > 0.35) & (ratio[:, :, 0] < 0.85))
        rmse = np.sqrt(np.mean((with_rule['LPE_SelectedShadow'] - ratio) ** 2))
        # With light MIS disabled the native and LPE references use identical NEE samples.
        assert rmse < (0.005 if mis else 0.0001), (label + ' area-light visibility including independent tint', rmse)
        print(label + ' tinted area-light/reference RMSE:', float(rmse), flush=True)
    blocker.hide_render = True
    light.data.shadow_color = (0.0, 0.0, 0.0)
    light.data.cycles.use_multiple_importance_sampling = True
    scene.cycles.samples = 1024
    layer.lpe_node_tree = None
    receiver.is_shadow_catcher = True
    native_soft = render(directory, 'native_area_reference')['Shadow Catcher']
    assert np.any((soft > 0.05) & (soft < 0.95)), 'An area light must produce a penumbra'
    # Independent NEE-only and split-path estimates have different Monte Carlo
    # noise. Compare their convergence, rather than demanding identical samples.
    rmse = np.sqrt(np.mean((soft - native_soft) ** 2))
    assert rmse < 0.005, ('Area shadow/reference RMSE', rmse)
    print('Area shadow/reference RMSE:', float(rmse), flush=True)
    print('Selected caster shadow regression passed:', device, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CPU')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory), args.device)
