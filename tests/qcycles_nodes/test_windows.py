# SPDX-License-Identifier: GPL-2.0-or-later
"""Run with a private factory profile, never a user's real extension repository."""
import bpy
import ctypes
import json
import os
from pathlib import Path
import statistics
import threading
import time

api = bpy.qcycles_nodes
base = Path(__file__).resolve().parents[2] / "build" / "qx"
profile = Path(os.environ["BLENDER_USER_EXTENSIONS"]).resolve()
assert profile.is_relative_to(base) and profile != base
repo = next(r for r in bpy.context.preferences.extensions.repos if r.module == "user_default")
assert Path(repo.directory).resolve().is_relative_to(profile), repo.directory
A, B = "qx_demo@0.1.0", "qx_fault@0.1.0"
kernel = ctypes.WinDLL("kernel32")
kernel.GetModuleHandleW.restype = ctypes.c_void_p
kernel.GetModuleHandleW.argtypes = (ctypes.c_wchar_p,)


def log(*args):
    print("QX", *args, flush=True)


def handles():
    count = ctypes.c_ulong()
    assert kernel.GetProcessHandleCount(ctypes.c_void_p(-1), ctypes.byref(count))
    return count.value


def install(ident):
    op = bpy.ops.extensions.package_install_files
    result = op(filepath=str(base / (ident + ".zip")), repo=repo.module, enable_on_install=True)
    log("install", ident, result, [p["key"] for p in api.packages()])
    assert result == {'FINISHED'} and any(p["id"] == ident for p in api.packages())
    assert not kernel.GetModuleHandleW("worker.exe")


def make(count=3):
    mesh = bpy.data.meshes.new("qx_input")
    mesh.from_pydata([(1, 0, 0), (2, 1, 0), (3, 0, 0)], [], [(0, 1, 2)])
    if count > 3:
        mesh.vertices.add(count - 3)
    mesh.attributes.new("weight", "FLOAT", "POINT").data[0].value = 2
    mesh.attributes.new("keep", "INT", "FACE").data[0].value = 71
    mesh.attributes.new("selected", "BOOLEAN", "POINT").data[0].value = True
    mesh.uv_layers.new(name="keep_uv")
    mesh.materials.append(bpy.data.materials.new("keep_material"))
    ob = bpy.data.objects.new("qx_object", mesh)
    bpy.context.collection.objects.link(ob)
    tree = bpy.data.node_groups.new("qx_tree", "GeometryNodeTree")
    for direction in ("INPUT", "OUTPUT"):
        tree.interface.new_socket(name="Geometry", in_out=direction, socket_type="NodeSocketGeometry")
    inp, out = tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")
    ob.modifiers.new("qx_modifier", 'NODES').node_group = tree
    return ob, tree, inp, out


def evaluated(ob):
    return ob.evaluated_get(bpy.context.evaluated_depsgraph_get()).data


def coords(ob):
    data = evaluated(ob)
    assert data.attributes["keep"].data[0].value == 71 and data.uv_layers.get("keep_uv")
    assert data.materials[0].name.startswith("keep_material")
    assert ob.data.vertices[0].co.x == 1 and ob.data.attributes["weight"].data[0].value == 2
    return tuple(v.co.x for v in data.vertices[:3])


def chain(tree, *nodes):
    for left, right in zip(nodes, nodes[1:]):
        tree.links.new(left.outputs[0], right.inputs[0])


def ext(tree, key, effect, x):
    node = api.new(tree, key, effect)
    node.inputs["Offset"].default_value = (x, 0, 0)
    return node


def request(tree, ob):
    tree.update_tag()
    ob.update_tag()
    return coords(ob)


def v0():
    assert not api.packages()
    install("qx_demo")
    install("qx_fault")
    assert not api.status(A)["pid"] and not api.status(B)["pid"]
    ob, tree, inp, out = make()
    native = tree.nodes.new("GeometryNodeSetPosition")
    native.inputs["Offset"].default_value = (2, 0, 0)
    chain(tree, inp, native, out)
    assert coords(ob) == (3, 4, 5)
    assert not api.status(A)["pid"]
    tree.nodes.remove(native)
    a = ext(tree, A, "point_offset", 2)
    a.inputs["Attribute"].default_value = "weight"
    sel = tree.nodes.new("GeometryNodeInputNamedAttribute")
    sel.data_type = "BOOLEAN"
    sel.inputs["Name"].default_value = "selected"
    tree.links.new(sel.outputs["Attribute"], a.inputs["Selection"])
    chain(tree, inp, a, out)
    xyz = coords(ob)
    log("first", xyz, api.status(A))
    assert xyz == (3, 2, 3)
    pid = api.status(A)["pid"]
    assert pid and not api.status(B)["pid"]
    second = ext(tree, A, "second_offset", 3)
    b = ext(tree, B, "recover", 4)
    chain(tree, a, second, b, out)
    good = (10, 9, 10)
    assert coords(ob) == good
    assert api.status(A)["pid"] == pid and api.status(B)["pid"] not in (pid, 0)
    assert not kernel.GetModuleHandleW("worker.exe")
    log("isolation", api.status(A), api.status(B), "host", os.getpid())
    start_handles = handles()
    cases = {"cpu_oom": "CPU_OOM", "gpu_oom": "GPU_OOM", "crash": "WORKER_EXIT 91",
             "readonly": "WORKER_EXIT 3221225477", "bad_read": "WORKER_EXIT 3221225477",
             "bad_write": "WORKER_EXIT 3221225477", "nan": "NON_FINITE", "status": "BAD_STATUS",
             "hang": "TIMEOUT", "cancel": "CANCELLED"}
    cases.update(dict.fromkeys("late replay malformed".split(), "BAD_HEADER_OR_GENERATION"))
    cases.update(dict.fromkeys("offset size count stride overflow access format".split(), "BAD_OUTPUT_LAYOUT"))
    for effect, expected in cases.items():
        old = api.status(B)
        b["qx_effect"] = "hang" if effect == "cancel" else effect
        if effect == "cancel":
            timer = threading.Timer(0.15, api.cancel, (B,))
            timer.start()
        started = time.perf_counter()
        points = request(tree, ob)
        elapsed = time.perf_counter() - started
        if effect == "cancel":
            timer.join()
        info = api.status(B)
        log("inject", effect, info, points, round(elapsed, 4))
        assert elapsed < 4 and not info["pid"] and expected in info["message"]
        assert points == (1, 2, 3) and api.status(A)["pid"] == pid
        assert evaluated(ob).attributes["weight"].data[0].value == 2
        b["qx_effect"] = "recover"
        assert request(tree, ob) == good
        assert api.status(B)["generation"] > old["generation"]
    log("handles", start_handles, handles())
    assert handles() <= start_handles + 8
    a.inputs["Attribute"].default_value = "keep"
    assert coords(ob) == (1, 2, 3)
    a.inputs["Attribute"].default_value = "weight"
    assert coords(ob) == good
    path = str(profile.parent / "roundtrip.blend")
    a.source = bpy.data.texts.new("Bound")
    a.source.write("retained")
    assert a.source.users == 1 + int(a.source.use_fake_user)
    a.name = "Preserved"
    shape = [(s.identifier, s.bl_idname) for s in a.inputs]
    link_count = len(tree.links)
    bpy.ops.wm.save_as_mainfile(filepath=path)
    owner = "bl_ext.user_default.qx_demo"
    assert bpy.ops.preferences.addon_disable(module=owner) == {'FINISHED'}
    assert not api.status(A)["pid"]
    for missing in (True, False):
        bpy.ops.wm.open_mainfile(filepath=path, use_scripts=True)
        ob = bpy.data.objects["qx_object"]
        tree = ob.modifiers["qx_modifier"].node_group
        a = tree.nodes["Preserved"]
        assert len(tree.links) == link_count and shape == [(s.identifier, s.bl_idname) for s in a.inputs]
        assert a["qx_package"] == A and a.inputs["Offset"].default_value.x == 2
        assert a.source.as_string() == "retained"
        log("roundtrip", missing, coords(ob), a.source.users)
        assert coords(ob) == ((1, 2, 3) if missing else good)
        if missing:
            bpy.ops.wm.save_as_mainfile(filepath=path)
            assert bpy.ops.preferences.addon_enable(module=owner) == {'FINISHED'}
    bpy.context.view_layer.objects.active = ob
    try:
        result = bpy.ops.object.modifier_apply(modifier="qx_modifier")
        assert result == {'CANCELLED'}
    except RuntimeError as error:
        assert "QCycles" in str(error)
    assert ob.modifiers.get("qx_modifier")
    large, lt, li, lo = make(100000)
    lnode = ext(lt, B, "recover", 1)
    chain(lt, li, lnode, lo)
    assert coords(large) == (1, 2, 3)
    assert "BUDGET_EXCEEDED" in api.status(B)["message"]
    lt.nodes.remove(lnode)
    lnode = ext(lt, A, "point_offset", 1)
    chain(lt, li, lnode, lo)
    timings = []
    for i in range(12):
        lnode.inputs["Offset"].default_value.x = i
        start = time.perf_counter()
        assert coords(large)[0] == 1 + i
        timings.append(1000 * (time.perf_counter() - start))
    log("100k median_ms", round(statistics.median(timings[2:]), 3), api.status(A))
    assert api.status(A)["bytes"] == 2500000
    repo_index = next(i for i, r in enumerate(bpy.context.preferences.extensions.repos)
                      if r.module == "user_default")
    for ident in ("qx_demo", "qx_fault"):
        result = bpy.ops.extensions.package_uninstall(repo_index=repo_index, pkg_id=ident)
        log("uninstall", ident, result)
        assert result == {'FINISHED'} and not (profile / "user_default" / ident).exists()
    assert not api.packages()
    log("V0 PASS")


v0()
