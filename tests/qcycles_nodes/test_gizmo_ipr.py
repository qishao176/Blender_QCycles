# SPDX-License-Identifier: GPL-2.0-or-later
"""Opt-in, isolated QCycles DLSS viewport stress. Run via launch.py --test-ipr."""
import os
from pathlib import Path
import time

import bpy
import numpy as np
from bpy import qx_gizmos as gz

ctx = bpy.context
key = 'qx_controls@0.1.0'


def log(*args):
    print('QX', *args, flush=True)


def scene_setup():
    scene = ctx.scene
    prefs = ctx.preferences.addons['cycles'].preferences
    prefs.compute_device_type = 'OPTIX'
    prefs.refresh_devices()
    devices = [d for d in prefs.devices if d.type == 'OPTIX']
    assert devices, "OptiX device required"
    for d in prefs.devices:
        d.use = d == devices[0]
    assert prefs.has_dlss_gpu_devices(), "DLSS RR device required"
    log('DEVICE', devices[0].name, 'OPTIX')
    scene.render.engine = 'CYCLES'
    scene.render.preview_pixel_size = '1'
    c = scene.cycles
    c.device = 'GPU'
    c.preview_samples = 64
    c.max_bounces = 2
    c.use_preview_adaptive_sampling = False
    c.use_preview_denoising = c.dlss_progressive = True
    c.preview_denoiser = 'DLSS'
    c.dlss_preview_density = 50
    c.caustics_method = 'MNEE'
    scene.world.color = (.6, .6, .6)
    # A grid of actual controls and realized geometry, with a separate pick lane.
    side = int(os.environ.get('QX_IPR_SIDE', '128'))
    grid = int(os.environ.get('QX_IPR_GRID', '2048'))
    objects = int(os.environ.get('QX_IPR_OBJECTS', '1024'))
    distinct = os.environ.get('QX_IPR_DISTINCT') == '1'
    assert 16 <= side <= 256 and 32 <= grid <= 3072 and 0 <= objects <= 8192
    count = side * side
    ob = bpy.data.objects['Grove']
    mesh = bpy.data.meshes.new('Dense controls')
    mesh.from_pydata([((i % side) * 4.6 / side - 2.3, (i // side) * 4.6 / side - 2.3, 0)
                      for i in range(count - 1)] + [(-4.2, -.8, 0)], [], [])
    mesh.attributes.new('id', 'INT', 'POINT').data.foreach_set('value', np.arange(count, dtype=np.int32))
    ob.data = mesh
    for v in bpy.data.meshes['Pine'].vertices:
        v.co *= .03
    # Use a shared heavy mesh with per-object shader overrides. Each layer
    # exposes a different surface so a stale viewport cannot pass a pixel test.
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=grid, y_subdivisions=grid, size=30, location=(0, 0, -.5))
    base = ctx.active_object
    floor = base.data
    floor.materials.append(bpy.data.materials.new('Base'))
    bpy.data.objects.remove(base, do_unlink=True)
    ctx.view_layer.name = 'Red'
    scene.view_layers.new('Blue')
    for i, name in enumerate(('Red', 'Blue')):
        col = bpy.data.collections.new(name)
        scene.collection.children.link(col)
        obj = bpy.data.objects.new(name, floor)
        obj.location.z = -.5
        col.objects.link(obj)
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        if distinct:
            # Separate the cost of thousands of BLASes from an enormous light tree.
            mat.cycles.emission_sampling = 'NONE'
        shader = mat.node_tree.nodes.new('ShaderNodeEmission')
        shader.inputs[0].default_value = (.65, .06, .04, 1) if not i else (.04, .08, .65, 1)
        output = next(n for n in mat.node_tree.nodes if n.type == 'OUTPUT_MATERIAL')
        mat.node_tree.links.new(shader.outputs[0], output.inputs[0])
        obj.material_slots[0].link = 'OBJECT'
        obj.material_slots[0].material = mat
    extra = bpy.data.collections.new('Extra objects')
    scene.collection.children.link(extra)
    for i in range(objects):
        pine = bpy.data.meshes['Pine']
        item = bpy.data.objects.new('Tree', pine.copy() if distinct else pine)
        if distinct:
            item.location = (2.75 + i % 64 * .041, -2.6 + i // 64 * .041, -.48)
        else:
            item.location = (2.75 + i % 32 * .055, -2 + i // 32 * .05, -.48)
        extra.objects.link(item)
    for name, exclude in [('Red', 'Blue'), ('Blue', 'Red')]:
        layer = scene.view_layers[name]
        layer.layer_collection.children[exclude].exclude = True
        layer.objects.active = ob
        ob.select_set(True, view_layer=layer)
    ctx.view_layer.update()
    evaluated = ob.evaluated_get(ctx.evaluated_depsgraph_get()).data
    assert len(evaluated.vertices) == count * 72
    log('MESH datablocks', len(bpy.data.meshes), 'unique extras', distinct)
    triangles = (len(floor.loop_triangles) + len(evaluated.loop_triangles)
                 + objects * len(bpy.data.meshes['Pine'].loop_triangles))
    log('SCENE controls', count, 'floor_vertices', len(floor.vertices), 'realized_vertices',
        len(evaluated.vertices), 'extra_objects', objects, 'triangles_per_layer',
        triangles)
    return count, distinct


def positions(count):
    points = np.empty((count, 3), dtype=np.float32)
    ob = bpy.data.objects['Grove']
    ob.data.vertices.foreach_get('co', points.ravel())
    mesh = ob.evaluated_get(ctx.evaluated_depsgraph_get()).data
    assert len(mesh.vertices) == count * 72 and ctx.active_object == ob and ob.select_get()
    assert np.isclose(mesh.vertices[-72].co.x, points[-1, 0] + .09 * .03)
    return points


def stress(viewport, region, click, drag, shortcut, events, capture):
    count, distinct = scene_setup()
    space = viewport.spaces.active
    space.shading.use_scene_lights_render = space.shading.use_scene_world_render = True
    space.shading.cycles.render_pass = 'COMBINED'
    path = Path(os.environ['CYCLES_DLSS_TEST_VIEWPORT_RGBA'])
    assert not path.exists()
    start = time.monotonic()

    def ready(stage, name):
        wall = time.monotonic()
        while time.monotonic() - wall < 65:
            yield .22
            if not path.exists() or not path.stat().st_size:
                continue
            yield .18
            raw = np.fromfile(path, dtype=np.float32)
            if raw.size != region.width * region.height * 4:
                continue
            rgba = raw.reshape(-1, 4)
            assert np.isfinite(rgba).all()
            mean = rgba.mean(axis=0, dtype=np.float64)
            path.unlink(missing_ok=True)
            if (mean[0] - mean[2]) * (1 if name == 'Red' else -1) < .1:
                log('STALE', stage, name, mean.tolist())
                continue
            assert ctx.view_layer.name == name and space.shading.type == 'RENDERED'
            log('PIXELS', stage, name, len(rgba), np.round(mean, 5).tolist(),
                'wait_s', round(time.monotonic() - wall, 3))
            return
        raise RuntimeError('No matching DLSS readback: ' + stage)

    def gesture_done(phase):
        # On a busy render the modal exit and the next gizmo group draw can
        # be separated by a long dependency graph sync. Wait for the event.
        wall = time.monotonic()
        gesture = []
        while time.monotonic() - wall < 50:
            gesture.extend(events())
            if len(gesture) >= 2:
                break
            viewport.tag_redraw()
            yield .2
        log('GESTURE', gesture, 'extra_wait_s', round(time.monotonic() - wall, 3))
        assert gesture == [('drag', count - 1, 'X', True), (phase, count - 1, 'X', True)]

    def switch(name):
        path.unlink(missing_ok=True)
        ctx.window.view_layer = ctx.scene.view_layers[name]
        viewport.tag_redraw()
        log('SWITCH', name)

    yield .8
    with ctx.temp_override(area=viewport, region=region):
        assert len(next(gz._streams(ctx)).ids) == count
    initial = positions(count)
    bpy.ops.ed.undo_push(message='Dense grove')
    log('IPR start', region.width, region.height)
    space.shading.type = 'RENDERED'
    yield from ready('initial', 'Red')
    yield from click(initial[-1])
    assert events() == [('click', count - 1, 'MOVE', True)]
    capture('IPR_Red')
    if distinct:
        space.show_gizmo_modifier = False
        viewport.tag_redraw()
        yield .8
        capture('IPR_Geometry')
        space.show_gizmo_modifier = True
        viewport.tag_redraw()
        yield .8
    for i in range(4):
        name = ('Blue', 'Red')[i % 2]
        switch(name)
        yield from ready('layer' + str(i), name)
        assert np.array_equal(positions(count), initial)
        assert any(count - 1 in ids for ids in gz._selected.values())
        if not i:
            capture('IPR_Blue')
    log('PASS settled layer switches')
    for i in range(7):
        switch(('Blue', 'Red')[i % 2])
        yield .07
    yield from ready('burst', 'Blue')
    assert np.array_equal(positions(count), initial)
    log('PASS rapid layer changes')
    path.unlink(missing_ok=True)
    yield from drag(initial[-1] + (.68, 0, 0), 40, 0)
    yield from gesture_done('release')
    edited = positions(count)
    assert np.argwhere(edited != initial).tolist() == [[count - 1, 0]]
    yield from ready('edited', 'Blue')
    for redo in (False, True):
        path.unlink(missing_ok=True)
        begin = time.monotonic()
        yield from shortcut(redo)
        assert np.array_equal(positions(count), edited if redo else initial)
        yield from ready('redo' if redo else 'undo', ctx.view_layer.name)
        log('HISTORY', 'redo' if redo else 'undo', 'total_s', round(time.monotonic() - begin, 3))
    log('PASS rendered edit and undo/redo')
    switch('Red')
    yield from ready('restored', 'Red')
    yield from click(edited[-1])
    assert events() == [('click', count - 1, 'MOVE', True)]
    yield from drag(edited[-1] + (.68, 0, 0), -35, 0, cancel=True)
    yield from gesture_done('cancel')
    assert np.array_equal(positions(count), edited)
    log('PASS post-switch cancel')
    space.shading.type = 'SOLID'
    yield .8
    path.unlink(missing_ok=True)
    space.shading.type = 'RENDERED'
    yield from ready('restart', 'Red')
    log('BEGIN realtime')
    ctx.scene.cycles.dlss_progressive = False
    yield 4 if distinct else 15
    switch('Blue')
    yield 5 if distinct else 16
    space.region_3d.view_distance *= .98
    yield 1
    assert np.array_equal(positions(count), edited)
    log('END realtime')
    ctx.scene.cycles.dlss_progressive = True
    path.unlink(missing_ok=True)
    yield from ready('progressive-again', 'Blue')
    space.shading.type = 'SOLID'
    yield 1
    log('PASS IPR', 'elapsed_s', round(time.monotonic() - start, 3))
