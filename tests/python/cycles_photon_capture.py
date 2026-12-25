# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Render signed capture and nonnegative transmittance, including a physical crossing.

Run with Blender --factory-startup -b --python-exit-code 1 --python <script> --
  --device CPU|CUDA|OPTIX --output-dir <folder>
"""

import argparse
import json
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_photon_motion_volume import setup
from cycles_sss_passes import render


def run(args, *, method='PHOTON'):
    folder = args.output_dir
    folder.mkdir(parents=True, exist_ok=True)
    scene, mirror, rear, light, graph, _, out = setup(args)
    if method != 'PHOTON':
        scene.cycles.photon_caustics_footprint = method
    scene.cycles.photon_caustics_ellipse_noise_strength = 0
    if method == 'GAUSSIAN_SURFACE_DENSITY':
        scene.cycles.gaussian_surface_support = .18
        bpy.context.view_layer.cycles.use_pass_gaussian_surface = True
    # Isolate the mirror, then one receiver. Otherwise the diffuse rear also sees
    # the back of the detector on a longer camera path outside the two LPEs.
    light.data.cycles.max_bounces = 1
    scene.render.use_compositing = False
    scene.render.use_persistent_data = True
    scene.cycles.use_auto_tile = False
    scene.cycles.use_photon_cache = False
    scene.cycles.use_photon_adaptive_radius = False
    scene.cycles.use_photon_guiding = False
    scene.cycles.photon_caustics_noise_strength = 0
    mirror.visible_camera = False
    scene.camera.location.z = 3.05
    card = rear.copy()
    card.data = rear.data.copy()
    scene.collection.objects.link(card)
    card.location.z = 3.25
    card.cycles.is_caustics_caster = False
    card.active_material = rear.active_material.copy()
    tree = card.active_material.node_tree
    diffuse = next(n for n in tree.nodes if n.type == 'BSDF_DIFFUSE')
    surface = next(n for n in tree.nodes if n.type == 'OUTPUT_MATERIAL').inputs['Surface']
    transparent = tree.nodes.new('ShaderNodeBsdfTransparent')
    glass = tree.nodes.new('ShaderNodeBsdfGlass')
    glass.inputs['Roughness'].default_value = 0
    node = tree.nodes.new('ShaderNodePhotonCapture')
    assert [socket.name for socket in node.inputs] == [
        'Capture Gain', 'Transmission Gain', 'Refract Photons', 'Refraction Boost']
    capture, transmission, refract, boost = node.inputs
    assert not refract.default_value and boost.default_value == 0
    assert (capture.default_value, transmission.default_value) == (1, 0)
    transmission.default_value = -.25
    assert transmission.default_value == 0
    add = tree.nodes.new('ShaderNodeAddShader')
    tree.links.new(node.outputs['Shader'], add.inputs[1])
    path = tree.nodes.new('ShaderNodePhotonPath')
    assert 'Is Photon Receiver Evaluation' in path.outputs
    source = next(n for n in graph.nodes if n.bl_idname == 'LPENodeLight')
    out.path_items.clear()
    for i, (name, obj) in enumerate((('Card', card), ('Rear', rear))):
        select = graph.nodes.new('LPENodeObject')
        item_input(select).default_value = obj
        graph.links.new(source.outputs['Photon'], select.inputs['Light Path'])
        out.path_items.new(name)
        graph.links.new(select.outputs['Total Light'], item_input(out, i))
    out.path_items.new('Total')
    graph.links.new(source.outputs['Total Light'], item_input(out, 2))
    assert not graph.state_error, graph.state_error
    report = dict(device=args.device, samples=args.samples, photons=args.photons, cases={}, checks={})

    def save():
        (folder / 'capture.json').write_text(json.dumps(report, indent=2), encoding='utf-8')

    def case(name, shader, c=1, t=0, connected=True):
        capture.default_value, transmission.default_value = c, t
        assert (capture.default_value, transmission.default_value) == (c, t)
        tree.links.new(shader.outputs[0], add.inputs[0])
        tree.links.new((add if connected else shader).outputs[0], surface)
        if name == 'transparent_unit' and method == 'GAUSSIAN_SURFACE_DENSITY':
            bpy.ops.wm.save_as_mainfile(filepath=str(folder / 'transparent_receiver.blend'), copy=True)
        image = render(folder, name)
        report['cases'][name] = {k: float(v.sum(dtype=np.float64)) for k, v in image.items()
                                 if k in ('LPE_Card', 'LPE_Rear', 'Caustics', 'Combined', 'LPE_Total')}
        save()
        print('CAPTURE', name, report['cases'][name], flush=True)
        return image

    def match(name, actual, expected):
        error = float(np.abs(actual - expected).sum(dtype=np.float64) /
                      max(np.abs(expected).sum(dtype=np.float64), 1.0))
        report['checks'][name] = error
        save()
        assert error < .0005, (name, error)

    # Light at z=3, ideal mirror at z=0, card at z=3.25, rear at z=4.
    unit = case('transparent_unit', transparent, 1, 1)
    assert min(unit['LPE_Card'].sum(), unit['LPE_Rear'].sum()) > 1
    match('measurement_once', unit['Caustics'], unit['LPE_Card'] + unit['LPE_Rear'])
    if method == 'GAUSSIAN_SURFACE_DENSITY':
        match('radiance_includes_crossing', unit['Gaussian Radiance'], unit['Caustics'])
        assert unit['Gaussian Surface Density'].max() > 0
        assert 0 < unit['Gaussian Confidence'].max() <= 1.0001
        assert unit['Gaussian Query'].max() == 1
        assert unit['Gaussian Invalid Cache'].max() == 0
    for name, c, t, through in (('defaults', 1, 0, 0), ('boost', 2, .5, .5),
                                 ('signed', -.5, 1.25, 1.25), ('zero', 0, 1, 1),
                                 ('over_one', 1, 1.5, 1.5)):
        image = case(name, transparent, c, t)
        match(name + '_capture', image['LPE_Card'], unit['LPE_Card'] * c)
        match(name + '_transmission', image['LPE_Rear'], unit['LPE_Rear'] * through)
        # The detector is additive in Beauty even for negative capture gain.
        expected = (unit['Combined'] - unit['Caustics'] +
                    unit['LPE_Card'] * c + unit['LPE_Rear'] * through)
        match(name + '_beauty_once', image['Combined'], expected)
        match(name + '_total_light', image['LPE_Total'], image['Combined'])
        match(name + '_caustics', image['Caustics'], image['LPE_Card'] + image['LPE_Rear'])
    # Force a varying input through the shader, bypassing the socket's unsigned UI range.
    scale = tree.nodes.new('ShaderNodeMath')
    scale.operation = 'MULTIPLY'
    tree.links.new(path.outputs['Is Photon Ray'], scale.inputs[0])
    link = tree.links.new(scale.outputs[0], transmission)
    for name, value in (('negative', -.25), ('partial', .25), ('amplify', 2.0)):
        scale.inputs[1].default_value = value
        image = case('linked_' + name, transparent, 1, 1)
        match('linked_' + name + '_capture', image['LPE_Card'], unit['LPE_Card'])
        match('linked_' + name + '_rear', image['LPE_Rear'], unit['LPE_Rear'] * max(value, 0))
    tree.links.remove(link)
    glass_image = case('glass_unit', glass, 1, 1)
    match('glass_measurement', glass_image['LPE_Card'], unit['LPE_Card'])
    # An explicit measurement also works on rough glass and can stop the light path.
    glass.inputs['Roughness'].default_value = .5
    manual = case('rough_glass_explicit', glass, 2, 0)
    match('rough_glass_explicit_energy', manual['LPE_Card'], unit['LPE_Card'] * 2)
    match('rough_glass_explicit_stop', manual['LPE_Rear'], np.zeros_like(unit['LPE_Rear']))
    match('rough_glass_measurement_once', manual['Caustics'], manual['LPE_Card'])

    # The light path crosses the card twice, before and after the mirror.
    # Only the second crossing has a caustic prefix.
    card.location.z = 2.0
    twice = case('cross_two_times', transparent, 1, .5)
    match('transmission_squared', twice['LPE_Rear'], unit['LPE_Rear'] * .25)
    card.location.z = 3.25

    # On ordinary receivers a continuing capture owns its own storage, but
    # still writes physical radiance exactly once, even without auxiliary passes.
    plain = case('ordinary', diffuse, connected=False)
    assert plain['LPE_Card'].sum() > 1
    for name, t in (('opaque_stop', 0), ('opaque_continue', 1)):
        image = case(name, diffuse, 1, t)
        for key in ('Combined', 'Caustics', 'LPE_Card'):
            match(name + '_' + key, image[key], plain[key])
    boost = case('opaque_boost', diffuse, 2, 1)
    match('boost_once', boost['Caustics'], plain['Caustics'] * 2)
    match('ordinary_unchanged', boost['Combined'] - boost['Caustics'],
          plain['Combined'] - plain['Caustics'])
    layer = bpy.context.view_layer
    layer.cycles.use_pass_caustics = False
    if method == 'GAUSSIAN_SURFACE_DENSITY':
        layer.cycles.use_pass_gaussian_surface = False
    layer.lpe_node_tree = None
    link = tree.links.new(path.outputs['Is Photon Ray'], transmission)
    linked = case('combined_only_linked', diffuse, 2, 0)
    match('light_side_socket_only', linked['Combined'], boost['Combined'])
    tree.links.remove(link)
    # Without a Caustics or LPE consumer the same signed crossing must still be
    # present in Combined. A zero-gain control measures the native light exactly.
    combined = case('transparent_combined_only', transparent, 1, 1)
    control = case('transparent_zero_gain', transparent, 0, 1)
    match('transparent_no_passes', combined['Combined'], unit['Combined'])
    match('transparent_delta', combined['Combined'] - control['Combined'], unit['LPE_Card'])
    negative = case('transparent_negative_only', transparent, -.5, 1)
    match('transparent_signed_delta', negative['Combined'] - control['Combined'], -.5 * unit['LPE_Card'])
    print('PHOTON_CAPTURE_PASSED', args.device, len(report['checks']), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--samples', type=int, default=8)
    parser.add_argument('--photons', type=int, default=8192)
    parser.add_argument('--footprint', choices=('FIXED', 'DIFFERENTIAL', 'GAUSSIAN_SURFACE_DENSITY'),
                        default='FIXED')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    run(args, method=args.footprint)
