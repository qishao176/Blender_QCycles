# SPDX-License-Identifier: GPL-2.0-or-later
"""Two serial dispersive prisms. Run in workspace Blender with -- CUDA or -- OPTIX."""
import json
from math import asin, atan, sin, tan
from pathlib import Path
import sys
from time import perf_counter
from types import SimpleNamespace

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycles_photon_receiver_prisms import prism
from cycles_photon_caustics import configure_scene
from cycles_lpe_path_segment import select, whole_event
from cycles_lpe_state_limits import connect
from cycles_sss_passes import render
from cycles_sparse_vc.schedule import BASE
from cycles_sparse_vc.render import material, mesh, quad

backend = sys.argv[sys.argv.index('--') + 1]
out = BASE / 'lt_phase' / 'prisms' / backend
out.mkdir(parents=True, exist_ok=True)
s, sun, floor = configure_scene(SimpleNamespace(
    device=backend, resolution=384, samples=16, light_type='SUN'))
bpy.data.objects.remove(s.objects['Glass Caster'], do_unlink=True)
r, c, layer = s.render, s.cycles, bpy.context.view_layer
r.resolution_y = 112
r.use_compositing = False
r.use_persistent_data = True
r.image_settings.media_type = 'MULTI_LAYER_IMAGE'
r.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
r.image_settings.color_depth = '32'
layer.cycles.use_pass_caustics = True
floor.cycles.is_caustics_receiver = False
lamp = s.objects['Caustic Light']
lamp.rotation_euler = (0, 0, 0)
sun.angle = 0
sun.energy = 16
c.caustics_method = 'LIGHT_TRACING'
c.caustics_reflective = False
c.diffuse_bounces = 1
c.max_bounces = 8
c.seed = 41
c.use_auto_tile = False
c.photon_caustics_separate_sampling = True
c.photon_caustics_sampling_budget = 'INDEPENDENT'
c.photon_cache_order = 'BEFORE'
c.photon_caustics_samples = 128
c.light_tracing_paths = 131072
c.light_tracing_reflections = False
c.use_photon_guiding = False
cam = s.camera
cam.data.type = 'PERSP'
cam.location = (-1.34, 0, 1.4)
cam.rotation_euler = (0, 0, 0)
cam.data.lens = cam.data.sensor_width * cam.location.z / 1.6
first = prism('Prism A', [(-.06, 3.14), (.06, 3.20), (-.06, 3.20)], 1.50, 8)
second = prism('Prism B', [(-.96, 1.65), (-.06, 1.85), (-.96, 1.85)], 1.57, 15)
for obj in (first, second):
    obj.visible_camera = True
# Admit only a narrow strip of collimated sunlight through A. B has no bypass illumination.
mesh('Aperture', [quad(-6, -.035, -6, 6, 3.6), quad(.035, 6, -6, 6, 3.6)],
     material('Absorber', (0, 0, 0), raytrace=False))
tree = bpy.data.node_groups.new('Four transmitted interfaces', 'LPENodeTree')
layer.lpe_node_tree = tree
output = tree.nodes.new('LPENodeOutput')
output.path_items.clear()
src = select(tree, lamp, 'Total Light', match='DEFAULT')
route = src
for obj in (first, first, second, second):
    route = select(tree, obj, 'Transmission', route, match='CASTER')
route = select(tree, floor, 'Diffuse', route)
connect(tree, output, 'AB', route)
connect(tree, output, 'Four', whole_event(tree, src, 'TRANSMISSION', 4))
connect(tree, output, 'Caustic', whole_event(tree, src, 'CAUSTICS'))
connect(tree, output, 'Total', src)
ordinary = whole_event(tree, src, 'CAUSTICS', 0)
connect(tree, output, 'Ordinary', ordinary)
connect(tree, output, 'NoGloss', whole_event(tree, ordinary, 'GLOSSY', 0))
connect(tree, output, 'NoTransmission', whole_event(tree, ordinary, 'TRANSMISSION', 0))
report = {}
for name, a, b in [('fixed', 0, 0), ('A', 1, 0), ('B', 0, 1), ('AB', 1, 1)]:
    for obj, scale in ((first, a), (second, b)):
        node = obj.active_material.node_tree.nodes['Principled BSDF']
        node.inputs['Transmission Dispersion Scale'].default_value = scale
    layer.update()
    if name == 'AB':
        r.filepath = '//AB.exr'
        bpy.ops.wm.save_as_mainfile(filepath=str(out / 'LT_prisms.blend'), copy=True, relative_remap=False)
    start = perf_counter()
    img = render(out, name)
    rgb = img['Caustics']
    profile = rgb.sum(axis=0, dtype=np.float64)
    centers = (profile * np.arange(profile.shape[0])[:, None]).sum(axis=0) / profile.sum(axis=0)
    errors = {k: float(np.max(abs(img[k]-rgb))) for k in ('LPE_AB', 'LPE_Four', 'LPE_Caustic')}
    errors['total'] = float(np.max(abs(img['Combined']-img['LPE_Total'])))
    errors['partition'] = float(np.max(abs(img['Combined']-rgb-img['LPE_Ordinary'])))
    row = report[name] = dict(seconds=perf_counter()-start, centers=centers.tolist(),
                              red_blue_px=float(centers[0]-centers[2]),
                              sums={k: float(v.sum(dtype=np.float64)) for k, v in img.items()},
                              max_error=errors)
    print('LT_PRISM', name, row, flush=True)
    (out / 'report.json').write_text(json.dumps(report, indent=2))
    r.image_settings.media_type = 'IMAGE'
    r.image_settings.file_format = 'PNG'
    r.image_settings.color_depth = '8'
    bpy.data.images['Render Result'].save_render(str(out / (name + '.png')), scene=s)
    r.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    r.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    r.image_settings.color_depth = '32'
for row in report.values():
    assert row['sums']['Caustics'] > 0
    assert max(row['max_error'].values()) < 1e-4, row
assert abs(report['fixed']['red_blue_px']) < .01
# Trace the axial ray through four planar interfaces independently of Cycles.
alpha, beta = atan(.5), atan(.2 / .9)
exit_a = asin(1.50 * sin(alpha)) - alpha
inside_b = asin(sin(exit_a) / 1.57)
entry_x = -(3.17 - 1.85) * tan(exit_a)
k = tan(beta) * tan(inside_b)
exit_x = (entry_x + .06 * k) / (1 - k)
exit_z = 1.85 + (exit_x + .06) * tan(beta)
floor_x = exit_x - exit_z * tan(asin(1.57 * sin(beta + inside_b)) - beta)
expected = (floor_x - cam.location.x) * r.resolution_x / 1.6 + (r.resolution_x - 1) / 2
assert abs(report['fixed']['centers'][0] - expected) < .25, expected
print('LT_PRISM_SNELL', expected, report['fixed']['centers'][0], flush=True)
assert report['AB']['red_blue_px'] > max(report['A']['red_blue_px'], report['B']['red_blue_px'])
assert min(report['A']['red_blue_px'], report['B']['red_blue_px']) > 1
