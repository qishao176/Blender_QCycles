# SPDX-License-Identifier: Apache-2.0
"""Run one isolated set of final renders on the unchanged local Suzanne glass material."""

import ctypes as ct
import json
import os
from pathlib import Path
import sys
import time

import _cycles
import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycles_sparse_vc.schedule import BASE, render
from cycles_sparse_vc.schedule_render import check

W, H = 128, 72


def fixture(mode, shutter, root, fixed_ior=False, mh=None):
    from cycles.engine import use_vcm, vcm_fallback_reason
    s = bpy.context.scene
    layer, c, r = bpy.context.view_layer, s.cycles, s.render
    r.engine = 'CYCLES'
    render.set_device(s, 'OPTIX')
    r.resolution_x, r.resolution_y, r.resolution_percentage = W, H, 100
    r.use_compositing = r.use_sequencer = r.use_persistent_data = False
    r.use_border = r.film_transparent = False
    r.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    r.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    r.image_settings.color_depth = '32'
    c.use_adaptive_sampling = c.use_denoising = c.use_animated_seed = False
    c.pixel_filter_type = 'BOX'
    c.max_bounces = 12
    c.min_light_bounces = 12
    c.blur_glossy = c.sample_clamp_direct = c.sample_clamp_indirect = 0
    c.light_sampling_threshold = 0
    c.use_light_tree = False
    c.use_photon_cache = False
    c.use_photon_guiding = True
    c.photon_caustics_separate_sampling = False
    c.photon_caustics_count = W*H
    c.photon_caustics_update_interval = 1
    c.vcm_paths_per_round = W*H*(2 if mode == 'two' else 1)
    assert c.vcm_paths_per_round == W*H*(2 if mode == 'two' else 1)
    obj = s.objects['Cube']
    lamp = s.objects['Light']
    assert lamp.data.type == 'SPOT' and lamp.data.shadow_soft_size == 0
    assert obj.cycles.is_caustics_caster and s.objects['Plane'].cycles.is_caustics_receiver
    node = next(n for n in obj.active_material.node_tree.nodes
                if n.type == 'BSDF_PRINCIPLED' and n.outputs[0].is_linked)
    spec = [node.inputs[k].default_value for k in ('IOR', 'Roughness', 'Transmission Weight',
            'Transmission Dispersion Scale', 'Transmission Dispersion Abbe Number')]
    np.testing.assert_allclose(spec, [2.3, 0, 1, 1, 20])
    if fixed_ior:
        scale = node.inputs['Transmission Dispersion Scale']
        assert not scale.is_linked and not node.inputs['IOR'].is_linked
        scale.default_value = 0.0
        layer.update()
        spec[3] = scale.default_value
        assert spec[3] == 0 and node.inputs['IOR'].default_value == spec[0]
        print('FIXED_IOR', spec, 'exposure', s.view_settings.exposure, flush=True)
    assert s.camera.name == 'Camera.001' and not obj.animation_data
    layer.lpe_node_tree = None
    layer.use_pass_emit = layer.use_pass_environment = True
    layer.cycles.use_pass_caustics = mode == 'photon'
    r.use_motion_blur = shutter != 'still'
    if r.use_motion_blur:
        c.use_relative_motion_blur = c.use_photon_motion_blur_correction = True
    r.motion_blur_position = 'CENTER'
    r.motion_blur_shutter = .8
    c.rolling_shutter_type = 'NONE'
    curve = r.motion_blur_shutter_curve
    curve.initialize()
    p = curve.curves[0].points
    for x in p:
        x.location.y = .05 + .95*x.location.x if shutter == 'ramp' else 1
        x.handle_type = 'VECTOR'
    curve.update()
    expected = .525 if shutter == 'ramp' else 1
    assert abs(curve.evaluate(curve.curves[0], .5) - expected) < .001
    start = obj.location.copy()
    velocity = (s.camera.matrix_world.to_quaternion() @ Vector((1,0,0))).normalized()*.62
    if r.use_motion_blur:
        for f in range(18, 23):
            obj.location = start+(f-20)*velocity
            obj.keyframe_insert('location', frame=f)
        act = obj.animation_data.action
        for strip in act.layers[0].strips:
            for fc in strip.channelbag(act.slots[0]).fcurves:
                for k in fc.keyframe_points:
                    k.interpolation = 'LINEAR'
        for t in (19.6, 20, 20.4):
            s.frame_set(int(t), subframe=t-int(t))
            assert (obj.location-start-(t-20)*velocity).length < 1e-4
    s.frame_set(20 if r.use_motion_blur else 1)
    c.integrator_method = 'VCM'
    layer.update()
    print('GLASS', spec, 'motion', r.use_motion_blur, 'velocity', tuple(velocity),
          'curve', [x.location[:] for x in p], 'preflight', use_vcm(s, layer),
          vcm_fallback_reason(s, layer), 'camera', s.camera.name, flush=True)
    if r.use_motion_blur:
        c.rolling_shutter_type = 'TOP'
        layer.update()
        print('Rolling preflight only', use_vcm(s, layer), vcm_fallback_reason(s, layer), flush=True)
        c.rolling_shutter_type = 'NONE'
    vcm = mode in ('one','two','native')
    c.integrator_method = 'VCM' if vcm else 'PATH_TRACING'
    c.caustics_method = 'PHOTON' if mode == 'photon' else 'MNEE'
    if mode == 'pt':
        lamp.data.cycles.is_caustics_light = False
    layer.update()
    assert use_vcm(s, layer) == vcm
    if mh is not None:
        assert fixed_ior and shutter == 'still' and mode == 'one' and use_vcm(s, layer)
        assert not layer.lpe_node_tree and (W, H) == (128, 72)
        lamp.pass_index = {'off': 0, 'on': 1951, 'stats': 1952}[mh]
        layer.update()
        print('PRIVATE_MH', mh, lamp.pass_index, flush=True)
        _cycles.init(str(BASE/'vcm_glass_mh'), str(root), True)
    elif mode in ('one','two'):
        _cycles.init(str(BASE/'vcm_glass'), str(root), True)
    return s


def run(out, mode, shutter, trials, neural=None, fixed_ior=False, mh=None):
    cuda = Path('C:/Program Files/NVIDIA GPU Computing Toolkit/CUDA/v12.9')
    paths = [os.add_dll_directory(str(cuda / p)) for p in ('bin','extras/CUPTI/lib64')]
    gpu = ct.CDLL(str(BASE/'glass_activity/gpu_activity.dll'))
    check(gpu.gpu_open())
    scene = fixture(mode, shutter, out, fixed_ior, mh)
    if neural is not None:
        c = scene.cycles
        assert mode == 'photon' and isinstance(neural, bool)
        assert c.use_photon_cell_statistics and c.use_photon_adaptive_radius
        assert c.photon_reconstruction_method == 'ELLIPSE_COVERAGE'
        assert c.photon_reconstruction_pilot_scale > 1 and c.photon_adaptive_max_scale > 1
        c.use_photon_neural_bandwidth = neural
        bpy.context.view_layer.update()
        assert c.use_photon_neural_bandwidth == neural
        print('GLASS bandwidth', neural, c.photon_reconstruction_method,
              c.photon_reconstruction_pilot_scale, c.photon_adaptive_max_scale, flush=True)
    try:
        for i, (frame, seed, paths_per_pixel) in enumerate([[trials[0][0],41,2]]+trials):
            if (out.parent/'PAUSE').exists():
                return
            name = f'f{frame}_{seed}_{paths_per_pixel}' if i else 'startup'
            scene.frame_set(frame)
            assert scene.camera.name == 'Camera.001'
            scene.cycles.seed = seed
            n = paths_per_pixel//2 if mode == 'two' else paths_per_pixel
            scene.cycles.samples = n
            assert scene.cycles.samples == n
            scene.render.filepath = str(out/(name+'.exr'))
            stats = (ct.c_uint64*6)()
            print('BEGIN', name, flush=True)
            check(gpu.gpu_begin())
            start = time.time()
            t = time.perf_counter()
            bpy.ops.render.render(write_still=True)
            wall = time.perf_counter()-t
            check(gpu.gpu_end(stats))
            check(gpu.gpu_stages(os.fsencode(out/(name+'.tsv'))))
            row = dict(mode=mode, shutter=shutter, frame=frame, seed=seed, budget=paths_per_pixel,
                       samples=n, start=start, wall=wall, gpu=stats[0]*1e-9, compute=stats[1]*1e-9,
                       kernels=stats[2], dropped=stats[4])
            (out/(name+'.json')).write_text(json.dumps(row,indent=2))
            print('END', name, wall, row['gpu'], stats[2], stats[4], flush=True)
            assert stats[0] > 0 and stats[4] == 0
            if not i or i == 1:
                img = render.read_passes(out/(name+'.exr'))
                print('CHANNELS', [(k, v.shape, float(v.mean())) for k,v in img.items()], flush=True)
                assert np.isfinite(img['Combined']).all() and img['Combined'].max() > 0
    finally:
        check(gpu.gpu_close())


if __name__ == '__main__':
    out = Path(sys.argv[sys.argv.index('--')+1]).resolve()
    run(out, **json.loads((out/'jobs.json').read_text()))
