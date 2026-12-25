# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Verify photons crossing smooth and rough Principled thin walls and LPE replay."""
import argparse
import json
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_photon_motion_volume import setup
from cycles_sss_passes import render
from cycles_lpe_passes import item_input

p = argparse.ArgumentParser()
p.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CPU')
p.add_argument('--output-dir', type=Path, required=True)
p.add_argument('--samples', type=int, default=256)
p.add_argument('--photons', type=int, default=16384)
p.add_argument('--baseline', action='store_true')
args = p.parse_args(sys.argv[sys.argv.index('--') + 1:])
args.output_dir.mkdir(parents=True, exist_ok=True)
scene, mirror, receiver, light, tree, caster, output = setup(args)
c = scene.cycles
c.photon_caustics_separate_sampling = False
c.photon_caustics_footprint = 'DIFFERENTIAL'
c.photon_caustics_noise_strength = c.photon_caustics_ellipse_noise_strength = 0
report = {'device': args.device, 'samples': args.samples, 'cases': {}, 'checks': {}}


def run(name):
    passes = render(args.output_dir, name)
    report['cases'][name] = {key: value.sum(axis=(0, 1), dtype=np.float64).tolist()
                             for key, value in passes.items()}
    (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return passes


def check(name, ok, value=None):
    report['checks'][name] = {'passed': bool(ok), 'value': value}
    (args.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    if not args.baseline:
        assert ok, (name, value)


base = run('mirror_reference')
# Between the mirror and emitter: photons must cross on their way to and from
# the focusing surface. The camera is above this sheet and sees the receiver.
bpy.ops.mesh.primitive_plane_add(size=20, location=(0, 0, .5))
sheet = bpy.context.object
sheet.name = 'Thin Wall'
sheet.cycles.is_caustics_caster = True
mat = bpy.data.materials.new('Thin Wall')
mat.cycles.caustics_reflective = mat.cycles.caustics_refractive = True
mat.use_nodes = True
bsdf = mat.node_tree.nodes.get('Principled BSDF')
bsdf.inputs['Base Color'].default_value = (1, 1, 1, 1)
bsdf.inputs['Transmission Weight'].default_value = 1
bsdf.inputs['Roughness'].default_value = 0
bsdf.inputs['IOR'].default_value = 1.5
bsdf.inputs['Thin Wall'].default_value = True
sheet.data.materials.append(mat)
source = next(n for n in tree.nodes if n.bl_idname == 'LPENodeLight')
before = tree.nodes.new('LPENodeObject')
after = tree.nodes.new('LPENodeObject')
receive = tree.nodes.new('LPENodeObject')
item_input(receive).default_value = receiver
item_input(before).default_value = item_input(after).default_value = sheet
tree.links.new(source.outputs['Photon'], before.inputs['Light Path'])
tree.links.new(before.outputs['Transparent'], caster.inputs['Light Path'])
tree.links.new(caster.outputs['Glossy'], after.inputs['Light Path'])
tree.links.new(after.outputs['Transparent'], receive.inputs['Light Path'])
tree.links.new(receive.outputs['Diffuse'], item_input(output))
output.path_items.new('AllPhotons')
tree.links.new(source.outputs['Photon'], item_input(output, 1))
smooth = run('smooth_thin_wall')
ratio = float(smooth['LPE_Caustic'].sum() / base['LPE_Caustic'].sum())
check('mirror_photons_cross_smooth_wall', .65 < ratio < 1.1, ratio)
check('transparent_lpe_history', np.allclose(smooth['Caustics'], smooth['LPE_AllPhotons'], rtol=5e-5, atol=2e-6))
# The selected light path crosses the same thin wall before and after the mirror.
bsdf.inputs['Transmission Weight'].default_value = .5
half = run('smooth_half_weight')
ratio = float(half['LPE_Caustic'].sum() / smooth['LPE_Caustic'].sum())
check('smooth_weight_per_crossing', abs(ratio - .25) < .002, ratio)
bsdf.inputs['Transmission Weight'].default_value = 1
# Test propagation through both rough interfaces.
bsdf.inputs['Roughness'].default_value = .15
tree.links.new(before.outputs['Transmission'], caster.inputs['Light Path'])
tree.links.new(after.outputs['Transmission'], receive.inputs['Light Path'])
rough = run('rough_thin_wall')
check('mirror_photons_cross_rough_wall', rough['LPE_Caustic'].sum() > base['LPE_Caustic'].sum() * .3)
bsdf.inputs['Transmission Weight'].default_value = .5
half = run('rough_half_weight')
ratio = float(half['LPE_Caustic'].sum() / rough['LPE_Caustic'].sum())
check('rough_weight_per_crossing', abs(ratio - .25) < .002, ratio)
bsdf.inputs['Transmission Weight'].default_value = 1
bsdf.inputs['Roughness'].default_value = 0
tree.links.new(before.outputs['Transparent'], caster.inputs['Light Path'])
tree.links.new(after.outputs['Transparent'], receive.inputs['Light Path'])
sheet.cycles.is_caustics_caster = False
disabled = run('object_not_caster')
check('caster_selection_enforced', disabled['LPE_Caustic'].sum() == 0)
sheet.cycles.is_caustics_caster = True
mat.cycles.caustics_refractive = False
disabled = run('material_refraction_disabled')
check('material_selection_enforced', disabled['LPE_Caustic'].sum() == 0)
mat.cycles.caustics_refractive = True
mirror.hide_render = True
# IOR=1 has no reflection/focusing at all. Straight passthrough must not
# generate LS+D deposits, even though the surface is selected as a caster.
bsdf.inputs['IOR'].default_value = 1
direct = run('only_straight_passthrough')
check('no_duplicate_direct_light', direct['Caustics'].sum() == 0 and direct['Combined'].sum() > 0)
mirror.hide_render = False
bsdf.inputs['IOR'].default_value = 1.5
bpy.ops.wm.save_as_mainfile(filepath=str(args.output_dir.resolve() / 'thin_wall_validation.blend'))
print('PHOTON_THIN_WALL_DONE', json.dumps(report['checks']), flush=True)
