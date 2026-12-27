# SPDX-License-Identifier: GPL-2.0-or-later
"""Full-resolution compositor and EXR round trip in an isolated background profile."""
from time import perf_counter

import bpy
import numpy as np

WIDTH, HEIGHT = 3840, 2160


def _stripes(factor):
    # Exact binary fractions. Red and green encode local pixel coordinates, blue the tile.
    x = np.arange(WIDTH)[None, :]
    for start in range(0, HEIGHT, 32):
        y = np.arange(start, min(start + 32, HEIGHT))[:, None]
        stripe = np.empty((len(y), WIDTH, 4), dtype=np.float32)
        stripe[..., 0] = (1 + x % 1024) * (factor / 4096)
        stripe[..., 1] = (1 + y % 1024) * (factor / 4096)
        stripe[..., 2] = (1 + x // 1024 + 4 * (y // 1024)) * (factor / 64)
        stripe[..., 3] = 0.5 + (y % 2) * 0.5
        yield start, stripe


def run(device, install, directory):
    assert device in {"CPU", "GPU"}, device
    install("qx_image")
    api, key = bpy.qcycles_nodes, "qx_image@0.1.0"
    window = bpy.context.window
    previous = window.scene
    scene = bpy.data.scenes.new("QX UHD")
    tree = bpy.data.node_groups.new("QX UHD", "CompositorNodeTree")
    image = bpy.data.images.new("QX UHD", WIDTH, HEIGHT, alpha=True, float_buffer=True)
    try:
        window.scene = scene
        render = scene.render
        render.resolution_x, render.resolution_y = WIDTH, HEIGHT
        render.resolution_percentage = 100
        render.use_compositing = True
        render.compositor_device = device
        render.compositor_precision = "FULL"
        render.image_settings.file_format = "OPEN_EXR"
        render.image_settings.color_mode = "RGBA"
        render.image_settings.color_depth = "32"
        render.image_settings.exr_codec = "ZIP"

        # Reuse one full-frame array for upload and all three readbacks.
        pixels = np.empty((HEIGHT, WIDTH, 4), dtype=np.float32)
        for start, stripe in _stripes(1):
            pixels[start:start + len(stripe)] = stripe
        image.alpha_mode = "PREMUL"
        image.pixels.foreach_set(pixels.ravel())
        image.update()

        # No Render Layers or Group Input, so Blender can skip the 3D render entirely.
        tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        scene.compositor_effects.new("UHD").node_group = tree
        source = tree.nodes.new("CompositorNodeImage")
        source.image = image
        gain = api.new(tree, key, "gain")
        out = tree.nodes.new("NodeGroupOutput")
        tree.links.new(source.outputs[0], gain.inputs["Image"])
        tree.links.new(gain.outputs["Image"], out.inputs["Image"])

        worker = None
        for frame, factor in enumerate((2.0, 0.5, 0.25), 1):
            scene.frame_set(frame)
            gain.inputs["Factor"].default_value = factor
            tree.update_tag()
            path = directory / f"uhd_{device}_{frame}.exr"
            assert not path.exists(), path
            requests = api.status(key)["requests"]
            t0 = perf_counter()
            result = bpy.ops.render.render(write_still=False)
            t1 = perf_counter()
            info = api.status(key)
            assert result == {"FINISHED"} and info["requests"] == requests + 1, (result, info)
            assert info["pid"] and info["backend"] == "CPU" and not info["fallback"], info
            assert (info["shape"], info["width"], info["height"]) == ("Image", WIDTH, HEIGHT), info
            assert info["bytes"] == 2 * pixels.nbytes, info
            assert info["gpu_staging"] == (device == "GPU"), info
            worker = worker or (info["pid"], info["generation"])
            assert worker == (info["pid"], info["generation"]), info

            t2 = perf_counter()
            bpy.data.images["Render Result"].save_render(str(path), scene=scene)
            t3 = perf_counter()
            loaded = bpy.data.images.load(str(path), check_existing=False)
            try:
                assert tuple(loaded.size) == (WIDTH, HEIGHT) and loaded.channels == 4, path
                loaded.pixels.foreach_get(pixels.ravel())
            finally:
                bpy.data.images.remove(loaded)
            t4 = perf_counter()
            for start, stripe in _stripes(factor):
                actual = pixels[start:start + len(stripe)]
                mismatch = actual != stripe
                if mismatch.any():
                    y, x, c = np.unravel_index(mismatch.argmax(), stripe.shape)
                    raise AssertionError(f"{path} ({x}, {start+y}) channel {c}: "
                                         f"got {actual[y, x, c]}, expected {stripe[y, x, c]}")
            t5 = perf_counter()
            print("QX UHD", device, "frame", frame, "PASS", info,
                  "render_ms", round((t1 - t0) * 1000, 2), "write_ms", round((t3 - t2) * 1000, 2),
                  "read_ms", round((t4 - t3) * 1000, 2), "check_ms", round((t5 - t4) * 1000, 2),
                  "exr_bytes", path.stat().st_size, flush=True)
    finally:
        window.scene = previous
        bpy.data.scenes.remove(scene)
        bpy.data.node_groups.remove(tree)
        bpy.data.images.remove(image)
