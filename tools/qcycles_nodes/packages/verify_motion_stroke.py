# SPDX-License-Identifier: GPL-2.0-or-later
"""Render the packaged advanced stroke node in a disposable Blender profile."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parent
if '--' not in sys.argv:
    blender = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='qx_stroke_') as tmp:
        wd = Path(tmp)
        env = dict(os.environ, BLENDER_USER_RESOURCES=tmp, TMP=tmp, TEMP=tmp, TMPDIR=tmp,
                   PYTHONDONTWRITEBYTECODE='1', OPENBLAS_NUM_THREADS='1')
        for name in ('CONFIG', 'EXTENSIONS', 'SCRIPTS', 'DATAFILES'):
            env['BLENDER_USER_' + name] = str(wd / name.lower())
        for name in ('QCYCLES_NODE_DEPS', 'BLENDER_USER_EXTENSIONS_REPOS'):
            env.pop(name, None)
        subprocess.run([blender, '-b', '--factory-startup', '--offline-mode', '--disable-autoexec',
                        '-t', '4', '--python-exit-code', '2', '-P', Path(__file__).resolve(),
                        '--', 'test', *sys.argv[2:]], cwd=wd, env=env, check=True, timeout=180)
    sys.exit(0)

import bpy
import numpy as np

ctx = bpy.context
wd = Path.cwd()
prefs = ctx.preferences
repo = next(r for r in prefs.extensions.repos if r.module == 'user_default')
assert '--factory-startup' in sys.argv and not bpy.data.filepath
assert Path(repo.directory).resolve().is_relative_to(wd)
prefs.extensions.use_node_extensions = True
pkg = root / 'win64/qx_motion_shapes.zip'
assert bpy.ops.extensions.package_install_files(
    filepath=str(pkg), repo=repo.module, enable_on_install=True) == {'FINISHED'}
ui = sys.modules['bl_ext.user_default.qx_motion_shapes']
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
dest.location = (520, 0)
raw = bpy.qcycles_nodes._new_from_menu(tree, ui.KEY, 'path', sc)
assert raw.curve and not raw.inputs[0].is_linked
shared_canvas = None
for make in (lambda: ui.stroke.add(tree), lambda: ui.motion.add_effect(tree, 'path_fx'),
             lambda: ui.stack.new_stack(tree, sc)):
    ui.shapes.select(tree, raw)
    branch = make()
    canvas = branch.inputs[0].links[0].from_node
    assert branch.curve == raw.curve and canvas.get('motion_canvas') == 1
    assert not raw.inputs[0].is_linked and not raw.outputs[0].is_linked
    assert not shared_canvas or shared_canvas == canvas
    shared_canvas = canvas
    tree.nodes.remove(branch)
tree.nodes.remove(raw)
print('PASS Shift-A source, independent branches and shared canvas', flush=True)
source = ui.create(tree, sc, 'path', (-390, 180), preview=False)
tree.links.new(source.outputs[0], dest.inputs[0])
source.inputs[1].default_value = (0, 0, 0, 0)
source.inputs[2].default_value = (1, .5, 0, 1)
source.inputs[3].default_value = 12
node = ui.stroke.add(tree)
assert node.curve == source.curve and node.inputs[3].default_value == 12
assert node.inputs[0].links[0].from_socket == source.inputs[0].links[0].from_socket
assert dest.inputs[0].links[0].from_node == source
assert ui.shapes.active_shape(tree) == node
assert bpy.qcycles_nodes.new(tree, ui.KEY, 'stroke_style').curve
ui.shapes.select(tree, node)
tree.links.new(node.outputs[0], dest.inputs[0])
curve = node.curve
print('PASS stroke branch, native default curve and links', flush=True)


def path(*points, cyclic=False, append=False):
    if not append:
        curve.splines.clear()
    spline = curve.splines.new('BEZIER')
    spline.use_cyclic_u = cyclic
    spline.bezier_points.add(len(points)-1)
    for p, (x, y) in zip(spline.bezier_points, points):
        p.co = x, y, 0
        p.radius = 1
        p.handle_left_type = p.handle_right_type = 'VECTOR'
    curve.splines.active = spline
    curve.update_tag()
    tree.update_tag()
    return spline


def image(name, frame=1):
    sc.frame_set(frame)
    r.filepath = str(wd/(name+'.exr'))
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    pic = bpy.data.images.load(r.filepath, check_existing=False)
    a = np.empty(128*96*4, 'f')
    pic.pixels.foreach_get(a)
    bpy.data.images.remove(pic)
    assert np.isfinite(a).all()
    pixels = a.reshape(96, 128, 4)
    assert pixels[:, :, 3].min() >= 0 and pixels[:, :, 3].max() <= 1
    return pixels


def alpha(name, frame=1):
    return image(name, frame)[:, :, 3]


def set_values(start, *values):
    for i, value in enumerate(values, start):
        node.inputs[i].default_value = value


path((-40, 0), (40, 0))
areas = []
for i, expected in enumerate((80*12, 80*12 + np.pi*36, 92*12)):
    set_values(7, i)
    a = image('cap' + str(i))
    assert np.allclose(a[:, :, 0], a[:, :, 3]) and np.allclose(a[:, :, 1], .5*a[:, :, 3])
    measured = float(a[:, :, 3].sum())
    assert abs(measured - expected) < .8, (i, measured, expected)
    areas.append(measured)
print('PASS stroke butt, round and square caps', areas, flush=True)

set_values(3, 20)
set_values(7, 0)
corner = [(-32, 0), (0, 0), (0, 32)]
path(*corner)
areas = []
for i, expected in enumerate((1280, 1180 + np.pi*25, 1230)):
    set_values(8, i, 4)
    a = alpha('join'+str(i))
    measured = float(a.sum())
    assert abs(measured - expected) < .8, (i, measured, expected)
    path(*reversed(corner))
    assert np.max(abs(alpha('rev'+str(i))-a)) < .001
    path(*corner)
    areas.append(measured)
set_values(8, 0, 1.2)
assert np.array_equal(alpha('limit'), a)
print('PASS stroke miter, round, bevel, reverse and miter limit', areas, flush=True)

set_values(3, 12)
set_values(7, 0, 0, 4)
path((-40, 0), (40, 0))
path((0, -30), (0, 30), append=True)
a = alpha('cross')
assert a[48, 64] == 1 and abs(a.sum() - 12*(80+60-12)) < .01
path((-32, -30), (32, 30), (-32, 30), (32, -30))
assert alpha('self')[48, 64] == 1
path((-40, 0), (40, 0), (-40, 0))
assert abs(alpha('turn').sum() - 960) < .01
print('PASS stroke crossing splines, self-intersection and cusp', flush=True)

path((-40, 0), (40, 0))
set_values(10, 10, 4, 4, 2, 2, 3)
for i, phase in enumerate((0, 2, -8, 25, 2503)):
    set_values(16, phase)
    a = alpha('dash'+str(i))
    phase_x = (np.arange(80)-phase) % 25
    expected = (phase_x < 10) | ((phase_x >= 14) & (phase_x < 18)) | ((phase_x >= 20) & (phase_x < 22))
    assert np.allclose(a[48, 24:104], expected), (phase, a[48, 24:104], expected)
set_values(4, .25, .75)
b = alpha('trim')
assert np.array_equal(b[:, 44:84], a[:, 44:84])
assert b[:, :44].max() == 0 and b[:, 84:].max() == 0
set_values(4, .75, .25)
assert alpha('empty').sum() == 0
set_values(4, 0, 1)
set_values(7, 1)
set_values(10, 6, 2, 0, 0, 0, 0, 0)
assert alpha('overlap')[48, 24:104].min() == 1
print('PASS stroke three dash pairs, phase, trim and overlapping caps', flush=True)

path((-20, -20), (20, -20), (20, 20), (-20, 20), cyclic=True)
set_values(7, 0, 0, 4)
set_values(10, 0, 0, 0, 0, 0, 0, 0)
closed = alpha('closed')
assert abs(closed.sum() - 1920) < .01 and closed[48, 64] == 0
set_values(10, 24, 16, 0, 0, 0, 0, -12)
dash = alpha('seam')
assert dash[22, 38] == 1 and dash[48, 64] == 0
assert abs(dash.sum() - 4*24*12) < .01
set_values(10, 0)
path((-8, -8), (8, -8), (8, 8), (-8, 8), cyclic=True, append=True)
node.inputs[1].default_value = (0, 0, 1, 1)
tree.links.new(node.outputs[1], dest.inputs[0])
mask = image('hole')[:, :, 0]
assert mask[48, 64] == 0 and mask[48, 79] == 1 and abs(mask.sum()-1344) < .01
tree.links.new(node.outputs[2], dest.inputs[0])
edge = image('outline')[:, :, 0]
assert edge[48, 64] == 0 and edge[48, 83] == 1
tree.links.new(node.outputs[0], dest.inputs[0])
node.inputs[1].default_value = (0, 0, 0, 0)
print('PASS stroke cyclic seam, original even-odd fill and separate masks', flush=True)

path((-40, 0), (40, 0))
set_values(3, 8)
from bl_ext.user_default.qx_motion_shapes import keys

obj = ui.object_for(sc, curve)
keys.add_key(obj, 1, keys.pose(curve))
keys.add_key(obj, 11, keys.pose(curve), (1, 3))
keys.publish(curve, tree)
for frame, expected in ((1, 8), (6, 12), (11, 16)):
    a = alpha('width'+str(frame), frame)
    measured = float(a[:, 63:65].sum(axis=0).mean())
    assert abs(measured - expected) < .03, (frame, measured)
assert np.array_equal(alpha('rewind', 1), alpha('repeat', 1))
assert bpy.ops.wm.save_as_mainfile(filepath=str(wd/'stroke.blend'), relative_remap=False) == {'FINISHED'}
assert bpy.ops.wm.open_mainfile(filepath=str(wd/'stroke.blend'), use_scripts=False, load_ui=False) == {'FINISHED'}
sc = ctx.scene
r = sc.render
assert np.array_equal(alpha('reopen', 11), a)
print('PASS stroke animated radii, rewind and save/reopen', flush=True)
if '--gpu' in sys.argv:
    r.compositor_device = 'GPU'
    b = alpha('staging', 11)
    assert np.max(abs(a-b)) < .002
    print('PASS stroke GPU compositor staging', float(np.max(abs(a-b))), flush=True)
