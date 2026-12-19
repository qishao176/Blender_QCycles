# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0

"""Real-window LPE regression. Run with --factory-startup (without --background).

Example: blender --factory-startup --python cycles_lpe_viewport.py -- --device CUDA
Uses timers so rendering and window events actually run between edits. Exits with
a nonzero process status on failure; only the test's factory-startup scene is used.
"""
import argparse
import os
from pathlib import Path
import sys
import time
import traceback

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles_sss_passes import read_passes, close

parser = argparse.ArgumentParser()
parser.add_argument('--device', choices=['CUDA', 'OPTIX'], default='CUDA')
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--shadow', action='store_true')
args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
assert not bpy.app.background
bpy.context.preferences.view.show_splash = False
args.output.mkdir(parents=True, exist_ok=True)


def mark(text):
    print(f'LPE GUI {time.monotonic():.3f}: {text}', flush=True)
    with (args.output / 'progress.txt').open('a', encoding='utf8') as file:
        file.write(text + '\n')


scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.render.use_compositing = False
scene.cycles.use_preview_denoising = False
scene.cycles.preview_samples = 0
scene.cycles.use_preview_adaptive_sampling = False
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type = args.device
prefs.get_device_list(args.device)
assert any(d.type == args.device for d in prefs.devices)
for device in prefs.devices:
    device.use = device.type == args.device
scene.cycles.device = 'GPU'
scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
scene.render.image_settings.file_format = 'OPEN_EXR_MULTILAYER'
scene.render.image_settings.color_depth = '32'
tree = bpy.data.node_groups.new('Live and Paused LPE', 'LPENodeTree')
bpy.context.view_layer.lpe_node_tree = tree
source = tree.nodes.new('LPENodeLight')
item_input(source).default_value = bpy.data.objects['Light']
hsv = tree.nodes.new('LPENodeLightOffset')
hsv.value = 0.5
edit = tree.nodes.new('LPENodeSceneEdit')
output = tree.nodes.new('LPENodeOutput')
output.path_items.new('Reference')
tree.links.new(source.outputs[0], item_input(output))
output.path_items.new('Edited')
tree.links.new(source.outputs[0], hsv.inputs[0])
tree.links.new(hsv.outputs[0], item_input(edit))
tree.links.new(edit.outputs[0], item_input(output, 1))
mix = tree.nodes.new('ShaderNodeMixRGB')
mix.blend_type = 'MULTIPLY'
mix.inputs[0].default_value = 1
mix.inputs[2].default_value = (0.2, 0.5, 0.8, 1)
tree.links.new(edit.outputs[0], mix.inputs[1])
viewer = tree.nodes.new('LPENodeViewer')
tree.links.new(mix.outputs[0], viewer.inputs[0])
for index, node in enumerate((source, hsv, edit, mix, viewer)):
    node.location = (index * 230, 0)
output.location = (690, -260)
if args.shadow:
    mesh = bpy.data.meshes.new('Catcher Mesh')
    mesh.from_pydata([(-6, -6, -1.05), (6, -6, -1.05), (6, 6, -1.05), (-6, 6, -1.05)],
                    [], [(0, 1, 2, 3)])
    ground = bpy.data.objects.new('Shadow Receiver', mesh)
    scene.collection.objects.link(ground)
    ground.is_shadow_catcher = True
    shadow = tree.nodes.new('LPENodeShadowCatcher')
    output.path_items.new('Shadow')
    tree.links.new(shadow.outputs['Shadow'], item_input(output, 2))
    output.path_items.new('ShadowMask')
    tree.links.new(shadow.outputs['Shadow Mask'], item_input(output, 3))
view = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
view.spaces.active.region_3d.view_perspective = 'CAMERA'
view.spaces.active.shading.type = 'RENDERED'
stage = 0
retries = 0
previous = None


def capture(name):
    assert bpy.ops.node.lpe_capture_viewport() == {'FINISHED'}
    path = args.output / (name + '.exr')
    bpy.data.images['Render Result'].save_render(str(path), scene=scene)
    return read_passes(path)


def verify(result, value, screen=False):
    reference = result['LPE_Reference']
    assert reference.max() > 0.01
    close(result['LPE_Edited'], reference * value, 'IPR source-light edit')
    color = np.array([0.2, 0.5, 0.8])
    expected = 1 - (1 - reference * value) * (1 - color) if screen else reference * value * color
    close(result['LPE Viewer'], expected, 'IPR image expression')


def tick():
    global stage, previous, retries
    try:
        mark(f'Stage {stage}')
        if stage == 0:
            scene.cycles.preview_pause = True
        elif stage == 1:
            try:
                previous = capture('initial')
            except RuntimeError:
                bpy.ops.screen.screenshot(filepath=str(args.output / 'capture_failure.png'))
                retries += 1
                if retries >= 12:
                    raise
                scene.cycles.preview_pause = False
                stage = 0
                return 5
            verify(previous, 0.5)
            hsv.value = 0.8
        elif stage == 2:
            result = capture('paused_edit')
            verify(result, 0.8)
            close(result['Combined'], previous['Combined'] + previous['LPE_Reference'] * 0.3,
                  'Paused Combined includes the light edit delta')
            close(result['LPE_Reference'], previous['LPE_Reference'],
                  'Paused source samples remain identical')
            mix.blend_type = 'SCREEN'
        elif stage == 3:
            result = capture('paused_screen')
            verify(result, 0.8, screen=True)
            bpy.ops.screen.screenshot(filepath=str(args.output / 'paused.png'))
            scene.cycles.preview_pause = False
            hsv.value = 0.3
            assert bpy.ops.node.lpe_update_lighting(
                node_identifier=edit.node_identifier, prefer_viewport=True) == {'FINISHED'}
        elif stage == 4:
            scene.cycles.preview_pause = True
        elif stage == 5:
            result = capture('live_edit')
            verify(result, 0.3, screen=True)
            mix.blend_type = 'MULTIPLY'
            viewer.mute = True
        elif stage == 6:
            capture('viewer_disabled')
            viewer.mute = False
        elif stage == 7:
            verify(capture('viewer_reenabled'), 0.3)
            bpy.ops.screen.screenshot(filepath=str(args.output / 'reenabled.png'))
            # Resume after a genuine camera change to test input-cache invalidation.
            scene.camera.location.x += 1
            scene.cycles.preview_pause = False
        elif stage == 8:
            scene.cycles.preview_pause = True
        elif stage == 9:
            verify(capture('camera_changed'), 0.3)
            bpy.ops.screen.screenshot(filepath=str(args.output / 'camera_changed.png'))
            mark('PASS: real IPR initialization, paused/live edits, nonlinear Viewer, toggling, camera reset')
            if args.shadow:
                tree.links.new(shadow.outputs['Shadow'], viewer.inputs[0])
            else:
                bpy.ops.wm.quit_blender()
                return None
        elif stage == 10:
            result = capture('shadow_color')
            close(result['LPE Viewer'], result['LPE_Shadow'], 'Live native shadow factor')
            bpy.ops.screen.screenshot(filepath=str(args.output / 'shadow_color.png'))
            tree.links.new(shadow.outputs['Shadow Mask'], viewer.inputs[0])
        elif stage == 11:
            result = capture('shadow_mask')
            mask = result['LPE_ShadowMask']
            assert mask.ndim == 2 and mask.max() > 0.01
            close(mask, 1 - np.clip(result['LPE_Shadow'].mean(axis=2), 0, 1),
                  'Viewport shadow mask follows the native factor')
            close(result['LPE Viewer'], np.repeat(mask[:, :, None], 3, axis=2), 'Live Float shadow preview')
            bpy.ops.screen.screenshot(filepath=str(args.output / 'shadow_mask.png'))
            mark('PASS: real IPR Shadow Catcher color and Float Mask')
            bpy.ops.wm.quit_blender()
            return None
        stage += 1
        return 3
    except Exception:
        mark(traceback.format_exc())
        sys.stdout.flush()
        os._exit(1)


mark('Initialized ' + args.device)
bpy.app.timers.register(tick, first_interval=8)
