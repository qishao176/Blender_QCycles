# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Independent LPE programs: >64 combined states, <=64 in each estimator."""
import argparse
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import bpy
import _cycles
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_photon_motion_volume import setup
from cycles_sss_passes import render
from cycles_lpe_passes import item_input


def main():
    from cycles.lpe_query import write_route
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CPU')
    parser.add_argument('--lt', action='store_true', help='Use the independent LT matcher')
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    args.output_dir.mkdir(parents=True, exist_ok=True)
    scene, mirror, receiver, light, tree, _, output = setup(SimpleNamespace(
        device=args.device, samples=8, photons=4096, volume_method='NULL'))
    scene.render.resolution_x = scene.render.resolution_y = 24
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_auto_tile = False
    if args.lt:
        assert args.device != 'CPU'
        scene.camera.data.type = 'PERSP'
        scene.cycles.caustics_method = 'LIGHT_TRACING'
        scene.cycles.light_tracing_paths = 16384
        scene.cycles.use_photon_guiding = False
    phase = 'light_tracing' if args.lt else 'photon'
    tree.nodes.clear()
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = light
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()

    def connect(name, socket):
        output.path_items.new(name)
        tree.links.new(socket, item_input(output, len(output.path_items) - 1))

    connect('Total', source.outputs['Total Light'])
    for i in range(40):
        node = tree.nodes.new('LPENodeObject')
        item_input(node).default_value = receiver
        tree.links.new(source.outputs['Total Light'], node.inputs['Light Path'])
        connect('Mask%02d' % i, node.outputs['Mask'])

    def add_caustic(i):
        node = tree.nodes.new('LPENodeObject')
        item_input(node).default_value = mirror
        tree.links.new(source.outputs['Total Light'], node.inputs['Light Path'])
        connect('Caustic%02d' % i, node.outputs['Caustics'])
        return node

    for i in range(21):
        last = add_caustic(i)
    report = dict(device=args.device, build_hash=bpy.app.build_hash.decode(),
                  combined_states=tree.state_count, checks={}, passed=False)
    assert tree.state_count > 64, tree.state_count

    def check(name, condition):
        report['checks'][name] = bool(condition)
        (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        assert condition, name

    reference = None
    # The last caustic selection fills the photon phase. Without it an additional query
    # route fits both phases, although their combined count remains over 64.
    scene.cycles.photon_cache_order = 'BEFORE'
    layer = bpy.context.view_layer
    row = {'path': [('LIGHT', light.name, '', 0, -1)], 'photon': False, 'total_light': True}
    original_nodes = set(tree.nodes)
    try:
        write_route(layer, row, False)
    except ValueError as error:
        assert 'budget' in str(error).lower(), str(error)
    else:
        raise AssertionError('Query should reject a definite 65th photon state')
    assert set(tree.nodes) == original_nodes
    link = last.outputs['Caustics'].links[0]
    destination = link.to_socket
    tree.links.remove(link)
    write_route(layer, row, False)
    phase_budget = _cycles.lpe_state_budget(tree.as_pointer(), scene.as_pointer(), layer.as_pointer())
    assert phase_budget['independent_' + phase] and not phase_budget['exceeded'], phase_budget
    assert phase_budget['render'][0] == 42 and phase_budget[phase][0] == 62, phase_budget
    assert tree.state_count > 64
    output.output_mode = 'ALWAYS'
    preview_budget = _cycles.lpe_state_budget(tree.as_pointer(), scene.as_pointer(), layer.as_pointer())
    assert not preview_budget['exceeded'] and preview_budget['viewport'][0] > 64, preview_budget
    output.output_mode = 'RENDER_ONLY'
    for node in set(tree.nodes) - original_nodes:
        tree.nodes.remove(node)
    tree.links.new(last.outputs['Caustics'], destination)
    report['full_budget'] = _cycles.lpe_state_budget(tree.as_pointer(), scene.as_pointer(), layer.as_pointer())
    for compact in (True, False):
        if args.lt:
            scene.cycles.photon_caustics_separate_sampling = compact
        else:
            scene.cycles.use_photon_cache = compact
        for order in ('BEFORE', 'AFTER'):
            scene.cycles.photon_cache_order = order
            label = order + '_' + str(compact)
            result = render(args.output_dir, label)
            check(label + '_positive', result['Caustics'].sum() > 0)
            check(label + '_total', np.allclose(result['LPE_Total'], result['Combined'],
                                               rtol=3e-4, atol=2e-5))
            for i in range(21):
                check(label + '_caustic%02d' % i,
                      np.allclose(result['LPE_Caustic%02d' % i], result['Caustics'],
                                  rtol=3e-4, atol=2e-5))
            if reference is None:
                reference = result
            else:
                for name in ('Combined', 'Caustics', 'LPE_Total', 'LPE_Mask00'):
                    check(label + '_' + name,
                          np.allclose(result[name], reference[name], rtol=3e-4, atol=2e-5))

    def reject(name, expected):
        try:
            bpy.ops.render.render()
        except RuntimeError as error:
            check(name, expected in str(error))
        else:
            raise AssertionError(name + ' unexpectedly rendered')

    scene.cycles.photon_cache_order = 'SIMULTANEOUS'
    reject('coupled_limit', 'limit is 64')
    scene.cycles.photon_cache_order = 'BEFORE'
    extra = add_caustic(21)
    reject(phase + '_limit', ('LT' if args.lt else 'photon') + ' phase requires 67')
    tree.use_extended_states = True
    budget = _cycles.lpe_state_budget(tree.as_pointer(), scene.as_pointer(), layer.as_pointer())
    check('extended_phase', budget['limit'] == 128 and budget[phase][0] == 67 and not budget['exceeded'])
    extended = render(args.output_dir, 'extended_phase')
    check('extended_positive', extended['Caustics'].sum() > 0)
    check('extended_terminal', np.allclose(extended['LPE_Caustic21'], extended['Caustics'],
                                           rtol=3e-4, atol=2e-5))
    tree.use_extended_states = False
    tree.nodes.remove(extra)
    output.path_items.remove(output.path_items[-1])
    extras = []
    for i in range(24):
        node = tree.nodes.new('LPENodeObject')
        item_input(node).default_value = receiver
        tree.links.new(source.outputs['Total Light'], node.inputs['Light Path'])
        connect('ExtraMask%02d' % i, node.outputs['Mask'])
        extras.append(node)
    reject('native_limit', 'native phase requires 65')
    for node in reversed(extras):
        tree.nodes.remove(node)
        output.path_items.remove(output.path_items[-1])
    recovered = render(args.output_dir, 'recovery')
    check('recovery', np.allclose(recovered['Caustics'], reference['Caustics'],
                                  rtol=3e-4, atol=2e-5))
    report['passed'] = True
    (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('Independent', phase, 'LPE budget checks passed', args.device, flush=True)


if __name__ == '__main__':
    main()
