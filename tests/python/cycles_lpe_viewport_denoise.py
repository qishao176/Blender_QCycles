# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Real-window LPE -> native denoiser -> display, including paused edits.

Run without --background, with LPE_TRACE=1 for pipeline/reset evidence.
"""
import argparse
import os
from pathlib import Path
import sys
import time
import traceback

import bpy
import numpy as np
import OpenImageIO as oiio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input

parser = argparse.ArgumentParser()
parser.add_argument('--device', choices=['CUDA', 'OPTIX'], default='CUDA')
parser.add_argument('--denoiser', choices=['OPTIX', 'OPENIMAGEDENOISE'], default='OPENIMAGEDENOISE')
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--merge', action='store_true')
parser.add_argument('--trace-log', type=Path)
args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
args.output.mkdir(parents=True, exist_ok=True)
assert not bpy.app.background
with bpy.data.libraries.load(str(Path(__file__).resolve().parents[1] / 'LPE/Untitled.blend')) as (a, b):
    b.scenes = [a.scenes[0]]
scene = b.scenes[0]
bpy.context.window.scene = scene
bpy.context.preferences.view.show_splash = False
light = next(ob for ob in scene.objects if ob.type == 'LIGHT')
light.data.color = (0.8, 0.6, 0.4)
light.data.energy = 500
light.data.exposure = 0
light.data.use_temperature = False
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type = args.device
prefs.get_device_list(args.device)
for device in prefs.devices:
    device.use = device.type == args.device
scene.cycles.device = 'GPU'
scene.cycles.preview_samples = 4
scene.cycles.preview_pause = False
scene.cycles.use_preview_denoising = False
scene.cycles.preview_denoiser = args.denoiser
scene.cycles.preview_denoising_start_sample = 1
scene.render.use_compositing = False
tree = bpy.data.node_groups.new('LPE post denoise test', 'LPENodeTree')
bpy.context.view_layer.lpe_node_tree = tree
source = tree.nodes.new('LPENodeLight')
item_input(source).default_value = light
offset = tree.nodes.new('LPENodeLightOffset')
offset.value = 0.5
manager = tree.nodes.new('LPENodeSceneEdit')
tree.links.new(source.outputs[0], offset.inputs[0])
tree.links.new(offset.outputs[0], item_input(manager))
preview_socket = offset.outputs[0]
if args.merge:
    other = light.copy()
    other.data = light.data.copy()
    other.location.x *= -1
    scene.collection.objects.link(other)
    second = tree.nodes.new('LPENodeLight')
    item_input(second).default_value = other
    second_offset = tree.nodes.new('LPENodeLightOffset')
    second_offset.value = 0.75
    second_manager = tree.nodes.new('LPENodeSceneEdit')
    tree.links.new(second.outputs[0], second_offset.inputs[0])
    tree.links.new(second_offset.outputs[0], item_input(second_manager))
    merge = tree.nodes.new('LPENodeMerge')
    tree.links.new(manager.outputs[0], merge.inputs[0])
    tree.links.new(second_manager.outputs[0], merge.inputs[0])
    preview_socket = merge.outputs[0]
view = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
view.spaces.active.region_3d.view_perspective = 'CAMERA'
view.spaces.active.overlay.show_overlays = False
view.spaces.active.shading.type = 'RENDERED'
editor = next(a for a in bpy.context.screen.areas if a.type == 'PROPERTIES')
editor.type = 'NODE_EDITOR'
editor.spaces.active.tree_type = 'LPENodeTree'
stage = 0
viewer = None
images = {}
drag_index = 0
drag_timings = []
light_location = light.location.copy()


def mark(text):
    print('DENOISE STEP:', text, flush=True)
    print('DENOISE STEP:', text, file=sys.stderr, flush=True)


def snapshot(name):
    path = args.output / (name + '.png')
    bpy.ops.screen.screenshot(filepath=str(path))
    source = oiio.ImageInput.open(str(path))
    assert source
    pixels = np.asarray(source.read_image(format=oiio.FLOAT))[:, :, :3]
    source.close()
    # Exclude controls and borders; keep the central rendered region.
    h = pixels.shape[0]
    x0, x1 = view.x + view.width // 5, view.x + view.width * 4 // 5
    y0, y1 = h - view.y - view.height * 4 // 5, h - view.y - view.height // 5
    images[name] = pixels[y0:y1, x0:x1].copy()
    assert images[name].max() > 0.02, name
    return images[name]


def changed(a, b):
    delta = float(np.abs(images[a] - images[b]).mean())
    print('DISPLAY DELTA', a, b, delta, flush=True)
    assert delta > 0.0001, (a, b, delta)


def verify_interaction_trace():
    if args.trace_log is None:
        return
    phases = {}
    current = None
    lines = args.trace_log.read_text(encoding='utf8', errors='replace').splitlines()
    completed = [line for line in lines if '[LPE] post denoise' in line]
    backend = 'OptiX' if args.denoiser == 'OPTIX' else 'OpenImageDenoise'
    assert completed and all('backend=' + backend in line and 'device=NVIDIA' in line
                             for line in completed), 'Native denoiser fell back; use a supported device/backend pair'
    for line in lines:
        if line.startswith('DENOISE STEP:'):
            current = line.partition(': ')[2]
            phases[current] = []
        elif current:
            phases[current].append(line)
    for name in ('continuous node drag', 'light movement', 'viewport navigation'):
        during = phases['begin ' + name]
        settled = phases['end ' + name]
        assert not any('post denoise' in line for line in during), name
        count = sum('post denoise' in line for line in settled)
        assert count >= 1, (name, 'must resume denoising when idle')
        if name == 'continuous node drag':
            assert count == 1, ('coalesce the drag into one denoise', count)
            assert not any('RESET viewport' in line for line in during + settled)
    print('PASS: interaction suppression, idle wake, coalescing and unchanged node-drag samples', flush=True)


def tick():
    global stage, viewer, drag_index
    try:
        if stage == 0:
            snapshot('combined_raw')
            mark('native viewport denoising on, no Viewer')
            scene.cycles.use_preview_denoising = True
            scene.update_tag()
            stage += 1
            return 6
        if stage == 1:
            scene.cycles.preview_pause = True
        elif stage == 2:
            snapshot('combined_denoised')
            changed('combined_raw', 'combined_denoised')
            mark('paused neutral Light Edit still denoises Combined')
            offset.value = 1
            stage = 20
            return 2
        elif stage == 20:
            snapshot('combined_neutral_denoised')
            changed('combined_denoised', 'combined_neutral_denoised')
            offset.value = 0.5
            stage = 21
            return 2
        elif stage == 21:
            mark('Viewer default off overrides native denoising')
            viewer = tree.nodes.new('LPENodeViewer')
            assert not viewer.use_denoising
            tree.links.new(preview_socket, viewer.inputs[0])
            stage = 3
            return 2
        elif stage == 3:
            snapshot('viewer_raw')
            mark('Viewer denoising on while paused')
            viewer.use_denoising = True
        elif stage == 4:
            snapshot('viewer_denoised')
            changed('viewer_raw', 'viewer_denoised')
            mark('begin continuous node drag')
            stage = 30
            return 0.04
        elif stage == 30:
            started = time.perf_counter()
            offset.value = 0.5 - 0.375 * drag_index / 19
            duration = (time.perf_counter() - started) * 1000
            drag_timings.append(duration)
            drag_index += 1
            if drag_index < 20:
                return 0.04
            mark('end continuous node drag')
            print('PARAMETER CALLBACK MS median/p95:', np.percentile(drag_timings, [50, 95]), flush=True)
            assert np.percentile(drag_timings, 95) < 100
            stage = 5
            return 2
        elif stage == 5:
            snapshot('viewer_edited_denoised')
            changed('viewer_denoised', 'viewer_edited_denoised')
            assert images['viewer_edited_denoised'].mean() < images['viewer_denoised'].mean()
            mark('Viewer denoising off while paused')
            viewer.use_denoising = False
        elif stage == 6:
            snapshot('viewer_edited_raw')
            changed('viewer_edited_denoised', 'viewer_edited_raw')
            mark('global denoising off; Viewer retains its own control')
            scene.cycles.preview_pause = False
            scene.cycles.use_preview_denoising = False
            scene.update_tag()
            stage += 1
            return 5
        elif stage == 7:
            scene.cycles.preview_pause = True
        elif stage == 8:
            snapshot('independent_raw')
            mark('Viewer denoising on with native switch off')
            viewer.use_denoising = True
        elif stage == 9:
            snapshot('independent_denoised')
            changed('independent_raw', 'independent_denoised')
            mark('begin light movement')
            scene.cycles.preview_pause = False
            drag_index = 0
            stage = 40
            return 0.04
        elif stage == 40:
            light.location.x = light_location.x + 0.2 * (drag_index % 2)
            light.update_tag()
            drag_index += 1
            if drag_index < 16:
                return 0.04
            mark('end light movement')
            stage = 41
            return 3
        elif stage == 41:
            snapshot('light_settled')
            changed('independent_denoised', 'light_settled')
            mark('begin viewport navigation')
            view.spaces.active.region_3d.view_perspective = 'PERSP'
            drag_index = 0
            stage = 42
            return 0.04
        elif stage == 42:
            region = next(r for r in view.regions if r.type == 'WINDOW')
            with bpy.context.temp_override(area=view, region=region):
                bpy.ops.view3d.view_orbit(type='ORBITLEFT' if drag_index % 2 == 0 else 'ORBITRIGHT')
            drag_index += 1
            if drag_index < 12:
                return 0.05
            mark('end viewport navigation')
            stage = 43
            return 3
        elif stage == 43:
            snapshot('navigation_settled')
            changed('light_settled', 'navigation_settled')
            verify_interaction_trace()
            mark('PASS: native post-LPE denoise and paused independent Viewer controls')
            bpy.ops.wm.quit_blender()
            return None
        stage += 1
        return 2
    except BaseException:
        traceback.print_exc()
        os._exit(1)


bpy.app.timers.register(tick, first_interval=15)
