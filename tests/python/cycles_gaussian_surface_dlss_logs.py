# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: Apache-2.0
"""Validate Cycles/NGX evidence separately from the EXR and IPR pixel checks.

python cycles_gaussian_surface_dlss_logs.py OUTPUT_DIR LOG --mode render|progressive|realtime
Use a Cycles --debug-cycles --log cycles --log-level debug log. The tests use
an emission interval of two. A nonempty preview alone is insufficient to pass.
"""

import argparse
import json
from pathlib import Path
import re


def observations(log, mode):
    calls = re.findall(r'DLSS RR (\w+) (\d+) spp (\d+x\d+) -> (\d+x\d+) result (\d+) reset (\d+)', log)
    assert calls and all(c[0] == mode and int(c[4]) == 1 for c in calls), calls
    return calls


def evidence(log, backend):
    builds = re.findall(r'(\w+) Gaussian surface build: generation (\d+), frame (\d+), round (\d+), '
                        r'records (\d+), crossings (\d+), bytes (\d+)', log)
    assert all(v[0].upper() == backend and int(v[4]) > 0 and int(v[6]) > 0 for v in builds), builds
    return builds


def render_log(folder, log):
    data = json.loads((folder / 'dlss.json').read_text(encoding='utf-8'))
    result = {}
    assert 'GAUSSIAN_DLSS_PASSED ' + data['device'] in log
    policy = re.findall(r'Caustic render policy DLSS (\d+) tiled (\d+) separate (\d+)', log)
    assert policy and all(row == ('1', '0', '0') for row in policy), policy
    launches = list(re.finditer(r'DLSS (still|animation) frame (\d+) samples (\d+) reuse (\d+) key ([^\n]*)', log))
    assert len(launches) == len(data['cases']), len(launches)
    for i, launch in enumerate(launches):
        mode, frame, spp, reuse, key = launch.groups()
        block = log[launch.end():launches[i + 1].start() if i + 1 < len(launches) else len(log)]
        if mode == 'animation':
            name = 'motion_%04d' % int(frame)
            assert f'DLSS animation observation frame {frame} reuse {reuse} camera samples {spp} ' in block
            assert ('/gaussian/' in key) == data['cases'][name]['gaussian'], (name, key)
            assert ('/far-origin' in key) == data['cases'][name]['far_origin'], (name, key)
        else:
            name = re.findall(r'GSD_DLSS_BEGIN (\w+)', log[:launch.start()])[-1]
        assert name not in result and (folder / (name + '.exr')).is_file()
        record = data['cases'][name]
        keep = record.get('expected_reuse', False)
        assert bool(int(reuse)) == keep and int(spp) == data['next' if keep else 'first'], (name, launch.groups())
        calls = observations(block, 'progressive')
        assert 'DLSS temporal Combined published after Film merge' in block, name
        steps = re.findall(r'DLSS temporal spp (\d+)/(\d+) calls (\d+) joint (\d+) resident \d+ '
                           r'readback \d+ history (\w+)', block)
        expected = [(str(j), spp, str(j), str(int(record['joint'])),
                     'sample' if j > 1 else 'frame' if keep else 'reset') for j in range(1, int(spp) + 1)]
        assert steps == expected, (name, steps, expected)
        assert len(calls) >= len(steps)
        assert all((a[2] != a[3]) == (record.get('density_percent', 100) < 100) for a in calls)
        builds = evidence(block, data['device'])
        if record['gaussian']:
            assert [int(b[3]) for b in builds] == list(range((int(spp) + 1) // 2)), (name, builds)
            assert {b[2] for b in builds} == {frame}
            if name.startswith('meter'):
                assert all((int(v[5]) > 0) == (name != 'meter_zero') for v in builds), (name, builds)
        else:
            assert not builds, name
        result[name] = dict(spp=int(spp), reused=keep, key=key, calls=len(calls), temporal=len(steps),
                            input=calls[0][2], output=calls[0][3], history=[v[-1] for v in steps],
                            generations=[int(b[1]) for b in builds])
        if 'DLSS joint photon input spp ' in log:
            rows = re.findall(r'DLSS joint photon input spp (\d+) observation (\S+) '
                              r'film (\S+) caustics (\S+)', block)
            assert [int(row[0]) for row in rows] == list(range(1, int(spp) + 1)), name
            # The diagnostic prints six significant digits.
            observed = sum(float(row[1]) for row in rows)
            film = float(rows[-1][2])
            assert abs(observed - film) < 2e-5 * max(abs(film), 1), (name, observed, film)
            result[name].update(observed=observed, caustics=float(rows[-1][3]))
    if 'meter_zero' in result and 'observed' in result['meter_zero']:
        # Only the detector gain changes. Its photon contribution must enter
        # the per-sample RR inputs, irrespective of secondary pass filtering.
        zero = result['meter_zero']
        for name in ('meter', 'meter_joint'):
            delta = result[name]['observed'] - zero['observed']
            expected = result[name]['caustics'] - zero['caustics']
            assert expected > 0 and abs(delta - expected) < .001 * expected, (name, delta, expected)
    return result


def ipr_log(folder, log, mode):
    data = json.loads((folder / 'I' / 'ipr.json').read_text(encoding='utf-8'))
    assert 'GAUSSIAN_VIEWPORT_PASSED ' + data['device'] in log and data['mode'] == mode
    result = {}
    for label, record in data['measurements'].items():
        block = log.split('GSD_BEGIN I ' + label + '\n', 1)[1].split('GSD_END I ' + label + ' ', 1)[0]
        calls = observations(block, mode)
        builds = evidence(block, data['device'])
        edit = label.removeprefix('repeat_')
        if edit in {'ellipse', 'fixed'}:
            assert not builds, (label, builds)
        else:
            assert builds and all(int(b[2]) == (2 if edit == 'frame' else 1) for b in builds)
            assert int(builds[-1][3]) == (record['state']['sample'] - 1) // 2
        if mode == 'progressive':
            assert all(v[5] == '1' for v in calls)
            pixels = int(re.findall(r'DLSS viewport test pixels (\d+)', block)[-1])
            assert (folder / 'I' / (label + '.rgba')).stat().st_size == pixels * 16
            assert record['display_vs_ngx']['relative_l1'] < .001
        else:
            reset = edit in {'initial', 'restart', 'wide', 'neighbors', 'ellipse', 'reenabled',
                             'precision_on', 'precision_off'}
            assert len(calls) >= 2 and bool(int(calls[0][5])) == reset, (label, calls)
            assert all(v[5] == '0' for v in calls[1:]), (label, calls)
        seeds = [int(v) for v in re.findall(r'sample interval 2, seed (\d+)', block)]
        assert seeds, label
        if label.startswith('repeat_') or label == 'restart':
            previous = result['initial' if label == 'restart' else edit]
            assert seeds == previous['seeds'], (label, seeds, previous['seeds'])
        result[label] = dict(calls=len(calls), reset=[int(v[5]) for v in calls], seeds=seeds,
                             input=calls[0][2], output=calls[0][3], builds=len(builds),
                             last_generation=int(builds[-1][1]) if builds else None)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('log', type=Path)
    parser.add_argument('--mode', choices=('render', 'progressive', 'realtime'), required=True)
    args = parser.parse_args()
    text = args.log.read_text(encoding='utf-8-sig', errors='replace')
    results = render_log(args.folder, text) if args.mode == 'render' else ipr_log(args.folder, text, args.mode)
    (args.folder / 'ngx.json').write_text(json.dumps(results, indent=2), encoding='utf-8')
    print('NGX_HISTORY_VERIFIED', args.mode, len(results), sum(v['calls'] for v in results.values()))
