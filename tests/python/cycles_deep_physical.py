# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Physical Deep and requested LPE regression; run inside a built Blender.

Checks flattening against the SAME render's unfiltered linear passes, plus depth
colour separation. This is a functional regression, not a performance benchmark.
"""
import argparse
import json
import math
from pathlib import Path
import sys
import time

import bpy
import numpy as np
import OpenImageIO as oiio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from deep_exr_output_tests import DeepExrOutputTests
from cycles_sss_passes import render
from cycles_lpe_passes import item_input

parser = argparse.ArgumentParser()
parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
parser.add_argument('--output-dir', type=Path, required=True)
parser.add_argument('--samples', type=int, default=128)
parser.add_argument('--resolution', type=int, default=64)
parser.add_argument('--case', default='all', choices=('all', 'surface', 'volume', 'layers', 'photon', 'channels', 'beam'))
parser.add_argument('--volume-method', choices=('ALL', 'NULL', 'RAY_MARCHING'), default='ALL',
                    help='Choose the integrator for the volume output case')
args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
args.output_dir = args.output_dir.resolve()
args.output_dir.mkdir(parents=True, exist_ok=True)
report = {'device': args.device, 'samples': args.samples, 'resolution': args.resolution,
          'purpose': 'Functional Deep RGB/alpha/LPE regression', 'cases': {}}


def device(scene):
    if args.device != 'CPU':
        prefs = bpy.context.preferences.addons['cycles'].preferences
        prefs.compute_device_type = args.device
        prefs.get_device_list(args.device)
        assert any(d.type == args.device for d in prefs.devices)
        for d in prefs.devices:
            d.use = d.type == args.device
        scene.cycles.device = 'GPU'
    scene.cycles.deep_simple_mode = False
    scene.cycles.samples = args.samples
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    scene.cycles.sample_clamp_direct = scene.cycles.sample_clamp_indirect = 0
    scene.render.resolution_x = scene.render.resolution_y = args.resolution
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = True
    scene.render.use_compositing = True
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'


def deep_node(tree, layers, name):
    out = tree.nodes.new('CompositorNodeOutputFile')
    out.format.media_type = 'DEEP_EXR'
    out.format.color_mode = 'RGBA'
    out.format.color_depth = '32'
    out.format.deep_merge_tolerance = out.format.deep_alpha_merge_tolerance = 0
    item = out.file_output_items.new('RGBA', name)
    tree.links.new(layers.outputs[name], out.inputs[item.name])
    return out


def lpe_sources(light, tree, layers):
    lpe = bpy.data.node_groups.new('Deep routing', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = lpe
    out = lpe.nodes.new('LPENodeOutput')
    out.path_items.clear()
    for name, selected in [('Selected', light), ('Empty', None)]:
        source = lpe.nodes.new('LPENodeLight')
        if selected:
            item_input(source).default_value = selected
        item = out.path_items.new(name)
        socket = next(s for s in out.inputs if s.identifier == 'Item_%d' % item.identifier)
        lpe.links.new(source.outputs['Total Light'], socket)
    bpy.context.view_layer.update_render_passes()
    return {name: deep_node(tree, layers, name) for name in ('LPE_Selected', 'LPE_Empty')}


def fixture():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene, beauty = DeepExrOutputTests()._create_scene()
    device(scene)
    tree = scene.compositing_node_group
    layers = next(n for n in tree.nodes if n.bl_idname == 'CompositorNodeRLayers')
    layers.scene = scene
    lamp = next(o for o in scene.objects if o.type == 'LIGHT')
    outputs = {'Image': beauty, **lpe_sources(lamp, tree, layers)}
    return scene, outputs


def read_deep(path, prefix=""):
    f = oiio.ImageInput.open(str(path))
    assert f and f.spec().deep
    spec = f.spec()
    channels = [spec.channelindex(prefix + c if c in 'RGBA' else c)
                for c in ('R', 'G', 'B', 'A', 'Z', 'ZBack')]
    assert min(channels) >= 0, (prefix, spec.channelnames)
    data = f.read_native_deep_image()
    f.close()
    flat = np.zeros((spec.height, spec.width, 4), np.float64)
    records = []
    counts = []
    for pixel in range(spec.height * spec.width):
        trans, previous = 1., -np.inf
        counts.append(data.samples(pixel))
        for sample in range(data.samples(pixel)):
            v = np.asarray([data.deep_value(pixel, ch, sample) for ch in channels])
            assert np.isfinite(v).all(), (pixel, v)
            assert 0 <= v[3] <= 1 and v[5] >= v[4] and v[4] >= previous - 1e-5, v
            flat[pixel // spec.width, pixel % spec.width] += trans * v[:4]
            records.append([pixel, *v])
            previous = v[4]
            trans *= 1 - v[3]
    return flat, np.asarray(records), counts


def flat_alpha(path):
    f = oiio.ImageInput.open(str(path))
    sub = 0
    while f.seek_subimage(sub, 0):
        spec = f.spec()
        ch = spec.channelindex('ViewLayer.Combined.A')
        if ch >= 0:
            a = np.asarray(f.read_image(sub, 0, ch, ch + 1))[..., 0]
            f.close()
            return a
        sub += 1
    raise AssertionError('No Combined alpha')


def check_render(name, scene, outputs):
    folder = args.output_dir / name
    folder.mkdir(exist_ok=True)
    camera = scene.camera
    (folder / 'camera.json').write_text(json.dumps({
        'location': list(camera.location),
        'rotation': [math.degrees(x) for x in camera.rotation_euler],
        'type': camera.data.type, 'focal': camera.data.lens,
        'sensor_width': camera.data.sensor_width, 'ortho_scale': camera.data.ortho_scale,
    }, indent=2), encoding='utf-8')
    for channel, node in outputs.items():
        node.directory = str(folder / channel)
    start = time.monotonic()
    passes = render(folder, 'flat')
    result = {'seconds': time.monotonic() - start, 'channels': {}}
    payload = {}
    manifest = {}
    for channel, node in outputs.items():
        files = list((folder / channel).rglob('*.exr'))
        assert len(files) == 1, (channel, files)
        flat, values, counts = read_deep(files[0])
        reference_name = node.get('test_reference', 'Combined' if channel == 'Image' else channel)
        reference = passes[reference_name]
        manifest[channel] = {'reference': reference_name, 'mode': node.deep_output_mode}
        error = float(np.max(np.abs(flat[..., :3] - reference)))
        relative = float(np.sum(np.abs(flat[..., :3] - reference)) / max(np.sum(np.abs(reference)), 1e-20))
        alpha_error = float(np.max(np.abs(flat[..., 3] - flat_alpha(folder / 'flat.exr'))))
        result['channels'][channel] = {'max_error': error, 'relative_error': relative,
                                       'alpha_error': alpha_error, 'records': sum(counts),
                                       'max_records': max(counts)}
        report['cases'][name] = result
        (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        assert error < 3e-4 or relative < 3e-5, (name, channel, result)
        if node.deep_output_mode == 'OCCLUSION':
            assert alpha_error < 2e-4, (name, channel, result)
        # Up to 32 internal records; publication splits overlapping intervals at
        # their endpoints to comply with OpenEXR volumetric composition.
        assert max(counts) <= 96
        if channel == 'LPE_Empty':
            assert np.max(np.abs(flat[..., :3])) == 0
        if channel == 'LPE_Empty_contribution':
            assert sum(counts) == 0
        payload[channel] = values
        if 'test_layers' in node:
            manifest[channel]['layers'] = dict(node['test_layers'])
            for prefix, source in node['test_layers'].items():
                flat_layer, _, _ = read_deep(files[0], prefix + '.')
                assert np.allclose(flat_layer[..., :3], passes[source], atol=3e-4, rtol=3e-5), (name, prefix)
    (folder / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf8')
    print('PHYSICAL_DEEP_CASE_PASS', name, json.dumps(result), flush=True)
    return payload


if args.case in ('all', 'surface'):
    scene, outputs = fixture()
    check_render('surface', scene, outputs)
    scene.cycles.film_exposure = 2
    scene.cycles.use_auto_tile = True
    scene.cycles.tile_size = 32
    check_render('surface_tiled_exposure', scene, outputs)

    # Opaque world behind a shadow catcher: a partial plane exercises mixed
    # camera misses as well as tile-local coordinates and non-unit exposure.
    for obj in list(scene.objects):
        if obj != scene.camera:
            bpy.data.objects.remove(obj, do_unlink=True)
    scene.render.film_transparent = False
    scene.world = bpy.data.worlds.new('Catcher Environment')
    scene.world.use_nodes = True
    scene.world.node_tree.nodes['Background'].inputs['Color'].default_value = (.25, 1, 2, 1)
    bpy.ops.mesh.primitive_plane_add(size=20)
    catcher = bpy.context.object
    catcher.is_shadow_catcher = True
    catcher.location.x = 10
    layer = bpy.context.view_layer
    layer.use_pass_environment = True
    layer.update_render_passes()
    tree = scene.compositing_node_group
    layers = next(n for n in tree.nodes if n.bl_idname == 'CompositorNodeRLayers')
    outputs['Environment'] = deep_node(tree, layers, 'Environment')
    check_render('catcher_environment', scene, outputs)

if args.case in ('all', 'volume'):
    scene, outputs = fixture()
    bpy.data.objects['DeepSurface'].hide_render = True
    scene.cycles.volume_bounces = 4
    for z, colour in [(1., (1, 0, 0, 1)), (-1., (0, 0, 1, 1))]:
        bpy.ops.mesh.primitive_cube_add(size=1.5, location=(0, 0, z))
        mat = bpy.data.materials.new('Depth emission')
        mat.use_nodes = True
        mat.node_tree.nodes.clear()
        vol = mat.node_tree.nodes.new('ShaderNodeVolumePrincipled')
        vol.inputs['Density'].default_value = .3
        vol.inputs['Emission Strength'].default_value = .4
        vol.inputs['Emission Color'].default_value = colour
        output = mat.node_tree.nodes.new('ShaderNodeOutputMaterial')
        mat.node_tree.links.new(vol.outputs[0], output.inputs['Volume'])
        bpy.context.object.data.materials.append(mat)
    for method, name in (('NULL', 'volume_null'), ('RAY_MARCHING', 'volume_march')):
        if args.volume_method in ('ALL', method):
            scene.cycles.volume_biased = method == 'RAY_MARCHING'
            check_render(name, scene, outputs)

if args.case in ('all', 'layers'):
    scene, outputs = fixture()
    bpy.data.objects['DeepSurface'].hide_render = True
    for z, colour in [(1., (1, 0, 0, 1)), (-1., (0, 0, 1, 1))]:
        bpy.ops.mesh.primitive_plane_add(size=3., location=(0, 0, z))
        mat = bpy.data.materials.new('Transparent emission')
        mat.use_nodes = True
        n = mat.node_tree.nodes
        n.clear()
        emit = n.new('ShaderNodeEmission')
        emit.inputs['Color'].default_value = colour
        trans = n.new('ShaderNodeBsdfTransparent')
        mix = n.new('ShaderNodeMixShader')
        mix.inputs[0].default_value = .5
        out = n.new('ShaderNodeOutputMaterial')
        mat.node_tree.links.new(emit.outputs[0], mix.inputs[1])
        mat.node_tree.links.new(trans.outputs[0], mix.inputs[2])
        mat.node_tree.links.new(mix.outputs[0], out.inputs['Surface'])
        bpy.context.object.data.materials.append(mat)
    data = check_render('colored_layers', scene, outputs)['Image']
    assert np.any((data[:, 5] < 5) & (data[:, 1] > 5 * data[:, 3]))
    assert np.any((data[:, 5] > 5) & (data[:, 3] > 5 * data[:, 1]))

if args.case in ('all', 'photon'):
    from cycles_photon_motion_volume import setup
    args.photons = 16384
    scene, mirror, receiver, light, lpe, caster, output = setup(args)
    device(scene)
    scene.cycles.photon_caustics_separate_sampling = False
    scene.use_nodes = True
    tree = bpy.data.node_groups.new('Photon Physical Deep', 'CompositorNodeTree')
    scene.compositing_node_group = tree
    layers = tree.nodes.new('CompositorNodeRLayers')
    layers.scene = scene
    layer = bpy.context.view_layer
    layer.lightgroups.add(name='PhotonKey')
    light.lightgroup = 'PhotonKey'
    for group in layer.lightgroups:
        group.use_pass_photon = True
    layer.update_render_passes()
    outputs = {name: deep_node(tree, layers, name) for name in
               ('Image', 'LPE_Caustic', 'Caustics', 'Combined_PhotonKey', 'lg_PhotonKey_Photon')}
    tree.interface.new_socket('Image', in_out='OUTPUT', socket_type='NodeSocketColor')
    out = tree.nodes.new('NodeGroupOutput')
    tree.links.new(layers.outputs['Image'], out.inputs[0])
    check_render('photon_surface', scene, outputs)
    receiver.hide_render = True
    from mathutils import Vector
    scene.camera.location = (0, -5, 2)
    scene.camera.rotation_euler = Vector((0, 1, 0)).to_track_quat('-Z', 'Y').to_euler()
    scene.camera.data.ortho_scale = 3.5
    scene.cycles.photon_caustics_radius = .3
    scene.cycles.volume_bounces = 4
    bpy.ops.mesh.primitive_cube_add(size=3, location=(0, 0, 2))
    mat = bpy.data.materials.new('Physical Photon Fog')
    mat.use_nodes = True
    mat.node_tree.nodes.clear()
    scatter = mat.node_tree.nodes.new('ShaderNodeVolumeScatter')
    scatter.inputs['Density'].default_value = .3
    out = mat.node_tree.nodes.new('ShaderNodeOutputMaterial')
    mat.node_tree.links.new(scatter.outputs[0], out.inputs['Volume'])
    bpy.context.object.data.materials.append(mat)
    data = check_render('photon_volume', scene, outputs)
    assert data['LPE_Caustic'][:, 1:4].max() > 0



if args.case in ('all', 'channels', 'beam'):
    scene, outputs = fixture()
    tree = scene.compositing_node_group
    layers = next(n for n in tree.nodes if n.bl_idname == 'CompositorNodeRLayers')
    layer = bpy.context.view_layer
    lamp = next(o for o in scene.objects if o.type == 'LIGHT')
    layer.lightgroups.add(name='Key')
    lamp.lightgroup = 'Key'
    for group in layer.lightgroups:
        for family in ('diffuse', 'glossy', 'transmission', 'subsurface', 'volume'):
            setattr(group, 'use_pass_' + family + '_all', True)
    for prop in ('diffuse_direct', 'diffuse_indirect', 'glossy_direct', 'glossy_indirect',
                 'transmission_direct', 'transmission_indirect', 'emit', 'environment',
                 'ambient_occlusion'):
        setattr(layer, 'use_pass_' + prop, True)
    layer.cycles.use_pass_volume_direct = True
    layer.cycles.use_pass_volume_indirect = True
    layer.update_render_passes()
    # Socket labels map to render-pass identifiers in this Blender version.
    names = ('Diffuse Direct', 'Diffuse Indirect', 'Glossy Direct', 'Glossy Indirect',
             'Transmission Direct', 'Transmission Indirect', 'Emission', 'Environment',
             'Ambient Occlusion', 'Volume Direct', 'Volume Indirect', 'Combined_Key', 'lg_Key_Diff', 'lg_Key_Diff_Dir',
             'lg_Key_Diff_Ind', 'lg_Key_Vol', 'lg_Key_Vol_Dir', 'lg_Key_Vol_Ind')
    mapping = {name: name for name in names}
    print('DEEP_NATIVE_SOCKETS', [s.name for s in layers.outputs], flush=True)
    for socket_name, reference in mapping.items():
        if socket_name in layers.outputs:
            node = deep_node(tree, layers, socket_name)
            node['test_reference'] = reference
            outputs[socket_name] = node
    for source in ('LPE_Selected', 'LPE_Empty', 'Combined_Key'):
        node = deep_node(tree, layers, source)
        node.deep_output_mode = 'CONTRIBUTION'
        node['test_reference'] = source
        outputs[source + '_contribution'] = node
    multi = deep_node(tree, layers, 'Image')
    multi['test_reference'] = 'Combined'
    multi['test_layers'] = {'Image': 'Combined', 'Selected': 'LPE_Selected', 'Group': 'Combined_Key'}
    for label, source in [('Selected', 'LPE_Selected'), ('Group', 'Combined_Key')]:
        item = multi.file_output_items.new('RGBA', label)
        tree.links.new(layers.outputs[source], multi.inputs[item.name])
    outputs['Multichannel'] = multi
    multi_contribution = deep_node(tree, layers, 'Image')
    multi_contribution.deep_output_mode = 'CONTRIBUTION'
    multi_contribution['test_reference'] = 'Combined'
    multi_contribution['test_layers'] = dict(multi['test_layers'])
    for label, source in [('Selected', 'LPE_Selected'), ('Group', 'Combined_Key')]:
        item = multi_contribution.file_output_items.new('RGBA', label)
        tree.links.new(layers.outputs[source], multi_contribution.inputs[item.name])
    outputs['Multichannel_contribution'] = multi_contribution
    if args.case in ('all', 'channels'):
        check_render('lighting_channels', scene, outputs)
    if args.case in ('all', 'beam'):
        bpy.data.objects['DeepSurface'].hide_render = True
        if scene.world is None:
            scene.world = bpy.data.worlds.new('Black World')
        scene.world.color = (0, 0, 0)
        if scene.world.use_nodes:
            scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
        lamp.data.type = 'AREA'
        lamp.data.shape = 'SQUARE'
        lamp.data.size = .5
        lamp.data.spread = 0
        lamp.data.energy = 300
        lamp.location = (0, 0, 3)
        lamp.rotation_euler = (0, 0, 0)
        lamp.data.color = (1, .2, .1)
        fill = lamp.copy()
        fill.data = lamp.data.copy()
        fill.location.x = 1
        fill.data.color = (.1, .2, 1)
        scene.collection.objects.link(fill)
        layer.lightgroups.add(name='Fill')
        fill.lightgroup = 'Fill'
        scene.camera.location = (5, -8, 3)
        scene.camera.rotation_euler = (-scene.camera.location).to_track_quat('-Z','Y').to_euler()
        scene.camera.data.lens = 45
        scene.cycles.volume_bounces = 0
        scene.cycles.max_bounces = 0
        scene.cycles.volume_biased = False
        bpy.ops.mesh.primitive_cube_add(size=4)
        mat = bpy.data.materials.new('Beam Fog')
        mat.use_nodes = True
        mat.node_tree.nodes.clear()
        v = mat.node_tree.nodes.new('ShaderNodeVolumeScatter')
        v.inputs['Density'].default_value = .2
        o = mat.node_tree.nodes.new('ShaderNodeOutputMaterial')
        mat.node_tree.links.new(v.outputs[0], o.inputs['Volume'])
        bpy.context.object.data.materials.append(mat)
        payload = check_render('beam_modes', scene, outputs)
        assert len(payload['LPE_Selected_contribution']) > 0
        assert len(payload['LPE_Selected_contribution']) < len(payload['LPE_Selected'])
        assert len(payload['LPE_Empty_contribution']) == 0
        bpy.ops.wm.save_as_mainfile(filepath=str(args.output_dir / 'beam_modes' / 'beam_modes.blend'))

print('PHYSICAL_DEEP_PASS', flush=True)
