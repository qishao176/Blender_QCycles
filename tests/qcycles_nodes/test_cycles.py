# SPDX-License-Identifier: GPL-2.0-or-later
"""Cycles acceptance for test_windows.py --mesh-cycles [--mesh-cycles-gpu CUDA].

The shared frame fixture installs the ZIP, generates a weighted triangle and
performs the real packed Bake, save, disable and reopen operations. Run only
in the launcher's private factory profile with a Cycles-enabled binary.
"""

import argparse
import math
import sys

import bpy


KEY = "qx_wrangle@0.1.0"
SIDE = 96
SCALE = 6


def _devices():
    # Cycles parses its own --cycles-device option at startup, before this script runs.
    # An override would silently invalidate the mandatory CPU measurement.
    args = sys.argv[sys.argv.index("--") + 1:]
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--mesh-cycles", action="store_true")
    parser.add_argument("--workbench", action="store_true")
    parser.add_argument("--mesh-cycles-gpu", choices=("CUDA", "OPTIX", "HIP", "ONEAPI"))
    options = parser.parse_args(args)
    return ("CPU", options.mesh_cycles_gpu) if options.mesh_cycles_gpu else ("CPU",)


def _configure(scene, device):
    if "cycles" not in bpy.context.preferences.addons:
        assert bpy.ops.preferences.addon_enable(module="cycles") == {'FINISHED'}, "Cycles build required"
    scene.render.engine = "CYCLES"
    if device != "CPU":
        prefs = bpy.context.preferences.addons["cycles"].preferences
        prefs.compute_device_type = device
        devices = prefs.get_devices_for_type(device)
        selected = next((d for d in devices if d.type == device and d.meets_driver_requirement), None)
        assert selected, ("No compatible Cycles device", device)
        for d in devices:
            d.use = d.id == selected.id
        print("QX Cycles device", device, selected.name, flush=True)
        assert prefs.has_active_device(), device
    scene.cycles.device = "CPU" if device == "CPU" else "GPU"
    scene.cycles.samples = 8
    scene.cycles.use_denoising = False
    scene.cycles.use_adaptive_sampling = False
    scene.render.use_motion_blur = False
    scene.render.film_transparent = True
    scene.render.resolution_x = scene.render.resolution_y = SIDE
    scene.render.image_settings.file_format = "OPEN_EXR"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "32"


def _prepare(scene, ob):
    for other in scene.objects:
        if other != ob:
            other.hide_render = True
    camera = bpy.data.objects.new("Wrangle camera", bpy.data.cameras.new("Wrangle camera"))
    scene.collection.objects.link(camera)
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = SCALE
    camera.location = (2, 0.5, 5)
    scene.camera = camera

    # Mesh Wrangle writes weight = displaced X. This tests the native Cycles
    # point-attribute reader as well as the position submitted for each frame.
    tree = ob.data.materials[0].node_tree
    tree.nodes.clear()
    attribute = tree.nodes.new("ShaderNodeAttribute")
    attribute.attribute_name = "weight"
    emit = tree.nodes.new("ShaderNodeEmission")
    emit.inputs["Color"].default_value = (1, 1, 1, 1)
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    tree.links.new(attribute.outputs["Fac"], emit.inputs["Strength"])
    tree.links.new(emit.outputs["Emission"], output.inputs["Surface"])


def _measure(path, frame, opacity=1.0, side=SIDE):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        assert tuple(image.size) == (side, side) and image.channels == 4 and image.is_float
        pixels = image.pixels[:]
    finally:
        bpy.data.images.remove(image)
    assert all(map(math.isfinite, pixels)), path
    alpha = pixels[3::4]
    area = sum(alpha)
    # The orthographic triangle has a 2-unit base, 1-unit height and
    # vertices (frame-1, 0), (frame, 1), (frame+1, 0) in world space.
    scale = side / SCALE
    assert abs(area - opacity * scale ** 2) < 0.08 * scale ** 2, (path, area)
    x = sum((i % side + 0.5) * a for i, a in enumerate(alpha)) / area
    y = sum((i // side + 0.5) * a for i, a in enumerate(alpha)) / area
    # EXR is linear and premultiplied. The mean of linearly interpolated
    # vertex weights across the triangle equals the weight at its centroid.
    strength = sum(pixels[::4]) / area
    print("QX Cycles", path.name, "area, centroid x/y, mean weight",
          tuple(round(v, 4) for v in (area, x, y, strength)), flush=True)
    assert abs(x - (side / 2 + (frame - 2) * scale)) < 0.75, (path, x)
    assert abs(y - (side / 2 - scale / 6)) < 0.75, (path, y)
    assert abs(strength - frame) < 0.12, (path, strength)


def _render(scene, directory, device, phase):
    folder = directory / ("cycles_" + device.lower() + "_" + phase)
    folder.mkdir()
    scene.render.filepath = str(folder / "frame_")
    writes = []

    def written(render_scene, *_):
        writes.append(render_scene.frame_current)

    bpy.app.handlers.render_write.append(written)
    try:
        if phase == "fault":
            try:
                result = bpy.ops.render.render(animation=True)
            except RuntimeError as error:
                assert "QCycles solve failed on frame 2" in str(error), error
            else:
                assert result == {'CANCELLED'}, result
        else:
            assert bpy.ops.render.render(animation=True) == {'FINISHED'}
    finally:
        bpy.app.handlers.render_write.remove(written)

    frames = [1] if phase == "fault" else [1, 2, 3]
    assert writes == frames, (device, phase, writes)
    paths = sorted(folder.iterdir())
    assert [p.name for p in paths] == [f"frame_{frame:04d}.exr" for frame in frames], paths
    for path, frame in zip(paths, frames):
        _measure(path, frame)


def _composite(scene, directory, device):
    """Wrangle -> Cycles Image and Depth -> second package -> EXR."""
    api, key = bpy.qcycles_nodes, "qx_layers@0.1.0"
    scene.frame_set(2)
    layer = scene.view_layers[0]
    layer.use_pass_z = True
    scene.render.use_compositing = True
    scene.render.compositor_device = "CPU"
    scene.render.compositor_precision = "FULL"
    tree = bpy.data.node_groups.new("Cycles Depth", "CompositorNodeTree")
    tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    effect = scene.compositor_effects.new("Cycles depth mix")
    effect.node_group = tree
    try:
        source = tree.nodes.new("CompositorNodeRLayers")
        source.scene = scene
        mix = api.new(tree, key, "depth_mix")
        tree.links.new(source.outputs["Image"], mix.inputs["Image"])
        tree.links.new(source.outputs["Depth"], mix.inputs["Depth"])
        tree.links.new(mix.outputs[0], tree.nodes.new("NodeGroupOutput").inputs[0])
        # A transparent overlay halves foreground coverage at distance 5.
        mix.inputs["Overlay"].default_value = (0, 0, 0, 0)
        mix.inputs["Mask"].default_value = 0.5
        for threshold, opacity in ((6, 0.5), (4, 1.0)):
            mix.inputs["Value"].default_value = threshold
            tree.update_tag()
            path = directory / f"depth_{device}_{threshold}.exr"
            scene.render.filepath = str(path)
            requests = api.status(key)["requests"]
            assert bpy.ops.render.render(write_still=True) == {"FINISHED"}
            info = api.status(key)
            assert info["pid"] and info["pid"] != api.status(KEY)["pid"], info
            assert info["requests"] == requests + 1 and info["bytes"] == (SIDE * SIDE * 9 + 9) * 4, info
            _measure(path, 2, opacity)
        print("QX Cycles", device, "Wrangle, Depth and two-package EXR PASS", flush=True)
    finally:
        scene.compositor_effects.remove(effect)
        bpy.data.node_groups.remove(tree)
        layer.use_pass_z = False


def _motion(scene, directory, device, node=None, program=None):
    """Exercise real resampling, including a fault away from the center frame."""
    r, c = scene.render, scene.cycles
    layer = scene.view_layers[0]
    phase = "packed" if node is None else "live"
    r.use_persistent_data = True
    modes = ["vector", "blur"]
    if device == "OPTIX" and hasattr(c, "dlss_render_density"):
        modes.append("dlss")
    try:
        for mode in modes:
            layer.use_pass_vector = mode == "vector"
            r.use_motion_blur = mode == "blur"
            r.motion_blur_shutter = 0.5
            c.use_denoising = mode == "dlss"
            # Keep enough interior pixels to measure a filtered DLSS silhouette.
            side = 384 if c.use_denoising else SIDE
            r.resolution_x = r.resolution_y = side
            if c.use_denoising:
                c.denoiser = "DLSS"
                c.dlss_render_density = 65
                c.dlss_animation_first_samples = 8
                c.dlss_animation_next_samples = 4
            if node is not None:
                # Only time 2.0 divides by zero. Also test a shifted shutter center
                # that fails on the very first frame change, before the motion loop.
                fraction = 0.75 if mode == "blur" else 0.0
                r.motion_blur_position = "START" if mode == "blur" else "CENTER"
                node.source.from_string(program + "\n@P.x += 1 / @offset.x + 1;")
                scene.frame_set(1, subframe=fraction)
                path = directory / f"{device}_{mode}_failed.exr"
                r.filepath = str(path)
                writes = []

                def written(*_):
                    writes.append(True)

                bpy.app.handlers.render_write.append(written)
                try:
                    try:
                        result = bpy.ops.render.render(write_still=True)
                    except RuntimeError as error:
                        assert "QCycles solve failed at motion sample 2." in str(error), error
                    else:
                        assert result == {'CANCELLED'}, result
                    assert not writes and not path.exists()
                    assert scene.frame_current == 1 and scene.frame_subframe == fraction
                finally:
                    r.motion_blur_position = "CENTER"
                    bpy.app.handlers.render_write.remove(written)
                    node.source.from_string(program)
            scene.frame_set(2)
            path = directory / f"{device}_{mode}_{phase}.exr"
            r.filepath = str(path)
            assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
            assert scene.frame_current == 2 and scene.frame_subframe == 0
            _measure(path, 2, side=side)
            if mode == "vector" and node is not None:
                _render(scene, directory, device, "vector")
            print("QX Cycles", device, phase, mode, "resampling PASS", flush=True)
    finally:
        r.resolution_x = r.resolution_y = SIDE
        layer.use_pass_vector = r.use_motion_blur = r.use_persistent_data = c.use_denoising = False


def live(scene, ob, node, program, directory):
    api = bpy.qcycles_nodes
    assert node["qx_effect"] == "mesh_wrangle" and api.status(KEY)["pid"]
    _prepare(scene, ob)
    previous = scene.render.engine
    try:
        for device in _devices():
            _configure(scene, device)
            scene.frame_set(1)
            # Require three real requests even if other tests already seeded these samples.
            api.cancel(KEY)
            before = api.status(KEY)
            _render(scene, directory, device, "live")
            after = api.status(KEY)
            assert after["requests"] >= before["requests"] + 3 and after["pid"], (before, after)
            assert after["message"] == "mesh_wrangle OK", after
            _composite(scene, directory, device)
            # At frame 1 the extra displacement is exactly zero. Frame 2 divides
            # by zero after the position and both output columns have been written.
            node.source.from_string(program + "\n@P.x += 1 / @offset.x + 1;")
            _render(scene, directory, device, "fault")
            node.source.from_string(program)
            scene.frame_set(1)
            bpy.context.view_layer.update()
            recovered = api.status(KEY)
            assert recovered["generation"] > after["generation"] and recovered["pid"], recovered
            print("QX Cycles", device, "live, frame 2 stop and recovery PASS", flush=True)
            _motion(scene, directory, device, node, program)
    finally:
        # Restore the settings used by the shared 16x16 render-order probe.
        scene.render.engine = previous
        scene.render.image_settings.file_format = "PNG"
        scene.render.resolution_x = scene.render.resolution_y = 16


def baked(scene, ob, directory):
    api = bpy.qcycles_nodes
    assert all(item["key"] != KEY for item in api.packages())
    assert ob.modifiers[0].bake_target == "PACKED" and not api.status(KEY)["pid"]
    try:
        for device in _devices():
            _configure(scene, device)
            _render(scene, directory, device, "packed")
            _motion(scene, directory, device)
            assert not api.status(KEY)["pid"] and all(item["key"] != KEY for item in api.packages())
            print("QX Cycles", device, "reopened packed Bake without package PASS", flush=True)
    finally:
        # The optional Workbench check after this hook expects PNG files.
        scene.render.image_settings.file_format = "PNG"
