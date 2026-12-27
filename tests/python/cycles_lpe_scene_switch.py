# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Run with factory startup in a window to exercise scene replacement during Cycles IPR."""
import os
import traceback

import bpy
from cycles import engine, viewport

# A stale scene can still point to readable memory. Check the callback order
# even when the allocator happens to hide the invalid access.
reset = engine.reset
sync_viewer = viewport.sync_viewer
sync = engine.sync
events = []
synced = set()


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
    synced.add(depsgraph.scene.session_uid)
    return result


engine.reset = track_reset
viewport.sync_viewer = track_viewer
engine.sync = track_sync

window = bpy.context.window
area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
space = area.spaces.active
original = window.scene
original.render.engine = 'CYCLES'
original.cycles.preview_samples = 2
original.cycles.use_preview_denoising = False
space.shading.type = 'RENDERED'
step = 0


def switch_scene():
    global step
    try:
        assert space.shading.type == 'RENDERED'
        if window.scene.session_uid not in synced:
            return 0.1
        synced.clear()
        if step == 8:
            assert window.scene == original
            engine.reset = reset
            viewport.sync_viewer = sync_viewer
            engine.sync = sync
            print("PASS: Cycles rendered viewport scene switching", flush=True)
            bpy.ops.wm.quit_blender()
            return None
        if step % 2 == 0:
            assert window.scene == original
            assert bpy.ops.scene.new(type='EMPTY') == {'FINISHED'}
            assert window.scene != original
            window.scene.render.engine = 'CYCLES'
            window.scene.cycles.preview_samples = 2
            window.scene.cycles.use_preview_denoising = False
        else:
            empty = window.scene
            window.scene = original
            bpy.data.scenes.remove(empty)
        step += 1
        print("Scene switch", step, window.scene.name, flush=True)
        area.tag_redraw()
        return 0.6
    except Exception:
        traceback.print_exc()
        os._exit(1)


bpy.app.timers.register(switch_scene, first_interval=2.0)
