# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: Apache-2.0

"""Compare native PT at different world origins, including an unmodified Blender.

First run the stock Blender binary with --output-dir <stock>. Then open the
identical .blend files using --read-scenes <stock> --output-dir <other>.
--precision enables the optional setting for the latter run. No photon, LPE,
shadow caustics, denoising, compositor or external data is needed.
"""

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
import time

import bpy
from mathutils import Euler, Matrix
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import read_passes


def material(name, shader_type, rgb):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    shader = tree.nodes.new('ShaderNodeBsdf' + shader_type)
    shader.inputs['Color'].default_value = (*rgb, 1)
    shader.inputs['Roughness'].default_value = 0
    if shader_type == 'Glass':
        shader.inputs['IOR'].default_value = 1.5
    out = tree.nodes.new('ShaderNodeOutputMaterial')
    tree.links.new(shader.outputs[0], out.inputs['Surface'])
    return mat


def classify_light_paths(lamp):
    """Track transmission depth with the native Light Path node on a white light.

    Red selects diffuse 1 / transmission 2 / glossy 0. Green selects every
    odd transmission depth. Blue retains the unrestricted white control.
    Each of the three color channels carries the ordinary PT estimator.
    """
    t = lamp.node_tree
    source = t.nodes.new('ShaderNodeLightPath')
    source.location = (-1000, 0)
    emission = next(n for n in t.nodes if n.bl_idname == 'ShaderNodeEmission')
    emission.location = (400, 0)
    next(n for n in t.nodes if n.bl_idname == 'ShaderNodeOutputLight').location = (650, 0)
    combine = t.nodes.new('ShaderNodeCombineColor')
    combine.location = (150, 0)
    combine.mode = 'RGB'
    combine.inputs['Blue'].default_value = 1
    t.links.new(combine.outputs[0], emission.inputs['Color'])

    def binary(op, a, b, x, y):
        n = t.nodes.new('ShaderNodeMath')
        n.location = (x, y)
        n.operation = op
        t.links.new(a, n.inputs[0])
        if isinstance(b, int):
            n.inputs[1].default_value = b
        else:
            t.links.new(b, n.inputs[1])
        if op == 'COMPARE':
            n.inputs[2].default_value = .01
        return n.outputs[0]

    transmission = source.outputs['Transmission Depth']
    twice = binary('COMPARE', transmission, 2, -730, 300)
    matte = binary('COMPARE', source.outputs['Diffuse Depth'], 1, -730, 40)
    no_gloss = binary('COMPARE', source.outputs['Glossy Depth'], 0, -730, -220)
    pair = binary('MULTIPLY', twice, matte, -450, 200)
    t.links.new(binary('MULTIPLY', pair, no_gloss, -170, 100), combine.inputs['Red'])
    t.links.new(binary('MODULO', transmission, 2, -450, -380), combine.inputs['Green'])


def create_scene(args, kind, distance):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    r = scene.render
    r.engine = 'CYCLES'
    r.use_persistent_data = True
    r.use_compositing = r.film_transparent = False
    r.threads_mode, r.threads = 'FIXED', args.threads
    r.resolution_x = r.resolution_y = args.resolution
    r.resolution_percentage = 100
    fmt = r.image_settings
    fmt.media_type = 'MULTI_LAYER_IMAGE'
    fmt.file_format = 'OPEN_EXR_MULTILAYER'
    fmt.color_mode, fmt.color_depth, fmt.exr_codec = 'RGBA', '32', 'ZIP'
    c = scene.cycles
    c.device = 'CPU'
    c.use_adaptive_sampling = c.use_denoising = c.use_auto_tile = False
    c.samples = args.samples if kind in {'glass', 'classified'} else args.control_samples
    c.seed = args.seed
    c.max_bounces, c.diffuse_bounces, c.glossy_bounces, c.transmission_bounces = 12, 1, 6, 10
    c.blur_glossy = c.sample_clamp_direct = c.sample_clamp_indirect = 0
    c.caustics_reflective = c.caustics_refractive = True
    world = bpy.data.worlds.new('Black World')
    world.use_nodes = True
    world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0.0
    scene.world = world
    layer = bpy.context.view_layer
    layer.use_pass_diffuse_direct = layer.use_pass_diffuse_indirect = layer.use_pass_diffuse_color = True
    layer.use_pass_glossy_direct = layer.use_pass_glossy_indirect = layer.use_pass_glossy_color = True

    bpy.ops.mesh.primitive_plane_add(size=12)
    receiver = bpy.context.object
    receiver.name = 'Ground'
    receiver.data.materials.append(material('Matte', 'Diffuse', (.65,) * 3))
    receiver.cycles.is_caustics_receiver = False
    if kind in {'glass', 'classified'}:
        bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=32, radius=.6, location=(0, 0, 1.45))
        caster = bpy.context.object
        source = caster.data
        sphere = bpy.data.meshes.new('Ordered glass sphere')
        sphere.from_pydata([tuple(v.co) for v in source.vertices], [],
                           sorted(tuple(f.vertices) for f in source.polygons), shade_flat=False)
        sphere.materials.append(material('Clear', 'Glass', (1,) * 3))
        sphere.update()
        caster.data = sphere
        caster.cycles.is_caustics_caster = False

    lamp = bpy.data.lights.new('Key', 'POINT' if kind in {'glass', 'classified', 'point'} else 'AREA')
    lamp.cycles.is_caustics_light = False
    if lamp.type == 'POINT':
        lamp.energy, lamp.shadow_soft_size = 250, .12
        lamp.use_soft_falloff = lamp.normalize = True
    else:
        lamp.energy, lamp.size = 20, 1.9
        lamp.spread = math.radians(100) if kind == 'area' else 0
        lamp.shape = 'DISK' if kind == 'disk' else 'RECTANGLE'
        if lamp.shape == 'RECTANGLE':
            lamp.size_y = 1.6
    if kind == 'classified':
        classify_light_paths(lamp)
    key = bpy.data.objects.new('Key', lamp)
    scene.collection.objects.link(key)
    key.location = (0, 0, 4.6)
    layer.lightgroups.add(name='Key')
    key.lightgroup = 'Key'
    camera = bpy.data.objects.new('Camera', bpy.data.cameras.new('Camera'))
    scene.collection.objects.link(camera)
    camera.location = (0, 0, .55)
    camera.data.type = 'ORTHO'
    camera.data.ortho_scale = 2.4
    camera.data.clip_start = .001
    scene.camera = camera
    layer.update()
    transform = (Matrix.Translation((distance, -distance, distance)) @
                 Euler((.38, .3, .23)).to_matrix().to_4x4())
    for obj in scene.objects:
        obj.matrix_world = transform @ obj.matrix_world
    layer.update()
    return scene


def rgb_sum(value):
    return float(np.sum(value, dtype=np.float64))


def record(array, ref):
    total = rgb_sum(array)
    reference = rgb_sum(ref)
    return dict(total=total, peak=float(array.max()), lit_pixels=int(np.count_nonzero(array.max(axis=-1) > 0)),
                relative_energy=(total / reference - 1) if reference else None,
                relative_l1=rgb_sum(np.abs(array - ref)) / reference if reference else None)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--read-scenes', type=Path)
    parser.add_argument('--precision', action='store_true')
    parser.add_argument('--samples', type=int, default=32768)
    parser.add_argument('--control-samples', type=int, default=128)
    parser.add_argument('--seed', type=int, default=17)
    parser.add_argument('--threads', type=int, default=6)
    parser.add_argument('--resolution', type=int, default=48)
    parser.add_argument('--kinds', default='rectangle,disk,area,point,glass')
    parser.add_argument('--distances', type=int, nargs='+', default=[0, 100, 1000, 10000])
    parser.add_argument('--device', choices=('CPU', 'CUDA', 'OPTIX'), default='CPU')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    directory = args.output_dir.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    assert args.distances[0] == 0
    assert not args.read_scenes or args.read_scenes.resolve() != directory
    result = dict(exe=bpy.app.binary_path, version=bpy.app.version_string,
                  commit=bpy.app.build_hash.decode(), branch=bpy.app.build_branch.decode(),
                  build_time=bpy.app.build_time.decode(), precision=args.precision, device=args.device,
                  has_switch=hasattr(bpy.context.scene.cycles, 'use_far_origin_precision'),
                  has_photons=hasattr(bpy.context.scene.cycles, 'photon_caustics_footprint'), rows=[])
    assert not args.precision or result['has_switch']
    for kind in args.kinds.split(','):
        assert kind in {'glass', 'classified', 'rectangle', 'disk', 'area', 'point'}
        for distance in args.distances:
            stem = f'{kind}_{distance}'
            blend = (args.read_scenes or directory).resolve() / (stem + '.blend')
            if args.read_scenes:
                bpy.ops.wm.open_mainfile(filepath=str(blend), load_ui=False, use_scripts=False)
                scene = bpy.context.scene
            else:
                scene = create_scene(args, kind, distance)
                bpy.ops.wm.save_as_mainfile(filepath=str(blend), copy=True, compress=True)
            c = scene.cycles
            if hasattr(c, 'caustics_method'):
                assert c.caustics_method == 'MNEE'
            if result['has_switch']:
                assert not c.use_far_origin_precision
                c.use_far_origin_precision = args.precision
            assert not scene.objects['Key'].data.cycles.is_caustics_light
            assert not scene.objects['Ground'].cycles.is_caustics_receiver
            assert not c.use_denoising and not c.use_adaptive_sampling
            if args.device != 'CPU':
                prefs = bpy.context.preferences.addons['cycles'].preferences
                prefs.compute_device_type = args.device
                prefs.get_device_list(args.device)
                devices = [d for d in prefs.devices if d.type == args.device]
                assert devices
                for dev in prefs.devices:
                    dev.use = dev == devices[0]
                c.device = 'GPU'
            exr = directory / (stem + '.exr')
            scene.render.filepath = str(exr)
            start = time.perf_counter()
            assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
            seconds = time.perf_counter() - start
            p = read_passes(exr)
            both = p['Combined']
            direct = p['Diffuse Direct'] * p['Diffuse Color']
            indirect = p['Diffuse Indirect'] * p['Diffuse Color']
            np.testing.assert_allclose(direct + indirect, both, atol=3e-5, rtol=5e-5)
            np.testing.assert_allclose(p['Combined_Key'], both, atol=3e-5, rtol=5e-5)
            assert not np.any(p['Glossy Direct']) and not np.any(p['Glossy Indirect'])
            channels = dict(combined=both, direct=direct, indirect=indirect, key=p['Combined_Key'])
            if kind == 'classified':
                channels['two'] = both[:, :, :1]
                channels['odd'] = both[:, :, 1:2]
                channels['full'] = both[:, :, 2:3]
                assert not np.any(direct[:, :, :2])
                assert np.all(channels['two'] + channels['odd'] <= channels['full'] + 3e-5)
                assert rgb_sum(channels['two']) > 0
            if distance == 0:
                origin = channels
                assert rgb_sum(both) > 0
                if kind in {'glass', 'classified'}:
                    assert rgb_sum(indirect) > 0
            row = dict(kind=kind, distance=distance, file=exr.name, scene=str(blend),
                       blend_sha256=hashlib.sha256(blend.read_bytes()).hexdigest(),
                       samples=c.samples, seed=c.seed, resolution=scene.render.resolution_x, seconds=seconds,
                       channels={key: record(v, origin[key]) for key, v in channels.items()})
            if kind == 'classified':
                print('FAR_NATIVE_CLASSIFIED', stem, row['channels']['two']['total'] * 3,
                      row['channels']['odd']['total'] * 3, row['channels']['two']['relative_energy'],
                      flush=True)
            if args.precision and kind in {'rectangle', 'disk'}:
                assert abs(row['channels']['direct']['relative_energy']) < .02, row
            result['rows'].append(row)
            (directory / 'native.json').write_text(json.dumps(result, indent=2, allow_nan=False), encoding='utf-8')
            print('FAR_NATIVE', stem, row['channels']['combined']['total'],
                  row['channels']['direct']['relative_energy'], row['channels']['indirect']['relative_energy'],
                  flush=True)
    print('FAR_NATIVE_RENDERED', result['branch'], result['commit'], len(result['rows']), flush=True)


if __name__ == '__main__':
    main()
