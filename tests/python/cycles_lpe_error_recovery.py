# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Keep a real rendered viewport alive across invalid shadow links and materials."""
import argparse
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
parser.add_argument('--device', choices=['CPU', 'CUDA', 'OPTIX'], default='CUDA')
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
args.output.mkdir(parents=True, exist_ok=True)
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.cycles.preview_samples = 4
scene.cycles.use_preview_denoising = False
prefs = bpy.context.preferences.addons['cycles'].preferences
if args.device != 'CPU':
    prefs.compute_device_type = args.device
    prefs.get_device_list(args.device)
    for device in prefs.devices:
        device.use = device.type == args.device
    scene.cycles.device = 'GPU'
bpy.context.preferences.view.show_splash = False
tree = bpy.data.node_groups.new('Invalid shadow recovery', 'LPENodeTree')
bpy.context.view_layer.lpe_node_tree = tree
source = tree.nodes.new('LPENodeLight')
item_input(source).default_value = bpy.data.objects['Light']
caster = tree.nodes.new('LPENodeObject')
item_input(caster).default_value = bpy.data.objects['Cube']
viewer = tree.nodes.new('LPENodeViewer')
tree.links.new(source.outputs[0], caster.inputs['Light Path'])
tree.links.new(source.outputs[0], viewer.inputs[0])
view = next(area for area in bpy.context.screen.areas if area.type == 'VIEW_3D')
other = next(area for area in bpy.context.screen.areas if area.type == 'PROPERTIES')
other.type = 'NODE_EDITOR'
other.spaces.active.tree_type = 'LPENodeTree'
space = view.spaces.active
space.region_3d.view_perspective = 'CAMERA'
space.overlay.show_floor = space.overlay.show_axis_x = space.overlay.show_axis_y = False
space.overlay.show_cursor = space.overlay.show_outline_selected = space.overlay.show_extras = False
space.show_gizmo = False
scene.view_settings.view_transform = 'Standard'
region = next(r for r in view.regions if r.type == 'WINDOW')
ground_mesh = bpy.data.meshes.new('Shadow receiver')
ground_mesh.from_pydata([(-8,-8,-1.1), (8,-8,-1.1), (8,8,-1.1), (-8,8,-1.1)], [], [(0,1,2,3)])
ground = bpy.data.objects.new('Receiver', ground_mesh)
scene.collection.objects.link(ground)
receiver = tree.nodes.new('LPENodeObject')
item_input(receiver).default_value = ground
tree.links.new(caster.outputs['Shadow'], receiver.inputs['Light Path'])
space.shading.type = 'RENDERED'
popups = []
popup_menu = bpy.types.WindowManager.popup_menu


def recording_popup(self, draw, **kwargs):
    popups.append(kwargs.get('title'))
    return popup_menu(self, draw, **kwargs)


bpy.types.WindowManager.popup_menu = recording_popup
stage = 0


def check_pixels(name, black):
    path = args.output / (name + '.png')
    bpy.ops.screen.screenshot(filepath=str(path))
    image = oiio.ImageInput.open(str(path))
    try:
        rgb = np.asarray(image.read_image(oiio.FLOAT))[:, :, :3]
        x, y = region.x + region.width // 2, rgb.shape[0] - region.y - region.height // 2
        center = rgb[y - 40:y + 40, x - 40:x + 40]
        value = float(np.quantile(center, .95))
    finally:
        image.close()
    print(name, 'p95', value, flush=True)
    assert (value < .015 if black else value > .06), (name, value)


def tick():
    global stage
    try:
        assert space.shading.type == 'RENDERED' and not popups, (stage, popups)
        if stage == 0:
            check_pixels('valid_light', False)
            tree.links.new(caster.outputs['Shadow'], viewer.inputs[0])
            assert 'Shadow requires' in tree.state_error
        elif stage == 1:
            check_pixels('invalid_link', True)
            tree.links.new(source.outputs[0], viewer.inputs[0])
            assert tree.state_error == ''
        elif stage == 2:
            check_pixels('repaired_link', False)
            space.region_3d.pause_render = True
            assert space.region_3d.pause_render
            tree.links.new(caster.outputs['Shadow'], viewer.inputs[0])
        elif stage == 3:
            check_pixels('paused_invalid', True)
            space.region_3d.pause_render = False
            tree.links.new(receiver.outputs[0], viewer.inputs[0])
            ground.is_shadow_catcher = True
        elif stage == 4:
            check_pixels('unsupported_catcher', True)
            ground.is_shadow_catcher = False
        elif stage == 5:
            check_pixels('repaired_catcher', False)
            # An unselected Render Only branch should never replace the live image.
            output = tree.nodes.new('LPENodeOutput')
            output.path_items.new('UnselectedShadow')
            output.output_mode = 'RENDER_ONLY'
            tree.links.new(caster.outputs['Shadow'], item_input(output))
            tree.links.new(source.outputs[0], viewer.inputs[0])
        elif stage == 6:
            check_pixels('unselected_render_only', False)
            print('PASS: black shadow preview, same-session recovery, paused edits and Render Only isolation', flush=True)
            bpy.types.WindowManager.popup_menu = popup_menu
            bpy.ops.wm.quit_blender()
            return None
        stage += 1
        return 5
    except BaseException:
        traceback.print_exc()
        os._exit(1)


bpy.app.timers.register(tick, first_interval=15)
