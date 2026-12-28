# SPDX-License-Identifier: GPL-2.0-or-later
import sys
import traceback
from pathlib import Path

import bpy
import numpy as np
from bpy import qx_gizmos as gz
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector

ctx = bpy.context
key = 'qx_controls@0.1.0'
api = bpy.qcycles_nodes


def run():
    yield 1.1
    viewport = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in viewport.regions if r.type == 'WINDOW')

    def state():
        ob = bpy.data.objects['Grove']
        n = ob.modifiers['Controls'].node_group.nodes['Scatter']
        points = np.array([v.co[:] for v in ob.data.vertices])
        values = np.array([*n.inputs[1].default_value, *[n.inputs[i].default_value for i in (2, 3, 4)]])
        evaluated = ob.evaluated_get(ctx.evaluated_depsgraph_get()).data
        geo = np.array([v.co[:] for v in evaluated.vertices]).reshape(8, 72, 3)
        return points, values, geo

    def capture(name):
        with ctx.temp_override(area=viewport, region=region):
            bpy.ops.screen.screenshot_area(filepath=str(Path.cwd() / (name + '.png')))

    def drag(pos, dx, dy, cancel=False, undo_held=False):
        area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
        region = next(q for q in area.regions if q.type == 'WINDOW')
        xy = location_3d_to_region_2d(region, area.spaces.active.region_3d, Vector(pos))
        x, y = round(region.x + xy.x), round(region.y + xy.y)
        def event(t, val, i=0):
            ctx.window.event_simulate(type=t, value=val, x=x + round(i * dx / 5), y=y + round(i * dy / 5))
        event('MOUSEMOVE', 'NOTHING')
        yield .2
        event('LEFTMOUSE', 'PRESS')
        yield .12
        for j in range(1, 6):
            event('MOUSEMOVE', 'NOTHING', j)
            yield .08
        if undo_held:
            for value in ('PRESS', 'RELEASE'):
                ctx.window.event_simulate(type='Z', value=value, ctrl=True, x=x + dx, y=y + dy)
            event('LEFT_CTRL', 'RELEASE', 5)
            yield .25
        if cancel:
            event('ESC', 'PRESS', 5)
            event('ESC', 'RELEASE', 5)
            yield .15
        event('LEFTMOUSE', 'RELEASE', 5)
        yield .35

    def click(pos, shift=False):
        xy = location_3d_to_region_2d(region, viewport.spaces.active.region_3d, Vector(pos))
        x, y = round(region.x + xy.x), round(region.y + xy.y)
        for kind, value in [('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')]:
            ctx.window.event_simulate(type=kind, value=value, x=x, y=y, shift=shift)
            yield .14
        if shift:
            ctx.window.event_simulate(type='LEFT_SHIFT', value='RELEASE', x=x, y=y)
        yield .2

    def events():
        owner = next(name for name, pkg in api._modules.items() if pkg['key'] == key)
        return [(e['phase'], e['target'], e['part'], e['selected']) for e in api.gizmo_events(owner)]

    with ctx.temp_override(area=viewport, region=region):
        streams = list(gz._streams(ctx))
        assert [len(s.ids) for s in streams] == [8, 1, 1, 1, 1]
    def verify(expected):
        assert all(np.array_equal(x, y) for x, y in zip(state(), expected))

    def shortcut(redo=False):
        for value in ('PRESS', 'RELEASE'):
            ctx.window.event_simulate(type='Z', value=value, ctrl=True, shift=redo,
                                      x=region.x + region.width // 2, y=region.y + region.height // 2)
        # event_simulate retains modifier state until the corresponding key-up.
        if redo:
            ctx.window.event_simulate(type='LEFT_SHIFT', value='RELEASE', ctrl=True)
        ctx.window.event_simulate(type='LEFT_CTRL', value='RELEASE')
        yield .32
        for _ in range(100):
            if not gz._selected:
                break
            yield .1
        assert not gz._selected and not events()

    def selected():
        return set().union(*gz._selected.values())

    if sys.argv[-1] == '--test-ipr':
        import runpy
        stress = runpy.run_path(str(Path(__file__).with_name('test_gizmo_ipr.py')))
        yield from stress['stress'](viewport, region, click, drag, shortcut, events, capture)
        return

    capture('Grove')
    bpy.ops.wm.save_as_mainfile(filepath=str(Path.cwd() / 'Grove.blend'), copy=True)
    bpy.ops.ed.undo_push(message='Initial grove')
    a, b, c = state()

    if sys.argv[-1] == '--test-undo':
        # Each step includes a selection change and a real native axis drag.
        # One Ctrl-Z must undo the edit even if the user clicked a new target.
        history = [(a, b, c)]
        for j in range(8):
            point = history[-1][0][j]
            yield from click(point)
            assert selected() == {101 + j}, (j, events())
            verify(history[-1])
            yield from drag(point + (.68, 0, 0), 32, 0)
            moved = state()
            assert np.argwhere(moved[0] != history[-1][0]).tolist() == [[j, 0]], j
            assert np.flatnonzero((moved[2] != history[-1][2]).any(axis=(1, 2))).tolist() == [j]
            assert events()[-1] == ('release', 101 + j, 'X', True)
            history.append(moved)
        print('PASS eight independent X edits', flush=True)
        yield from click(history[-1][0][1])
        yield from drag(history[-1][0][2], -30, 14, cancel=True)
        assert selected() == {102} and events()[-1][0] == 'cancel'
        verify(history[-1])
        for j in range(7, -1, -1):
            yield from shortcut()
            verify(history[j])
            print('PASS Ctrl-Z', j, flush=True)
        for j in range(1, 9):
            yield from shortcut(True)
            verify(history[j])
            print('PASS Ctrl-Shift-Z', j, flush=True)
        for j in range(12):
            yield from click(history[-1][0][j % 8])
            yield from shortcut()
            verify(history[-2])
            yield from click(history[-2][0][(j + 1) % 8])
            yield from shortcut(True)
            verify(history[-1])
        print('PASS 12 more undo/redo cycles interleaved with clicks', flush=True)
        yield from shortcut()
        yield from drag(history[-2][0][0], -28, 21)
        edited = state()
        assert np.flatnonzero((edited[0] != history[-2][0]).any(axis=1)).tolist() == [0]
        yield from shortcut()
        verify(history[-2])
        yield from shortcut(True)
        verify(edited)
        yield from drag(edited[0][3], 40, 0, cancel=True, undo_held=True)
        verify(edited)
        assert events()[-1][0] == 'cancel'
        print('PASS Ctrl-Z while dragging followed by Esc', flush=True)
        # Remove the owner with its controls expanded, restore it and edit again.
        yield from click(edited[0][3])
        ctx.view_layer.objects.active = bpy.data.objects['Grove']
        assert bpy.ops.object.delete(use_global=False) == {'FINISHED'}
        bpy.ops.ed.undo_push(message='Remove grove')
        yield .4
        assert 'Grove' not in bpy.data.objects
        yield from shortcut()
        verify(edited)
        yield from click(edited[0][5])
        assert events() == [('click', 106, 'MOVE', True)]
        yield from drag(edited[0][5] + (.68, 0, 0), 28, 0)
        assert np.argwhere(state()[0] != edited[0]).tolist() == [[5, 0]]
        assert events()[-1] == ('release', 106, 'X', True)
        yield from shortcut()
        verify(edited)
        print('PASS delete owner, undo, rebind, edit, undo', flush=True)
        print('PASS undo stress', flush=True)
        return

    requests = api.status(key)['requests']
    yield from click(a[0])
    assert selected() == {101} and events() == [('click', 101, 'MOVE', True)]
    capture('Selected')
    yield from click(a[1])
    assert selected() == {102} and events() == [('click', 102, 'MOVE', True)]
    yield from click(a[0], shift=True)
    assert selected() == {101, 102} and events() == [('shift_click', 101, 'MOVE', True)]
    yield from click(a[1], shift=True)
    assert selected() == {101} and events() == [('shift_click', 102, 'MOVE', False)]
    yield from click((4.4, 1.5, 0))
    assert not selected() and ctx.active_object.select_get()
    assert events() == [('outside', None, None, False)]
    verify((a, b, c))
    assert api.status(key)['requests'] == requests
    print('PASS selection: zero additional worker requests', flush=True)
    print('PASS single, switch, toggle, empty click, unchanged mesh, inputs and evaluated trees', flush=True)
    yield from drag(a[0], -55, 15)
    assert events() == [('drag', 101, 'MOVE', True), ('release', 101, 'MOVE', True)]
    d, e, f = state()
    print('DRAG TREE', d[0], a[0], np.max(abs(c - f), axis=(1, 2)), flush=True)
    assert np.array_equal(a[1:], d[1:]) and np.array_equal(e, b) and np.array_equal(c[1:], f[1:])
    assert d[0, 0] < a[0, 0] - .1 and np.max(abs(c[0] - f[0])) > .1
    yield from drag(d[1], -35, 21, cancel=True)
    assert np.array_equal(state()[0], d)
    assert selected() == {101} and events() == [('drag', 102, 'MOVE', True), ('cancel', 102, 'MOVE', False)]
    print('PASS cancel and previous selection restored', flush=True)
    bpy.ops.ed.undo()
    yield .6
    assert np.array_equal(state()[0], a)
    bpy.ops.ed.redo()
    yield .6
    assert np.array_equal(state()[0], d)
    print('PASS undo redo', flush=True)
    yield from drag(e[:3], 33, -15)
    p, v, r = state()
    print('DRAG BALL', v, flush=True)
    assert np.array_equal(p, d) and v[0] > .1 and np.array_equal(v[3:], e[3:]) and not np.array_equal(f, r)
    for axis in range(3):
        move = np.zeros(3)
        move[axis] = .7
        yield from drag(v[:3] + move, 24 if axis == 0 else 0, 0 if axis == 0 else 25)
        p2, v2, r2 = state()
        assert np.flatnonzero(v2 != v).tolist() == [axis], (axis, v, v2)
        v, r = v2, r2
    print('PASS native X Y Z arrows', v[:3], flush=True)
    yield from click(v[:3])
    assert selected() == {0}
    for name, i, offset, delta in [('SCALE', 3, (-.68, 0, 0), (-35, 0)),
                                  ('DIAL', 4, tuple(viewport.spaces.active.region_3d.view_rotation @
                                                    Vector((0, -1.03, 0))), (45, 15)),
                                  ('ARROW', 5, (0, 0, v[5] + .55), (0, 35))]:
        yield from drag(v[:3] + offset, *delta)
        p2, v2, r2 = state()
        print('DRAG', name, v2, flush=True)
        assert np.flatnonzero(v2 != v).tolist() == [i] and np.array_equal(p, p2) and not np.array_equal(r, r2)
        v, r = v2, r2
    capture('After')
    # Save with every control changed. Resolve everything again after file load.
    name = str(Path.cwd() / 'Edited.blend')
    bpy.ops.wm.save_as_mainfile(filepath=name, copy=True)
    bpy.ops.wm.open_mainfile(filepath=name, load_ui=False)
    yield 1
    assert all(np.array_equal(x, y) for x, y in zip(state(), (p, v, r)))
    assert not selected() and not events()
    print('PASS persistence, transient selection cleared', flush=True)
    area = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
    reg = next(q for q in area.regions if q.type == 'WINDOW')
    ob = bpy.data.objects['Grove']
    mod = ob.modifiers['Controls']
    tr = mod.node_group
    n = tr.nodes['Scatter']

    def streams():
        with ctx.temp_override(area=area, region=reg):
            return list(gz._streams(ctx))

    def resolve(identity):
        with ctx.temp_override(area=area, region=reg):
            return gz._resolve(ctx, identity)

    owner = next(name for name, pkg in api._modules.items() if pkg['key'] == key)

    def selection(ids=None, name='tree'):
        with ctx.temp_override(area=area, region=reg):
            return api.gizmo_selection(owner, mod, n, name, ids=ids)

    assert selection([101, 103]) == {101, 103}
    for bad, control in [([101, 500], 'tree'), ([True], 'tree'), ([0], 'extent'), ([0], 'missing')]:
        try:
            selection(bad, control)
        except ValueError:
            continue
        raise AssertionError((bad, control))
    assert selection() == {101, 103}
    other = ob.copy()
    other.data = ob.data.copy()
    ctx.scene.collection.objects.link(other)
    other.location.x = 20
    other.select_set(True)
    ctx.view_layer.objects.active = other
    with ctx.temp_override(area=area, region=reg):
        other_mod = other.modifiers['Controls']
        assert not api.gizmo_selection(owner, other_mod, n, 'tree')
        assert api.gizmo_selection(owner, other_mod, n, 'tree', ids=[102]) == {102}
    ctx.view_layer.objects.active = ob
    assert selection() == {101, 103}
    bpy.data.objects.remove(other, do_unlink=True)
    assert selection([]) == set()
    print('PASS per-object selection with shared node tree and identical point IDs', flush=True)
    print('PASS package selection API, invalid IDs rejected atomically', flush=True)
    ident = streams()[0].key, 101
    ids = ob.data.attributes['id'].data
    ids[0].value = 102
    assert resolve(ident) is None and len(streams()) == 4
    ids[1].value = 101
    assert resolve(ident)[1] == 1
    ids[0].value, ids[1].value = 101, 102
    n.mute = True
    assert not streams()
    n.mute = False
    mod.show_viewport = False
    assert not streams()
    mod.show_viewport = True
    area.spaces.active.show_gizmo_modifier = False
    assert not streams()
    area.spaces.active.show_gizmo_modifier = True
    pin = tr.nodes.new('ShaderNodeValue')
    wire = tr.links.new(pin.outputs[0], n.inputs[2])
    assert len(streams()) == 4
    tr.links.remove(wire)
    n.inputs[2].keyframe_insert('default_value', frame=1)
    assert [s.desc['id'] for s in streams()] == ['tree', 'field', 'direction', 'height']
    tr.animation_data_clear()
    assert len(streams()) == 5
    print('PASS IDs, reorder, mute, modifier and viewport switches, links, animation', flush=True)
    # The SDK traverses control declarations once even when the solver runs three times.
    entry = tr.nodes.new('GeometryNodeRepeatInput')
    end = tr.nodes.new('GeometryNodeRepeatOutput')
    assert entry.pair_with_output(end)
    entry.inputs['Iterations'].default_value = 3
    upstream = n.inputs[0].links[0].from_socket
    downstream = n.outputs[0].links[0].to_socket
    tr.links.new(upstream, entry.inputs['Geometry'])
    tr.links.new(entry.outputs['Geometry'], n.inputs[0])
    tr.links.new(n.outputs[0], end.inputs['Geometry'])
    tr.links.new(end.outputs['Geometry'], downstream)
    ctx.view_layer.update()
    yield .5
    assert len(streams()) == 5 and not np.array_equal(state()[2], r)
    assert len(streams()[0].ids) == 8
    old = state()
    yield from drag(old[0][3], 37, 0)
    new = state()
    assert np.flatnonzero((new[0] != old[0]).any(axis=1)).tolist() == [3]
    assert np.flatnonzero((new[2] != old[2]).any(axis=(1, 2))).tolist() == [3]
    print('PASS three Repeat iterations with one independent editable set', flush=True)
    ob.modifiers['Trees'].show_viewport = False
    grid = bpy.data.meshes.new('Stress')
    grid.from_pydata([((i % 65 - 32) / 11, (i // 65 - 32) / 11, 0)
                      for i in range(4224)] + [(4.8, 0, 0)], [], [])
    grid.attributes.new('id', 'INT', 'POINT').data.foreach_set('value', np.arange(4225, dtype=np.int32))
    ob.data = grid
    ctx.view_layer.update()
    yield .7
    assert resolve(ident) is None
    points = streams()[0]
    assert len(points.ids) == 4225
    assert resolve((points.key, 4224))[1] == 4224
    yield from drag(points.world[-1], 39, 0)
    moved = streams()[0]
    assert np.flatnonzero((points.values != moved.values).any(axis=1)).tolist() == [4224]
    print('PASS 4225 native move gizmos, only ID 4224 moved', moved.values[-1], flush=True)
    # Point controls can also drive named float/float3 columns without editing positions.
    grid.attributes.new('active_set', 'BOOLEAN', 'POINT').data[3].value = True
    grid.attributes.new('offset', 'FLOAT_VECTOR', 'POINT')
    grid.attributes.new('turn', 'FLOAT', 'POINT')
    basis = grid.vertices[3].co.copy()
    for kind, attr, sample in [('MOVE', 'offset', np.array([.2, .3, 1.])), ('DIAL', 'turn', .125)]:
        desc = dict(id='sample', style=kind, attribute=attr, ids='id', mask='active_set', origin='position')
        s = gz._read(ob, n, desc, {}, ())
        assert s.ids.tolist() == [3] and np.allclose(s.world[0], basis)
        gz._write(s, 0, sample)
        assert np.allclose(gz._read(ob, n, desc, {}, ()).values[0], sample)
        assert basis == grid.vertices[3].co
    print('PASS mask and custom attributes', flush=True)
    # A socket control remains usable on an empty mesh.
    ob.data = bpy.data.meshes.new('Empty')
    print('Expect geometry rollback for empty schema input', flush=True)
    ctx.view_layer.update()
    assert [s.desc['id'] for s in streams()] == ['field', 'extent', 'direction', 'height']
    # The geometry schema rejects empty input. Restore the demo data before disabling the package.
    ob.data = bpy.data.meshes['Control Points']
    ctx.view_layer.update()
    assert len(streams()[0].ids) == 8
    import copy
    spec = next(p for p in api.packages() if p['key'] == key)['nodes'][0]
    for bad in [dict(style='GPU'), dict(size=float('nan')), dict(id='field'), dict(ids=''),
                dict(attribute='position', style='SCALE'), dict(input='center'), dict(axis=[0, 0, 0]),
                dict(color=[1, 2, 1]), dict(origin=[0, 1]), dict(callback='eval'),
                dict(interaction={'click': 'RUN'}), dict(interaction={'active': {'style': 'DIAL'}}),
                dict(interaction={'click': {}}), dict(interaction={'active': {'input': 'other'}}),
                dict(interaction={'follow': 'tree'}), dict(interaction={'follow': 'field'}),
                dict(interaction={'outside': 'TOGGLE'}), dict(interaction={'events': 1})]:
        sample = copy.deepcopy(spec)
        sample['dynamic_gizmos'][0].update(bad)
        try:
            gz.validate(sample)
        except ValueError:
            continue
        raise AssertionError(bad)
    print('PASS empty and malformed bindings', flush=True)
    print('Expect geometry rollback when package trust is disabled', flush=True)
    ctx.preferences.extensions.use_node_extensions = False
    yield .5
    assert not streams() and not any(p['key'] == key for p in api.packages())
    assert not gz._selected and not gz._events
    print('PASS disable', flush=True)

    print('PASS dynamic', flush=True)


it = run()


def tick():
    try:
        return next(it)
    except StopIteration:
        pass
    except Exception:
        traceback.print_exc()
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(tick, first_interval=.5, persistent=True)
