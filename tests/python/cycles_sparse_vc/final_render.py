# SPDX-License-Identifier: Apache-2.0
"""Final-render measurements on the shared perspective mirror proxy."""

import argparse
import ctypes as ct
import json
import math
import os
from pathlib import Path
import sys
import time

import _cycles
import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycles_sparse_vc.schedule import BASE, SEEDS, render
from cycles_sparse_vc.schedule_render import check

# Independent per-method ladders. Times and errors always come from the same call.
LADDERS = dict(photon=(132, 160, 256, 384, 640, 1024),
               guide=(4096, 8192, 16384, 24576, 40960),
               narrow=(160, 256, 384, 640), diagnostic=(8192, 16384, 32768),
               vcm=(256, 1024, 4096, 16384), plain=(524288,), guide_off=(512,), control=(512,))


def fixture(mode, out):
    scene_mode = {'vcm': 'plain', 'diagnostic': 'plain', 'narrow': 'photon'}.get(mode, mode)
    scene = render.setup('mirror', scene_mode, 96, compare_photons=True)
    from cycles.engine import vcm_fallback_reason, vcm_lpe_outputs, use_vcm
    c = scene.cycles
    if mode == 'narrow':
        c.photon_caustics_radius = .0125
    c.pixel_filter_type = 'BOX'
    scene.render.use_persistent_data = False
    if mode == 'vcm':
        c.integrator_method = 'VCM'
        c.vcm_paths_per_round = 96*96
        bpy.context.view_layer.update()
        print('ORTHO', vcm_fallback_reason(scene, bpy.context.view_layer), flush=True)
        assert not use_vcm(scene, bpy.context.view_layer)
    camera = scene.camera.data
    camera.type = 'PERSP'
    camera.lens = camera.sensor_width*(2.6 + math.hypot(1.4, 1.3))/.84
    bpy.context.view_layer.update()
    if mode == 'vcm':
        layer = bpy.context.view_layer
        print('PERSPECTIVE', vcm_fallback_reason(scene, layer), list(vcm_lpe_outputs(layer)), flush=True)
        assert use_vcm(scene, layer)
    if mode in ('guide', 'guide_off'):
        _cycles.init(str(BASE / 'guide'), str(out), True)
    return scene


def run(args, custom_scene=None):
    mode, out = args.mode, args.output.resolve()
    if (out.parent / 'PAUSE').exists():
        print('Paused before', mode, flush=True)
        return
    out.mkdir(exist_ok=True, parents=True)
    cuda = Path('C:/Program Files/NVIDIA GPU Computing Toolkit/CUDA/v12.9')
    paths = [os.add_dll_directory(str(cuda / p)) for p in ('bin', 'extras/CUPTI/lib64')]
    gpu = ct.CDLL(str(BASE / 'activity/gpu_activity.dll'))
    check(gpu.gpu_open())
    scene = custom_scene if custom_scene is not None else fixture(mode, out)
    lamp = scene.objects['A Point']

    def frame(name, seed, spp):
        if (out.parent / 'PAUSE').exists():
            print('Paused before', name, flush=True)
            raise SystemExit(0)
        scene.cycles.seed = seed
        scene.cycles.samples = spp
        path = out / (name + '.exr')
        scene.render.filepath = str(path)
        stats = (ct.c_uint64 * 6)()
        print('BEGIN', name, flush=True)
        check(gpu.gpu_begin())
        begin = time.time()
        start = time.perf_counter()
        bpy.ops.render.render(write_still=True)
        wall = time.perf_counter() - start
        check(gpu.gpu_end(stats))
        busy, compute, kernels, records, dropped, elapsed = stats
        print('ACTIVITY', name, list(stats), flush=True)
        assert 0 < compute <= busy <= elapsed and kernels and not dropped
        data = dict(samples=spp, seed=seed, begin=begin, wall=wall, gpu=busy/1e9, compute=compute/1e9,
                    kernels=kernels, records=records, dropped=dropped)
        path.with_suffix('.json').write_text(json.dumps(data, indent=2))
        print('RESULT', name, data, flush=True)
        return path

    try:
        startup = frame('startup', 41, 1)
        passes = render.read_passes(startup)
        print('OUTPUTS', sorted(passes), flush=True)
        if custom_scene is not None:
            assert 'LPE_Source' in passes
            for seed in args.seeds:
                for spp in args.samples:
                    frame(f'image_{seed}_{spp}', seed, spp)
            return
        assert 'LPE_Source' in passes and ('LPE_Rare' in passes) == (mode != 'vcm')
        seeds = [211, 353] if mode == 'plain' else args.seeds
        frozen = None
        for seed in seeds:
            if mode == 'guide':
                start = time.perf_counter()
                scene.render.resolution_x = scene.render.resolution_y = 256
                lamp.pass_index = 1904
                pilot = render.read_passes(frame(f'pilot_{seed}', 1009, 1))
                fit_start = time.perf_counter()
                model = render.fit_guide(pilot['Rays'], pilot['GuideWeight'])
                model['fit'] = time.perf_counter()-fit_start
                assert model['rgba'][3] == .5
                if frozen is None:
                    frozen = model['rgba']
                np.testing.assert_allclose(frozen, model['rgba'], atol=1e-6)
                lamp.color = frozen
                lamp.pass_index = 1903
                scene.render.resolution_x = scene.render.resolution_y = 96
                model['prepared'] = time.perf_counter()-start
                (out / f'fit_{seed}.json').write_text(json.dumps(model, indent=2))
            for spp in (args.samples or LADDERS[mode]):
                frame(f'image_{seed}_{spp}', seed, spp)
    finally:
        check(gpu.gpu_close())
        for p in paths:
            p.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=LADDERS)
    parser.add_argument('--seeds', nargs='+', type=int, default=SEEDS)
    parser.add_argument('--samples', nargs='+', type=int)
    parser.add_argument('--output', type=Path, required=True)
    run(parser.parse_args(sys.argv[sys.argv.index('--')+1:]))
