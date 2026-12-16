# SPDX-License-Identifier: Apache-2.0
"""Local F12 regression. Input is the LT Suzanne copy. Never save over the fixture."""
from pathlib import Path
import sys
import time

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from glass_render import BASE, fixture, render
from cycles_lpe_path_segment import select, whole_event
from cycles_lpe_state_limits import connect

motion = 'ramp' if '--ramp' in sys.argv else 'uniform' if '--motion' in sys.argv else 'still'
out = BASE / 'light_tracing' / ('mirror_' + motion)
out.mkdir(exist_ok=True)
s = fixture('pt', motion, out)
c = s.cycles
c.caustics_method = 'LIGHT_TRACING'
c.samples, c.seed, c.light_tracing_paths = 128, 41, 128 * 72
c.use_auto_tile = False
c.time_limit = 0
lamp, glass, ground = (s.objects[n] for n in ('Light', 'Cube', 'Plane'))
mirror = next(obj for obj in s.objects if obj.name.startswith('Bézier'))
lamp.data.cycles.is_caustics_light = True
layer = bpy.context.view_layer
layer.cycles.use_pass_caustics = True
tree = bpy.data.node_groups.new('Light Tracing verification', 'LPENodeTree')
layer.lpe_node_tree = tree
output = tree.nodes.new('LPENodeOutput')
output.path_items.clear()
total = tree.nodes.new('LPENodeTotalLighting')
source = select(tree, lamp, 'Total Light')
caster = select(tree, glass, 'Caustics', source, match='CASTER')
receiver = select(tree, ground, 'Diffuse', caster)
reflected = select(tree, mirror, 'Glossy', receiver)
glossy = select(tree, ground, 'Glossy', caster)
all_ground = select(tree, ground, 'Total Light', select(tree, lamp, 'Total Light', match='DEFAULT'))
all_mirror = select(tree, mirror, 'Glossy', all_ground)
for name, socket in (
    ('LT', total.outputs['Caustics']),
    ('PhotonOnly', total.outputs['Photon']),
    ('LampLT', whole_event(tree, select(tree, lamp, 'Total Light', match='DEFAULT'), 'CAUSTICS')),
    ('DirectLT', receiver),
    ('MirrorLT', reflected),
    ('MirrorGloss', select(tree, mirror, 'Glossy', glossy)),
    ('DirectGloss', glossy),
    ('AllGround', whole_event(tree, all_ground, 'CAUSTICS')),
    ('AllMirror', whole_event(tree, all_mirror, 'CAUSTICS')),
    ('WrongLT', select(tree, mirror, 'Diffuse', receiver)),
):
    connect(tree, output, name, socket)
layer.update()
assert not tree.state_error, tree.state_error
print('LT_CONFIG', c.photon_caustics_radius, c.samples, c.light_tracing_paths, mirror.name, flush=True)


def frame(name, reflections, order, marked=True):
    c.light_tracing_reflections = reflections
    c.photon_cache_order = order
    lamp.data.cycles.is_caustics_light = marked
    layer.update()
    assert c.photon_cache_order == order
    path = out / (name + '.exr')
    s.render.filepath = str(path)
    t = time.perf_counter()
    bpy.ops.render.render(write_still=True)
    a = render.read_passes(path)
    print('LT_RESULT', name, round(time.perf_counter()-t, 3),
          {k: round(float(v.sum()), 7) for k, v in a.items()}, flush=True)
    for key in ('LPE_LT', 'LPE_LampLT'):
        np.testing.assert_allclose(a[key], a['Caustics'], atol=2e-5, rtol=3e-5)
    for key in ('LPE_PhotonOnly', 'LPE_WrongLT'):
        assert not a[key].any(), key
    return a


on = frame('before', True, 'BEFORE')
direct = frame('direct', False, 'BEFORE')
delta = on['Caustics'] - direct['Caustics']
norm = np.linalg.norm
print('LT_MIRROR', float(delta.sum()), float(delta.max()),
      'negative', float(delta.min()), 'mirror pixels', int((delta.mean(axis=-1) > 1e-5).sum()),
      flush=True)
# A wavelength converted to linear RGB can contain negative components.
# Test the actual lobe and path partition without clamping any of them.
assert delta.max() > .001
for expected, observed in ((delta, on['LPE_AllMirror']),
                           (direct['Caustics'], on['LPE_AllGround'])):
    print('PARTITION', float(observed.sum()), float(norm(expected-observed)/norm(expected)), flush=True)
    np.testing.assert_allclose(expected, observed, atol=3e-5, rtol=5e-5)
assert on['LPE_MirrorLT'].sum() > 0 and not direct['LPE_MirrorLT'].any()
np.testing.assert_allclose(on['Combined'] - direct['Combined'], delta, atol=5e-5, rtol=1e-4)
if motion == 'still':
    for order in ('AFTER', 'SIMULTANEOUS'):
        other = frame(order.lower(), True, order)
        for key in ('Combined', 'Caustics', 'LPE_DirectLT', 'LPE_MirrorLT'):
            np.testing.assert_allclose(on[key], other[key], atol=5e-5, rtol=1e-4)
    off = frame('unmarked', True, 'BEFORE', False)
    assert not off['Caustics'].any()
    np.testing.assert_allclose(off['Combined'] + on['Caustics'], on['Combined'], atol=5e-5, rtol=1e-4)
    reference = render.read_passes(out.parent / 'projection.exr')['Caustics']
    print('LT_REGRESSION', norm(reference-direct['Caustics'])/norm(reference), flush=True)
    np.testing.assert_allclose(reference, direct['Caustics'], atol=5e-5, rtol=1e-4)
print('LT_PASS', motion, flush=True)
