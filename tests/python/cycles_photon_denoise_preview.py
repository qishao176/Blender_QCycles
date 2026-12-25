# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Exercise the actual photon preview callback without a window.

blender -b -t 6 --factory-startup --debug-cycles --python-exit-code 1 \
    -P tests/python/cycles_photon_denoise_preview.py -- OUT CPU
"""

import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cycles_dispersion_photon_reconstruction as test


def run(folder, device):
    folder.mkdir(parents=True, exist_ok=True)
    args = SimpleNamespace(device=device, output_dir=folder, resolution=65, threads=6,
                           samples=8, photons=8192, interval=1, seed=17, neighbors=16, support=.05)
    scene, _, _ = test.make_scene(args, 'groups', 'gaussian_cache')
    layer = bpy.context.view_layer
    c = scene.cycles
    c.denoiser = 'OPENIMAGEDENOISE'
    c.denoising_use_gpu = False
    c.photon_caustics_separate_sampling = False
    c.use_photon_cache = False
    stats = {}
    for name, order, tiles, filt, native, selected in (
            ('single', 'BEFORE', 2048, False, False, 'Combined'),
            ('multi', 'AFTER', 32, False, False, 'Combined'),
            ('single_filter', 'BEFORE', 2048, True, False, 'Combined'),
            ('no_tiles', 'BEFORE', 0, True, False, 'Combined'),
            ('after', 'AFTER', 0, True, False, 'Combined'),
            ('multi_filter', 'BEFORE', 32, True, False, 'Combined'),
            ('multi_after', 'AFTER', 32, True, False, 'Combined'),
            ('oidn', 'BEFORE', 2048, True, True, 'Combined'),
            ('oidn_after', 'AFTER', 32, True, True, 'Combined'),
            ('raw', 'BEFORE', 32, True, False, 'Noisy Image'),
            ('caustic', 'BEFORE', 32, True, False, 'Caustics'),
            ('lpe', 'BEFORE', 32, True, False, 'LPE_Key'),
            ('lg', 'BEFORE', 2048, True, False, 'Combined_Key'),
            ('diagnostics', 'BEFORE', 2048, True, False, 'Combined'),
            ('default_pass', 'AFTER', 2048, True, False, 'Combined'),
            ('budget', 'BEFORE', 2048, False, False, 'Combined'),
            ('budget_after', 'AFTER', 32, False, False, 'Combined')):
        c.use_auto_tile = c.use_photon_denoising = False
        c.photon_cache_order = 'SIMULTANEOUS' if order == 'BEFORE' else 'AFTER'
        c.use_auto_tile = bool(tiles)
        c.tile_size = tiles or 2048
        c.use_photon_denoising = c.use_photon_pass_denoising = filt
        c.use_denoising = native
        layer.cycles.use_pass_gaussian_surface = name == 'diagnostics'
        if name.startswith('budget'):
            c.photon_caustics_sampling_budget = 'INDEPENDENT'
            c.photon_caustics_samples = 5
        assert c.photon_cache_order == order
        layer.update_render_passes()
        layer.update()
        path = folder / (name + '.rgba')
        path.unlink(missing_ok=True)
        os.environ['CYCLES_PHOTON_TEST_PREVIEW_FILE'] = str(path)
        if name == 'default_pass':
            os.environ.pop('CYCLES_PHOTON_TEST_PREVIEW_PASS', None)
        else:
            os.environ['CYCLES_PHOTON_TEST_PREVIEW_PASS'] = selected
        p = test.render(args, scene, 'preview', name)
        if name == 'single':
            baseline = p
        elif name == 'single_filter':
            filtered = p
            assert test.g.max_error(filtered['Combined'], baseline['Combined']) > 1.e-4
        elif name == 'budget':
            independent = p
            assert test.g.max_error(p['Caustics'], baseline['Caustics']) > 1.e-4
        if name == 'diagnostics':
            assert p['Gaussian Query'].max() > 0 and p['Gaussian Support Count'].max() > 0
            np.testing.assert_allclose(p['Caustics'], filtered['Caustics'], atol=1.e-4)
        else:
            assert 'Gaussian Query' not in p and 'Gaussian Support Count' not in p
        # OIDN is applied after the last preview. Compare to the independently
        # rendered equivalent without OIDN, including the filtered photon term.
        target = filtered['Combined'] if native else p[selected]
        frame = np.fromfile(path, np.float32).reshape(args.resolution, args.resolution, 4)[::-1]
        rgb = frame[:, :, :3]
        ref = independent if name.startswith('budget') else (filtered if filt else baseline)
        stats[name] = dict(peak=float(np.abs(rgb).max()), alpha=float(frame[:, :, 3].mean()),
                           error=test.g.max_error(rgb, target), integral=float(rgb.sum()),
                           expected=float(target.sum()), order=order, tiles=tiles, filtered=filt,
                           final=None if native else test.g.max_error(p['Combined'], ref['Combined']))
        print('MEASURE', name, stats[name], flush=True)
        (folder / 'summary.json').write_text(json.dumps(stats, indent=2), encoding='utf8')
        assert stats[name]['peak'] > 0 and stats[name]['alpha'] > 0
        np.testing.assert_allclose(rgb, target, atol=1.e-4)
        if not native:
            np.testing.assert_allclose(p['Combined'], ref['Combined'], atol=1.e-4)
        if filt:
            np.testing.assert_allclose(p['Noisy Image'], baseline['Combined'], atol=1.e-4)


if __name__ == '__main__':
    output, device = sys.argv[sys.argv.index('--') + 1:]
    run(Path(output).resolve(), device)
