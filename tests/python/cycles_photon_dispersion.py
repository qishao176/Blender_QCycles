# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Native 5.3 wavelength transport through the photon merge and LPE outputs.

Run in a background Blender with --device CPU|CUDA|OPTIX --output-dir <directory>.
Creates its own fixture and never changes user scenes. Scene-linear EXRs and
measurements are retained to inspect spectral noise as well as pass ownership.
"""
import argparse
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_photon_caustics import configure_scene
from cycles_lpe_passes import item_input
from cycles_sss_passes import render


def prism_profile(device, rounds, output):
    """A collimated beam and a wedge map wavelengths to ground X by Snell's law."""
    from math import asin, radians, sin, tan
    from cycles_photon_caustics import material

    scene, light, _ = configure_scene(SimpleNamespace(
        device=device, samples=rounds, resolution=320, light_type='SUN'))
    scene.render.use_compositing = False
    scene.render.resolution_y = 48
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    bpy.context.view_layer.cycles.use_pass_caustics = True
    c = scene.cycles
    c.caustics_method = 'PHOTON'
    c.caustics_reflective = False
    c.diffuse_bounces = 1
    c.photon_caustics_count = 8192
    c.photon_caustics_radius = .009
    c.photon_caustics_scatter = c.photon_caustics_noise_strength = 0
    c.photon_caustics_separate_sampling = True
    c.photon_cache_order = 'BEFORE'
    angle = radians(30)
    caster = scene.objects['Glass Caster']
    mesh = bpy.data.meshes.new('Planar wedge')
    xy = [(-.01, -.06), (.01, -.06), (.01, .06), (-.01, .06)]
    mesh.from_pydata([(x, y, 2.0 + x * tan(angle)) for x, y in xy] +
                     [(x, y, 2.08) for x, y in xy], [],
                     [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5),
                      (2, 3, 7, 6), (3, 0, 4, 7)])
    mesh.update()
    caster.data = mesh
    caster.location = (0, 0, 0)
    mat = bpy.data.materials.new('Dispersive wedge')
    mat.use_nodes = True
    mat.cycles.caustics_refractive = True
    mesh.materials.append(mat)
    bsdf = mat.node_tree.nodes['Principled BSDF']
    for name, value in (('IOR', 1.5), ('Transmission Weight', 1), ('Roughness', 0),
                        ('Base Color', (1, 1, 1, 1)), ('Transmission Dispersion Scale', 1),
                        ('Transmission Dispersion Abbe Number', 5)):
        bsdf.inputs[name].default_value = value
    scene.objects['Caustic Light'].rotation_euler = (0, 0, 0)
    light.angle = 0
    camera = scene.camera
    camera.location = (-.87, 0, 4)
    camera.rotation_euler = (0, 0, 0)
    camera.data.ortho_scale = 1.4
    # Prism width, finite gather kernel and one pixel of filtering are included
    # in a conservative margin beyond the angle for a 500 nm ray.
    b = (.5 / 5) / (1 / .4861 ** 2 - 1 / .6563 ** 2)
    n500 = 1.5 + b * (1 / .500 ** 2 - 1 / .5876 ** 2)
    blue_limit = -2 * tan(asin(n500 * sin(angle)) - angle) - .035
    profiles = {}
    def profile_for(name):
        rgb = render(output, 'prism_' + name)['Caustics']
        profile = rgb.sum(axis=(0, 2), dtype=np.float64)
        assert np.isfinite(rgb).all() and rgb.min() >= 0 and profile.sum() > 0
        x = camera.location.x + ((np.arange(len(profile)) + .5) / len(profile) - .5) * camera.data.ortho_scale
        profiles[name] = float(profile[x < blue_limit].sum() / profile.sum())
        return rgb

    for name, color in (('red', (1, 0, 0)), ('blue', (0, 0, 1)), ('white', (1, 1, 1))):
        light.color = color
        profile_for(name)

    # Swap only the tint; both planes and photon proposals stay in place.
    gels = []
    for z in (2.10, 1.94):
        bpy.ops.mesh.primitive_plane_add(size=.32, location=(0, 0, z))
        gel = bpy.context.object
        gel.cycles.is_caustics_caster = True
        gels.append(gel)
    red = material('Red gel', 'ShaderNodeBsdfTransparent', (1, 0, 0))
    clear = material('Clear gel', 'ShaderNodeBsdfTransparent', (1, 1, 1))
    gels[0].data.materials.append(red)
    gels[1].data.materials.append(clear)
    before = profile_for('filtered_white')
    gels[0].data.materials[0], gels[1].data.materials[0] = clear, red
    after = profile_for('filtered_after_prism')
    assert not np.any(before[..., 1:]) and not np.any(after[..., 1:])
    profiles['filter_order_l1'] = float(np.abs(after - before).sum() / before.sum())

    # An ideal unit-IOR refraction leaves both the central ray and its incoming
    # wavelength derivative unchanged. Compare against the transparent plane.
    gels[0].hide_render = True
    gels[1].data.materials[0] = clear
    c.photon_caustics_footprint = 'DIFFERENTIAL'
    c.photon_caustics_radius = .05
    c.use_photon_adaptive_radius = False
    c.use_photon_spectral_differentials = False
    disabled = profile_for('differential_off')
    c.use_photon_spectral_differentials = True
    transparent = profile_for('differential_clear')
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 1.8))
    boundary = bpy.context.object
    boundary.scale = (1.6, 1.6, .03)
    volume = bpy.data.materials.new('Homogeneous vacuum')
    volume.use_nodes = True
    volume.node_tree.nodes.clear()
    absorption = volume.node_tree.nodes.new('ShaderNodeVolumeAbsorption')
    absorption.inputs['Density'].default_value = 0
    volume.node_tree.links.new(absorption.outputs[0], volume.node_tree.nodes.new('ShaderNodeOutputMaterial').inputs['Volume'])
    boundary.data.materials.append(volume)
    for position, z in (('after', 1.8), ('before', 2.2)):
        boundary.location.z = z
        vacuum = profile_for('differential_vacuum_' + position)
        profiles['vacuum_' + position + '_l1'] = float(np.abs(vacuum - transparent).sum() / transparent.sum())
        assert profiles['vacuum_' + position + '_l1'] < .005
    bpy.data.objects.remove(boundary, do_unlink=True)
    refract = material('Unit IOR', 'ShaderNodeBsdfRefraction', (1, 1, 1))
    refraction = next(n for n in refract.node_tree.nodes if n.type == 'BSDF_REFRACTION')
    refraction.inputs['IOR'].default_value = 1
    gels[1].data.materials[0] = refract
    unit = profile_for('differential_unit_refraction')
    profiles['spectral_differential_signal'] = float(np.abs(transparent - disabled).sum() / disabled.sum())
    profiles['unit_refraction_l1'] = float(np.abs(unit - transparent).sum() / transparent.sum())
    c.photon_caustics_footprint = 'FIXED'
    c.photon_caustics_radius = .009
    gels[1].hide_render = True
    # Unit IOR keeps the illuminated patch in place at every wavelength and
    # removes Fresnel losses. Compare all channels, including a weak component.
    caster.visible_camera = False
    camera.location.x = 0
    camera.data.ortho_scale = .3
    bsdf.inputs['IOR'].default_value = 1
    light.color = (.92, .18, .015)
    flux = []
    for scale in (0, 1):
        bsdf.inputs['Transmission Dispersion Scale'].default_value = scale
        rgb = render(output, 'prism_unit_ior_' + str(scale))['Caustics']
        flux.append(rgb.sum(axis=(0, 1), dtype=np.float64))
    assert (flux[0] > 0).all()
    profiles['visible_rgb_ratio'] = (flux[1] / flux[0]).tolist()
    return profiles


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--rounds', type=int, default=128)
    parser.add_argument('--cells', action='store_true')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    args.output_dir.mkdir(parents=True, exist_ok=True)
    scene, light, receiver = configure_scene(SimpleNamespace(
        device=args.device, samples=args.rounds, resolution=48, light_type='SUN'))
    scene.render.use_compositing = False
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    c = scene.cycles
    c.caustics_method = 'PHOTON'
    c.photon_caustics_count = 8192
    c.photon_caustics_radius = .08
    if args.cells:
        c.photon_caustics_footprint = 'DIFFERENTIAL'
        c.use_photon_adaptive_radius = True
        c.photon_adaptive_max_scale = 2
        c.photon_reconstruction_method = 'ELLIPSE_COVERAGE'
        c.photon_reconstruction_pilot_scale = 4
        c.use_photon_cell_statistics = True
    c.photon_caustics_scatter = 0
    c.photon_caustics_noise_strength = 0
    c.photon_caustics_separate_sampling = True
    c.photon_caustics_sampling_budget = 'SHARED'
    c.photon_caustics_update_interval = 1
    c.diffuse_bounces = 1
    c.min_light_bounces = 12
    caster = scene.objects['Glass Caster']
    mat = bpy.data.materials.new('Native Dispersive Glass')
    mat.use_nodes = True
    mat.cycles.caustics_reflective = mat.cycles.caustics_refractive = True
    shader = mat.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value = (1, 1, 1, 1)
    shader.inputs['Roughness'].default_value = 0
    shader.inputs['Transmission Weight'].default_value = 1
    shader.inputs['Transmission Dispersion Abbe Number'].default_value = 5
    caster.data.materials[0] = mat

    layer = bpy.context.view_layer
    layer.cycles.use_pass_caustics = True
    layer.use_pass_diffuse_direct = layer.use_pass_diffuse_indirect = True
    layer.use_pass_diffuse_color = True
    tree = bpy.data.node_groups.new('Dispersion Paths', 'LPENodeTree')
    layer.lpe_node_tree = tree
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = scene.objects['Caustic Light']
    bounce = tree.nodes.new('LPENodeObject')
    item_input(bounce).default_value = caster
    tree.links.new(source.outputs['Total Light'], bounce.inputs['Light Path'])
    out = tree.nodes.new('LPENodeOutput')
    out.path_items.new('Caustic')
    tree.links.new(bounce.outputs['Caustics'], item_input(out))
    total = tree.nodes.new('LPENodeOutput')
    total.path_items.new('Total')
    tree.links.new(source.outputs['Total Light'], item_input(total))
    report = dict(device=args.device, build_hash=bpy.app.build_hash.decode(),
                  rounds=args.rounds, cells=args.cells, cases={}, checks={}, passed=False)

    def save():
        (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')

    def check(name, condition, value):
        report['checks'][name] = dict(passed=bool(condition), value=value)
        save()
        assert condition, (name, value)

    def case(name):
        passes = render(args.output_dir, name)
        report['cases'][name] = {
            k: v.sum(axis=(0, 1), dtype=np.float64).tolist() for k, v in passes.items()}
        for channel in ('Combined', 'Caustics', 'LPE_Caustic', 'LPE_Total'):
            check(name + '_finite_' + channel, np.isfinite(passes[channel]).all(), channel)
        caustics = passes['Caustics']
        check(name + '_positive', caustics.sum() > 0, float(caustics.sum()))
        check(name + '_nonnegative_caustics', caustics.min() >= 0, float(caustics.min()))
        for a, b in (('Caustics', 'LPE_Caustic'), ('Combined', 'LPE_Total')):
            error = float(np.abs(passes[a] - passes[b]).sum() /
                          max(np.abs(passes[a]).sum(), 1e-12))
            check(name + '_' + a + '_partition', error < .001, error)
        return passes

    shader.inputs['Transmission Dispersion Scale'].default_value = 0
    c.photon_cache_order = 'BEFORE'
    achromatic = case('achromatic')
    light.energy *= -1
    subtractive = render(args.output_dir, 'achromatic_negative')
    for channel in ('Caustics', 'LPE_Caustic', 'Diffuse Direct'):
        magnitude = float(np.abs(achromatic[channel]).sum())
        error = float(np.abs(achromatic[channel] + subtractive[channel]).sum() / max(magnitude, 1e-12))
        check('negative_power_' + channel, magnitude > 0 and error < .001, error)
    shader.inputs['Transmission Dispersion Scale'].default_value = 1
    negative_spectral = render(args.output_dir, 'dispersive_negative')['Caustics']
    check('negative_power_spectral_zero', not np.any(negative_spectral), float(np.abs(negative_spectral).max()))
    light.energy *= -1
    shader.inputs['Transmission Dispersion Scale'].default_value = 1
    reference = case('dispersive_before')
    change = float(np.abs(reference['Caustics'] - achromatic['Caustics']).sum() /
                   max(np.abs(achromatic['Caustics']).sum(), 1e-12))
    check('dispersion_changes_caustics', change > .02, change)
    energy = float(reference['Caustics'].sum() / achromatic['Caustics'].sum())
    # Dispersion changes where photons land; this finite field of view is not a
    # closed flux measurement. Catch duplicated/vanishing wavelength weights.
    check('dispersion_energy_scale', .25 < energy < 4, energy)
    primary_flux = {}
    for channel, label in enumerate(('red', 'green', 'blue')):
        light.color = tuple(float(i == channel) for i in range(3))
        primary = case('dispersive_' + label)['Caustics']
        primary_flux[label] = float(primary.sum(dtype=np.float64))
        other_channels = [i for i in range(3) if i != channel]
        leakage = float(np.abs(primary[..., other_channels]).max())
        check(label + '_channel_isolation', leakage == 0, leakage)
    light.color = (1, 1, 1)

    for order in ('AFTER', 'SIMULTANEOUS'):
        c.photon_cache_order = order
        result = case('dispersive_' + order.lower())
        error = float(np.abs(result['Caustics'] - reference['Caustics']).sum() /
                      max(np.abs(reference['Caustics']).sum(), 1e-12))
        check(order + '_photon_order', error < .002, error)

    # A unit-IOR camera-side sheet changes no ray directions but activates the
    # native spectral path weight. The photon merge must not apply it again.
    c.photon_cache_order = 'BEFORE'
    sheet_mat = bpy.data.materials.new('Spectral Identity Sheet')
    sheet_mat.use_nodes = True
    sheet_shader = sheet_mat.node_tree.nodes.get('Principled BSDF')
    for socket, value in (('Base Color', (1, 1, 1, 1)), ('Roughness', 0),
                          ('IOR', 1), ('Transmission Weight', 1),
                          ('Transmission Dispersion Scale', 1)):
        sheet_shader.inputs[socket].default_value = value
    bpy.ops.mesh.primitive_plane_add(size=5)
    sheet = bpy.context.object
    sheet.name = 'Camera Spectral Identity'
    sheet.rotation_euler = scene.camera.rotation_euler
    from mathutils import Vector
    sheet.location = scene.camera.location + scene.camera.rotation_euler.to_matrix() @ Vector((0, 0, -.2))
    sheet.data.materials.append(sheet_mat)
    identity = case('dispersive_camera_identity')
    ratio = float(identity['Caustics'].sum() / reference['Caustics'].sum())
    # Extra bounce changes random dimensions at glass seen by the camera; compare
    # integrated energy, not exact pixels. A duplicate spectral response is large.
    check('camera_spectral_weight_once', .85 < ratio < 1.15, ratio)
    light.color = (1, 0, 0)
    identity_red = case('red_camera_identity')['Caustics']
    ratio = float(identity_red.sum(dtype=np.float64)) / primary_flux['red']
    check('red_camera_spectral_weight_once', .85 < ratio < 1.15, ratio)
    check('red_camera_channel_isolation', not np.any(identity_red[..., 1:]),
          float(np.abs(identity_red[..., 1:]).max()))
    # A spectral camera can also collect photons which never underwent dispersion.
    shader.inputs['Transmission Dispersion Scale'].default_value = 0
    red_suffix = case('achromatic_photons_spectral_camera')['Caustics']
    check('red_suffix_channel_isolation', not np.any(red_suffix[..., 1:]),
          float(np.abs(red_suffix[..., 1:]).max()))
    light.color = (1, 1, 1)
    shader.inputs['Transmission Dispersion Scale'].default_value = 1

    # The volume merge uses the same conditional wavelength rule. With no
    # receiving surface, all recorded caustic energy must come through the fog.
    receiver.hide_render = True
    c.volume_bounces = 2
    c.photon_caustics_radius = .15
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, .19))
    fog = bpy.context.object
    fog.name = 'Spectral Caustic Fog'
    fog.scale = (2, 2, .16)
    volume_mat = bpy.data.materials.new('Spectral Fog Medium')
    volume_mat.use_nodes = True
    volume_mat.node_tree.nodes.clear()
    scatter = volume_mat.node_tree.nodes.new('ShaderNodeVolumeScatter')
    scatter.inputs['Density'].default_value = 3
    scatter.inputs['Color'].default_value = (1, 1, 1, 1)
    volume_output = volume_mat.node_tree.nodes.new('ShaderNodeOutputMaterial')
    volume_mat.node_tree.links.new(scatter.outputs[0], volume_output.inputs['Volume'])
    fog.data.materials.append(volume_mat)
    sheet.hide_render = True
    volume = case('dispersive_volume')
    sheet.hide_render = False
    volume_identity = case('dispersive_volume_camera_identity')
    ratio = float(volume_identity['Caustics'].sum() / volume['Caustics'].sum())
    check('volume_camera_spectral_weight_once', .8 < ratio < 1.2, ratio)
    profile = prism_profile(args.device, args.rounds, args.output_dir)
    check('prism_blue_deflection_resolved', profile['blue'] > .5, profile['blue'])
    check('prism_white_contains_short_wavelengths', profile['white'] > .02, profile['white'])
    check('prism_no_red_at_blue_deflection', profile['red'] < .0001, profile['red'])
    check('prism_filters_before_dispersion', profile['filtered_white'] < .0001,
          profile['filtered_white'])
    check('prism_filters_after_dispersion', profile['filtered_after_prism'] < .0001,
          profile['filtered_after_prism'])
    check('filter_order', profile['filter_order_l1'] < .002, profile['filter_order_l1'])
    check('spectral_differentials_visible', profile['spectral_differential_signal'] > .01,
          profile['spectral_differential_signal'])
    check('unit_refraction_preserves_differentials', profile['unit_refraction_l1'] < .002,
          profile['unit_refraction_l1'])
    visible_ratio = np.array(profile['visible_rgb_ratio'])
    check('unit_ior_integrated_rgb', np.all(np.abs(visible_ratio - 1) < .04),
          visible_ratio.tolist())
    report['passed'] = True
    save()
    print('PHOTON_DISPERSION_RESULT ' + json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
