# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Photon shadow attribution, mirror flux, coherent shutter time and volume transport.

Creates isolated scenes and a procedural VDB; never modifies user blend files.
Run inside Blender with --device CPU|CUDA|OPTIX --output-dir <dir>.
"""
import argparse
import json
import math
from pathlib import Path
import sys
from types import SimpleNamespace
import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_photon_caustics import configure_scene, material
from cycles_sss_passes import render
from cycles_lpe_passes import item_input


def setup(args):
    scene, light_data, receiver = configure_scene(SimpleNamespace(
        device=args.device, samples=args.samples, resolution=32, light_type='POINT', light_radius=0,
        adaptive='off'))
    old = scene.objects['Glass Caster']
    bpy.data.objects.remove(old, do_unlink=True)
    bpy.ops.mesh.primitive_plane_add(size=8)
    mirror = bpy.context.object
    mirror.name = 'Ideal Mirror Caster'
    mirror.cycles.is_caustics_caster = True
    mirror.data.materials.append(material('Unit Mirror', 'ShaderNodeBsdfAnisotropic', (1, 1, 1)))
    receiver.location.z = 4
    receiver.rotation_euler.x = math.pi
    light = scene.objects['Caustic Light']
    light.location = (0, 0, 3)
    camera = scene.camera
    camera.location = (0, 0, 1)
    camera.rotation_euler = Vector((0, 0, 1)).to_track_quat('-Z', 'Y').to_euler()
    camera.data.ortho_scale = 2
    c = scene.cycles
    c.volume_biased = getattr(args, 'volume_method', 'NULL') == 'RAY_MARCHING'
    c.caustics_method = 'PHOTON'
    c.photon_caustics_count = args.photons
    c.photon_caustics_radius = .18
    c.photon_caustics_scatter = 0
    c.photon_caustics_differential_scatter = 0
    c.photon_caustics_footprint = 'FIXED'
    c.photon_caustics_separate_sampling = True
    c.photon_caustics_sampling_budget = 'SHARED'
    c.photon_caustics_update_interval = 1
    # Isolate a single receiver interaction for the virtual-source mirror comparison.
    c.diffuse_bounces = 1
    c.volume_bounces = 6
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    layer = bpy.context.view_layer
    layer.cycles.use_pass_caustics = True
    layer.cycles.use_pass_volume_direct = True
    layer.cycles.use_pass_volume_indirect = True
    layer.use_pass_diffuse_direct = layer.use_pass_diffuse_indirect = layer.use_pass_diffuse_color = True
    tree = bpy.data.node_groups.new('Photon Paths', 'LPENodeTree')
    layer.lpe_node_tree = tree
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = light
    caster = tree.nodes.new('LPENodeObject')
    item_input(caster).default_value = mirror
    tree.links.new(source.outputs['Total Light'], caster.inputs['Light Path'])
    output = tree.nodes.new('LPENodeOutput')
    output.path_items[0].name = 'Caustic'
    tree.links.new(caster.outputs['Caustics'], item_input(output))
    assert [s.name for s in caster.outputs][-4:] == ['Emission', 'Caustics', 'Shadow', 'Mask']
    return scene, mirror, receiver, light, tree, caster, output


def run(args):
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report = {'device': args.device, 'samples': args.samples, 'photons': args.photons,
              'volume_method': args.volume_method,
              'checks': {}, 'cases': {}}

    def save():
        (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')

    def check(name, result, detail=None):
        report['checks'][name] = bool(result) if detail is None else detail
        save()
        assert result, (name, detail)

    def case(name):
        p = render(args.output_dir, name)
        report['cases'][name] = {key: float(value.sum(dtype=np.float64)) for key, value in p.items()}
        save()
        if 'LPE_Caustic' in p:
            error = float(np.abs(p['Caustics'] - p['LPE_Caustic']).sum() /
                          max(p['Caustics'].sum(), 1e-12))
            check(name + '_lpe', error < 5e-5, error)
        return p

    if args.case in ('all', 'falloff'):
        scene, _, _, light, tree, _, output = setup(args)
        scene.camera.location.z = 3.5
        scene.cycles.use_photon_guiding = False
        bpy.ops.mesh.primitive_plane_add(size=16, location=(0, 0, 2))
        sheet = bpy.context.object
        sheet.cycles.is_caustics_caster = True
        mat = material('Mixed sheet', 'ShaderNodeBsdfTransparent', (1, 1, 1))
        sheet.data.materials.append(mat)
        light.data.use_nodes = True
        lamp = light.data.node_tree
        falloff = lamp.nodes.new('ShaderNodeLightFalloff')
        falloff.inputs['Strength'].default_value = 1
        falloff.inputs['Smooth'].default_value = 0
        strength = next(n for n in lamp.nodes if n.type == 'EMISSION').inputs['Strength']
        output.path_items.clear()
        source = next(n for n in tree.nodes if n.bl_idname == 'LPENodeLight')
        for count in (0, 2):
            event = tree.nodes.new('LPENodeEvent')
            event.event, event.count = 'TRANSPARENT', count
            tree.links.new(source.outputs['Photon'], event.inputs[0])
            output.path_items.new(f'T{count}')
            tree.links.new(event.outputs[0], item_input(output, len(output.path_items) - 1))
        for mode in ('Linear', 'Constant'):
            lamp.links.new(falloff.outputs[mode], strength)
            sheet.hide_render = True
            control = case('open_' + mode)['Caustics'].sum()
            sheet.hide_render = False
            through = case('transparent_' + mode)['Caustics'].sum()
            check('straight_distance_' + mode, control > 0 and abs(through / control - 1) < .02)

        # The near reflection reaches the receiver without transmission. Paths to the far
        # mirror cross the sheet twice. A distance-gated lamp must select just the latter.
        nodes = mat.node_tree.nodes
        mix = nodes.new('ShaderNodeMixShader')
        glossy = nodes.new('ShaderNodeBsdfAnisotropic')
        glossy.inputs['Roughness'].default_value = 0
        mat.node_tree.links.new(nodes.get('Transparent BSDF').outputs[0], mix.inputs[1])
        mat.node_tree.links.new(glossy.outputs[0], mix.inputs[2])
        mat.node_tree.links.new(mix.outputs[0], nodes.get('Material Output').inputs['Surface'])
        mix.inputs[0].default_value = .5
        lamp.links.new(falloff.outputs['Quadratic'], strength)
        reference = case('mixed_unfiltered')
        gate = lamp.nodes.new('ShaderNodeMath')
        gate.operation = 'GREATER_THAN'
        gate.inputs[1].default_value = 2.5
        lamp.links.new(falloff.outputs['Linear'], gate.inputs[0])
        # The lamp still sees its own initial path state, even when the connection crosses
        # the sheet before reaching the mirror.
        light_path = lamp.nodes.new('ShaderNodeLightPath')
        source_strength = lamp.nodes.new('ShaderNodeMath')
        source_strength.operation = 'SUBTRACT'
        lamp.links.new(gate.outputs[0], source_strength.inputs[0])
        lamp.links.new(light_path.outputs['Transparent Depth'], source_strength.inputs[1])
        lamp.links.new(source_strength.outputs[0], strength)
        filtered = case('mixed_distance_filter')
        check('both_routes_present', min(reference['LPE_T0'].sum(), reference['LPE_T2'].sum()) > 0)
        check('near_scatter_excluded', filtered['LPE_T0'].max() == 0)
        np.testing.assert_allclose(filtered['LPE_T2'], reference['LPE_T2'], rtol=5e-4, atol=5e-5)

    if args.case in ('all', 'surface'):
        scene, mirror, receiver, light, tree, caster, output = setup(args)
        c = scene.cycles
        event = tree.nodes.new('LPENodeEvent')
        event.event, event.count = 'GLOSSY', 1
        tree.links.new(caster.outputs['Caustics'], event.inputs[0])
        output.path_items.new('OneGlossy')
        tree.links.new(event.outputs[0], item_input(output, 1))
        unit = case('unit_mirror')
        np.testing.assert_allclose(unit['LPE_OneGlossy'], unit['Caustics'], atol=3e-5, rtol=3e-5)
        output.path_items.remove(output.path_items[1])
        tree.nodes.remove(event)
        check('positive_mirror_caustic', unit['Caustics'].sum() > 0)
        next(n for n in mirror.data.materials[0].node_tree.nodes if 'Color' in n.inputs).inputs['Color'].default_value = (.5, .5, .5, 1)
        half = case('half_mirror')
        ratio = float(half['Caustics'].sum() / unit['Caustics'].sum())
        check('mirror_flux_half', abs(ratio - .5) < .002, ratio)
        original_lamp = light.data
        lamp = original_lamp.copy()
        light.data = lamp
        lamp.use_nodes = True
        emission = next(node for node in lamp.node_tree.nodes if node.type == 'EMISSION')
        falloff = lamp.node_tree.nodes.new('ShaderNodeLightFalloff')
        falloff.inputs['Strength'].default_value = 1
        lamp.node_tree.links.new(falloff.outputs['Quadratic'], emission.inputs['Strength'])
        falloff.inputs['Smooth'].default_value = 0
        plain_flux = case('falloff_unsmoothed')['Caustics'].sum()
        falloff.inputs['Smooth'].default_value = .01
        smooth_flux = case('falloff_smoothed')['Caustics'].sum()
        check('smooth_falloff_at_mirror', .99 < smooth_flux / plain_flux < 1, float(smooth_flux / plain_flux))
        lamp.node_tree.links.new(falloff.outputs['Linear'], emission.inputs['Strength'])
        linear_flux = case('falloff_linear')['Caustics'].sum()
        check('linear_falloff_at_mirror', linear_flux / smooth_flux >= 2.99, float(linear_flux / smooth_flux))
        light.data = original_lamp
        bpy.data.lights.remove(lamp)
        principled = bpy.data.materials.new('White Metallic Principled')
        principled.cycles.caustics_reflective = True
        principled.use_nodes = True
        bsdf = principled.node_tree.nodes.get('Principled BSDF')
        bsdf.inputs['Base Color'].default_value = (1, 1, 1, 1)
        bsdf.inputs['Metallic'].default_value = 1
        bsdf.inputs['Roughness'].default_value = 0
        mirror.data.materials[0] = principled
        metal = case('white_metallic')
        ratio = float(metal['Caustics'].sum() / unit['Caustics'].sum())
        check('principled_unit_mirror', abs(ratio - 1) < .02, ratio)
        bpy.context.view_layer.lpe_node_tree = None
        c.caustics_method = 'MNEE'
        mirror.hide_render = True
        light.location.z = -3
        direct = case('virtual_source_reference')
        ref = direct['DiffDir'] if 'DiffDir' in direct else direct['Diffuse Direct']
        color = direct['Diffuse Color']
        ratio = float(unit['Caustics'].sum() / (ref * color).sum())
        check('mirror_virtual_source_energy', abs(ratio - 1) < .08, ratio)
        mirror.hide_render = False
        light.location.z = 3
        c.caustics_method = 'PHOTON'
        bpy.context.view_layer.lpe_node_tree = tree
        shadow_receive = tree.nodes.new('LPENodeObject')
        item_input(shadow_receive).default_value = receiver
        tree.links.new(caster.outputs['Shadow'], shadow_receive.inputs['Light Path'])
        output.path_items.new('Shadow')
        tree.links.new(shadow_receive.outputs['Total Light'], item_input(output, 1))
        selected = case('marked_selected_shadow')
        check('photon_shadow_no_protective_error', not tree.state_error, tree.state_error)
        c.photon_caustics_count *= 2
        changed = case('shadow_more_photons')
        error = float(np.abs(changed['LPE_Shadow'] - selected['LPE_Shadow']).max())
        check('shadow_independent_of_photons', error < 3e-5, error)

    if args.case in ('all', 'motion'):
        scene, mirror, receiver, light, tree, caster, output = setup(args)
        c = scene.cycles
        c.use_relative_motion_blur = True
        scene.render.use_motion_blur = True
        scene.render.motion_blur_shutter = 1
        scene.frame_set(2)
        static = case('stationary_shutter')
        for obj in (mirror, receiver, light, scene.camera):
            base = obj.location.copy()
            for frame, delta in ((1, -3), (3, 3)):
                obj.location = base + Vector((delta, 0, 0))
                obj.keyframe_insert(data_path='location', frame=frame)
            obj.location = base
        scene.frame_set(2)
        moving = case('co_moving_light_camera_geometry')
        ratio = float(moving['Caustics'].sum() / static['Caustics'].sum())
        check('co_moving_energy', abs(ratio - 1) < .12, ratio)
        native_error = float(np.abs(moving['Diffuse Direct'] - static['Diffuse Direct']).sum() /
                             static['Diffuse Direct'].sum())
        check('co_moving_native_light', native_error < .002, native_error)
        # The image is nearly uniform, so shifted light produces a measurable asymmetric gradient.
        error = float(np.abs(moving['Caustics'].mean(axis=0) - static['Caustics'].mean(axis=0)).sum() /
                      static['Caustics'].sum() * static['Caustics'].shape[0])
        check('co_moving_profile', error < .15, error)

    if args.case in ('all', 'volume'):
        scene, mirror, receiver, light, tree, caster, output = setup(args)
        c = scene.cycles
        c.photon_caustics_radius = .3
        receiver.hide_render = True
        # Look through the medium sideways; first collision and later scattering are observable.
        scene.camera.location = (0, -5, 2)
        scene.camera.rotation_euler = Vector((0, 1, 0)).to_track_quat('-Z', 'Y').to_euler()
        scene.camera.data.ortho_scale = 3.5
        bpy.ops.mesh.primitive_cube_add(size=3, location=(0, 0, 2))
        medium = bpy.context.object
        medium.name = 'Heterogeneous Medium'
        mat = bpy.data.materials.new('Scattering Medium')
        mat.use_nodes = True
        mat.node_tree.nodes.clear()
        n = mat.node_tree.nodes
        scatter = n.new('ShaderNodeVolumeScatter')
        scatter.inputs['Density'].default_value = .6
        scatter.inputs['Color'].default_value = (1, 1, 1, 1)
        out = n.new('ShaderNodeOutputMaterial')
        mat.node_tree.links.new(scatter.outputs[0], out.inputs['Volume'])
        medium.data.materials.append(mat)
        receive = tree.nodes.new('LPENodeObject')
        item_input(receive).default_value = medium
        tree.links.new(caster.outputs['Caustics'], receive.inputs['Light Path'])
        output.path_items.new('VolumeCaustic')
        tree.links.new(receive.outputs['Volume'], item_input(output, 1))
        second = tree.nodes.new('LPENodeObject')
        item_input(second).default_value = medium
        tree.links.new(receive.outputs['Volume'], second.inputs['Light Path'])
        output.path_items.new('VolumeTwice')
        tree.links.new(second.outputs['Volume'], item_input(output, 2))
        c.volume_bounces = 1
        single = case('homogeneous_single_scatter')
        c.volume_bounces = 6
        multiple = case('homogeneous_multiple_scatter')
        check('multiple_volume_positive', multiple['Caustics'].sum() > single['Caustics'].sum() * 1.02,
              float(multiple['Caustics'].sum() / max(single['Caustics'].sum(), 1e-12)))
        # An explicit receiver specifies one event next to the camera; the implicit
        # receiver loops over the camera prefix and therefore includes later scatter.
        check('explicit_volume_lpe_single_event', np.allclose(single['Caustics'], multiple['LPE_VolumeCaustic'], atol=1e-6, rtol=1e-4))
        check('explicit_two_volume_events', not np.any(single['LPE_VolumeTwice']) and
              multiple['LPE_VolumeTwice'].sum() > 0)
        check('volume_event_subsets', np.all(multiple['LPE_VolumeCaustic'] +
              multiple['LPE_VolumeTwice'] <= multiple['Caustics'] + 1e-6))
        native = multiple['VolumeDir'] if 'VolumeDir' in multiple else multiple['Volume Direct']
        c.photon_caustics_count *= 2
        doubled = case('volume_more_photons')
        key = 'VolumeDir' if 'VolumeDir' in doubled else 'Volume Direct'
        check('native_volume_sampling_independent', np.array_equal(native, doubled[key]))
        c.photon_caustics_count //= 2
        noise = n.new('ShaderNodeTexNoise')
        noise.inputs['Scale'].default_value = 2
        mat.node_tree.links.new(noise.outputs['Fac'], scatter.inputs['Density'])
        texture = case('texture_multiple_scatter')
        check('texture_volume_positive', texture['Caustics'].sum() > 0)
        medium.hide_render = True
        try:
            import openvdb as vdb
        except ImportError:
            import pyopenvdb as vdb
        xyz = np.indices((32, 32, 32), dtype=np.float32)
        density = (.2 + .6 * (np.sin(xyz[0] * .4) ** 2)) * np.exp(-np.sum((xyz - 15.5) ** 2, axis=0) / 230)
        grid = vdb.FloatGrid()
        grid.name = 'density'
        grid.gridClass = vdb.GridClass.FOG_VOLUME
        grid.copyFromArray(density.astype(np.float32))
        grid.transform = vdb.createLinearTransform(voxelSize=3 / 32)
        grid.transform.postTranslate((-1.5, -1.5, .5))
        path = args.output_dir / 'heterogeneous.vdb'
        vdb.write(str(path), grids=[grid])
        data = bpy.data.volumes.new('Procedural Density')
        data.filepath = str(path)
        ob = bpy.data.objects.new('VDB Medium', data)
        scene.collection.objects.link(ob)
        vmat = mat.copy()
        vn = vmat.node_tree.nodes
        vmat.node_tree.nodes.remove(vn.get('Noise Texture'))
        attr = vn.new('ShaderNodeAttribute')
        attr.attribute_name = 'density'
        vmat.node_tree.links.new(attr.outputs['Fac'], vn.get('Volume Scatter').inputs['Density'])
        ob.data.materials.append(vmat)
        item_input(receive).default_value = ob
        item_input(second).default_value = ob
        sparse = case('vdb_multiple_scatter')
        check('vdb_volume_positive', sparse['Caustics'].sum() > 0)
        check('vdb_explicit_lpe_subset', 0 < sparse['LPE_VolumeCaustic'].sum() <= sparse['Caustics'].sum())
        # Put the entire VDB above the real lamp, so L->mirror travels in vacuum.
        # Single-scatter reflected illumination must match an unobstructed virtual
        # lamp below the mirror, without any hand-authored energy compensation.
        ob.location.z = 3
        scene.camera.location.z += 3
        c.volume_bounces = 1
        c.samples = max(args.samples, 256)
        c.photon_caustics_count = max(args.photons, 32768)
        reflected = case('vdb_reflected_energy')
        bpy.context.view_layer.lpe_node_tree = None
        mirror.hide_render = True
        light.location.z = -3
        c.caustics_method = 'MNEE'
        reference = case('vdb_virtual_source_reference')
        ratio = float(reflected['Caustics'].sum() / reference['Volume Direct'].sum())
        check('vdb_virtual_source_energy', abs(ratio - 1) < .12, ratio)
        # Validate the integrated multiple-scatter energy, not just the presence
        # of a second LPE event. Keep one mirror interaction in the reflected case.
        c.glossy_bounces = 1
        c.volume_bounces = 6
        bpy.context.view_layer.lpe_node_tree = tree
        mirror.hide_render = False
        light.location.z = 3
        c.caustics_method = 'PHOTON'
        reflected_multiple = case('vdb_reflected_multiple_energy')
        bpy.context.view_layer.lpe_node_tree = None
        mirror.hide_render = True
        light.location.z = -3
        c.caustics_method = 'MNEE'
        reference_multiple = case('vdb_virtual_multiple_reference')
        ratio = float(reflected_multiple['Caustics'].sum() /
                      (reference_multiple['Volume Direct'] + reference_multiple['Volume Indirect']).sum())
        check('vdb_virtual_multiple_energy', abs(ratio - 1) < .12, ratio)
        bpy.context.view_layer.lpe_node_tree = tree
        mirror.hide_render = False
        light.location.z = 3
        c.caustics_method = 'PHOTON'
        c.samples = args.samples
        mirror.cycles.is_caustics_caster = False
        inactive = case('no_caster_renders_normally')
        check('no_caster_zero_caustics', not np.any(inactive['Caustics']))
        bpy.context.view_layer.lpe_node_tree = None
        mirror.cycles.is_caustics_caster = True
        light.data.type = 'SUN'
        world = scene.world
        world.use_nodes = True
        world_scatter = world.node_tree.nodes.new('ShaderNodeVolumeScatter')
        world.node_tree.links.new(world_scatter.outputs['Volume'],
                                  world.node_tree.nodes.get('World Output').inputs['Volume'])
        from cycles.ui import photon_caustics_unavailable_reason
        check('sun_world_volume_ui_rejected',
              photon_caustics_unavailable_reason(bpy.context) ==
              'Sun photon caustics require bounded mesh or VDB volumes')
        try:
            bpy.ops.render.render()
        except RuntimeError as exc:
            check('sun_world_volume_render_rejected', 'bounded mesh or VDB volumes' in str(exc))
        else:
            raise AssertionError('Unbounded World medium silently accepted for Sun photons')
        world.node_tree.nodes.remove(world_scatter)
        light.data.type = 'POINT'
        c.samples = 8
        recovered = case('after_rejected_world_volume')
        check('valid_configuration_recovers', recovered['Caustics'].sum() > 0)
    report['passed'] = True
    save()
    print('Photon motion/volume checks passed:', args.device, args.case, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
    parser.add_argument('--case', choices=('all', 'surface', 'falloff', 'motion', 'volume'), default='all')
    parser.add_argument('--samples', type=int, default=64)
    parser.add_argument('--photons', type=int, default=16384)
    parser.add_argument('--volume-method', choices=('NULL', 'RAY_MARCHING'), default='NULL')
    run(parser.parse_args(sys.argv[sys.argv.index('--') + 1:]))
