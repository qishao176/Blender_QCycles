# SPDX-License-Identifier: GPL-3.0-or-later
"""Executed by check_canvas.py, never in an existing user project."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import traceback
import zipfile
import bpy
import numpy as np

if not __debug__:
    raise RuntimeError("Tests require Python assertions")
wd = Path(os.environ["QX_HOME"]).resolve(strict=True)
assert wd.name.startswith("ofx_canvas_") and wd == Path.cwd()
assert not bpy.data.filepath
api = bpy.qcycles_nodes
repo = next(r for r in bpy.context.preferences.extensions.repos if r.module == 'user_default')
assert Path(repo.directory).resolve().is_relative_to(wd)
bpy.context.preferences.extensions.use_node_extensions = True
assert api.is_trusted() and {'image_domain_v1', 'typed_inputs_v1'} <= set(api.FEATURES)
pkg = Path(os.environ['QX_ZIP'])
with zipfile.ZipFile(pkg) as z:
    info = json.loads(z.read('catalog.json'))
key = info['key']
module = key.split('@')[0]
if 'QX_SIDE_ZIP' in os.environ:
    assert module == 'qx_ofx_sequence'
    assert bpy.ops.extensions.package_install_files(filepath=os.environ['QX_SIDE_ZIP'], repo=repo.module,
                                                    enable_on_install=True) == {'FINISHED'}
    assert any(p['key'] == 'qx_ofx_library@2.0.0' for p in api.packages())
assert bpy.ops.extensions.package_install_files(filepath=str(
    pkg), repo=repo.module, enable_on_install=True) == {'FINISHED'}
assert any(p['key'] == key for p in api.packages())
ui = sys.modules['bl_ext.user_default.'+module]
scene = bpy.context.scene
render = scene.render
suite = os.environ['QX_CANVAS_TEST']
W, Y = {'1080p': (1920, 1080), 'uhd': (3840, 2160)}.get(suite, (96, 64))
render.resolution_x, render.resolution_y, render.resolution_percentage = W, Y, 100
render.use_compositing = True
if hasattr(render, 'use_auto_compositing'):
    render.use_auto_compositing = True
device = render.compositor_device = os.environ['QX_DEVICE']
render.compositor_precision = 'FULL'
render.image_settings.file_format = 'OPEN_EXR'
render.image_settings.color_mode = 'RGBA'
render.image_settings.color_depth = '32'
render.engine = 'CYCLES'
scene.cycles.samples = 1
scene.cycles.use_denoising = False
scene.cycles.device = 'CPU'
tree = bpy.data.node_groups.new('OFX · validation', 'CompositorNodeTree')
tree.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
scene.compositor_effects.new('OFX · validation').node_group = tree
dest = tree.nodes.new('NodeGroupOutput')
dest.location = (450, 0)
variants = {p['index']: p for p in info['fx'] if p.get('canvas')}
report = dict(blender=bpy.app.version_string, package=key, sha=hashlib.sha256(pkg.read_bytes()).hexdigest(),
              protocol=api.PROTOCOL, features=sorted(api.FEATURES), blender_pid=os.getpid(), device=device,
              background=bpy.app.background, suite=suite, width=W, height=Y, runs=[])
port = ui.socket


def save():
    (wd/'results.json').write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str, allow_nan=False), 'utf8')


def chart(w, h, k=0):
    # Asymmetric HDR, signed, non-opaque and premultiplied. Indexing is bottom-up.
    y, x = np.indices((h, w))
    a = ((x//9+y//7+3*k) % 7+1)/8.
    image = np.stack(((x+k*k) % 101/49-.1, ((y+k*13) % 67)/56, ((x ^ y)+k*7) % 89/78, a), axis=-1)
    image[:, :, :3] *= image[:, :, 3:]
    return np.ascontiguousarray(image, 'f')


def add_picture(data, label, alpha=False):
    h, w, _ = data.shape
    pic = bpy.data.images.new(label, w, h, alpha=True, float_buffer=True)
    pic.alpha_mode = 'PREMUL'
    pic.pixels.foreach_set(np.ascontiguousarray(data, dtype='f').ravel())
    pic.update()
    reader = tree.nodes.new('CompositorNodeImage')
    reader.image = pic
    return reader.outputs['Alpha' if alpha else 'Image']


def settings_on(node, **params):
    spec = ui.FX[node['qx_effect']]
    for k, v in params.items():
        socket = port(node, spec, k)
        desc = next(c for c in spec['controls'] if c['id'] == k)
        if socket.bl_idname == 'NodeSocketMenu':
            socket.default_value = desc['options'][int(v)]
            assert socket.default_value == desc['options'][int(v)]
        else:
            if socket.bl_idname == 'NodeSocketBool':
                v = bool(v)
            elif socket.bl_idname == 'NodeSocketInt':
                assert int(v) == v
                v = int(v)
            socket.default_value = v
            assert np.allclose(socket.default_value, v), (k, v, list(
                socket.default_value) if np.ndim(v) else socket.default_value)


def effect(ix, *ports, **params):
    spec = variants[ix]
    node = ui.new_node(tree, spec['id'], attach=False, condensed=False)
    for j, entry in enumerate(ports):
        if entry is not None:
            tree.links.new(entry, node.inputs[j])
    settings_on(node, **params)
    return node


def read_pixels(target):
    im = bpy.data.images.load(str(target), check_existing=False)
    im.alpha_mode = 'PREMUL'
    w, h = im.size[:]
    data = np.empty((h, w, 4), 'f')
    im.pixels.foreach_get(data.ravel())
    bpy.data.images.remove(im)
    return data


def trial(node, label, expected=None, domain=None, reject='', tol=2e-5, frame=None):
    if frame is not None:
        scene.frame_set(frame)
    if not dest.inputs[0].is_linked or dest.inputs[0].links[0].from_node != node:
        tree.links.new(node.outputs[0], dest.inputs[0])
    target = wd/(label+'.exr')
    assert not target.exists()
    render.filepath = str(target)
    before = api.status(key)
    t = time.perf_counter()
    try:
        outcome = bpy.ops.render.render(write_still=True)
        err = ''
    except RuntimeError as exc:
        outcome = {'CANCELLED'}
        err = str(exc)
    status = api.status(key)
    msg = status['message']
    elapsed = time.perf_counter()-t
    record = dict(case=label, effect=node.get('qx_effect', ''), status=status, error=err, reject=reject,
                  requests=status['requests']-before['requests'], seconds=elapsed, wrote=target.exists())
    report['runs'].append(record)
    print('LAB TEST', label, ' '.join(outcome), msg[:143], flush=True)
    save()
    if reject:
        record['ok'] = not target.exists() and outcome == {'CANCELLED'} and reject in (msg+err)
        save()
        assert record['ok'], record
        return
    assert outcome == {'FINISHED'} and target.is_file(), record
    a = read_pixels(target)
    assert np.isfinite(a).all()
    record.update(pixel_sha=hashlib.sha256(a.tobytes()).hexdigest(), render_size=list(
        a.shape), rgba_min=a.min((0, 1)).tolist(), rgba_max=a.max((0, 1)).tolist())
    idx = np.argwhere(np.any(np.abs(a) > 1e-5, axis=2))
    if idx.size:
        record['actual_nonzero'] = [int(v) for v in (*idx.min(0)[::-1], *(idx.max(0)[::-1]+1))]
    m = re.search(r'canvas (\d+)x(\d+) at (-?\d+),(-?\d+) child (\d+)', msg)
    if m:
        record.update(domain=list(map(int, m.groups()[:4])), pid=int(m.group(5)))
    if expected is not None:
        assert expected.shape == a.shape
        diff = abs(a-expected)
        record.update(peak=float(diff.max()), alpha_peak=float(
            diff[:, :, 3].max()), mean=float(diff.mean()))
    print('LAB PIXEL', label, a.shape, record.get('actual_nonzero'),
          a[Y//2, W//2, :], record.get('peak'), flush=True)
    assert not any(ctypes.windll.kernel32.GetModuleHandleW(
        str(Path(b['path']).name))for b in info['sources'])
    record['ok'] = record.get('peak', 0) <= tol and (domain is None or record.get('domain') == list(domain))
    save()
    if not record['ok']:
        print('LAB MISMATCH', label, domain, record.get('peak'), flush=True)
    return a


def done():
    bad = [r['case']for r in report['runs']if not r['ok']]
    report['failed'] = bad
    save()
    print('LAB DONE', len(report['runs']), bad, flush=True)
    assert not bad


def plane_at(data, x=0, y=0, w=None, h=None):
    if w is None:
        w = W
    if h is None:
        h = Y
    out = np.zeros((h, w, 4), 'f')
    height, width = data.shape[:2]
    x0, y0 = max(x, 0), max(y, 0)
    x1, y1 = min(x+width, w), min(y+height, h)
    if x0 < x1 and y0 < y1:
        out[y0:y1, x0:x1] = data[y0-y:y1-y, x0-x:x1-x]
    return out


def viewer_case():
    # Blender skips Viewer evaluation in background mode. Exercise a new editor
    # and an existing Viewer in a separate factory-startup process.
    area = max((a for a in bpy.context.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width*a.height)
    image_editor = next(a for a in bpy.context.screen.areas if a.type == 'PROPERTIES')
    area.type = 'NODE_EDITOR'
    area.ui_type = 'CompositorNodeTree'
    space = area.spaces.active
    space.show_backdrop = False
    space.pin = True
    space.node_tree = tree
    image_editor.type = 'IMAGE_EDITOR'
    region = next(r for r in area.regions if r.type == 'WINDOW')
    other = effect(83, p_color=(.75, .5, .25))
    other.location = (-300, -155)
    tree.links.new(other.outputs[0], dest.inputs[0])
    original = tree.nodes.new('CompositorNodeViewer')
    tree.links.new(other.outputs[0], original.inputs[0])
    original.location = (155, -520)
    image_editor.spaces.active.image = bpy.data.images['Viewer Node']
    started = time.perf_counter()
    state = {}

    def check():
        if time.perf_counter()-started > 40:
            raise TimeoutError(str(api.status(key)))
        with bpy.context.temp_override(area=area, region=region, space_data=space):
            if 'new' not in state:
                if space.edit_tree != tree:
                    return .15
                tool = getattr(bpy.ops, module).tool
                wm = bpy.context.window_manager
                setattr(wm, module+'_kind', 'CANVAS')
                setattr(wm, module+'_legacy', True)
                assert {p['id']for p in ui.filter_fx(wm)} == {p['id']for p in variants.values()}
                tree.nodes.active = None
                assert tool(mode='ADD', effect=variants[83]['id']) == {'FINISHED'}
                n = tree.nodes.active
                assert n.get('qx_effect') == variants[83]['id']
                assert not any(s.is_linked for s in n.inputs)
                n.location = (-300, 225)
                settings_on(n, p_color=(.25, .5, .75), p_size_x=.5,
                            p_size_y=.5, p_bottomleft_x=12, p_bottomleft_y=8)
                trial(other, 'separate_final', np.broadcast_to(
                    np.array([.75, .5, .25, 1.], 'f'), (Y, W, 4)))
                tree.nodes.active = original
                assert bpy.ops.node.activate_viewer() == {'FINISHED'}
                ui.focus(tree, n)
                assert tool(mode='VIEW') == {'FINISHED'}
                assert tree.nodes.active == n and not space.show_backdrop
                assert original.inputs[0].links[0].from_node == other
                assert dest.inputs[0].links[0].from_node == other
                if 'compositor_run' in dir(bpy.ops.node):
                    assert bpy.ops.node.compositor_run() == {'FINISHED'}
                state['new'] = n
                return .25
            pic = bpy.data.images['Viewer Node']
            again = state.get('rewired', False)
            expected = (96, 64) if again else (48, 32)
            if bpy.app.is_job_running('COMPOSITE') or tuple(pic.size) != expected:
                return .25
            w, h = pic.size[:]
            pixels = np.empty((h, w, 4), 'f')
            pic.pixels.foreach_get(pixels.ravel())
            record = dict(case='viewer_reuse' if again else 'viewer', size=[
                          w, h], rgba=pixels[0, 0].tolist(), status=api.status(key), backdrop=space.show_backdrop)
            report['runs'].append(record)
            save()
            assert not space.show_backdrop
            assert np.allclose(pixels, [.75, .5, .25, 1.] if again else [.25, .5, .75, 1.])
            viewers = [v for v in tree.nodes if v.bl_idname == 'CompositorNodeViewer']
            assert len(viewers) == 2
            owned, = [v for v in viewers if v.get('ofx_preview_package') == key]
            assert owned.inputs[0].links[0].from_node == (other if again else state['new'])
            assert dest.inputs[0].links[0].from_node == other and original.inputs[0].links[0].from_node == other
            record['ok'] = True
            if not again:
                ui.focus(tree, other)
                assert getattr(bpy.ops, module).tool(mode='VIEW') == {'FINISHED'}
                assert tree.nodes.active == other and not space.show_backdrop
                if 'compositor_run' in dir(bpy.ops.node):
                    assert bpy.ops.node.compositor_run() == {'FINISHED'}
                state['rewired'] = True
                return .25
            done()

    def poll():
        try:
            delay = check()
        except Exception:
            traceback.print_exc()
            delay = None
        if delay is None:
            bpy.ops.wm.quit_blender()
        return delay
    bpy.app.timers.register(poll, first_interval=.5)


def spatial_case():
    full = (W, Y, 0, 0)
    primary = chart(W, Y)
    secondary = chart(48, 32, 3)
    src = add_picture(primary, 'HDR chart')
    fg = add_picture(secondary, 'Small chart')
    # Generator context has no source plane. Constant in this build accepts
    # premultiplied RGB; its RGBA values are already associated.
    rgba = np.array([.375, .125, .0625, .5], 'f')
    solid = np.broadcast_to(rgba, (32, 48, 4))
    n = effect(82, p_color=rgba[:3], p_color_a=.5, p_size_x=.5, p_size_y=.5,
               p_bottomleft_x=18, p_bottomleft_y=6)
    assert not any(s.is_linked for s in n.inputs)
    trial(n, 'constant', plane_at(solid, 18, 6), (48, 32, 18, 6))
    settings_on(n, p_bottomleft_x=-12, p_bottomleft_y=-6)
    trial(n, 'constant_negative', plane_at(solid, -12, -6), (48, 32, -12, -6))
    settings_on(n, p_size_x=99)
    trial(n, 'oversize', reject='OFX output bounds')
    settings_on(n, p_size_x=.5)
    trial(n, 'recover', plane_at(solid, -12, -6), (48, 32, -12, -6))
    plain = effect(83, p_color=(.125, .5, .75))
    expected = np.broadcast_to(np.array([.125, .5, .75, 1.], 'f'), (Y, W, 4))
    trial(plain, 'solid', expected, full)
    # For procedural effects check actual parameter response and restoration,
    # not an asserted independent reference for their algorithms.
    for ix, control, alt in ((10, 'p_boxsize_x', 8), (17, 'p_barintensity', .75),
                             (80, 'p_centervalue', .25), (212, 'p_seed', 723)):
        gen = effect(ix)
        before = trial(gen, f'gen_{ix}', domain=full)
        if ix == 17:
            assert np.all(before[:, :, 3] == 1)
        default = port(gen, variants[ix], control).default_value
        settings_on(gen, **{control: alt})
        after = trial(gen, f'gen_{ix}_edit', domain=full)
        assert float(abs(after-before).max()) > .01
        settings_on(gen, **{control: default})
        trial(gen, f'gen_{ix}_restore', before, full)
    # The real Host controls both packed RGB and RGBA admission for ColorBars.
    bars = effect(17, opaque_rgb=1)
    packed = trial(bars, 'bars_rgb', domain=full)
    settings_on(bars, opaque_rgb=0)
    # ColorBars v2 explicitly sets straight Alpha to zero in RGBA. The
    # host's associated result must be black, never opaque or uninitialized.
    trial(bars, 'bars_rgba', np.zeros_like(packed), full)
    settings_on(bars, opaque_rgb=1)
    trial(bars, 'bars_rgb_restore', packed, full)
    settings_on(bars, p_pal=1, p_barintensity=.75)
    colors = np.array([[1, 1, 1], [1, 1, 0], [0, 1, 1], [0, 1, 0], [1, 0, 1], [1, 0, 0], [0, 0, 1]], 'f')
    stripes = np.ones_like(packed)
    stripes[:, :, :3] = colors[np.arange(W)*7//W]*.75
    trial(bars, 'bars_pal', stripes, full)
    # Native Blender socket keyframes change the negotiated domain. A rewind
    # must return the exact earlier value without touching the previous file.
    animated = effect(83, p_color=(.125, .5, .75), p_size_y=.5)
    axis = port(animated, variants[83], 'p_size_x')
    for t, value in [(2, .5), (6, 1.)]:
        axis.default_value = value
        assert axis.keyframe_insert(data_path='default_value', frame=t)
    assert ui.locked(axis)
    for t, width, label in [(2, 48, 'start'), (4, 72, 'mid'), (6, 96, 'end'), (2, 48, 'rewind')]:
        trial(animated, 'size_key_'+label, plane_at(expected[:32, :width]), (width, 32, 0, 0), frame=t)
    # Crop returns the selected subimage. Reformat resets the pixel origin.
    crop = effect(93, src, p_size_x=.5, p_size_y=.5, p_bottomleft_x=18,
                  p_bottomleft_y=6, p_blackoutside=0)
    patch = primary[6:38, 18:66]
    trial(crop, 'crop', plane_at(patch, 18, 6), (48, 32, 18, 6))
    settings_on(crop, p_blackoutside=1)
    trial(crop, 'crop_transparent_border', plane_at(patch, 18, 6), (50, 34, 17, 5))
    settings_on(crop, p_blackoutside=0, p_size_x=45/W, p_size_y=31/Y)
    trial(crop, 'crop_odd', plane_at(patch[:31, :45], 18, 6), (45, 31, 18, 6))
    settings_on(crop, p_size_x=.5, p_size_y=.5, p_blackoutside=0, p_reformat=1)
    trial(crop, 'crop_origin_reset', plane_at(patch), (48, 32, 0, 0))
    settings_on(crop, p_reformat=0)
    downstream = effect(129, crop.outputs[0], p_clampblack=0)
    trial(downstream, 'crop_to_grade', plane_at(patch, 18, 6), (48, 32, 0, 0))
    # Impulse is nearest in source pixel centers. 2:1 picks odd indices.
    half = plane_at(primary[1::2, 1::2])
    box = effect(216, src, p_reformattype=1, p_boxsize_x=48, p_boxsize_y=32,
                 p_boxfixed=1, p_resize=5, p_filter=0)
    trial(box, 'resize_box', half, (48, 32, 0, 0))
    settings_on(box, p_reformattype=2, p_reformatscale_x=.5)
    trial(box, 'resize_scale', half, (48, 32, 0, 0))
    settings_on(box, p_reformatscale_x=0)
    trial(box, 'empty_scale', reject='COMPUTATION_FAILED')
    settings_on(box, p_reformatscale_x=1)
    trial(box, 'scale_restore', primary, full)
    trim = effect(3, src, p_addpixels_x=-12, p_addpixels_y=-10, p_boundary=0)
    trial(trim, 'trim', plane_at(primary[10:54, 12:84], 12, 10), (72, 44, 12, 10))
    padded = effect(3, fg, p_addpixels_x=12, p_addpixels_y=10, p_boundary=1)
    trial(padded, 'extend_nearest', plane_at(np.pad(secondary, ((10, 10), (12, 12), (0, 0)), mode='edge'), 12, 6),
          (72, 52, -12, -10))
    settings_on(padded, p_boundary=0)
    trial(padded, 'extend_transparent', plane_at(secondary, 24, 16), (72, 52, -12, -10))
    # Independent 48x32 Alpha mask centered inside a 96x64 signed HDR image.
    mask = secondary[:, :, 3]
    matte = add_picture(np.stack([mask]*4, axis=-1), 'Small mask', True)
    m = plane_at(np.stack([mask]*4, axis=-1), 24, 16)
    grade = effect(129, src, matte, p_multiply=(.5, 0, 1), p_clampblack=0)
    trial(grade, 'grade_small_mask', primary*(1-m*np.array([.5, 1., 0, 0])), full)
    slide = effect(247, fg, p_translate_x=36, p_translate_y=-20, p_black_outside=0, p_filter=0)
    trial(slide, 'translate', plane_at(secondary, 60, -4), (48, 32, 36, -20))
    center = plane_at(secondary, 24, 16)
    merge = effect(156, src, fg)
    trial(merge, 'over_center', center+primary*(1-center[:, :, 3:]), full)
    plus = effect(157, src, fg)
    trial(plus, 'plus_center', primary+center, full)
    tree.links.new(slide.outputs[0], merge.inputs[1])
    moved = plane_at(secondary, 60, -4)
    over = moved+primary*(1-moved[:, :, 3:])
    # The final render canvas crops union and A, the child trace retains
    # the true domains. Intersection clips to the overlap.
    for bbox, rect in enumerate([(108, 68, 0, -4), (36, 28, 60, 0), (48, 32, 60, -4), full]):
        settings_on(merge, p_bbox=bbox)
        expected = plane_at(over[:28, 60:], 60, 0) if bbox in (1, 2) else over
        trial(merge, f'over_bbox_{bbox}', expected, rect)
    odd = add_picture(chart(47, 32, 3), 'Half-pixel offset')
    tree.links.new(odd, merge.inputs[1])
    trial(merge, 'half_pixel', reject='EXPECTED_INTEGER_PIXEL_ORIGIN')
    tree.links.new(fg, merge.inputs[1])
    trial(merge, 'integer_recover', center+primary*(1-center[:, :, 3:]), full)
    # Explicit views, no synthetic second image and no host impersonation.
    left = chart(48, 32, 1)
    side = effect(232, add_picture(left, 'Left'), fg)
    trial(side, 'side_by_side', plane_at(np.concatenate([left, secondary], axis=1), 24, 16), (96, 32, 0, 0))


def write_sequence(prefix, seed):
    # Use real, high precision local files. A different image at every source
    # time prevents a constant or a held last frame from passing.
    frames = [chart(W, Y, seed+k) for k in range(23)]
    for k in range(1, 23):
        f = wd/f'{prefix}_{k:04d}.exr'
        pic = bpy.data.images.new(f.name, W, Y, alpha=True, float_buffer=True)
        pic.alpha_mode = 'PREMUL'
        pic.pixels.foreach_set(frames[k].ravel())
        pic.update()
        pic.file_format = 'OPEN_EXR'
        pic.filepath_raw = str(f)
        pic.save_render(str(f), scene=scene)
        bpy.data.images.remove(pic)
        delta = float(abs(read_pixels(f)-frames[k]).max())
        assert delta < 2.e-7, delta
    movie = bpy.data.images.load(str(wd/f'{prefix}_0001.exr'), check_existing=False)
    movie.alpha_mode = 'PREMUL'
    movie.source = 'SEQUENCE'

    def seq(offset):
        src = tree.nodes.new('CompositorNodeImage')
        src.image = movie
        src.frame_start = 1
        src.frame_duration = 22
        src.frame_offset = offset
        src.use_auto_refresh = True
        return src

    return frames, seq


def sequence_case():
    """One live input link per temporal effect. No offset reader nodes for individual samples."""
    global tree, scene, render, dest
    assert 'sequence_samples_v1' in api.FEATURES
    frames, seq = write_sequence('stamp', 0)
    other, seq_b = write_sequence('second', 30)
    reader = seq(0)
    grade = effect(129, reader.outputs[0], p_clampblack=0)
    exposure = tree.nodes.new('CompositorNodeExposure')
    tree.links.new(grade.outputs[0], exposure.inputs[0])
    exposure.inputs['Exposure'].default_value = 1
    blend = effect(119, exposure.outputs[0])
    assert sum(s.is_linked for s in blend.inputs) == 1
    assert len([n for n in tree.nodes if n.bl_idname == 'CompositorNodeImage']) == 1
    full = (W, Y, 0, 0)

    def reference(f, scale=(2., 2., 2., 1.)):
        data = np.mean([frames[f+dt] for dt in (-5, -3, -1)], axis=0, dtype='d')
        return data * np.array(scale)

    # T-2 does not belong to the 3.1 plan. A dense implementation will fail
    # this first render because the corresponding frame is deliberately absent.
    gap = wd/'stamp_0009.exr'
    saved = gap.rename(gap.with_suffix('.missing'))
    try:
        first = trial(blend, 'sparse', reference(11), full, frame=11)
        assert report['runs'][-1]['requests'] == 5  # Grade at T, T-1, T-3, T-5 and one blend.
    finally:
        saved.rename(gap)
    for i, f in enumerate((16, 8, 11, 13, 7, 11)):
        image = trial(blend, f'seek_{i}', reference(f), full, frame=f)
        if f == 11:
            assert np.array_equal(first, image)
    exposure.inputs['Exposure'].default_value = 0
    trial(blend, 'change_native', reference(11, (1., 1., 1., 1.)), full)
    settings_on(grade, p_multiply=(.5, 1., 1.5))
    trial(blend, 'change_external', reference(11, (.5, 1., 1.5, 1.)), full)
    exposure.inputs['Exposure'].default_value = 1
    settings_on(grade, p_multiply=(1., 1., 1.))
    trial(blend, 'restore_chain', first, full)
    reader.frame_offset = 1
    trial(blend, 'reader_offset', reference(12), full)
    reader.frame_offset = 0
    trial(blend, 'reader_restore', first, full)
    # Parameters that would invalidate the fixed plan are not editable.
    assert not {'p_frameinterval', 'p_framerange_x', 'p_framerange_y', 'local_time'} & {
        s.identifier for s in blend.inputs}
    old = effect(120, reader.outputs[0])
    trial(old, 'sparse_legacy', np.mean([frames[i] for i in (7, 9, 11)], axis=0, dtype='d'), full)

    past = effect(243, reader.outputs[0])
    future = effect(244, reader.outputs[0])
    assert len(past.inputs) == len(future.inputs) == 1
    trial(past, 'past', frames[9], full)
    trial(future, 'future', frames[14], full)
    trial(past, 'before_start', frame=2, reject='SEQUENCE_OUT_OF_RANGE')
    trial(future, 'after_end', frame=20, reject='SEQUENCE_OUT_OF_RANGE')
    static = effect(243, add_picture(frames[11], 'Still'))
    trial(static, 'still', frame=11, reject='SEQUENCE_REQUIRED')

    # Use a fresh sequence so that the missing file was never pixel-cached.
    second = seq_b(0)
    tree.links.new(second.outputs[0], future.inputs[0])
    missing = wd/'second_0014.exr'
    saved = missing.rename(missing.with_suffix('.missing'))
    try:
        trial(future, 'missing', reject='SEQUENCE_MISSING_FRAME')
    finally:
        saved.rename(missing)
    second.image.reload()
    trial(future, 'restored_file', other[14], full)
    saved = missing.rename(missing.with_suffix('.missing'))
    try:
        trial(future, 'cached_missing', reject='SEQUENCE_MISSING_FRAME')
    finally:
        saved.rename(missing)
    trial(future, 'cached_recover', other[14], full)
    nested = effect(243, future.outputs[0])
    trial(nested, 'nested', reject='SEQUENCE_NESTED_REQUEST')
    exposure.inputs['Exposure'].keyframe_insert(data_path='default_value', frame=11)
    trial(blend, 'animated_upstream', reject='SEQUENCE_ANIMATED_DEPENDENCY')
    tree.animation_data_clear()
    trial(blend, 'static_recover', first, full)
    both = effect(157, reader.outputs[0], second.outputs[0])
    tree.links.new(both.outputs[0], past.inputs[0])
    trial(past, 'two_sequences', frames[9]+other[9], full)
    second.frame_offset = 3
    trial(past, 'two_sequences_offset', frames[9]+other[12], full)
    # An actual sequence sample smaller than the current image. The host
    # keeps the native centered domain until the final compositor output.
    small = chart(W//2, Y//2, 27)
    pic = add_picture(small, 'Small sample').node.image
    pic.save_render(str(wd/'second_0017.exr'), scene=scene)
    second.image.reload()
    trial(future, 'smaller_sample', plane_at(small, 24, 16), (48, 32, 24, 16))

    # Deliver the live single-link graph next to its 22 relative EXR files.
    tree.links.new(blend.outputs[0], dest.inputs[0])
    chain = [reader, grade, exposure, blend, dest]
    for n in list(tree.nodes):
        if n not in chain:
            tree.nodes.remove(n)
    for i, n in enumerate(chain):
        n.location = ((i-2)*285, 120)
        if n.get('qx_effect'):
            ui.compact(n, ui.FX[n['qx_effect']])
    tree.nodes.active = blend
    scene.frame_start, scene.frame_end = 6, 22
    scene.frame_set(11)
    render.filepath = '//Output/Sequence-####'
    file = wd/'OFX Sequence.blend'
    assert not file.exists()
    reader.image.filepath = '//stamp_0001.exr'
    assert bpy.ops.wm.save_as_mainfile(filepath=str(file), compress=True, relative_remap=False) == {'FINISHED'}
    assert bpy.ops.wm.open_mainfile(filepath=str(file), load_ui=False, use_scripts=False) == {'FINISHED'}
    scene = bpy.context.scene
    render = scene.render
    tree = scene.compositor_effects[0].node_group
    dest = next(n for n in tree.nodes if n.type == 'GROUP_OUTPUT')
    blend = dest.inputs[0].links[0].from_node
    assert blend['qx_package'] == key and blend['qx_effect'] == variants[119]['id']
    assert len(tree.nodes) == 5 and sum(s.is_linked for s in blend.inputs) == 1
    trial(blend, 'reopen', first, full, frame=11)
    trial(blend, 'reopen_start', reference(6), full, frame=6)


def subframe_case():
    assert 'sequence_samples_v1' in api.FEATURES
    frames, seq = write_sequence('fractional', 0)
    reader = seq(0)
    blur = effect(240, reader.outputs[0])
    trial(blur, 'fractional', frame=11, reject='SEQUENCE_SUBFRAME_UNAVAILABLE')
    assert report['runs'][-1]['requests'] == 0
    trial(reader, 'after_fractional', frames[11])


def temporal_case():
    frames, seq = write_sequence('stamp', 0)

    def setup(index, offsets):
        n = effect(index)
        readers = {}
        for j, v in enumerate(variants[index]['images']):
            if v['clip'] == 'Source' and v['dt'] in offsets:
                src = seq(int(v['dt']))
                tree.links.new(src.outputs[0], n.inputs[j])
                readers[v['dt']] = src
        return n, readers

    def mean(indices):
        return np.mean([frames[t] for t in indices], axis=0, dtype='d')

    def same(a, b):
        assert np.array_equal(a, b), float(abs(a-b).max())
    # Measured in the released Misc binary. 3.1 anchors at the first frame,
    # 2.1 at the last. The local current image supplies the project domain.
    plans = {119: [[-5, -3, -1], [-5, -2]], 120: [[-4, -2, 0], [-3, 0]]}
    report['plans'] = []
    for index in (119, 120):
        for step, used in enumerate([list(range(-5, 1)), *plans[index]], start=1):
            plan = sorted(set(used) | {0})
            node, readers = setup(index, plan)
            assert sorted(readers) == plan
            settings_on(node, p_frameinterval=step)
            label = f'blend_{index}_{step}_'

            def expected(f):
                return mean([f+t for t in used])
            base = trial(node, label+'base', expected(11), frame=11)
            trial(node, label+'jump', expected(16), frame=16)
            same(base, trial(node, label+'back', expected(11), frame=11))
            first = min(used)
            readers[first].frame_offset = 4
            edited = trial(node, label+'edit', mean([11+(4 if t == first else t) for t in used]))
            assert float(abs(edited-base).max()) > .01
            readers[first].frame_offset = first
            same(base, trial(node, label+'restore', expected(11)))
            if step > 1:
                settings_on(node, p_frameinterval=1)
                trial(node, label+'reject', reject='OFX missing real input')
                settings_on(node, p_frameinterval=step)
                same(base, trial(node, label+'recover', expected(11)))
            report['plans'].append(dict(index=index, step=step, used=used, connected=plan))
    # The UI helper keeps the explicitly connected reader and creates only
    # the remaining integer inputs. Moving the source reader is respected.
    node, readers = setup(119, [0, -3])
    readers[0].frame_offset = 1
    assert ui.sequence_frames(tree, node, variants[119]) == 4
    assert node.inputs[3].links[0].from_node == readers[-3]
    trial(node, 'auto_neighbors', mean([12, 11, 10, 8, 8, 7]), frame=11)
    # A node on an unused but connected clip is still a native dependency.
    # The OFX worker cannot bypass Blender scheduling.
    unused = effect(129, seq(2).outputs[0])
    tree.links.new(unused.outputs[0], node.inputs[2])
    settings_on(node, p_frameinterval=2)
    trial(node, 'unused_linked_neighbor', mean([7, 8, 11]), frame=11)
    report['unused_linked_requests'] = report['runs'][-1]['requests']
    assert report['unused_linked_requests'] == 2
    tree.links.remove(node.inputs[2].links[0])
    trial(node, 'unused_disconnected_neighbor', mean([7, 8, 11]), frame=11)
    assert report['runs'][-1]['requests'] == 1
    for index in (243, 244):
        node, readers = setup(index, [0, -2, 3])
        label = f'offset_{index}_'
        settings_on(node, p_timeoffset=2)
        base = trial(node, label+'past', frames[7], frame=9)
        settings_on(node, p_timeoffset=-3)
        trial(node, label+'future', frames[12])
        settings_on(node, p_timeoffset=2)
        same(base, trial(node, label+'past_again', frames[7]))
        readers[-2].frame_offset = -1
        trial(node, label+'edit', frames[8])
        readers[-2].frame_offset = -2
        same(base, trial(node, label+'restore', frames[7]))
        settings_on(node, p_timeoffset=1)
        trial(node, label+'missing', reject='Source T-1 ')
        settings_on(node, p_timeoffset=2)
        same(base, trial(node, label+'recover', frames[7]))
        if index == 243:
            settings_on(node, p_roundingmode=1, p_timeoffset=.5)
            trial(node, label+'half_missing', reject='Source T-0.5 ')
            settings_on(node, p_roundingmode=0, p_timeoffset=2)
            same(base, trial(node, label+'after_half', frames[7]))
            # Each temporal sample may have its own domain. The small
            # sample retains its real position relative to the current frame.
            small = chart(48, 32, 5)
            target = next(j for j, v in enumerate(variants[index]['images']) if v['dt'] == -2)
            tree.links.new(add_picture(small, 'Small past'), node.inputs[target])
            trial(node, label+'small_past', plane_at(small, 24, 16), (48, 32, 24, 16))
            # Native switch defers a disconnected branch. The worker does
            # not invoke Blender or schedule upstream evaluation itself.
            grade = effect(129, seq(3).outputs[0])
            switch = tree.nodes.new('GeometryNodeSwitch')
            assert switch.input_type == 'RGBA'
            tree.links.new(readers[-2].outputs[0], switch.inputs[1])
            tree.links.new(grade.outputs[0], switch.inputs[2])
            tree.links.new(switch.outputs[0], node.inputs[target])
            for k, on in enumerate([False, True, False]):
                switch.inputs[0].default_value = on
                trial(node, label+'switch_'+str(k), np.maximum(frames[12], 0) if on else frames[7])
            report['switch_requests'] = [r['requests']for r in report['runs'][-3:]]
            assert report['switch_requests'] == [1, 2, 1]
            switch.inputs[0].default_value = True
            settings_on(grade, p_clampblack=0)
            trial(node, label+'grade_edit', frames[12])
            settings_on(grade, p_clampblack=1)
            trial(node, label+'grade_restore', np.maximum(frames[12], 0))
    for index in (240, 241):
        # Nine non-integer OFX requests plus T. These are explicitly connected
        # sample buffers, not an automatic query of Blender scene subframes.
        node = effect(index)
        times = [im['dt'] for im in variants[index]['images']]
        assert len(times) == 10 and np.allclose(times, np.arange(10)*.05)
        for j in range(10):
            tree.links.new(seq(j).outputs[0], node.inputs[j])
        label = f'blur_{index}_'
        base = trial(node, label+'ten', mean(range(7, 17)), frame=7)
        trial(node, label+'jump', mean(range(11, 21)), frame=11)
        same(base, trial(node, label+'back', mean(range(7, 17)), frame=7))
        reader = node.inputs[5].links[0].from_node
        reader.frame_offset = 12
        trial(node, label+'edit', mean([7, 8, 9, 10, 11, 19, 13, 14, 15, 16]))
        reader.frame_offset = 5
        same(base, trial(node, label+'restore', mean(range(7, 17))))
        tree.links.remove(node.inputs[5].links[0])
        trial(node, label+'missing', reject='Source T+0.25 ')
        tree.links.new(reader.outputs[0], node.inputs[5])
        same(base, trial(node, label+'recover', mean(range(7, 17))))


def typed_case():
    global scene, render, tree, dest
    # Exercise every declared item via Blender's RNA API. Native menu
    # identifiers are names and are not themselves animatable in 5.3.
    tree.animation_data_clear()
    tree.nodes.clear()
    counts = {}
    menu_options = 0
    for spec in variants.values():
        node = effect(spec['index'])
        for j, c in enumerate(spec['controls']):
            s = ui.ctl_socket(node, spec, j)
            expected = {'Integer': 'NodeSocketInt', 'Integer2D': 'NodeSocketInt',
                        'Boolean': 'NodeSocketBool', 'Choice': 'NodeSocketMenu',
                        'RGB': 'NodeSocketVector'}.get(c['kind'], 'NodeSocketFloat')
            assert s.bl_idname.startswith(expected), (spec['index'], c['id'], s.bl_idname)
            counts[expected] = counts.get(expected, 0)+1
            assert np.allclose(ui.control_value(s, c), c['d'])
            if expected == 'NodeSocketMenu':
                for index, option in enumerate(c['options']):
                    ui.set_control(s, c, index)
                    assert s.default_value == option and ui.control_value(s, c) == index
                    menu_options += 1
        assert ui.reset(node, spec, 'RESET') == len(spec['controls'])
        for j, c in enumerate(spec['controls']):
            assert np.allclose(ui.control_value(ui.ctl_socket(node, spec, j), c), c['d'])
        ui.visible_groups(node, spec, '', True)
        tree.nodes.remove(node)
    assert counts == dict(NodeSocketFloat=85, NodeSocketVector=15,
                          NodeSocketBool=86, NodeSocketInt=24, NodeSocketMenu=22)
    assert menu_options == 169
    report.update(typed_counts=counts, menu_items=menu_options)
    save()
    dest = tree.nodes.new('NodeGroupOutput')

    def read(k):
        im = bpy.data.images.load(str(wd/('stamp_%04d.exr' % k)), check_existing=False)
        im.alpha_mode = 'PREMUL'
        src = tree.nodes.new('CompositorNodeImage')
        src.image = im
        return src.outputs[0]
    a = read(5)
    b = read(8)
    first = chart(W, Y, 5)
    second = chart(W, Y, 8)
    over = second+first*(1-second[:, :, 3:])
    plus = second+first
    full = (W, Y, 0, 0)
    merge = effect(156, a, b, p_operation=31)
    spec = ui.FX[variants[156]['id']]
    # A/B copies preserve source links and the selected operation in both
    # directions across the float-based fit and typed canvas controls.
    old, = [p for p in ui.peer_modes(spec) if not p.get('canvas')]
    ui.copy_peer(tree, merge, spec, old, False)
    peer = tree.nodes.active
    assert port(peer, old, 'p_operation').default_value == 31
    assert [peer.inputs[i].links[0].from_socket for i in (0, 1)] == [a, b]
    ui.copy_peer(tree, peer, old, spec, False)
    copy = tree.nodes.active
    assert port(copy, spec, 'p_operation').default_value == 'plus'
    trial(copy, 'typed_peer', plus, full)
    tree.nodes.remove(peer)
    tree.nodes.remove(copy)
    tree.links.new(merge.outputs[0], dest.inputs[0])
    menu = tree.nodes.new('FunctionNodeInputMenu')
    tree.links.new(menu.outputs[0], port(merge, spec, 'p_operation'))
    bpy.context.view_layer.update()
    for name, target in [('over', over), ('plus', plus)]:
        menu.value = name
        trial(merge, 'menu_link_'+name, target, full)
    # Native integer and boolean links, with a shape change and a flip.
    resize = effect(216, a, p_reformattype=1, p_boxsize_y=Y, p_boxfixed=True, p_resize=5, p_filter=0)
    spec = variants[216]
    size = port(resize, spec, 'p_boxsize_x')
    flip = port(resize, spec, 'p_flip')
    int_node = tree.nodes.new('FunctionNodeInputInt')
    bool_node = tree.nodes.new('FunctionNodeInputBool')
    int_link = tree.links.new(int_node.outputs[0], size)
    bool_link = tree.links.new(bool_node.outputs[0], flip)
    int_node.integer = 48
    bool_node.boolean = True
    trial(resize, 'int_bool_link', plane_at(first[::-1, 1::2]), (48, Y, 0, 0))
    int_node.integer = 96
    bool_node.boolean = False
    trial(resize, 'int_bool_link_edit', first, full)
    tree.links.remove(int_link)
    tree.links.remove(bool_link)
    tree.nodes.remove(int_node)
    tree.nodes.remove(bool_node)
    for f, value in [(1, 48), (7, 96)]:
        size.default_value = value
        flip.default_value = f == 1
        for s in (size, flip):
            assert s.keyframe_insert(data_path='default_value', frame=f)
            assert ui.locked(s)

    def check(node, label):
        small = plane_at(first[::-1, 1::2])
        base = trial(node, label+'_small', small, (48, Y, 0, 0), frame=1)
        trial(node, label+'_full', first, full, frame=7)
        rewind = trial(node, label+'_rewind', small, (48, Y, 0, 0), frame=1)
        assert np.array_equal(base, rewind)
    check(resize, 'key')
    file = wd/'typed.blend'
    assert not file.exists()
    assert bpy.ops.wm.save_as_mainfile(filepath=str(file), compress=True) == {'FINISHED'}
    assert bpy.ops.wm.open_mainfile(filepath=str(file), load_ui=False, use_scripts=False) == {'FINISHED'}
    scene = bpy.context.scene
    render = scene.render
    assert render.compositor_device == device
    tree = scene.compositor_effects[0].node_group
    dest = next(n for n in tree.nodes if n.type == 'GROUP_OUTPUT')
    node = dest.inputs[0].links[0].from_node
    assert node['qx_effect'] == spec['id']
    assert port(node, spec, 'p_resize').default_value == 'Distort'
    assert port(node, spec, 'p_reformattype').default_value == 'To Box'
    check(node, 'key_reopen')
    merge = next(n for n in tree.nodes if n.get('qx_effect') == variants[156]['id'])
    assert port(merge, variants[156], 'p_operation').links[0].from_node.value == 'plus'
    trial(merge, 'menu_link_reopen', plus, full)
    # A native Menu is not keyable in this version. Drive the existing
    # Switch instead, leaving Blender to evaluate the actual selected ID.
    switch = tree.nodes.new('GeometryNodeSwitch')
    switch.input_type = 'MENU'
    tree.links.new(switch.outputs[0], port(merge, variants[156], 'p_operation'))
    bpy.context.view_layer.update()
    switch.inputs[1].default_value = 'over'
    switch.inputs[2].default_value = 'plus'
    for t, active in [(1, False), (7, True)]:
        switch.inputs[0].default_value = active
        assert switch.inputs[0].keyframe_insert(data_path='default_value', frame=t)
    trial(merge, 'switch_menu_over', over, full, frame=1)
    trial(merge, 'switch_menu_plus', plus, full, frame=7)
    trial(merge, 'switch_menu_rewind', over, full, frame=1)


def renewal_case():
    node = effect(83, p_color=(.125, .5, .75))
    for step in range(66):
        scale = .5 if step % 2 else 1.
        settings_on(node, p_size_x=scale, p_size_y=scale)
        w, h = int(W*scale), int(Y*scale)
        expected = plane_at(np.broadcast_to(np.array([.125, .5, .75, 1.], 'f'), (h, w, 4)))
        trial(node, f'reuse_{step:02}', expected, (w, h, 0, 0), frame=step+1)
    ids = [r['pid'] for r in report['runs']]
    report['child_lifetime_segments'] = [(pid, ids.count(pid)) for pid in dict.fromkeys(ids)]
    assert ids == [ids[0]]*64+[ids[-1]]*2 and ids[-1] != ids[0]


def large_case():
    bg = effect(83, p_color=(.125, .25, .375))
    crop = effect(93, bg.outputs[0], p_size_x=.5, p_size_y=.5,
                  p_bottomleft_x=W/4, p_bottomleft_y=Y/4, p_blackoutside=1)
    grade = effect(129, crop.outputs[0], p_multiply=(.5, 1, 1.5), p_clampblack=0)
    merge = effect(156, bg.outputs[0], grade.outputs[0], p_bbox=3)
    for node, tag, requests in [(bg, 'solid', 1), (merge, 'pipeline', 4)]:
        tree.links.new(node.outputs[0], dest.inputs[0])
        for i in range(3):
            color = np.array([.125+i*.125, .25, .375, 1], 'f')
            settings_on(bg, p_color=color[:3])
            tree.update_tag()
            scene.frame_set(i+1)
            target = wd/f'{tag}_{i}.exr'
            assert not target.exists()
            render.filepath = str(target)
            before = api.status(key)
            start = time.perf_counter()
            assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
            elapsed = time.perf_counter()-start
            status = api.status(key)
            assert status['requests']-before['requests'] == requests
            data = read_pixels(target)
            assert data.shape == (Y, W, 4) and np.isfinite(data).all()
            # Compare in blocks so that a second full UHD reference is unnecessary.
            peak = 0
            for row in range(0, Y, 32):
                block = data[row:row+32]
                expected = np.empty_like(block)
                expected[:] = color
                if tag == 'pipeline':
                    y0, y1 = max(0, Y//4-row), min(len(block), 3*Y//4-row)
                    if y0 < y1:
                        expected[y0:y1, W//4:3*W//4] *= np.array([.5, 1, 1.5, 1], 'f')
                peak = max(peak, float(abs(expected-block).max()))
                del block
            record = dict(case=f'{tag}_{i}', seconds=elapsed, requests=requests, peak=peak, ok=peak <= 1.e-6,
                          exchange_ms=(status['exchange_ns']-before['exchange_ns'])/1.e6,
                          pixel_sha=hashlib.sha256(memoryview(data).cast('B')).hexdigest(), status=status)
            report['runs'].append(record)
            save()
            assert record['ok']
            del data


if suite == 'viewer':
    assert not bpy.app.background
    viewer_case()
elif suite == 'sequence':
    sequence_case()
    done()
elif suite == 'subframe':
    subframe_case()
    done()
elif suite == 'canvas':
    spatial_case()
    temporal_case()
    typed_case()
    done()
elif suite == 'renew':
    renewal_case()
    done()
else:
    assert suite in ('1080p', 'uhd')
    large_case()
    done()
