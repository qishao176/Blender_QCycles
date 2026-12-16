# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: GPL-2.0-or-later

"""Transparent photon receiver crossings before and after specular transport.

Run inside Blender with --device CPU|CUDA|OPTIX --output-dir <dir>.
Enable --log cycles --log-level debug and redirect stdout/stderr to a single file.
Run this script with Python and --check-log <file> to verify detector allocations.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys
from types import SimpleNamespace


if '--check-log' in sys.argv:
    expected = {'serial_neutral': True, 'serial_ordinary_lpe_only': False,
                'serial_photon_lpe_only': True, 'serial_wildcard_lpe_only': True,
                'serial_global_total_only': False, 'serial_global_caustics_and_photon': True,
                'serial_combined_only': False}
    capacities = {name: [] for name in expected}
    case_name = None
    log = Path(sys.argv[sys.argv.index('--check-log') + 1])
    for line in log.read_text(encoding='utf-8', errors='replace').splitlines():
        if line.startswith('CROSSINGS_BEGIN '):
            case_name = line.split()[-1]
        elif case_name in expected and (match := re.search(r'receiver crossing slots (\d+)', line)):
            capacities[case_name].append(int(match[1]))
    for name, required in expected.items():
        assert capacities[name] and all((n > 0) == required for n in capacities[name]), capacities
    print('PASS receiver crossing allocations', capacities)
    sys.exit(0)

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_photon_motion_volume import setup
from cycles_sss_passes import read_passes, render

parser = argparse.ArgumentParser()
parser.add_argument('--device', default='CPU', choices=('CPU', 'CUDA', 'OPTIX'))
parser.add_argument('--output-dir', type=Path, required=True)
args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
device = args.device
folder = args.output_dir.resolve()
folder.mkdir(parents=True, exist_ok=True)
report = {'device': device, 'cases': {}, 'checks': {}}


def write():
    (folder / 'checks.json').write_text(json.dumps(report, indent=2), encoding='utf-8')


def check(name, actual, expected, tolerance):
    absolute_error = abs(actual - expected)
    report['checks'][name] = dict(actual=actual, expected=expected, tolerance=tolerance)
    write()
    assert absolute_error <= tolerance, (name, actual, expected, tolerance)


def case(name):
    print('CROSSINGS_BEGIN', name, flush=True)
    values = render(folder, name)
    output = {k: float(np.sum(v, dtype='float64')) for k, v in values.items()
              if k.startswith('LPE_') or k in ('Caustics', 'Combined')}
    report['cases'][name] = output
    write()
    print('CROSSINGS', name, output, flush=True)
    return output


def plane(name, z):
    bpy.ops.mesh.primitive_plane_add(size=22, location=(0, 0, z))
    obj = bpy.context.object
    obj.name = name
    obj.cycles.is_caustics_caster = False
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    obj.data.materials.append(mat)
    t = mat.node_tree
    t.nodes.clear()
    new = t.nodes.new
    link = t.links.new
    ordinary = new('ShaderNodeBsdfTransparent')
    detector = new('ShaderNodeAddShader')
    for port, typ in enumerate(('ShaderNodeBsdfDiffuse', 'ShaderNodeBsdfTranslucent')):
        n = new(typ)
        n.inputs['Color'].default_value = (1, 1, 1, 1)
        link(n.outputs[0], detector.inputs[port])
    mix = new('ShaderNodeMixShader')
    link(new('ShaderNodePhotonPath').outputs['Is Photon Receiver Evaluation'], mix.inputs[0])
    link(ordinary.outputs[0], mix.inputs[1])
    link(detector.outputs[0], mix.inputs[2])
    link(mix.outputs[0], new('ShaderNodeOutputMaterial').inputs['Surface'])
    return obj, ordinary.inputs['Color']


def test_scene():
    s, mirror, floor, lamp, t, _, out = setup(SimpleNamespace(device=device, samples=12, photons=16384))
    t.nodes.clear()
    src = t.nodes.new('LPENodeLight')
    item_input(src).default_value = lamp
    out = t.nodes.new('LPENodeOutput')
    out.path_items.clear()
    s.cycles.photon_caustics_scatter = s.cycles.photon_caustics_noise_strength = 0
    s.cycles.use_photon_adaptive_radius = s.cycles.use_photon_guiding = False
    s.cycles.use_photon_area_guiding = False
    s.cycles.photon_caustics_separate_sampling = False
    s.cycles.diffuse_bounces = 1
    s.cycles.photon_caustics_update_interval = 8
    s.render.use_compositing = False
    s.render.use_persistent_data = True
    return s, mirror, floor, lamp, t, src, out


def channel(t, src, out, name, obj, count=None):
    previous = src.outputs['Photon']
    if count is not None:
        event = t.nodes.new('LPENodeEvent')
        event.event, event.count = 'GLOSSY', count
        t.links.new(previous, event.inputs[0])
        previous = event.outputs[0]
    node = t.nodes.new('LPENodeObject')
    item_input(node).default_value = obj
    t.links.new(previous, node.inputs['Light Path'])
    out.path_items.new(name)
    t.links.new(node.outputs['Total Light'], item_input(out, len(out.path_items) - 1))
    assert not t.state_error, t.state_error


def ratio(a, b, key):
    assert b[key] > 1.0e-4, (key, b)
    return a[key] / b[key]


s, mirror, floor, lamp, t, src, out = test_scene()
s.camera.location.z = 3.05
first, color = plane('First Sheet', 3.25)
second, second_color = plane('Second Sheet', 3.5)
channel(t, src, out, 'First', first)
channel(t, src, out, 'Second', second)
channel(t, src, out, 'Floor', floor)
unit = case('serial_neutral')
for name in ('LPE_First', 'LPE_Second', 'LPE_Floor'):
    assert unit[name] > 1, (name, unit)

# Light at Z=3, ideal mirror at Z=0, then the two sheets at Z=3.25 and 3.5.
# Read the path at the second sheet, with the camera branch kept white in every case.
material_tree = second.active_material.node_tree
path_node = next(n for n in material_tree.nodes if n.bl_idname == 'ShaderNodePhotonPath')
filter_color = material_tree.nodes.new('ShaderNodeMixRGB')
filter_color.inputs[1].default_value = (1, 1, 1, 1)
material_tree.links.new(path_node.outputs['Is Photon Ray'], filter_color.inputs[0])
filter_link = material_tree.links.new(filter_color.outputs[0], second_color)
threshold = material_tree.nodes.new('ShaderNodeMath')
threshold.operation = 'GREATER_THAN'
material_tree.links.new(threshold.outputs[0], filter_color.inputs[2])
for output, minimum, expected in (
        ('Is Singular Ray', .5, 1),
        ('Reflection Length', 3.49, 1),
        ('Photon Ray Length', 6.49, 1),
        ('Transmission Length', .001, 0),
        ('Transmission Depth', .5, 0)):
    material_tree.links.new(path_node.outputs[output], threshold.inputs[0])
    threshold.inputs[1].default_value = minimum
    filtered = case('after_white_' + output.lower().replace(' ', '_'))
    check(output + ' after a white receiver', ratio(filtered, unit, 'LPE_Floor'), expected, .005)
ordinary_path = material_tree.nodes.new('ShaderNodeLightPath')
material_tree.links.new(ordinary_path.outputs['Transparent Depth'], threshold.inputs[0])
threshold.inputs[1].default_value = .5
crossed = case('transparent_depth_with_first_sheet')
check('first sheet consumes a transparent bounce', ratio(crossed, unit, 'LPE_Floor'), 1, .005)
first.hide_render = True
uncrossed = case('transparent_depth_without_first_sheet')
check('no prior transparent crossing', uncrossed['LPE_Floor'], 0, 1e-6)
first.hide_render = False
material_tree.links.remove(filter_link)

layer = bpy.context.view_layer
layer.cycles.use_pass_caustics = False
ordinary_tree = bpy.data.node_groups.new('Ordinary light only', 'LPENodeTree')
ordinary_light = ordinary_tree.nodes.new('LPENodeLight')
item_input(ordinary_light).default_value = lamp
ordinary_output = ordinary_tree.nodes.new('LPENodeOutput')
ordinary_output.path_items[0].name = 'Ordinary'
ordinary_tree.links.new(ordinary_light.outputs['Total Light'], item_input(ordinary_output))
layer.lpe_node_tree = ordinary_tree
ordinary = case('serial_ordinary_lpe_only')
assert ordinary['LPE_Ordinary'] > 1
check('ordinary LPE keeps physical caustics', ratio(ordinary, unit, 'Combined'), 1, .005)
layer.lpe_node_tree = t
explicit = case('serial_photon_lpe_only')
check('explicit photon LPE keeps receiver', ratio(explicit, unit, 'LPE_Second'), 1, .005)
wildcard_tree = bpy.data.node_groups.new('Caustics from every emitter', 'LPENodeTree')
wildcard = wildcard_tree.nodes.new('LPENodeEvent')
wildcard.event, wildcard.count = 'CAUSTICS', 1
wildcard_output = wildcard_tree.nodes.new('LPENodeOutput')
wildcard_output.path_items[0].name = 'Any'
wildcard_tree.links.new(wildcard.outputs[0], item_input(wildcard_output))
layer.lpe_node_tree = wildcard_tree
all_caustics = case('serial_wildcard_lpe_only')
check('unconnected caustic event measures every emitter',
      all_caustics['LPE_Any'] / unit['Caustics'], 1, .005)
global_light = wildcard_tree.nodes.new('LPENodeTotalLighting')
wildcard_tree.links.new(global_light.outputs['Total Light'], item_input(wildcard_output))
ordinary_global = case('serial_global_total_only')
for socket in ('Caustics', 'Photon'):
    wildcard_output.path_items.new(socket)
    wildcard_tree.links.new(global_light.outputs[socket],
                            item_input(wildcard_output, len(wildcard_output.path_items) - 1))
global_passes = case('serial_global_caustics_and_photon')
check('global total keeps its ordinary value alongside photon outputs',
      ratio(global_passes, ordinary_global, 'LPE_Any'), 1, .005)
for socket in ('Caustics', 'Photon'):
    check('global ' + socket + ' includes both transparent receivers',
          global_passes['LPE_' + socket] / unit['Caustics'], 1, .005)
layer.lpe_node_tree = None
combined_only = case('serial_combined_only')
assert set(combined_only) == {'Combined'}, combined_only
check('combined unchanged without measurement outputs', ratio(combined_only, unit, 'Combined'), 1, .005)
layer.lpe_node_tree = t
layer.cycles.use_pass_caustics = True
color.default_value = (.5, .5, .5, 1)
tint = case('serial_half')
check('first measures before its own attenuation', ratio(tint, unit, 'LPE_First'), 1, .03)
# Both the light and camera traverse First on the way to the second sheet and floor.
check('second preserves crossed color on light and camera paths', ratio(tint, unit, 'LPE_Second'), .25, .02)
check('physical endpoint still receives downstream flux', ratio(tint, unit, 'LPE_Floor'), .25, .02)

s, mirror, floor, lamp, t, src, out = test_scene()
s.camera.location.z = 3.8
sheet, color = plane('Sheet before mirror', 2)
channel(t, src, out, 'Floor', floor)
sheet.hide_render = True
open_path = case('before_caster_absent')
sheet.hide_render = False
white = case('before_caster_white')
color.default_value = (.5, .5, .5, 1)
half = case('before_caster_half')
check('unmarked card before sampled caster keeps physical focus', ratio(white, open_path, 'LPE_Floor'), 1, .025)
check('physical endpoint sees both crossings of one material', ratio(half, white, 'LPE_Floor'), .25, .02)

# A spot illuminates only the lower mirror. Returning light crosses a single sheet, reflects
# on the upper mirror, then crosses the very same sheet in the opposite direction.
s, lower, floor, lamp, t, src, out = test_scene()
floor.hide_render = True
lamp.data.type = 'SPOT'
lamp.data.spot_size = math.radians(50)
lamp.data.spot_blend = 0
lamp.rotation_euler = (0, 0, 0)
s.camera.location.z = 1
s.camera.data.ortho_scale = 1.4
upper = lower.copy()
upper.data = lower.data.copy()
s.collection.objects.link(upper)
upper.name = 'Return Mirror'
upper.location.z = 4
upper.rotation_euler.x = math.pi
# A camera path terminates at this mirror instead of returning to the sheet and faking a
# second light-side crossing. Primary and transparent camera hits see a black diffuse lobe.
upper.data.materials[0] = upper.data.materials[0].copy()
tree = upper.active_material.node_tree
outmat = next(n for n in tree.nodes if n.type == 'OUTPUT_MATERIAL')
glossy = outmat.inputs['Surface'].links[0].from_socket
cam_bsdf = tree.nodes.new('ShaderNodeBsdfDiffuse')
cam_bsdf.inputs['Color'].default_value = (0, 0, 0, 1)
mix = tree.nodes.new('ShaderNodeMixShader')
tree.links.new(tree.nodes.new('ShaderNodeLightPath').outputs['Is Camera Ray'], mix.inputs[0])
tree.links.new(glossy, mix.inputs[1])
tree.links.new(cam_bsdf.outputs[0], mix.inputs[2])
tree.links.new(mix.outputs[0], outmat.inputs['Surface'])
sheet, _ = plane('Two-direction crossing', 2)
channel(t, src, out, 'One', sheet, 1)
channel(t, src, out, 'Two', sheet, 2)
s.cycles.glossy_bounces = 1
one = case('return_limit_one')
s.cycles.glossy_bounces = 2
two = case('return_limit_two')
assert one['LPE_One'] > 1 and two['LPE_Two'] > 1, (one, two)
check('second crossing forbidden below bounce limit', one['LPE_Two'], 0, 1e-6)
check('adding second deposit preserves the first on the same light path', ratio(two, one, 'LPE_One'), 1, .03)
# With the physical receiver removed, the adaptive work list consists solely of crossings.
# Compare its full scene-linear image to an opaque receiver at exactly the same location.
s, lower, floor, lamp, t, src, out = test_scene()
floor.hide_render = True
s.camera.location.z = 3.1
surface, _ = plane('Adaptive receiver', 3.5)
channel(t, src, out, 'Sheet', surface)
tree = surface.active_material.node_tree
socket = next(node for node in tree.nodes if node.type == 'OUTPUT_MATERIAL').inputs['Surface']
sensor = socket.links[0].from_socket
diffuse = next(node for node in tree.nodes if node.type == 'BSDF_DIFFUSE').outputs[0]
c = s.cycles
c.use_photon_adaptive_radius = True
c.photon_caustics_footprint = 'DIFFERENTIAL'
c.photon_reconstruction_pilot_scale = 2
c.photon_adaptive_max_scale = 3
c.photon_reconstruction_filter = 'PATH_NORMAL'
c.use_photon_cell_statistics = c.use_photon_beam_continuity = True
c.use_photon_neighbor_selection = True
for method in ('LEGACY', 'REGIONAL', 'ANISOTROPIC', 'ELLIPSE_COVERAGE'):
    c.photon_reconstruction_method = method
    tree.links.new(sensor, socket)
    measured = case(method + '_crossing')
    tree.links.new(diffuse, socket)
    reference = case(method + '_physical')
    assert measured['LPE_Sheet'] > 1 and reference['LPE_Sheet'] > 1, (method, measured, reference)
    actual = read_passes(folder / (method + '_crossing.exr'))['LPE_Sheet']
    expected = read_passes(folder / (method + '_physical.exr'))['LPE_Sheet']
    relative_l1 = float(np.abs(actual - expected).sum(dtype='float64') / expected.sum(dtype='float64'))
    check(method + ' reconstructed image matches physical receiver', relative_l1, 0, .005)
# The camera-visible sheet is transparent. Its physical light-side branch may intentionally
# absorb every photon after the measurement.
s, mirror, floor, lamp, t, src, out = test_scene()
s.camera.location.z = 3.05
sheet, _ = plane('Photon-only stop', 3.25)
channel(t, src, out, 'Stop', sheet)
channel(t, src, out, 'Rear', floor)
mt = sheet.active_material.node_tree
surface = next(n for n in mt.nodes if n.type == 'OUTPUT_MATERIAL').inputs['Surface']
dedicated = surface.links[0].from_node
physical_select = mt.nodes.new('ShaderNodeMixShader')
path = next(n for n in mt.nodes if n.bl_idname == 'ShaderNodePhotonPath')
ordinary = dedicated.inputs[1].links[0].from_socket
filter_bsdf = mt.nodes.new('ShaderNodeBsdfTransparent')
diffuse = next(n for n in mt.nodes if n.type == 'BSDF_DIFFUSE')
mt.links.new(path.outputs['Is Photon Ray'], physical_select.inputs[0])
mt.links.new(ordinary, physical_select.inputs[1])
mt.links.new(filter_bsdf.outputs[0], physical_select.inputs[2])
mt.links.new(physical_select.outputs[0], dedicated.inputs[1])
clear = case('photon_only_clear')
filter_bsdf.inputs['Color'].default_value = (.5, .5, .5, 1)
half = case('photon_only_half')
filter_bsdf.inputs['Color'].default_value = (0, 0, 0, 1)
black = case('photon_only_black_transparent')
mt.links.new(diffuse.outputs[0], physical_select.inputs[2])
stop = case('photon_only_opaque')
for name, result in [('half', half), ('black', black), ('opaque', stop)]:
    check(name + ' light-side filter preserves measured incident flux',
          ratio(result, clear, 'LPE_Stop'), 1, 2e-5)
check('half light-side transmission halves downstream focus', ratio(half, clear, 'LPE_Rear'), .5, .003)
for name, result in [('black', black), ('opaque', stop)]:
    check(name + ' blocks the downstream caustic', result['LPE_Rear'], 0, 1e-6)

# A regular opaque surface seen by camera and light paths keeps exactly its ordinary contribution
# when the dedicated input is connected.
mt.links.new(diffuse.outputs[0], dedicated.inputs[1])
marked = case('marked_opaque_receiver')
mt.links.new(diffuse.outputs[0], surface)
plain = case('plain_opaque_receiver')
for name in ('LPE_Stop', 'Caustics', 'Combined'):
    check('marked opaque has one physical contribution ' + name, ratio(marked, plain, name), 1, 2e-5)
print('DETECTOR_CROSSINGS_OK', json.dumps(report['checks']), flush=True)
