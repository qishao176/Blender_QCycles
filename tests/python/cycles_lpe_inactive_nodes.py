# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""Run in background mode. Check samples and display transfers of a real CPU viewport."""
from pathlib import Path
import sys
import time

import bpy
import _cycles

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cycles_lpe_passes import item_input
from cycles import viewport

scene = bpy.context.scene
scene.cycles.preview_samples = 4
scene.cycles.use_preview_adaptive_sampling = False
scene.cycles.use_preview_denoising = False
scene.render.preview_pixel_size = '8'
scene.render.use_persistent_data = True
scene.cycles.device = 'CPU'
area = next(area for area in bpy.context.screen.areas if area.type == 'VIEW_3D')
space = area.spaces.active
region = next(region for region in area.regions if region.type == 'WINDOW')
space.region_3d.view_perspective = 'CAMERA'
pointer = display = None


class TestViewport(bpy.types.RenderEngine):
    bl_idname = 'CYCLES_TEST_INACTIVE_LPE'
    bl_label = 'Inactive LPE viewport test'

    def render(self, _depsgraph):
        global pointer, display
        pointer = _cycles.create(self.as_pointer(), bpy.context.preferences.as_pointer(),
                                 bpy.data.as_pointer(), area.id_data.as_pointer(), region.as_pointer(),
                                 space.as_pointer(), space.region_3d.as_pointer(), False)
        _cycles.reset(pointer, bpy.data.as_pointer(), graph.as_pointer())
        display = _cycles.viewport_debug_display(pointer)
        assert _cycles.sync(pointer, graph.as_pointer()) is None
        self.end_result(self.begin_result(0, 0, 32, 32))


def state():
    result = _cycles.viewport_debug_state(pointer)
    assert not result['error'], result
    result.update(_cycles.viewport_debug_display(pointer, display))
    return result


def sync_graph(_scene, updated_graph):
    # This is when the UI receives updated IDs. graph.update() clears their recalc flags afterwards.
    if graph.as_pointer() == updated_graph.as_pointer():
        assert _cycles.sync(pointer, graph.as_pointer()) is None


def settle():
    graph.update()
    deadline = time.monotonic() + 30
    while True:
        assert _cycles.sync(pointer, graph.as_pointer()) is None
        result = state()
        if result['progress'] == 1 and result['updates'] and not result['resample_pending']:
            # A queued display-only job runs asynchronously after publishing an RNA edit.
            time.sleep(.15)
            return state()
        assert time.monotonic() < deadline, result
        time.sleep(.02)


def unchanged(before, after):
    fields = ('resets', 'sample', 'updates', 'checksum', 'selected', 'raw_passes', 'outputs')
    for field in fields:
        assert before[field] == after[field], (field, before, after)


bpy.utils.register_class(TestViewport)
try:
    scene.render.engine = TestViewport.bl_idname
    # Persistent data keeps the RenderEngine alive while the real viewport processes RNA edits.
    graph = bpy.context.evaluated_depsgraph_get()
    bpy.ops.render.render()
    bpy.app.handlers.depsgraph_update_post.append(sync_graph)
    baseline = settle()
    tree = bpy.data.node_groups.new('Inactive node edits', 'LPENodeTree')
    bpy.context.view_layer.lpe_node_tree = tree
    light = tree.nodes.new('LPENodeLight')
    first = settle()
    unchanged(baseline, first)
    unused = tree.nodes.new('LPENodeEvent')
    item_input(light).default_value = bpy.data.objects['Light']
    output = tree.nodes.new('LPENodeOutput')
    output.output_mode = 'RENDER_ONLY'
    output.path_items[0].name = 'TestLight'
    tree.links.new(light.outputs['Diffuse'], item_input(output))
    unchanged(first, settle())
    bpy.context.view_layer.lpe_node_tree = None
    unchanged(first, settle())
    bpy.context.view_layer.lpe_node_tree = tree
    unchanged(first, settle())

    with bpy.context.temp_override(area=area, region=region):
        settings = area.spaces.active.shading.cycles
        viewport.display_items(settings, bpy.context)
        settings.display_pass = 'LPE_TestLight'
    observed = settle()
    assert observed['resets'] > first['resets'] and 'LPE_TestLight' in observed['outputs']
    tree.links.new(light.outputs['Glossy'], item_input(output))
    modified = settle()
    assert modified['resets'] > observed['resets']
    tree.nodes.remove(unused)
    unchanged(modified, settle())

    output.output_mode = 'ALWAYS'
    active = settle()
    assert 'LPE_TestLight' in active['outputs']
    tree.nodes.new('LPENodeObject')
    unchanged(active, settle())
    print('PASS: inactive LPE edits preserve the viewport; selected and resident outputs update', flush=True)
finally:
    if sync_graph in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(sync_graph)
    if pointer:
        _cycles.free(pointer)
    scene.render.engine = 'CYCLES'
    bpy.utils.unregister_class(TestViewport)
