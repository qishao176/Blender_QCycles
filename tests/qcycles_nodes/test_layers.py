# SPDX-License-Identifier: GPL-2.0-or-later
"""Native compositor layers, private package failures and missing-package round trip."""
from array import array
from math import floor
import sys

import bpy

KEY = "qx_layers@0.1.0"
FAULT = "qx_layers_fault@0.1.0"
WIDTHS = {"Image": 4, "Overlay": 4, "Mask": 1, "Value": 1, "Vector": 3, "Depth": 1}
A = (0.125, 0.25, 0.0625, 0.5)
B = (0.25, 0.125, 0.5, 1.0)
BLACK = (0.0,) * 4


def _base(x, y):
    return x / 16, y / 32, 0.125, 0.5


def _overlay(x, y):
    return x / 16, 0.5, y / 16, 1.0


def _controls(x, y):
    # Non-normalized depth and a spatial threshold. Include exact equality and both clamp ends.
    return (-1.0, 0.5, 1.0, 4.0)[x % 4], 3.25 + (x % 2) / 8, 3.125 + (y % 4) / 8, 1.0


def _flow(x, y):
    return (-1.5, -0.5, 0.5, 1.25)[x % 4], (-1.0, 0.5, -0.5, 1.0)[y % 4], 16 + y + x, 1.0


def _reference(textures, overlay_size=8):
    for y in range(8):
        for x in range(8):
            mask, threshold, depth, _ = _controls(x, y)
            mask = mask if "Mask" in textures else 1.0
            threshold = threshold if "Value" in textures else 3.25
            depth = depth if "Depth" in textures else 3.25
            w = min(1, max(0, mask * 0.5)) if depth <= threshold else 0
            a = _base(x, y) if "Image" in textures else A
            b = B
            if "Overlay" in textures:
                dx, dy = _flow(x, y)[:2] if "Vector" in textures else (0, 0)
                margin = (8 - overlay_size) // 2
                u, v = floor(x + dx + 0.5) - margin, floor(y + dy + 0.5) - margin
                b = _overlay(u, v) if 0 <= u < overlay_size and 0 <= v < overlay_size else BLACK
            yield tuple((1 - w) * i + w * j for i, j in zip(a, b))


def _layout(node):
    assert node.bl_idname == "CompositorNodeQXExternal" and node.qx_layers and not node.qx_translate
    assert node["qx_package"] == KEY and node["qx_effect"] == "depth_mix"
    assert [(s.name, s.type) for s in node.inputs if s.enabled] == [
        ("Image", "RGBA"), ("Factor", "VALUE"), ("Overlay", "RGBA"), ("Mask", "VALUE"),
        ("Value", "VALUE"), ("Vector", "VECTOR"), ("Depth", "VALUE")]
    assert [(s.name, s.type) for s in node.outputs if s.enabled] == [("Image", "RGBA")]
    assert [s.name for s in node.inputs if not s.enabled] == ["X", "Y"]


def _status(info, device, textures, width=8, height=8):
    n = width * height
    floats = 4 * n + sum(k * (n if name in textures else 1) for name, k in WIDTHS.items())
    assert info["pid"] and info["backend"] == "CPU" and not info["fallback"], info
    assert info["shape"] == ("Image" if textures else "Single"), info
    assert (info["width"], info["height"], info["bytes"]) == (width, height, 4 * floats), info
    assert info["gpu_staging"] == (device == "GPU" and bool(textures)), info


def run(device, install, directory):
    api = bpy.qcycles_nodes
    assert device in {"CPU", "GPU"} and "layers" in api.TEMPLATES
    install("qx_layers")
    install("qx_layers_fault")
    assert not api.status(KEY)["pid"] and not api.status(FAULT)["pid"]
    scene = bpy.context.scene
    scene.render.resolution_x = scene.render.resolution_y = 8
    scene.render.resolution_percentage = 100
    scene.render.use_compositing = True
    scene.render.compositor_device = device
    scene.render.compositor_precision = "FULL"
    scene.render.image_settings.file_format = "OPEN_EXR"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "32"
    tree = bpy.data.node_groups.new("Layers test", "CompositorNodeTree")
    tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    scene.compositor_effects.new("Layers").node_group = tree
    out = tree.nodes.new("NodeGroupOutput")
    mix = api.new(tree, KEY, "depth_mix")
    mix.name = "Depth Mix"
    _layout(mix)
    tree.links.new(mix.outputs["Image"], out.inputs[0])

    def image(label, pixel, width=8, height=8):
        data = bpy.data.images.new(label, width, height, alpha=True, float_buffer=True)
        data.alpha_mode = "PREMUL"
        values = array("f", (c for y in range(height) for x in range(width) for c in pixel(x, y)))
        data.pixels.foreach_set(values)
        data.update()
        source = tree.nodes.new("CompositorNodeImage")
        source.image = data
        return source.outputs[0]

    def split(source):
        node = tree.nodes.new("CompositorNodeSeparateColor")
        tree.links.new(source, node.inputs[0])
        return node.outputs

    def render(label, error=None):
        path = directory / f"layers_{device}_{label}.exr"
        if error:
            committed = (path.stat().st_mtime_ns, path.read_bytes())
        scene.render.filepath = str(path)
        tree.update_tag()
        try:
            result = bpy.ops.render.render(write_still=True)
        except RuntimeError as exc:
            if not error or error not in str(exc):
                raise
            result = {"CANCELLED"}
        if error:
            assert result == {"CANCELLED"}, (label, error, result)
            assert (path.stat().st_mtime_ns, path.read_bytes()) == committed, (label, error)
            return
        assert result == {"FINISHED"} and path.is_file(), (label, result)
        loaded = bpy.data.images.load(str(path), check_existing=False)
        try:
            assert tuple(loaded.size) == (8, 8) and loaded.channels == 4
            data = tuple(loaded.pixels)
            return tuple(data[i:i + 4] for i in range(0, len(data), 4))
        finally:
            bpy.data.images.remove(loaded)

    def check(label, textures, size=8):
        before = api.status(KEY)["requests"]
        pixels = render(label)
        info = api.status(KEY)
        assert info["requests"] == before + 1 and info["pid"] == pid, info
        _status(info, device, textures)
        for i, expected in enumerate(_reference(textures, size)):
            assert pixels[i] == expected, (label, i % 8, i // 8, pixels[i], expected)
        return pixels

    inputs = mix.inputs
    defaults = tuple(inputs[k].default_value for k in ("Factor", "Mask", "Value", "Depth"))
    assert defaults == (1, 1, 1, 0), defaults
    inputs["Image"].default_value = A
    inputs["Overlay"].default_value = B
    inputs["Factor"].default_value = 0.5
    inputs["Value"].default_value = inputs["Depth"].default_value = 3.25
    inputs["Vector"].default_value = (40, -40, 7)
    assert render("single") == tuple(_reference(set()))
    pid = api.status(KEY)["pid"]
    _status(api.status(KEY), device, set(), 1, 1)
    assert inputs["Factor"].inferred_structure_type == "SINGLE"
    inputs["Vector"].default_value = (0, 0, 0)

    # The same byte count as a constant, but just one visible pixel on the larger canvas.
    link = tree.links.new(image("One pixel", lambda x, y: B, 1, 1), inputs["Overlay"])
    one = render("one_pixel")
    _status(api.status(KEY), device, {"Overlay"}, 1, 1)
    assert one.count(BLACK) == 63 and one.count(next(_reference(set()))) == 1, one
    tree.links.remove(link)

    controls = split(image("Mask Value Depth", _controls))
    xyz = split(image("Flow", _flow))
    combine = tree.nodes.new("ShaderNodeCombineXYZ")
    for i in range(3):
        tree.links.new(xyz[i], combine.inputs[i])
    planes = {"Image": image("Base", _base), "Overlay": image("Overlay", _overlay),
              "Mask": controls[0], "Value": controls[1], "Vector": combine.outputs[0],
              "Depth": controls[2]}
    # Native mute bypasses links. An unlinked Image uses Blender's downstream default,
    # not the constant on the muted node. Compare with a built-in node in this tree.
    native = tree.nodes.new("CompositorNodeBrightContrast")
    native.inputs["Image"].default_value = A
    native.mute = True
    tree.links.new(native.outputs[0], out.inputs[0])
    disconnected = render("native_muted")
    assert disconnected == (tuple(out.inputs[0].default_value),) * 64
    tree.nodes.remove(native)
    tree.links.new(mix.outputs[0], out.inputs[0])
    # Every socket must be able to establish the operation domain by itself.
    for name, source in planes.items():
        link = tree.links.new(source, inputs[name])
        check(name, {name})
        if name != "Image":
            requests = api.status(KEY)["requests"]
            mix.mute = True
            assert render("mute_" + name) == disconnected, name
            assert [(l.from_socket.name, l.to_socket.name) for l in mix.internal_links] == [("Image", "Image")]
            assert api.status(KEY)["requests"] == requests
            mix.mute = False
        tree.links.remove(link)
    tree.links.new(planes["Image"], inputs["Image"])
    tree.links.new(image("Small", _overlay, 4, 4), inputs["Overlay"])
    check("centered", {"Image", "Overlay"}, size=4)
    # The native compositor realizes an input transform before the Worker
    # samples by vector. A two-pixel shift leaves a transparent left margin.
    translate = tree.nodes.new("CompositorNodeTranslate")
    translate.inputs["X"].default_value = 2
    tree.links.new(planes["Overlay"], translate.inputs["Image"])
    tree.links.new(translate.outputs[0], inputs["Overlay"])
    shifted = render("translated")
    for i, pixel in enumerate(shifted):
        x, y = i % 8, i // 8
        sample = _overlay(x - 2, y) if x >= 2 else BLACK
        assert pixel == tuple((a + b) * 0.5 for a, b in zip(_base(x, y), sample)), (i, pixel)
    tree.nodes.remove(translate)
    for name, source in planes.items():
        if name != "Image":
            tree.links.new(source, inputs[name])
    expected = check("full", planes)
    # Input errors must not retire a healthy package. A wide, shallow image
    # tests transformed extent independently of the staging byte budget.
    before = api.status(KEY)
    scale = tree.nodes.new("CompositorNodeScale")
    scale.inputs["X"].default_value = 10.0
    tree.links.new(image("Wide", lambda x, y: A, 4096, 2), scale.inputs["Image"])
    tree.links.new(scale.outputs[0], inputs["Image"])
    render("full", "Image exceeds compositor allocation limits")
    tree.nodes.remove(scale)
    invalid = image("Invalid", lambda x, y: (float("nan"), 0, 0, 1))
    tree.links.new(invalid, inputs["Image"])
    render("full", "HOST_GPU_READBACK_INVALID" if device == "GPU" else "NON_FINITE_INPUT")
    after = api.status(KEY)
    assert after["pid"] == pid and after["requests"] == before["requests"], after
    tree.links.new(planes["Image"], inputs["Image"])
    assert check("clean", planes) == expected
    print("QX layers", device, "domains and pixels PASS", api.status(KEY), flush=True)

    fault = api.new(tree, FAULT, "layers_recover")
    tree.links.new(mix.outputs[0], fault.inputs["Image"])
    tree.links.new(fault.outputs[0], out.inputs[0])
    files = tree.nodes.new("CompositorNodeOutputFile")
    archive, pending = directory / "published", directory / "pending"
    files.directory = str(archive)
    side = files.file_output_items.new("RGBA", "side")
    tree.links.new(planes["Image"], files.inputs[side.name])

    def snapshot(folder):
        return {p.relative_to(folder): (p.stat().st_mtime_ns, p.read_bytes())
                for p in folder.rglob("*") if p.is_file()}

    assert render("committed") == expected
    published = snapshot(archive)
    assert published
    _status(api.status(FAULT), device, {"Image"})

    if "--host-faults" in sys.argv:
        # Keep only a scalar texture so the host needs an extra RGBA verification buffer.
        for name in planes:
            if name != "Mask":
                tree.links.remove(inputs[name].links[0])
        files.directory = str(directory / "host_before")
        pixels = check("host_committed", {"Mask"})
        peer = api.status(FAULT)
        assert peer["pid"] not in {0, pid}
        before = api.status(KEY)
        saved = bpy.app.debug_value
        stage, reason = ((2706, "HOST_GPU_UPLOAD_CPU_OOM") if device == "GPU"
                         else (2707, "HOST_CPU_OWNER_OOM"))
        files.directory = str(pending)
        try:
            bpy.app.debug_value = stage
            render("host_committed", reason)
        finally:
            bpy.app.debug_value = saved
        after = api.status(KEY)
        assert after["requests"] == before["requests"] + 1 and reason in after["message"], after
        assert after["pid"] == pid and not after["fallback"], after
        assert not snapshot(pending) and snapshot(archive) == published
        assert api.status(FAULT)["pid"] == peer["pid"]
        retry = directory / "host_retry"
        files.directory = str(retry)
        assert check("host_retried", {"Mask"}) == pixels and snapshot(retry)
        assert api.status(FAULT)["pid"] == peer["pid"] and api.status(FAULT)["message"] == "layers_recover OK"
        for name, source in planes.items():
            if name != "Mask":
                tree.links.new(source, inputs[name])
        print("QX layers", device, stage, "host EXR, File Output, peer and retry PASS", flush=True)

    failures = dict(shape="BAD_OUTPUT_LAYOUT", stride="BAD_OUTPUT_LAYOUT",
                    overflow="BAD_OUTPUT_LAYOUT", nan="NON_FINITE",
                    overrun="OUTPUT_OVERRUN", crash="WORKER_EXIT")
    for case, reason in failures.items():
        before = api.status(FAULT)
        assert before["pid"] not in {0, pid}
        fault["qx_effect"] = "layers_" + case
        files.directory = str(pending)
        render("committed", reason)
        assert not snapshot(pending) and snapshot(archive) == published
        after = api.status(FAULT)
        assert not after["pid"] and reason in after["message"], after
        assert after["requests"] == before["requests"] + 1 and api.status(KEY)["pid"] == pid
        fault["qx_effect"] = "layers_recover"
        retry = directory / ("side_" + case)
        files.directory = str(retry)
        assert render("recovered_" + case) == expected and snapshot(retry)
        assert api.status(FAULT)["generation"] > before["generation"]

    files.directory = str(pending)
    before = api.status(FAULT)
    fault["qx_effect"] = "layers_strict"
    render("committed", "UNSUPPORTED")
    strict = api.status(FAULT)
    assert not snapshot(pending) and snapshot(archive) == published
    assert strict["requests"] == before["requests"] + 1 and strict["backend"] == "GPU"
    assert not strict["pid"] and not strict["fallback"] and "UNSUPPORTED" in strict["message"]
    tree.nodes.remove(files)
    fault["qx_effect"] = "layers_prefer"
    assert render("equivalent") == expected
    retried = api.status(FAULT)
    assert retried["requests"] == strict["requests"] + 2 and retried["generation"] > strict["generation"]
    assert retried["fallback"] == "UNSUPPORTED" and retried["backend"] == "CPU" and retried["pid"]
    fault["qx_effect"] = "layers_recover"
    # The 1 MiB package fits the image but not the additional XYZ plane and staging padding.
    tree.links.new(image("Budget", lambda x, y: A, 128, 90), fault.inputs["Image"])
    assert render("budget") == (A,) * 64
    before = api.status(FAULT)
    _status(before, device, {"Image"}, 128, 90)
    tree.links.new(planes["Vector"], fault.inputs["Vector"])
    render("budget", "BUDGET_EXCEEDED")
    after = api.status(FAULT)
    assert after["requests"] == before["requests"] and after["pid"] == before["pid"], after
    tree.nodes.remove(fault)
    tree.links.new(mix.outputs[0], out.inputs[0])
    assert check("restored", planes) == expected
    print("QX layers", device, "isolation, recovery and budget PASS", flush=True)

    # Preserve the generated float fixtures as packed EXRs across the actual file reload.
    for node in list(tree.nodes):
        if node.bl_idname == "CompositorNodeImage":
            if node.outputs[0].is_linked:
                node.image.pack()
            else:
                tree.nodes.remove(node)
    blend = str(directory / "layers.blend")
    owner = "bl_ext.user_default.qx_layers"
    assert bpy.ops.wm.save_as_mainfile(filepath=blend) == {"FINISHED"}
    assert bpy.ops.preferences.addon_disable(module=owner) == {"FINISHED"}
    assert bpy.ops.wm.open_mainfile(filepath=blend) == {"FINISHED"}
    scene, tree = bpy.context.scene, bpy.data.node_groups["Layers test"]
    mix = tree.nodes["Depth Mix"]
    _layout(mix)
    assert all(mix.inputs[k].is_linked for k in WIDTHS) and mix.outputs[0].is_linked
    assert mix.inputs["Factor"].default_value == 0.5 and mix.inputs["Value"].default_value == 3.25
    mix.mute = True
    assert render("missing_muted") == tuple(_base(x, y) for y in range(8) for x in range(8))
    mix.mute = False
    render("restored", "Missing or incompatible extension")
    assert not api.status(KEY)["pid"]
    assert bpy.ops.preferences.addon_enable(module=owner) == {"FINISHED"}
    assert render("reopened") == expected
    _status(api.status(KEY), device, WIDTHS)
    print("QX layers", device, "missing package, links and reopen PASS", flush=True)
