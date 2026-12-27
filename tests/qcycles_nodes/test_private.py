# SPDX-License-Identifier: GPL-2.0-or-later
"""Bundle links carry only a scoped reference, never process handles or native pointers."""
import ctypes
import threading
import bpy


def run(install, make, coords, handles, directory):
    api = bpy.qcycles_nodes
    install("qx_private")
    install("qx_private_fault")
    key, fault = "qx_private@0.1.0", "qx_private_fault@0.1.0"
    ob, tree, inp, out = make()
    ob.name = "Private"
    native = tree.nodes.new("GeometryNodeSetPosition")
    native.inputs["Offset"].default_value = (2, 0, 0)
    tree.links.new(inp.outputs[0], native.inputs[0])
    last = native
    readers = []
    for i in range(2):
        reader = api.new(tree, fault, "read_samples")
        reader.name = "Reader" + str(i)
        readers.append(reader)
        store = tree.nodes.new("GeometryNodeStoreNamedAttribute")
        store.data_type = "FLOAT"
        store.domain = "POINT"
        store.inputs["Name"].default_value = "out" + str(i)
        tree.links.new(last.outputs[0], store.inputs[0])
        tree.links.new(reader.outputs[0], store.inputs["Value"])
        last = store
    tree.links.new(last.outputs[0], out.inputs[0])

    def check(a, b):
        assert coords(ob) == (3, 4, 5), api.status(fault)
        data = ob.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
        got = tuple(data.attributes["out" + str(i)].data[0].value for i in range(2))
        assert got == (a, b), (got, a, b, api.status(fault))

    def connect(node, i, valid):
        link = tree.links.new(node.outputs[0], readers[i].inputs[0])
        assert link.is_valid == valid, (node.name, link.is_valid)
        assert link.from_socket.type == link.to_socket.type == "BUNDLE"

    check(0, 0)
    other = api.new(tree, key, "make_samples")
    connect(other, 0, False)
    for effect in ("wrong_version", "wrong_type"):
        bad = api.new(tree, fault, effect)
        connect(bad, 1, False)
        check(0, 0)
        assert not any(api.status(k)["requests"] or api.status(k)["pid"] for k in (key, fault))
    print("QX private invalid type, version and package, no dispatch PASS", flush=True)
    source = api.new(tree, fault, "make_samples")
    source.name = "Source"
    connect(source, 0, True)
    check(3, 0)
    assert api.status(fault)["requests"] == 2, api.status(fault)
    connect(source, 1, True)
    before = api.status(fault)
    check(3, 3)
    status = api.status(fault)
    assert status["requests"] - before["requests"] == 3
    assert status["input_bytes_total"] - before["input_bytes_total"] == 3 * 144 + 4 + 64
    assert status["output_bytes_total"] - before["output_bytes_total"] == 32 + 8
    assert not api.status(key)["requests"]
    def worker_handles():
        kernel = ctypes.WinDLL("kernel32")
        kernel.OpenProcess.restype = ctypes.c_void_p
        process = ctypes.c_void_p(kernel.OpenProcess(0x0400, False, api.status(fault)["pid"]))
        assert process
        try:
            count = ctypes.c_ulong()
            assert kernel.GetProcessHandleCount(process, ctypes.byref(count))
            return count.value
        finally:
            kernel.CloseHandle(process)

    first = handles()
    worker_first = worker_handles()
    for n in range(100):
        source.inputs[0].default_value = 10 + n
        check(10 + n, 10 + n)
    assert handles() <= first + 4, (handles(), first)
    assert worker_handles() <= worker_first + 2, (worker_handles(), worker_first)
    source.mute = True
    before = api.status(fault)
    check(0, 0)
    assert api.status(fault)["requests"] == before["requests"]
    source.mute = False
    check(109, 109)
    print("QX private fan-out, 100 edits, native mute and lifetime PASS", flush=True)

    for node, effect, error in ((source, "bad_ticket", "BAD_RESOURCE_TICKET"),
                                (source, "oversized_ticket", "RESOURCE_BUDGET_EXCEEDED"),
                                (readers[0], "crash_read", "WORKER_EXIT"),
                                (readers[1], "hang_read", "CANCELLED")):
        original = node["qx_effect"]
        before = api.status(fault)
        node["qx_effect"] = effect
        tree.update_tag()
        if effect == "hang_read":
            timer = threading.Timer(0.15, api.cancel, (fault,))
            timer.start()
        assert coords(ob) == (1, 2, 3)
        if effect == "hang_read":
            timer.join()
        info = api.status(fault)
        assert not info["pid"] and not info["idle_bytes"] and error in info["message"], info
        node["qx_effect"] = original
        tree.update_tag()
        check(109, 109)
        assert api.status(fault)["generation"] > before["generation"]
    print("QX private ticket, budget, crash, cancellation and restart PASS", flush=True)

    def restore():
        nonlocal tree, ob, source, readers
        ob = bpy.data.objects["Private"]
        tree = ob.modifiers[0].node_group
        source = tree.nodes["Source"]
        readers = [tree.nodes["Reader" + str(i)] for i in range(2)]

    bpy.ops.ed.undo_push(message="Start")
    bpy.ops.ed.undo_push(message="Valid")
    connect(other, 0, False)
    check(0, 109)
    bpy.ops.ed.undo_push(message="Invalid")
    assert bpy.ops.ed.undo() == {"FINISHED"}
    restore()
    check(109, 109)
    assert bpy.ops.ed.redo() == {"FINISHED"}
    restore()
    check(0, 109)

    # Node copy uses Blender's own blend buffer inside the isolated temp directory.
    area = next(a for a in bpy.context.screen.areas if a.type == "VIEW_3D")
    area.type = "NODE_EDITOR"
    area.ui_type = "GeometryNodeTree"
    area.spaces.active.pin = True
    area.spaces.active.node_tree = tree
    originals = {n.name for n in tree.nodes}
    for n in tree.nodes:
        n.select = n.bl_idname == "GeometryNodeQXExternal"
    with bpy.context.temp_override(area=area, region=next(r for r in area.regions if r.type == "WINDOW")):
        assert bpy.ops.node.clipboard_copy() == {"FINISHED"}
        assert bpy.ops.node.clipboard_paste() == {"FINISHED"}
    copies = [n for n in tree.nodes if n.name not in originals]
    links = [link for link in tree.links if link.to_node in copies]
    assert sorted(link.is_valid for link in links) == [False, True], links
    for n in copies:
        tree.nodes.remove(n)
    area.type = "VIEW_3D"
    check(0, 109)
    print("QX private native clipboard PASS", flush=True)

    path = str(directory / "private.blend")
    count = len(tree.links)
    bpy.ops.wm.save_as_mainfile(filepath=path)
    owner = "bl_ext.user_default.qx_private_fault"
    assert bpy.ops.preferences.addon_disable(module=owner) == {"FINISHED"}
    bpy.ops.wm.open_mainfile(filepath=path, use_scripts=True)
    restore()
    assert len(tree.links) == count and all(not n.inputs[0].links[0].is_valid for n in readers)
    check(0, 0)
    assert not api.status(key)["pid"]
    bpy.ops.wm.save_as_mainfile(filepath=path)
    assert bpy.ops.preferences.addon_enable(module=owner) == {"FINISHED"}
    api._invalidate()  # Run the deferred host timer in this background test.
    assert [n.inputs[0].links[0].is_valid for n in readers] == [False, True]
    check(0, 109)
    bpy.ops.wm.open_mainfile(filepath=path, use_scripts=True)
    restore()
    check(0, 109)
    assert not api.status(key)["requests"]
    print("QX private undo, redo, missing package, reopen, re-enable PASS", flush=True)
    # The distributable package and the test package must coexist without sharing a Worker.
    other = next(n for n in tree.nodes if n.get("qx_package") == key)
    read = api.new(tree, key, "read_samples")
    tree.links.new(other.outputs[0], read.inputs[0])
    store = readers[0].outputs[0].links[0].to_node
    tree.links.new(read.outputs[0], store.inputs["Value"])
    check(3, 109)
    assert api.status(key)["pid"] not in (0, api.status(fault)["pid"])
    print("QX private independent packages PASS", flush=True)
