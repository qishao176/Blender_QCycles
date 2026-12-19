# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0

"""Compare the camera-side LPE segment passes in a single scene-linear float render."""

import argparse
import json
from pathlib import Path
import sys
import time
import traceback
from types import SimpleNamespace

import bpy
import numpy as np
import OpenImageIO as oiio
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_lpe_state_limits import connect
from cycles_photon_motion_volume import setup as photon_setup
from cycles_sss_passes import material, read_passes, render, setup as sss_setup


def select(tree, obj, event, upstream=None, match='EXACT'):
    node = tree.nodes.new('LPENodeLight' if obj.type == 'LIGHT' else 'LPENodeObject')
    item_input(node).default_value = obj
    node.route_match = match
    if upstream:
        tree.links.new(upstream, node.inputs['Light Path'])
    return node.outputs[event]


def segment(tree, upstream, event='ANY', repeat='ZERO_OR_MORE'):
    node = tree.nodes.new('LPENodeEvent')
    node.mode = 'PATH_SEGMENT'
    node.segment_event = event
    node.segment_repetition = repeat
    tree.links.new(upstream, node.inputs['Light Path'])
    return node.outputs[0]


def whole_event(tree, upstream, event, count=1, *, presence=False):
    node = tree.nodes.new('LPENodeEvent')
    node.mode = 'PATH_COUNT'
    node.count_mode = 'AT_LEAST_ONCE' if presence else 'EXACT'
    node.event = event
    node.count = count
    tree.links.new(upstream, node.inputs['Light Path'])
    return node.outputs[0]


def set_device(scene, device):
    scene.cycles.device = 'CPU' if device == 'CPU' else 'GPU'
    if device != 'CPU':
        prefs = bpy.context.preferences.addons['cycles'].preferences
        prefs.compute_device_type = device
        prefs.get_device_list(device)
        assert any(d.type == device for d in prefs.devices), device
        for entry in prefs.devices:
            entry.use = entry.type == device


def fixture(device):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.filepaths.file_preview_type = 'NONE'
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.render.resolution_x = 32
    scene.render.resolution_y = 24
    scene.render.resolution_percentage = 100
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    scene.cycles.samples = 96
    scene.cycles.seed = 17
    scene.cycles.use_denoising = scene.cycles.use_adaptive_sampling = False
    scene.cycles.max_bounces = 4
    scene.cycles.diffuse_bounces = scene.cycles.glossy_bounces = 6
    scene.cycles.blur_glossy = 0
    set_device(scene, device)
    scene.world = bpy.data.worlds.new('Black')
    scene.world.color = (0, 0, 0)

    bpy.ops.object.camera_add(location=(0, 0, 1))
    scene.camera = bpy.context.object
    scene.camera.rotation_euler = (0, 0, 0)
    scene.camera.data.type = 'ORTHO'
    scene.camera.data.ortho_scale = 3
    planes = []
    for name, height, tilt in [('C Receiver', 0, 0), ('B Bounce Card', 2, np.pi)]:
        bpy.ops.mesh.primitive_plane_add(size=40, location=(0, 0, height), rotation=(tilt, 0, 0))
        obj = bpy.context.object
        obj.name = name
        mat, _, _ = material(name, 'ShaderNodeBsdfDiffuse', (.72, .64, .57))
        obj.data.materials.append(mat)
        planes.append(obj)
    receiver, card = planes
    bpy.ops.object.light_add(type='POINT', location=(0, 0, 1.4))
    lamp = bpy.context.object
    lamp.name = 'A Light'
    lamp.data.energy = 180
    lamp.data.shadow_soft_size = 0
    linked = bpy.data.collections.new('Light reaches only B')
    linked.objects.link(card)
    lamp.light_linking.receiver_collection = linked

    tree = bpy.data.node_groups.new('Camera-side scattering', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    a = select(tree, lamp, 'Total Light')
    b = select(tree, card, 'Diffuse', a)
    c = select(tree, receiver, 'Diffuse', b)
    connect(tree, output, 'ABC_Exact', c)
    # The same whole-path count must work before B and after C.
    for name, upstream in [('WholeCountAfterC', c), ('WholeCountBeforeB', a)]:
        event = tree.nodes.new('LPENodeEvent')
        event.event = 'DIFFUSE'
        event.count = 2
        tree.links.new(upstream, event.inputs[0])
        path = event.outputs[0]
        if upstream == a:
            path = select(tree, receiver, 'Diffuse', select(tree, card, 'Diffuse', path))
        connect(tree, output, name, path)
    return scene, tree, output, c, card, receiver


def passes_rgb(passes, name):
    return passes['LPE_' + name]


def assert_close(actual, expected):
    np.testing.assert_allclose(actual, expected, atol=3e-6, rtol=5e-5)


def check_partition(passes, extra=True):
    exact, zero_plus, one_plus = (passes_rgb(passes, name) for name in
                                  ('ABC_Exact', 'ABC_ZeroPlus', 'ABC_OnePlus'))
    assert exact.max() > 0
    assert bool(one_plus.max() > 0) == extra, float(one_plus.max())
    assert_close(zero_plus, exact + one_plus)
    return dict(exact_peak=float(exact.max()), extra_peak=float(one_plus.max()),
                max_abs_error=float(np.max(np.abs(zero_plus - (exact + one_plus)))))


def add_segment_outputs(tree, output, route):
    paths = [segment(tree, route), segment(tree, route, repeat='ONE_OR_MORE')]
    for name, path in zip(('ABC_ZeroPlus', 'ABC_OnePlus'), paths):
        connect(tree, output, name, path)
    return paths


def check_flat(directory, device, baseline):
    scene, tree, output, route, card, receiver = fixture(device)
    if baseline:
        legacy = read_passes(baseline / 'legacy.exr')
        bpy.ops.wm.open_mainfile(filepath=str(baseline / 'legacy.blend'))
        layer = bpy.context.view_layer
        assert all(node.mode == 'PATH_COUNT' and node.count == 2 and node.event == 'DIFFUSE'
                   for node in layer.lpe_node_tree.nodes if node.bl_idname == 'LPENodeEvent')
        reopened = render(directory, 'legacy_reopened')
        for key, value in legacy.items():
            np.testing.assert_array_equal(reopened[key], value, err_msg=key)
        scene, tree, output, route, card, receiver = fixture(device)

    zero_plus, _ = add_segment_outputs(tree, output, route)
    diffuse = segment(tree, route, 'DIFFUSE', 'ONE_OR_MORE')
    connect(tree, output, 'DiffuseExtra', diffuse)
    diffuse_zero = segment(tree, route, 'DIFFUSE')
    connect(tree, output, 'DiffuseZeroPlus', diffuse_zero)
    glossy = select(tree, card, 'Glossy', route)
    connect(tree, output, 'MixedReference', select(tree, receiver, 'Diffuse', glossy))
    card_node = route.node.inputs['Light Path'].links[0].from_node
    source = card_node.inputs['Light Path'].links[0].from_socket
    wrong_order = select(tree, card, 'Diffuse', select(tree, receiver, 'Diffuse', source))
    connect(tree, output, 'WrongOrder', segment(tree, wrong_order))

    # Repeat the same match via separate nodes, and overlap it with the zero-extra path.
    for mode, name in [('UNION', 'Union'), ('ADD', 'Add')]:
        merge = tree.nodes.new('LPENodeMerge')
        merge.mode = mode
        for path in (route, zero_plus, segment(tree, route)):
            tree.links.new(path, merge.inputs[0])
        connect(tree, output, name, merge.outputs[0])
    assert not tree.state_error, tree.state_error
    state_count = tree.state_count
    scene.cycles.max_bounces = 2
    zero = render(directory, 'no_extra')
    report = {'no_extra': check_partition(zero, extra=False)}
    scene.cycles.max_bounces = 4
    pure = render(directory, 'pure_diffuse')
    report['pure_diffuse'] = check_partition(pure)
    if baseline:
        for name in ('Combined', 'LPE_ABC_Exact'):
            np.testing.assert_array_equal(pure[name], legacy[name], err_msg=name)
        report['legacy_bitwise_equal'] = True
    assert_close(passes_rgb(pure, 'DiffuseExtra'), passes_rgb(pure, 'ABC_OnePlus'))
    assert_close(passes_rgb(pure, 'ABC_Exact'), passes_rgb(pure, 'WholeCountBeforeB'))
    assert_close(passes_rgb(pure, 'ABC_Exact'), passes_rgb(pure, 'WholeCountAfterC'))

    # On the additional B bounce, a glossy component reaches the same selected ABC route.
    mat = card.active_material.node_tree
    surface = next(node.inputs['Surface'] for node in mat.nodes if node.type == 'OUTPUT_MATERIAL')
    diffuse_shader = surface.links[0].from_socket
    glossy_shader = mat.nodes.new('ShaderNodeBsdfAnisotropic')
    glossy_shader.inputs['Color'].default_value = (.85, .47, .21, 1)
    glossy_shader.inputs['Roughness'].default_value = .08
    mix = mat.nodes.new('ShaderNodeMixShader')
    mix.inputs[0].default_value = .4
    mat.links.new(diffuse_shader, mix.inputs[1])
    mat.links.new(glossy_shader.outputs[0], mix.inputs[2])
    mat.links.new(mix.outputs[0], surface)

    mixed = render(directory, 'mixed')
    report['mixed'] = check_partition(mixed)
    def get(name):
        return passes_rgb(mixed, name)

    assert get('DiffuseExtra').max() > 0 and get('MixedReference').max() > 0
    assert_close(get('DiffuseExtra') + get('MixedReference'), get('ABC_OnePlus'))
    assert_close(get('DiffuseZeroPlus'), get('DiffuseExtra') + get('ABC_Exact'))
    assert_close(get('Union'), get('ABC_ZeroPlus'))
    assert_close(get('Add'), get('ABC_Exact') + 2 * get('ABC_ZeroPlus'))
    assert_close(get('WholeCountBeforeB'), get('WholeCountAfterC'))
    assert not np.any(get('WrongOrder'))

    # State count comes from matcher topology and cannot grow with the bounce limit.
    scene.cycles.max_bounces = 20
    assert tree.state_count == state_count
    report['matcher_states'] = state_count
    scene.cycles.max_bounces = 4
    bpy.ops.wm.save_as_mainfile(filepath=str(directory / 'path_segment.blend'))
    for name in ('ABC_Exact', 'ABC_ZeroPlus', 'ABC_OnePlus'):
        rgb = get(name)
        filepath = str(directory / (name + '.exr'))
        out = oiio.ImageOutput.create(filepath)
        spec = oiio.ImageSpec(rgb.shape[1], rgb.shape[0], 3, oiio.FLOAT)
        spec.attribute('oiio:ColorSpace', 'Linear')
        assert out.open(filepath, spec)
        assert out.write_image(np.ascontiguousarray(rgb))
        out.close()

    # A typed segment needs lobe weighting for its positive repetitions. Its zero
    # branch must still preserve a wildcard ABC pass's original estimator.
    output.path_items.clear()
    b = select(tree, card, 'Total Light', source)
    c = select(tree, receiver, 'Total Light', b)
    connect(tree, output, 'ABC_Exact', c)
    connect(tree, output, 'ABC_ZeroPlus', segment(tree, c, 'DIFFUSE'))
    connect(tree, output, 'ABC_OnePlus', segment(tree, c, 'DIFFUSE', 'ONE_OR_MORE'))
    report['unweighted_base'] = check_partition(render(directory, 'unweighted_base'))

    # An IOR-one pane adds a transmission event before the camera in every ABC path.
    output.path_items.clear()
    connect(tree, output, 'ABC_OnePlus', segment(tree, route, repeat='ONE_OR_MORE'))
    connect(tree, output, 'DiffuseExtra', segment(tree, route, 'DIFFUSE', 'ONE_OR_MORE'))
    connect(tree, output, 'TransmissionExtra', segment(tree, route, 'TRANSMISSION', 'ONE_OR_MORE'))
    mat, bsdf, _ = material('Refraction pane', 'ShaderNodeBsdfRefraction', (1, 1, 1))
    bsdf.inputs['IOR'].default_value = 1
    bsdf.inputs['Roughness'].default_value = 0
    bpy.ops.mesh.primitive_plane_add(size=40, location=(0, 0, .5))
    pane = bpy.context.object
    pane.visible_diffuse = pane.visible_glossy = pane.visible_shadow = False
    pane.data.materials.append(mat)
    scene.cycles.max_bounces = 2
    refracted = render(directory, 'refracted')
    transmission = passes_rgb(refracted, 'TransmissionExtra')
    assert transmission.max() > 0
    assert_close(transmission, passes_rgb(refracted, 'ABC_OnePlus'))
    assert not np.any(passes_rgb(refracted, 'DiffuseExtra'))
    report['transmission_extra_peak'] = float(transmission.max())
    return report


def check_event_presence(directory, device):
    scene, mat, sss, surface, lamp, ground = sss_setup(device)
    bpy.context.preferences.filepaths.file_preview_type = 'NONE'
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
    scene.render.film_transparent = False
    scene.cycles.blur_glossy = 0
    sphere = next(obj for obj in scene.objects if obj.type == 'MESH' and obj != ground)
    sphere.location = (2, 4, 0)
    bpy.data.objects.remove(ground, do_unlink=True)
    lamp.location = (2, 2.9, 2.5)
    lamp.rotation_euler = (sphere.location - lamp.location).to_track_quat('-Z', 'Y').to_euler()

    # Let the same geometry route carry both diffuse and subsurface contributions.
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    diffuse = nodes.new('ShaderNodeBsdfDiffuse')
    diffuse.inputs['Color'].default_value = (0.4, 0.6, 0.3, 1)
    mix = nodes.new('ShaderNodeMixShader')
    mix.inputs[0].default_value = 0.5
    links.new(diffuse.outputs[0], mix.inputs[1])
    links.new(sss.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], surface.inputs['Surface'])

    # From the camera, the two planes turn the ray from +Y to +X and then back to +Y.
    scene.camera.location = (0, 0, 0)
    scene.camera.rotation_euler = Vector((0, 1, 0)).to_track_quat('-Z', 'Y').to_euler()
    scene.camera.data.ortho_scale = 0.9
    mirror_mat, mirror_bsdf, _ = material('Mirror', 'ShaderNodeBsdfAnisotropic', (1, 1, 1))
    mirror_bsdf.inputs['Roughness'].default_value = 0
    mirror_rotation = Vector((1, -1, 0)).to_track_quat('Z', 'Y').to_euler()
    mirrors = []
    for name, x in (('Mirror A', 2), ('Mirror B', 0)):
        bpy.ops.mesh.primitive_plane_add(size=1.8, location=(x, 2, 0), rotation=mirror_rotation)
        mirror = bpy.context.object
        mirror.name = name
        mirror.data.materials.append(mirror_mat)
        mirrors.append(mirror)
    mirror_a, mirror_b = mirrors

    tree = bpy.data.node_groups.new('Whole Path Presence', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    lamp_path = select(tree, lamp, 'Total Light')
    bounce = select(tree, sphere, 'Total Light', lamp_path)
    first_mirror = select(tree, mirror_a, 'Glossy', bounce)
    route = select(tree, mirror_b, 'Glossy', first_mirror)
    connect(tree, output, 'MirrorRoute', route)

    # The SSS event is on the light side of both mirrors, even when the filter
    # is connected between them. Two glossy events must also satisfy presence.
    sss_between = whole_event(tree, first_mirror, 'SSS', count=0, presence=True)
    connect(tree, output, 'SSSPresence', select(tree, mirror_b, 'Glossy', sss_between))
    for name, kind, count, presence in (
        ('SSSZero', 'SSS', 0, False),
        ('SSSOnce', 'SSS', 1, False),
        ('GlossyPresence', 'GLOSSY', 0, True),
        ('GlossyOnce', 'GLOSSY', 1, False),
        ('GlossyTwice', 'GLOSSY', 2, False),
        ('TransmissionPresence', 'TRANSMISSION', 1, True),
    ):
        connect(tree, output, name, whole_event(tree, route, kind, count, presence=presence))

    bpy.ops.wm.save_as_mainfile(filepath=str(directory / 'event_presence.blend'))
    bpy.ops.wm.open_mainfile(filepath=str(directory / 'event_presence.blend'))
    passes = render(directory, 'event_presence')
    base, sss_only, sss_zero, sss_once, glossy, glossy_once, glossy_twice, transmission = (
        passes_rgb(passes, name) for name in ('MirrorRoute', 'SSSPresence', 'SSSZero', 'SSSOnce',
                                             'GlossyPresence', 'GlossyOnce', 'GlossyTwice',
                                             'TransmissionPresence'))
    assert sss_only.max() > 0 and sss_zero.max() > 0
    assert_close(glossy_once, 0)
    assert_close(transmission, 0)
    assert_close(sss_only, sss_once)
    assert_close(base, sss_only + sss_zero)
    assert_close(glossy, glossy_twice)
    assert_close(base, glossy)
    return dict(sss_peak=float(sss_only.max()), without_sss_peak=float(sss_zero.max()),
                repeated_glossy_peak=float(glossy.max()))


def check_deep(directory):
    bpy.ops.wm.open_mainfile(filepath=str(directory / 'path_segment.blend'))
    scene = bpy.context.scene
    tree = bpy.context.view_layer.lpe_node_tree
    output = next(node for node in tree.nodes if node.bl_idname == 'LPENodeOutput')
    exact_route = item_input(output, 0).links[0].from_socket
    connect(tree, output, 'ABC_DiffusePresence', whole_event(tree, exact_route, 'DIFFUSE', presence=True))
    scene.cycles.deep_simple_mode = False
    scene.render.use_compositing = True
    compositor = bpy.data.node_groups.new('Deep segment comparison', 'CompositorNodeTree')
    scene.compositing_node_group = compositor
    layers = compositor.nodes.new('CompositorNodeRLayers')
    bpy.context.view_layer.update_render_passes()
    nodes = {}
    for name in ('ABC_Exact', 'ABC_ZeroPlus', 'ABC_OnePlus', 'ABC_DiffusePresence'):
        node = compositor.nodes.new('CompositorNodeOutputFile')
        node.format.media_type = 'DEEP_EXR'
        node.format.color_mode = 'RGBA'
        node.format.color_depth = '32'
        node.deep_output_mode = 'CONTRIBUTION'
        node.directory = str(directory / ('deep_' + name))
        item = node.file_output_items.new('RGBA', name)
        compositor.links.new(layers.outputs['LPE_' + name], node.inputs[item.name])
        nodes[name] = node
    passes = render(directory, 'deep_flat')
    assert_close(passes_rgb(passes, 'ABC_DiffusePresence'), passes_rgb(passes, 'ABC_Exact'))
    results = {'flat_partition': check_partition(passes)}
    for name, node in nodes.items():
        path, = Path(node.directory).rglob('*.exr')
        image = oiio.ImageInput.open(str(path))
        spec = image.spec()
        assert spec.deep
        channels = [spec.channelindex(channel) for channel in 'RGBA']
        assert min(channels) >= 0, spec.channelnames
        data = image.read_native_deep_image()
        image.close()
        flat = np.zeros((spec.width * spec.height, 3))
        for pixel in range(len(flat)):
            transmittance = 1.
            for sample in range(data.samples(pixel)):
                rgb = [data.deep_value(pixel, ch, sample) for ch in channels[:3]]
                flat[pixel] += transmittance * np.asarray(rgb)
                transmittance *= 1. - data.deep_value(pixel, channels[3], sample)
        reference = passes_rgb(passes, name)
        flat = flat.reshape(reference.shape)
        assert reference.max() > 0
        np.testing.assert_allclose(flat, reference, atol=3e-4, rtol=3e-5)
        results[name] = float(np.max(np.abs(flat - reference)))
    return results


def check_photon(directory, device):
    import _cycles

    scene, mirror, receiver, lamp, tree, _, _ = photon_setup(
        SimpleNamespace(device=device, samples=16, photons=32768))
    tree.nodes.clear()
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    a = select(tree, lamp, 'Photon')
    b = select(tree, mirror, 'Caustics', a, match='CASTER')

    # Move the receiver away and isolate scattering in a bounded homogeneous volume.
    receiver.hide_render = True
    scene.camera.location = (0, -5, 2)
    scene.camera.rotation_euler = (np.pi / 2, 0, 0)
    scene.camera.data.ortho_scale = 3.5
    scene.cycles.volume_bounces = 6
    scene.cycles.photon_caustics_radius = .3
    bpy.ops.mesh.primitive_cube_add(size=3, location=(0, 0, 2))
    medium = bpy.context.object
    mat = bpy.data.materials.new('Photon receiver volume')
    mat.use_nodes = True
    mat.node_tree.nodes.clear()
    volume = mat.node_tree.nodes.new('ShaderNodeVolumeScatter')
    volume.inputs['Density'].default_value = .6
    surface = mat.node_tree.nodes.new('ShaderNodeOutputMaterial')
    mat.node_tree.links.new(volume.outputs[0], surface.inputs['Volume'])
    medium.data.materials.append(mat)

    route = select(tree, medium, 'Volume', b)
    connect(tree, output, 'ABC_Exact', route)
    add_segment_outputs(tree, output, route)
    presence = whole_event(tree, route, 'VOLUME', presence=True)
    presence = whole_event(tree, presence, 'CAUSTICS', count=0, presence=True)
    connect(tree, output, 'VolumeCausticPresence', presence)
    for repeat, name in [('ZERO_OR_MORE', 'VolumeZeroPlus'), ('ONE_OR_MORE', 'VolumeExtra')]:
        connect(tree, output, name, segment(tree, route, 'VOLUME', repeat))
    report = {}
    for order in ('SIMULTANEOUS', 'BEFORE', 'AFTER'):
        separate = order != 'SIMULTANEOUS'
        scene.cycles.photon_caustics_separate_sampling = separate
        scene.cycles.photon_cache_order = order
        layer = bpy.context.view_layer
        budget = _cycles.lpe_state_budget(tree.as_pointer(), scene.as_pointer(), layer.as_pointer())
        assert budget['independent_photon'] == separate, budget
        assert not budget['exceeded'], budget
        passes = render(directory, 'photon_' + order.lower())
        report[order] = check_partition(passes)
        assert_close(passes_rgb(passes, 'VolumeCausticPresence'), passes_rgb(passes, 'ABC_Exact'))
        report[order]['independent_photon'] = budget['independent_photon']
        volume_extra = passes_rgb(passes, 'VolumeExtra')
        any_extra = passes_rgb(passes, 'ABC_OnePlus')
        assert volume_extra.max() > 0
        assert_close(passes_rgb(passes, 'VolumeZeroPlus'),
                     passes_rgb(passes, 'ABC_Exact') + volume_extra)
        # The camera can also reach the volume via the mirror. Those paths
        # contribute to Any Scattering and cannot enter a volume-only segment.
        assert np.all(volume_extra <= any_extra + 3e-6)
        assert float((any_extra - volume_extra).max()) > 1e-5
        report[order]['volume_extra_peak'] = float(volume_extra.max())
    return report


def check_ipr(directory, device):
    import _cycles
    from cycles import viewport

    # A camera-visible world and a diffuse cube distinguish the exact and
    # extended paths even in the viewport's progressive camera framing.
    bpy.ops.wm.read_factory_settings()
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    set_device(scene, device)
    cube = bpy.data.objects['Cube']
    matte, _, _ = material('Viewport Matte', 'ShaderNodeBsdfDiffuse', (.8, .6, .4))
    cube.data.materials.clear()
    cube.data.materials.append(matte)
    tree = bpy.data.node_groups.new('Viewport Path Segment', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    source = tree.nodes.new('LPENodeWorld')
    source.route_match = 'EXACT'
    route = source.outputs['Total Light']
    connect(tree, output, 'WorldExact', route)
    output.output_mode = 'ALWAYS'
    connect(tree, output, 'WorldZeroPlus', segment(tree, route))
    connect(tree, output, 'GlossyZeroPlus', segment(tree, route, 'GLOSSY'))
    connect(tree, output, 'GlossyOnePlus', segment(tree, route, 'GLOSSY', 'ONE_OR_MORE'))
    count = whole_event(tree, route, 'DIFFUSE', count=0)
    connect(tree, output, 'WholeEventMode', count)
    temporary = tree.nodes.new('LPENodeOutput')
    temporary.path_items.clear()
    connect(tree, temporary, 'WorldOnePlus', segment(tree, route, repeat='ONE_OR_MORE'))
    scene.cycles.preview_samples = 8
    scene.cycles.use_preview_denoising = scene.cycles.use_preview_adaptive_sampling = False
    scene.render.preview_pixel_size = '8'
    ctx = bpy.context
    view = next(area for area in ctx.screen.areas if area.type == 'VIEW_3D')
    space = view.spaces.active
    space.use_local_camera = True
    space.camera = scene.camera
    space.region_3d.view_perspective = 'CAMERA'
    region = next(region for region in view.regions if region.type == 'WINDOW')
    result = {}

    class SegmentIPR(bpy.types.RenderEngine):
        bl_idname = 'CYCLES_LPE_SEGMENT_TEST'
        bl_label = 'Headless LPE path segment'

        def render(self, _):
            owner = None
            try:
                owner = _cycles.create(self.as_pointer(), ctx.preferences.as_pointer(),
                                       bpy.data.as_pointer(), view.id_data.as_pointer(),
                                       region.as_pointer(), space.as_pointer(),
                                       space.region_3d.as_pointer(), False)
                _cycles.reset(owner, bpy.data.as_pointer(), graph.as_pointer())
                display = _cycles.viewport_debug_display(owner)

                def complete(minimum_resets, updates=0):
                    graph.update()
                    _cycles.sync(owner, graph.as_pointer())
                    deadline = time.monotonic() + (30 if device == 'CPU' else 180)
                    while time.monotonic() < deadline:
                        state = _cycles.viewport_debug_state(owner)
                        state.update(_cycles.viewport_debug_display(owner, display))
                        assert not state['error'], state
                        if (state['resets'] >= minimum_resets and state['progress'] == 1
                                and state['updates'] > updates):
                            return state
                        if state['resets'] < minimum_resets or state['resample_pending']:
                            _cycles.sync(owner, graph.as_pointer())
                        time.sleep(.02)
                    raise AssertionError(state)

                def show(name, before, resample=False):
                    with ctx.temp_override(area=view, region=region):
                        selected = 'LPE_' + name
                        settings = space.shading.cycles
                        if viewport.catalog(ctx).get(selected):
                            settings.lpe_overlay = selected
                        else:
                            settings.display_pass = selected
                    state = complete(before['resets'] + resample, before['updates'])
                    assert state['selected'] == selected, state
                    assert (state['resets'] > before['resets']) == resample, (before, state)
                    pixels = _cycles.viewport_debug_display(owner, display, True)
                    rgb = np.frombuffer(pixels, dtype=np.float16).reshape(-1, 4)[:, :3]
                    state['rgb_peak'] = float(rgb.max())
                    return state

                base = complete(1)
                exact = show('WorldExact', base)
                original = show('WorldZeroPlus', exact)
                assert exact['rgb_peak'] > 0, exact
                assert original['checksum'] != exact['checksum'], (original, exact)
                result['any_zero'] = original
                typed = show('GlossyZeroPlus', original)
                assert typed['checksum'] == exact['checksum'], (typed, exact)
                result['glossy_zero'] = typed
                positive = show('GlossyOnePlus', typed)
                assert positive['rgb_peak'] == 0, positive
                result['glossy_one'] = positive
                on_demand = show('WorldOnePlus', positive, resample=True)
                assert on_demand['rgb_peak'] > 0, on_demand
                assert len(on_demand['raw_passes']) == len(original['raw_passes']) + 1, on_demand
                result['any_one'] = on_demand
                restored = show('WorldZeroPlus', on_demand)
                assert restored['checksum'] == original['checksum'], (restored, original)
                before_presence = show('WholeEventMode', restored)
                assert before_presence['rgb_peak'] > 0, before_presence
                count.node.mode = 'PATH_COUNT'
                count.node.count_mode = 'AT_LEAST_ONCE'
                # Queue sync through an uncached overlay before selecting the same pass again.
                # This supplies the headless viewport notification without forcing a film reset.
                _cycles.lpe_viewport_select(space.as_pointer(), 'V:0', True)
                result['presence'] = show('WholeEventMode', before_presence, resample=True)
                assert result['presence']['rgb_peak'] == 0, result['presence']
            except Exception:
                result['error'] = traceback.format_exc()
            finally:
                if owner:
                    _cycles.free(owner)
                self.end_result(self.begin_result(0, 0, 32, 24))

    bpy.utils.register_class(SegmentIPR)
    try:
        scene.render.engine = SegmentIPR.bl_idname
        graph = ctx.evaluated_depsgraph_get()
        bpy.ops.render.render()
    finally:
        scene.render.engine = 'CYCLES'
        bpy.utils.unregister_class(SegmentIPR)
    (directory / 'ipr.json').write_text(json.dumps(result, indent=2), encoding='utf8')
    assert 'error' not in result, result
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--write-baseline', action='store_true')
    parser.add_argument('--baseline-dir', type=Path)
    parser.add_argument('--photon', action='store_true')
    parser.add_argument('--deep', action='store_true')
    parser.add_argument('--ipr', action='store_true')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    directory = args.output_dir.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    if args.write_baseline:
        fixture(args.device)
        bpy.ops.wm.save_as_mainfile(filepath=str(directory / 'legacy.blend'))
        render(directory, 'legacy')
        return
    baseline = args.baseline_dir.resolve() if args.baseline_dir else None
    report = dict(device=args.device, build=bpy.app.build_hash.decode(),
                  flat=check_flat(directory, args.device, baseline),
                  presence=check_event_presence(directory, args.device))
    path = directory / 'report.json'
    path.write_text(json.dumps(report, indent=2), encoding='utf8')
    for name, enabled, check, params in (
        ('photon', args.photon, check_photon, (directory, args.device)),
        ('deep', args.deep, check_deep, (directory,)),
        ('ipr', args.ipr, check_ipr, (directory, args.device)),
    ):
        if enabled:
            report[name] = check(*params)
            path.write_text(json.dumps(report, indent=2), encoding='utf8')
    print(report, flush=True)


if __name__ == '__main__':
    main()
