# SPDX-License-Identifier: GPL-3.0-or-later
"""Test the packaged Vector Stack using real EXR renders. Add --ui to test Blender's panel and undo."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import traceback

root = Path(__file__).resolve().parent
if '--' not in sys.argv:
    blender = Path(sys.argv[1]).resolve(strict=True)
    for ui_mode in ([False, True] if '--ui' in sys.argv else [False]):
        with tempfile.TemporaryDirectory(prefix='qx_stack_') as tmp:
            wd = Path(tmp)
            env = dict(os.environ, BLENDER_USER_RESOURCES=tmp, TMP=tmp, TEMP=tmp, TMPDIR=tmp,
                       PYTHONDONTWRITEBYTECODE='1', OPENBLAS_NUM_THREADS='1')
            for name in ('CONFIG', 'EXTENSIONS', 'SCRIPTS', 'DATAFILES'):
                env['BLENDER_USER_' + name] = str(wd / name.lower())
            for name in ('QCYCLES_NODE_DEPS', 'BLENDER_USER_EXTENSIONS_REPOS'):
                env.pop(name, None)
            args = ['--enable-event-simulate', '-p', '100', '80', '1500', '930'] if ui_mode else ['-b']
            result = subprocess.run([blender, *args, '--factory-startup', '--offline-mode', '--disable-autoexec',
                                     '-t', '4', '--python-exit-code', '2', '-P', Path(__file__).resolve(),
                                     '--', 'test', *sys.argv[2:]], cwd=wd, env=env, timeout=180,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            print(result.stdout.decode('utf8', 'replace'))
            expect = b'PASS stack UI' if ui_mode else b'PASS stack render'
            if result.returncode or b'Traceback' in result.stdout or expect not in result.stdout:
                sys.exit(1)
    sys.exit(0)

import bpy
import numpy as np
from math import pi
from mathutils import Vector

ctx = bpy.context
prefs = ctx.preferences
repo = next(r for r in prefs.extensions.repos if r.module == 'user_default')
assert '--factory-startup' in sys.argv and not bpy.data.filepath
assert Path(repo.directory).resolve().is_relative_to(Path.cwd())
prefs.view.show_splash = False
prefs.extensions.use_node_extensions = True
wd = Path.cwd()
pkg = root / 'win64/qx_motion_shapes.zip'
assert bpy.ops.extensions.package_install_files(filepath=str(pkg), repo=repo.module, enable_on_install=True) == {'FINISHED'}
ui = sys.modules['bl_ext.user_default.qx_motion_shapes']
stack = ui.stack
print(ui.KEY, bpy.app.build_hash, flush=True)
sc = ctx.scene
r = sc.render
r.resolution_x, r.resolution_y, r.resolution_percentage = 128, 96, 100
r.use_compositing = True
r.compositor_device = 'CPU'
r.compositor_precision = 'FULL'
r.image_settings.file_format = 'OPEN_EXR'
r.image_settings.color_mode = 'RGBA'
r.image_settings.color_depth = '32'
r.engine = 'CYCLES'
sc.cycles.samples = 1
sc.cycles.use_denoising = False
sc.cycles.device = 'CPU'
tree = bpy.data.node_groups.new('Motion', 'CompositorNodeTree')
tree.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
sc.compositor_effects.new('Motion').node_group = tree
dest = tree.nodes.new('NodeGroupOutput')
dest.location = (550, 0)
source = ui.create(tree, sc, 'rectangle', (-390, 180), w=12, h=10, x=-36, y=-8, preview=False)
source.inputs[1].default_value = (1.5, .45, .1, 1)
source.inputs[3].default_value = 0
tree.links.new(source.outputs[0], dest.inputs[0])


def render(frame, name):
    sc.frame_set(frame)
    r.filepath = str(wd/(name+'.exr'))
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    pic = bpy.data.images.load(r.filepath, check_existing=False)
    a = np.empty(128*96*4, 'f')
    pic.pixels.foreach_get(a)
    bpy.data.images.remove(pic)
    assert np.isfinite(a).all()
    return a.reshape(96, 128, 4)


def add(n, kind, **params):
    i = stack.edit(n, 'ADD', kind=kind)
    for field, value in params.items():
        stack.socket(n, i, field).default_value = value
    return i


def draw(n):
    tree.links.new(n.outputs[0], dest.inputs[0])


def alpha(name, frame=1):
    return render(frame, name)[:, :, 3]


def check_renders():
    global tree, sc, r, dest
    raw = render(1, 'raw')
    assert raw[40, 28, 0] == 1.5 and raw[:, :, 3].sum() == 120
    n = stack.new_stack(tree, sc)
    assert all(s.hide for s in list(n.inputs)[7:])
    assert source.curve == n.curve and dest.inputs[0].links[0].from_node == source
    draw(n)
    assert np.array_equal(render(1, 'identity'), raw)
    a = add(n, 'REPEAT', count=3, x=32)
    horizontal = alpha('repeat')
    assert horizontal.sum() == 360 and all(horizontal[40, x] == 1 for x in (28, 60, 92))
    b = add(n, 'TRANSFORM', turn=pi/2)
    vertical = alpha('rotate_last')
    assert abs(vertical.sum()-360) < .01 and all(vertical[y, 72] == 1 for y in (12, 44, 76))
    stack.edit(n, 'UP', b)
    first = alpha('rotate_first')
    assert abs(first.sum()-240) < .01 and first[12, 72] == first[12, 104] == 1
    stack.edit(n, 'TOGGLE', b)
    assert np.array_equal(alpha('bypass'), horizontal)
    stack.edit(n, 'TOGGLE', b)
    stack.edit(n, 'DOWN', b)
    assert np.array_equal(alpha('rotate_again'), vertical)
    stack.edit(n, 'REMOVE', b)
    print('PASS vector copy, reorder, bypass and HDR', flush=True)
    stack.socket(n, a, 'x').default_value = 0
    stack.socket(n, a, 'count').default_value = 2
    assert np.array_equal(alpha('nonzero'), raw[:, :, 3])
    stack.edit(n, 'FILL')
    assert not alpha('parity').any()
    stack.edit(n, 'FILL')
    stack.socket(n, a, 'count').default_value = 3
    pos = stack.socket(n, a, 'x')
    for f, v in ((1, 20), (11, 40)):
        pos.default_value = v
        pos.keyframe_insert(data_path='default_value', frame=f)
    path = pos.path_from_id('default_value')
    move = add(n, 'TRANSFORM', turn=0, x=4)
    stack.edit(n, 'UP', move)
    for f, dx in ((1, 20), (6, 30), (11, 40), (6, 30)):
        im = alpha('keys'+str(f), f)
        assert im[40, 32+dx] == im[40, 32+2*dx] == 1 and im.sum() == 360
    assert stack.socket(n, a, 'x').path_from_id('default_value') == path
    stack.edit(n, 'REMOVE', a)
    assert stack.layers(n)[1] == [(a, 'REPEAT', True)]
    assert alpha('detached').sum() == 120
    try:
        stack.edit(n, 'FREE', a)
    except ValueError:
        pass
    else:
        raise AssertionError('A keyframed slot cannot be reclaimed')
    stack.edit(n, 'RESTORE', a)
    saved = render(6, 'restored')
    assert np.array_equal(saved[:, :, 3], im)
    assert bpy.ops.wm.save_as_mainfile(filepath=str(wd/'stack.blend'), relative_remap=False) == {'FINISHED'}
    assert bpy.ops.wm.open_mainfile(filepath=str(wd/'stack.blend'), use_scripts=False, load_ui=False) == {'FINISHED'}
    tree, sc = bpy.data.node_groups['Motion'], ctx.scene
    r = sc.render
    dest = next(v for v in tree.nodes if v.bl_idname == 'NodeGroupOutput')
    n = stack.active(tree)
    assert stack.layers(n)[0] == [(move, 'TRANSFORM', True), (a, 'REPEAT', True)]
    assert np.array_equal(render(6, 'reopen'), saved)
    if '--gpu' in sys.argv:
        r.compositor_device = 'GPU'
        gpu = render(6, 'gpu_stack')
        assert np.max(np.abs(gpu-saved)) < .002
        print('PASS stack GPU compositor staging', float(np.max(np.abs(gpu-saved))), flush=True)
        r.compositor_device = 'CPU'
    print('PASS winding, animated displacement, detached bindings, save and reopen', flush=True)

    # Recover a source that was completely outside the image before the vector transform.
    hidden = ui.create(tree, sc, 'rectangle', w=12, h=10, x=-120, y=0, preview=False)
    hidden.inputs[3].default_value = 0
    draw(hidden)
    assert not alpha('offscreen').any()
    n = stack.new_stack(tree, sc)
    draw(n)
    add(n, 'REPEAT', count=2, x=120)
    inside = alpha('recover')
    assert inside[48, 64] == 1 and inside.sum() == 120
    print('PASS offscreen geometry restored before rasterization', flush=True)

    # The source uses even/odd across closed splines. Preserve its holes on conversion.
    ring = ui.create(tree, sc, 'rectangle', w=60, h=40, preview=False)
    ui.shapes.populate(ring.curve, 'rectangle', 40, 20, 0, 4, 0, 0, 0, 0)
    ring.inputs[3].default_value = 0
    draw(ring)
    raw_ring = alpha('ring')
    assert raw_ring.sum() == 1600 and raw_ring[48, 64] == 0
    n = stack.new_stack(tree, sc)
    draw(n)
    assert np.array_equal(alpha('ring_stack'), raw_ring)
    stack.edit(n, 'FILL')
    assert alpha('ring_winding').sum() == 2400
    print('PASS multiple contours keep holes during conversion', flush=True)

    # Distinguish simultaneous trimming from trim over the complete copy sequence.
    from bl_ext.user_default.qx_motion_shapes import keys as k
    line = ui.create(tree, sc, 'path', preview=False)
    k.freeze(line.curve)
    k.put(line.curve.splines[0].bezier_points,
          [[Vector((x, -16, 0)) for _ in range(3)] for x in (-48, -24, 0, 24, 48)])
    line.inputs[3].default_value = 4
    n = stack.new_stack(tree, sc)
    draw(n)
    rep = add(n, 'REPEAT', count=2, x=0, y=32)
    seq = add(n, 'SEQUENCE', end=.5)
    f = alpha('sequence')
    assert f[32, 96] == 1 and f[64, 32] == 0
    stack.edit(n, 'REMOVE', seq)
    tr = add(n, 'TRIM', end=.5)
    f = alpha('simultaneous')
    assert f[32, 32] == f[64, 32] == 1 and f[32, 96] == f[64, 96] == 0
    rev = add(n, 'REVERSE')
    assert np.allclose(alpha('reverse_after'), f, atol=2e-5)
    stack.edit(n, 'UP', rev)
    f = alpha('reverse_before')
    assert f[32, 32] == f[64, 32] == 0 and f[32, 96] == f[64, 96] == 1
    stack.edit(n, 'REMOVE', rev)
    stack.socket(n, tr, 'offset').default_value = .75
    f = alpha('wrap')
    assert f[32, 20] == f[32, 96] == 1 and f[32, 64] == 0
    # Tiny positive tails become opaque pixels in downstream shading.
    # The middle opening is 44 px wide in both rows, even with round caps.
    relief = ui.create(tree, sc, 'path', vector=True, reference=line.curve, preview=False)
    tree.links.new(n.outputs[2], relief.inputs[0])
    tree.links.new(relief.outputs[2], dest.inputs[0])
    shade = render(1, 'wrap_shading')[:, :, 0]
    assert shade[32, 20] > 0 and shade[64, 96] > 0 and not shade[:, 44:84].any(), shade[:, 44:84].max()
    assert not f[:, 44:84].any()
    ui.shapes.select(tree, n)
    draw(n)
    stack.edit(n, 'REMOVE', tr)
    add(n, 'WIDTH', start=1, end=.15)
    f = alpha('radius')
    assert f[:, 20].sum() > 7 and f[:, 108].sum() < 2
    assert len(line.curve.splines) == 1 and all(p.radius == 1 for p in line.curve.splines[0].bezier_points)
    print('PASS sequential and parallel arc trim, direction, wrap, point widths and unmodified source', flush=True)

    box = ui.create(tree, sc, 'rectangle', w=60, h=40, preview=False)
    box.inputs[3].default_value = 0
    n = stack.new_stack(tree, sc)
    draw(n)
    clean = alpha('base_box')
    for effect in ('ROUND', 'PUCKER', 'TWIST', 'ZIGZAG'):
        slot = add(n, effect)
        mask = alpha(effect)
        assert mask.sum() > 1 and np.abs(clean-mask).sum() > 10, effect
        stack.edit(n, 'REMOVE', slot)
    slot = add(n, 'WIGGLE')
    clock = tree.nodes.new('CompositorNodeSceneTime')
    t = stack.socket(n, slot, 'time')
    t.hide = False
    tree.links.new(clock.outputs['Seconds'], t)
    corner = add(n, 'ROUND')
    stack.edit(n, 'UP', corner)
    assert t.is_linked and t.links[0].from_node == clock
    one, two = alpha('clock1', 1), alpha('clock24', 24)
    assert np.abs(one-two).sum() > 10 and np.array_equal(one, alpha('rewind', 1))
    stack.edit(n, 'REMOVE', slot)
    assert t.is_linked
    stack.edit(n, 'RESTORE', slot)
    assert np.array_equal(one, alpha('link_restore', 1))
    for _ in range(6):
        add(n, 'REVERSE')
    assert np.array_equal(one, alpha('eight', 1))
    try:
        add(n, 'TRANSFORM')
    except ValueError:
        pass
    else:
        raise AssertionError('A ninth layer must not overwrite other layers')
    assert len(stack.layers(n)[0]) == 8
    print('PASS reorder keeps links, deformation, wiggle rewind and 8-slot boundary', flush=True)
    # A failed candidate must not become a file or poison subsequent requests.
    box = ui.create(tree, sc, 'rectangle', w=12, h=10, preview=False)
    box.inputs[3].default_value = 0
    n = stack.new_stack(tree, sc)
    draw(n)
    baseline = render(1, 'budget_ok')
    for _ in range(3):
        add(n, 'REPEAT', count=256, x=0)
    r.filepath = str(wd/'budget_fail.exr')
    try:
        result = bpy.ops.render.render(write_still=True)
        assert 'FINISHED' not in result
    except RuntimeError:
        pass
    status = bpy.qcycles_nodes.status(ui.KEY)
    assert 'COMPUTATION_FAILED' in status['message'] and 'vector_stack' in status['message'], status
    assert not Path(r.filepath).exists()
    for i in range(3):
        stack.edit(n, 'REMOVE', i)
    assert np.array_equal(baseline, render(1, 'retry'))
    print('PASS stack contour budget rejected, no bad frame, recovery', flush=True)
    print('PASS stack render', flush=True)


def check_panel():
    yield .5
    prefs.view.language = 'zh_HANS'
    prefs.view.use_translate_interface = True
    a = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
    a.ui_type = 'CompositorNodeTree'
    s = a.spaces.active
    s.pin = True
    s.node_tree = tree
    s.show_region_ui = True
    s.show_region_toolbar = False
    s.show_region_asset_shelf = False
    yield .5
    panel = next(r for r in a.regions if r.type == 'UI')
    panel.active_panel_category = 'Motion Graphics'
    region = next(r for r in a.regions if r.type == 'WINDOW')
    with ctx.temp_override(area=a, region=region):
        bpy.ops.ed.undo_push(message='Stack test')
        bpy.ops.node.view_all()
        assert bpy.ops.node.mg_stack(action='NEW') == {'FINISHED'}
        assert bpy.ops.node.mg_stack(action='ADD', kind='REPEAT') == {'FINISHED'}
        assert bpy.ops.node.mg_stack(action='ADD', kind='TWIST') == {'FINISHED'}
        bpy.ops.ed.undo_push(message='Two stack layers')
    yield .6

    def current():
        return stack.active(bpy.data.node_groups['Motion'])

    assert len(stack.layers(current())[0]) == 2
    with ctx.temp_override(area=a, region=region):
        assert bpy.ops.node.mg_stack(action='UP', slot=1) == {'FINISHED'}
        assert bpy.ops.node.mg_stack(action='TOGGLE', slot=1) == {'FINISHED'}
        assert bpy.ops.node.mg_stack(action='REMOVE', slot=0) == {'FINISHED'}
        bpy.ops.ed.undo_push(message='One stack layer')
    yield .6
    assert stack.layers(current())[0] == [(1, 'TWIST', False)]
    with ctx.temp_override(area=a, region=region):
        assert bpy.ops.ed.undo() == {'FINISHED'}
    yield .6
    assert stack.layers(current())[0] == [(0, 'REPEAT', True), (1, 'TWIST', True)]
    with ctx.temp_override(area=a, region=region):
        assert bpy.ops.ed.redo() == {'FINISHED'}
    yield .6
    assert stack.layers(current())[0] == [(1, 'TWIST', False)]
    assert bpy.ops.preferences.addon_disable(module='bl_ext.user_default.qx_motion_shapes') == {'FINISHED'}
    yield .3
    print('PASS stack UI, native undo, redo and unload', flush=True)


if bpy.app.background:
    check_renders()
else:
    it = check_panel()

    def tick():
        try:
            return next(it)
        except StopIteration:
            pass
        except Exception:
            traceback.print_exc()
        bpy.ops.wm.quit_blender()

    bpy.app.timers.register(tick)
