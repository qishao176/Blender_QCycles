# SPDX-License-Identifier: GPL-3.0-or-later
"""Verify Motion Shapes with real full-precision renders and a save/reload cycle."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parent
if '--' not in sys.argv:
    blender = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="qx_packages_") as tmp:
        wd = Path(tmp)
        env = dict(os.environ, BLENDER_USER_RESOURCES=tmp, TMP=tmp, TEMP=tmp, TMPDIR=tmp,
                   PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="1")
        for name in ("CONFIG", "EXTENSIONS", "SCRIPTS", "DATAFILES"):
            env["BLENDER_USER_" + name] = str(wd / name.lower())
        for name in ("QCYCLES_NODE_DEPS", "BLENDER_USER_EXTENSIONS_REPOS"):
            env.pop(name, None)
        subprocess.run([blender, "-b", "--factory-startup", "--offline-mode", "--disable-autoexec",
                        "-t", "4", "--python-exit-code", "2", "-P", Path(__file__).resolve(),
                        "--", "test", *sys.argv[2:]], cwd=wd, env=env, check=True, timeout=240)
    sys.exit(0)

import bpy
import numpy as np
from mathutils import Vector

prefs = bpy.context.preferences
repo = next(r for r in prefs.extensions.repos if r.module == 'user_default')
assert '--factory-startup' in sys.argv and not bpy.data.filepath
assert Path(repo.directory).resolve().is_relative_to(Path.cwd())
prefs.extensions.use_node_extensions = True

wd = Path.cwd()
ctx = bpy.context
pkg = root / 'win64/qx_motion_shapes.zip'
assert bpy.ops.extensions.package_install_files(filepath=str(pkg),repo=repo.module,enable_on_install=True)=={'FINISHED'}
ui=sys.modules['bl_ext.user_default.qx_motion_shapes']
print(ui.KEY,bpy.app.build_hash,flush=True)
sc=ctx.scene
r=sc.render
r.resolution_x,r.resolution_y,r.resolution_percentage=128,96,100
r.use_compositing=True
r.compositor_device='CPU'
r.compositor_precision='FULL'
r.image_settings.file_format='OPEN_EXR'
r.image_settings.color_mode='RGBA'
r.image_settings.color_depth='32'
r.engine='CYCLES'
sc.cycles.samples=1
sc.cycles.use_denoising=False
sc.cycles.device='CPU'
t=bpy.data.node_groups.new('Motion','CompositorNodeTree')
t.interface.new_socket(name='Image',in_out='OUTPUT',socket_type='NodeSocketColor')
sc.compositor_effects.new('Motion').node_group=t
dest=t.nodes.new('NodeGroupOutput')
dest.location=(520,0)
n=ui.create(t,sc,'ellipse',(-390,180),w=26,h=30,x=-20)
t.links.new(n.outputs[0],dest.inputs[0])
c=n.curve
o=ui.object_for(sc,c)

from bl_ext.user_default.qx_motion_shapes import keys as k, pen
ctx.view_layer.update()
assert pen.focus(ctx.view_layer,c) == o
n.inputs[3].default_value = 6
n.inputs[1].default_value = (0,0,0,0)
n.inputs[2].default_value = (1,1,1,1)


def knots(*xy):
    return [[Vector((x,y,0)) for _ in range(3)] for x,y in xy]


def render(frame, name):
    sc.frame_set(frame)
    r.filepath = str(wd/(name+'.exr'))
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    pic = bpy.data.images.load(r.filepath,check_existing=False)
    a = np.empty(128*96*4,'f')
    pic.pixels.foreach_get(a)
    bpy.data.images.remove(pic)
    assert np.isfinite(a).all()
    return a.reshape(96,128,4)[:,:,3]


def append(data, close=False):
    k.resize(ctx,o,0,None,False,append=data,close=close)
    k.publish(c,t)


s = c.splines[0]
s.use_cyclic_u = False
k.freeze(c)
k.put(s.bezier_points,knots((-48,-20),(-16,-20),(16,-20),(48,-20)))
k.mark(c,1)
k.add_key(o,1,k.pose(c))
k.add_key(o,11,k.pose(c))
append(knots((-48,20),(48,20)))
assert len(c.splines) == 2
k.add_key(o,11,k.pose(c),(1,3.0))
k.publish(c,t)
k.validate(c)
for f in (1,6,11):
    a = render(f,'stroke'+str(f))
    expected = 6*(1+(f-1)/10)
    widths = a[48:,63:65].sum(axis=0).mean()
    assert abs(widths-expected) < .12, (f,widths)
    assert a[42:54,:].max() == 0 and a[:48,64].sum() == 6
    assert a[:,64].max() == 1
    print('PASS independent strokes',f,'expected',expected,'measured',float(widths),flush=True)
before = a.copy()
k.resize(ctx,o,0,lambda d:k.split(d,0,.5),False,t=.5)
k.publish(c,t)
assert abs(k.radius(c,1)-2) < 1e-5
after = render(11,'split')
assert np.max(abs(after-before)) < .04
assert np.array_equal(render(11,'repeat'), after)
print('PASS split and repeat',float(np.max(abs(after-before))),flush=True)
n.inputs[5].default_value = .5
trim = render(11,'trim')
assert trim[:,80:].max() == 0 and trim[68,40] == trim[28,40] == 1
assert trim[48:,61].sum() > 10
n.inputs[5].default_value = 1
assert bpy.ops.wm.save_as_mainfile(filepath=str(wd/'paths.blend'),relative_remap=False) == {'FINISHED'}
assert bpy.ops.wm.open_mainfile(filepath=str(wd/'paths.blend'),use_scripts=False,load_ui=False) == {'FINISHED'}
sc = ctx.scene
r = sc.render
t = bpy.data.node_groups['Motion']
n = next(v for v in t.nodes if v.get('qx_effect') == 'path')
dest = next(v for v in t.nodes if v.bl_idname == 'NodeGroupOutput')
c = n.curve
o = ui.object_for(sc,c)
ctx.view_layer.update()
assert pen.focus(ctx.view_layer,c) == o
assert len(c.splines)==2 and len(c.shape_keys.key_blocks)==3
k.validate(c)
assert np.array_equal(render(11,'reopen'), after)
print('PASS per-spline trim and save/reopen',flush=True)
if '--gpu' in sys.argv:
    r.compositor_device = 'GPU'
    gpu = render(11,'gpu')
    assert np.max(abs(gpu-after)) < .002
    print('PASS GPU compositor staging',float(np.max(abs(gpu-after))),flush=True)
    r.compositor_device = 'CPU'
append(knots((-36,-15),(36,-15),(36,15),(-36,15)),True)
append(knots((-10,-9),(10,-9),(10,9),(-10,9)),True)
n.inputs[1].default_value = (1,1,1,1)
n.inputs[3].default_value = 0
fill = render(6,'fill')
assert fill[48,64] == 0 and fill[48,84] == 1 and fill[68,64] == 0
assert fill.sum() == 72*30-20*18
print('PASS nested fill, no open fill',float(fill.sum()),flush=True)
vec = ui.create(t,sc,'path',(0,0),vector=True,reference=c,preview=False)
for idx in (3,5,9):
    vec.inputs[idx].default_value = 0
t.links.new(vec.outputs[0],dest.inputs[0])
mask = render(6,'vector')
assert mask[48,64] == 0 and mask[48,84] == 1 and mask[68,64] == 1
vec.inputs[9].default_value = 6
outline = render(11,'outline')
assert outline[48,84] == 0 and outline[48,100] == 1 and outline[68,64] == 1
print('PASS mixed vector fill and outline',flush=True)

# Drop the first path. All later coordinates and KeyBlock radii must shift together.
k.mark(c,0,0)
k.resize(ctx,o,0,None,True,remove=True)
k.publish(c,t)
assert len(c.splines) == 3 and len(k.pose(c)) == 3
assert k.frame_keys(c)[11].data[1].radius == 2
assert k.frame_keys(c)[11].data[2].radius == 3
k.validate(c)
assert np.array_equal(render(11,'removed')[48:],outline[48:])
print('PASS remove spline keeps animated offsets',flush=True)

# Use a fresh straight path for analytic dash, trim and taper checks.
line = ui.create(t,sc,'path',(100,-800),w=96,h=20,preview=False)
k.freeze(line.curve)
k.put(line.curve.splines[0].bezier_points,knots((-48,0),(-24,0),(0,0),(24,0),(48,0)))
line.inputs[3].default_value = 4
fx = ui.motion.add_effect(t,'path_fx')
assert line.curve == fx.curve
t.links.new(fx.outputs[0],dest.inputs[0])
solid = render(1,'solid')
assert solid[:,64].sum() == 4
fx.inputs[8].default_value = 8
fx.inputs[9].default_value = 8
dashes = render(1,'dash')
assert all(dashes[48,x] == 1 and dashes[48,x+8] == 0 for x in range(20,109,16))
fx.inputs[10].default_value = 8
shifted = render(1,'phase')
assert shifted[48,20] == 0 and shifted[48,28] == 1
fx.inputs[8].default_value = fx.inputs[10].default_value = 0
fx.inputs[7].default_value = .75
fx.inputs[5].default_value = .5
wrap = render(1,'wrap')
assert wrap[48,20] == wrap[48,96] == 1 and wrap[48,64] == 0
fx.inputs[5].default_value = 1
fx.inputs[7].default_value = 0
fx.inputs[11].default_value = fx.inputs[12].default_value = .5
taper = render(1,'taper')
assert taper[:,18].sum() < 1 and taper[:,64].sum() > 3.8 and taper[:,110].sum() < 1
fx.inputs[11].default_value = fx.inputs[12].default_value = 0
fx.inputs[13].default_value = .75
fx.inputs[14].default_value = 32
wave = render(1,'wave')
assert wave[:,24].sum() > 6 and wave[:,40].sum() < 2
fx.inputs[13].default_value = 0
print('PASS dash, phase, wrapped trim, taper, width wave',flush=True)
for j,v in [(17,.7),(18,6),(20,9)]:
    fx.inputs[j].default_value = v
    result = render(1,'style'+str(j))
    assert result.sum() > 0 and np.abs(result-solid).sum() > 25
    fx.inputs[j].default_value = 0
fx.inputs[20].default_value = 7
clock = t.nodes.new('CompositorNodeSceneTime')
t.links.new(clock.outputs['Seconds'],fx.inputs[22])
first = render(1,'wiggle1')
second = render(24,'wiggle2')
assert not np.array_equal(first,second)
assert np.array_equal(first,render(1,'rewind'))
print('PASS twist, zigzag, animated wiggle and rewind',flush=True)
box = ui.create(t,sc,'rectangle',w=40,h=40,preview=False)
box.inputs[3].default_value = 0
rounded = ui.motion.add_effect(t,'path_fx')
t.links.new(rounded.outputs[0],dest.inputs[0])
square = render(1,'square')
rounded.inputs[15].default_value = 10
corners = render(1,'corners')
assert 1500 < corners.sum() < square.sum()-50 and corners[29,45] == 0
rounded.inputs[16].default_value = .3
assert np.abs(render(1,'pucker')-corners).sum() > 100
print('PASS round corners and pucker',flush=True)
for style in ('radial_fill','radial_stroke'):
    ui.shapes.select(t,box)
    box.inputs[3].default_value = 4
    grad = ui.shapes.add_style(t,box,style)
    grad.inputs[2].default_value = (1,1,1,1)
    grad.inputs[4].default_value = (0,0,0,0)
    grad.inputs[6].default_value = 24
    t.links.new(grad.outputs[0],dest.inputs[0])
    a = render(1,style)
    expected = 1-np.hypot(.5,.5 if style=='radial_fill' else 19.5)/24
    assert abs(a[48 if style=='radial_fill' else 67,64]-expected)<.001
print('PASS radial fill and stroke',flush=True)
dot = ui.create(t,sc,'rectangle',w=8,h=8,x=-32,preview=False)
dot.inputs[3].default_value = 0
rep = ui.motion.add_effect(t,'repeater')
t.links.new(rep.outputs[0],dest.inputs[0])
rep.inputs[1].default_value = 3
rep.inputs[3].default_value = 32
rep.inputs[10].default_value = .5
a = render(1,'repeat3')
assert np.allclose(a[48,[32,64,96]],[1,.75,.5]) and abs(a.sum()-144)<.01
rep.inputs[1].default_value = 4
rep.inputs[3].default_value = 0
rep.inputs[5].default_value = np.pi*.5
rep.inputs[10].default_value = 1
b = render(1,'orbit')
assert abs(b.sum()-256)<.01 and min(b[48,32],b[48,96],b[16,64],b[80,64]) == 1
rep.inputs[6].default_value = .8
assert 128 < render(1,'scaled').sum() < 180
print('PASS repeater translation, opacity, rotation and scale',flush=True)
title = ui.motion.title(t,sc,'ABCD',5,(0,0))
title.inputs['字号'].default_value = 26
title.inputs['字距'].default_value = 26
t.links.new(title.outputs[0],dest.inputs[0])
title.inputs['进度'].default_value = 0
assert render(1,'hidden').max()==0
title.inputs['进度'].default_value = .25
letter = render(2,'first')
assert letter[:,:48].sum()>10 and letter[:,48:].max()==0
title.inputs['进度'].default_value = 1
word = render(3,'word')
assert all(word[:,i:i+26].sum()>10 for i in range(12,116,26))
title.inputs['起点'].default_value = .5
tail = render(3,'tail')
assert tail[:,:64].max() == 0 and tail[:,64:].sum()>20
title.inputs['反向'].default_value = True
head = render(3,'head')
assert head[:,64:].max()==0 and head[:,:64].sum()>20
title.inputs['过渡字数'].default_value = 3
soft = render(3,'soft')
assert 0 < soft[:,64:].sum() < tail[:,64:].sum()
title.inputs['起点'].default_value = 0
title.inputs['过渡字数'].default_value = 1
title.inputs['反向'].default_value = False
print('PASS text start, reverse and feather',flush=True)
title.inputs['文字'].default_value = 'XY'
short = render(4,'short')
assert short[:,38:90].sum()>20 and short[:,:36].max()==0
print('PASS editable text, range reveal and centered reflow',flush=True)

path = ui.object_for(sc,line.curve)
on_path = ui.motion.title(t,sc,'AB',2,(0,0),path)
on_path.inputs['字号'].default_value = 14
on_path.inputs['路径字距'].default_value = .4
t.links.new(on_path.outputs[0],dest.inputs[0])
def center_x(alpha):
    return np.average(np.indices(alpha.shape)[1]+.5,weights=alpha)
left = render(1,'text_left')
on_path.inputs['路径中心'].default_value = .75
right = render(1,'text_right')
assert abs(center_x(right)-center_x(left)-24) < .2
path.rotation_euler.z = np.pi*.5
up = render(1,'text_up')
assert abs(center_x(up)-64) < 3 and center_x(up.T) > 68
print('PASS text follows native Bezier position and tangent',flush=True)
