# SPDX-License-Identifier: GPL-2.0-or-later
"""Run with a private factory profile, never a user's real extension repository."""
import bpy
import ctypes
import json
import math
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


def preview():
    """Drive the same timer callback from background Blender, without advancing scene time."""
    install("qx_preview")
    key = "qx_preview@0.1.0"
    spec = next(p for p in api.packages() if p["key"] == key)["nodes"][0]
    assert api._schema(dict(spec, preview="mesh"))[1].startswith("1P\n")
    for bad in (dict(spec, preview="stream"),
                dict(spec, schema=dict(spec["schema"], inputs=spec["schema"]["inputs"][1:]))):
        try:
            api._schema(bad)
            raise AssertionError("invalid preview accepted")
        except ValueError:
            pass
    ob, tree, inp, out = make()
    mod = ob.modifiers[0]
    node = ext(tree, key, "preview_offset", 1)
    chain(tree, inp, node, out)
    other = ob.copy()
    bpy.context.collection.objects.link(other)
    scene = bpy.context.scene
    start = scene.frame_current
    original = (1, 2, 3)
    assert coords(ob) == original and not api.status(key)["requests"]

    def begin():
        api.start_preview(ob, mod, node)
        assert api.preview_matches(ob, mod, node)
        assert not api.preview_matches(other, other.modifiers[0], node)
        pulse = api._previews[key][1]
        bpy.app.timers.unregister(pulse)
        return pulse

    def stopped():
        info = api.status(key)
        assert not api.preview_active(key) and not info["preview_ready"]
        assert not info["pid"] and not info["idle_bytes"], info
        assert coords(ob) == original and scene.frame_current == start

    assert {"initially_hidden_inputs_v1", "preview_mesh_inputs_v1"} <= api.FEATURES
    single = node
    node = ext(tree, key, "preview_reference", 1)
    assert node.inputs[1].hide and not node.inputs[2].hide
    ref = next(p for p in api.packages() if p["key"] == key)["nodes"][1]
    schema = ref["schema"]
    for bad in (dict(ref, preview="mesh"),
                dict(ref, schema=dict(schema, outputs=[dict(schema["outputs"][0], **{"from": "ref"})])),
                dict(ref, schema=dict(schema, inputs=[dict(p, hide=1) for p in schema["inputs"]]))):
        try:
            api._schema(bad)
            raise AssertionError("invalid preview reference accepted")
        except ValueError:
            pass
    chain(tree, inp, node, out)
    cube = tree.nodes.new("GeometryNodeMeshCube")
    cube.inputs["Size"].default_value = (6, 2, 2)
    pulse = begin()
    assert pulse() and coords(ob) == (2, 3, 4)
    tree.links.new(cube.outputs[0], node.inputs[2])
    assert pulse() and coords(ob) == (6, 4, 5)
    cube.inputs["Size"].default_value = (8, 2, 2)
    assert pulse() and coords(ob) == (8, 5, 6)
    tree.nodes.remove(cube)
    assert pulse() and coords(ob) == (5, 6, 7)
    api.stop_preview(key)
    tree.nodes.remove(node)
    node = single
    chain(tree, node, out)
    stopped()
    log("preview optional geometry PASS")
    assert "surface_preview_v1" in api.FEATURES
    quad, group, source, dest = make()
    quad.data.clear_geometry()
    quad.data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)], [],
                          [(0, 1, 2), (2, 1, 3)])
    surface = api.new(group, key, "preview_surface")
    chain(group, source, surface, dest)
    assert surface.inputs[2].type == "BOOLEAN"
    api.start_preview(quad, quad.modifiers[0], surface)
    advance = api._previews[key][1]
    bpy.app.timers.unregister(advance)
    assert advance() and len(evaluated(quad).vertices) == 4
    surface.inputs[2].default_value = True
    scene.frame_set(start + 1)
    assert advance(), api.status(key)
    split = evaluated(quad)
    assert len(split.vertices) == 6 and len(split.edges) == 6
    assert all(v.co.y == start + 1 for v in split.vertices)
    assert sorted(v.co.z for v in split.vertices) == [0] * 3 + [0.25] * 3
    assert len(quad.data.vertices) == 4
    surface.inputs[1].default_value = -1
    assert advance() is None and "INVALID_EDGE_MASK" in api.status(key)["message"]
    assert len(evaluated(quad).vertices) == 4
    bpy.data.objects.remove(quad, do_unlink=True)
    scene.frame_set(start)
    log("preview surface PASS")
    pulse = begin()
    assert pulse() and coords(ob) == (2, 3, 4) and coords(other) == original
    assert request(tree, ob) == (2, 3, 4) and coords(other) == original
    assert pulse() and coords(ob) == (3, 4, 5)
    assert api.status(key)["input_hits"] and scene.frame_current == start
    try:
        api.start_preview(other, other.modifiers[0], node)
        raise AssertionError("second live instance")
    except ValueError:
        pass
    node.mute = True
    assert pulse() is None
    stopped()
    node.mute = False
    node.inputs[1].default_value[1] = 5
    pulse = begin()
    assert pulse() and coords(ob) == (2, 3, 4) and evaluated(ob).vertices[0].co.y == 5
    warning = api.status(key)
    assert warning["message"] == "preview_offset WARNING Preview sample" and warning["pid"]
    assert pulse() and coords(ob) == (3, 4, 5) and api.status(key)["pid"] == warning["pid"]
    assert evaluated(ob).vertices[0].co.y == 10
    api.stop_preview(key)
    node.inputs[1].default_value[1] = 0
    stopped()
    for fault, message in enumerate(("WORKER_EXIT", "CPU_OOM", "GPU_OOM", "NON_FINITE"), 1):
        pulse = begin()
        assert pulse() and coords(ob) == (2, 3, 4)
        node.inputs[1].default_value[1] = fault
        # A native update can fail before the next pulse. Keep the first diagnostic.
        bpy.context.view_layer.update()
        failed_requests = api.status(key)["requests"]
        assert pulse() is None, api.status(key)
        assert api.status(key)["requests"] == failed_requests
        log("preview failure", api.status(key)["message"])
        assert message in api.status(key)["message"]
        stopped()
        node.inputs[1].default_value[1] = 0
        pulse = begin()
        assert pulse() and coords(ob) == (2, 3, 4)
        api.cancel(key)
        assert pulse() is None
        stopped()

    bpy.context.view_layer.objects.active = ob
    scene.frame_start, scene.frame_end = 1, 2
    scene.render.resolution_x = scene.render.resolution_y = 16
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = str(profile.parent / "preview.png")
    scene.render.engine = 'BLENDER_WORKBENCH'
    pulse = begin()
    assert pulse() and coords(ob) == (2, 3, 4)
    # Output passes through the input with a warning. It cannot consume a live preview.
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    assert Path(scene.render.filepath).is_file()
    assert api.preview_matches(ob, mod, node)
    log("preview render passthrough PASS")
    bake_node = tree.nodes.new("GeometryNodeBake")
    if not bake_node.bake_items:
        bake_node.bake_items.new('GEOMETRY', "Geometry")
    chain(tree, node, bake_node, out)
    bpy.context.view_layer.update()
    bake = next(b for b in mod.bakes if b.node == bake_node)
    bake.bake_mode = 'ANIMATION'
    mod.bake_target = 'PACKED'
    try:
        result = bpy.ops.object.geometry_node_bake_single(
            session_uid=ob.session_uid, modifier_name=mod.name, bake_id=bake.bake_id)
        assert result == {'CANCELLED'}
    except RuntimeError as error:
        assert "QCycles solve failed on bake frame" in str(error), error
    api.stop_preview(key)
    tree.nodes.remove(bake_node)
    chain(tree, node, out)
    stopped()
    pulse = begin()
    assert pulse() and coords(ob) == (2, 3, 4)
    path = str(profile.parent / "preview.blend")
    assert bpy.ops.wm.save_as_mainfile(filepath=path) == {'FINISHED'}
    assert bpy.ops.wm.open_mainfile(filepath=path, use_scripts=True) == {'FINISHED'}

    def restore():
        nonlocal ob, scene, other, mod, node
        ob = bpy.data.objects["qx_object"]
        scene = bpy.context.scene
        other = bpy.data.objects["qx_object.001"]
        mod = ob.modifiers[0]
        node = next(n for n in mod.node_group.nodes if n.get("qx_package") == key)
        stopped()

    restore()
    bpy.ops.ed.undo_push(message="Start")
    bpy.ops.ed.undo_push(message="Offset one")
    node.inputs[1].default_value[0] = 2
    bpy.ops.ed.undo_push(message="Offset two")
    for action, x in ((bpy.ops.ed.undo, 3), (bpy.ops.ed.redo, 2)):
        pulse = begin()
        assert pulse() and coords(ob)[0] == x
        assert action() == {'FINISHED'}
        restore()
    pulse = begin()
    assert pulse() and coords(ob)[0] == 3
    bpy.context.preferences.extensions.use_node_extensions = False
    assert pulse() is None and not api.preview_active(key) and not api.status(key)["pid"]
    bpy.context.preferences.extensions.use_node_extensions = True
    assert not api.preview_active(key) and not api.status(key)["pid"]
    pulse = begin()
    assert pulse() and coords(ob)[0] == 3
    assert bpy.ops.preferences.addon_disable(module="bl_ext.user_default.qx_preview") == {'FINISHED'}
    assert not api.preview_active(key) and not api.status(key)["pid"]
    log("preview PASS")


def zones():
    """A transform updates a stopped timeline. Re-evaluation is not a simulation tick."""
    install("qx_schema")
    key = "qx_schema@0.1.0"
    ob, tree, inp, out = make()
    control = bpy.data.objects.new("Grab target", None)
    bpy.context.collection.objects.link(control)
    info = tree.nodes.new("GeometryNodeObjectInfo")
    info.inputs["Object"].default_value = control
    move = api.new(tree, key, "offset")
    tree.links.new(info.outputs["Location"], move.inputs[1])
    chain(tree, inp, move, out)
    frame = bpy.context.scene.frame_current
    for x in (1, 4, -2, 1):
        control.location.x = x
        assert coords(ob) == (1 + x, 2 + x, 3 + x)
        before = api.status(key)["requests"]
        assert coords(ob) == (1 + x, 2 + x, 3 + x)
        assert api.status(key)["requests"] == before and bpy.context.scene.frame_current == frame
    log("paused transform and clean graph PASS")

    def zone(graph, kind):
        entry = graph.nodes.new("GeometryNode" + kind + "Input")
        end = graph.nodes.new("GeometryNode" + kind + "Output")
        assert entry.pair_with_output(end)
        return entry, end

    entry, end = zone(tree, "Repeat")
    entry.inputs["Iterations"].default_value = 3
    tree.links.new(inp.outputs[0], entry.inputs["Geometry"])
    tree.links.new(entry.outputs["Geometry"], move.inputs[0])
    chain(tree, move, end, out)
    assert coords(ob) == (4, 5, 6), api.status(key)
    assert api.status(key)["requests"] - before == 3
    log("three stateless repeat steps PASS")
    tree.nodes.remove(entry)
    tree.nodes.remove(end)
    chain(tree, inp, move, out)

    entry, end = zone(tree, "Simulation")
    tree.links.new(inp.outputs[0], entry.inputs["Geometry"])
    tree.links.new(entry.outputs["Geometry"], end.inputs["Geometry"])
    chain(tree, end, move, out)
    before = api.status(key)["requests"]
    assert coords(ob) == (2, 3, 4) and api.status(key)["requests"] > before
    tree.links.new(entry.outputs["Geometry"], move.inputs[0])
    tree.links.new(move.outputs[0], end.inputs["Geometry"])
    chain(tree, end, out)
    assert coords(ob) == (2, 3, 4)
    bpy.context.scene.frame_set(frame + 1)
    assert coords(ob) == (3, 4, 5)
    bpy.context.scene.frame_set(frame)
    assert coords(ob) == (2, 3, 4)
    log("ordinary node before/after and inside simulation PASS")

    tree.nodes.remove(entry)
    tree.nodes.remove(end)
    chain(tree, inp, move, out)
    sim = bpy.data.node_groups.new("Native only", "GeometryNodeTree")
    for direction in ("INPUT", "OUTPUT"):
        sim.interface.new_socket(name="Geometry", in_out=direction, socket_type="NodeSocketGeometry")
    entry, end = zone(sim, "Simulation")
    sim.links.new(sim.nodes.new("NodeGroupInput").outputs[0], entry.inputs["Geometry"])
    sim.links.new(entry.outputs["Geometry"], end.inputs["Geometry"])
    sim.links.new(end.outputs[0], sim.nodes.new("NodeGroupOutput").inputs[0])
    ob.modifiers.new("Native simulation", "NODES").node_group = sim
    ob.modifiers.move(1, 0)
    for x in (2, 3):
        control.location.x = x
        assert coords(ob) == (1 + x, 2 + x, 3 + x), api.status(key)
    assert bpy.context.scene.frame_current == frame
    log("separate upstream simulation and paused downstream control PASS")


def v0():
    assert not api.packages()
    prefs = bpy.context.preferences
    previous = prefs.active_section
    prefs.active_section = "QCYCLES_NODES"
    assert prefs.active_section == "QCYCLES_NODES"
    prefs.active_section = previous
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
    a.inputs["Bindings"].default_value = "f@weight"
    sel = tree.nodes.new("GeometryNodeInputNamedAttribute")
    sel.data_type = "BOOLEAN"
    sel.inputs["Name"].default_value = "selected"
    tree.links.new(sel.outputs["Attribute"], a.inputs["Selection"])
    chain(tree, inp, a, out)
    xyz = coords(ob)
    log("first", xyz, api.status(A))
    assert xyz == (3, 2, 3)
    shape = [socket.inferred_structure_type for socket in a.inputs]
    log("geometry structures", shape)
    assert shape == ["SINGLE", "FIELD", "SINGLE", "SINGLE", "SINGLE"]
    pid = api.status(A)["pid"]
    assert pid and not api.status(B)["pid"]
    filtered = ext(tree, A, "attribute_filter", 1)
    filtered.inputs["Bindings"].default_value = "f@weight"
    chain(tree, a, filtered, out)
    assert [v.value for v in evaluated(ob).attributes["weight"].data] == [1, 0, 0]
    assert ob.data.attributes["weight"].data[0].value == 2
    tree.nodes.remove(filtered)
    second = ext(tree, A, "second_offset", 3)
    b = ext(tree, B, "recover", 4)
    chain(tree, a, second, b, out)
    good = (10, 9, 10)
    assert coords(ob) == good
    assert api.status(A)["pid"] == pid and api.status(B)["pid"] not in (pid, 0)
    assert not kernel.GetModuleHandleW("worker.exe")
    log("isolation", api.status(A), api.status(B), "host", os.getpid())
    assert api.status(B)["pid"] != pid
    # A real overwrite must unload the running package and re-register lazily.
    install("qx_fault")
    assert not api.status(B)["pid"]
    assert request(tree, ob) == good
    assert api.status(B)["pid"] and api.status(A)["pid"] == pid
    b["qx_effect"] = "hold_output"
    assert request(tree, ob) == good
    saved = evaluated(ob).copy()
    before = api.status(B)
    assert request(tree, ob) == good and saved.vertices[0].co.x == good[0]
    assert api.status(B)["input_hits"] == before["input_hits"] + 1
    bpy.data.meshes.remove(saved)
    b["qx_effect"] = "recover"
    assert request(tree, ob) == good
    start_handles = handles()
    cases = {"map_fail": "MAPPING_FAILED", "overrun": "OUTPUT_OVERRUN",
             "cpu_oom": "CPU_OOM", "gpu_oom": "GPU_OOM", "crash": "WORKER_EXIT 91",
             "readonly": "WORKER_EXIT 3221225477", "bad_read": "WORKER_EXIT 3221225477",
             "bad_write": "WORKER_EXIT 3221225477", "nan": "NON_FINITE", "status": "BAD_STATUS",
             "hang": "TIMEOUT", "cancel": "CANCELLED"}
    cases.update(dict.fromkeys("late replay malformed wrong_version truncated".split(), "BAD_HEADER_OR_GENERATION"))
    cases.update(dict.fromkeys("offset size count stride overflow access format oversize".split(), "BAD_OUTPUT_LAYOUT"))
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
        assert elapsed < 4 and not info["pid"] and expected in info["message"] and not info["idle_bytes"]
        assert points == (1, 2, 3) and api.status(A)["pid"] == pid
        assert evaluated(ob).attributes["weight"].data[0].value == 2
        b["qx_effect"] = "recover"
        assert request(tree, ob) == good
        assert api.status(B)["generation"] > old["generation"]
    mesh_faults(pid)
    log("handles", start_handles, handles())
    assert handles() <= start_handles + 8
    for reserved in ("keep", "position", "selected", ".select_vert", ".a_internal", ".corner_vert"):
        a.inputs["Bindings"].default_value = "f@" + reserved
        assert coords(ob) == (1, 2, 3), reserved
    a.inputs["Bindings"].default_value = "f@.custom"
    assert coords(ob) == good and evaluated(ob).attributes[".custom"].domain == "POINT"
    assert not ob.data.attributes.get(".custom")
    a.inputs["Bindings"].default_value = "f@weight"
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
    # Applying an earlier native modifier must not be blocked by a disabled extension.
    external = ob.modifiers["qx_modifier"]
    external.show_viewport = external.show_render = False
    native = ob.modifiers.new("Native", "TRIANGULATE")
    ob.modifiers.move(len(ob.modifiers) - 1, 0)
    assert bpy.ops.object.modifier_apply(modifier=native.name) == {'FINISHED'}
    assert len(ob.modifiers) == 1 and ob.modifiers[0] == external
    external.show_viewport = external.show_render = True
    for node in tree.nodes:
        if node.bl_idname == "GeometryNodeQXExternal":
            node.mute = True
    assert coords(ob) == (1, 2, 3)
    peer_requests = api.status(B)["requests"]
    muted_path = str(profile / "muted.blend")
    bpy.ops.wm.save_as_mainfile(filepath=muted_path)
    assert bpy.ops.preferences.addon_disable(module=owner) == {'FINISHED'}
    bpy.ops.wm.open_mainfile(filepath=muted_path, use_scripts=True)
    ob = bpy.data.objects["qx_object"]
    tree = ob.modifiers["qx_modifier"].node_group
    bridges = [n for n in tree.nodes if n.bl_idname == "GeometryNodeQXExternal"]
    assert len(bridges) == 3 and all(n.mute for n in bridges) and len(tree.links) == link_count
    assert tree.nodes["Preserved"].source.as_string() == "retained"
    assert coords(ob) == (1, 2, 3) and api.status(B)["requests"] == peer_requests
    assert bpy.ops.preferences.addon_enable(module=owner) == {'FINISHED'}
    bpy.context.view_layer.objects.active = ob
    assert bpy.ops.object.modifier_apply(modifier="qx_modifier") == {'FINISHED'}
    assert not ob.modifiers and coords(ob) == (1, 2, 3)
    assert not api.status(A)["pid"] and api.status(B)["requests"] == peer_requests
    log("mute, missing package, reopen and native Apply PASS")
    # The same group may have both muted and live instances. A muted path must not
    # suppress inspection of another path or cause the shared tree to execute.
    for node in bridges:
        node.mute = False
    nested, parent, source, sink = make()
    group = parent.nodes.new("GeometryNodeGroup")
    group.node_tree = tree
    group.mute = True
    live = parent.nodes.new("GeometryNodeGroup")
    live.node_tree = tree
    chain(parent, source, group, live, sink)
    bpy.context.view_layer.objects.active = nested
    assert coords(nested) == good
    try:
        assert bpy.ops.object.modifier_apply(modifier="qx_modifier") == {'CANCELLED'}
    except RuntimeError as error:
        assert "QCycles" in str(error)
    assert nested.modifiers.get("qx_modifier")
    live.mute = True
    requests = [api.status(k)["requests"] for k in (A, B)]
    assert coords(nested) == (1, 2, 3)
    assert bpy.ops.object.modifier_apply(modifier="qx_modifier") == {'FINISHED'}
    assert [api.status(k)["requests"] for k in (A, B)] == requests
    log("shared group mute and live preflight PASS")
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
    info = api.status(A)
    assert info["bytes"] == 2500584 and info["idle_bytes"] == 1300584 and info["input_hits"] >= 11
    api.cancel(A)
    assert not api.status(A)["idle_bytes"]
    assert request(lt, large)[0] == 12 and api.status(A)["input_maps"] == info["input_maps"] + 1
    lnode.inputs["Bindings"].default_value = "f@foo"
    assert coords(large)[0] == 12
    before = api.status(A)
    lnode.inputs["Bindings"].default_value = "f@bar"
    assert coords(large)[0] == 12 and api.status(A)["input_maps"] == before["input_maps"] + 1
    # A cached 1.7 MB input must yield to another package at a 1 MiB global limit.
    small, graph, left, right = make(22000)
    fit = ext(graph, B, "recover", 1)
    chain(graph, left, fit, right)
    previous = os.environ.get("QCYCLES_NODE_STAGING_MB")
    try:
        os.environ["QCYCLES_NODE_STAGING_MB"] = "1"
        assert coords(small) == (2, 3, 4) and not api.status(A)["idle_bytes"]
        before = api.status(B)
        fit.inputs["Offset"].default_value.x = 2
        assert coords(small) == (3, 4, 5) and api.status(B)["input_hits"] == before["input_hits"] + 1
    finally:
        if previous is None:
            os.environ.pop("QCYCLES_NODE_STAGING_MB")
        else:
            os.environ["QCYCLES_NODE_STAGING_MB"] = previous
    log("shared staging pressure and reservation transfer PASS")
    repo_index = next(i for i, r in enumerate(bpy.context.preferences.extensions.repos)
                      if r.module == "user_default")
    for ident in ("qx_demo", "qx_fault"):
        result = bpy.ops.extensions.package_uninstall(repo_index=repo_index, pkg_id=ident)
        log("uninstall", ident, result)
        assert result == {'FINISHED'} and not (profile / "user_default" / ident).exists()
    assert not api.packages()
    log("V0 PASS")


def mesh_faults(other_pid):
    ob, tree, inp, out = make()
    upstream = ext(tree, A, "point_offset", 1)
    node = ext(tree, B, "mesh_recover", 0)
    node.source = bpy.data.texts.new("Mesh transaction probe")
    node.source.write("@weight += 1;")
    node.inputs["Bindings"].default_value = "rf@weight,v@flow,f@weight,rv@P"
    sel = tree.nodes.new("GeometryNodeInputNamedAttribute")
    sel.data_type = "BOOLEAN"
    sel.inputs["Name"].default_value = "selected"
    tree.links.new(sel.outputs["Attribute"], node.inputs["Selection"])
    tree.links.new(inp.outputs[0], node.inputs["Reference"])
    chain(tree, inp, upstream, node, out)

    def good():
        node["qx_effect"] = "mesh_recover"
        # The peer deliberately wrote 7 to *all* rows, regardless of the host mask.
        assert request(tree, ob) == (7, 3, 4)
        mesh = evaluated(ob)
        assert [v.value for v in mesh.attributes["weight"].data] == [7, 0, 0]
        assert [tuple(v.vector) for v in mesh.attributes["flow"].data] == [(7, 7, 7), (0, 0, 0), (0, 0, 0)]
        assert api.status(B)["bytes"] == 584 + 3 * (4 * (11 + 7) + 1)
        return mesh

    snapshot = good().copy()
    cases = {"domain": "BAD_HEADER_OR_GENERATION", "late": "BAD_HEADER_OR_GENERATION",
             "overrun": "OUTPUT_OVERRUN", "nan": "NON_FINITE", "cpu_oom": "CPU_OOM",
             "readonly": "WORKER_EXIT 3221225477", "crash": "WORKER_EXIT 91"}
    cases.update(dict.fromkeys("stride offset access size count format overflow".split(), "BAD_OUTPUT_LAYOUT"))
    for effect, reason in cases.items():
        old = api.status(B)
        node["qx_effect"] = "mesh_" + effect
        assert request(tree, ob) == (1, 2, 3)
        status = api.status(B)
        assert reason in status["message"] and not status["pid"], status
        assert not evaluated(ob).attributes.get("flow") and not ob.data.attributes.get("flow")
        assert evaluated(ob).attributes["weight"].data[0].value == 2
        assert snapshot.vertices[0].co.x == 7 and snapshot.attributes["flow"].data[0].vector.z == 7
        assert api.status(A)["pid"] == other_pid
        good()
        assert api.status(B)["generation"] > old["generation"]
    bpy.data.meshes.remove(snapshot)
    # Changing only an effect ID cannot reinterpret a saved template.
    before = api.status(B)
    node["qx_effect"] = "recover"
    assert request(tree, ob) == (1, 2, 3)
    assert api.status(B)["requests"] == before["requests"]
    good()
    bpy.data.objects.remove(ob, do_unlink=True)
    large, tree, inp, out = make(10000)
    node = ext(tree, B, "mesh_recover", 0)
    node.source = bpy.data.texts.new("Over budget")
    node.source.write("@P += 1;")
    node.inputs["Bindings"].default_value = ",".join(f"v@col{i}" for i in range(8))
    chain(tree, inp, node, out)
    before = api.status(B)
    assert coords(large) == (1, 2, 3)
    status = api.status(B)
    assert status["message"] == "mesh_recover BUDGET_EXCEEDED" and status["requests"] == before["requests"]
    assert status["pid"] == before["pid"] and api.status(A)["pid"] == other_pid
    node.inputs["Bindings"].default_value = ""
    assert coords(large) == (7, 7, 7)
    bpy.data.objects.remove(large, do_unlink=True)
    log("MeshBatch faults PASS", len(cases), "layout, mask, rollback, recovery and budget")


def wrangle():
    install("qx_wrangle")
    key = "qx_wrangle@0.1.0"
    ob, tree, inp, out = make()
    node = ext(tree, key, "mesh_wrangle", 3)
    node.inputs["Bindings"].default_value = "f@weight"
    text = bpy.data.texts.new("program")
    text.use_fake_user = False
    node.source = text
    assert text.users == 1
    chain(tree, inp, node, out)
    program = "@P.x += @weight * @offset.x;\n@weight = @ptnum + 5;"
    text.from_string(program)
    log("program", coords(ob), api.status(key))
    assert coords(ob) == (7, 2, 3)
    assert [v.value for v in evaluated(ob).attributes["weight"].data] == [5, 6, 7]
    assert api.status(key)["compilations"] == 1
    node.inputs["Offset"].default_value.x = 2
    assert coords(ob) == (5, 2, 3) and api.status(key)["compilations"] == 1
    text.from_string("@P.x += 10;")
    log("from_string", coords(ob), api.status(key))
    assert coords(ob) == (11, 12, 13)
    text.write("\n@P.x += 3;")
    log("write", coords(ob), api.status(key))
    assert coords(ob) == (14, 15, 16)
    text.from_string(program)
    assert coords(ob) == (5, 2, 3) and api.status(key)["compilations"] == 3
    second = ext(tree, key, "mesh_wrangle", 1)
    second.source = text
    second.inputs["Bindings"].default_value = "f@weight"
    chain(tree, node, second, out)
    log("two instances", coords(ob), api.status(key))
    assert text.users == 2 and coords(ob) == (10, 8, 10)
    assert api.status(key)["compilations"] == 3
    second.source = None
    assert text.users == 1
    tree.nodes.remove(second)
    chain(tree, node, out)
    text.clear()
    log("clear", coords(ob), api.status(key))
    assert coords(ob) == (1, 2, 3) and "INVALID_PROGRAM" in api.status(key)["message"]
    text.from_string("@P.x+=1;" * 65)
    assert coords(ob) == (66, 67, 68)
    for invalid in ("@unknown = 2;", "@P.x = 1 / 0;", "__import__('os');", "@P.x+=1;" * 513):
        text.from_string(invalid)
        assert coords(ob) == (1, 2, 3) and not api.status(key)["pid"]
    text.from_string("@P.x += @ptnum; @result = @P.x * 3;")
    node.inputs["Bindings"].default_value = "f@result"
    assert coords(ob) == (1, 3, 5)
    assert [v.value for v in evaluated(ob).attributes["result"].data] == [3, 9, 15]
    assert not ob.data.attributes.get("result")
    path = str(profile.parent / "wrangle.blend")
    ob_name, node_name = ob.name, node.name
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path, use_scripts=True)
    ob = bpy.data.objects[ob_name]
    node = ob.modifiers[0].node_group.nodes[node_name]
    assert node.source.users == 1 and coords(ob) == (1, 3, 5)
    node.source.from_string("@P.x -= 1;")
    assert coords(ob) == (0, 1, 2)
    log("Wrangle PASS", api.status(key))


def user_entry():
    key = "qx_wrangle@0.1.0"

    def bound():
        obj = bpy.data.objects["wrangle_ui"]
        return obj, obj.modifiers[0].node_group.nodes["User"]

    ob, tree, inp, out = make()
    ob.name = "wrangle_ui"
    bpy.context.view_layer.objects.active = ob
    area = next(a for a in bpy.context.screen.areas if a.type == "VIEW_3D")
    previous = area.type
    area.type = 'NODE_EDITOR'
    area.ui_type = 'GeometryNodeTree'
    space = area.spaces.active
    space.pin = True
    space.node_tree = tree
    with bpy.context.temp_override(area=area):
        assert bpy.ops.node.qcycles_add(package=key, effect="mesh_wrangle") == {'FINISHED'}
    node = tree.nodes.active
    node.name = "User"
    node.inputs["Bindings"].default_value = "f@weight,v@flow"
    chain(tree, inp, node, out)
    text = bpy.data.texts.new("editor")
    text.from_string("@P.x += 1;")
    node.source = text
    assert coords(ob) == (2, 3, 4)
    area.type = 'TEXT_EDITOR'
    area.spaces.active.text = text
    text.cursor_set(0, character=len(text.as_string()))
    region = next(reg for reg in area.regions if reg.type == "WINDOW")
    with bpy.context.temp_override(area=area, region=region):
        assert bpy.ops.text.insert(text="\n@P.x += 2;") == {'FINISHED'}
    log("editor", text.as_string(), coords(ob))
    assert coords(ob) == (4, 5, 6)
    area.type = previous
    bpy.ops.ed.undo_push(message="Initial state")
    bpy.ops.ed.undo_push(message="Text A")
    other = bpy.data.texts.new("replacement")
    other.from_string("@P.x += 5;")
    node.source = other
    node.inputs["Bindings"].default_value = "v@flow"
    assert coords(ob) == (6, 7, 8)
    bpy.ops.ed.undo_push(message="Text B")
    assert bpy.ops.ed.undo() == {'FINISHED'}
    ob, node = bound()
    assert node.source.name == "editor" and coords(ob) == (4, 5, 6)
    assert node.qx_mesh_domain == 1 and node.inputs["Bindings"].default_value == "f@weight,v@flow"
    assert bpy.ops.ed.redo() == {'FINISHED'}
    ob, node = bound()
    assert node.source.name == "replacement" and coords(ob) == (6, 7, 8)
    assert node.qx_mesh_domain == 1 and node.inputs["Bindings"].default_value == "v@flow"
    log("undo/redo PASS")

def denied():
    import _bpy
    import addon_utils
    import sys
    import zipfile

    prefs = bpy.context.preferences
    extensions = prefs.extensions
    owner = "bl_ext.user_default.qx_wrangle"
    key = "qx_wrangle@0.1.0"
    ordinary = "bl_ext.user_default.qx_ordinary"
    autoexec = bpy.app.autoexec
    assert not api.is_trusted() and "node_trust_v1" in api.FEATURES
    assert autoexec == ("--enable-autoexec" in sys.argv)
    # An unrelated add-on may also have a file named nodes.json.
    archive = profile.parent / "qx_ordinary.zip"
    with zipfile.ZipFile(base / "qx_wrangle.zip") as example, zipfile.ZipFile(archive, "w") as out:
        manifest = example.read("blender_manifest.toml").replace(b"qx_wrangle", b"qx_ordinary")
        out.writestr("blender_manifest.toml", manifest)
        out.writestr("__init__.py", "def register(): pass\ndef unregister(): pass\n")
        out.writestr("nodes.json", '{"nodes": []}')
    install_files = bpy.ops.extensions.package_install_files
    for path in (archive, base / "qx_wrangle.zip"):
        assert install_files(filepath=str(path), repo=repo.module, enable_on_install=True) == {'FINISHED'}
    assert addon_utils.check(ordinary) == (True, True)
    assert owner not in sys.modules and not api.packages() and owner not in prefs.addons
    (name, meta, package), = api._installed()
    assert name == owner and package is None and meta["description"] and meta["author"]
    for expanded in (True, False):
        assert bpy.ops.preferences.addon_expand(module=owner) == {'FINISHED'}
        assert next(api._installed())[1]["show_expanded"] == expanded
        assert owner not in sys.modules and not api.packages() and owner not in prefs.addons
    errors = []
    assert addon_utils.enable(owner, default_set=True, handle_error=errors.append) is None
    assert len(errors) == 1 and owner not in sys.modules and owner not in prefs.addons
    root = Path(repo.directory) / "qx_wrangle"
    try:
        api.register_node_module(owner, root / "__init__.py")
        raise AssertionError("untrusted registration")
    except ValueError as exc:
        assert "NODE_EXTENSIONS_DISABLED" in str(exc)
    assert not _bpy._qx_install(key, str(root / "worker.exe"), "",
                                [("offset", 0, 0, False, False)], 0, 1)
    extensions.use_node_extensions = True
    assert api.is_trusted() and not api.packages() and bpy.app.autoexec == autoexec
    assert bpy.ops.preferences.addon_enable(module=owner) == {'FINISHED'}
    install("qx_demo")
    assert bpy.ops.preferences.addon_disable(module="bl_ext.user_default.qx_demo") == {'FINISHED'}
    ob, tree, inp, out = make()
    node = ext(tree, key, "mesh_wrangle", 1)
    node.source = bpy.data.texts.new("Program")
    node.source.from_string("@P.x += 1;")
    chain(tree, inp, node, out)
    assert coords(ob) == (2, 3, 4)
    pid = api.status(key)["pid"]
    assert pid and addon_utils.check(owner) == (True, True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.OpenProcess(0x100000, False, pid))  # SYNCHRONIZE
    assert handle.value
    extensions.use_node_extensions = False
    assert kernel.WaitForSingleObject(handle, 3000) == 0
    kernel.CloseHandle(handle)
    assert not api.packages() and not api.status(key)["pid"] and bpy.app.autoexec == autoexec
    assert addon_utils.check(owner) == (True, False) and addon_utils.check(ordinary) == (True, True)
    assert request(tree, ob) == (1, 2, 3)
    path = str(profile.parent / "trust.blend")
    assert bpy.ops.wm.save_as_mainfile(filepath=path) == {'FINISHED'}
    assert bpy.ops.wm.open_mainfile(filepath=path, use_scripts=True) == {'FINISHED'}
    ob = bpy.data.objects["qx_object"]
    tree = ob.modifiers[0].node_group
    node = next(n for n in tree.nodes if n.get("qx_package") == key)
    assert node.source.as_string() == "@P.x += 1;" and len(tree.links) == 2
    assert not api.is_trusted() and coords(ob) == (1, 2, 3) and not api.status(key)["pid"]
    extensions.use_node_extensions = True
    assert [p["key"] for p in api.packages()] == [key]
    assert request(tree, ob) == (2, 3, 4) and api.status(key)["pid"]
    assert addon_utils.check(ordinary) == (True, True)
    extensions.use_node_extensions = False
    assert bpy.ops.wm.save_userpref() == {'FINISHED'}
    log("node trust PASS", "autoexec", autoexec)


def trust_restart():
    import addon_utils
    import sys
    owner = "bl_ext.user_default.qx_wrangle"
    expected = "--trust-on" in sys.argv
    assert api.is_trusted() == expected and addon_utils.check(owner) == (True, expected)
    assert (owner in sys.modules) == expected
    assert addon_utils.check("bl_ext.user_default.qx_ordinary") == (True, True)
    assert len(api.packages()) == int(expected) and not api.status("qx_wrangle@0.1.0")["pid"]
    if not expected:
        bpy.context.preferences.extensions.use_node_extensions = True
        assert addon_utils.check(owner) == (True, True)
        assert bpy.ops.wm.save_userpref() == {'FINISHED'}
    log("trust restart PASS", expected)


def helpers():
    assert {"worker_children_v1", "worker_memory_v1"}.issubset(api.FEATURES)
    for package in ("qx_demo", "qx_fault", "qx_helpers", "qx_memory"):
        install(package)
    key = "qx_helpers@0.1.0"
    ob, tree, inp, out = make()
    other = ext(tree, A, "point_offset", 2)
    blocked = ext(tree, B, "no_child", 1)
    chain(tree, inp, other, blocked, out)
    assert coords(ob) == (4, 5, 6) and api.status(B)["message"] == "no_child OK"
    pid = api.status(A)["pid"]
    large_key = "qx_memory@0.1.0"
    limits = {p["key"]: (p["worker_memory_mb"], p["budget_mb"]) for p in api.packages()}
    assert limits[B] == (512, 1) and limits[key] == (96, 256) and limits[large_key] == (8192, 1)
    assert "optional_timeout_v1" in api.FEATURES
    deadlines = {p["key"]: p["timeout_ms"] for p in api.packages()}
    assert deadlines[A] == deadlines[large_key] == 0 and deadlines[B] == 1200
    large = ext(tree, large_key, "long_task", 1)
    chain(tree, other, large, out)
    start = time.perf_counter()
    assert request(tree, ob) == (4, 5, 6), api.status(large_key)
    elapsed = time.perf_counter() - start
    assert elapsed > 5
    timer = threading.Timer(0.2, api.cancel, (large_key,))
    timer.start()
    start = time.perf_counter()
    assert request(tree, ob) == (1, 2, 3)
    timer.join()
    assert time.perf_counter() - start < 3 and api.status(large_key)["message"] == "long_task CANCELLED"
    log("optional timeout PASS", round(elapsed, 3), "seconds, cancel detected")
    large["qx_effect"] = "large_commit"
    assert request(tree, ob) == (4, 5, 6), api.status(large_key)
    large_pid = api.status(large_key)["pid"]
    node = ext(tree, key, "child_memory", 4)
    chain(tree, large, node, out)
    assert request(tree, ob) == (8, 9, 10), api.status(key)
    before = api.status(key)["generation"]
    node["qx_effect"] = "group_oom"
    assert request(tree, ob) == (1, 2, 3)
    info = api.status(key)
    assert info["message"] == "group_oom CPU_OOM" and not info["pid"], info
    node["qx_effect"] = "child_memory"
    assert request(tree, ob) == (8, 9, 10) and api.status(key)["generation"] > before
    assert api.status(A)["pid"] == pid and api.status(large_key)["pid"] == large_pid
    log("worker memory PASS", limits, "513 MiB commit, child 56 MiB, group OOM, recovery")
    chain(tree, other, node, out)
    node["qx_effect"] = "helper_crash"
    assert request(tree, ob) == (1, 2, 3)
    info = api.status(key)
    assert "HELPER_ABORT" in info["message"] and not info["pid"], info
    kernel.OpenProcess.restype = ctypes.c_void_p
    for fault, error in (("crash", "WORKER_EXIT 91"), ("hang", "TIMEOUT"),
                         ("cancel", "CANCELLED"), ("idle", None), ("disable", None)):
        node["qx_effect"] = "helper_idle" if fault == "idle" else "helper"
        assert request(tree, ob) == (7, 8, 9), api.status(key)
        live = api.status(key)
        assert live["generation"] > info["generation"] and live["pid"] not in (pid, 0)
        helper_pid = live["compilations"]
        assert helper_pid not in (0, live["pid"], pid, os.getpid())
        child = ctypes.c_void_p(kernel.OpenProcess(0x100000, False, helper_pid))
        assert child and kernel.WaitForSingleObject(child, 0) == 258
        try:
            if fault == "idle":
                info = live
            elif fault == "disable":
                assert bpy.ops.preferences.addon_disable(module="bl_ext.user_default.qx_helpers") == {"FINISHED"}
            else:
                node["qx_effect"] = "hang" if fault == "cancel" else fault
                if fault == "cancel":
                    timer = threading.Timer(0.15, api.cancel, (key,))
                    timer.start()
                assert request(tree, ob) == (1, 2, 3)
                if fault == "cancel":
                    timer.join()
                info = api.status(key)
                assert error in info["message"] and not info["pid"], info
            assert kernel.WaitForSingleObject(child, 1500) == 0, (fault, helper_pid)
        finally:
            kernel.CloseHandle(child)
        assert api.status(A)["pid"] == pid
        log("helper reclaimed", fault, live["pid"], helper_pid)
    chain(tree, other, out)
    assert request(tree, ob) == (3, 4, 5) and api.status(A)["pid"] == pid
    log("helper job PASS", pid)


def validation():
    root = profile.parent / "descriptor"
    root.mkdir()
    init = root / "__init__.py"
    init.touch()
    # Preflight only. No invalid test binary may be launched.
    (root / "worker.exe").touch()
    spec = dict(id="invalid", version="0.1.0", protocol=1, platform="windows-x64",
                worker="worker.exe", dependencies={}, timeout_ms=500,
                budget_mb=2, nodes=[dict(id="test", label="Test", template="mesh_point")])
    for changes in (dict(protocol=2), dict(nodes=spec["nodes"] * 2), dict(worker="../worker.exe"),
                    *(dict(timeout_ms=value) for value in (True, -1, 1.5, "500", None, 2**31)),
                    *(dict(worker_memory_mb=value) for value in (True, 0, -1, 1.5, "1024", None, 2**31, 2**64)),
                    *(dict(max_children=value) for value in (True, -1, 2**31, 1.5, None)),
                    dict(dependencies={"qx_test_missing": "99.0.0"}), dict(budget_mb=2**31),
                    dict(translations={"zh_HANS": {"Other": "Test"}}),
                    dict(translations={"zh_HANS": {"diagnostic:": "Empty"}}),
                    dict(translations={"zh_HANS": {"diagnostic:Unsafe": "bad\ntext"}}),
                    dict(translations={"zh_HANS": {"diagnostic:Unsafe": "x" * 256}}),
                    dict(translations={"zh_HANS": {"Test": "../Other"}}),
                    dict(translations={"zh_HANS": {"Test": "a" * 64}}),
                    dict(translations={"zh_HANS": {"Test": "a\nb"}}),
                    dict(translations={"../bad": {"Test": "Label"}}),
                    dict(menu_label="../Root"), dict(menu_label=""), dict(menu_label="Tools/Bad"),
                    *(dict(nodes=[dict(spec["nodes"][0], submenu=path)])
                      for path in ([".."], [""], "root", ["a"] * 5, ["/"], ["a\\b"])),
                    dict(nodes=[dict(spec["nodes"][0], root=True)]),
                    *(dict(nodes=[dict(spec["nodes"][0], **options)]) for options in (
                        dict(compute="gpu"), dict(gizmo="translate"), dict(template="color"),
                        dict(template="layers", compute="cpu"),
                        dict(template="layers", compute="cpu", gpu_compositor="stage", gizmo="translate"),
                        dict(template="color", compute="cpu"),
                        dict(template="color", compute="maybe", gpu_compositor="stage"),
                        dict(template="color", compute="cpu", gpu_compositor="always"),
                        dict(template="color", compute="cpu", gpu_compositor="stage", gizmo="draw"))),
                    dict(extra="unrecognized"), dict(nodes=[dict(spec["nodes"][0], template="bad")])):
        (root / "nodes.json").write_text(json.dumps(spec | changes))
        try:
            api.register_node_module("invalid", str(init))
        except (ValueError, OSError):
            pass
        else:
            raise AssertionError(changes)
        assert not api.packages()
    # Capacity is policy. This registration fixture never starts the dummy worker.
    spec.update(budget_mb=2048, max_children=9,
                nodes=[dict(id=f"example_{i}", label=f"Example {i}", template="mesh_point") for i in range(69)])
    (root / "nodes.json").write_text(json.dumps(spec))
    api.register_node_module("invalid", str(init))
    package, = api.packages()
    assert len(package["nodes"]) == 69 and not api.status(package["key"])["pid"]
    api.unregister_node_module("invalid")
    log("descriptor PASS")



def frames(mesh_batch=False, cycles=None):
    install("qx_wrangle")
    key = "qx_wrangle@0.1.0"
    ob, tree, inp, out = make()
    effect = "mesh_wrangle"
    node = ext(tree, key, effect, 1)
    program = "@P.x += @offset.x;"
    if mesh_batch:
        node.inputs["Bindings"].default_value = "f@weight,v@flow"
        program += " @weight = @P.x; @flow = @P;"
    node.source = bpy.data.texts.new("animated")
    node.source.from_string(program)

    def check_bake(obj, frame):
        assert coords(obj)[0] == frame - 1
        if mesh_batch:
            mesh = evaluated(obj)
            assert mesh.attributes["weight"].data[0].value == frame - 1
            assert tuple(mesh.attributes["flow"].data[0].vector) == (frame - 1, 0, 0)

    chain(tree, inp, node, out)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 3
    scene.render.resolution_percentage = 100
    scene.render.resolution_x = scene.render.resolution_y = 16
    scene.render.image_settings.file_format = 'PNG'
    for frame, value in enumerate((-1, 0, 1), 1):
        socket = node.inputs["Offset"]
        socket.default_value.x = value
        socket.keyframe_insert("default_value", frame=frame)
    scene.frame_set(1)
    assert coords(ob) == (0, 1, 2)
    if cycles:
        install("qx_layers")
        cycles["live"](scene, ob, node, program, profile.parent)
    observed = []
    samples = []

    class Probe(bpy.types.RenderEngine):
        bl_idname = "QX_RENDER_TEST"
        bl_label = "QCycles frame order probe"

        def render(self, depsgraph):
            if probe_samples:
                for frame, fraction in ((1, 0.5), (3, 0.0), (1, 0.5), (2, 0.0)):
                    self.frame_set(frame, fraction)
                    mesh = depsgraph.objects["qx_object"].data
                    info = api.status(key)
                    samples.append((mesh.vertices[0].co.x, info["requests"], info["geometry_hits"],
                                    info["input_bytes_total"], info["output_bytes_total"]))
            obj = depsgraph.objects["qx_object"]
            value = obj.data.vertices[0].co.x
            observed.append((depsgraph.scene_eval.frame_current, value, api.status(key)["message"]))
            result = self.begin_result(0, 0, 16, 16)
            result.layers[0].passes["Combined"].rect = [(value / 4, 0.0, 0.0, 1.0)] * 256
            self.end_result(result)

    previous = scene.render.engine
    bpy.utils.register_class(Probe)
    try:
        scene.render.engine = Probe.bl_idname
        # Seed a fresh epoch from the viewport. The render graph must be able to reuse it,
        # solve a missing subframe and return to it without another Worker request.
        api.cancel(key)
        scene.frame_set(2)
        assert coords(ob)[0] == 1
        seeded = api.status(key)
        probe_samples = True
        assert bpy.ops.render.render() == {'FINISHED'}
        probe_samples = False
        log("motion samples", samples)
        assert len(samples) == 4 and 0 < samples[0][0] < 1 and samples[1][0] == 2, samples
        assert samples[0][0] == samples[2][0] and samples[3][0] == 1, samples
        assert samples[0][2] > seeded["geometry_hits"], (seeded, samples)
        assert samples[0][1] == seeded["requests"] + 1, (seeded, samples)
        assert samples[1][1] == samples[0][1] + 1, samples
        for prev, cur in zip(samples[1:], samples[2:]):
            assert cur[1] == prev[1] and cur[2] == prev[2] + 1 and cur[3:] == prev[3:], samples
        assert scene.frame_current == 2 and scene.frame_subframe == 0
        # Same frame and same byte length with different source, then changed input positions.
        observed.clear()
        node.source.from_string(program.replace("+=", "-="))
        scene.frame_set(1)
        assert bpy.ops.render.render() == {'FINISHED'}
        node.source.from_string(program)
        ob.data.vertices[0].co.x = 1.25
        ob.data.update()
        assert bpy.ops.render.render() == {'FINISHED'}
        assert [item[1] for item in observed] == [2, 0.25], observed
        ob.data.vertices[0].co.x = 1
        ob.data.update()
        log("live geometry cache and subframes PASS")
        # Render edits at the same time through real undo and redo. Reacquire all IDs
        # and node references after each undo instead of keeping evaluated RNA alive.
        node_name, out_name = node.name, out.name
        bpy.ops.ed.undo_push(message="Initial live geometry")
        bpy.ops.ed.undo_push(message="Original positions")
        ob.data.vertices[0].co.x = 1.5
        ob.data.update()
        bpy.ops.ed.undo_push(message="Changed positions")
        for action, expected in ((None, 0.5), (bpy.ops.ed.undo, 0), (bpy.ops.ed.redo, 0.5),
                                 (bpy.ops.ed.undo, 0)):
            if action is not None:
                assert action() == {'FINISHED'}
            scene = bpy.context.scene
            ob = scene.objects["qx_object"]
            tree = ob.modifiers[0].node_group
            node, out = tree.nodes[node_name], tree.nodes[out_name]
            assert bpy.ops.render.render() == {'FINISHED'}
            assert observed[-1][:2] == (1, expected), observed
        log("render after geometry undo/redo PASS")
        observed.clear()
        scene.render.filepath = str(profile.parent / "valid_")
        assert bpy.ops.render.render(animation=True) == {'FINISHED'}
        log("render", observed)
        assert observed == [(i, i - 1, effect + " OK") for i in range(1, 4)]
        paths = list(profile.parent.glob("valid_*.png"))
        assert len(paths) == 3 and len({p.read_bytes() for p in paths}) == 3
        observed.clear()
        scene.render.filepath = str(profile.parent / "fail_")
        node.source.from_string("@P.x += 1 / @offset.x;")
        try:
            result = bpy.ops.render.render(animation=True)
            assert result == {'CANCELLED'}
        except RuntimeError as error:
            assert "QCycles solve failed on frame 2" in str(error), error
        log("failed render", observed)
        assert [item[0] for item in observed] == [1]
        assert [p.name for p in profile.parent.glob("fail_*.png")] == ["fail_0001.png"]
        log("animation PASS")
    finally:
        scene.render.engine = previous
        bpy.utils.unregister_class(Probe)
    scene.frame_set(1)
    bpy.context.view_layer.objects.active = ob
    mod = ob.modifiers[0]
    bake_node = tree.nodes.new("GeometryNodeBake")
    if not bake_node.bake_items:
        bake_node.bake_items.new('GEOMETRY', "Geometry")
    chain(tree, node, bake_node, out)
    bpy.context.view_layer.update()
    bake = next(b for b in mod.bakes if b.node == bake_node)
    bake.bake_mode = 'ANIMATION'
    mod.bake_target = 'PACKED'
    args = dict(session_uid=ob.session_uid, modifier_name=mod.name, bake_id=bake.bake_id)
    try:
        result = bpy.ops.object.geometry_node_bake_single(**args)
        assert result == {'CANCELLED'}
    except RuntimeError as error:
        assert "QCycles solve failed on bake frame 2" in str(error), error
    node.source.from_string(program)
    assert bpy.ops.object.geometry_node_bake_single(**args) == {'FINISHED'}
    node.source.from_string("@P.x += 100;")
    for f in (3, 1, 2):
        scene.frame_set(f)
        log("baked", f, coords(ob))
        check_bake(ob, f)
    try:
        result = bpy.ops.object.geometry_node_bake_single(**args)
        assert result == {'CANCELLED'}
    except RuntimeError as error:
        assert "new packed Bake" in str(error)
    path = str(profile.parent / "packed.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path, use_scripts=True)
    for f in (2, 3, 1):
        bpy.context.scene.frame_set(f)
        check_bake(bpy.data.objects["qx_object"], f)
    assert bpy.ops.preferences.addon_disable(module="bl_ext.user_default.qx_wrangle") == {'FINISHED'}
    bpy.ops.wm.open_mainfile(filepath=path, use_scripts=True)
    bpy.context.scene.frame_set(3)
    check_bake(bpy.data.objects["qx_object"], 3)
    assert not api.status(key)["pid"]
    log("packed Bake PASS")
    if cycles:
        cycles["baked"](bpy.context.scene, bpy.data.objects["qx_object"], profile.parent)
    if "--workbench" in __import__("sys").argv:
        scene = bpy.context.scene
        scene.render.engine = 'BLENDER_WORKBENCH'
        scene.render.filepath = str(profile.parent / "workbench_")
        assert bpy.ops.render.render(animation=True) == {'FINISHED'}
        assert len(list(profile.parent.glob("workbench_*.png"))) == 3
        log("Workbench animation PASS")



def stress():
    install("qx_demo")
    install("qx_fault")
    ob, tree, inp, out = make()
    a = ext(tree, A, "point_offset", 1)
    b = ext(tree, B, "recover", 2)
    chain(tree, inp, a, b, out)
    assert coords(ob)[0] == 4
    pid = api.status(A)["pid"]
    first = handles()
    snapshot = evaluated(ob).copy()
    for step in range(1000):
        b["qx_effect"] = "crash"
        assert request(tree, ob) == (1, 2, 3)
        assert api.status(B)["message"] == "crash WORKER_EXIT 91"
        assert api.status(A)["pid"] == pid and not api.status(B)["pid"]
        b["qx_effect"] = "recover"
        assert request(tree, ob) == (4, 5, 6)
        assert snapshot.vertices[0].co.x == 4
        if step % 100 == 99:
            log("restart", step + 1, handles())
    assert handles() <= first + 8
    log("1000 restarts PASS", first, handles())


def bench():
    assert not api.packages()
    for count in (100000, 1000000):
        ob, tree, inp, out = make(count)
        node = tree.nodes.new("GeometryNodeSetPosition")
        chain(tree, inp, node, out)
        samples = []
        for i in range(32):
            node.inputs["Offset"].default_value[0] = i
            start = time.perf_counter()
            assert coords(ob) == (1 + i, 2 + i, 3 + i)
            samples.append(1000 * (time.perf_counter() - start))
        log("bench", count, "native no extensions p50_ms", round(statistics.median(samples[2:]), 3))
        bpy.data.objects.remove(ob, do_unlink=True)
    started = time.perf_counter()
    install("qx_schema")
    log("schema install including ZIP and enable ms", round((time.perf_counter() - started) * 1000, 3))
    schema_key = "qx_schema@0.1.0"
    install("qx_demo")
    install("qx_wrangle")
    wrangle_key = "qx_wrangle@0.1.0"
    source = bpy.data.texts.new("Mesh benchmark")
    source.from_string("@flow = @ref_P + @offset; @P = @flow; @weight += @ptnum;")

    class Counters(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("faults", ctypes.c_uint32),
                    ("peak", ctypes.c_size_t), ("current", ctypes.c_size_t),
                    ("other", ctypes.c_size_t * 6)]

    def memory(pid):
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = ctypes.c_void_p(kernel.OpenProcess(0x0410, False, pid))
        assert handle
        try:
            stats = Counters()
            assert ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(stats), ctypes.sizeof(stats))
            return round(stats.peak / 1048576, 2)
        finally:
            kernel.CloseHandle(handle)

    for count in (100000, 1000000):
        ob, tree, inp, out = make(count)
        for label in ("native", "external", "schema", "wrangle"):
            if label == "wrangle":
                node = ext(tree, wrangle_key, "mesh_wrangle", 0)
                node.source = source
                node.inputs["Bindings"].default_value = "f@weight,v@flow,rv@P"
                tree.links.new(inp.outputs[0], node.inputs["Reference"])
            elif label == "schema":
                node = api.new(tree, schema_key, "offset")
            else:
                node = (tree.nodes.new("GeometryNodeSetPosition") if label == "native"
                        else ext(tree, A, "point_offset", 0))
            chain(tree, inp, node, out)
            samples = []
            for i in range(32):
                node.inputs["Offset"].default_value[0] = i
                start = time.perf_counter()
                assert coords(ob) == (1 + i, 2 + i, 3 + i)
                samples.append(1000 * (time.perf_counter() - start))
            ordered = sorted(samples[2:])
            info = api.status(wrangle_key if label == "wrangle" else schema_key if label == "schema" else A)
            if label == "native" and count == 100000:
                assert all(api.status(k)["requests"] == 0 for k in (A, schema_key, wrangle_key))
            if label == "schema":
                assert info["bytes"] == 3 * 72 + 12 + 24 * count, info
            if label == "wrangle":
                mesh = evaluated(ob)
                assert mesh.attributes["weight"].data[-1].value == count - 1
                assert tuple(mesh.attributes["flow"].data[0].vector) == (32, 0, 0)
                assert info["compilations"] == 1 and info["bytes"] == 584 + count * 69
            log("bench", count, label, "cold/p50/p95/max_ms",
                *(round(value, 3) for value in (samples[0], statistics.median(ordered),
                                               ordered[28], ordered[-1])),
                "peak_host_MiB", memory(os.getpid()),
                "peak_worker_MiB", memory(info["pid"]) if label != "native" else 0,
                "bytes", info["bytes"] if label != "native" else 0)
            tree.nodes.remove(node)
    # Two disjoint ranges fail, one near the end of range zero and another
    # at the beginning of range one. The first error in mesh order must win.
    ob, tree, inp, out = make(100000)
    node = ext(tree, wrangle_key, "mesh_wrangle", 1)
    node.inputs["Bindings"].default_value = "f@weight,v@flow"
    node.source = source
    chain(tree, inp, node, out)
    for _ in range(3):
        source.from_string("@flow = @ptnum; @weight = @ptnum;\n@P = 1 / ((@ptnum-24999)*(@ptnum-25000));")
        assert request(tree, ob) == (1, 2, 3)
        assert not evaluated(ob).attributes.get("flow")
        status = api.status(wrangle_key)
        assert "line 2, point 24999" in status["message"] and not status["pid"], status
        source.from_string("@P += @offset; @flow = @ptnum; @weight = @ptnum;")
        assert coords(ob) == (2, 3, 4)
        mesh = evaluated(ob)
        for i in (0, 24999, 25000, 49999, 50000, 74999, 75000, 99999):
            assert mesh.attributes["weight"].data[i].value == i
            assert tuple(mesh.attributes["flow"].data[i].vector) == (i, i, i)
    log("bench PASS", "deterministic mesh errors and writes")

def compositor(device, memory_only=False):
    install("qx_image")
    install("qx_fault")
    key = "qx_image@0.1.0"
    assert not api.status(key)["pid"]
    from bl_ui import space_node
    from types import SimpleNamespace

    # Execute real menu builders with a recording layout in background mode.
    events = []

    class Layout:
        def separator(self):
            events.append("separator")

        def row(self):
            return Layout()

        def context_string_set(self, name, path):
            assert name == "qx_path"
            self.path = path

        def menu(self, name, *, text, translate):
            assert name == "NODE_MT_qcycles" and not translate
            events.append((text, self.path))

        def operator(self, name, *, text, translate):
            assert name == "node.qcycles_add" and not translate
            events.append(text)
            return SimpleNamespace()

    space_node._qcycles_roots(Layout(), "CompositorNodeTree")
    assert events == ["separator", ("QCycles Color", key), ("QCycles qx_fault", B)], events
    for path, expected in (("", ["Gain", ("Channels", key + "/Channels"), "Pixel Marker", "GPU Gain"]),
                           ("/Channels", [("RGB", key + "/Channels/RGB")]),
                           ("/Channels/RGB", ["Invert RGB"]), ("/..", [])):
        events.clear()
        context = SimpleNamespace(qx_path=key + path, space_data=SimpleNamespace(tree_type="CompositorNodeTree"))
        space_node.NODE_MT_qcycles.draw(SimpleNamespace(layout=Layout()), context)
        assert events == expected, events
    log("menu hierarchy PASS")
    assert not any(k == key for k, _, _ in api._menus("GeometryNodeTree"))
    assert not list(api._menus("ShaderNodeTree"))
    tree = bpy.data.node_groups.new("Color test", "CompositorNodeTree")
    tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    out = tree.nodes.new("NodeGroupOutput")
    scene = bpy.context.scene
    scene.compositor_effects.new("QCycles").node_group = tree
    scene.render.resolution_percentage = 100
    scene.render.resolution_x, scene.render.resolution_y = 32, 16
    scene.render.use_compositing = True
    scene.render.compositor_device = device
    scene.render.image_settings.file_format = "OPEN_EXR"
    scene.render.image_settings.color_depth = "32"
    previous = scene.render.engine
    area = next(a for a in bpy.context.screen.areas if a.type == "VIEW_3D")
    area.type = 'NODE_EDITOR'
    area.ui_type = 'CompositorNodeTree'
    area.spaces.active.pin = True
    area.spaces.active.node_tree = tree
    with bpy.context.temp_override(area=area):
        assert bpy.ops.node.qcycles_add(package=key, effect="gain") == {'FINISHED'}
    gain = tree.nodes.active
    gain.name = "Gain"
    area.type = 'VIEW_3D'
    assert gain.bl_idname == "CompositorNodeQXExternal"
    assert [i.type for i in gain.inputs if i.enabled] == ['RGBA', 'VALUE']
    assert not gain.qx_translate
    assert gain.outputs[0].type == 'RGBA'
    try:
        api.new(tree, B, "recover")
    except ValueError:
        pass
    else:
        raise AssertionError("geometry in compositor")
    gain.inputs["Factor"].default_value = 2
    gain.inputs["Image"].default_value = (0.125, 0.25, 0.375, 1.0)
    tree.links.new(gain.outputs[0], out.inputs[0])
    layers = tree.nodes.new("CompositorNodeRLayers")
    layers.scene = scene

    class Pixels(bpy.types.RenderEngine):
        bl_idname = "QX_PIXEL_TEST"
        bl_label = "QCycles image probe"

        def render(self, depsgraph):
            result = self.begin_result(0, 0, 32, 16)
            result.layers[0].passes["Combined"].rect = [
                (i / 1024.0, 0.25, 0.125, 0.5) for i in range(512)]
            self.end_result(result)

    def render(name, expected=None):
        path = profile.parent / (name + ".exr")
        before = (path.stat().st_mtime_ns, path.read_bytes()) if expected and path.is_file() else None
        scene.render.filepath = str(path)
        tree.update_tag()
        try:
            result = bpy.ops.render.render(write_still=True)
        except RuntimeError as exc:
            if not expected or expected not in str(exc):
                raise
            result = {'CANCELLED'}
        log(name, result, api.status(key), api.status(B))
        if expected:
            assert result == {'CANCELLED'}
            if before:
                assert (path.stat().st_mtime_ns, path.read_bytes()) == before
            else:
                assert not path.exists()
            return
        assert path.is_file() and result == {'FINISHED'}
        image = bpy.data.images.load(str(path))
        assert tuple(image.size) == (32, 16)
        data = tuple(image.pixels)
        bpy.data.images.remove(image)
        log(name, data[:4], data[-4:])
        assert all(map(math.isfinite, data)), name
        return data

    bpy.utils.register_class(Pixels)
    try:
        scene.render.engine = Pixels.bl_idname
        if memory_only:
            import runpy
            module = runpy.run_path(str(Path(__file__).with_name("test_gpu_memory.py")))
            module["run"](tree, layers, out, gain, key, B, install, render, profile.parent)
            return
        data = render("constant")
        bpy.context.preferences.extensions.use_node_extensions = False
        render("constant", "Node extensions are disabled")
        assert not api.status(key)["pid"] and not api.packages()
        bpy.context.preferences.extensions.use_node_extensions = True
        assert render("constant") == data
        assert api.status(key)["bytes"] == 32 and api.status(key)["shape"] == "Single"
        assert [socket.inferred_structure_type for socket in gain.inputs if socket.enabled] == ["SINGLE", "SINGLE"]
        assert data[:4] == data[-4:] == (0.25, 0.5, 0.75, 1.0)
        import runpy
        runpy.run_path(str(Path(__file__).with_name("test_curve.py")))["run"](tree, gain, render)
        tree.links.new(layers.outputs["Image"], gain.inputs["Image"])
        data = render("pixels")
        status = api.status(key)
        assert status["bytes"] == 32 * 32 * 16 and status["shape"] == "Image"
        assert (status["width"], status["height"]) == (32, 16)
        assert status["gpu_staging"] == (device == "GPU"), status
        assert data[:4] == (0, 0.5, 0.25, 0.5) and data[-4:] == (511 / 512, 0.5, 0.25, 0.5)
        policy = runpy.run_path(str(Path(__file__).with_name("test_compositor_policy.py")))
        policy["run"](tree, device, key, B, layers, out, gain, render)
        pid = api.status(key)["pid"]
        source = tree.nodes.new("CompositorNodeImage")
        tree.links.new(source.outputs[0], gain.inputs[0])
        for width, height in ((1, 1), (1920, 1080), (3840, 2160)):
            image = bpy.data.images.new("shape", width, height, float_buffer=True)
            image.generated_color = (0.125, 0.25, 0.375, 1.0)
            source.image = image
            started = time.perf_counter()
            pixels = render("shape_" + str(width))
            if width == 1:
                # A single pixel on a larger canvas must not be broadcast as a constant.
                assert sum(pixels[3::4]) == 1 and pixels[-4:] == (0, 0, 0, 0)
            else:
                assert all(a == 1 for a in pixels[3::4])
            status = api.status(key)
            log("size", width, height, "render_ms", round((time.perf_counter() - started) * 1000, 2))
            assert status["shape"] == "Image" and (status["width"], status["height"]) == (width, height)
            assert status["bytes"] == width * height * 32
            assert status["pid"] == pid
            bpy.data.images.remove(image)
        # A 512 MiB staging budget handles UHD but rejects DCI before any dispatch.
        image = bpy.data.images.new("DCI", 4096, 2160, float_buffer=True)
        source.image = image
        before = api.status(key)["requests"]
        render("dci_budget", "BUDGET_EXCEEDED")
        assert api.status(key)["requests"] == before and api.status(key)["pid"] == pid
        bpy.data.images.remove(image)
        tree.nodes.remove(source)
        tree.links.new(layers.outputs["Image"], gain.inputs["Image"])
        invert = api.new(tree, key, "invert_rgb")
        tree.links.new(gain.outputs[0], invert.inputs[0])
        tree.links.new(invert.outputs[0], out.inputs[0])
        clean = render("inverted")
        assert clean[:4] == (0.5, 0, 0.25, 0.5) and clean[-4] == 0.5 - 511 / 512
        assert api.status(key)["pid"] == pid
        files = tree.nodes.new("CompositorNodeOutputFile")
        directory = profile.parent / "staged"
        files.directory = str(directory)
        item = files.file_output_items.new("RGBA", "staged")
        tree.links.new(layers.outputs["Image"], files.inputs[item.name])
        bad = api.new(tree, B, "image_shape")
        tree.links.new(invert.outputs[0], bad.inputs[0])
        tree.links.new(bad.outputs[0], out.inputs[0])
        cases = {"gpu_oom": "GPU_OOM", "cpu_oom": "CPU_OOM", "crash": "WORKER_EXIT",
                 "width": "BAD_HEADER_OR_GENERATION", "nan": "NON_FINITE", "overrun": "OUTPUT_OVERRUN"}
        cases.update(dict.fromkeys(("shape", "stride", "overflow", "format", "count"), "BAD_OUTPUT_LAYOUT"))
        for name, error in cases.items():
            bad["qx_effect"] = "image_" + name
            render(name, error)
            assert error in api.status(B)["message"] and not api.status(B)["pid"]
            assert not list(directory.glob("*"))
            assert api.status(key)["pid"] == pid
        tree.nodes.remove(bad)
        tree.links.new(invert.outputs[0], out.inputs[0])
        assert render("recovered") == clean
        assert any(p.is_file() for p in directory.rglob("*"))
        files.format.media_type = "DEEP_EXR"
        files.directory = str(profile.parent / "deep")
        render("deep_guard", "Direct Deep EXR output")
        assert not list((profile.parent / "deep").glob("*"))
        tree.nodes.remove(files)
        assert render("after_deep") == clean
    finally:
        scene.render.engine = previous
        bpy.utils.unregister_class(Pixels)
    path = str(profile.parent / "color.blend")
    assert bpy.ops.wm.save_as_mainfile(filepath=path) == {'FINISHED'}
    owner = "bl_ext.user_default.qx_image"
    assert bpy.ops.preferences.addon_disable(module=owner) == {'FINISHED'}
    assert bpy.ops.wm.open_mainfile(filepath=path) == {'FINISHED'}
    tree = bpy.data.node_groups["Color test"]
    gain = tree.nodes["Gain"]
    assert gain.inputs[1].default_value == 2 and gain.inputs[0].is_linked and gain.outputs[0].is_linked
    assert gain["qx_package"] == key and gain["qx_effect"] == "gain"
    marker = tree.nodes["Marker"]
    assert marker.qx_translate and marker.inputs[0].is_linked
    assert all(marker.inputs[s].enabled for s in ("X", "Y"))
    assert tuple(marker.inputs[s].default_value for s in ("X", "Y")) == (3, -2)
    assert bpy.ops.preferences.addon_enable(module=owner) == {'FINISHED'}
    log(device, "compositor PASS")


if not {"--denied", "--trust-on", "--trust-off"}.intersection(__import__("sys").argv):
    bpy.context.preferences.extensions.use_node_extensions = True
    assert api.is_trusted()

if {"--trust-on", "--trust-off"}.intersection(__import__("sys").argv):
    trust_restart()
elif {"--mesh-cycles", "--mesh-cycles-gpu"}.intersection(__import__("sys").argv):
    import runpy
    frames(mesh_batch=True, cycles=runpy.run_path(str(Path(__file__).with_name("test_cycles.py"))))
elif {"--layers", "--layers-hd", "--uhd"}.intersection(__import__("sys").argv):
    import runpy
    import sys
    device = "GPU" if "--gpu" in sys.argv else "CPU"
    script = "test_layers_hd.py" if "--layers-hd" in sys.argv else (
        "test_layers.py" if "--layers" in sys.argv else "test_uhd.py")
    runpy.run_path(str(Path(__file__).with_name(script)))["run"](device, install, profile.parent)
elif "--gpu-memory" in __import__("sys").argv:
    compositor("GPU", memory_only=True)
elif "--image" in __import__("sys").argv:
    compositor("CPU")
elif "--preview" in __import__("sys").argv:
    preview()
elif "--simulation" in __import__("sys").argv:
    import runpy
    runpy.run_path(str(Path(__file__).with_name("test_simulation.py")))["run"](
        install, make, coords, evaluated, chain, log, profile.parent)
elif "--zones" in __import__("sys").argv:
    zones()
elif "--private" in __import__("sys").argv:
    import runpy
    runpy.run_path(str(Path(__file__).with_name("test_private.py")))["run"](
        install, make, coords, handles, profile.parent)
elif "--chains" in __import__("sys").argv:
    import runpy
    import sys
    runpy.run_path(str(Path(__file__).with_name("test_chains.py")))["run"](
        "GPU" if "--gpu" in sys.argv else "CPU", install, make, coords, chain, profile.parent)
elif "--schema" in __import__("sys").argv:
    import runpy
    import sys
    runpy.run_path(str(Path(__file__).with_name("test_schema.py")))["run"](
        "GPU" if "--gpu" in sys.argv else "CPU", install, make, coords, profile.parent)
elif "--gpu" in __import__("sys").argv:
    compositor("GPU")
elif "--helpers" in __import__("sys").argv:
    helpers()
elif "--stress" in __import__("sys").argv:
    stress()
elif "--bench" in __import__("sys").argv:
    bench()
elif "--mesh-frame" in __import__("sys").argv:
    frames(mesh_batch=True)
elif "--frame" in __import__("sys").argv:
    frames()
elif "--denied" in __import__("sys").argv:
    denied()
else:
    validation()
    v0()
    wrangle()
    user_entry()
    import runpy
    runpy.run_path(str(Path(__file__).with_name("test_wrangle.py")))["run"](make, ext, chain, evaluated)
