# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Run with the source blend loaded; compare installed presets without saving it."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import bpy
from cycles.presets import AddPresetPhoton

p = argparse.ArgumentParser()
p.add_argument('--output-dir', type=Path, required=True)
a = p.parse_args(sys.argv[sys.argv.index('--') + 1:])
a.output_dir.mkdir(parents=True, exist_ok=True)
source = Path(bpy.data.filepath)
digest = hashlib.sha256(source.read_bytes()).hexdigest()
s = bpy.context.scene
c = s.cycles
keys = [value.split('.')[1] for value in AddPresetPhoton.preset_values]
# Fields absent from bundled presets (e.g. hardware-specific SER) retain their settings.
expected = {key: c.bl_rna.properties[key].default for key in keys}
expected.update(
    photon_caustics_update_interval=1, use_photon_query_index=True,
    photon_caustics_separate_sampling=True, photon_caustics_sampling_budget='INDEPENDENT',
    photon_caustics_samples=512, gaussian_surface_support=0.05,
    use_photon_denoising=True, photon_denoising_method='OPTIX', use_photon_pass_denoising=True,
    use_photon_spectral_differentials=True, photon_caustics_min_radius=.005,
    photon_caustics_gather_max=0, photon_caustics_roughness_spread=1.0,
    photon_caustics_scatter=0.0, photon_caustics_differential_scatter=0.0,
    photon_caustics_noise_strength=0.0, photon_caustics_ellipse_noise_strength=0.0,
    photon_adaptive_neighbors=16, photon_adaptive_max_scale=2.0,
    photon_reconstruction_method='ELLIPSE_COVERAGE', photon_reconstruction_pilot_scale=4.0,
    use_photon_cell_statistics=True, use_photon_neural_bandwidth=False,
    photon_reconstruction_filter='LEGACY', photon_reconstruction_normal_angle=0.52359879,
    use_photon_beam_continuity=True, use_photon_gradient_guard=True, photon_gradient_strength=1.0,
    use_photon_guiding=True, use_photon_area_guiding=False)
assert c.bl_rna.properties['photon_denoising_method'].default == 'OPTIX'
assert not c.bl_rna.properties['use_photon_denoising'].default
unrelated = (c.samples, c.seed, c.max_bounces, c.device, c.photon_cache_order,
             s.render.resolution_x, s.render.resolution_y, s.render.resolution_percentage,
             bpy.context.view_layer.lpe_node_tree)
report = {'source': str(source), 'sha256': digest, 'presets': {}, 'passed': False}
for name in ('High_Precision', 'Fog', 'Fast'):
    for key in keys:
        setattr(c, key, c.bl_rna.properties[key].default)
    c.photon_denoising_method = 'RGB'
    path = next(Path(d)/(name+'.py') for d in bpy.utils.preset_paths('cycles/photon')
                if bpy.utils.is_path_builtin(d) and (Path(d)/(name+'.py')).exists())
    result = bpy.ops.script.execute_preset(filepath=str(path), menu_idname='CYCLES_PT_photon_presets')
    assert result == {'FINISHED'}, result
    fast, fog = name == 'Fast', name == 'Fog'
    goal = dict(expected, photon_caustics_count=16384 if fast else 65536,
                photon_caustics_footprint='DIFFERENTIAL' if fog else 'GAUSSIAN_SURFACE_DENSITY',
                gaussian_surface_neighbors=8 if fast else 16, use_photon_adaptive_radius=not fast,
                photon_caustics_radius=0.2 if fog else 0.02)
    actual = {key: getattr(c, key) for key in keys}
    assert actual.keys() == goal.keys()
    for key, want in goal.items():
        if isinstance(want, float):
            assert abs(actual[key] - want) < 1e-6, (name, key, want, actual[key])
        else:
            assert actual[key] == want, (name, key, want, actual[key])
    assert unrelated == (c.samples, c.seed, c.max_bounces, c.device, c.photon_cache_order,
                         s.render.resolution_x, s.render.resolution_y, s.render.resolution_percentage,
                         bpy.context.view_layer.lpe_node_tree)
    report['presets'][name] = actual
assert hasattr(bpy.types, 'CYCLES_PT_photon_presets')
assert hasattr(bpy.types.CYCLES_RENDER_PT_photon_footprint, 'draw_header_preset')
bpy.context.preferences.view.language = 'zh_HANS'
report['translations'] = {}
for name, want in [('High Precision', '高精度'), ('Fog', '雾气'), ('Fast', '快速')]:
    assert bpy.app.translations.pgettext_iface(name, 'CyclesPhotonCaustics') == want
for key in keys:
    prop = c.bl_rna.properties[key]
    for item in [prop] + (list(prop.enum_items) if prop.type == 'ENUM' else []):
        assert item.description.startswith('QCycles: '), key
        tip = bpy.app.translations.pgettext_tip(item.description)
        assert tip.startswith('QCycles: ') and tip != item.description, (key, tip)
assert not c.bl_rna.properties['samples'].description.startswith('QCycles: ')
for label in ('Photon Presets', 'Add Photon Preset', 'High Precision', 'Photon Denoiser',
              'Reconstruction Method', 'Local Scalar', 'Reconstruction Neighbors'):
    for context in ('*', 'CyclesPhotonCaustics'):
        text = bpy.app.translations.pgettext_iface(label, context)
        assert text != label and not any(x in text for x in ('实验', '原有', '原生')), (label, context, text)
        report['translations'][context+'/'+label] = text
assert hashlib.sha256(source.read_bytes()).hexdigest() == digest
report['passed'] = True
(a.output_dir/'presets.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
print('PHOTON_PRESETS_PASSED', len(keys), flush=True)
