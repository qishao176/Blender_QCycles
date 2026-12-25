# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Read linear floating point EXR passes in a background Blender process."""
import csv
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_gaussian_surface_density import read_passes, matched_radiance, image_errors, max_error

root = Path(sys.argv[sys.argv.index('--') + 1])
references = root.parent
matrix = sys.argv[sys.argv.index('--') + 2] if len(sys.argv) > sys.argv.index('--') + 2 else 'matrix'


def read(folder, case, method):
    return read_passes(root / folder / case / (method + '.exr'))


def compare(a, b):
    error = image_errors(a, b)
    a, b = a.astype(np.float64), b.astype(np.float64)
    error.update(max_absolute=max_error(a, b), actual_sum=float(a.sum()),
                 reference_sum=float(b.sum()), actual_peak=float(a.max()))
    if a.ndim == 3:
        # Linear working RGB. Use Euclidean error of signed RGB chromaticities
        # normalized by L1 on both sides, weighted by reference intensity.
        x, y = np.abs(a).sum(2), np.abs(b).sum(2)
        aa, bb = a / np.maximum(x[..., None], 1e-10), b / np.maximum(y[..., None], 1e-10)
        error.update(rgb_rmse=np.sqrt(((a-b)**2).mean((0,1))).tolist(),
                     rgb_sums=a.sum((0,1)).tolist(), reference_rgb=b.sum((0,1)).tolist(),
                     chroma_distance=float((np.linalg.norm(aa-bb, axis=2)*y).sum()/max(y.sum(),1e-10)),
                     empty_fraction=float((x < 1.e-8).mean()),
                     pt_empty_bright_fraction=float(((y < 1.e-8) & (x > max(1.e-6, .01*y.max()))).mean()))
    return error


def save(name, data):
    (root / (name + '.json')).write_text(json.dumps(data, indent=2, allow_nan=False), encoding='utf8')


def measurements():
    results, regressions, rows = {}, {}, []
    profile = json.loads((root / (matrix + '_vram.json')).read_text())['ranges']
    for folder in sorted((root / matrix).iterdir()):
        if not folder.is_dir():
            continue
        case = folder.name
        ref_dir = references / ('ptfine' if (references / 'ptfine' / case / 'pt.exr').exists() else 'ptall')
        meta_pt = json.loads((ref_dir / case / 'pt.json').read_text())
        assert meta_pt['samples'] == 65536 and meta_pt['method'] == 'PT'
        ref = read(ref_dir, case, 'pt')
        for f in sorted(folder.glob('*.json')):
            meta, method = json.loads(f.read_text()), f.stem
            key = case + '/' + method
            p = read(matrix, case, method)
            error = compare(matched_radiance(p), matched_radiance(ref))
            stats = profile[key]
            info = dict(seconds=meta['seconds'], cpu_seconds=meta['cpu_seconds'],
                        peak_mib=stats['peak_mib'], gpu_mean=stats['gpu_engine_mean_percent'],
                        gpu_peak=stats['gpu_engine_peak_percent'], gpu_samples=stats['gpu_engine_samples'])
            result = dict(info, matched=error, combined=compare(p['Combined'], ref['Combined']),
                          reference=meta_pt['file'], by_light={k: compare(p[k], ref[k]) for k in p
                          if k.startswith(('LPE_Matched', 'Combined_')) and k in ref})
            if method != 'pt':
                result['channels'] = {k: meta[k] for k in ('groups_max', 'lpe_max', 'total_max')}
                assert max(meta['groups_max'], meta['lpe_max']) < 1e-4
                if case == 'empty':
                    assert not p['Caustics'].any()
            if meta['photon_filter']:
                base = method.split('_')[0]
                control = root / 'cache' / case / (base + '_cache.exr')
                raw = read(matrix, case, base)
                same = read_passes(control)
                x, y = same['Caustics'], p['Caustics']
                result['filter'] = dict(
                    separate_control=str(control),
                    difference=compare(y, x), default_vs_noisy=compare(p['Noisy Image'], raw['Combined']),
                    noisy=compare(p['Noisy Image'], same['Combined']),
                    camera=compare(p['Combined'] - y, same['Combined'] - x),
                    empty_fill_fraction=float((~x.any(2) & y.any(2)).mean()),
                    missing_component_fill=float(((x == 0) & (y != 0)).mean()),
                    by_pass={k: compare(p[k], same[k]) for k in p if k in same and k.startswith(
                        ('lg_', 'LPE_', 'Caustics')) and p[k].ndim == 3})
                checks = result['filter']
                assert max(checks[k]['max_absolute'] for k in ('noisy', 'camera')) < 1.e-4, key
                assert checks['empty_fill_fraction'] == 0 and checks['missing_component_fill'] == 0, key
                if method.endswith('_rgb'):
                    assert abs(checks['difference']['energy_relative_error'] or 0) < 1.e-5, key
            if (references / 'baseline' / case / f.name).exists():
                old = read(references / 'baseline', case, method)
                assert set(old) == set(p)
                regressions[key] = {k: max_error(p[k], old[k]) for k in old}
            results[key] = result
            rows.append(dict(case=case, method=method, **info,
                             **{k: v for k, v in error.items() if not isinstance(v, list)}))
    save('metrics_' + matrix, results)
    save('regression_' + matrix, regressions)
    with (root / ('metrics_' + matrix + '.csv')).open('w', newline='', encoding='utf8') as out:
        writer = csv.DictWriter(out, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    assert len(rows) == 104 and len(regressions) == 16
    assert max(max(v.values()) for v in regressions.values()) < 1.e-4
    print('MATRIX', len(rows), 'regressions', len(regressions))


def filters(folder):
    shots = {x.stem:read(folder,'filter',x.stem) for x in (root/folder/'filter').glob('*.exr')}
    raw, only, channels = (shots[k] for k in ('raw','only','channels'))
    both, oidn = shots['both'], shots['oidn']
    r = dict(noisy={k:compare(v['Noisy Image'],raw['Combined']) for k,v in shots.items() if k!='raw'},
             order={k:compare(v['Combined'],both['Combined']) for k,v in shots.items()
                    if k in ('after','tiled','tiled_after','simultaneous','oidn')},
             raw_only=compare(only['Caustics'],raw['Caustics']),
             delta=compare(channels['Caustics'],raw['Caustics']),
             filtered_sum=compare(channels['Combined']-channels['Caustics'],raw['Combined']-raw['Caustics']),
             total_channels=compare(channels['Combined'],channels['Combined_Key']+channels['Combined_Fill']),
             channel_switch=compare(both['Combined'], oidn['Combined']),
             native_change=compare(both['Combined']-both['Caustics'],raw['Combined']-raw['Caustics']))
    x, y = raw['Caustics'], channels['Caustics']
    r['l1_energy_change'] = float(np.abs(y.astype(float)).sum()/np.abs(x.astype(float)).sum()-1)
    r['empty_fill_fraction'] = float((~x.any(2) & y.any(2)).mean())
    r['chroma_change_cross_product'] = float(np.linalg.norm(np.cross(x,y),axis=2).max())
    r['decomposition'] = {k:compare(v['Caustics'],v['LPE_Key']+v['LPE_Fill']) for k,v in shots.items()}
    r['unchanged_passes'] = {k: max_error(only[k], raw[k]) for k in raw
                             if k.startswith(('LPE_', 'lg_', 'Caustics', 'Combined_'))}
    assert max(r['unchanged_passes'].values()) < 1.e-4
    assert max(v['max_absolute'] for v in r['decomposition'].values()) < 1.e-4
    save(folder+'_analysis',r)
    assert max(r[k]['max_absolute'] for k in ('raw_only','filtered_sum','total_channels',
                                              'channel_switch'))<1e-4
    assert max(x['max_absolute'] for x in r['noisy'].values())<1e-4
    assert r['delta']['max_absolute']>1e-5 and r['empty_fill_fraction']==0
    assert r['native_change']['max_absolute']>1e-5
    assert max(v['relative_l1'] for v in r['order'].values())<1e-4


def temporal(folder):
    shots = {x.stem:read(folder,'rebuild',x.stem)['Caustics'] for x in (root/folder/'rebuild').glob('*.exr')}
    r = {k:compare(v,shots['base']) for k,v in shots.items()}
    r['shutter_repeat_error'] = compare(shots['shutter_repeat'],shots['shutter'])
    r['shutter_change'] = compare(shots['shutter'],shots['still'])
    save(folder+'_analysis',r)
    assert r['restored']['relative_l1'] < 1e-4 and r['shutter_repeat_error']['relative_l1']<1e-4
    assert abs(r['lamp']['energy_relative_error']+.5)<1e-4
    assert min(r[k]['relative_l1'] for k in ('abbe','ior','roughness','camera','glass','receiver'))>1e-3


if __name__ == '__main__':
    measurements()
    for folder in ('cpu_filters', 'filters'):
        filters(folder)
    temporal('rebuild')
    if (root / 'larger_tiles/filter/simultaneous.exr').exists():
        filters('larger_tiles')
    if (root / 'larger_ref/overlap/gaussian_cache.exr').exists():
        larger = {}
        for case in ('prism', 'groups', 'overlap'):
            high = read('larger_ref', case, 'gaussian_cache')
            raw = read('larger', case, 'gaussian_cache')
            for method in ('gaussian_cache', 'gaussian_rgb', 'gaussian_hue'):
                p = read('larger', case, method)
                larger[case + '/' + method] = dict(
                    reference=compare(matched_radiance(p), matched_radiance(high)),
                    signal=compare(p['Caustics'], raw['Caustics']))
                if method != 'gaussian_cache':
                    np.testing.assert_allclose(p['Noisy Image'], raw['Combined'], atol=1.e-4)
        save('larger_analysis', larger)
    devices = {}
    for backend in ('optix', 'cpu'):
        for case in ('prism', 'groups', 'overlap'):
            if not (root / backend / case / 'gaussian_rgb.exr').exists():
                continue
            denoised = read(backend, case, 'gaussian_rgb')['Caustics']
            raw = read(backend, case, 'gaussian')['Caustics']
            cuda = read(matrix, case, 'gaussian_rgb')['Caustics']
            stats = dict(cuda=compare(denoised, cuda), change=compare(denoised, raw))
            assert stats['change']['max_absolute'] > 1.e-5
            assert abs(stats['change']['energy_relative_error']) < 1.e-5
            devices[backend + '/' + case] = stats
    save('device_analysis', devices)
    print('PASS: RGB photon post-processing, channels, OIDN separation, cache, regression')
