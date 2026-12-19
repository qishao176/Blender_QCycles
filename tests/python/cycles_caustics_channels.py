# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: GPL-2.0-or-later

"""Exclusive caustic render pass, caster-side LPE edges and independent mirror transport.

Run with --output-dir <dir> --device CPU|CUDA|OPTIX. Optional --baseline-dir compares
MNEE pixels and photon integrated energy against pre-routing renders. Generated UV
spheres have process-dependent triangle ordering, so photon emission samples differ
across processes. Legacy/new LPE pixel comparisons instead share one scene below.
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
from cycles_lpe_passes import item_input
from cycles_sss_passes import render, read_passes
from cycles_photon_caustics_transport import primary_mirror_mask


def run(args):
    directory = args.output_dir.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    scene, light, receiver = configure_scene(SimpleNamespace(
        device=args.device, samples=64, resolution=48, light_type='POINT', light_radius=.05, adaptive='off'))
    c = scene.cycles
    c.photon_caustics_count = 8192
    c.photon_caustics_radius = .08
    c.photon_caustics_update_interval = 1
    c.photon_caustics_separate_sampling = True
    c.photon_caustics_sampling_budget = 'SHARED'
    scene.render.use_persistent_data = True
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    layer = bpy.context.view_layer
    for family in ('diffuse', 'subsurface', 'glossy', 'transmission'):
        for component in ('direct', 'indirect', 'color'):
            setattr(layer, 'use_pass_' + family + '_' + component, True)
    layer.use_pass_emit = layer.use_pass_environment = True
    layer.cycles.use_pass_caustics = True
    tree = bpy.data.node_groups.new('Caster Caustics Edges', 'LPENodeTree')
    layer.lpe_node_tree = tree
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = scene.objects['Caustic Light']
    caster = scene.objects['Glass Caster']
    cast = tree.nodes.new('LPENodeObject')
    item_input(cast).default_value = caster
    receive = tree.nodes.new('LPENodeObject')
    item_input(receive).default_value = receiver
    tree.links.new(source.outputs['Total Light'], cast.inputs['Light Path'])
    tree.links.new(cast.outputs['Caustics'], receive.inputs['Light Path'])
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()

    def emit(name, socket):
        output.path_items.new(name)
        tree.links.new(socket, item_input(output, len(output.path_items) - 1))

    for name, count, upstream in (('NoCaustic', 0, None), ('OneCaustic', 1, None),
                                  ('SelectedCaustic', 1, source.outputs['Total Light']),
                                  ('TwoCaustics', 2, None)):
        event = tree.nodes.new('LPENodeEvent')
        event.event, event.count = 'CAUSTICS', count
        if upstream:
            tree.links.new(upstream, event.inputs[0])
        emit(name, event.outputs[0])
    emit('Total', source.outputs['Total Light'])
    emit('Selected', receive.outputs['Total Light'])
    emit('AllCaustics', cast.outputs['Caustics'])
    merge = tree.nodes.new('LPENodeMerge')
    tree.links.new(cast.outputs['Caustics'], merge.inputs[0])
    tree.links.new(receive.outputs['Total Light'], merge.inputs[0])
    emit('Union', merge.outputs[0])
    assert not tree.state_error, tree.state_error
    report = {'device': args.device, 'checks': {}, 'cases': {}}

    def save():
        (directory / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')

    def close(name, actual, expected, tolerance=3e-5):
        error = float(np.abs(actual - expected).sum(dtype=np.float64) /
                      max(np.abs(expected).sum(dtype=np.float64), 1.0))
        report['checks'][name] = error
        save()
        assert error < tolerance, (name, error)

    def ordinary(p):
        result = p['Emission'] + p['Environment']
        for family in ('Diffuse', 'SSS', 'Glossy', 'Transmission'):
            result = result + (p[family + ' Direct'] + p[family + ' Indirect']) * p[family + ' Color']
        return result

    def case(name, check_all=True):
        light.update_tag()
        scene.objects['Caustic Light'].update_tag()
        receiver.update_tag()
        caster.update_tag()
        print('CAUSTICS_CHANNEL_BEGIN ' + name, flush=True)
        p = render(directory, name)
        assert np.isfinite(p['Caustics']).all()
        report['cases'][name] = {key: float(p[key].sum(dtype=np.float64))
                                 for key in ('Combined', 'Caustics', 'LPE_Selected')}
        close(name + '_reconstruction', ordinary(p) + p['Caustics'], p['Combined'])
        close(name + '_total_lpe', p['LPE_Total'], p['Combined'])
        close(name + '_one_caustic_path', p['LPE_OneCaustic'], p['Caustics'])
        close(name + '_selected_caustic_path', p['LPE_SelectedCaustic'], p['Caustics'])
        close(name + '_caustic_partition', p['LPE_NoCaustic'] + p['LPE_OneCaustic'], p['Combined'])
        assert not p['LPE_TwoCaustics'].any()
        if check_all:
            close(name + '_caster_output', p['LPE_AllCaustics'], p['Caustics'])
            close(name + '_overlapping_union', p['LPE_Union'], p['Caustics'])
        save()
        print('CAUSTICS_CHANNEL_END ' + name, flush=True)
        return p

    references = {}
    for method in ('MNEE', 'PHOTON'):
        c.caustics_method = method
        p = case(method.lower())
        references[method] = p
        assert p['Caustics'].max() > 0
        assert p['LPE_Selected'].max() > 0
        if args.baseline_dir:
            old = read_passes(args.baseline_dir / (method.lower() + '.exr'))
            if method == 'MNEE':
                close(method + '_combined_unchanged', p['Combined'], old['Combined'])
                close(method + '_legacy_selection_unchanged', p['LPE_Selected'], old['LPE_Selected'])
                close(method + '_exclusive_partition', ordinary(old) - ordinary(p), p['Caustics'])
            else:
                # Triangle-index proposals see different permutations of the same UV sphere.
                # These are unpaired MC comparisons; exact checks use the same mesh below.
                close('photon_baseline_direct_unchanged', p['Diffuse Direct'], old['Diffuse Direct'])
                close('photon_baseline_combined_integral', p['Combined'].sum(dtype=np.float64),
                      old['Combined'].sum(dtype=np.float64), .005)
                close('photon_baseline_lpe_integral', p['LPE_Selected'].sum(dtype=np.float64),
                      old['LPE_Selected'].sum(dtype=np.float64), .02)
                close('photon_baseline_partition_integral',
                      (ordinary(old) - ordinary(p)).sum(dtype=np.float64),
                      p['Caustics'].sum(dtype=np.float64), .02)
        tree.links.new(cast.outputs['Total Light'], receive.inputs['Light Path'])
        receive.shadow_caustics = True
        legacy = case(method.lower() + '_legacy_receiver_flag')
        close(method + '_legacy_combined_same_scene', legacy['Combined'], p['Combined'])
        close(method + '_legacy_selection_same_scene', legacy['LPE_Selected'], p['LPE_Selected'])
        tree.links.new(cast.outputs['Caustics'], receive.inputs['Light Path'])
        receive.shadow_caustics = False

    c.photon_caustics_separate_sampling = False
    coupled = case('photon_coupled')
    close('coupled_caustic_count', coupled['Caustics'], references['PHOTON']['Caustics'])
    c.photon_caustics_separate_sampling = True
    receiver.cycles.is_caustics_receiver = False
    automatic = case('photon_automatic_receiver')
    close('photon_has_no_receiver_flag_requirement', automatic['Caustics'], references['PHOTON']['Caustics'])
    tree.links.remove(cast.inputs['Light Path'].links[0])
    unfiltered = case('photon_without_light_filter')
    close('optional_light_selection', unfiltered['LPE_AllCaustics'], automatic['LPE_AllCaustics'])
    tree.links.new(source.outputs['Total Light'], cast.inputs['Light Path'])
    c.caustics_method = 'MNEE'
    receiver.update_tag()
    try:
        render(directory, 'mnee_missing_receiver')
    except RuntimeError as error:
        assert 'Receive Caustics' in str(error), str(error)
        report['checks']['mnee_receiver_error'] = str(error)
    else:
        raise AssertionError('MNEE must reject an explicit unmarked LPE receiver')
    receiver.cycles.is_caustics_receiver = True
    restored = case('mnee_receiver_restored')
    close('mnee_error_recovery', restored['Caustics'], references['MNEE']['Caustics'])

    # The pass switch controls export, not light transport or component ownership.
    layer.cycles.use_pass_caustics = False
    off = render(directory, 'pass_disabled')
    assert 'Caustics' not in off
    close('pass_toggle_preserves_combined', off['Combined'], restored['Combined'])
    close('pass_toggle_preserves_components', ordinary(off), ordinary(restored))
    layer.cycles.use_pass_caustics = True
    c.caustics_method = 'PHOTON'
    item_input(cast).default_value = receiver
    wrong = case('wrong_caster', check_all=False)
    assert wrong['LPE_Selected'].max() == 0 and wrong['LPE_AllCaustics'].max() == 0
    item_input(cast).default_value = caster
    light.cycles.is_caustics_light = False
    inactive = case('inactive_light')
    assert inactive['Caustics'].max() == 0
    light.cycles.is_caustics_light = True

    # Reflective caustics use the same caster edge and dedicated pass.
    mat = caster.active_material
    previous_shader = mat.node_tree.nodes.get('Glass BSDF')
    shader_output = next(n for n in mat.node_tree.nodes if n.type == 'OUTPUT_MATERIAL')
    mirror_shader = mat.node_tree.nodes.new('ShaderNodeBsdfAnisotropic')
    mirror_shader.inputs['Color'].default_value = (1, 1, 1, 1)
    mirror_shader.inputs['Roughness'].default_value = 0
    mat.node_tree.links.new(mirror_shader.outputs[0], shader_output.inputs['Surface'])
    reflected = case('reflective_caster')
    assert reflected['Caustics'].max() > 0
    mat.node_tree.links.new(previous_shader.outputs[0], shader_output.inputs['Surface'])

    # Growing the photon estimate cannot invalidate the native one: even the mirror's
    # caustic image is evaluated by the photon camera paths, with independent counts.
    bpy.ops.mesh.primitive_plane_add(size=6, location=(0, 1.5, 3), rotation=(math.pi / 2, 0, 0))
    mirror = bpy.context.object
    mirror.name = 'Camera Side Mirror'
    mirror.data.materials.append(material('Mirror', 'ShaderNodeBsdfAnisotropic', (1, 1, 1)))
    scene.camera.location = (0, -4, 3)
    scene.camera.rotation_euler = (Vector((0, 1.5, .65)) - scene.camera.location).to_track_quat('-Z', 'Y').to_euler()
    mirror_node = tree.nodes.new('LPENodeObject')
    item_input(mirror_node).default_value = mirror
    tree.links.new(receive.outputs['Total Light'], mirror_node.inputs['Light Path'])
    emit('MirrorCaustics', mirror_node.outputs['Glossy'])
    c.sampling_pattern = 'TABULATED_SOBOL'
    c.auto_scrambling_distance = False
    c.scrambling_distance = 1.0
    c.photon_caustics_sampling_budget = 'INDEPENDENT'
    c.samples = c.photon_caustics_samples = 8
    low = case('mirror_native8_photon8')
    c.photon_caustics_samples = 64
    high = case('mirror_native8_photon64')
    close('new_photons_do_not_modify_native', ordinary(high), ordinary(low))
    mask = primary_mirror_mask(scene, mirror).reshape(48, 48)
    assert mask.any() and high['Caustics'][mask].max() > 0
    assert high['LPE_MirrorCaustics'].max() > 0
    assert np.abs(high['Caustics'][mask] - low['Caustics'][mask]).sum() > 1e-5
    mirror_update = float(np.abs(high['LPE_MirrorCaustics'] - low['LPE_MirrorCaustics']).sum())
    assert mirror_update > 1e-5
    c.samples = 32
    more_native = case('mirror_native32_photon64')
    close('native_resampling_does_not_update_photon_reflections', more_native['Caustics'], high['Caustics'])
    report['checks']['mirror_pixel_count'] = int(mask.sum())
    report['checks']['mirror_lpe_update_from_new_photons'] = mirror_update

    # One interface or several, the caustic contribution belongs to its actual lamp.
    key = scene.objects['Caustic Light']
    fill = key.copy()
    fill.data = key.data.copy()
    scene.collection.objects.link(fill)
    key.data.color = (1, 0, 0)
    fill.data.color = (0, 1, 0)
    both = render(directory, 'two_caustic_sources')
    all_lights = both['LPE_OneCaustic']
    selected = both['LPE_SelectedCaustic']
    assert all_lights[..., 0].max() > .001 and all_lights[..., 1].max() > .001
    close('all_caustic_sources', all_lights, both['Caustics'])
    close('red_caustic_source', selected[..., 0], all_lights[..., 0])
    assert np.max(np.abs(selected[..., 1:])) < 1e-6

    solo_tree = bpy.data.node_groups.new('Only a caustic event', 'LPENodeTree')
    layer.lpe_node_tree = solo_tree
    event = solo_tree.nodes.new('LPENodeEvent')
    event.event = 'CAUSTICS'
    solo_output = solo_tree.nodes.new('LPENodeOutput')
    solo_output.path_items.new('CausticOnly')
    solo_tree.links.new(event.outputs[0], item_input(solo_output))
    solo = render(directory, 'only_caustic_event')
    close('unconnected_event_as_only_output', solo['LPE_CausticOnly'], solo['Caustics'])

    from cycles.translations import CONTEXT
    language = bpy.context.preferences.view.language
    translate = bpy.context.preferences.view.use_translate_interface
    bpy.context.preferences.view.language = 'zh_HANS'
    bpy.context.preferences.view.use_translate_interface = True
    assert bpy.app.translations.pgettext_iface('Caustics', CONTEXT) == '焦散'
    bpy.context.preferences.view.language = language
    bpy.context.preferences.view.use_translate_interface = translate
    assert receive.bl_rna.properties['shadow_caustics'].is_hidden
    report['passed'] = True
    save()
    print('CAUSTICS_CHANNEL_RESULT ' + json.dumps(report), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--baseline-dir', type=Path)
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
    run(parser.parse_args(sys.argv[sys.argv.index('--') + 1:]))
