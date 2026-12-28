# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare CPU and CUDA in separate clean Blender processes on a CUDA-capable machine."""
from pathlib import Path
import argparse
import json
import subprocess
import sys
import tempfile
import numpy as np

root = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("blender", type=Path)
parser.add_argument("--package", type=Path, default=root/'win64/qx_motion_shapes.zip')
parser.add_argument("--compositor", choices=['CPU', 'GPU'], default='CPU')
args = parser.parse_args()


def compare(first, second):
    a = np.load(first)
    b = np.load(second)
    assert a.shape == b.shape and np.isfinite(a).all() and np.isfinite(b).all()
    d = np.abs(a - b)
    print('COMPARE', first.stem, 'max', float(d.max()), 'alpha', float(d[:, :, 3].max()), flush=True)
    if not np.allclose(a, b, rtol=2e-6, atol=2e-6):
        idx = np.unravel_index(np.argmax(d), d.shape)
        raise AssertionError((first.name, idx, a[idx], b[idx]))


def test(cases, size, modes):
    with tempfile.TemporaryDirectory(prefix='motion_compare_') as tmp:
        paths = []
        for mode in modes:
            out = Path(tmp)/mode
            cmd = [sys.executable, '-B', '-X', 'utf8', root/'benchmark_motion.py',
                   args.blender, args.package, out, '--mode', mode, '--compositor', args.compositor,
                   '--repeat', '1', '--cases', ','.join(cases), '--exr', '--size', size]
            result = subprocess.run(cmd, stderr=subprocess.STDOUT, stdout=subprocess.PIPE)
            if result.returncode:
                print(result.stdout.decode("utf8", "replace"))
                raise RuntimeError(mode + " Blender render failed")
            if mode == 'stock':
                rows = [json.loads(line) for line in (out/'results.jsonl').read_text('utf8').splitlines()]
                before, after = [r['status'] for r in rows]
                assert before['backend'] == 'CPU' and before['fallback'] == 'UNSUPPORTED', before
                assert after['backend'] == 'GPU' and not after['fallback'] and after['compilations'] == 1, after
                assert rows[0]['median']['calls'] == 2 and rows[1]['median']['calls'] == 1
                assert np.max(np.load(out/'dense.npy')[:, :, 0]) > .5
            paths.append(out)
        for effect in cases:
            compare(paths[0]/(effect+'.npy'), paths[1]/(effect+'.npy'))


cases = ['path', 'path1', 'path2', 'path_fx', 'path_fx1', 'path_fx2',
         'gradient_fill', 'gradient_stroke', 'fill', 'stroke', 'radial_fill',
         'radial_stroke', 'combine', 'combine1', 'combine2', 'combine3', 'repeater',
         'vector_stack', 'vector_stack1', 'vector_stack2', 'stroke_style', 'stroke_style1', 'stroke_style2',
         'sparse', 'empty', 'constant_mask0', 'constant_mask1', 'broadcast', 'multi_mask', 'style_light', 'style_relief']
test(cases, '511x311', ('cpu', 'gpu'))
relief = ['37.1_33.1_7.25_native', '17.5_0_0_native', '0.2_90_1_native', '11_-45_3_native',
          '7.25_176_5_override', '13.21_-91_1_override', '23_40_68_native',
          '3.14_-135.1_7_override', '100_180_0.25_override']
test([f'rel_{part}_{spec}' for spec in relief for part in range(3)], '263x147', ('cpu', 'gpu'))
test(['path', 'vector_curve', 'repeater', 'stroke_style', 'vector_stack'], '127x99', ('cpu', 'missing'))
test(['dense', 'vector_stack'], '131x57', ('cpu', 'stock'))
print('PASS CPU and CUDA EXR comparison, exact repeats and unavailable-device caching', args.compositor)
