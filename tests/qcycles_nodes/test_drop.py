# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the native Blender ZIP dialog with system Python and an optional Blender path."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from types import SimpleNamespace

HERE = Path(__file__).resolve()
BASE = HERE.parents[2] / "build" / "qx"
PACKAGES = {
    "qx_wrangle": ("GeometryNodeTree", "QCycles Wrangle", "mesh_wrangle"),
    "qx_image": ("CompositorNodeTree", "QCycles Color", "gain"),
    "qx_layers": ("CompositorNodeTree", "QCycles Layers", "depth_mix"),
}
ZH = {
    "qx_wrangle": ("QCycles 属性运算（Wrangle）", "Mesh Point Wrangle", "网格点属性运算"),
    "qx_image": ("QCycles 颜色", "Gain", "增益"),
    "qx_layers": ("QCycles 图层", "Depth Mix", "深度混合"),
}
PASS = "QX native drop PASS"


def launch():
    args = [arg for arg in sys.argv[1:] if arg != "--untrusted"]
    blender = Path(args[0]).resolve() if args else BASE.parent / "prod/install/blender.exe"
    trusted = "--untrusted" not in sys.argv
    folder = Path(tempfile.mkdtemp(prefix="drop-", dir=BASE))
    log = folder / "drop.log"
    print("QX drop log", log, flush=True)
    env = dict(os.environ, BLENDER_USER_RESOURCES=str(folder), PYTHONDONTWRITEBYTECODE="1")
    for name in ("CONFIG", "EXTENSIONS", "SCRIPTS", "DATAFILES"):
        env["BLENDER_USER_" + name] = str(folder / name.lower())
    for name in ("TEMP", "TMP", "TMPDIR"):
        env[name] = str(folder)
    cmd = [str(blender), "--factory-startup", "--enable-autoexec" if trusted else "--disable-autoexec",
           "--enable-event-simulate",
           "-t", "4", "--python-exit-code", "1", "--python", str(HERE), "--", "--qx-drop"]
    if not trusted:
        cmd.append("--untrusted")
    with log.open("wb") as stream:
        result = subprocess.run(cmd, env=env, cwd=folder, stdout=stream, stderr=subprocess.STDOUT, timeout=60)
    output = log.read_text(encoding="utf8", errors="replace")
    if result.returncode or PASS not in output:
        print(output[-3500:])
        raise SystemExit("QX native drop FAILED")
    print("\n".join(line for line in output.splitlines() if line.startswith("QX ")))


def evaluate(api, keys, folder, *, trusted):
    ob = bpy.context.scene.objects["Cube"]
    tree = bpy.data.node_groups.new("Wrangle", "GeometryNodeTree")
    for direction in ("INPUT", "OUTPUT"):
        tree.interface.new_socket(name="Geometry", in_out=direction, socket_type="NodeSocketGeometry")
    ob.modifiers.new("Wrangle", 'NODES').node_group = tree
    node = api.new(tree, keys["qx_wrangle"], "mesh_wrangle" if trusted else "point_wrangle")
    node.source = bpy.data.texts.new("Program")
    node.source.from_string("@P.x += 3;")
    tree.links.new(tree.nodes.new("NodeGroupInput").outputs[0], node.inputs[0])
    tree.links.new(node.outputs[0], tree.nodes.new("NodeGroupOutput").inputs[0])
    data = ob.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    if not trusted:
        assert [v.co.x for v in data.vertices] == [v.co.x for v in ob.data.vertices]
        assert not api.status(keys["qx_wrangle"])["pid"]
        return (node,)
    assert [v.co.x for v in data.vertices] == [v.co.x + 3 for v in ob.data.vertices]

    scene = bpy.context.scene
    tree = bpy.data.node_groups.new("Layers", "CompositorNodeTree")
    tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    scene.compositor_effects.new("Layers").node_group = tree
    gain = api.new(tree, keys["qx_image"], "gain")
    mix = api.new(tree, keys["qx_layers"], "depth_mix")
    gain.inputs["Image"].default_value = (0.25, 0, 0, 1)
    gain.inputs["Factor"].default_value = 2
    mix.inputs["Overlay"].default_value = (0, 1, 0, 1)
    mix.inputs["Factor"].default_value = 0.5
    tree.links.new(gain.outputs[0], mix.inputs["Image"])
    tree.links.new(mix.outputs[0], tree.nodes.new("NodeGroupOutput").inputs[0])
    render = scene.render
    render.resolution_x = render.resolution_y = 8
    render.resolution_percentage = 100
    render.use_compositing = True
    render.compositor_device = "CPU"
    render.image_settings.file_format = "OPEN_EXR"
    render.image_settings.color_mode = "RGBA"
    render.filepath = str(folder / "drop.exr")
    assert bpy.ops.render.render(write_still=True) == {"FINISHED"}
    pixels = bpy.data.images.load(render.filepath).pixels[:]
    assert tuple(pixels) == (0.25, 0.5, 0, 1) * 64, pixels[:4]
    pids = {api.status(key)["pid"] for key in keys.values()}
    assert 0 not in pids and len(pids) == 3, pids
    print("QX evaluated", pids, flush=True)
    return node, gain, mix


def localized(keys, nodes):
    from bl_ui import space_node
    view = bpy.context.preferences.view
    tr = bpy.app.translations
    iface = tr.pgettext_iface
    renamed = bpy.qcycles_nodes.new(nodes[1].id_data, keys["qx_image"], "gain")
    assert renamed.name == "增益.001", renamed.name
    renamed.name = "用户命名"
    renamed.label = "GPU Gain"  # Another effect's registered label must not override a custom name.
    for lang in ("zh_HANS", "en_US", "zh_HANS"):
        view.language = lang
        view.use_translate_interface = view.use_translate_tooltips = True
        zh = lang == "zh_HANS"
        limits = "Worker group limit {} MiB   Staging {} MiB"
        assert iface(limits) == ("进程组内存上限 {} MiB   批次暂存 {} MiB" if zh else limits)
        for (name, (_, label, effect)), node in zip(PACKAGES.items(), nodes):
            context = "QX." + keys[name]
            menu, raw, title = ZH[name]
            assert iface(label, context) == (menu if zh else label)
            assert node.name == title and node.label == raw and node["qx_effect"] == effect, node.name
            assert renamed.name == "用户命名"
            assert iface(raw, context + "." + effect) == (title if zh else raw)
        legacy = "Point Wrangle (Legacy)"
        assert iface(legacy, "QX." + keys["qx_wrangle"] + ".point_wrangle") == ("点属性运算（旧版）" if zh else legacy)
        trust = "Script execution is disabled. Only reopen files you trust with Trusted Source enabled"
        assert tr.pgettext_tip(trust, "QX") == ("当前文件未允许运行脚本。若确认来源可信，请重新打开文件并勾选“可信任源”" if zh else trust)
        warning = tr.pgettext_tip("INVALID_PROGRAM", "QX")
        assert warning == ("程序编译失败（INVALID_PROGRAM）" if zh else "INVALID_PROGRAM"), warning

        # Exercise the actual menu drawing code. Capture its path and operator arguments.
        paths, labels, op = [], [], SimpleNamespace()
        row = SimpleNamespace(context_string_set=lambda k, v: paths.append((k, v)),
                              menu=lambda _id, **kw: labels.append(kw["text"]))
        layout = SimpleNamespace(row=lambda: row, separator=lambda: None,
                                 operator=lambda _id, **kw: labels.append(kw["text"]) or op)
        key = keys["qx_image"]
        ctx = SimpleNamespace(qx_path=key, space_data=SimpleNamespace(tree_type="CompositorNodeTree"))
        menu = SimpleNamespace(layout=layout)
        space_node.NODE_MT_qcycles.draw(menu, ctx)
        assert ("qx_path", key + "/Channels") in paths and ("通道" if zh else "Channels") in labels
        ctx.qx_path = key + "/Channels/RGB"
        space_node.NODE_MT_qcycles.draw(menu, ctx)
        assert labels[-1] == ("反转 RGB" if zh else "Invert RGB") and (op.package, op.effect) == (key, "invert_rgb")
        labels.clear()
        space_node._qcycles_roots(layout, ctx.space_data.tree_type)
        assert labels == (["QCycles 颜色", "QCycles 图层"] if zh else ["QCycles Color", "QCycles Layers"])
        labels.clear()
        space_node._qcycles_roots(layout, ctx.space_data.tree_type, is_search=True)
        assert ("QCycles 颜色 ▸ 通道 ▸ RGB ▸ 反转 RGB" if zh else
                "QCycles Color ▸ Channels ▸ RGB ▸ Invert RGB") in labels, labels
        assert ("QCycles 图层 ▸ 深度混合" if zh else "QCycles Layers ▸ Depth Mix") in labels
        assert renamed.label == iface(renamed.label, "QX." + key + ".gain") == "GPU Gain"
    view.use_translate_new_dataname = False
    untranslated = bpy.qcycles_nodes.new(nodes[1].id_data, key, "gain")
    assert untranslated.name == "Gain", untranslated.name
    untranslated.id_data.nodes.remove(untranslated)
    view.use_translate_new_dataname = True
    renamed.id_data.nodes.remove(renamed)
    owner = "bl_ext.user_default.qx_image"
    assert bpy.ops.preferences.addon_disable(module=owner) == {"FINISHED"}
    assert iface("Gain", "QX." + key + ".gain") == "Gain"
    assert iface("Channels", "QX." + key) == "Channels"
    assert iface("Depth Mix", "QX." + keys["qx_layers"]) == "深度混合"
    assert bpy.ops.preferences.addon_enable(module=owner) == {"FINISHED"}
    assert iface("Gain", "QX." + key + ".gain") == "增益"
    assert iface("Channels", "QX." + key) == "通道"
    print("QX localized menus, titles, warning, rename and reload", flush=True)


def editor_capture(folder, node, *, trusted):
    area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
    area.ui_type = 'GeometryNodeTree'
    area.spaces.active.show_region_ui = False
    node.inputs[0].links[0].from_node.location = (-250, 0)
    node.outputs[0].links[0].to_node.location = (node.width + 90, 0)
    assert node.name == ("网格点属性运算" if trusted else "点属性运算（旧版）"), node.name
    if trusted:
        node.source.from_string("@unknown = 2;")
    yield 0.4
    assert node.show_options and area.spaces.active.edit_tree == node.id_data
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(area=area, region=region):
        bpy.ops.node.view_all()
    yield 0.45
    # The native warning icon is centered 15 × 10 UI units from the upper-right corner.
    scale = bpy.context.preferences.system.ui_scale
    x, y = region.view2d.view_to_region((node.location.x + node.width - 15) * scale,
                                       (node.location.y - 10) * scale)
    bpy.context.window.event_simulate(type="MOUSEMOVE", value="NOTHING", x=region.x + x, y=region.y + y)
    yield 1.2
    status = bpy.qcycles_nodes.status(node["qx_package"])
    if trusted:
        assert "INVALID_PROGRAM" in status["message"], status
    else:
        assert not status["pid"] and not status["requests"], status
        print("QX untrusted legacy Wrangle refused before dispatch", flush=True)
    with bpy.context.temp_override(area=area, region=region):
        assert bpy.ops.screen.screenshot_area(filepath=str(folder / "wrangle.png")) == {"FINISHED"}
    if trusted:
        yield from inline_edit(folder, node, area, region)


def inline_edit(folder, node, area, region):
    # Use a point in the first two lines beneath the header and ID selector.
    scale = bpy.context.preferences.system.ui_scale
    x, y = region.view2d.view_to_region((node.location.x + 50) * scale, (node.location.y - 78) * scale)
    window = bpy.context.window
    pos = dict(x=region.x + x, y=region.y + y)

    def key(event, char=None, **mods):
        window.event_simulate(type=event, value="PRESS", **pos, **mods, **({"unicode": char} if char else {}))
        window.event_simulate(type=event, value="RELEASE", **pos, **mods)

    def program():
        return bpy.data.texts["Program"].as_string()

    original = program()
    code = "@P.x += 4;\n@P.x += 1;"
    with bpy.context.temp_override(area=area, region=region):
        bpy.ops.ed.undo_push(message="Before inline edit")
    for finish in ("ESC", "RET"):
        window.event_simulate(type="MOUSEMOVE", value="NOTHING", **pos)
        yield 0.15
        key("LEFTMOUSE")
        yield 0.15
        key("A", ctrl=True)
        for ch in code:
            if ch == "\n":
                key("RET", shift=True)
            else:
                key("A", char=ch)
        yield 0.25
        assert program() == original, program()
        key(finish)
        yield 0.3
        assert program() == (code if finish == "RET" else original), (finish, program())
    ob = bpy.context.scene.objects["Cube"]
    data = ob.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    assert [v.co.x for v in data.vertices] == [v.co.x + 5 for v in ob.data.vertices]
    with bpy.context.temp_override(area=area, region=region):
        assert bpy.ops.screen.screenshot_area(filepath=str(folder / "inline.png")) == {"FINISHED"}
    key("Z", ctrl=True)
    yield 0.4
    assert program() == original, program()
    key("Z", ctrl=True, shift=True)
    yield 0.4
    assert program() == code, program()
    print("QX inline Wrangle cancel, multiline, commit, geometry, undo and redo", flush=True)

    # Search an old node whose data name does not contain its translated title.
    tree = bpy.data.node_groups["Wrangle"]
    target = next(n for n in tree.nodes if n.bl_idname == "GeometryNodeQXExternal")
    target.name = "Existing name"
    pos.update(x=region.x + region.width // 2, y=region.y + region.height // 2)
    for query in ("网格点属性运算", "Mesh Point Wrangle"):
        for n in tree.nodes:
            n.select = False
        tree.nodes.active = None
        window.event_simulate(type="MOUSEMOVE", value="NOTHING", **pos)
        yield 0.15
        key("F", ctrl=True)
        yield 0.25
        key("A", ctrl=True)
        for ch in query:
            key("A", char=ch)
        yield 0.25
        key("RET")
        yield 0.3
        assert target.select and target.name == "Existing name", query
    print("QX node find translated and original title", flush=True)
    key("F3")
    yield 0.35
    key("A", ctrl=True)
    for ch in "面角属性运算":
        key("A", char=ch)
    yield 0.3
    key("RET")
    yield 0.35
    corner = tree.nodes.active
    assert corner and corner.get("qx_effect") == "corner_wrangle" and corner.name == "面角属性运算", corner
    key("LEFTMOUSE")
    yield 0.25
    print("QX menu search translated node creation", flush=True)

    # Exercise the native New button with two independent programs visible.
    assert corner.source is None
    corner.location = (target.location.x, target.location.y - 375)
    yield 0.2
    with bpy.context.temp_override(area=area, region=region):
        bpy.ops.node.view_all()
    yield 0.45
    for dy in (36, 78):
        x, y = region.view2d.view_to_region((corner.location.x + 105) * scale, (corner.location.y - dy) * scale)
        pos.update(x=region.x + x, y=region.y + y)
        window.event_simulate(type="MOUSEMOVE", value="NOTHING", **pos)
        yield 0.15
        key("LEFTMOUSE")
        yield 0.25
        assert corner.source and corner.source != target.source and corner.source.as_string() == ""
    for ch in "@weight = @vtxnum;":
        key("A", char=ch)
    key("RET")
    yield 0.3
    assert corner.source.as_string() == "@weight = @vtxnum;" and program() == code
    print("QX new Text, independent inline sources PASS", flush=True)


def native_mute(folder, keys):
    """Use the factory M keymap in both editors. Check results as well as UI state."""
    api = bpy.qcycles_nodes
    area = next(a for a in bpy.context.screen.areas if a.type == 'NODE_EDITOR')
    win = bpy.context.window
    scene = bpy.context.scene
    bpy.context.preferences.view.render_display_type = 'NONE'
    for name, effect, group in (("qx_wrangle", "mesh_wrangle", "Wrangle"),
                                ("qx_layers", "depth_mix", "Layers")):
        tree = bpy.data.node_groups[group]
        area.ui_type = tree.bl_idname
        area.spaces.active.pin = True
        area.spaces.active.node_tree = tree
        node = next(n for n in tree.nodes if n.get("qx_effect") == effect)
        for n in tree.nodes:
            n.select = n == node
        tree.nodes.active = node
        yield 0.3
        assert area.spaces.active.edit_tree == tree and not node.mute
        region = next(r for r in area.regions if r.type == 'WINDOW')
        pos = dict(x=region.x + region.width // (3 if group == "Layers" else 2), y=region.y + region.height // 2)
        with bpy.context.temp_override(area=area, region=region):
            assert bpy.ops.node.mute_toggle.poll() and node.select, (group, node.select)
            bpy.ops.node.view_all()
        yield 0.3
        win.event_simulate(type='MOUSEMOVE', value='NOTHING', **pos)
        yield 0.15
        for muted in (True, False):
            before = api.status(keys[name])["requests"]
            for value in ('PRESS', 'RELEASE'):
                win.event_simulate(type='M', value=value, **pos)
            yield 0.4
            assert node.mute == muted, (group, node.mute, node.select, area.spaces.active.edit_tree)
            assert [(l.from_socket.name, l.to_socket.name) for l in node.internal_links] == [
                ("Geometry", "Geometry") if group == "Wrangle" else ("Image", "Image")]
            if group == "Wrangle":
                ob = scene.objects["Cube"]
                data = ob.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
                assert [v.co.x for v in data.vertices] == [v.co.x + (0 if muted else 5) for v in ob.data.vertices]
            else:
                scene.render.filepath = str(folder / f"mute-{muted}.exr")
                assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
                image = bpy.data.images.load(scene.render.filepath, check_existing=False)
                rgba = (0.5, 0, 0, 1) if muted else (0.25, 0.5, 0, 1)
                assert tuple(image.pixels[:]) == rgba * 64, image.pixels[:4]
                bpy.data.images.remove(image)
            after = api.status(keys[name])["requests"]
            assert (after == before if muted else after > before), (group, muted, before, after)
            print("QX M key", group, muted, before, after, flush=True)
        if group == "Layers":
            for undo in (True, False):
                for value in ('PRESS', 'RELEASE'):
                    win.event_simulate(type='Z', value=value, ctrl=True, shift=not undo, **pos)
                yield 0.4
                restored = bpy.data.node_groups[group]
                target = next(n for n in restored.nodes if n.get("qx_effect") == effect)
                assert target.mute == undo and target.inputs["Image"].is_linked
            print("QX M undo and redo PASS", flush=True)


def drop(path):
    # The outer operator can report FINISHED even if the installer never opens.
    # Observe only the native drop dialog's draw function, including before ESC.
    monitor = sys.monitoring
    code = bpy.types.EXTENSIONS_OT_package_install_files._draw_for_drop.__code__
    tool = monitor.PROFILER_ID
    drawn = []
    monitor.use_tool_id(tool, "QX drop dialog")
    try:
        monitor.register_callback(tool, monitor.events.PY_START, lambda *_: drawn.append(True))
        monitor.set_local_events(tool, code, monitor.events.PY_START)
        bpy.ops.preferences.extension_url_drop('INVOKE_DEFAULT', url=str(path))
        yield 0.25
        assert drawn, f"No installation dialog for {path}"
    finally:
        monitor.set_local_events(tool, code, 0)
        monitor.register_callback(tool, monitor.events.PY_START, None)
        monitor.free_tool_id(tool)


def steps(folder):
    api, prefs, window = bpy.qcycles_nodes, bpy.context.preferences, bpy.context.window
    repo = next(r for r in prefs.extensions.repos if r.module == "user_default")
    assert not api.packages() and Path(repo.directory).resolve().is_relative_to(folder)
    assert bpy.ops.extensions.package_install_files.poll()
    prefs.view.language = "zh_HANS"
    prefs.view.use_translate_interface = prefs.view.use_translate_tooltips = True
    prefs.view.use_translate_new_dataname = True
    keys = {}
    for name, (editor, label, effect) in PACKAGES.items():
        path = folder / ("节点 测试 " + name + ".zip")
        shutil.copyfile(BASE / "install" / (name + ".zip"), path)
        for action in (("ESC", "RET") if not keys else ("RET",)):
            yield from drop(path)
            assert not (Path(repo.directory) / name).exists()
            print("QX dialog", name, action, flush=True)
            for value in ("PRESS", "RELEASE"):
                window.event_simulate(type=action, value=value, x=window.width // 2, y=window.height // 2)
            yield 0.35
            if action == "ESC":
                assert not api.packages() and not (Path(repo.directory) / name).exists()
        while not any(p["id"] == name for p in api.packages()):
            yield 0.1
        assert "bl_ext.user_default." + name in prefs.addons
        keys[name], = [key for key, menu, nodes in api._menus(editor)
                       if menu == label and any(n["id"] == effect for n in nodes)]
        assert all(not api.status(key)["pid"] for key in keys.values())
        print("QX installed", keys[name], "idle", flush=True)
        if "--untrusted" in sys.argv:
            break
    trusted = "--untrusted" not in sys.argv
    nodes = evaluate(api, keys, folder, trusted=trusted)
    if trusted:
        localized(keys, nodes)
    yield from editor_capture(folder, nodes[0], trusted=trusted)
    if trusted:
        yield from native_mute(folder, keys)


def start():
    sys.stdout.reconfigure(encoding="utf8")
    folder = Path(os.environ["BLENDER_USER_RESOURCES"]).resolve()
    assert folder.parent == BASE and folder.name.startswith("drop-") and not bpy.app.background
    bpy.context.preferences.view.show_splash = False
    bpy.context.preferences.view.render_display_type = "NONE"
    deadline = time.monotonic() + 35
    test = steps(folder)

    def tick():
        try:
            if time.monotonic() > deadline:
                raise TimeoutError("Native ZIP drop")
            return next(test)
        except StopIteration:
            print(PASS, flush=True)
        except Exception:
            traceback.print_exc()
            print("QX native drop FAILED", flush=True)
        test.close()
        bpy.ops.wm.quit_blender()

    bpy.app.timers.register(tick, first_interval=0.75)


if __name__ == "__main__":
    if "--qx-drop" in sys.argv:
        import bpy
        start()
    else:
        launch()
