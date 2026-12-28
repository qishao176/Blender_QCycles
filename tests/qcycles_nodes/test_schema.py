# SPDX-License-Identifier: GPL-2.0-or-later
"""Native socket schemas, partial demand, ownership, missing extensions and rendering."""
import os
import sys
from pathlib import Path

import _bpy
import bpy

KEY = "qx_schema@0.1.0"


def run(device, install, make, coords, directory):
    api = bpy.qcycles_nodes
    install("qx_schema")
    package, = api.packages()
    assert package["budget_mb"] == 2048 and not api.status(KEY)["pid"]
    assert "socket_ui_v1" in api.FEATURES
    from copy import deepcopy
    for edit in ({"type": "NodeSocketInt"}, {"structure": "LIST"}, {"id": "base"},
                 {"default": float("inf")}, {"type": "Arbitrary"}, {"subtype": "XYZ"},
                 {"soft_min": True}, {"soft_max": None}, {"soft_min": float("nan")},
                 {"soft_max": 1e40}, {"soft_min": 2, "soft_max": 1},
                 {"soft_min": 1, "soft_max": 1.000000001}):
        spec = deepcopy(package["nodes"][0])
        spec["schema"]["inputs"][0].update(edit)
        try:
            api._schema(spec)
        except ValueError:
            continue
        raise AssertionError(edit)

    for side, index, subtype in (("inputs", 1, "FACTOR"), ("inputs", 4, "ANGLE"),
                                 ("outputs", 0, "FACTOR")):
        spec = deepcopy(package["nodes"][0])
        spec["schema"][side][index]["subtype"] = subtype
        try:
            api._schema(spec)
        except ValueError:
            continue
        raise AssertionError((side, index, subtype))
    legacy = deepcopy(package["nodes"][0])
    for port in legacy["schema"]["inputs"]:
        for field in ("subtype", "soft_min", "soft_max"):
            port.pop(field, None)
    # Check the registration boundary independently of JSON validation.
    worker = str(Path(sys.modules["bl_ext.user_default.qx_schema"].__file__).with_name("worker.exe"))
    signature = api._schema(legacy)[1]
    for hint in ("u 1 FACTOR 0 1", "u 0 XYZ 0 1", "u 5 NONE 0 1", "u 0 NONE 1 0",
                 "u 0 NONE nan 1", "u 0 NONE - inf", "u 0 NONE 0 1\nu 0 NONE 0 1"):
        args = [("invalid", 8, 0, False, False, signature + hint + "\n")]
        assert not _bpy._qx_install("invalid@0.1.0", worker, "", args, 100, 1), hint
    ob, geo, inp, out = make()
    mix = api.new(geo, KEY, "blend_points")
    assert [s.identifier for s in mix.inputs] == ["strength", "base", "target", "weight", "delta"]
    assert [s.identifier for s in mix.outputs] == ["amount", "moved"]
    assert mix["qx_schema"] == signature
    assert mix.inputs[0].bl_idname == mix.inputs[3].bl_idname == "NodeSocketFloatFactor"
    assert mix.inputs[4].bl_idname == "NodeSocketVectorXYZ"
    assert tuple(mix.inputs[4].default_value) == (0, 0, 1)
    mix.inputs[0].default_value = 1.25
    assert mix.inputs[0].default_value == 1.25
    mix.inputs[0].default_value = 0.5
    # The connected weight below is 2. It must pass through the [0, 1] UI range unchanged.
    target = geo.nodes.new("GeometryNodeSetPosition")
    target.inputs["Offset"].default_value = (4, 0, 0)
    attr = geo.nodes.new("GeometryNodeInputNamedAttribute")
    attr.data_type = "FLOAT"
    attr.inputs["Name"].default_value = "weight"
    geo.links.new(inp.outputs[0], target.inputs[0])
    geo.links.new(inp.outputs[0], mix.inputs[1])
    geo.links.new(target.outputs[0], mix.inputs[2])
    geo.links.new(attr.outputs[0], mix.inputs[3])
    geo.links.new(mix.outputs[1], out.inputs[0])
    assert coords(ob) == (5, 2, 3), api.status(KEY)
    info = api.status(KEY)
    assert info["bytes"] == 7 * 72 + 16 + 3 * 40, info
    pid = info["pid"]
    mix.mute = True
    assert coords(ob) == (1, 2, 3) and api.status(KEY)["requests"] == info["requests"]
    mix.mute = False
    number = api.new(geo, KEY, "double")
    number.inputs[0].default_value = 0.125
    geo.links.new(number.outputs[0], mix.inputs[0])
    assert coords(ob) == (3, 2, 3), api.status(KEY)
    geo.links.remove(mix.inputs[0].links[0])
    mix.inputs[0].default_value = 0.25
    mix.inputs[0].keyframe_insert(data_path="default_value", frame=1)
    mix.inputs[0].default_value = 0.5
    mix.inputs[0].keyframe_insert(data_path="default_value", frame=2)
    for frame in (1, 2):
        bpy.context.scene.frame_set(frame)
        assert coords(ob) == (1 + 2 * frame, 2, 3), api.status(KEY)
    # A downstream store consumes both the mesh and the single scalar result.
    store = geo.nodes.new("GeometryNodeStoreNamedAttribute")
    store.data_type = "FLOAT"
    store.domain = "POINT"
    store.inputs["Name"].default_value = "mix_strength"
    geo.links.new(mix.outputs[1], store.inputs[0])
    geo.links.new(mix.outputs[0], store.inputs["Value"])
    geo.links.new(store.outputs[0], out.inputs[0])
    assert coords(ob) == (5, 2, 3)
    mesh = ob.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    assert mesh.attributes["mix_strength"].data[0].value == 0.5
    assert api.status(KEY)["bytes"] == info["bytes"] + 4
    # A valid global staging policy can still reject a large batch before dispatch.
    large, graph, left, right = make(50000)
    offset = api.new(graph, KEY, "offset")
    offset.inputs[1].default_value = (1, 0, 0)
    graph.links.new(left.outputs[0], offset.inputs[0])
    graph.links.new(offset.outputs[0], right.inputs[0])
    before = api.status(KEY)
    previous = os.environ.get("QCYCLES_NODE_STAGING_MB")
    try:
        os.environ["QCYCLES_NODE_STAGING_MB"] = "1"
        assert coords(large) == (1, 2, 3)
        blocked = api.status(KEY)
        assert "BUDGET_EXCEEDED" in blocked["message"] and blocked["requests"] == before["requests"], blocked
    finally:
        if previous is None:
            os.environ.pop("QCYCLES_NODE_STAGING_MB")
        else:
            os.environ["QCYCLES_NODE_STAGING_MB"] = previous
    graph.update_tag()
    assert coords(large) == (2, 3, 4) and api.status(KEY)["pid"] == pid
    bpy.data.objects.remove(large, do_unlink=True)
    print("QX schema geometry PASS", api.status(KEY), flush=True)

    ob.modifiers[0].show_viewport = ob.modifiers[0].show_render = False
    scene = bpy.context.scene
    render = scene.render
    render.resolution_x = render.resolution_y = 8
    render.resolution_percentage = 100
    render.use_compositing = True
    render.compositor_device, render.compositor_precision = device, "FULL"
    render.image_settings.file_format = "OPEN_EXR"
    render.image_settings.color_mode, render.image_settings.color_depth = "RGBA", "32"
    path = directory / "schema.exr"
    render.filepath = str(path)
    tree = bpy.data.node_groups.new("Schema", "CompositorNodeTree")
    tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    scene.compositor_effects.new("Schema").node_group = tree
    output = tree.nodes.new("NodeGroupOutput").inputs[0]
    node = api.new(tree, KEY, "blend_planes")
    assert [s.identifier for s in node.outputs] == ["weight", "mix", "flow"]
    assert node.inputs[0].bl_idname == node.inputs[2].bl_idname == "NodeSocketFloatFactor"
    assert node.inputs[4].bl_idname == "NodeSocketVectorPixel"
    assert node.inputs[5].bl_idname == node.inputs[6].bl_idname == "NodeSocketFloatPixel"
    node.inputs[1].default_value = (1, 0, 0, 1)
    node.inputs[3].default_value = (0, 1, 0, 1)
    node.inputs[4].default_value = (0.25, 1, 0)
    node.inputs[5].default_value = 0.125
    tree.links.new(node.outputs[1], output)

    def check(rgba):
        tree.update_tag()
        assert bpy.ops.render.render(write_still=True) == {"FINISHED"}
        im = bpy.data.images.load(str(path), check_existing=False)
        try:
            assert tuple(im.pixels) == rgba * 64, (im.pixels[:4], rgba, api.status(KEY))
        finally:
            bpy.data.images.remove(im)
        status = api.status(KEY)
        assert status["pid"] == pid, status
        return status

    info = check((0.5, 0.5, 0, 1))
    assert info["shape"] == "Single", info
    for index, pixel in ((1, (1, 0, 0, 1)), (3, (0, 1, 0, 1))):
        data = bpy.data.images.new("Input", 8, 8, alpha=True, float_buffer=True)
        data.pixels[:] = pixel * 64
        data.update()
        source = tree.nodes.new("CompositorNodeImage")
        source.image = data
        tree.links.new(source.outputs[0], node.inputs[index])
    info = check((0.5, 0.5, 0, 1))
    assert info["bytes"] == 10 * 72 + 4 * (7 + 64 * 12), info
    assert info["gpu_staging"] == (device == "GPU")
    node.mute = True
    assert check((1, 0, 0, 1))["requests"] == info["requests"]
    node.mute = False
    combine = api.new(tree, KEY, "combine_planes")
    for i, j in enumerate((1, 0, 2)):
        tree.links.new(node.outputs[j], combine.inputs[i])
    tree.links.new(combine.outputs[0], output)
    check((0.5, 0.5, 0.375, 1))
    # Use a separate fixture package with the same input and output contract.
    # The three requested planes form one transaction, including a late NaN.
    install("qx_schema_fault")
    fault = "qx_schema_fault@0.1.0"
    node["qx_package"] = fault
    assert "worker_warning_v1" in api.FEATURES
    node["qx_effect"] = "planes_warn"
    check((0.5, 0.5, 0.375, 1))
    flagged = api.status(fault)
    assert flagged["message"] == "planes_warn WARNING Constant input" and flagged["pid"], flagged
    node["qx_effect"] = "planes_recover"
    check((0.5, 0.5, 0.375, 1))
    cleared = api.status(fault)
    assert cleared["message"] == "planes_recover OK" and cleared["pid"] == flagged["pid"]
    print("QX validated warning and recovery PASS", device, flush=True)

    def reject(reason):
        committed = path.stat().st_mtime_ns, path.read_bytes()
        tree.update_tag()
        try:
            assert bpy.ops.render.render(write_still=True) == {"CANCELLED"}
        except RuntimeError as error:
            assert reason.lower() in str(error).lower(), error
        assert (path.stat().st_mtime_ns, path.read_bytes()) == committed
        assert api.status(KEY)["pid"] == pid

    cases = {"readonly": "WORKER_EXIT 3221225477", "crash": "WORKER_EXIT 91",
             "cpu_oom": "CPU_OOM", "gpu_oom": "GPU_OOM", "overrun": "OUTPUT_OVERRUN",
             "nan": "NON_FINITE", "late": "BAD_HEADER_OR_GENERATION"}
    cases.update(dict.fromkeys("offset stride overflow size access count format".split(), "BAD_OUTPUT_LAYOUT"))
    for effect, reason in cases.items():
        node["qx_effect"] = "planes_" + effect
        reject(reason)
        failed = api.status(fault)
        assert not failed["pid"] and reason in failed["message"], failed
        node["qx_effect"] = "planes_recover"
        check((0.5, 0.5, 0.375, 1))
        assert api.status(fault)["generation"] > failed["generation"]
    node["qx_package"], node["qx_effect"] = KEY, "blend_planes"
    print("QX schema atomic failure and restart PASS", device, len(cases), flush=True)

    if device == "GPU" and "--host-faults" in sys.argv:
        original = bpy.app.debug_value
        for stage, reason in ((2701, "HOST_GPU_READBACK_CPU_OOM"), (2702, "HOST_GPU_READBACK_INVALID"),
                              (2703, "HOST_GPU_OUTPUT_ALLOCATION_FAILED"), (2704, "HOST_GPU_UPLOAD_VERIFY_FAILED"),
                              (2705, "HOST_GPU_UPLOAD_VERIFY_FAILED"), (2708, "HOST_GPU_OUTPUT_ALLOCATION_FAILED")):
            before = api.status(KEY)["requests"]
            try:
                bpy.app.debug_value = stage
                reject(reason)
            finally:
                bpy.app.debug_value = original
            assert api.status(KEY)["requests"] == before + int(stage >= 2703)
            check((0.5, 0.5, 0.375, 1))
        print("QX schema GPU staging rollback PASS", flush=True)

    saved = node["qx_schema"]
    node["qx_schema"] = saved.replace("Horizontal", "Incompatible")
    reject("incompatible")
    node["qx_schema"] = saved
    check((0.5, 0.5, 0.375, 1))
    print("QX schema compositor PASS", device, api.status(KEY), flush=True)

    # Keep socket identifiers, links, parameters and native animation with the ZIP disabled.
    ob.modifiers[0].show_viewport = ob.modifiers[0].show_render = True
    filename = str(directory / "schema.blend")
    names = geo.name, mix.name, node.name, ob.name
    assert bpy.ops.wm.save_as_mainfile(filepath=filename) == {"FINISHED"}
    owner = "bl_ext.user_default.qx_schema"
    assert bpy.ops.preferences.addon_disable(module=owner) == {"FINISHED"}
    assert bpy.ops.wm.open_mainfile(filepath=filename) == {"FINISHED"}
    geo, tree = bpy.data.node_groups[names[0]], bpy.data.node_groups["Schema"]
    mix, node = geo.nodes[names[1]], tree.nodes[names[2]]
    assert mix.inputs[3].identifier == "weight" and mix.inputs[3].is_linked
    assert all(s.is_linked for s in mix.outputs) and all(s.is_linked for s in node.outputs)
    assert node.inputs[5].default_value == 0.125 and node["qx_schema"] == saved
    assert bpy.ops.preferences.addon_enable(module=owner) == {"FINISHED"}
    api._invalidate()  # Run the deferred refresh explicitly in background mode.
    assert mix.inputs[3].bl_idname == node.inputs[2].bl_idname == "NodeSocketFloatFactor"
    assert mix.inputs[3].is_linked and node.inputs[5].default_value == 0.125
    bpy.context.scene.frame_set(1)
    assert coords(bpy.data.objects[names[3]]) == (3, 2, 3)
    print("QX schema missing package PASS", flush=True)
