# SPDX-License-Identifier: Apache-2.0
"""Collect linear passes and CUDA kernel / copy activity on one OptiX device."""

import argparse
import ctypes as ct
import json
import os
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycles_sparse_vc.schedule import BASE, CASES, MODES, SEEDS, setup, render


def check(rc):
    if rc:
        raise RuntimeError(f'CUPTI error {rc}')


def run(args):
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    cuda = Path('C:/Program Files/NVIDIA GPU Computing Toolkit/CUDA/v12.9')
    paths = [os.add_dll_directory(str(cuda / p)) for p in ('bin', 'extras/CUPTI/lib64')]
    gpu = ct.CDLL(str(BASE / 'activity/gpu_activity.dll'))
    check(gpu.gpu_open())
    scene = setup(args.case, args.mode, out)

    def measure(name, n, seed):
        stats = (ct.c_uint64 * 6)()
        check(gpu.gpu_begin())
        passes = render.frame(scene, out, name, n, seed=seed)
        check(gpu.gpu_end(stats))
        busy, compute, kernels, records, lost, elapsed = stats
        print('GPU', name, list(stats), flush=True)
        assert 0 < compute <= busy <= elapsed and kernels and not lost, list(stats)
        file = out / (name + '.json')
        row = json.loads(file.read_text())
        minutes, seconds = row['metadata']['cycles.ViewLayer.render_time'].split(':')
        duration = int(minutes)*60 + float(seconds)
        fired = passes['Rays'][:, :, 0].astype(np.float64)*n
        count = round(float(fired.mean()))
        np.testing.assert_allclose(fired, count, rtol=1e-6)
        if args.mode == 'random':
            assert count % 4 == 0
        else:
            expect = {'plain': 0, 'every': n, 'fixed': (n//4)*4}[args.mode]
            assert count == expect, (name, count, expect)
        assert not passes['LPE_WrongEvent'].any() and not passes['LPE_Reverse'].any()
        for key in ('LPE_Material', 'LPE_Count'):
            np.testing.assert_allclose(passes[key], passes['LPE_Rare'], rtol=1e-5)
        row.update(gpu=busy/1e9, compute=compute/1e9, kernels=kernels, records=records,
                   dropped=lost, render_seconds=duration, emitted_per_pixel=count)
        file.write_text(json.dumps(row, indent=2))
        return duration

    try:
        render.frame(scene, out, 'warmup', 1)
        measure('first', 1, args.seeds[0])
        measure('four', 4, args.seeds[0])
        n = 8192
        t = measure('equal', n, args.seeds[0])
        if args.probe:
            return
        for seed in args.seeds:
            for attempt in range(3):
                # Complete whole four-sample blocks. Retry decisions use only
                # the measured render time, never image quality or hit counts.
                n = max(4, round(n / t)*4)
                t = measure(f'timed_{seed}_{attempt}', n, seed)
                if abs(t - 4) <= .07:
                    break
    finally:
        check(gpu.gpu_close())
        for p in paths:
            p.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('case', choices=CASES)
    parser.add_argument('mode', choices=MODES)
    parser.add_argument('--seeds', type=int, nargs='+', default=SEEDS)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--probe', action='store_true')
    run(parser.parse_args(sys.argv[sys.argv.index('--')+1:]))
