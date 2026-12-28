# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Simulation/Repeat zones, package faults and packed native history."""
import math
import threading
import bpy


def run(install, make, coords, evaluated, chain, log, directory):
    api = bpy.qcycles_nodes
    key = "qx_schema@0.1.0"
    assert "simulation_zone_v1" in api.FEATURES
    install("qx_schema")
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 18
    scene.render.fps = 24

    def zone(tree, kind="Simulation"):
        entry = tree.nodes.new("GeometryNode" + kind + "Input")
        end = tree.nodes.new("GeometryNode" + kind + "Output")
        assert entry.pair_with_output(end)
        return entry, end

    def solver(tree, mode, rate, dt=None):
        node = api.new(tree, key, "sim_" + mode)
        node.inputs[1].default_value = rate
        if dt is not None:
            tree.links.new(dt, node.inputs[2])
        return node

    def check(obj, frame, x):
        if frame is not None:
            scene.frame_set(frame)
        result = coords(obj)
        assert all(math.isclose(v, x + i, abs_tol=1e-4) for i, v in enumerate(result)), (
            scene.frame_current, result, x, api.status(key))
        return evaluated(obj).vertices[0].co.copy()

    # A group and two independent zones in the same modifier. Feed both through
    # a downstream fault, without editing any node between failure and the next frame.
    ob, tree, inp, out = make()
    sub = bpy.data.node_groups.new("Nested step", "GeometryNodeTree")
    for side in ("INPUT", "OUTPUT"):
        sub.interface.new_socket(name="State", in_out=side, socket_type="NodeSocketGeometry")
    sub.interface.new_socket(name="Seconds", in_out="INPUT", socket_type="NodeSocketFloat")
    left = sub.nodes.new("NodeGroupInput")
    inner = solver(sub, "step", 24, left.outputs[1])
    chain(sub, left, inner, sub.nodes.new("NodeGroupOutput"))
    a, end = zone(tree)
    b, end2 = zone(tree)
    nested = tree.nodes.new("GeometryNodeGroup")
    nested.node_tree = sub
    tree.links.new(inp.outputs[0], a.inputs["Geometry"])
    tree.links.new(a.outputs["Geometry"], nested.inputs[0])
    tree.links.new(a.outputs["Delta Time"], nested.inputs[1])
    tree.links.new(nested.outputs[0], end.inputs["Geometry"])
    # Use a live, non-feedback input from the first zone in the second.
    statistic = tree.nodes.new("GeometryNodeAttributeStatistic")
    split = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(tree.nodes.new("GeometryNodeInputPosition").outputs[0], split.inputs[0])
    tree.links.new(split.outputs[0], statistic.inputs["Attribute"])
    tree.links.new(end.outputs[0], statistic.inputs["Geometry"])
    tree.links.new(inp.outputs[0], b.inputs["Geometry"])
    second = solver(tree, "step", 0, b.outputs["Delta Time"])
    tree.links.new(statistic.outputs["Min"], second.inputs[1])
    tree.links.new(b.outputs["Geometry"], second.inputs[0])
    tree.links.new(second.outputs[0], end2.inputs["Geometry"])
    guard = solver(tree, "full", 0)
    chain(tree, end2, guard, out)
    fault = guard.inputs[3]
    errors = ["NON_FINITE", "CPU_OOM", "GPU_OOM", "WORKER_EXIT", "CANCELLED"]
    for frame in range(1, 13):
        fault.default_value = frame // 2 if 2 <= frame <= 10 and frame % 2 == 0 else 0
        fault.keyframe_insert("default_value", frame=frame)
    check(ob, 1, 1)
    expected = 1
    for i, error in enumerate(errors, 1):
        if error == "CANCELLED":
            timer = threading.Timer(0.2, api.cancel, (key,))
            timer.start()
        check(ob, 2 * i, 1)
        if error == "CANCELLED":
            timer.join()
        msg = api.status(key)["message"]
        assert error in msg, msg
        # Native jump clamps delta to one frame. If either zone had committed,
        # the next value would differ, even though failure displayed the input.
        expected += (1 + i) / 24
        check(ob, 2 * i + 1, expected)
        log("rollback", error, expected)
    log("multiple zones downstream failure and retry PASS")
    bpy.data.objects.remove(ob, do_unlink=True)
    scene.frame_set(1)
    scene.frame_end = 6
    ob, tree, inp, out = make()
    bpy.context.view_layer.objects.active = ob
    pre = solver(tree, "full", 24)
    a, z = zone(tree)
    repeat, end = zone(tree, "Repeat")
    repeat.inputs["Iterations"].default_value = 3
    full = solver(tree, "full", 24, a.outputs["Delta Time"])
    step = solver(tree, "step", 48, a.outputs["Delta Time"])
    post = solver(tree, "full", 96)
    chain(tree, inp, pre)
    tree.links.new(pre.outputs[0], a.inputs["Geometry"])
    tree.links.new(a.outputs["Geometry"], repeat.inputs["Geometry"])
    tree.links.new(repeat.outputs["Geometry"], full.inputs[0])
    tree.links.new(full.outputs[0], end.inputs["Geometry"])
    chain(tree, end, step)
    tree.links.new(step.outputs[0], z.inputs["Geometry"])
    chain(tree, z, post, out)
    for frame in (1, 2, 3, 3, 2, 3):
        v = check(ob, frame, 1 + 9 * (frame - 1))
        assert abs(v.y - (frame - 1) * 6 / 24) < 1e-5 and abs(v.z - (frame - 1) * 4 / 24) < 1e-5, v
    for _ in range(4):
        ob.update_tag()
        check(ob, None, 19)
    step.inputs[1].default_value = 24
    check(ob, None, 18)
    step.inputs[1].default_value = 48
    check(ob, None, 19)
    check(ob, 4, 28)
    check(ob, 2, 10)
    step.inputs[1].default_value = 24
    check(ob, None, 9)
    check(ob, 3, 17)
    post.mute = True
    check(ob, None, 9)
    post.mute = False
    check(ob, None, 17)
    # A live external object changes the actual input field at the same frame.
    body = bpy.data.objects.new("Driver", None)
    bpy.context.collection.objects.link(body)
    info = tree.nodes.new("GeometryNodeObjectInfo")
    info.inputs["Object"].default_value = body
    separate = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(info.outputs["Location"], separate.inputs[0])
    link = tree.links.new(separate.outputs[0], step.inputs[1])
    for rate in (24, 48, 24):
        body.location.x = rate
        check(ob, None, 16 + rate / 24)
    tree.links.remove(link)
    check(ob, None, 17)
    log("full -> repeat(full) -> step -> full, live object, edit, rewind, mute PASS")

    mod = ob.modifiers[0]
    mod.bake_target = "PACKED"

    def bake():
        return bpy.ops.object.simulation_nodes_cache_bake(selected=False)

    for frame in (1, 2, 3, 4):
        post.inputs[3].default_value = float(frame == 3)
        post.inputs[3].keyframe_insert("default_value", frame=frame)
    scene.frame_set(2, subframe=0.5)
    try:
        assert bake() == {'CANCELLED'}
    except RuntimeError as exc:
        assert "QCycles solve failed on bake frame 3" in str(exc)
    assert scene.frame_current == 2 and scene.frame_subframe == 0.5
    tree.animation_data_clear()
    post.inputs[3].default_value = 0
    check(ob, 3, 17)
    assert bake() == {'FINISHED'}
    step.inputs[1].default_value = 1000
    for frame in (5, 1, 3):
        check(ob, frame, 1 + 8 * (frame - 1))
    path = str(directory / "simulation.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path, use_scripts=True)
    scene = bpy.context.scene
    ob = scene.objects["qx_object"]
    for frame in (3, 1, 6):
        check(ob, frame, 1 + 8 * (frame - 1))
    log("packed rollback, retry, reopen PASS")


    # Use a real render depsgraph, including non-monotonic subframe resampling.
    seen, samples = [], []

    class Probe(bpy.types.RenderEngine):
        bl_idname = "QX_SIMULATION_TEST"
        bl_label = "QCycles simulation sampling probe"

        def render(self, depsgraph):
            frame = depsgraph.scene_eval.frame_current
            if frame == 2:
                for integer, fraction in ((2, 0.5), (4, 0), (2, 0.5), (2, 0)):
                    self.frame_set(integer, fraction)
                    samples.append(depsgraph.objects["qx_object"].data.vertices[0].co.x)
            x = depsgraph.objects["qx_object"].data.vertices[0].co.x
            seen.append(x)
            result = self.begin_result(0, 0, 16, 16)
            result.layers[0].passes["Combined"].rect = [(x / 48, 0, 0, 1)] * 256
            self.end_result(result)

    previous = scene.render.engine
    bpy.utils.register_class(Probe)
    try:
        scene.render.resolution_percentage = 100
        scene.render.resolution_x = scene.render.resolution_y = 16
        scene.render.image_settings.file_format = 'PNG'
        scene.render.engine = Probe.bl_idname
        scene.render.filepath = str(directory / "sim_")
        assert bpy.ops.render.render(animation=True) == {'FINISHED'}
        log("sequence", seen, "motion", samples)
        assert seen == [1, 9, 17, 25, 33, 41] and samples == [13, 25, 13, 9]
        assert len({p.read_bytes() for p in directory.glob("sim_*.png")}) == 6
    finally:
        scene.render.engine = previous
        bpy.utils.unregister_class(Probe)
    log("native render sequence and motion samples PASS")
    bpy.data.objects.remove(ob, do_unlink=True)
    scene.frame_set(1)

    # Render a gap and a falsely exact timestamp without treating either as a
    # committed simulation. The render graph must not write any history.
    ob, tree, inp, out = make()
    bpy.context.view_layer.objects.active = ob
    a, z = zone(tree)
    step = solver(tree, "step", 24, a.outputs["Delta Time"])
    tree.links.new(inp.outputs[0], a.inputs["Geometry"])
    tree.links.new(a.outputs["Geometry"], step.inputs[0])
    tree.links.new(step.outputs[0], z.inputs["Geometry"])
    chain(tree, z, out)
    install("qx_preview")
    unused = api.new(tree, "qx_preview@0.1.0", "preview_offset")
    check(ob, 1, 1)
    check(ob, 4, 2)
    seen.clear()
    bpy.utils.register_class(Probe)
    try:
        scene.render.engine = Probe.bl_idname
        for frame in (4, 3):
            scene.frame_set(frame)
            assert bpy.ops.render.render() == {'FINISHED'}
        assert seen == [1, 1], seen
        check(ob, 4, 2)
        assert not api.status("qx_preview@0.1.0")["requests"]
        tree.nodes.remove(unused)
        # Only the final Bake is packed. Reopen without an upstream simulation
        # history and sample the actual result, including motion subframes.
        final = tree.nodes.new("GeometryNodeBake")
        if not final.bake_items:
            final.bake_items.new("GEOMETRY", "Geometry")
        chain(tree, z, final, out)
        check(ob, 1, 1)
        mod = ob.modifiers[0]
        mod.bake_target = 'PACKED'
        target = next(item for item in mod.bakes if item.node == final)
        target.bake_mode = 'ANIMATION'
        assert bpy.ops.object.geometry_node_bake_single(
            session_uid=ob.session_uid, modifier_name=mod.name, bake_id=target.bake_id) == {'FINISHED'}
        path = str(directory / "downstream.blend")
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path, use_scripts=True)
        scene = bpy.context.scene
        ob = scene.objects["qx_object"]
        scene.render.engine = Probe.bl_idname
        seen.clear()
        samples.clear()
        before = api.status(key)["requests"]
        scene.frame_set(2)
        assert bpy.ops.render.render() == {'FINISHED'}
        assert seen == [2] and samples == [2.5, 4, 2.5, 2], (seen, samples)
        assert api.status(key)["requests"] == before
        log("gap warnings, unlinked preview and downstream-only packed Bake PASS")
    finally:
        scene.render.engine = previous
        bpy.utils.unregister_class(Probe)
    bpy.data.objects.remove(ob, do_unlink=True)
    scene.frame_set(1)

    # Split real topology once. The next step must inherit the split geometry
    # after the selection is turned off, including through an uncommitted fault.
    ob, tree, inp, out = make()
    ob.data.clear_geometry()
    ob.data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)], [], [(0, 1, 2), (2, 1, 3)])
    a, z = zone(tree)
    cut = tree.nodes.new("GeometryNodeSplitEdges")
    advance = solver(tree, "step", 24, a.outputs["Delta Time"])
    failure = solver(tree, "full", 0)
    tree.links.new(inp.outputs[0], a.inputs["Geometry"])
    tree.links.new(a.outputs["Geometry"], advance.inputs[0])
    chain(tree, advance, cut)
    tree.links.new(cut.outputs[0], z.inputs["Geometry"])
    chain(tree, z, failure, out)
    for frame in range(1, 6):
        for socket, value in ((cut.inputs["Selection"], frame in (2, 4)),
                              (failure.inputs[3], float(frame == 2))):
            socket.default_value = value
            socket.keyframe_insert("default_value", frame=frame)
    sizes = []
    for frame in (1, 2, 3, 4, 5, 4, 5, 1, 5):
        scene.frame_set(frame)
        sizes.append(len(evaluated(ob).vertices))
    # Native jump after resetting invalid history skips the unvisited split.
    assert sizes == [4, 4, 4, 6, 6, 6, 6, 4, 4], sizes
    log("split topology rollback and inheritance PASS", sizes)
    bpy.data.objects.remove(ob, do_unlink=True)
    scene.frame_set(1)

    # Independent objects and stacked modifiers share one package.
    one, tree, inp, out = make()
    other, other_tree, other_in, other_out = make()
    outer = solver(tree, "full", 24)
    chain(tree, inp, outer, out)
    second = solver(other_tree, "full", 72)
    chain(other_tree, other_in, second, other_out)
    one.modifiers.new("Stack", "NODES").node_group = other_tree
    for frame in (1, 2, 4, 4, 2):
        check(one, frame, 1 + 4 * (frame - 1))
        check(other, None, 1 + 3 * (frame - 1))
    bpy.ops.ed.undo_push(message="Stack initial")
    bpy.ops.ed.undo_push(message="Before edit")
    outer.inputs[1].default_value = 48
    check(one, None, 6)
    bpy.ops.ed.undo_push(message="Edited rate")
    for action, expected in ((bpy.ops.ed.undo, 5), (bpy.ops.ed.redo, 6)):
        assert action() == {'FINISHED'}
        scene = bpy.context.scene
        check(scene.objects["qx_object"], None, expected)
        check(scene.objects["qx_object.001"], None, 4)
    log("stacked modifiers, multiple objects and undo/redo PASS")
