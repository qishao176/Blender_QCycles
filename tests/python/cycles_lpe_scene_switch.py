# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Run in a fresh Blender window with --factory-startup -P cycles_lpe_scene_switch.py.

Append -- --dlss for OptiX progressive reconstruction. Add --transparent to keep a
selected shadow pass active while replacing scenes. The test closes its own window.
"""
import os
from pathlib import Path
import sys
import time
import traceback

import bpy
from cycles import engine, viewport

assert '--factory-startup' in sys.argv and not bpy.app.background and not bpy.data.filepath

# A stale scene can still point to readable memory. Check the callback order
# even when the allocator happens to hide the invalid access.
reset = engine.reset
sync_viewer = viewport.sync_viewer
sync = engine.sync
events = []
synced = {}
transparent = '--transparent' in sys.argv


def track_reset(renderer, data, depsgraph):
    reset(renderer, data, depsgraph)
    events.append('reset')


def track_viewer(context):
    sync_viewer(context)
    events.append('viewer')


def track_sync(renderer, depsgraph, data):
    result = sync(renderer, depsgraph, data)
    if events[-2:] != ['reset', 'viewer']:
        print("Unsafe viewport update order", events[-2:], flush=True)
        os._exit(1)
    events.clear()
    # An unrelated redraw may sync the old evaluated settings after a toggle.
    evaluated = depsgraph.scene_eval.cycles
    synced[depsgraph.scene.session_uid] = (evaluated.use_preview_denoising, evaluated.preview_denoiser)
    return result


engine.reset = track_reset
viewport.sync_viewer = track_viewer
engine.sync = track_sync

dlss = '--dlss' in sys.argv
if dlss:
    prefs = bpy.context.preferences.addons['cycles'].preferences
    prefs.compute_device_type = 'OPTIX'
    prefs.refresh_devices()
    for device in prefs.devices:
        device.use = device.type == 'OPTIX'
    assert prefs.has_dlss_gpu_devices()


def configure(scene):
    scene.render.engine = 'CYCLES'
    c = scene.cycles
    c.device = 'GPU' if dlss else 'CPU'
    c.preview_samples = 4
    c.use_preview_denoising = dlss
    if dlss:
        c.preview_denoiser = 'DLSS'
        c.dlss_progressive = True
        c.dlss_preview_density = 20
        c.denoiser = 'DLSS'
        c.dlss_render_density = 50
        assert c.preview_denoiser == 'DLSS' and c.dlss_progressive


def add_transparent_shadow():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from cycles_lpe_passes import item_input
    from cycles_sss_passes import material
    cube = next(obj for obj in bpy.context.scene.objects if obj.type == 'MESH')
    light = next(obj for obj in bpy.context.scene.objects if obj.type == 'LIGHT')
    cube.data.materials.clear()
    cube.data.materials.append(material('Tint', 'ShaderNodeBsdfTransparent', (0.2, 0.5, 0.8))[0])
    bpy.ops.mesh.primitive_plane_add(size=20, location=(0, 0, -1.2))
    tree = bpy.data.node_groups.new('Shadow during undo', 'LPENodeTree')
    source = tree.nodes.new('LPENodeLight')
    caster = tree.nodes.new('LPENodeObject')
    receiver = tree.nodes.new('LPENodeObject')
    item_input(source).default_value = light
    item_input(caster).default_value = cube
    item_input(receiver).default_value = bpy.context.object
    output = tree.nodes.new('LPENodeOutput')
    output.output_mode = 'ALWAYS'
    output.path_items.clear()
    output.path_items.new('TintedShadow')
    tree.links.new(source.outputs['Total Light'], caster.inputs['Light Path'])
    tree.links.new(caster.outputs['Shadow'], receiver.inputs['Light Path'])
    tree.links.new(receiver.outputs['Total Light'], item_input(output))
    bpy.context.view_layer.lpe_node_tree = tree
    assert tree.state_count == 1 and not tree.state_error, tree.state_error


def exercise():
    # Undo replaces datablocks. Resolve them again after every event loop turn.
    name = bpy.context.scene.name
    for _ in range(4):
        assert bpy.context.scene.name == name
        if transparent:
            assert viewport.catalog(bpy.context).get('LPE_TintedShadow'), 'Missing resident shadow pass'
        assert bpy.ops.scene.new(type='EMPTY') == {'FINISHED'}
        configure(bpy.context.scene)
        other = bpy.context.scene.name
        assert other != name
        yield 'new empty scene'
        assert bpy.context.scene.name == other
        bpy.context.window.scene = bpy.data.scenes[name]
        bpy.data.scenes.remove(bpy.data.scenes[other])
        yield 'switch back and remove scene'

    assert bpy.ops.ed.undo_push(message="Original scene") == {'FINISHED'}
    assert bpy.ops.scene.new(type='EMPTY') == {'FINISHED'}
    configure(bpy.context.scene)
    other = bpy.context.scene.name
    assert bpy.ops.ed.undo_push(message="Empty scene") == {'FINISHED'}
    yield 'push scene change'
    assert bpy.ops.ed.undo() == {'FINISHED'}
    yield 'undo scene change'
    assert bpy.context.scene.name == name and other not in bpy.data.scenes
    assert bpy.ops.ed.redo() == {'FINISHED'}
    yield 'redo scene change'
    assert bpy.context.scene.name == other
    assert bpy.ops.ed.undo() == {'FINISHED'}
    yield 'return to original'
    assert bpy.context.scene.name == name
    if dlss:
        bpy.context.scene.cycles.use_preview_denoising = False
        yield 'disable DLSS'
        bpy.context.scene.cycles.use_preview_denoising = True
        yield 'enable DLSS'
    assert bpy.ops.object.select_all(action='SELECT') == {'FINISHED'}
    assert bpy.ops.object.delete() == {'FINISHED'}
    assert bpy.ops.ed.undo_push(message="Delete objects") == {'FINISHED'}
    yield 'delete objects'
    assert not bpy.context.scene.objects
    assert bpy.ops.ed.undo() == {'FINISHED'}
    yield 'undo delete'
    assert bpy.context.scene.objects
    if transparent:
        assert viewport.catalog(bpy.context).get('LPE_TintedShadow'), 'Missing shadow pass after undo'
        tree = bpy.context.view_layer.lpe_node_tree
        assert tree.state_count == 1 and not tree.state_error, tree.state_error
    assert bpy.ops.ed.redo() == {'FINISHED'}
    yield 'redo delete'
    assert not bpy.context.scene.objects


configure(bpy.context.scene)
if transparent:
    add_transparent_shadow()
next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D').spaces.active.shading.type = 'RENDERED'
steps = exercise()
deadline = time.monotonic() + 60


def switch_scene():
    global deadline
    try:
        area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
        assert area.spaces.active.shading.type == 'RENDERED'
        scene = bpy.context.scene
        expected = (scene.cycles.use_preview_denoising, scene.cycles.preview_denoiser)
        actual = synced.get(scene.session_uid)
        assert time.monotonic() < deadline, ('Viewport failed to sync', scene.name, expected, actual)
        if actual != expected:
            return 0.1
        synced.clear()
        with bpy.context.temp_override(area=area):
            label = next(steps, None)
        if label is None:
            engine.reset = reset
            viewport.sync_viewer = sync_viewer
            engine.sync = sync
            print("PASS: Cycles scene switching and undo/redo", "DLSS" if dlss else "CPU", flush=True)
            bpy.ops.wm.quit_blender()
            return None
        print(label, bpy.context.scene.name, flush=True)
        deadline = time.monotonic() + 30
        return 0.8
    except Exception:
        traceback.print_exc()
        os._exit(1)


bpy.app.timers.register(switch_scene, first_interval=2.0)
