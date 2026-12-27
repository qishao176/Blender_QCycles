# SPDX-License-Identifier: GPL-2.0-or-later
"""Round-trip six full HD or UHD texture planes through the depth_mix Worker."""
import sys
from time import perf_counter

import bpy
import numpy as np

W, H = (3840, 2160) if "--full-uhd" in sys.argv else (1920, 1080)


def _base(x, y):
    return x / 4096, y / 4096, 0.125, 0.5


def _overlay(x, y):
    return 0.25, y / 2048, x / 2048, 1.0


def run(device, install, directory):
    assert device in {"CPU", "GPU"}
    install("qx_layers")
    api, key = bpy.qcycles_nodes, "qx_layers@0.1.0"
    window = bpy.context.window
    previous = window.scene
    scene = bpy.data.scenes.new("Layers HD")
    tree = bpy.data.node_groups.new("Layers HD", "CompositorNodeTree")
    images = []
    # All source channels are broadcast from rows, columns or constants. Only the reusable
    # upload/readback buffer is a full-frame NumPy array.
    pixels = np.empty((H, W, 4), dtype=np.float32)
    x = np.arange(W, dtype=np.float32)[None, :]
    y = np.arange(H, dtype=np.float32)[:, None]
    mask, value, depth = (1 + x % 8) / 4, 3.125 + (x % 3) / 8, 3.125 + (y % 4) / 8
    dx, dy = x % 3 - 1, y % 3 - 1

    def source(name, channels, split=False):
        image = bpy.data.images.new(name, W, H, alpha=True, float_buffer=True)
        images.append(image)
        image.alpha_mode = "PREMUL"
        for channel, values in enumerate(channels):
            pixels[..., channel] = values
        image.pixels.foreach_set(pixels.ravel())
        image.update()
        node = tree.nodes.new("CompositorNodeImage")
        node.image = image
        if not split:
            return node.outputs[0]
        separate = tree.nodes.new("CompositorNodeSeparateColor")
        tree.links.new(node.outputs[0], separate.inputs[0])
        return separate.outputs

    try:
        window.scene = scene
        render = scene.render
        render.resolution_x, render.resolution_y, render.resolution_percentage = W, H, 100
        render.use_compositing = True
        render.compositor_device, render.compositor_precision = device, "FULL"
        render.image_settings.file_format = "OPEN_EXR"
        render.image_settings.color_mode, render.image_settings.color_depth = "RGBA", "32"
        render.image_settings.exr_codec = "ZIP"
        tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        scene.compositor_effects.new("Layers HD").node_group = tree
        mix = api.new(tree, key, "depth_mix")
        tree.links.new(mix.outputs[0], tree.nodes.new("NodeGroupOutput").inputs[0])
        tree.links.new(source("Base", _base(x, y)), mix.inputs["Image"])
        tree.links.new(source("Overlay", _overlay(x, y)), mix.inputs["Overlay"])
        controls = source("Controls", (mask, value, depth, 1), split=True)
        flow = source("Flow", (dx, dy, 16 + x % 16, 1), split=True)
        combine = tree.nodes.new("ShaderNodeCombineXYZ")
        for i, name in enumerate(("Mask", "Value", "Depth")):
            tree.links.new(controls[i], mix.inputs[name])
            tree.links.new(flow[i], combine.inputs[i])
        tree.links.new(combine.outputs[0], mix.inputs["Vector"])

        worker = None
        for frame, factor in enumerate((0.25, 1.0), 1):
            scene.frame_set(frame)
            mix.inputs["Factor"].default_value = factor
            tree.update_tag()
            path = directory / f"layers_hd_{device}_{frame}.exr"
            assert not path.exists(), path
            before = api.status(key)["requests"]
            t0 = perf_counter()
            result = bpy.ops.render.render(write_still=False)
            t1 = perf_counter()
            info = api.status(key)
            assert result == {"FINISHED"} and info["requests"] == before + 1, (result, info)
            assert info["pid"] and info["generation"] and info["backend"] == "CPU", info
            worker = worker or (info["pid"], info["generation"])
            assert worker == (info["pid"], info["generation"]), info
            assert (info["shape"], info["width"], info["height"]) == ("Image", W, H), info
            assert info["gpu_staging"] == (device == "GPU") and not info["fallback"], info
            assert info["bytes"] == W * H * (14 + 4) * 4, info

            t2 = perf_counter()
            bpy.data.images["Render Result"].save_render(str(path), scene=scene)
            t3 = perf_counter()
            loaded = bpy.data.images.load(str(path), check_existing=False)
            try:
                assert tuple(loaded.size) == (W, H) and loaded.channels == 4, path
                loaded.pixels.foreach_get(pixels.ravel())
            finally:
                bpy.data.images.remove(loaded)
            t4 = perf_counter()
            # Integer offsets and binary fractions make exact per-channel comparison possible.
            for start in range(0, H, 32):
                rows = slice(start, start + 32)
                u, v = x + dx, y[rows] + dy[rows]
                valid = (u >= 0) & (u < W) & (v >= 0) & (v < H)
                weight = np.where(depth[rows] <= value, np.minimum(mask * factor, 1), 0)
                for c, (a, b) in enumerate(zip(_base(x, y[rows]), _overlay(u, v))):
                    expected = (1 - weight) * a + weight * np.where(valid, b, 0)
                    np.testing.assert_array_equal(pixels[rows, :, c], expected,
                                                  err_msg=f"{path} row {start} channel {c}")
            t5 = perf_counter()
            print("QX layers", W, H, device, "frame", frame, "PASS", info,
                  "render_ms", round(1000 * (t1 - t0), 2), "write_ms", round(1000 * (t3 - t2), 2),
                  "read_ms", round(1000 * (t4 - t3), 2), "check_ms", round(1000 * (t5 - t4), 2),
                  "exr_bytes", path.stat().st_size, flush=True)
    finally:
        window.scene = previous
        bpy.data.scenes.remove(scene)
        bpy.data.node_groups.remove(tree)
        for image in images:
            bpy.data.images.remove(image)
