# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise Viewer selection and pixel output in a disposable foreground Blender process using native events."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import traceback

root = Path(__file__).resolve().parent
if '--' not in sys.argv:
    blender = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="qx_preview_") as tmp:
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
        if b"EV PASS preview" not in result.stdout or b"Traceback" in result.stdout:
            sys.exit(1)
    sys.exit(0)

import bpy
from mathutils import Vector

assert "--factory-startup" in sys.argv and "--enable-event-simulate" in sys.argv
assert not bpy.data.filepath and not bpy.app.background
bpy.context.preferences.view.show_splash = False


def steps():
    yield 0.35
    wd = Path.cwd()
    api = bpy.qcycles_nodes
    ctx = bpy.context
    repo = next((r for r in ctx.preferences.extensions.repos if r.module == 'user_default'))
    assert Path(repo.directory).resolve().is_relative_to(wd)
    ctx.preferences.extensions.use_node_extensions = True
    pkg = root / 'win64' / 'qx_motion_shapes.zip'
    assert bpy.ops.extensions.package_install_files(filepath=str(pkg), repo=repo.module, enable_on_install=True) == {'FINISHED'}
    ui = sys.modules['bl_ext.user_default.qx_motion_shapes']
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


    original = ui.create(t, sc, 'rectangle', (-470, 160), w=60, h=44)
    original.inputs[1].default_value = (1, 0, 0, 1)
    n = ui.create(t, sc, 'ellipse', (-80, 160), w=44, h=30, preview=False)
    n.inputs[1].default_value = (0, 1, 0, 1)
    n.inputs[3].default_value = 6
    t.links.new(n.outputs[0], dest.inputs[0])
    original.select = True
    ctx.preferences.view.language = 'zh_HANS'
    ctx.preferences.view.use_translate_interface = True
    win = ctx.window
    a = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
    a.ui_type = 'CompositorNodeTree'
    s = a.spaces.active
    s.pin = True
    s.node_tree = t
    s.show_region_ui = True
    s.show_region_toolbar = False
    s.show_region_asset_shelf = False
    s.show_backdrop = True
    s.backdrop_zoom = 4
    yield 0.55
    panel = next(r for r in a.regions if r.type == 'UI')
    panel.active_panel_category = 'Motion Graphics'
    reg = next(r for r in a.regions if r.type == 'WINDOW')

    def report(*args):
        print('EV', *args, flush=True)

    def shot(name):
        if os.getenv('QX_PREVIEW_SHOTS'):
            bpy.ops.screen.screenshot(filepath=str(root/(name+'.png')))

    def tree():
        return bpy.data.node_groups['Motion']

    def state():
        nodes = tree().nodes
        return (nodes.active.name, sorted(n.name for n in nodes if n.select))

    def connections():
        return {(l.from_node.name, l.from_socket.identifier, l.to_node.name, l.to_socket.identifier)
                for l in tree().links}

    def viewers():
        return [n for n in tree().nodes if n.bl_idname == 'CompositorNodeViewer']

    def pixel(expected):
        for _ in range(60):
            pic = next((v for v in bpy.data.images if v.type == 'COMPOSITING'), None)
            if pic and tuple(pic.size) == (128, 96):
                i = (128 * 48 + 64)*4
                value = tuple(pic.pixels[i:i + 3])
                if all(abs(a-b)<.005 for a,b in zip(value,expected)):
                    report('viewer RGB', value)
                    return
            yield .08
        raise RuntimeError(('Viewer not updated', expected, value if pic and tuple(pic.size)==(128,96) else pic))

    def execute(index=0):
        with ctx.temp_override(area=a, region=reg):
            assert bpy.ops.node.mg_preview(output=index) == {'FINISHED'}

    def key(typ, **mods):
        for value in ('PRESS', 'RELEASE'):
            win.event_simulate(type=typ, value=value, x=reg.x+120, y=reg.y+100, **mods)
            yield .12
        yield .4

    with ctx.temp_override(area=a, region=reg):
        bpy.ops.ed.undo_push(message='Base')
        bpy.ops.node.view_all()
    yield .5
    before, initially = state(), connections()
    assert len(viewers()) == 1
    report(before, initially)
    yield from pixel((1,0,0))
    shot('preview_base')
    # A visible Viewer is sufficient even if the compositor backdrop is off.
    image_area = next(area for area in ctx.screen.areas if area.type == 'PROPERTIES')
    image_area.type = 'IMAGE_EDITOR'
    image = next(im for im in bpy.data.images if im.type == 'COMPOSITING')
    image_area.spaces.active.image = image
    s.show_backdrop = False
    yield .4
    execute()
    assert not s.show_backdrop and image_area.spaces.active.image == image
    assert len(viewers()) == 2 and initially.issubset(connections()) and state() == before
    first = connections()
    yield from pixel((0,1,0))
    yield .2
    assert not s.show_backdrop
    report('PASS separate Viewer updates with backdrop disabled')
    shot('preview_color')
    execute()
    assert len(viewers()) == 2 and connections() == first and state() == before
    yield .25
    report('PASS preview branch, selected nodes and exact Viewer reuse')
    execute(2)
    assert len(viewers()) == 3 and first.issubset(connections()) and state() == before
    second = connections()
    yield from pixel((0,0,0))
    yield .2
    shot('preview_mask')
    execute()
    assert connections() == second and state() == before
    yield from pixel((0,1,0))
    report('PASS preview per-output switch and original links')
    with ctx.temp_override(area=a,region=reg):
        bpy.ops.ed.undo_push(message='Before mask')
    execute(1)
    yield .4
    assert len(viewers()) == 4
    yield from pixel((1,1,1))
    with ctx.temp_override(area=a,region=reg):
        bpy.ops.ed.undo_push(message='After mask')
    yield from key('Z',ctrl=True)
    assert connections() == second and state() == before
    yield from key('Z',ctrl=True,shift=True)
    assert len(viewers()) == 4 and state() == before
    report('PASS preview undo redo')
    with ctx.temp_override(area=a,region=reg):
        h = tree()
        active = h.nodes.active
        unrelated = h.nodes.new('CompositorNodeBlankImage')
        unrelated.select = True
        h.nodes.active = unrelated
        assert not bpy.ops.node.mg_preview.poll()
        assert ui.preview.source(h) is None
        h.nodes.active = active
        active.select = True
        assert bpy.ops.node.mg_preview.poll()
        effect = ctx.scene.compositor_effects.active
        effect.enable_for_preview = False
        assert not bpy.ops.node.mg_preview.poll()
        assert not effect.enable_for_preview
        effect.enable_for_preview = True
        assert bpy.ops.node.mg_preview.poll()
        if hasattr(ctx.scene.render, 'use_auto_compositing'):
            ctx.scene.render.use_auto_compositing = False
            execute()
            assert not ctx.scene.render.use_auto_compositing
        title = ui.motion.title(h, ctx.scene, 'AB', 3, (0, 0))
        assert ui.preview.source(h) == title
        title.hide = True
        execute()
        assert h.nodes.active == title
        now = connections()
        execute()
        assert connections() == now
    report('PASS unrelated node rejected, manual mode preserved, native title reuse')
    ctx.preferences.extensions.use_node_extensions = False
    yield .3
    assert not ui.preview.source(tree())
    try:
        ui.preview.preview(tree())
    except ValueError:
        pass
    else:
        raise AssertionError('preview must respect the package trust switch')
    report('PASS preview')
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
