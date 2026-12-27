# SPDX-License-Identifier: GPL-2.0-or-later
"""Independent native evaluations. Measure the graph, including normal Blender publication."""
import ctypes
import os
import statistics
import time

import bpy

KEY = "qx_schema@0.1.0"
api = bpy.qcycles_nodes


def peak(pid):
    class Counters(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("faults", ctypes.c_uint32),
                    ("peak", ctypes.c_size_t), ("rest", ctypes.c_size_t * 7)]

    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.OpenProcess(0x0410, False, pid))
    assert handle
    try:
        stats = Counters()
        assert ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(stats), ctypes.sizeof(stats))
        return round(stats.peak / 1048576, 1)
    finally:
        kernel.CloseHandle(handle)


def measure(label, depth, evaluate, repeats):
    before = api.status(KEY)
    samples = []
    for i in range(repeats):
        start = time.perf_counter()
        evaluate(i)
        samples.append(1000 * (time.perf_counter() - start))
    after = api.status(KEY)
    requests = after["requests"] - before["requests"]
    assert requests == repeats * (0 if label == "native" else depth), (requests, after)
    stats = {k: after[k] - before[k] for k in after if k.endswith(("_maps", "_hits", "_ns", "_bytes_total"))}
    if requests and stats:
        assert stats["input_maps"] + stats["input_hits"] == stats["output_maps"] == requests
        assert stats["input_maps"] <= 1, stats
    print("QX chain", label, depth, "p50_ms", round(statistics.median(samples[2:]), 3),
          "peak_MiB", peak(os.getpid()), peak(after["pid"]) if requests else 0,
          "requests", requests, "bytes/request", after["bytes"] if requests else 0, stats, flush=True)


def run(device, install, make, coords, chain, directory):
    install("qx_schema")
    if device == "CPU":
        ob, tree, inp, out = make(1000000)
        for label in ("native", "schema"):
            for depth in (2, 4, 8):
                nodes = [tree.nodes.new("GeometryNodeSetPosition") if label == "native"
                         else api.new(tree, KEY, "offset") for _ in range(depth)]
                for node in nodes:
                    node.inputs["Offset"].default_value = (1, 0, 0)
                chain(tree, inp, *nodes, out)

                def check(i):
                    nodes[0].inputs["Offset"].default_value[0] = i + 2
                    assert coords(ob) == tuple(j + i + depth + 1 for j in (1, 2, 3)), api.status(KEY)

                measure(label, depth, check, 14)
                for node in nodes:
                    tree.nodes.remove(node)
        bpy.data.objects.remove(ob, do_unlink=True)
    scene = bpy.context.scene
    render = scene.render
    render.resolution_x, render.resolution_y, render.resolution_percentage = 512, 256, 100
    render.use_compositing = True
    render.compositor_device, render.compositor_precision = device, "FULL"
    render.image_settings.file_format = "OPEN_EXR"
    render.image_settings.color_mode, render.image_settings.color_depth = "RGBA", "32"
    path = directory / "chain.exr"
    render.filepath = str(path)
    tree = bpy.data.node_groups.new("Chain", "CompositorNodeTree")
    tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    scene.compositor_effects.new("Chain").node_group = tree
    output = tree.nodes.new("NodeGroupOutput").inputs[0]
    image = bpy.data.images.new("Source", 512, 256, alpha=True, float_buffer=True)
    image.pixels[:] = (1, 0, 0, 1) * (512 * 256)
    image.update()
    source = tree.nodes.new("CompositorNodeImage")
    source.image = image
    for depth in (2, 4, 8):
        nodes = [api.new(tree, KEY, "blend_planes") for _ in range(depth)]
        socket = source.outputs[0]
        for node in nodes:
            tree.links.new(socket, node.inputs[1])
            node.inputs[3].default_value = (0, 1, 0, 1)
            socket = node.outputs[1]
        tree.links.new(socket, output)

        def render_frame(i):
            nodes[0].inputs[0].default_value = 0.25 if i % 2 else 0.5
            tree.update_tag()
            assert bpy.ops.render.render(write_still=True) == {"FINISHED"}

        measure(device, depth, render_frame, 8)
        assert api.status(KEY)["gpu_staging"] == (device == "GPU")
        result = bpy.data.images.load(str(path), check_existing=False)
        red = 0.75 / (2 ** (depth - 1))
        assert tuple(result.pixels) == (red, 1 - red, 0, 1) * (512 * 256)
        bpy.data.images.remove(result)
        for node in nodes:
            tree.nodes.remove(node)
    print("QX chains PASS", device, flush=True)
