# SPDX-License-Identifier: Apache-2.0
"""Run Blender -b Suzanne.blend -P this.py -- DIR reference, then render, then measure.

Use a fresh DIR to keep existing render sets. Other checks are 'plain', 'repeat' and 'mirror'.
Pass an optional second directory after 'measure' to reuse its reference files.
Use 'sweep' for shared 128/256/512 camera and caustic budgets.
Run 'measure_sweep' with the reference directory after it to measure completed seed sets.
For optional progressive IPR readbacks, run cycles_dlss_ipr_final.py with the same
TEST_DLSS_SEED, guiding, matched quality, and CYCLES_DLSS_TEST_VIEWPORT_SAMPLE=128.
Use DIR/ipr_<seed> as the viewport output folder, 128 samples, and 65% density.

Keep separate high-resolution references for LT and Photon. Uncertainty is measured
between independent render seeds, never between pixels or against a denoised image.
"""
from pathlib import Path
import json
import os
import sys
import time

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import read_passes

path, job, *shared = sys.argv[sys.argv.index('--') + 1:]
root = Path(path).resolve()
fixtures = Path(shared[0]).resolve() if shared else root
methods = ('LIGHT_TRACING', 'PHOTON')
seeds = (41, 67, 103, 177)
regions = {'full': (0, 0, 768, 432), 'floor': (200, 245, 417, 348),
           'mirror': (106, 103, 393, 211), 'glass': (477, 170, 644, 305)}


def render():
    prefs = bpy.context.preferences.addons['cycles'].preferences
    prefs.compute_device_type = 'OPTIX'
    prefs.refresh_devices()
    for d in prefs.devices:
        d.use = d.type == 'OPTIX' and '5070' in d.name
    assert sum(d.use for d in prefs.devices) == 1
    scene = bpy.context.scene
    r, c = scene.render, scene.cycles
    r.engine = 'CYCLES'
    r.use_compositing = r.use_sequencer = r.use_border = r.use_persistent_data = False
    r.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    r.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    r.image_settings.color_depth = '32'
    ref = job == 'reference'
    r.resolution_x, r.resolution_y = (1536, 864) if ref else (768, 432)
    r.resolution_percentage = 100
    c.device = 'GPU'
    c.caustics_reflective = c.caustics_refractive = c.light_tracing_reflections = True
    c.use_auto_tile = c.use_adaptive_sampling = c.use_animated_seed = False
    c.dlss_animation_first_samples = c.samples = c.photon_caustics_samples = 1024 if ref else 128
    c.use_photon_guiding = True
    c.photon_caustics_separate_sampling = True
    c.photon_caustics_sampling_budget = 'INDEPENDENT'
    c.photon_caustics_update_interval = 1
    c.photon_cache_order = 'BEFORE'
    c.photon_caustics_count = c.light_tracing_paths = 262144 if ref else 32768
    c.use_denoising = not ref
    c.denoiser, c.dlss_render_density = 'DLSS', 65
    c.dlss_denoise_passes = False
    bpy.context.view_layer.cycles.use_pass_caustics = True
    folder = root / job
    folder.mkdir(parents=True, exist_ok=True)
    if job == 'plain':
        # No user count pass, separate caustics, LPE or tiles to force a sample count.
        c.caustics_method = 'MNEE'
        c.caustics_reflective = c.caustics_refractive = False
        c.photon_caustics_separate_sampling = False
        c.samples, c.seed = 8, 41
        layer = bpy.context.view_layer
        layer.cycles.use_pass_caustics = layer.cycles.pass_debug_sample_count = False
        layer.lpe_node_tree = None
        for density in (65, 100):
            c.dlss_render_density = density
            r.filepath = str(folder / f'plain_{density}.exr')
            assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
            p = read_passes(r.filepath)
            assert p['Combined'].shape == (432, 768, 3)
            assert 'Caustics' not in p and 'Debug Sample Count' not in p
            assert np.any(p['Combined'] != p['Noisy Image'])
            print('PLAIN', density, p['Combined'].mean(), flush=True)
        return
    if job == 'sweep':
        # DLSS always shares the camera sample limit with caustics.
        c.time_limit = 0
        c.use_sample_subset = False
        c.use_photon_cache = False
        test_seeds = tuple(map(int, os.getenv('TEST_DLSS_SEEDS', '41,67,103,177').split(',')))
        budgets = tuple(map(int, os.getenv('TEST_DLSS_BUDGETS', '128,256,512').split(',')))
        for seed in test_seeds:
            for method in methods:
                c.caustics_method = method
                c.seed = seed
                for budget in budgets:
                    c.dlss_animation_first_samples = c.samples = c.photon_caustics_samples = budget
                    tag = f'{method}_{seed}_{budget}_dlss'
                    target = folder / (tag + '.exr')
                    if target.exists() and (folder / (tag + '.json')).exists():
                        continue
                    if target.exists():
                        raise FileExistsError(target)
                    r.filepath = str(target)
                    config = dict(tag=tag, camera=c.samples, budget=c.photon_caustics_samples,
                                  paths=c.light_tracing_paths if method == 'LIGHT_TRACING'
                                  else c.photon_caustics_count,
                                  seed=c.seed, density=c.dlss_render_density,
                                  order="SIMULTANEOUS", guiding=c.use_photon_guiding)
                    assert c.photon_caustics_separate_sampling
                    assert c.photon_caustics_sampling_budget == 'INDEPENDENT'
                    print('SWEEP BEGIN', json.dumps(config), flush=True)
                    wall, cpu = time.monotonic(), time.process_time()
                    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
                    config.update(wall=time.monotonic() - wall, cpu=time.process_time() - cpu)
                    p = read_passes(target)
                    assert p['Combined'].shape == (432, 768, 3)
                    assert p['Caustics'].mean() > 0 and np.any(p['Noisy Image'] != p['Combined'])
                    config.update(caustics_mean=float(p['Caustics'].mean()))
                    if seed == 41:
                        r.image_settings.media_type = 'IMAGE'
                        r.image_settings.file_format = 'PNG'
                        r.image_settings.color_depth = '8'
                        bpy.data.images['Render Result'].save_render(str(target.with_suffix('.png')), scene=scene)
                        r.image_settings.media_type = 'MULTI_LAYER_IMAGE'
                        r.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
                        r.image_settings.color_depth = '32'
                    target.with_suffix('.json').write_text(json.dumps(config, indent=2))
                    print('SWEEP END', tag, config['wall'], config['caustics_mean'], flush=True)
        return
    for method in (('PHOTON',) if job == 'repeat' else methods):
        c.caustics_method = method
        for seed in ((211,) if ref else seeds[:1] if job == 'repeat' else seeds):
            c.seed = seed
            name = f'{method}_ref' if ref else f'{method}_{seed}_dlss'
            target = folder / (name + '.exr')
            if target.exists():
                raise FileExistsError(f'Use a new directory to avoid overwriting {target}')
            r.filepath = str(target)
            print('SR BEGIN', name, flush=True)
            wall, cpu = time.monotonic(), time.process_time()
            assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
            print('SR COST', name, time.monotonic() - wall, time.process_time() - cpu, flush=True)
            assert target.exists()
            if job == 'repeat':
                repeat = read_passes(target)
                existing = read_passes(root / 'render' / f'{method}_{seed}_dlss.exr')
                for name in ('Noisy Image', 'Caustics', 'Combined', 'camera'):
                    def part(p):
                        if name == 'camera':
                            return p['Noisy Image'] - p['Caustics']
                        return p[name]
                    delta = np.abs(part(repeat) - part(existing))
                    print('REPEAT', name, delta.mean(), delta.max(),
                          np.quantile(delta, .999), flush=True)
                continue
            if seed in (211, 41):
                r.image_settings.media_type = 'IMAGE'
                r.image_settings.file_format = 'PNG'
                r.image_settings.color_depth = '8'
                bpy.data.images['Render Result'].save_render(str(target.with_suffix('.png')), scene=scene)
                r.image_settings.media_type = 'MULTI_LAYER_IMAGE'
                r.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
                r.image_settings.color_depth = '32'


def luminance(a):
    return a.astype(np.float64) @ np.array([0.2126, 0.7152, 0.0722])


def mirror():
    from cycles_lpe_path_segment import select
    from cycles_lpe_state_limits import connect
    from cycles_sparse_vc.schedule import BASE, render as renderer
    folder = root / job
    folder.mkdir(parents=True, exist_ok=True)
    for case in ('direct', 'mirror', 'glass'):
        bpy.ops.wm.open_mainfile(filepath=str(BASE / 'fg_plus' / 'pixel' / 'cuda' /
                                              (case + '.blend')), load_ui=False)
        scene, layer = bpy.context.scene, bpy.context.view_layer
        renderer.set_device(scene, 'OPTIX')
        c = scene.cycles
        c.samples, c.seed, c.light_tracing_paths = 16, 41, 16384
        c.use_auto_tile = c.use_adaptive_sampling = c.use_photon_guiding = False
        c.use_denoising, c.denoiser, c.dlss_render_density = True, 'DLSS', 65
        c.photon_cache_order = 'BEFORE'
        c.photon_caustics_separate_sampling = True
        c.photon_caustics_sampling_budget = 'INDEPENDENT'
        c.photon_caustics_samples = 9
        tree = layer.lpe_node_tree
        output = next(n for n in tree.nodes if n.bl_idname == 'LPENodeOutput')
        connect(tree, output, 'PhotonOnly', select(tree, scene.objects['A Point'],
                                                  'Photon', match='DEFAULT'))
        layer.update()
        for prefix, joint in [(False, False), (True, False), (True, True)]:
            c.light_tracing_reflections = prefix
            c.dlss_denoise_passes = joint
            tag = f'{case}_{int(prefix)}_{int(joint)}'
            scene.render.filepath = str(folder / (tag + '.exr'))
            assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
            p = read_passes(scene.render.filepath)
            layer_rgb = p['Caustics']
            err = np.max(np.abs(p['LPE_R'] + p['LPE_T'] - layer_rgb))
            print('PREFIX', tag, layer_rgb.sum(), 'R+T', err, 'photon',
                  np.abs(p['LPE_PhotonOnly']).max(), 'combined', p['Combined'].sum(), flush=True)
            assert not p['LPE_PhotonOnly'].any()
            np.testing.assert_allclose(layer_rgb, p['LPE_R'] + p['LPE_T'], atol=5e-5, rtol=2e-4)
            np.testing.assert_allclose(layer_rgb, p['LPE_All'], atol=5e-5, rtol=2e-4)
            if not prefix:
                base = p
            elif not joint:
                if case == 'direct':
                    np.testing.assert_allclose(layer_rgb, base['Caustics'], atol=5e-5, rtol=2e-4)
                else:
                    assert np.max(np.abs(base['Caustics'])) < 1e-6
                    assert layer_rgb.sum() > 0
                np.testing.assert_allclose(p['Noisy Image'] - base['Noisy Image'],
                                           layer_rgb - base['Caustics'], atol=5e-5, rtol=2e-4)


def profile_edge(line, peak):
    """Interpolated 10–90% rise, measured only when both crossings are in view."""
    if peak < 4 or peak == len(line) - 1:
        return None
    low = line[:3].mean()
    if line[peak] <= low:
        return None
    crossings = []
    for fraction in (.1, .9):
        level = low + (line[peak] - low) * fraction
        below = np.flatnonzero(line[:peak] <= level)
        if not len(below):
            return None
        k = int(below[-1])
        crossings.append(k + (level - line[k]) / (line[k+1] - line[k]))
    return float(crossings[1] - crossings[0])


def measure(budget=None):
    result = {}
    output = root if budget is None else root / str(budget)
    output.mkdir(exist_ok=True)
    for method in methods:
        ref = read_passes(fixtures / 'reference' / (method + '_ref.exr'))

        def downsample(a):
            assert a.shape == (864, 1536, 3)
            return luminance(a).reshape(432, 2, 768, 2).mean(axis=(1, 3))

        target = downsample(ref['Combined'])
        caustic = downsample(ref['Caustics'])
        del ref
        colors = {}
        directory = 'render' if budget is None else 'sweep'
        extra = '' if budget is None else f'_{budget}'
        files = [root / directory / f'{method}_{seed}{extra}_dlss.exr' for seed in seeds]
        passes = [read_passes(p) for p in files]
        colors['dlss'] = np.stack([p['Combined'] for p in passes])
        colors['raw'] = np.stack([p['Noisy Image'] for p in passes])
        if budget:
            colors['caustics'] = np.stack([p['Caustics'] for p in passes])
            colors['camera'] = colors['raw'] - colors['caustics']
        del passes
        captures = [root / f'ipr_{seed}{extra}' / (method + '_IPR.rgba') for seed in seeds]
        if not budget and any(f.exists() for f in captures):
            assert all(f.exists() for f in captures), 'Need a complete set of IPR seeds'
        if all(f.exists() for f in captures):
            colors['ipr'] = np.stack([
                np.fromfile(f, dtype=np.float32).reshape(432, 768, 4)[::-1, :, :3]
                for f in captures])
        images = {key: luminance(rgb) for key, rgb in colors.items()}
        targets = {'camera': target - caustic, 'caustics': caustic}
        for stack in images.values():
            assert stack.shape == (len(seeds), 432, 768)
            assert np.isfinite(stack).all()
            assert all(np.any(frame != stack[0]) for frame in stack[1:]), 'Repeated render seed'
        # Diagnose viewport framing on broad edges. Never register or blur the measured images.
        def grid(a):
            return a.reshape(108, 4, 192, 4).mean(axis=(1, 3))

        coarse = grid(target)
        gy, gx = np.gradient(coarse, 4.)
        slopes = np.stack((gx, gy), axis=-1).reshape(-1, 2)
        for label, stack in images.items():
            if label in targets:
                continue
            delta = grid(stack.mean(axis=0)) - coarse
            offset = np.linalg.lstsq(slopes, delta.ravel(), rcond=None)[0]
            print('FRAME CHECK', method, label, offset, flush=True)
        for name, (x, y, r, b) in regions.items():
            layer = caustic[y:b, x:r]
            stats = result[method + '_' + name] = {}
            for label, stack in images.items():
                truth = targets.get(label, target)[y:b, x:r]
                region = stack[:, y:b, x:r]
                mean = region.mean(axis=0)
                var = region.var(axis=0, ddof=1).mean()
                chroma = colors[label][:, y:b, x:r] - region[..., None]
                # Pixels within an 8x8 cell are correlated. Measure the variability of
                # the cell mean to distinguish large patches from isolated speckles.
                h, w = truth.shape[0] // 8, truth.shape[1] // 8
                blocks = region[:, :8*h, :8*w].reshape(len(region), h, 8, w, 8).mean(axis=(2, 4))
                mse = np.square(region - truth).mean()
                mean_error = np.square(mean - truth).mean()
                np.testing.assert_allclose(mse, mean_error + var * (len(region)-1) / len(region))
                stats[label] = dict(variance=var, variance_8px=blocks.var(axis=0, ddof=1).mean(),
                                    variance_rgb_minus_y=chroma.var(axis=0, ddof=1).mean(),
                                    mae=np.abs(region - truth).mean(), mse=mse,
                                    per_seed_mae=np.abs(region - truth).mean(axis=(1, 2)).tolist(),
                                    mean_rmse=np.sqrt(mean_error),
                                    bias=mean.mean() / truth.mean() - 1 if truth.mean() else None,
                                    peak=np.quantile(mean, 0.995) / np.quantile(truth, 0.995)
                                    if np.quantile(truth, 0.995) else None)
            print('REGION', method, name, json.dumps(stats), flush=True)
            if name in ('floor', 'mirror'):
                # Select one strong, well-supported caustic feature from the reference only.
                score = np.lib.stride_tricks.sliding_window_view(layer, 9, axis=1).mean(axis=2)
                # Maximize peak prominence. A feature touching the edge of a crop is
                # unsuitable for measuring the width of the rising edge.
                prominence = score[12:-12] - np.maximum(score[:-24], score[24:])
                j, i = np.unravel_index(np.argmax(prominence), prominence.shape)
                j, i = j + 12, i + 4
                sl = np.s_[y + j - 12:y + j + 13, x + i - 4:x + i + 5]
                profiles = {'reference': target[sl].mean(axis=1)}
                profiles.update({k: v.mean(axis=0)[sl].mean(axis=1) for k, v in images.items()})
                np.savetxt(output / f'{method}_{name}.csv',
                           np.column_stack([np.arange(y+j-12, y+j+13), *profiles.values()]),
                           delimiter=',', header='y,' + ','.join(profiles), comments='')
                for key, line in profiles.items():
                    maximum = line.argmax()
                    stats.setdefault(key, {}).update(rise_px=profile_edge(line, maximum),
                                                     line_peak=line.max(),
                                                     x=int(x+i), center=int(y+j-12+maximum))
    (output / 'metrics.json').write_text(json.dumps(result, indent=2, allow_nan=False))


if job == 'measure':
    measure()
elif job == 'measure_sweep':
    for n in (128, 256, 512):
        measure(n)
elif job == 'mirror':
    mirror()
else:
    assert job in ('reference', 'render', 'plain', 'repeat', 'sweep')
    render()
