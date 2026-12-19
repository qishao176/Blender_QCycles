# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Select public LPE passes in Render Result while F12 sampling is still running.

Run in a real window with --enable-event-simulate and
CYCLES_DISPLAY_PASS_TRACE=1. No fixture or user file is saved.
"""
import argparse
import ctypes
import os
from pathlib import Path
import re
import sys
import time
import traceback

import bpy
import numpy as np
import OpenImageIO as oiio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_sss_passes import setup
from cycles_lpe_passes import item_input
from cycles import engine

parser = argparse.ArgumentParser()
parser.add_argument('--device', choices=['CUDA', 'OPTIX'], required=True)
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--trace-log', type=Path, required=True)
args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
args.output.mkdir(parents=True, exist_ok=True)
assert not bpy.app.background
bpy.context.window.scene = bpy.data.scenes.new('Live LPE output display')
scene, material, _, _, red, ground = setup(args.device, reset=False)
scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0
scene.render.resolution_x = scene.render.resolution_y = 256
scene.cycles.samples = 1000000
scene.cycles.time_limit = 45
scene.cycles.use_denoising = args.device == 'OPTIX'
scene.cycles.denoiser = 'OPTIX' if args.device == 'OPTIX' else 'OPENIMAGEDENOISE'
scene.render.use_lock_interface = False
scene.render.use_compositing = False
scene.view_settings.view_transform = 'Standard'
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.view.render_display_type = 'NONE'
material.node_tree.nodes.clear()
diffuse = material.node_tree.nodes.new('ShaderNodeBsdfDiffuse')
shader_output = material.node_tree.nodes.new('ShaderNodeOutputMaterial')
material.node_tree.links.new(diffuse.outputs[0], shader_output.inputs[0])
ground.data.materials.clear()
ground.data.materials.append(material)
red.data.color = (1, 0, 0)
blue = red.copy()
blue.data = red.data.copy()
blue.data.color = (0, 0, 1)
blue.location.x *= -1
blue.rotation_euler.z *= -1
scene.collection.objects.link(blue)
sphere = next(ob for ob in scene.objects if ob.type == 'MESH' and ob != ground)
tree = bpy.data.node_groups.new('Live LPE display', 'LPENodeTree')
bpy.context.view_layer.lpe_node_tree = tree
output = tree.nodes.new('LPENodeOutput')
output.output_mode = 'RENDER_ONLY'


def add_output(name, socket):
    output.path_items.new(name)
    index = len(output.path_items) - 1
    tree.links.new(socket, item_input(output, index))


lights = []
for name, light in (('Red', red), ('Blue', blue)):
    node = tree.nodes.new('LPENodeLight')
    item_input(node).default_value = light
    lights.append(node)
    add_output(name, node.outputs['Total Light'])
target = tree.nodes.new('LPENodeObject')
item_input(target).default_value = sphere
add_output('Mask', target.outputs['Mask'])
math = tree.nodes.new('ShaderNodeMath')
math.operation = 'MULTIPLY'
math.inputs[1].default_value = 0.25
tree.links.new(target.outputs['Mask'], math.inputs[0])
add_output('Quarter', math.outputs[0])
constant = tree.nodes.new('ShaderNodeRGB')
constant.outputs[0].default_value = (0.05, 0.2, 0.8, 1)
add_output('Constant', constant.outputs[0])
caster = tree.nodes.new('LPENodeObject')
item_input(caster).default_value = sphere
receiver = tree.nodes.new('LPENodeObject')
item_input(receiver).default_value = ground
tree.links.new(lights[0].outputs[0], caster.inputs['Light Path'])
tree.links.new(caster.outputs['Shadow'], receiver.inputs['Light Path'])
add_output('Shadow', receiver.outputs[0])
offset = tree.nodes.new('LPENodeLightOffset')
offset.value = 0.5
manager = tree.nodes.new('LPENodeSceneEdit')
post = tree.nodes.new('LPENodeLightOffset')
post.value = 0.25
tree.links.new(lights[0].outputs[0], offset.inputs[0])
tree.links.new(offset.outputs[0], item_input(manager))
tree.links.new(manager.outputs[0], post.inputs[0])
add_output('Edited', post.outputs[0])
# The active node Viewer must not hijack an explicitly chosen final-render pass.
viewer = tree.nodes.new('LPENodeViewer')
tree.links.new(lights[1].outputs[0], viewer.inputs[0])
assert tree.state_error == '', tree.state_error
layer = bpy.context.view_layer
layer.update()
names = [entry[0] for entry in engine.list_render_passes(scene, layer)]
targets = ['LPE_Red', 'LPE_Blue', 'LPE_Mask', 'LPE_Quarter', 'LPE_Constant', 'LPE_Shadow', 'LPE_Edited',
           'Combined', 'LPE_Red', 'Combined']
assert all(name in names for name in targets), names
area = next(area for area in bpy.context.screen.areas if area.type == 'VIEW_3D')
area.type = 'IMAGE_EDITOR'
space = area.spaces.active
region = next(region for region in area.regions if region.type == 'WINDOW')


class ImageUserDNA(ctypes.Structure):
    # Same native ImageUser selection field as the Render Result menu.
    _fields_ = [('scene', ctypes.c_void_p), ('framenr', ctypes.c_int),
               ('frames', ctypes.c_int), ('offset', ctypes.c_int), ('sfra', ctypes.c_int),
               ('cycl', ctypes.c_char), ('eye', ctypes.c_char), ('render_pass', ctypes.c_short),
               ('tile', ctypes.c_int), ('multi_index', ctypes.c_short), ('view', ctypes.c_short),
               ('layer', ctypes.c_short), ('flag', ctypes.c_short)]


phase, index = 'start', 0
selected_at = 0
deadline = time.monotonic() + 120
colors = {}
cancelled = False


def capture(name):
    path = args.output / (name + '.png')
    bpy.ops.screen.screenshot(filepath=str(path))
    image = oiio.ImageInput.open(str(path))
    pixels = np.asarray(image.read_image(format=oiio.FLOAT))[:, :, :3]
    image.close()
    x = region.x + region.width // 2
    y = pixels.shape[0] - region.y - region.height // 2
    return pixels[y - 16:y + 16, x - 16:x + 16].mean(axis=(0, 1))


def tick():
    global phase, index, selected_at, cancelled
    try:
        assert time.monotonic() < deadline, 'LPE render display timeout'
        if phase == 'start':
            bpy.ops.render.render('INVOKE_DEFAULT')
            phase = 'select'
            return 3
        running = bpy.app.is_job_running('RENDER')
        if phase == 'done':
            if running:
                if not cancelled:
                    bpy.context.window.event_simulate(type='ESC', value='PRESS')
                    cancelled = True
                return 0.5
            text = args.trace_log.read_text(encoding='utf8', errors='replace')
            samples = [int(n) for n in re.findall(r'\[Cycles display\].*samples=(\d+)', text)]
            assert samples and samples == sorted(samples), samples
            assert 'Illegal address' not in text and 'Invalid source buffer' not in text
            assert 'Unable to evaluate LPE display' not in text
            for name, channel in (('LPE_Red', 0), ('LPE_Blue', 2)):
                color = colors[name]
                assert color[channel] > 0.05 and color[channel] > color[2 - channel] * 1.5, (name, color)
            assert colors['LPE_Mask'].mean() > 0.5, colors
            assert 0.2 < colors['LPE_Quarter'].mean() < colors['LPE_Mask'].mean() * 0.85, colors
            assert colors['LPE_Constant'][2] > 0.5 and colors['LPE_Constant'][2] > colors['LPE_Constant'][0] * 2, colors
            assert colors['LPE_Shadow'].mean() > 0.1, colors
            assert 0.05 < colors['LPE_Edited'][0] < colors['LPE_Red'][0] * 0.85, colors
            print('PASS: live LPE raw, Mask, expression, shadow and Combined switching', args.device, colors, flush=True)
            bpy.ops.wm.quit_blender()
            return None
        assert running, 'Render ended before pass switching completed'
        if phase == 'select':
            space.image = bpy.data.images['Render Result']
            user = space.image_user
            dna = ImageUserDNA.from_address(user.as_pointer())
            assert dna.render_pass == user.multilayer_pass and dna.sfra == user.frame_start
            assert dna.layer == user.multilayer_layer and dna.tile == user.tile
            dna.render_pass = names.index(targets[index])
            area.tag_redraw()
            selected_at = time.monotonic()
            phase = 'wait'
            return 0.1
        target = targets[index]
        lines = [line for line in args.trace_log.read_text(encoding='utf8', errors='replace').splitlines()
                 if '[Cycles display] name=' in line]
        assert time.monotonic() - selected_at < 20, (target, lines[-3:])
        if not lines or ('name=' + target + ' ') not in lines[-1] or time.monotonic() - selected_at < 1:
            return 0.1
        with bpy.context.temp_override(area=area, region=region):
            bpy.ops.image.view_all()
        colors[target] = capture(target)
        print('DISPLAY', target, colors[target], flush=True)
        index += 1
        phase = 'done' if index == len(targets) else 'select'
        return 0.1
    except BaseException:
        traceback.print_exc()
        os._exit(1)


bpy.app.timers.register(tick, first_interval=1)
