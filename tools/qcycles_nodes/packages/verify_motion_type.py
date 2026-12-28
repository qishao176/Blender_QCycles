# SPDX-License-Identifier: GPL-3.0-or-later
"""Verify native type selectors and glyph controls using 32-bit float renders."""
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
r.resolution_x,r.resolution_y,r.resolution_percentage=320,192,100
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

def render(frame=1):
    sc.frame_set(frame)
    r.filepath = str(wd/'letters.exr')
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    pic = bpy.data.images.load(r.filepath, check_existing=False)
    array = np.empty(320 * 192 * 4, 'f')
    pic.pixels.foreach_get(array)
    bpy.data.images.remove(pic)
    assert np.isfinite(array).all()
    return array.reshape(192, 320, 4)


def patch(image, x, y=96):
    return image[y-18:y+18, x-18:x+18]


def center(tile):
    weights = tile[:,:,3]
    return np.average(np.indices(weights.shape)[1]+.5, weights=weights), np.average(
        np.indices(weights.shape)[0]+.5, weights=weights)


def samples(image):
    return np.array([patch(image, x).sum(axis=(0, 1)) for x in range(40, 281, 40)])


title = ui.motion.title(t, sc, 'HHHHHHH', 9, (0, 0), animator_count=3, seed=37)
t.links.new(title.outputs[0], dest.inputs[0])
sock = title.inputs
sock['字号'].default_value = 26
sock['字距'].default_value = 40
sock['行距'].default_value = 54
sock['入场高度'].default_value = 0
sock['入场旋转'].default_value = 0
sock['入场缩放'].default_value = 1
assert sock['随机种子'].default_value == 37
whole = render()
full = samples(whole)
assert np.min(full[:, 3]) > 20, full


def shuffle(seed):
    sock['随机种子'].default_value = seed
    order = []
    for index in range(7):
        sock['进度'].default_value = (index+1)/7
        glyphs = samples(render())[:, 3] > 5
        assert int(glyphs.sum()) == index+1
        new = set(np.flatnonzero(glyphs)) - set(order)
        assert len(new) == 1
        order.append(int(new.pop()))
    return order


sequence = shuffle(37)
sock['反向'].default_value = True
assert shuffle(37) == sequence[::-1]
sock['反向'].default_value = False
assert sequence != shuffle(132) and sequence == shuffle(37), sequence
assert shuffle(0) == list(range(7))
print('PASS seeded permutation, reverse and rewind', sequence, flush=True)
sock['A 终点'].default_value = 3/7
sock['A 着色'].default_value = 1
sock['A 颜色'].default_value = (1, 0, 0, 1)
sock['B 起点'].default_value = 2/7
sock['B 终点'].default_value = 4/7
sock['B 着色'].default_value = .5
sock['B 颜色'].default_value = (0, 0, 1, 1)
sock['C 偏移'].default_value = 5/7
sock['C 不透明度'].default_value = .4
layers = render(3)
colors = samples(layers)/full
assert np.allclose(colors, [[1,0,0,1],[1,0,0,1],[.5,0,.5,1],[.5,.5,1,1],
                           [1,1,1,1],[.4,.4,.4,.4],[.4,.4,.4,.4]], atol=.001), colors
sock['B 强度'].default_value = sock['C 强度'].default_value = 0
sock['随机种子'].default_value = 37
sock['A 跟随入场'].default_value = True
red = samples(render())
assert set(np.flatnonzero(red[:,1] < 1)) == set(sequence[:3]), red
sock['A 反选'].default_value = True
red = samples(render())
assert set(np.flatnonzero(red[:,1] < 1)) == set(sequence[3:]), red
sock['A 反选'].default_value = False
sock['A 强度'].default_value = 0
print('PASS three selectors, shifted range, overlap, invert, follow shuffle and premultiplied opacity', flush=True)
sock['每行字数'].default_value = 4
block = render(5)
for y, xs in ((123, [100,140,180,220]), (69, [120,160,200])):
    assert all(patch(block, x, y)[:,:,3].sum() > 20 for x in xs)
sock['行对齐'].default_value = -1
left = render(5)
assert patch(left,100,69)[:,:,3].sum() > 20 and patch(left,220,69)[:,:,3].max() == 0
sock['行对齐'].default_value = 1
right = render(5)
assert patch(right,220,69)[:,:,3].sum() > 20 and patch(right,100,69)[:,:,3].max() == 0
sock['文字'].default_value = 'HHH'
short = render(5)
assert np.array_equal(samples(short)[:,3] > 20, [0,0,1,1,1,0,0])
sock['文字'].default_value = ''
assert not render(5).any()
sock['文字'].default_value = 'HHHHHHH'
sock['每行字数'].default_value = 0
assert np.array_equal(render(5), whole)
print('PASS multi-line layout, end-line alignment, empty string and editable length', flush=True)
p = next(n for n in title.node_tree.nodes if n.get('mg_index') == 4).inputs
p['单字颜色'].default_value = (0, 1, 0, 1)
p['单字着色'].default_value = 1
p['单字不透明度'].default_value = .5
p['单字 X'].default_value = 4
p['单字 Y'].default_value = 0
p['单字 Y'].keyframe_insert(data_path='default_value',frame=1)
p['单字 Y'].default_value = 6
p['单字 Y'].keyframe_insert(data_path='default_value',frame=11)
frame1, mid, frame11 = (render(f) for f in (1, 6, 11))
base = np.array(center(patch(whole,160)))
for image, dy in ((frame1, 0), (mid, 3), (frame11, 6)):
    single = patch(image, 160)
    assert np.allclose(np.array(center(single))-base, [4, dy], atol=.1)
    assert np.allclose(samples(image)[3]/full[3], [0,.5,0,.5], atol=.001)
    assert np.array_equal(image[:,:130],whole[:,:130]) and np.array_equal(image[:,190:],whole[:,190:])
p['单字旋转'].default_value = np.pi/2
p['单字缩放'].default_value = .6
smaller = render(6)
assert samples(smaller)[3,3] < samples(mid)[3,3] * .5
p['单字缩放'].default_value = 0
assert samples(render(6))[3,3] == 0
p['单字缩放'].default_value = 1
p['单字旋转'].default_value = 0
sock['文字颜色'].default_value = (1,.5,.2,.5)
tinted = samples(render(6))
assert np.allclose(tinted[0]/full[0], [.5,.25,.1,.5], atol=.001), tinted
sock['文字颜色'].default_value = (1,1,1,1)
print('PASS single glyph position, color, scale, angle, opacity, interpolation and alpha', flush=True)
sock['A 强度'].default_value = 1
sock['B 强度'].default_value = .5
sock['C 强度'].default_value = .7
sock['A 位移 Y'].default_value = -2
sock['B 旋转'].default_value = .25
sock['C 缩放'].default_value = .8
sock['A 过渡字数'].default_value = 1.5
sock['进度'].default_value = .86
ref = render(6)
if '--gpu' in sys.argv:
    r.compositor_device = 'GPU'
    gpu = render(6)
    diff = np.max(abs(gpu-ref))
    print('GPU compositor max difference', float(diff),flush=True)
    assert diff < .012
    r.compositor_device = 'CPU'
assert bpy.ops.wm.save_as_mainfile(filepath=str(wd/'type.blend'),relative_remap=False) == {'FINISHED'}
assert bpy.ops.wm.open_mainfile(filepath=str(wd/'type.blend'),use_scripts=False,load_ui=False) == {'FINISHED'}
sc = ctx.scene
r = sc.render
t = bpy.data.node_groups['Motion']
dest = next(v for v in t.nodes if v.bl_idname == 'NodeGroupOutput')
assert np.array_equal(render(6), ref)
render(11)
assert np.array_equal(render(6), ref)
print('PASS save/reopen, overlapping animated selectors and stable rewind', flush=True)

# At capacity, hidden slots, odd lengths and 64 slots all use the actual
# current count. Editing the seed or length cannot repeat a position.
many = ui.motion.title(t, sc, 'H'*64, 64, (0,0), animator_count=3, columns=8, seed=37)
t.links.new(many.outputs[0], dest.inputs[0])
for name, value in (('字号', 15), ('字距', 38), ('行距', 23),
                    ('行对齐', -1), ('入场高度', 0), ('入场缩放', 1), ('入场旋转', 0)):
    many.inputs[name].default_value = value
for device in (('CPU', 'GPU') if '--gpu' in sys.argv else ('CPU',)):
    r.compositor_device = device
    for length, visible in ((64, 1), (64, 17), (64, 53), (64, 64), (63, 41)):
        many.inputs['文字'].default_value = 'H'*length
        many.inputs['进度'].default_value = visible / length
        alpha = render()[:,:,3].reshape(8,24,8,40).sum(axis=(1,3))
        assert np.count_nonzero(alpha > 3) == visible, (device, length, visible, alpha)
    print('PASS 64 glyph slots, shortened input and exact shuffle counts', device, flush=True)
