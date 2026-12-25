# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Sample display frames when LPE leaves an idle viewport for navigation.

Run in a real window, not --background. A uniform opaque world is intentional:
camera movement cannot change its radiance, so rectangular buffer corruption
cannot be mistaken for Monte Carlo noise or disocclusion. No user file is saved.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import traceback

import bpy
import numpy as np
import OpenImageIO as oiio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input

parser = argparse.ArgumentParser()
parser.add_argument('--device', choices=['CUDA', 'OPTIX'], required=True)
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
args.output.mkdir(parents=True, exist_ok=True)
assert not bpy.app.background
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.view.smooth_view = 120
scene = bpy.context.scene
for ob in list(scene.objects):
    bpy.data.objects.remove(ob, do_unlink=True)
scene.render.engine = 'CYCLES'
scene.render.film_transparent = False
scene.cycles.device = 'GPU'
scene.cycles.preview_samples = 16
scene.cycles.preview_denoising_start_sample = 1
scene.cycles.preview_denoiser = 'OPTIX' if args.device == 'OPTIX' else 'OPENIMAGEDENOISE'
scene.cycles.use_preview_denoising = True
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type = args.device
prefs.get_device_list(args.device)
for device in prefs.devices:
    device.use = device.type == args.device
scene.world.use_nodes = True
background = scene.world.node_tree.nodes.get('Background')
background.inputs['Color'].default_value = (0.4, 0.4, 0.4, 1)
background.inputs['Strength'].default_value = 1
light = bpy.data.objects.new('Navigation test light', bpy.data.lights.new('Light', 'AREA'))
scene.collection.objects.link(light)
tree = bpy.data.node_groups.new('Navigation buffer regression', 'LPENodeTree')
bpy.context.view_layer.lpe_node_tree = tree
source = tree.nodes.new('LPENodeLight')
item_input(source).default_value = light
offset = tree.nodes.new('LPENodeLightOffset')
offset.value = 0.5
manager = tree.nodes.new('LPENodeSceneEdit')
tree.links.new(source.outputs[0], offset.inputs[0])
tree.links.new(offset.outputs[0], item_input(manager))
view = next(area for area in bpy.context.screen.areas if area.type == 'VIEW_3D')
region = next(region for region in view.regions if region.type == 'WINDOW')
view.spaces.active.overlay.show_overlays = False
view.spaces.active.show_gizmo = False
view.spaces.active.shading.type = 'RENDERED'
stage = 0
orbit = 0
phase = None
frames = []
baselines = {}
failures = []


def capture():
    if stage > 8:
        return None
    if phase is None:
        return 0.02
    try:
        # Capture the actual window, after Blender composites the render and
        # overlays. POST_PIXEL's framebuffer can be the transparent overlay.
        path = args.output / 'current.png'
        bpy.ops.screen.screenshot(filepath=str(path))
        image = oiio.ImageInput.open(str(path))
        pixels = np.asarray(image.read_image(format=oiio.FLOAT))[:, :, :3]
        image.close()
        h = pixels.shape[0]
        rgb = pixels[h - region.y - region.height + 110:h - region.y - 50,
                     region.x + 50:region.x + region.width - 50]
        # Sample all 16 x 16 blocks, including the middle, instead of only a
        # settled screenshot or an image-wide mean which could hide black tiles.
        blocks = [float(block.mean()) for rows in np.array_split(rgb, 16, axis=0)
                  for block in np.array_split(rows, 16, axis=1)]
        mean = float(rgb.mean())
        if phase.endswith('baseline'):
            baselines[phase.split('_')[0]] = mean
        reference = baselines.get(phase.split('_')[0], mean)
        record = {'phase': phase, 'mean': mean, 'min_block': min(blocks), 'max_block': max(blocks)}
        frames.append(record)
        if reference < 0.05 or min(blocks) < reference * 0.7 or max(blocks) > reference * 1.3:
            failures.append(record)
            if len(failures) <= 3:
                np.save(args.output / ('bad_frame_%d.npy' % len(failures)), rgb)
        return 0.02
    except BaseException:
        traceback.print_exc()
        os._exit(1)


def tick():
    global stage, phase, orbit
    try:
        if stage in (0, 3, 6):
            phase = ('denoised', 'raw', 'muted')[stage // 3] + '_baseline'
            stage += 1
            view.tag_redraw()
            return 1
        if stage in (1, 4, 7):
            phase = phase.split('_')[0] + '_navigation'
            with bpy.context.temp_override(area=view, region=region):
                bpy.ops.view3d.view_orbit(type='ORBITLEFT' if orbit % 2 == 0 else 'ORBITRIGHT')
            orbit += 1
            if orbit < 12:
                return 0.05
            stage += 1
            orbit = 0
            return 2
        if stage == 2:
            phase = None
            scene.cycles.use_preview_denoising = False
            scene.update_tag()
            stage = 3
            return 4
        if stage == 5:
            phase = None
            manager.mute = True
            stage = 6
            return 4
        stage = 9
        (args.output / 'frames.json').write_text(json.dumps(frames, indent=2), encoding='utf8')
        for name in ('denoised', 'raw', 'muted'):
            count = sum(frame['phase'] == name + '_navigation' for frame in frames)
            assert count >= 3, (name, count)
        assert not failures, failures[:3]
        print('PASS: all captured navigation frames remain spatially complete', len(frames), flush=True)
        bpy.ops.wm.quit_blender()
        return None
    except BaseException:
        traceback.print_exc()
        os._exit(1)


bpy.app.timers.register(tick, first_interval=15)
bpy.app.timers.register(capture, first_interval=15.2)
