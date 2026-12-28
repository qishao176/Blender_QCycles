# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the pen in a disposable foreground Blender process using native events."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import traceback

root = Path(__file__).resolve().parent
if '--' not in sys.argv:
    blender = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="qx_pen_") as tmp:
        work = Path(tmp)
        env = dict(os.environ, BLENDER_USER_RESOURCES=tmp, TMP=tmp, TEMP=tmp, TMPDIR=tmp,
                   PYTHONDONTWRITEBYTECODE="1")
        for name in ("CONFIG", "EXTENSIONS", "SCRIPTS", "DATAFILES"):
            env["BLENDER_USER_" + name] = str(work / name.lower())
        for name in ("QCYCLES_NODE_DEPS", "BLENDER_USER_EXTENSIONS_REPOS"):
            env.pop(name, None)
        result = subprocess.run([blender, "--enable-event-simulate", "-p", "75", "65", "1510", "940",
                                 "--factory-startup", "--offline-mode", "--disable-autoexec", "-t", "4",
                                 "--python-exit-code", "2", "-P", Path(__file__).resolve(), "--", "pen"],
                                cwd=work, env=env, check=True, timeout=100, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT)
        print(result.stdout.decode("utf8", "replace"))
        if b"EV PASS pen" not in result.stdout or b"Traceback" in result.stdout:
            sys.exit(1)
    sys.exit(0)

import bpy
from mathutils import Vector

assert "--factory-startup" in sys.argv and "--enable-event-simulate" in sys.argv
assert not bpy.data.filepath and not bpy.app.background
bpy.context.preferences.view.show_splash = False


def editor_headers():
    return tuple(tuple(getattr(header.draw, '_draw_funcs', (header.draw,)))
                 for header in (bpy.types.NODE_HT_header, bpy.types.IMAGE_HT_header))


def steps():
    yield 0.35
    wd = Path.cwd()
    api = bpy.qcycles_nodes
    ctx = bpy.context
    repo = next((r for r in ctx.preferences.extensions.repos if r.module == 'user_default'))
    assert Path(repo.directory).resolve().is_relative_to(wd)
    ctx.preferences.extensions.use_node_extensions = True
    original_headers = editor_headers()
    pkg = root / 'win64' / 'qx_motion_shapes.zip'
    assert bpy.ops.extensions.package_install_files(filepath=str(pkg), repo=repo.module, enable_on_install=True) == {'FINISHED'}
    ui = sys.modules['bl_ext.user_default.qx_motion_shapes']
    assert editor_headers() == original_headers
    print(ui.KEY, bpy.app.build_hash, flush=True)
    sc = ctx.scene
    r = sc.render
    (r.resolution_x, r.resolution_y, r.resolution_percentage) = (128, 96, 100)
    r.use_compositing = True
    r.compositor_device = 'CPU'
    r.compositor_precision = 'FULL'
    t = bpy.data.node_groups.new('Motion', 'CompositorNodeTree')
    t.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
    sc.compositor_effects.new('Motion').node_group = t
    dest = t.nodes.new('NodeGroupOutput')
    dest.location = (520, 0)
    n = ui.create(t, sc, 'ellipse', (-390, 180), w=26, h=30, x=-20)
    t.links.new(n.outputs[0], dest.inputs[0])
    from bl_ext.user_default.qx_motion_shapes import keys as k, pen
    ctx.preferences.view.language = 'zh_HANS'
    ctx.preferences.view.use_translate_interface = True
    win = ctx.window
    a = next((a for a in ctx.screen.areas if a.type == 'VIEW_3D'))
    a.ui_type = 'CompositorNodeTree'
    s = a.spaces.active
    s.pin = True
    s.node_tree = t
    s.show_region_ui = True
    s.show_region_toolbar = False
    s.show_region_asset_shelf = False
    s.show_gizmo = s.show_gizmo_active_node = s.show_backdrop = True
    s.backdrop_zoom = 4
    yield 0.55
    panel = next((r for r in a.regions if r.type == 'UI'))
    panel.active_panel_category = 'Motion Graphics'
    reg = next((r for r in a.regions if r.type == 'WINDOW'))

    def report(*a):
        print('EV', *a, flush=True)
    with ctx.temp_override(area=a, region=reg):
        s.show_backdrop = False
        assert bpy.ops.node.motion_shape(kind='path', preview=True) == {'FINISHED'}
        assert not s.show_backdrop
        tmp = t.nodes.active
        for _ in range(2):
            assert bpy.ops.node.mg_action(action='PEN') == {'FINISHED'}
            assert not s.show_backdrop
        assert bpy.ops.node.mg_preview() == {'FINISHED'}
        assert not s.show_backdrop
        for v in list(t.nodes):
            if v.bl_idname == 'CompositorNodeViewer' and v.inputs[0].links[0].from_node == tmp:
                t.nodes.remove(v)
        t.nodes.remove(tmp)
        ui.shapes.select(t, n)
        s.show_backdrop = True
        assert bpy.ops.node.mg_preview() == {'FINISHED'} and s.show_backdrop
        report('PASS backdrop preserved on create, preview and pen toggle')
        bpy.ops.ed.undo_push(message='Test')
        bpy.ops.node.view_all()
        for name in ('CompositorNodeBezierPath', 'CompositorNodeQXCurvePosition'):
            assert bpy.ops.node.add_node(type=name, use_transform=False) == {'FINISHED'}
            nn = t.nodes.active
            if name == 'CompositorNodeBezierPath':
                assert nn.object.data.splines[0].type == 'BEZIER'
            else:
                assert nn.curve.splines[0].type == 'NURBS'
            with ctx.temp_override(node=nn):
                prev = nn.object if name == 'CompositorNodeBezierPath' else nn.curve
                assert bpy.ops.node.new_bezier_path() == {'FINISHED'}
                assert prev != (nn.object if name == 'CompositorNodeBezierPath' else nn.curve)
            report('native', name)
            t.nodes.remove(nn)
        for name in ('path', 'vector_curve', 'path_fx', 'vector_stack', 'stroke_style'):
            assert bpy.ops.node.qcycles_add(package=ui.KEY, effect=name) == {'FINISHED'}
            nn = t.nodes.active
            assert nn.curve and nn.curve.splines[0].use_cyclic_u == (name == 'vector_curve')
            assert pen.editing(nn) and s.show_backdrop
            before = nn.curve
            with ctx.temp_override(node=nn):
                assert bpy.ops.node.new_bezier_path() == {'FINISHED'}
            assert nn.curve != before
            nn.curve = None
            assert not pen.sketching(nn)
            with ctx.temp_override(node=nn):
                assert bpy.ops.node.new_bezier_path() == {'FINISHED'}
            assert nn.curve and nn.curve != before
            t.nodes.remove(nn)
            report('default', name)
        ui.shapes.select(t, n)
    # Exercise both tangents without creating or binding a canvas.
    yield .4
    def backdrop_drag(start, dx, dy):
        with ctx.temp_override(area=a, region=reg):
            _, center, zoom = pen.basis(ctx)
        x, y = round(reg.x + center.x + start.x * zoom), round(reg.y + center.y + start.y * zoom)
        for typ, val, i in [('MOUSEMOVE','NOTHING',0), ('LEFTMOUSE','PRESS',0),
                            ('MOUSEMOVE','NOTHING',1), ('LEFTMOUSE','RELEASE',1)]:
            win.event_simulate(type=typ, value=val, x=x+dx*i, y=y+dy*i)
            yield .16
    k.mark(n.curve, 0)
    for j, dx in [(0, -17), (2, 13)]:
        knot = k.pose(n.curve)[0]
        old = knot[j].copy()
        yield from backdrop_drag(old, dx, 18)
        knot = k.pose(n.curve)[0]
        report('backdrop', old, knot)
        assert (knot[j]-old).length > 1
        assert (knot[0]+knot[2]-2*knot[1]).length < .001
    report('PASS backdrop mirrored handles, both directions')
    s.show_backdrop = False
    original = n.curve
    n.curve = None
    a.tag_redraw()
    yield 0.35  # Force the Motion panel to draw while the curve slot is empty.
    assert not pen.sketching(n) and not pen.binding(s)
    n.curve = original
    report('PASS empty curve panel and rebind')
    yield 0.6
    # Click the first control under the expanded sidebar title in the factory layout.
    def click_entry():
        sidebar = next(r for r in a.regions if r.type == 'UI')
        assert sidebar.active_panel_category == 'Motion Graphics'
        x = sidebar.x + sidebar.width // 2
        y = sidebar.y + sidebar.height - round(44 * ctx.preferences.system.ui_scale)
        for kind, value in [('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')]:
            win.event_simulate(type=kind, value=value, x=x, y=y)
            yield 0.11
        yield 0.55

    n.select = False
    a.tag_redraw()
    yield 0.3
    yield from click_entry()
    draft = t.nodes.active
    assert draft != n and pen.sketching(draft) and len(pen._canvases) == 1
    canvas = dict(pen._canvases)
    yield from click_entry()
    assert pen._canvases == canvas and pen.sketching(draft)
    with ctx.temp_override(area=a, region=next(r for r in a.regions if r.type == 'WINDOW')):
        assert bpy.ops.node.mg_action(action='ABORT') == {'FINISHED'}
        t.nodes.remove(draft)
        ui.shapes.select(t, n)
    a.tag_redraw()
    yield 0.4
    n['mg_pen'] = False
    a.tag_redraw()
    yield .65
    yield from click_entry()
    report('rebind', pen.editing(n), pen._canvases, canvas, pen.sketching(n))
    assert pen.editing(n) and pen._canvases == canvas and not pen.sketching(n)
    assert editor_headers() == original_headers
    assert not s.show_backdrop
    report('PASS sidebar new path, resume draft, open canvas and unchanged editor headers')
    yield 0.55
    report('areas', [(a.type, a.width, a.height) for a in ctx.screen.areas], pen._canvases)
    area = next((a for a in ctx.screen.areas if a.type == 'IMAGE_EDITOR'))
    reg = next((r for r in area.regions if r.type == 'WINDOW'))
    with ctx.temp_override(area=area, region=reg):
        report('basis', pen.basis(ctx), ctx.space_data.image, ctx.space_data.zoom)
        assert pen.basis(ctx)
        bpy.ops.ed.undo_push(message='Canvas')

    def act(op):
        with ctx.temp_override(area=area, region=reg):
            result = bpy.ops.node.mg_action(action=op)
            report(op, result)
            assert result == {'FINISHED'}

    def node():
        return bpy.data.node_groups['Motion'].nodes.active

    def pos(x, y):
        with ctx.temp_override(area=area, region=reg):
            state = pen.basis(ctx)
            assert state
            (_, center, z) = state
            (zx, zy) = (z, z) if isinstance(z, float) else z
        return (round(reg.x + center.x + zx * x), round(reg.y + center.y + zy * y))

    def ev(typ, val, at, **mods):
        win.event_simulate(type=typ, value=val, x=at[0], y=at[1], **mods)

    def click(x, y, dx=0, dy=0, alt=False):
        at = pos(x, y)
        report('click', at, dx, dy, 'alt', alt)
        ev('MOUSEMOVE', 'NOTHING', at, alt=alt)
        yield 0.08
        ev('LEFTMOUSE', 'PRESS', at, alt=alt)
        yield 0.12
        report('drag', pen._drag.get('index'))
        end = (at[0] + dx, at[1] + dy)
        ev('MOUSEMOVE', 'NOTHING', end, alt=alt)
        yield 0.1
        ev('LEFTMOUSE', 'RELEASE', end, alt=alt)
        yield 0.3

    def key(typ, **mods):
        for value in ('PRESS', 'RELEASE'):
            ev(typ, value, pos(0, 0), **mods)
            yield 0.1
        yield 0.3
    view = next((v for v in t.nodes if v.bl_idname == 'CompositorNodeViewer'))
    assert view.inputs[0].links[0].from_node == n
    act('SKETCH')
    assert view.inputs[0].links[0].from_node == n
    yield 0.3
    for (x, y, dx) in [(-40, -15, 0), (0, 23, 48), (38, -10, 0)]:
        yield from click(x, y, dx)
        report('draft', len(pen._draft.get('points', [])))
    assert len(pen._draft['points']) == 3
    assert len(pen._draft['history']) == 3
    saved = [[v.copy() for v in point] for point in pen._draft['points']]
    draft_mid = pen.path_at(saved[0], saved[1], 0.5)
    yield from click(draft_mid.x, draft_mid.y, alt=True)
    assert len(pen._draft['points']) == 4 and pen._draft['history'][-1][0] == 1
    yield from key('BACK_SPACE')
    assert pen._draft['points'] == saved
    report('PASS draft split and handle restore')
    yield from click(-40, -15)
    assert not pen._draft
    assert len(k.pose(node().curve)) == 3 and node().curve.splines[0].use_cyclic_u
    yield from click(0, 23, 18, 10)
    assert k.selected(node().curve) == 1
    yield from key('K')
    assert len(k.frame_keys(node().curve)) == 1
    ctx.scene.frame_set(10)
    yield 0.4
    yield from click(-40, -15, 30, 0)
    assert len(k.frame_keys(node().curve)) == 2
    yield from click(0, -12, 0, 28, True)
    assert len(k.pose(node().curve)) == 4
    yield from key('DEL')
    assert len(k.pose(node().curve)) == 3
    yield from key('Z', ctrl=True)
    assert len(k.pose(node().curve)) == 4
    yield from key('Z', ctrl=True, shift=True)
    assert len(k.pose(node().curve)) == 3
    assert len(k.frame_keys(node().curve)) == 2
    old = node().curve
    act('SKETCH')
    yield 0.25
    yield from click(-30, 8)
    yield from click(2, 20)
    yield from key('BACK_SPACE')
    assert len(pen._draft['points']) == 1
    yield from key('ESC')
    assert not pen._draft and node().curve == old
    yield from key('WHEELUPMOUSE')
    with ctx.temp_override(area=area, region=reg):
        report('zoom', pen.basis(ctx))
    act('SKETCH')
    yield 0.2
    yield from click(-20, -10, 0, 25)
    yield from click(20, 10)
    yield from key('RET')
    assert not pen._draft and len(k.pose(node().curve)) == 2 and (not node().curve.splines[0].use_cyclic_u)
    assert (k.pose(node().curve)[0][1].xy - Vector((-20, -10))).length < 0.45
    assert len(k.frame_keys(old)) == 2
    yield from click(-20, -10)
    # Free moves just one handle. Aligned preserves the opposite length.
    for mode in ['F', 'L', 'S']:
        with ctx.temp_override(area=area, region=reg):
            assert bpy.ops.node.mg_handles(mode=mode) == {'FINISHED'}
        before = k.pose(node().curve)[0]
        yield from click(*before[2].xy, 13, 8)
        left, co, right = k.pose(node().curve)[0]
        assert (right-before[2]).length > 1
        if mode == 'F':
            assert left == before[0]
        elif mode == 'L':
            assert abs((left-co).length-(before[0]-co).length) < .001
            assert (left-co).normalized().dot((right-co).normalized()) < -.999
        else:
            assert (left+right-2*co).length < .001
    yield from click(*right.xy, -16, 0, alt=True)
    assert k.pose(node().curve)[0][0] == left
    report('PASS free, aligned, mirrored and temporary Alt handle split')
    (hx, hy) = k.pose(node().curve)[0][2].xy
    yield from click(hx, hy, 28, 12)
    assert k.pose(node().curve)[0][2].x > hx + 1
    left, co, right = k.pose(node().curve)[0]
    assert (left+right-2*co).length < .001

    def alt_key(value):
        ev('LEFT_ALT', value, pos(0, 0), alt=value == 'PRESS')
        yield 0.3
        report('modifier', value, pen._alt_windows)
        assert (win.as_pointer() in pen._alt_windows) == (value == 'PRESS')
    yield from alt_key('PRESS')
    orig = k.pose(node().curve)
    mid = pen.path_at(orig[0], orig[1], 0.5)
    yield from click(mid.x, mid.y, alt=True)
    split = k.pose(node().curve)
    assert len(split) == 3 and k.selected(node().curve) == 1
    param = (split[0][2] - orig[0][1]).length / (orig[0][2] - orig[0][1]).length
    assert 0.45 < param < 0.55
    error = 0
    for i in range(101):
        u = i / 100
        q = pen.path_at(split[0], split[1], u / param) if u <= param else pen.path_at(split[1], split[2], (u - param) / (1 - param))
        error = max(error, (q - pen.path_at(*orig, u)).length)
    report('split error', error)
    assert error < 0.001
    # A blank click from an interior point must not move the tail.
    yield from click(8, -24, alt=True)
    assert k.selected(node().curve) == 2 and k.pose(node().curve)[-1] == split[-1]
    yield from alt_key('RELEASE')
    yield from click(20, 10)
    assert k.selected(node().curve) == 3
    yield from click(8, -24)
    yield from key('DEL')
    yield from click(20, 10)
    assert k.selected(node().curve) == 2
    yield from alt_key('PRESS')
    yield from click(25, 0, alt=True)
    assert len(k.pose(node().curve)) == 4 and k.selected(node().curve) == 3
    yield from click(30, -18, 24, 16, alt=True)
    points = k.pose(node().curve)
    assert len(points) == 5 and (points[4][2] - points[4][1]).length > 3
    assert (points[4][2] + points[4][0] - points[4][1] * 2).length < 0.001
    yield from alt_key('RELEASE')
    yield from click(25, 0)
    assert k.selected(node().curve) == 3
    yield from key('DEL')
    assert len(k.pose(node().curve)) == 4 and node().get('qx_effect') == 'path'
    assert ctx.view_layer.objects.active.data == node().curve
    report('PASS alt split, append, drag, selection delete')
    yield from click(-20, -10)
    yield from click(-34, -20, alt=True)
    pts = k.pose(node().curve)
    assert k.selected(node().curve) == 0 and len(pts) == 5 and abs(pts[0][1].x + 34) < .5
    assert abs(pts[1][1].x + 20) < .5
    report('PASS extend head, tail and interior')
    ctx.scene.frame_set(1)
    yield .25
    yield from key('K')
    ctx.scene.frame_set(11)
    yield .35
    yield from click(-30, 20)
    assert k.selected(node().curve) == -1
    yield from click(-30, 20, alt=True)
    assert pen._draft['append'] and len(pen._draft['points']) == 1
    yield from click(-4, 26, 22, 0, alt=True)
    yield from click(28, 21, alt=True)
    yield from key('RET')
    def curve():
        return node().curve
    assert len(curve().splines) == 2 and k.active_index(curve()) == 1
    assert k.pose(curve(), 0) == pts and len(k.pose(curve(), 1)) == 3
    assert all(len(b.data) == 8 for b in curve().shape_keys.key_blocks)
    report('PASS append spline with shape keys')
    yield from key('Z', ctrl=True)
    assert len(curve().splines) == 1
    yield from key('Z', ctrl=True, shift=True)
    assert len(curve().splines) == 2
    yield from click(-4, 26)
    assert k.active_index(curve()) == 1 and k.selected(curve()) == 1
    def adjust(confirm):
        at = pos(-4, 26)
        ev('S', 'PRESS', at, alt=True)
        yield .18
        ev('S', 'RELEASE', at, alt=True)
        end = (at[0]+165, at[1])
        ev('MOUSEMOVE', 'NOTHING', end)
        yield .35
        report('radius preview', pen._drag.get('radius'))
        assert pen._drag['radius'] > 1.4
        assert k.radius(curve(), 1) == 1
        evt = 'LEFTMOUSE' if confirm else 'ESC'
        ev(evt, 'PRESS', end)
        yield .15
        ev(evt, 'RELEASE', end)
        yield .3
    yield from adjust(False)
    assert k.radius(curve(), 1) == 1 and not pen._drag
    yield from adjust(True)
    value = k.radius(curve(), 1)
    assert value > 1.4 and k.frame_keys(curve())[11].data[6].radius == value
    assert k.frame_keys(curve())[1].data[6].radius == 1
    yield from key('Z', ctrl=True)
    assert k.radius(curve(), 1) == 1
    yield from key('Z', ctrl=True, shift=True)
    assert k.radius(curve(), 1) == value
    report('PASS Alt S preview cancel commit undo redo', value)
    yield from click(-20, -10)
    assert k.active_index(curve()) == 0
    yield from key('DEL')
    assert len(k.pose(curve(), 0)) == 4 and len(k.pose(curve(), 1)) == 3
    assert k.frame_keys(curve())[11].data[5].radius == value
    report('PASS delete in first spline preserves second radius')
    act('NEXT_PATH')
    assert k.active_index(curve()) == 1
    act('PREV_PATH')
    assert k.active_index(curve()) == 0
    with ctx.temp_override(area=area,region=reg):
        assert bpy.ops.node.mg_action('INVOKE_DEFAULT',action='REMOVE_PATH') == {'RUNNING_MODAL'}
    yield .4
    yield from key('RET')
    assert len(curve().splines) == 1 and len(k.pose(curve())) == 3
    yield from key('Z',ctrl=True)
    assert len(curve().splines) == 2 and len(k.pose(curve(),0)) == 4
    report('PASS switch, confirm removal and undo')
    # Box-select across both splines, then transform the current key only.
    # Drag directly from empty space, then add and subtract with Shift.
    for typ, val, xy in [('MOUSEMOVE','NOTHING',(-36,-23)), ('LEFTMOUSE','PRESS',(-36,-23)),
                         ('MOUSEMOVE','NOTHING',(-26,-15)), ('LEFTMOUSE','RELEASE',(-26,-15))]:
        ev(typ, val, pos(*xy))
        yield .18
    assert k.selection(curve()) == {(0, 0)} and not pen._drag
    for count in (2, 1):
        for val in ('PRESS','RELEASE'):
            ev('LEFTMOUSE',val,pos(-4,26),shift=True)
            yield .15
        assert len(k.selection(curve())) == count
    report('PASS direct box drag and Shift toggle')
    yield from key('B')
    assert pen._drag.get('operation') == 'B', pen._drag
    for typ, val, xy in [('LEFTMOUSE','PRESS',(-36,-23)), ('MOUSEMOVE','NOTHING',(-1,29)),
                         ('LEFTMOUSE','RELEASE',(-1,29))]:
        ev(typ, val, pos(*xy))
        yield .2
    chosen = k.selection(curve())
    report('box', chosen)
    assert {s for s,i in chosen} == {0,1} and 2 <= len(chosen) < 7
    assert not pen._drag
    first_key = k.read(k.frame_keys(curve())[1].data)
    def transform(kind, cancel=False):
        start, end = pos(15, 4), pos(20, 11)
        for val in ('PRESS','RELEASE'):
            ev(kind, val, start)
            yield .12
        assert pen._drag.get('operation') == kind, pen._drag
        before = k.poses(curve())
        ev('MOUSEMOVE','NOTHING', end)
        yield .2
        preview = pen._drag['paths']
        assert preview != before and k.poses(curve()) == before
        for val in ('PRESS','RELEASE'):
            ev('ESC' if cancel else 'RET', val, end)
            yield .15
        assert not pen._drag and k.selection(curve()) == chosen
        after = k.poses(curve())
        if cancel:
            assert after == before
            return
        for si, path in enumerate(after):
            for i, knot in enumerate(path):
                assert max((u-v).length for u,v in zip(knot, preview[si][i])) < .001
                assert (knot != before[si][i]) == ((si,i) in chosen)
        assert k.read(k.frame_keys(curve())[1].data) == first_key
        assert k.frame_keys(curve())[11].data[5].radius == value
        yield from key('Z', ctrl=True)
        assert k.poses(curve()) == before
        yield from key('Z', ctrl=True, shift=True)
        assert k.poses(curve()) == after
        report('PASS box transform cancel/key/undo/redo', kind)

    yield from transform('G', True)
    for kind in 'GRS':
        yield from transform(kind)
    assert ui.i18n.tr('Pen Canvas') == '钢笔画布'
    ctx.preferences.view.language = 'en_US'
    yield .5
    assert ui.i18n.tr('Pen Canvas') == 'Pen Canvas'
    report('language', bpy.app.translations.locale, ctx.preferences.view.use_translate_interface,
           bpy.app.translations.pgettext_iface('描边宽度'))
    assert bpy.app.translations.pgettext_iface('描边宽度') == 'Stroke Width'
    # Keep the pointer over the canvas even when another region was active.
    at = (reg.x + 135, reg.y + reg.height // 2)
    ev('MOUSEMOVE', 'NOTHING', at)
    yield .2
    for val in ('PRESS', 'RELEASE'):
        ev('V', val, at)
        yield .2
    # F is the mnemonic of Free in the English handle menu.
    for val in ('PRESS', 'RELEASE'):
        ev('F', val, at)
        yield .25
    assert all(k.modes(curve())[si][i] == 'F' for si, i in chosen)
    report('PASS Chinese and English UI, stable socket schema')
    ctx.preferences.view.language = 'zh_HANS'
    yield .25
    with ctx.temp_override(area=area, region=reg):
        for mode in 'AVLSF':
            assert bpy.ops.node.mg_handles(mode=mode) == {'FINISHED'}
            modes = k.modes(curve())
            assert all(modes[si][i] == mode for si, i in chosen)
            assert k.read(k.frame_keys(curve())[1].data) == first_key
    report('PASS five handle modes on keyed multi-spline selection')
    act('DETACH')
    yield 0.3
    with ctx.temp_override(area=area, region=reg):
        assert pen.basis(ctx) is None
    with ctx.temp_override(area=a, region=next((r for r in a.regions if r.type == 'WINDOW'))):
        assert bpy.ops.node.mg_action(action='CANVAS') == {'FINISHED'}
    yield 0.55
    assert sum((a.type == 'IMAGE_EDITOR' for a in ctx.screen.areas)) == 1
    photo = bpy.data.images.new('Unrelated', width=32, height=32)
    area.spaces.active.image = photo
    yield 0.5
    assert area.spaces.active.as_pointer() not in pen._canvases
    with ctx.temp_override(area=a, region=next((r for r in a.regions if r.type == 'WINDOW'))):
        assert bpy.ops.node.mg_action(action='CANVAS') == {'FINISHED'}
    yield 0.55
    with ctx.temp_override(area=area, region=reg):
        assert not bpy.ops.node.mg_transform.poll() and not bpy.ops.node.mg_handles.poll()
    assert area.spaces.active.image == photo and sum((a.type == 'IMAGE_EDITOR' for a in ctx.screen.areas)) == 2
    with ctx.temp_override(area=a,region=next(r for r in a.regions if r.type=='WINDOW')):
        selected = node()
        assert bpy.ops.node.mg_effect(effect='path_fx') == {'FINISHED'}
        fx = node()
        assert fx.curve == selected.curve and fx.inputs[0].is_linked
    yield .7
    with ctx.temp_override(area=a,region=next(r for r in a.regions if r.type=='WINDOW')):
        assert bpy.ops.node.mg_effect(effect='repeater') == {'FINISHED'}
        assert node().inputs[0].links[0].from_node == fx
        assert bpy.ops.node.mg_title(text='TYPE',capacity=5,duration=12) == {'FINISHED'}
        title = node()
        assert title.inputs['字体'].default_value and title.inputs['进度'].default_value == 0
        ctx.scene.frame_set(ctx.scene.frame_current+12)
    yield .6
    assert title.inputs['进度'].default_value == 1
    report('PASS path effects, repeater and native title animation')
    assert bpy.ops.preferences.addon_disable(module='bl_ext.user_default.qx_motion_shapes') == {'FINISHED'}
    yield 0.3
    assert not pen._maps and (not pen._draw) and (not pen._canvases)
    assert editor_headers() == original_headers
    report('PASS pen')
it = steps()

def run():
    try:
        return next(it)
    except StopIteration:
        pass
    except Exception:
        traceback.print_exc()
    bpy.ops.wm.quit_blender()
bpy.app.timers.register(run)
