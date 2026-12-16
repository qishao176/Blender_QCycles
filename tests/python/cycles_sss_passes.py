# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: Apache-2.0

"""Numerical regression tests for native Cycles subsurface passes.

Run with a built Blender (OpenImageIO and NumPy are bundled):
  blender --background --factory-startup --python-exit-code 1 \
    --python tests/python/cycles_sss_passes.py -- --device CPU
Use --device CUDA or OPTIX to run the same checks on a GPU.
"""

import argparse
from pathlib import Path
import sys
import tempfile

import bpy
import numpy as np
import OpenImageIO as oiio
from mathutils import Vector


SSS_PASSES = ("SSS Direct", "SSS Indirect", "SSS Color")


def set_sss_passes(enabled):
    layer = bpy.context.view_layer
    layer.use_pass_subsurface_direct = enabled
    layer.use_pass_subsurface_indirect = enabled
    layer.use_pass_subsurface_color = enabled
    layer.update_render_passes()


def material(name, shader_type, colour):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    nodes.clear()
    output = nodes.new('ShaderNodeOutputMaterial')
    shader = nodes.new(shader_type)
    shader.inputs['Color'].default_value = (*colour, 1)
    mat.node_tree.links.new(shader.outputs[0], output.inputs['Surface'])
    return mat, shader, output


def setup(device, reset=True):
    if reset:
        bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.samples = 64
    scene.cycles.seed = 17
    scene.cycles.use_denoising = False
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.max_bounces = 5
    scene.cycles.diffuse_bounces = 5
    scene.cycles.sample_clamp_direct = 0
    scene.cycles.sample_clamp_indirect = 0
    if device != 'CPU':
        prefs = bpy.context.preferences.addons['cycles'].preferences
        prefs.compute_device_type = device
        # Query only the requested backend; get_devices() probes every vendor.
        prefs.get_device_list(device)
        available = [d for d in prefs.devices if d.type == device]
        assert available, f"No {device} device available"
        print('Cycles test backend:', device, '; '.join(item.name for item in available), flush=True)
        for item in prefs.devices:
            item.use = item.type == device
        scene.cycles.device = 'GPU'
    scene.render.resolution_x = 48
    scene.render.resolution_y = 48
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = True
    scene.render.use_compositing = False
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'

    world = bpy.data.worlds.new('World')
    scene.world = world
    world.use_nodes = True
    world.node_tree.nodes['Background'].inputs['Color'].default_value = (0.3, 0.4, 0.5, 1)
    world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0.3

    bpy.ops.object.camera_add(location=(0, -6, 2.5))
    camera = bpy.context.object
    camera.rotation_euler = (Vector((0, 0, 0)) - camera.location).to_track_quat('-Z', 'Y').to_euler()
    camera.data.type = 'ORTHO'
    camera.data.ortho_scale = 3.2
    scene.camera = camera

    bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=24)
    sphere = bpy.context.object
    for polygon in sphere.data.polygons:
        polygon.use_smooth = True
    mat, sss, output = material('SSS', 'ShaderNodeSubsurfaceScattering', (0.7, 0.35, 0.15))
    sss.inputs['Scale'].default_value = 0.2
    sss.inputs['Radius'].default_value = (1, 0.6, 0.3)
    sphere.data.materials.append(mat)

    # Ground supplies indirect light without introducing a camera-visible diffuse surface.
    bpy.ops.mesh.primitive_plane_add(size=200, location=(0, 0, -1.05))
    ground = bpy.context.object
    ground.visible_camera = False
    ground.data.materials.append(material('Ground', 'ShaderNodeBsdfDiffuse', (0.6, 0.6, 0.6))[0])

    bpy.ops.object.light_add(type='AREA', location=(-3, -3, 4))
    light = bpy.context.object
    light.rotation_euler = (-light.location).to_track_quat('-Z', 'Y').to_euler()
    light.data.energy = 500
    light.data.shape = 'DISK'
    light.data.size = 3

    layer = bpy.context.view_layer
    for family in ('diffuse', 'glossy', 'transmission'):
        for component in ('direct', 'indirect', 'color'):
            setattr(layer, f'use_pass_{family}_{component}', True)
    layer.use_pass_emit = True
    layer.use_pass_environment = True
    layer.cycles.use_pass_volume_direct = True
    layer.cycles.use_pass_volume_indirect = True
    set_sss_passes(True)

    tree = bpy.data.node_groups.new('SSS Pass Test', 'CompositorNodeTree')
    scene.compositing_node_group = tree
    tree.nodes.new('CompositorNodeRLayers')
    return scene, mat, sss, output, light, ground


def check_sockets(expected):
    node = bpy.context.scene.compositing_node_group.nodes.get('Render Layers')
    available = {socket.name for socket in node.outputs if not socket.is_unavailable}
    for name in SSS_PASSES:
        assert (name in available) == (name in expected), (name, available)


def render(directory, name):
    scene = bpy.context.scene
    scene.render.filepath = str((directory / (name + '.exr')).resolve())
    bpy.ops.render.render(write_still=True)
    return read_passes(scene.render.filepath)


def read_passes(filepath, layer_name=None):
    image = oiio.ImageInput.open(str(filepath))
    assert image, oiio.geterror()
    passes = {}
    prefix = (layer_name or bpy.context.view_layer.name) + '.'
    subimage = 0
    channels = []
    while image.seek_subimage(subimage, 0):
        spec = image.spec()
        channels = list(spec.channelnames)
        pixels = np.asarray(image.read_image(subimage, 0, 0, spec.nchannels, oiio.FLOAT))
        assert np.isfinite(pixels).all(), str(filepath)
        for channel in channels:
            if channel.startswith(prefix) and channel.endswith('.X'):
                passes[channel[len(prefix):-2]] = pixels[:, :, channels.index(channel)]
            if channel.startswith(prefix) and channel.endswith('.R'):
                pass_name = channel[len(prefix):-2]
                indices = [channels.index(prefix + pass_name + '.' + c) for c in 'RGB']
                passes[pass_name] = pixels[:, :, indices]
        subimage += 1
    image.close()
    assert 'Combined' in passes, channels
    return passes


def close(actual, expected, message):
    np.testing.assert_allclose(actual, expected, atol=3e-5, rtol=3e-5, err_msg=message)


def contribution(passes, family, component):
    colour = family + ' Color'
    return passes[family + ' ' + component] * passes[colour]


def check_reconstruction(passes):
    result = sum(contribution(passes, family, component)
                 for family in ('Diffuse', 'SSS', 'Glossy', 'Transmission')
                 for component in ('Direct', 'Indirect'))
    result += passes['Emission']
    # The Environment pass retains the world even when film transparency excludes it from Combined.
    if not bpy.context.scene.render.film_transparent:
        result += passes['Environment']
    result += passes['Volume Direct'] + passes['Volume Indirect']
    close(result, passes['Combined'], 'Light passes must reconstruct Combined')


def compare_disabled(directory, name, split):
    set_sss_passes(False)
    check_sockets(())
    disabled = render(directory, name + '_sss_disabled')
    assert all(pass_name not in disabled for pass_name in SSS_PASSES)
    close(split['Combined'], disabled['Combined'], 'SSS passes must not change Combined')
    for component in ('Direct', 'Indirect', 'Color'):
        pass_name = 'Diffuse ' + component
        close(split[pass_name], disabled[pass_name], 'Disabled SSS must not return to Diffuse')
    set_sss_passes(True)
    check_sockets(SSS_PASSES)


def run(directory, device):
    scene, mat, sss, output, light, ground = setup(device)
    check_sockets(SSS_PASSES)
    for method in ('BURLEY', 'RANDOM_WALK', 'RANDOM_WALK_SKIN'):
        sss.falloff = method
        passes = render(directory, method)
        check_reconstruction(passes)
        for name in SSS_PASSES:
            assert passes[name].max() > 0.001, (method, name)
        close(passes['Diffuse Color'], 0, 'Pure SSS has no diffuse albedo')
        close(passes['Diffuse Direct'], 0, 'Pure SSS has no diffuse direct light')
        close(passes['Diffuse Indirect'], 0, 'Pure SSS has no diffuse indirect light')
        compare_disabled(directory, method, passes)

    # Zero GI bounces still includes exit-point NEE and BSDF light hits as direct SSS.
    scene.cycles.max_bounces = 0
    passes = render(directory, 'one_bounce')
    check_reconstruction(passes)
    close(passes['SSS Indirect'], 0, 'Internal random walk steps are not indirect light')
    assert passes['SSS Direct'].max() > 0.001
    scene.cycles.max_bounces = 5

    # Mesh emission with NEE disabled exercises the forward BSDF-hit contribution.
    light.hide_render = True
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
    bpy.ops.mesh.primitive_plane_add(size=5, location=(0, 0, 3))
    emitter = bpy.context.object
    emitter.rotation_euler.x = 3.14159265
    emat, emission, _ = material('Emitter', 'ShaderNodeEmission', (1, 0.8, 0.6))
    emission.inputs['Strength'].default_value = 4
    emat.cycles.emission_sampling = 'NONE'
    emitter.data.materials.append(emat)
    passes = render(directory, 'bsdf_emission')
    check_reconstruction(passes)
    assert passes['SSS Direct'].max() > 0.001
    compare_disabled(directory, 'bsdf_emission', passes)
    emitter.hide_render = True

    # World illumination, with and without light-tree sampling.
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0.7
    scene.cycles.use_light_tree = False
    passes = render(directory, 'world')
    check_reconstruction(passes)
    assert passes['SSS Direct'].max() > 0.001
    compare_disabled(directory, 'world', passes)
    scene.cycles.use_light_tree = True
    light.hide_render = False

    # A mixed material needs independent diffuse and BSSRDF albedos.
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    diffuse = nodes.new('ShaderNodeBsdfDiffuse')
    diffuse.inputs['Color'].default_value = (0.2, 0.5, 0.8, 1)
    mix = nodes.new('ShaderNodeMixShader')
    mix.inputs[0].default_value = 0.45
    links.new(diffuse.outputs[0], mix.inputs[1])
    links.new(sss.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], output.inputs['Surface'])
    passes = render(directory, 'mixed')
    check_reconstruction(passes)
    assert passes['Diffuse Direct'].max() > 0.001
    assert passes['SSS Direct'].max() > 0.001
    compare_disabled(directory, 'mixed', passes)

    # A transparent foreground must preserve the first scattering category.
    bpy.ops.mesh.primitive_plane_add(size=20, location=(0, -2, 0))
    foreground = bpy.context.object
    foreground.rotation_euler.x = 1.5707963
    foreground.data.materials.append(
        material('Transparent', 'ShaderNodeBsdfTransparent', (0.6, 0.7, 0.8))[0])
    passes = render(directory, 'transparent')
    check_reconstruction(passes)
    compare_disabled(directory, 'transparent', passes)
    foreground.hide_render = True

    # A material containing an unused SSS node must not contribute to SSS.
    mix.inputs[0].default_value = 0
    passes = render(directory, 'no_sss')
    check_reconstruction(passes)
    for name in SSS_PASSES:
        close(passes[name], 0, 'Unused BSSRDF must not contribute')

    # Each pass must work alone (lighting automatically requests its hidden albedo).
    mix.inputs[0].default_value = 0.45
    reference = render(directory, 'all_passes')
    for component, name in zip(('direct', 'indirect', 'color'), SSS_PASSES):
        set_sss_passes(False)
        setattr(bpy.context.view_layer, 'use_pass_subsurface_' + component, True)
        bpy.context.view_layer.update_render_passes()
        check_sockets((name,))
        passes = render(directory, 'only_' + component)
        assert all(other not in passes for other in SSS_PASSES if other != name)
        close(passes[name], reference[name], 'Individually enabled SSS pass')
    set_sss_passes(True)

    # Native RNA flags and dynamic compositor sockets must survive .blend round trips.
    blend_path = str(directory / 'sss_passes.blend')
    bpy.ops.wm.save_as_mainfile(filepath=blend_path)
    bpy.ops.wm.open_mainfile(filepath=blend_path)
    check_sockets(SSS_PASSES)
    print(f'SSS PASS TESTS PASSED ({device})', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', default='CPU', choices=('CPU', 'CUDA', 'OPTIX', 'HIP', 'ONEAPI', 'METAL'))
    parser.add_argument('--output-dir', type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    if args.output_dir:
        args.output_dir.mkdir(parents=True, exist_ok=True)
        run(args.output_dir.resolve(), args.device)
    else:
        with tempfile.TemporaryDirectory(prefix='cycles_sss_') as directory:
            run(Path(directory), args.device)
