# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0

"""Photon shader context, native AOVs, lightgroups and portal integration.

Small deterministic regressions, not visual quality or performance benchmarks.
Run inside Blender with --device CPU/CUDA/OPTIX and --output-dir.
"""
import argparse
import json
import math
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_photon_caustics import configure_scene, material
from cycles_sss_passes import render
from cycles_lpe_passes import item_input


def osl_camera_smoke(args):
    """OSL photon transport and native OSL AOV Output are unsupported; test shading."""
    args.output_dir.mkdir(parents=True, exist_ok=True)
    scene, lamp, receiver = configure_scene(SimpleNamespace(
        device=args.device, samples=4, resolution=48, light_type='SUN'))
    scene.cycles.shading_system = True
    scene.cycles.caustics_method = 'MNEE'
    lamp.cycles.is_caustics_light = False
    lamp.energy = 0
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
    scene.objects['Glass Caster'].hide_render = True
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    scene.render.use_persistent_data = True
    mat = receiver.active_material
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.clear()
    node = nodes.new('ShaderNodePhotonPath')
    emission = nodes.new('ShaderNodeEmission')
    links.new(emission.outputs[0], nodes.new('ShaderNodeOutputMaterial').inputs['Surface'])
    for i, socket in enumerate(node.outputs):
        links.new(socket, emission.inputs['Color'])
        data = render(args.output_dir, 'osl_path_' + str(i))['Combined']
        if socket.name == 'Is Camera Ray':
            assert data.max() > .99
        else:
            assert np.max(np.abs(data)) == 0, socket.name
    (args.output_dir / 'report.json').write_text(json.dumps({
        'device': args.device, 'osl_camera_node_only': True,
        'outputs_checked': len(node.outputs), 'completed': True}, indent=2), encoding='utf8')


def main(args):
    if args.osl:
        return osl_camera_smoke(args)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    scene, lamp, receiver = configure_scene(SimpleNamespace(
        device=args.device, samples=32, resolution=96, light_type='SUN'))
    c = scene.cycles
    c.shading_system = args.osl
    c.caustics_method = 'PHOTON'
    c.photon_caustics_count = 8192
    c.photon_caustics_radius = .12
    c.photon_caustics_footprint = args.footprint
    if args.footprint == 'GAUSSIAN_SURFACE_DENSITY':
        c.gaussian_surface_support = .12
        bpy.context.view_layer.cycles.use_pass_gaussian_surface = True
    c.photon_caustics_separate_sampling = True
    c.photon_caustics_sampling_budget = 'SHARED'
    c.use_photon_guiding = c.use_photon_adaptive_radius = False
    c.photon_caustics_scatter = 0
    c.photon_caustics_differential_scatter = 0
    c.photon_caustics_noise_strength = 0
    c.photon_caustics_ellipse_noise_strength = 0
    c.photon_cache_order = 'BEFORE'
    scene.render.use_persistent_data = True
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    layer = bpy.context.view_layer
    layer.cycles.use_pass_caustics = True
    light = scene.objects['Caustic Light']
    layer.lightgroups.add(name='Key').use_pass_photon = True
    light.lightgroup = 'Key'
    glass = scene.objects['Glass Caster'].active_material
    nodes, links = glass.node_tree.nodes, glass.node_tree.links
    bsdf = next(n for n in nodes if n.type == 'BSDF_GLASS')
    bsdf.inputs['IOR'].default_value = 1.0
    photon = nodes.new('ShaderNodePhotonPath')
    # Vary only the light-side shader. A black camera-side glass would invalidate
    # flux comparisons by changing which receiving points the camera can see.
    mix_color = nodes.new('ShaderNodeMixRGB')
    mix_color.inputs[1].default_value = (1, 1, 1, 1)
    mix_color.inputs[2].default_value = (1, 1, 1, 1)
    links.new(photon.outputs['Is Photon Ray'], mix_color.inputs[0])
    links.new(mix_color.outputs[0], bsdf.inputs['Color'])
    controlled_color = mix_color.inputs[2]
    expected = {'Is Photon Ray', 'Is Singular Ray', 'Is Diffuse Ray', 'Is Glossy Ray',
                'Is Transparent Ray', 'Is Transmission Ray', 'Photon Ray Length', 'Photon Depth',
                'Diffuse Length', 'Diffuse Depth', 'Glossy Length', 'Glossy Depth',
                'Reflection Length', 'Reflection Depth', 'Transmission Length',
                'Transmission Depth', 'Volume Length', 'Volume Depth', 'Volume Layers',
                'Portal Depth', 'Is Camera Ray', 'Is Photon Receiver Evaluation'}
    assert {s.name for s in photon.outputs} == expected
    report = {'device': args.device, 'osl': args.osl, 'cases': {}}

    def take(name):
        start = time.monotonic()
        passes = render(args.output_dir, name)
        assert 'lg_Key_Photon' in passes
        if 'Gaussian Radiance' in passes:
            np.testing.assert_allclose(passes['Gaussian Radiance'], passes['Caustics'], rtol=4e-5, atol=1e-6)
        np.testing.assert_allclose(passes['lg_Key_Photon'], passes['Caustics'], rtol=3e-5, atol=1e-6)
        report['cases'][name] = {'seconds': time.monotonic() - start,
                                 'photon_sum': passes['Caustics'].sum(dtype=np.float64).item()}
        (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf8')
        return passes

    ref = take('white_reference')['Caustics']
    assert ref.sum() > .01
    # Unlike a camera-side photon-only pass flag, this is true in the emitter shader.
    link = links.new(photon.outputs['Is Photon Ray'], controlled_color)
    actual = take('photon_identity')['Caustics']
    np.testing.assert_allclose(actual, ref, rtol=3e-5, atol=1e-6)
    links.remove(link)
    factor = nodes.new('ShaderNodeMath')
    factor.operation = 'MULTIPLY_ADD'
    factor.inputs[1].default_value = .5
    factor.inputs[2].default_value = .5
    depth = links.new(photon.outputs['Transmission Depth'], factor.inputs[0])
    color = links.new(factor.outputs[0], controlled_color)
    actual = take('entry_half_exit_one')['Caustics']
    np.testing.assert_allclose(actual, ref * .5, rtol=4e-5, atol=2e-6)
    links.remove(depth)
    # Singular is false before the first interaction, true after ideal transmission.
    links.new(photon.outputs['Is Singular Ray'], factor.inputs[0])
    actual = take('singular_entry_exit')['Caustics']
    np.testing.assert_allclose(actual, ref * .5, rtol=4e-5, atol=2e-6)
    links.remove(color)

    # An almost transparent absorbing region still has real entry/exit boundaries.
    # Both glass interfaces are inside it, with positive physical travel in medium.
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 1))
    fog = bpy.context.object
    fog.scale = (1.5, 1.5, .8)
    fog_material = bpy.data.materials.new('Path counter medium')
    fog_material.use_nodes = True
    vn, vl = fog_material.node_tree.nodes, fog_material.node_tree.links
    vn.clear()
    absorption = vn.new('ShaderNodeVolumeAbsorption')
    absorption.inputs['Density'].default_value = 1e-6
    vl.new(absorption.outputs[0], vn.new('ShaderNodeOutputMaterial').inputs['Volume'])
    fog.data.materials.append(fog_material)
    volume_reference = take('volume_reference')['Caustics']
    assert volume_reference.sum() > .01
    compare = nodes.new('ShaderNodeMath')
    compare.operation = 'COMPARE'
    compare.inputs[1].default_value = 1
    compare.inputs[2].default_value = .01
    links.new(photon.outputs['Volume Layers'], compare.inputs[0])
    gate = links.new(compare.outputs[0], controlled_color)
    np.testing.assert_allclose(take('volume_entry_count')['Caustics'], volume_reference,
                               rtol=4e-5, atol=2e-6)
    compare.operation = 'GREATER_THAN'
    compare.inputs[1].default_value = 0
    links.new(photon.outputs['Volume Length'], compare.inputs[0])
    np.testing.assert_allclose(take('volume_travel_length')['Caustics'], volume_reference,
                               rtol=4e-5, atol=2e-6)
    links.remove(gate)
    bpy.data.objects.remove(fog, do_unlink=True)

    # Ordinary AOVs observe camera shading, never a fabricated photon-to-pixel map.
    mat = receiver.active_material
    node = mat.node_tree.nodes.new('ShaderNodePhotonPath')
    for name, socket in (('CameraFlag', 'Is Camera Ray'), ('PhotonFlag', 'Is Photon Ray'),
                         ('GlossyPhoton', 'Is Glossy Ray'), ('DiffusePhoton', 'Is Diffuse Ray'),
                         ('TransparentPhoton', 'Is Transparent Ray'),
                         ('TransmittedPhoton', 'Is Transmission Ray'),
                         ('ReceiverFlag', 'Is Photon Receiver Evaluation')):
        aov = layer.aovs.add()
        aov.name = name
        aov.type = 'VALUE'
        out = mat.node_tree.nodes.new('ShaderNodeOutputAOV')
        out.name = name
        out.aov_name = name
        mat.node_tree.links.new(node.outputs[socket], out.inputs['Value'])
    values = take('native_aov')
    assert values['CameraFlag'].max() > .99
    assert np.max(np.abs(values['PhotonFlag'])) == 0
    assert np.max(np.abs(values['GlossyPhoton'])) == 0
    assert np.max(np.abs(values['DiffusePhoton'])) == 0
    assert np.max(np.abs(values['TransparentPhoton'])) == 0
    assert np.max(np.abs(values['TransmittedPhoton'])) == 0
    assert np.max(np.abs(values['ReceiverFlag'])) == 0

    # Photon split channels must survive compact full-image rendering and merging.
    for order, tiled in (('SIMULTANEOUS', False), ('AFTER', False), ('BEFORE', True), ('AFTER', True)):
        c.photon_cache_order = order
        scene.render.use_file_extension = True
        c.use_auto_tile = tiled
        c.tile_size = 48
        take(order.lower() + ('_tiled' if tiled else ''))

    # Verify context at light emission, including constant-emission optimization.
    c.use_auto_tile = False
    c.photon_cache_order = 'BEFORE'
    lamp.use_nodes = True
    emission = next(n for n in lamp.node_tree.nodes if n.type == 'EMISSION')
    lp = lamp.node_tree.nodes.new('ShaderNodePhotonPath')
    lamp.node_tree.links.new(lp.outputs['Is Photon Ray'], emission.inputs['Color'])
    assert take('photon_light_only')['Caustics'].sum() > .01

    # A portal before the dielectric redirects photons and increments only Portal Depth.
    light.rotation_euler = (0, 0, 0)
    lamp.angle = 0
    caster = scene.objects['Glass Caster']
    caster.location.x = 1.5
    links.new(photon.outputs['Portal Depth'], controlled_color)
    bpy.ops.mesh.primitive_plane_add(size=3, location=(0, 0, 2))
    portal = bpy.context.object
    portal.name = 'Photon Portal'
    portal.cycles.is_caustics_caster = True
    pm = bpy.data.materials.new('Portal material')
    pm.use_nodes = True
    pm.cycles.caustics_reflective = True
    pm.cycles.caustics_refractive = True
    portal.data.materials.append(pm)
    pn, pl = pm.node_tree.nodes, pm.node_tree.links
    pn.clear()
    portal_bsdf = pn.new('ShaderNodeBsdfRayPortal')
    geom = pn.new('ShaderNodeNewGeometry')
    move = pn.new('ShaderNodeVectorMath')
    move.operation = 'ADD'
    move.inputs[1].default_value = (1.5, 0, -.1)
    pl.new(geom.outputs['Position'], move.inputs[0])
    pl.new(move.outputs[0], portal_bsdf.inputs['Position'])
    # Default direction preserves the incoming direction.
    path = pn.new('ShaderNodePhotonPath')
    transparent = pn.new('ShaderNodeBsdfTransparent')
    mix = pn.new('ShaderNodeMixShader')
    pl.new(path.outputs['Is Photon Ray'], mix.inputs[0])
    pl.new(transparent.outputs[0], mix.inputs[1])
    pl.new(portal_bsdf.outputs[0], mix.inputs[2])
    pl.new(mix.outputs[0], pn.new('ShaderNodeOutputMaterial').inputs['Surface'])
    scene.camera.location = (1.5, -4, 3)
    scene.camera.rotation_euler = (Vector((1.5, 0, 0)) - scene.camera.location).to_track_quat('-Z', 'Y').to_euler()
    tree = bpy.data.node_groups.new('Portal photon route', 'LPENodeTree')
    layer.lpe_node_tree = tree
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = light
    portal_node = tree.nodes.new('LPENodeObject')
    item_input(portal_node).default_value = portal
    tree.links.new(source.outputs['Photon'], portal_node.inputs['Light Path'])
    glass_node = tree.nodes.new('LPENodeObject')
    item_input(glass_node).default_value = caster
    tree.links.new(portal_node.outputs['Caustics'], glass_node.inputs['Light Path'])
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    output.path_items.new('Portal')
    tree.links.new(glass_node.outputs['Caustics'], item_input(output))
    result = take('portal_depth_and_lpe')
    assert result['Caustics'].sum() > .01
    np.testing.assert_allclose(result['LPE_Portal'], result['Caustics'], rtol=3e-5, atol=1e-6)
    portal.cycles.is_caustics_caster = False
    assert take('portal_object_optout')['Caustics'].sum() == 0
    portal.cycles.is_caustics_caster = True
    pm.cycles.caustics_refractive = False
    assert take('portal_material_optout')['Caustics'].sum() == 0
    pm.cycles.caustics_refractive = True
    prototype = bpy.data.collections.new('Portal prototype')
    for collection in list(portal.users_collection):
        collection.objects.unlink(portal)
    prototype.objects.link(portal)
    instance = bpy.data.objects.new('Portal instancer', None)
    instance.instance_type = 'COLLECTION'
    instance.instance_collection = prototype
    scene.collection.objects.link(instance)
    instance.cycles.is_caustics_caster = False
    assert take('portal_instancer_optout')['Caustics'].sum() == 0
    instance.cycles.is_caustics_caster = True
    assert take('portal_instancer_optin')['Caustics'].sum() > .01
    bpy.data.objects.remove(instance, do_unlink=True)
    prototype.objects.unlink(portal)
    scene.collection.objects.link(portal)
    bpy.data.collections.remove(prototype)
    c.caustics_refractive = False
    assert take('portal_scene_transmission_optout')['Caustics'].sum() == 0
    c.caustics_refractive = True
    # Targeted finite-light emission must constrain the first hit, not the
    # dielectric reached after the portal jump.
    light.location = (0, 0, 4)
    energy = lamp.energy
    for kind in ('POINT', 'AREA'):
        lamp.type = kind
        lamp = light.data
        lamp.energy = 100
        if kind == 'POINT':
            lamp.shadow_soft_size = 0
        else:
            lamp.size = .4
        finite = take('portal_' + kind.lower())
        assert finite['Caustics'].sum() > .01
        np.testing.assert_allclose(finite['LPE_Portal'], finite['Caustics'], rtol=3e-5, atol=1e-6)
    lamp.type = 'SUN'
    lamp = light.data
    lamp.energy = energy
    lamp.angle = 0
    portal.hide_render = True
    assert take('no_portal_zero_depth')['Caustics'].sum() == 0

    # A portal after focusing must preserve the local shape of the estimator.
    portal.hide_render = False
    portal.location = (0, 0, .3)
    tree.links.new(source.outputs['Photon'], glass_node.inputs['Light Path'])
    tree.links.new(glass_node.outputs['Caustics'], portal_node.inputs['Light Path'])
    tree.links.new(portal_node.outputs['Caustics'], item_input(output))
    caster.location.x = 0
    caster.scale = (1.15, .8, 1)
    for link in list(controlled_color.links):
        links.remove(link)
    controlled_color.default_value = (1, 1, 1, 1)
    bsdf.inputs['IOR'].default_value = 1.5
    gaussian = args.footprint == 'GAUSSIAN_SURFACE_DENSITY'
    shape = 'gaussian' if gaussian else 'ellipse'
    method = args.footprint if gaussian else 'DIFFERENTIAL'
    c.photon_caustics_footprint = method
    c.photon_caustics_min_radius = .001
    c.samples = 4
    # Isolate the first receiver for affine comparisons. Later indirect bounces
    # interact with the unchanged glass, so their images are not affine copies.
    c.diffuse_bounces = 1
    scene.camera.location = (0, 0, .25)
    scene.camera.rotation_euler = (0, 0, 0)
    move.inputs[1].default_value = (0, 0, -.01)
    identity = take(shape + '_identity_portal')['LPE_Portal']
    assert identity.sum() > .01
    move.inputs[1].default_value = (.4, 0, -.01)
    scene.camera.location.x = .4
    shifted = take(shape + '_translated_portal')['LPE_Portal']
    error = np.linalg.norm(shifted - identity) / max(np.linalg.norm(identity), 1e-12)
    report['portal_translation_relative_error'] = float(error)
    assert error < .01, error
    c.photon_caustics_footprint = 'FIXED'
    circular = take('fixed_radius_portal')['LPE_Portal']
    difference = np.linalg.norm(circular - shifted) / max(np.linalg.norm(shifted), 1e-12)
    report['portal_' + shape + '_fixed_difference'] = float(difference)
    assert difference > .01, 'Portal silently reverted to fixed radius'
    c.photon_caustics_footprint = method
    rotation = pn.new('ShaderNodeVectorRotate')
    rotation.rotation_type = 'AXIS_ANGLE'
    rotation.inputs['Axis'].default_value = (0, 0, 1)
    rotation.inputs['Angle'].default_value = math.pi / 2
    pl.new(geom.outputs['Position'], rotation.inputs['Vector'])
    pl.new(rotation.outputs[0], move.inputs[0])
    incoming = pn.new('ShaderNodeVectorMath')
    incoming.operation = 'SCALE'
    incoming.inputs['Scale'].default_value = -1
    pl.new(geom.outputs['Incoming'], incoming.inputs[0])
    rotate_direction = pn.new('ShaderNodeVectorRotate')
    rotate_direction.rotation_type = 'AXIS_ANGLE'
    rotate_direction.inputs['Axis'].default_value = (0, 0, 1)
    rotate_direction.inputs['Angle'].default_value = math.pi / 2
    pl.new(incoming.outputs[0], rotate_direction.inputs['Vector'])
    pl.new(rotate_direction.outputs[0], portal_bsdf.inputs['Direction'])
    scene.camera.rotation_euler.z = math.pi / 2
    rotated = take(shape + '_rotated_portal')['LPE_Portal']
    error = np.linalg.norm(rotated - identity) / max(np.linalg.norm(identity), 1e-12)
    report['portal_rotation_relative_error'] = float(error)
    assert error < .01, error
    scale_position = pn.new('ShaderNodeVectorMath')
    scale_position.operation = 'MULTIPLY'
    scale_position.inputs[1].default_value = (1.5, 1.5, 1)
    pl.new(geom.outputs['Position'], scale_position.inputs[0])
    pl.new(scale_position.outputs[0], move.inputs[0])
    scale_direction = pn.new('ShaderNodeVectorMath')
    scale_direction.operation = 'MULTIPLY'
    scale_direction.inputs[1].default_value = (1.5, 1.5, 1)
    pl.new(incoming.outputs[0], scale_direction.inputs[0])
    pl.new(scale_direction.outputs[0], portal_bsdf.inputs['Direction'])
    scene.camera.rotation_euler.z = 0
    scene.camera.data.ortho_scale *= 1.5
    c.photon_caustics_radius *= 1.5
    c.photon_caustics_min_radius *= 1.5
    if gaussian:
        c.gaussian_surface_support *= 1.5
        # Scaling xy only also changes the angle between incident directions.
        # This can legitimately change which neighbors belong to a direction
        # cluster. Measure the flux and record the resulting shape difference.
        affine = take('gaussian_scaled_slopes')['LPE_Portal'] * (1.5 ** 2)
        report['scaled_slopes_shape_delta'] = float(np.linalg.norm(affine - identity) /
                                                     np.linalg.norm(identity))
        report['scaled_slopes_flux_error'] = abs(float(affine.sum(dtype=np.float64) /
                                                      identity.sum(dtype=np.float64)) - 1.0)
        assert report['scaled_slopes_flux_error'] < .01, report
        # True 3D similarity around the portal exit also scales the distance
        # to the floor. Preserve directions and scale the flight distance by
        # moving the receiver down half of the original .29-unit distance.
        pl.new(incoming.outputs[0], portal_bsdf.inputs['Direction'])
        receiver.location.z -= .5 * (portal.location.z + move.inputs[1].default_value[2])
    scaled = take(shape + '_scaled_portal')['LPE_Portal'] * (1.5 ** 2)
    error = np.linalg.norm(scaled - identity) / max(np.linalg.norm(identity), 1e-12)
    report['portal_scale_flux_relative_error'] = float(error)
    assert error < .01, error
    report['completed'] = True
    (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--footprint', choices=('FIXED', 'GAUSSIAN_SURFACE_DENSITY'), default='FIXED')
    parser.add_argument('--osl', action='store_true')
    main(parser.parse_args(sys.argv[sys.argv.index('--') + 1:]))
