# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the stroke controls in a disposable foreground Blender process using native events."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import traceback

root = Path(__file__).resolve().parent
if '--' not in sys.argv:
    blender = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="qx_stroke_ui_") as tmp:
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
        if b"EV PASS stroke ui" not in result.stdout or b"Traceback" in result.stdout:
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
        bpy.ops.ed.undo_push(message='Test')
        bpy.ops.node.view_all()

    def shot(name):
        if os.getenv('QX_STROKE_SHOTS'):
            bpy.ops.screen.screenshot(filepath=str(root/(name+'.png')))
        report('panel', panel.x, panel.y, panel.width, panel.height)
    yield .45
    shot('before')
    with ctx.temp_override(area=a, region=reg):
        assert bpy.ops.node.mg_stroke() == {'FINISHED'}
        assert t.nodes.active.get('qx_effect') == 'stroke_style'
        assert t.nodes.active.curve == n.curve
        assert t.nodes.active.inputs[0].is_linked
        assert t.nodes.active.inputs[7].default_value == 1
        bpy.ops.node.view_all()
    yield .65
    shot('advanced')
    with ctx.temp_override(area=a, region=reg):
        assert bpy.ops.node.mg_stroke_style(kind='CAP',index=2) == {'FINISHED'}
        assert bpy.ops.node.mg_stroke_style(kind='JOIN',index=0) == {'FINISHED'}
        assert t.nodes.active.inputs[7].default_value == 2
        assert t.nodes.active.inputs[8].default_value == 0
        assert bpy.ops.node.mg_stroke_style(kind='LINE',index=3) == {'FINISHED'}
        assert all(v.default_value > 0 for v in t.nodes.active.inputs[10:16])
    yield .45
    shot('preset')
    report('PASS stroke branch, N panel and selectors')
    with ctx.temp_override(area=a, region=reg):
        link = t.links.new(n.outputs[1], t.nodes.active.inputs[12])
        assert bpy.ops.node.mg_stroke_style(kind='LINE',index=0) == {'CANCELLED'}
        assert t.nodes.active.inputs[12].is_linked
        assert all(v.default_value > 0 for v in t.nodes.active.inputs[10:16])
    yield .4
    shot('linked')
    with ctx.temp_override(area=a, region=reg):
        t.links.remove(link)
        assert bpy.ops.node.mg_stroke_style(kind='LINE',index=0) == {'FINISHED'}
        assert all(v.default_value == 0 for v in t.nodes.active.inputs[10:16])
        t.nodes.active.curve = None
        a.tag_redraw()
    yield .3
    with ctx.temp_override(area=a, region=reg, node=t.nodes.active):
        assert bpy.ops.node.new_bezier_path() == {'FINISHED'}
        assert t.nodes.active.curve and t.nodes.active.curve != n.curve
    yield .35
    report('PASS stroke linked preset protection and new curve')
    assert bpy.ops.preferences.addon_disable(module='bl_ext.user_default.qx_motion_shapes') == {'FINISHED'}
    yield .25
    assert not pen._maps and not pen._draw and not pen._canvases
    report('PASS stroke ui')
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
