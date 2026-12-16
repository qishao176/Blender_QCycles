# SPDX-License-Identifier: Apache-2.0
"""Frozen fixtures for the per-round VC scheduling comparison."""

import json
from pathlib import Path

import _cycles

from cycles_sparse_vc import render

BASE = Path(__file__).resolve().parents[3] / 'build/validation/sparse_vc'
MODES = {'plain': 0, 'every': 1905, 'fixed': 1906, 'random': 1907}
CASES = ('bounce', 'mirror', 'hole')
SEEDS = (41, 73, 107)


def setup(case, mode, folder):
    scene = render.setup(case, 'plain' if mode == 'plain' else 'vc', 96)
    source = BASE / 'guide_compare' / case / 'guide/guide.json'
    model = json.loads(source.read_text())
    assert model['rgba'][3] == .5 and model['effective_samples'] >= 16
    lamp = scene.objects['A Point']
    lamp.pass_index = MODES[mode]
    lamp.color = model['rgba']
    if mode != 'plain':
        module = BASE / 'schedule'
        assert (module / 'lib/kernel_optix_shader_raytrace.ptx.zst').exists()
        _cycles.init(str(module), str(folder), True)
    (folder / 'frozen.json').write_text(json.dumps(model, indent=2))
    return scene
