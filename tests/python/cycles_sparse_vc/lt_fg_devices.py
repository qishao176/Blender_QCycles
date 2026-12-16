# SPDX-License-Identifier: Apache-2.0
"""Run on the LT Suzanne fixture, once normally and once with CYCLES_PHOTON_TEST_DEVICES=2."""
import os
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from glass_render import BASE, fixture, render
from cycles_lpe_state_limits import connect

simulated = os.getenv('CYCLES_PHOTON_TEST_DEVICES') == '2'
assert os.getenv('QCYCLES_LT_FG') == 'gather'
root = BASE/'fg_plus'/'devices'
out = root/('sequential' if simulated else 'single')
out.mkdir(parents=True, exist_ok=True)
s = fixture('pt','still',out)
c = s.cycles
c.caustics_method = 'LIGHT_TRACING'
c.samples, c.seed, c.light_tracing_paths = 129, 41, 9216
c.time_limit = 0
c.use_gpu_guiding = c.use_auto_tile = False
c.light_tracing_reflections = True
c.photon_caustics_radius = .02
s.objects['Light'].data.cycles.is_caustics_light = True
s.objects['Plane'].cycles.is_caustics_receiver = False
layer = bpy.context.view_layer
layer.cycles.use_pass_caustics = True
tree = bpy.data.node_groups.new('Device test', 'LPENodeTree')
layer.lpe_node_tree = tree
output = tree.nodes.new('LPENodeOutput')
output.path_items.clear()
total = tree.nodes.new('LPENodeTotalLighting')
connect(tree,output,'LT',total.outputs['Caustics'])


def diff(a,b):
    return float(np.linalg.norm(a-b)/np.linalg.norm(b))


for guided in (False, True):
    c.use_photon_guiding = guided
    for order in ('BEFORE','SIMULTANEOUS','AFTER'):
        c.photon_cache_order = order
        layer.update()
        assert not tree.state_error
        name = f'g{int(guided)}_{order}.exr'
        s.render.filepath = str(out/name)
        bpy.ops.render.render(write_still=True)
        a = render.read_passes(s.render.filepath)
        ca = a['Caustics']
        assert ca.sum() > 0 and diff(ca,a['LPE_LT']) < 1e-5
        if order == 'BEFORE':
            first = a
        single = render.read_passes(root/'single'/name) if simulated else a
        pt = a['Combined']-ca
        pt_error = diff(pt,single['Combined']-single['Caustics'])
        print('DEVICE', simulated, guided, order, float(ca.sum()), diff(ca,first['Caustics']),
              diff(ca,single['Caustics']), pt_error, flush=True)
        assert diff(ca,first['Caustics']) < 1e-5
        assert pt_error < 1e-5
        if not guided:
            assert diff(ca,single['Caustics']) < 1e-5
print('DEVICES_OK',flush=True)
