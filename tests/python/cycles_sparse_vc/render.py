# SPDX-License-Identifier: Apache-2.0
"""Background Blender / OptiX fixtures. Run via benchmark.py from the project root."""

import argparse
import json
from pathlib import Path
import sys
import time

import _cycles
import bpy
import numpy as np
import OpenImageIO as oiio
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycles_sparse_vc.guide import fit_guide
from cycles_lpe_passes import item_input
from cycles_lpe_state_limits import connect
from cycles_lpe_path_segment import select, set_device, whole_event
from cycles_sss_passes import read_passes


def material(name, color, roughness=None, raytrace=True):
    mat = bpy.data.materials.new(name)
    mat.cycles.caustics_reflective = True
    tree = mat.node_tree
    tree.nodes.clear()
    kind = 'ShaderNodeBsdfDiffuse' if roughness is None else 'ShaderNodeBsdfAnisotropic'
    bsdf = tree.nodes.new(kind)
    if roughness is not None:
        bsdf.distribution = 'GGX'
    bsdf.inputs['Roughness'].default_value = roughness or 0
    bsdf.inputs['Color'].default_value = (*color, 1)
    if raytrace:
        bevel = tree.nodes.new('ShaderNodeBevel')
        bevel.inputs['Radius'].default_value = 0
        tree.links.new(bevel.outputs['Normal'], bsdf.inputs['Normal'])
    out = tree.nodes.new('ShaderNodeOutputMaterial')
    tree.links.new(bsdf.outputs[0], out.inputs['Surface'])
    return mat


def mesh(name, quads, mat):
    data = bpy.data.meshes.new(name)
    pts = [p for q in quads for p in q]
    data.from_pydata(pts, [], [tuple(range(i, i + 4)) for i in range(0, len(pts), 4)])
    data.update()
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    obj.data.materials.append(mat)
    return obj


def quad(x0, x1, y0, y1, z):
    return [(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)]


def reflector(case, raytrace):
    # Split a narrow strip off the reflector. Both pieces have the same sampling
    # eligibility, but distinct object and shader IDs for a rare-path measurement.
    mirror = case == 'mirror'
    if mirror:
        parts = [[], []]
        edges = np.linspace(-.24, .24, 49)
        for x0, x1 in zip(edges, edges[1:]):
            for y0, y1 in zip(edges, edges[1:]):
                if (x0 + x1)**2 + (y0 + y1)**2 > .48**2:
                    continue
                cap = [(x, y, 1.4 + np.sqrt(.6**2 - x*x - y*y))
                       for x, y, _ in quad(x0, x1, y0, y1, 0)]
                parts[int(x0 >= .14)].append(cap)
    else:
        split = 1.3 if case == 'bounce' else .26
        parts = [[quad(-2, split, -2, 2, 2)], [quad(split, 2, -2, 2, 2)]]
    objects = []
    for name, quads in zip(('B Main', 'B Rare'), parts):
        mat = material(name, (.88, .78, .65), .24 if mirror else None, raytrace)
        obj = mesh(name, quads, mat)
        obj.pass_index = 1902
        objects.append(obj)
    return objects


def setup(case, mode, size, *, compare_photons=False):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    mirror = case == 'mirror'
    photon = mode == 'photon'
    raytrace = not photon and mode != 'plain'
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.render.resolution_x = scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.render.use_compositing = False
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
    scene.render.image_settings.color_depth = '32'
    scene.world = bpy.data.worlds.new('Black')
    scene.world.color = (0, 0, 0)
    for node in scene.world.node_tree.nodes:
        if node.type == 'BACKGROUND':
            node.inputs['Strength'].default_value = 0
    c = scene.cycles
    c.use_denoising = c.use_adaptive_sampling = c.use_gpu_guiding = False
    c.use_light_tree = False
    c.caustics_reflective = True
    c.min_light_bounces = 5
    c.max_bounces = 2 if mirror else 1
    c.diffuse_bounces = c.glossy_bounces = 4
    c.blur_glossy = c.light_sampling_threshold = 0
    c.sample_clamp_indirect = c.sample_clamp_direct = 0
    set_device(scene, 'OPTIX')
    layer = bpy.context.view_layer
    layer.cycles.pass_debug_sample_count = True
    layer.aovs.add().name = 'Rays'
    if compare_photons or mode in {'guide', 'uniform', 'guide_off'}:
        feedback = layer.aovs.add()
        feedback.name = 'GuideWeight'
        feedback.type = 'VALUE'
    black = material('Stop', (0, 0, 0), raytrace=False)
    receiver = mesh('C Receiver', [quad(-2, 2, -2, 2, 0)],
                    material('C', (.65, .72, .83), raytrace=raytrace))
    main, rare = reflector(case, raytrace)
    bpy.ops.object.camera_add()
    scene.camera = camera = bpy.context.object
    camera.data.type = 'ORTHO'
    camera.data.ortho_scale = .84
    if mirror:
        # Horizontal view, reflected onto the centre of the floor.
        camera.location = (0, -4, 1.3)
        camera.rotation_euler = (np.pi / 2, 0, 0)
        p = Vector((0, -1.4, 1.3))
        normal = ((-p).normalized() - Vector((0, 1, 0))).normalized()
        v = Vector((0, normal.z, -normal.y))
        glass = mesh('D Mirror', [[p + Vector((x, 0, 0)) + y*v
                                   for x, y, _ in quad(-.6, .6, -1.3, 1.3, 0)]],
                     material('D', (.95, .95, .95), 0, False))
        lamp_at = (0, 0, 1.65)
        mesh('Direct stop', [quad(-.05, .05, -.06, .06, 1.53)], black)
    else:
        camera.location = (0, 0, .8)
        camera.rotation_euler = (0, 0, 0)
        if case == 'bounce':
            # Broad ceiling bounce. A small shade directly under the light hides
            # direct lighting from the floor without confining the incoming bounce.
            lamp_at = (.7, 0, 1.4)
            mesh('Lamp shade', [quad(.56, .84, -.14, .14, 1.3)], black)
        else:
            lamp_at = (.32, 0, 1.93)
            mesh('Small opening', [quad(-3, .12, -3, 3, 1.8), quad(.25, 3, -3, 3, 1.8),
                                   quad(.12, .25, -3, -.065, 1.8), quad(.12, .25, .065, 3, 1.8)], black)
    bpy.ops.object.light_add(type='POINT', location=lamp_at)
    light = bpy.context.object
    light.name = 'A Point'
    light.pass_index = 0 if mode in {'off', 'guide_off'} else 1901
    light.data.energy = 35
    light.data.shadow_soft_size = 0
    if photon:
        assert mirror
        light.data.cycles.is_caustics_light = True
        receiver.cycles.is_caustics_receiver = True
        main.cycles.is_caustics_caster = rare.cycles.is_caustics_caster = True
        c.caustics_method = 'PHOTON'
        # Keep photon and camera work in the same timed sampling domain.
        c.use_photon_cache = False
        c.photon_caustics_separate_sampling = False
        c.photon_caustics_count = 65536
        c.photon_caustics_radius = .025
        c.photon_caustics_update_interval = 4
        c.use_photon_guiding = True

    tree = bpy.data.node_groups.new('Sparse connection', 'LPENodeTree')
    layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    source = select(tree, light, 'Total Light')
    event = 'Glossy' if mirror else 'Diffuse'

    def finish(name, b, reverse=False, *, replace=None):
        path = b if reverse else select(tree, receiver, 'Diffuse', b)
        if mirror:
            path = select(tree, glass, 'Glossy', path)
        if replace is None:
            connect(tree, output, name, path)
        else:
            tree.links.new(path, item_input(output, replace))
        return path

    connect(tree, output, 'Source', select(tree, light, 'Total Light', match='DEFAULT'))
    finish('Main', select(tree, main, event, source))
    exact = finish('Rare', select(tree, rare, event, source))
    connect(tree, output, 'Count', whole_event(tree, exact, 'DIFFUSE', 1 if mirror else 2))
    node = tree.nodes.new('LPENodeMaterial')
    item_input(node).default_value = rare.data.materials[0]
    node.route_match = 'EXACT'
    tree.links.new(source, node.inputs['Light Path'])
    finish('Material', node.outputs[event])
    finish('WrongEvent', select(tree, rare, 'Diffuse' if mirror else 'Glossy', source))
    finish('Reverse', select(tree, rare, event, select(tree, receiver, 'Diffuse', source)), True)
    if photon:
        emitted = select(tree, light, 'Photon')
        for i, (name, obj) in enumerate([('PhotonMain', main), ('PhotonRare', rare)], 1):
            # For the final proxy, use the same two output slots for the same
            # physical caster regions. Count and Material remain ordinary controls.
            finish(name, select(tree, obj, 'Caustics', emitted, match='CASTER'),
                   replace=i if compare_photons else None)
    return scene


def frame(scene, directory, name, spp, seconds=0, seed=41):
    scene.cycles.seed = seed
    scene.cycles.samples = spp
    scene.cycles.time_limit = seconds
    path = directory / (name + '.exr')
    scene.render.filepath = str(path)
    print('BEGIN', name, flush=True)
    start = time.time()
    bpy.ops.render.render(write_still=True)
    end = time.time()
    passes = read_passes(path)
    image = oiio.ImageInput.open(str(path))
    metadata = {p.name: str(p.value) for p in image.spec().extra_attribs
                if 'cycles.' in p.name or p.name == 'RenderTime'}
    image.close()
    # The debug pass is normalized by *completed* samples. The invoking host reads
    # the true SPP and path-tracing wall time from the scheduler summary.
    np.testing.assert_allclose(passes['Debug Sample Count'], 1, rtol=1e-5)
    # The 1 spp pilot exclusively uses the color AOV for individual hit positions.
    rays = None if name == 'pilot' else passes['Rays'].astype(np.float64).sum(axis=(0, 1)).tolist()
    record = dict(name=name, seed=seed, begin=start, end=end, wall=end-start, budget=seconds,
                  requested=spp, rays_per_spp=rays, means={k: float(v.mean()) for k, v in passes.items()},
                  metadata=metadata)
    print('FRAME', json.dumps(record), flush=True)
    (directory / (name + '.json')).write_text(json.dumps(record, indent=2), encoding='utf8')
    return passes


def calibrate(scene, directory, args):
    # Blender's last headless batch can exceed the time limit. Estimate a ceiling
    # independently of image quality, using only the EXR timing metadata.
    def elapsed(name):
        row = json.loads((directory / (name + '.json')).read_text())
        minutes, seconds = row['metadata']['cycles.ViewLayer.render_time'].split(':')
        return int(minutes)*60 + float(seconds)

    if args.mode == 'photon' or args.size != 96:
        raise ValueError('Automatic calibration is for 96x96 PT and VC runs only')
    n = 16384 if args.mode in ('plain', 'pt') else 8192
    base = elapsed('first')
    for name, seed in [('calibrate', 1753), ('refine', 1759)]:
        assert seed not in args.seeds
        frame(scene, directory, name, n, seed=seed)
        per_sample = (elapsed(name) - base) / (n - 1)
        assert per_sample > 0
        n = max(1, min(args.cap, round((args.seconds - base) / per_sample)))
        if n <= 1:
            break
    return n


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('case', choices=['hole', 'mirror', 'bounce'])
    parser.add_argument('mode', choices=['pt', 'plain', 'control', 'off', 'vc', 'photon',
                                         'guide', 'uniform', 'guide_off'])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--size', type=int, default=96)
    parser.add_argument('--seconds', type=float, default=0)
    parser.add_argument('--cap', type=int, default=1048576)
    parser.add_argument('--auto-cap', action='store_true')
    parser.add_argument('--reference', type=int, default=0)
    parser.add_argument('--seeds', type=int, nargs='+', default=[41, 73, 107])
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    directory = args.output.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    # read_factory_settings re-registers the add-on and restores the installed path.
    scene = setup(args.case, args.mode, args.size)
    if args.mode in {'off', 'control', 'vc', 'guide', 'uniform', 'guide_off'}:
        variant = {'control': 'control', 'off': 'vc', 'vc': 'vc'}.get(args.mode, 'guide')
        addon = Path(__file__).resolve().parents[3] / 'build/validation/sparse_vc' / variant
        assert (addon / 'lib/kernel_optix_shader_raytrace.ptx.zst').is_file()
        _cycles.init(str(addon), str(directory), True)
    frame(scene, directory, 'startup', 1)
    if args.mode == 'guide':
        start = time.perf_counter()
        lamp = scene.objects['A Point']
        assert 1009 not in args.seeds
        lamp.pass_index = 1904
        scene.render.resolution_x = scene.render.resolution_y = 256
        pilot = frame(scene, directory, 'pilot', 1, seed=1009)
        fit_start = time.perf_counter()
        model = fit_guide(pilot['Rays'], pilot['GuideWeight'])
        lamp.pass_index = 1903
        lamp.color = model['rgba']
        scene.render.resolution_x = scene.render.resolution_y = args.size
        model['fit_seconds'] = time.perf_counter() - fit_start
        model['setup_seconds'] = time.perf_counter() - start
        print('GUIDE', json.dumps(model), flush=True)
        (directory / 'guide.json').write_text(json.dumps(model, indent=2))
    elif args.mode == 'uniform':
        lamp = scene.objects['A Point']
        lamp.pass_index = 1903
        lamp.color = (.5, .5, .5, 0)
    frame(scene, directory, 'first', 1)
    frame(scene, directory, 'check', 512)
    if args.seconds:
        if args.auto_cap:
            args.cap = calibrate(scene, directory, args)
        for seed in args.seeds:
            frame(scene, directory, f'timed_{seed}', args.cap, args.seconds, seed)
        if args.mode == 'guide' and args.seconds > model['setup_seconds']:
            remaining = args.seconds - model['setup_seconds']
            for seed in args.seeds:
                cap = max(1, round(args.cap * remaining / args.seconds))
                frame(scene, directory, f'priced_{seed}', cap, remaining, seed)
    if args.reference:
        for seed in [211, 353]:
            frame(scene, directory, f'ref_{seed}', args.reference, seed=seed)


if __name__ == '__main__':
    main()
