# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Cell-query reconstruction: ownership, energy, repeatability and inactive modes."""
import argparse
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_photon_motion_volume import setup
from cycles_sss_passes import render
from cycles_lpe_passes import item_input


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CPU')
    p.add_argument('--output-dir', type=Path, required=True)
    a = p.parse_args(sys.argv[sys.argv.index('--') + 1:])
    a.output_dir.mkdir(parents=True, exist_ok=True)
    scene, caster, receiver, light, tree, caster_node, output = setup(SimpleNamespace(
        device=a.device, samples=64, photons=8192))
    c = scene.cycles
    scene.render.use_persistent_data = True
    c.photon_caustics_footprint = 'DIFFERENTIAL'
    c.photon_caustics_radius = .25
    c.photon_caustics_min_radius = .06
    c.photon_caustics_noise_strength = c.photon_caustics_ellipse_noise_strength = 0
    c.use_photon_adaptive_radius = True
    c.photon_adaptive_max_scale = 2
    c.photon_reconstruction_pilot_scale = 4
    c.photon_reconstruction_method = 'ELLIPSE_COVERAGE'
    c.use_photon_guiding = False
    assert c.use_photon_cell_statistics
    assert c.bl_rna.properties["use_photon_cell_statistics"].default
    report = dict(device=a.device, cases={}, checks={}, passed=False)

    def check(name, condition, value=True):
        report['checks'][name] = dict(passed=bool(condition), value=value)
        (a.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf8')
        assert condition, (name, value)

    def case(name, enabled):
        c.use_photon_cell_statistics = enabled
        started = time.perf_counter()
        images = render(a.output_dir, name)
        report['cases'][name] = dict(seconds=time.perf_counter()-started,
                                    flux=float(images['Caustics'].sum(dtype=np.float64)))
        check(name+'_finite', all(np.isfinite(v).all() for v in images.values()))
        check(name+'_positive', images['Caustics'].sum() > 0)
        check(name+'_lpe', np.allclose(images['Caustics'], images['LPE_Caustic'], rtol=2e-4, atol=2e-5))
        return images['Caustics']

    def close(name, x, y, tolerance=5e-5):
        error = float(np.abs(x-y).sum(dtype=np.float64)/max(y.sum(dtype=np.float64), 1e-15))
        check(name, error < tolerance, error)

    original = case('original', False)
    cells = case('cells', True)
    ratio = float(cells.sum()/original.sum())
    check('uniform_energy', .92 < ratio < 1.08, ratio)
    close('repeatability', case('cells_repeat', True), cells)
    light.data.energy *= 2
    close('power_linear', case('double_power', True), 2*cells)
    light.data.energy *= .5
    c.photon_reconstruction_filter = 'PATH_NORMAL'
    case('path_normal', True)
    c.use_photon_neighbor_selection = True
    case('selected_neighbors', True)
    c.use_photon_neighbor_selection = False
    c.use_photon_guiding = True
    case('emission_guiding', True)
    c.use_photon_guiding = False
    for prop, value, label in [('photon_adaptive_max_scale', 1, 'max_one'),
                               ('photon_reconstruction_pilot_scale', 1, 'pilot_one'),
                               ('photon_reconstruction_method', 'LEGACY', 'legacy')]:
        saved = getattr(c, prop)
        setattr(c, prop, value)
        base = case(label+'_off', False)
        close(label+'_identity', case(label+'_on', True), base)
        setattr(c, prop, saved)
    first = next(n for n in tree.nodes if n.bl_idname == 'LPENodeLight')
    other = light.copy()
    other.data = light.data.copy()
    scene.collection.objects.link(other)
    other.location.x += .6
    other.data.color = (.2, .4, 1)
    source = tree.nodes.new('LPENodeLight')
    item_input(source).default_value = other
    second = tree.nodes.new('LPENodeObject')
    item_input(second).default_value = caster
    tree.links.new(source.outputs['Total Light'], second.inputs['Light Path'])
    output.path_items.new('OtherLight')
    tree.links.new(second.outputs['Caustics'], item_input(output, 1))
    for i, (lamp, node) in enumerate(((light, first), (other, source))):
        name = 'CellLight'+str(i)
        bpy.context.view_layer.lightgroups.add(name=name)
        lamp.lightgroup = name
        output.path_items.new(name)
        tree.links.new(node.outputs['Total Light'], item_input(output, i+2))
    c.use_photon_cell_statistics = True
    images = render(a.output_dir, 'two_lights')
    close('lpe_partition', images['LPE_Caustic']+images['LPE_OtherLight'], images['Caustics'])
    for i in (0, 1):
        name = 'CellLight'+str(i)
        close(name+'_partition', images['LPE_'+name], images['Combined_'+name])
    from cycles.translations import CONTEXT
    bpy.context.preferences.view.language = 'zh_HANS'
    bpy.context.preferences.view.use_translate_interface = True
    for label, translated in (
            ('Cell Adaptive Neighborhood', '空间单元自适应邻域'),
            ('Compatibility Neighbor Selection', '兼容性邻域选择'),
            ('Neighbor Evaluations', '邻域求值数')):
        for context in (CONTEXT, '*'):
            check('chinese_' + label + '_' + context,
                  bpy.app.translations.pgettext_iface(label, context) == translated)
    from cycles.presets import AddPresetPhoton
    check('custom_preset', 'cycles.use_photon_cell_statistics' in AddPresetPhoton.preset_values)
    # Presets retain the default, while Fast disables adaptive ellipse reconstruction.
    import runpy
    presets = Path(__file__).resolve().parents[2] / 'scripts/presets/cycles/photon'
    for preset, adaptive in (('High_Precision', True), ('Fog', True), ('Fast', False)):
        runpy.run_path(str(presets / (preset + '.py')))
        check(preset + '_cell_default', c.use_photon_cell_statistics)
        check(preset + '_adaptive_default', c.use_photon_adaptive_radius == adaptive)
    report['passed'] = True
    (a.output_dir / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf8')
    print('PHOTON_CELLS_PASS', a.device, flush=True)


if __name__ == '__main__':
    main()
