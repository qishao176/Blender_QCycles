# SPDX-License-Identifier: Apache-2.0
"""Launch Blender serially. Collect adapter-wide NVML memory samples on the host."""

import argparse
import ctypes as ct
from fractions import Fraction as F
from itertools import product
import json
import os
from pathlib import Path
import re
import subprocess
import time

HERE = Path(__file__).resolve().parent
BUILD = HERE.parents[2] / 'build'
BASE = BUILD / 'validation/sparse_vc'


def check_weights():
    base = [F(1, 8), F(3, 8), F(1, 2)]
    # Include a guide that never proposes the rare visible event and one
    # concentrated on it. The same full mixture is used on both sides of MIS.
    for alpha, guide in [(F(0), base), (F(1, 2), [0, 1, 0]), (F(7, 8), [1, 0, 0])]:
        q = [(1-alpha)*b + alpha*t for b, t in zip(base, guide)]
        assert sum(q) == 1 and min(q) > 0
        check_partition(q)
    print('Exact sparse VC + NEE enumeration passed', flush=True)


def check_partition(q):
    # Integrate a complete discrete analogue exactly, including failed generation.
    # One route is visible, one occluded, one missed. Scores cannot see occlusion.
    k = 4
    p = [F(3, 4), F(1, 4), F(0)]
    f = [F(7), F(0), F(0)]
    for g in [F(1, 4), F(1), F(1, 17)]:
        h = [(g*k*t)**2 for t in q]
        w = [a/(a+b*b) for a, b in zip(h, p)]
        nee = sum(t*(1-weight)*v/t for t, weight, v in zip(p, w, f) if t)
        for score in [[0, 0, 0], [1, 49, 0], [0, 10, 0]]:
            vc = F(0)
            for group in product(range(len(q)), repeat=k):
                mass = F(1)
                total = sum(score[j] for j in group)
                terms = F(0)
                for j in group:
                    mass *= q[j]
                    pmf = F(1, 8*k) + F(7*score[j], 8*total) if total else F(1, k)
                    terms += pmf * f[j] * w[j] / (g*k*pmf*q[j])
                vc += mass*g*terms
            assert vc + nee == sum(f)


def memory_reader():
    nvml = ct.WinDLL('nvml.dll')
    handle = ct.c_void_p()
    if nvml.nvmlInit_v2() or nvml.nvmlDeviceGetHandleByIndex_v2(0, ct.byref(handle)):
        raise RuntimeError('NVML device 0 unavailable')
    stats = (ct.c_ulonglong * 3)()

    def read():
        if nvml.nvmlDeviceGetMemoryInfo(handle, ct.byref(stats)):
            raise RuntimeError('NVML memory read failed')
        return stats[2] / 2**20
    return read


def run(case, mode, args, memory):
    folder = BASE / args.run / case / mode
    folder.mkdir(parents=True, exist_ok=False)
    env = os.environ.copy()
    for name in ['cycles', 'cuda', 'optix', 'extensions']:
        cache = BASE / 'cache' / name
        cache.mkdir(parents=True, exist_ok=True)
        key = 'BLENDER_USER_EXTENSIONS' if name == 'extensions' else name.upper() + '_CACHE_PATH'
        env[key] = str(cache)
    cmd = [BUILD / 'bin/Release/blender.exe', '-b', '--debug-cycles', '--log', '*',
           '--log-level', 'info', '--factory-startup', '-t', '4',
           '--python-exit-code', '1', '--python', HERE / 'render.py', '--', case, mode,
           '--output', folder, '--size', str(args.size)]
    if mode not in {'control', 'off', 'guide_off'}:
        # Avoid a very long final headless batch. These are 96x96 RTX 5070
        # calibration values at four seconds, never used for the references.
        limits = {('hole', 'pt'): 70000, ('hole', 'plain'): 65000,
                  ('mirror', 'pt'): 44000, ('mirror', 'vc'): 24200, ('mirror', 'photon'): 336}
        cap = args.cap or round(limits.get((case, mode), 1048576) * args.seconds/4)
        if args.auto_cap:
            cmd.append('--auto-cap')
            cap = args.cap or 1048576
        cmd.extend(['--seconds', str(args.seconds), '--cap', str(min(1048576, max(1, cap))),
                    '--seeds', *map(str, args.seeds)])
    if mode == 'plain' and args.reference:
        cmd.extend(['--reference', str(args.reference)])
    print('Running', case, mode, flush=True)
    readings = [(time.time(), memory())]
    with (folder / 'blender.log').open('wb') as log:
        process = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT)
        while process.poll() is None:
            readings.append((time.time(), memory()))
            time.sleep(.01)
    (folder / 'memory.json').write_text(json.dumps(readings))
    if process.returncode:
        raise RuntimeError(str(folder / 'blender.log'))
    log = (folder / 'blender.log').read_text(encoding='utf8', errors='replace')
    if mode in {'vc', 'off', 'control', 'guide', 'uniform', 'guide_off'}:
        variant = {'control': 'control', 'off': 'vc', 'vc': 'vc'}.get(mode, 'guide')
        module = BASE / variant / 'lib/kernel_optix_shader_raytrace.ptx.zst'
        loaded = [Path(p.strip()) for p in re.findall(r'Loading optional module from (.*)', log)
                  if p.strip().endswith(module.name)]
        assert loaded and all(p == module for p in loaded), loaded
    segments = {section.splitlines()[0].strip(): section for section in log.split('BEGIN ')[1:]}
    for file in sorted(folder.glob('*.json')):
        if file.stem in {'memory', 'guide'}:
            continue
        data = json.loads(file.read_text())
        section = segments[file.stem]
        assert 'RTX 5070 (OptiX)' in section
        section = section.split('Render Scheduler Summary')[-1]
        spp = int(re.search(r'Rendered (\d+) samples? in', section)[1])
        trace = float(re.search(r'Path Tracing\s+([\d.]+)', section)[1])
        assert 0 < spp <= data['requested'] and (data['budget'] or spp == data['requested'])
        rays = data['rays_per_spp']
        data.update(samples=spp, trace=trace, rays=None if rays is None else [round(v*spp) for v in rays])
        samples = [v for t, v in readings if data['begin'] <= t <= data['end']]
        data.update(peak_mib=max(samples, default=None), idle_mib=readings[0][1])
        file.write_text(json.dumps(data, indent=2))
        print(file.stem, round(data['wall'], 3), data['samples'], data['rays'],
              data['means']['Combined'], data['means']['LPE_Rare'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('run')
    parser.add_argument('--size', type=int, default=96)
    parser.add_argument('--seconds', type=float, default=4)
    parser.add_argument('--cap', type=int,
                        help='Limit the last headless batch using an earlier timing run')
    parser.add_argument('--auto-cap', action='store_true',
                        help='Estimate a sample ceiling from an independent calibration render')
    parser.add_argument('--seeds', nargs='+', type=int, default=[41, 73, 107])
    parser.add_argument('--reference', type=int, default=524288)
    parser.add_argument('--cases', nargs='+', default=['hole', 'mirror'])
    parser.add_argument('--modes', nargs='+', default=['pt', 'vc', 'plain', 'off', 'control', 'photon'])
    args = parser.parse_args()
    check_weights()
    read = memory_reader()
    for case in args.cases:
        for mode in args.modes:
            if mode != 'photon' or case == 'mirror':
                run(case, mode, args, read)
