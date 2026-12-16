# SPDX-License-Identifier: Apache-2.0
"""Use the three saved lt_fg_pixel fixtures. Blender -b -P lt_lpe_phase.py -- CUDA."""
import json
from pathlib import Path
import sys

import _cycles
import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycles_sparse_vc.schedule import BASE, render
from cycles_lpe_state_limits import connect
from cycles_lpe_path_segment import select

backend = sys.argv[sys.argv.index('--') + 1]
root = BASE / 'fg_plus' / 'pixel' / 'cuda'
out = (Path(sys.argv[sys.argv.index('--output-dir') + 1]).resolve()
       if '--output-dir' in sys.argv else BASE / 'lt_phase' / backend)
out.mkdir(parents=True, exist_ok=True)
report = {}
for case in ('direct', 'mirror', 'glass'):
    bpy.ops.wm.open_mainfile(filepath=str(root / (case + '.blend')), load_ui=False)
    scene, layer = bpy.context.scene, bpy.context.view_layer
    render.set_device(scene, backend)
    c = scene.cycles
    assert c.caustics_method == 'LIGHT_TRACING' and c.light_tracing_reflections
    c.samples, c.seed, c.light_tracing_paths = 8, 41, 16384
    c.use_photon_guiding = c.use_adaptive_sampling = c.use_denoising = False
    scene.render.use_persistent_data = True
    tree = layer.lpe_node_tree
    output = next(n for n in tree.nodes if n.bl_idname == 'LPENodeOutput')
    lamp = scene.objects['A Point']
    connect(tree, output, 'PhotonOnly', select(tree, lamp, 'Photon', match='DEFAULT'))
    merge = tree.nodes.new('LPENodeMerge')
    for key in ('AFull', 'All'):
        socket = next(s for s in output.inputs if s.name == key)
        tree.links.new(socket.links[0].from_socket, merge.inputs[0])
    connect(tree, output, 'Overlapping', merge.outputs[0])
    c.tile_size = 32
    c.photon_caustics_separate_sampling = True
    c.photon_caustics_sampling_budget = 'INDEPENDENT'
    c.photon_caustics_samples = 5
    reference = None
    for order, tiled in [('SIMULTANEOUS', False), ('BEFORE', False), ('AFTER', False),
                         ('BEFORE', True), ('AFTER', True), ('SIMULTANEOUS', False)]:
        c.use_auto_tile, c.photon_cache_order = tiled, order
        status = _cycles.lpe_state_budget(tree.as_pointer(), scene.as_pointer(), layer.as_pointer())
        assert status['independent_light_tracing'] == (order != 'SIMULTANEOUS'), status
        assert not status['independent_photon'] and not status['exceeded'], status
        tag = f'{case}_{order}_{int(tiled)}'
        if tag in report:
            tag += '_restored'
        scene.render.filepath = str(out / (tag + '.exr'))
        assert 'FINISHED' in bpy.ops.render.render(write_still=True)
        image = render.read_passes(scene.render.filepath)
        caustics = image['Caustics']
        assert caustics.sum() > 0 and not image['LPE_PhotonOnly'].any()
        for selected in (image['LPE_R'] + image['LPE_T'], image['LPE_A'], image['LPE_All']):
            np.testing.assert_allclose(caustics, selected, atol=2e-6, rtol=1e-4)
        np.testing.assert_allclose(image['LPE_Overlapping'], image['LPE_AFull'], atol=2e-6, rtol=1e-4)
        if reference is None:
            reference = image
        errors = {}
        for key in ('Combined', 'Caustics', 'LPE_AFull', 'LPE_All', 'LPE_R', 'LPE_T'):
            errors[key] = float(np.max(np.abs(reference[key] - image[key])))
            np.testing.assert_allclose(reference[key], image[key], atol=2e-5, rtol=1e-4, err_msg=tag + key)
        report[tag] = dict(status=status, max_abs=errors, rgb=float(caustics.sum()))
        print('LT_PHASE', tag, report[tag]['rgb'], max(errors.values()), flush=True)
        (out / 'report.json').write_text(json.dumps(report, indent=2))
    # When the native program is empty, both tables begin at offset zero.
    # A dispatch must still replace the active count and the initial mask.
    c.photon_cache_order = 'BEFORE'
    tree.nodes.clear()
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    connect(tree, output, 'Only', tree.nodes.new('LPENodeTotalLighting').outputs['Caustics'])
    status = _cycles.lpe_state_budget(tree.as_pointer(), scene.as_pointer(), layer.as_pointer())
    assert status['render'][0] == 0 and status['light_tracing'][0] > 0, status
    for mode in ('only', 'empty'):
        if mode == 'empty':
            layer.lpe_node_tree = None
        scene.render.filepath = str(out / f'{case}_{mode}.exr')
        assert 'FINISHED' in bpy.ops.render.render(write_still=True)
        image = render.read_passes(scene.render.filepath)
        if mode == 'only':
            np.testing.assert_allclose(image['LPE_Only'], image['Caustics'], atol=2e-6, rtol=1e-4)
        for key in ('Combined', 'Caustics'):
            np.testing.assert_allclose(reference[key], image[key], atol=2e-5, rtol=1e-4)
        print('LT_PHASE_EDGE', case, mode, flush=True)
