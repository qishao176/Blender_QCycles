# SPDX-License-Identifier: Apache-2.0
"""Direct point / ideal mirror final-render probes. No experimental module."""

import argparse
import json
from pathlib import Path
import sys

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cycles_sparse_vc import final_render
from cycles_sparse_vc.schedule import SEEDS, render

PLATE = (.65, .72, .83)
SIZE, WIDTH, LAMP_Z, POWER, MIRROR_Z = 96, .84, 1.65, 35., 2.
REFLECTANCE = .95
# The split is deliberately separate from either outer silhouette.
X, Y = (-.035, .025, .055), (-.05, .05)


def fixture(args):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    from cycles.engine import use_vcm, vcm_fallback_reason
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.render.resolution_x = scene.render.resolution_y = SIZE
    scene.render.resolution_percentage = 100
    scene.render.use_compositing = scene.render.use_persistent_data = False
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
    c.max_bounces = 1
    c.diffuse_bounces = c.glossy_bounces = 4
    c.blur_glossy = c.light_sampling_threshold = 0
    c.sample_clamp_indirect = c.sample_clamp_direct = 0
    c.pixel_filter_type = 'BOX'
    render.set_device(scene, 'OPTIX')
    layer = bpy.context.view_layer
    layer.cycles.pass_debug_sample_count = True
    receiver = render.mesh('C Receiver', [render.quad(-2, 2, -2, 2, 0)],
                           render.material('C', PLATE, raytrace=False))
    bpy.ops.object.camera_add(location=(0, 0, .8), rotation=(0, 0, 0))
    scene.camera = bpy.context.object
    cam = scene.camera.data
    cam.type = 'PERSP'
    cam.lens = cam.sensor_width*.8/WIDTH
    bpy.ops.object.light_add(type='POINT', location=(0, 0, LAMP_Z))
    lamp = bpy.context.object
    lamp.name = 'A Point'
    lamp.data.energy = POWER
    lamp.data.normalize = True
    lamp.data.shadow_soft_size = args.radius
    objects = []
    if args.case == 'mirror':
        for name, lo, hi in zip(('Main', 'Rare'), X, X[1:]):
            quad = render.quad(lo, hi, *Y, MIRROR_Z)
            objects.append(render.mesh('B '+name, [quad[::-1]], render.material(
                name, (REFLECTANCE,)*3, roughness=0, raytrace=False)))
    if args.mode == 'photon':
        lamp.data.cycles.is_caustics_light = True
        receiver.cycles.is_caustics_receiver = True
        for obj in objects:
            obj.cycles.is_caustics_caster = True
        c.caustics_method = 'PHOTON'
        c.use_photon_cache = False
        c.photon_caustics_separate_sampling = False
        c.photon_caustics_count = 65536
        c.photon_caustics_radius = .0125
        c.photon_caustics_update_interval = 4
        c.use_photon_guiding = True
    tree = bpy.data.node_groups.new('Plate paths', 'LPENodeTree')
    layer.lpe_node_tree = tree
    output = tree.nodes.new('LPENodeOutput')
    output.path_items.clear()
    render.connect(tree, output, 'Source', render.select(tree, lamp, 'Total Light', match='DEFAULT'))
    direct = render.select(tree, lamp, 'Total Light')
    render.connect(tree, output, 'Direct', render.select(tree, receiver, 'Diffuse', direct))
    for name, obj in zip(('Main', 'Rare'), objects):
        if args.mode == 'photon':
            b = render.select(tree, obj, 'Caustics', render.select(tree, lamp, 'Photon'), match='CASTER')
        else:
            b = render.select(tree, obj, 'Glossy', direct)
        render.connect(tree, output, name, render.select(tree, receiver, 'Diffuse', b))
    # Check both radii through the evaluated Blender scene. A fallback must
    # never be measured as VCM. Restore the requested lamp and integrator.
    c.integrator_method = 'VCM'
    for radius in (0., .01):
        lamp.data.shadow_soft_size = radius
        bpy.context.view_layer.update()
        print('PRECHECK', radius, use_vcm(scene, layer), vcm_fallback_reason(scene, layer), flush=True)
        assert use_vcm(scene, layer) == (radius == 0)
    lamp.data.shadow_soft_size = args.radius
    c.integrator_method = 'VCM' if args.mode == 'vcm' else 'PATH_TRACING'
    c.vcm_paths_per_round = SIZE**2
    bpy.context.view_layer.update()
    assert use_vcm(scene, layer) == (args.mode == 'vcm')
    print('FIXTURE', args.case, args.mode, lamp.data.shadow_soft_size, cam.lens, flush=True)
    return scene


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('case', choices=['plate', 'mirror'])
    p.add_argument('mode', choices=['pt', 'photon', 'vcm'])
    p.add_argument('--radius', type=float, default=0)
    p.add_argument('--seeds', type=int, nargs='+', default=SEEDS)
    p.add_argument('--samples', type=int, nargs='+', required=True)
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args(sys.argv[sys.argv.index('--')+1:])
    assert args.radius >= 0 and (not args.radius or args.mode != 'vcm')
    args.output.mkdir(parents=True, exist_ok=False)
    scene = fixture(args)
    (args.output / 'config.json').write_text(json.dumps(vars(args), default=str, indent=2))
    final_render.run(args, scene)
