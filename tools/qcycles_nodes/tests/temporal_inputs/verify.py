# SPDX-License-Identifier: GPL-2.0-or-later
"""Run from a VS developer shell. Creates a temporary trusted fixture only."""

from pathlib import Path
import os, sys, subprocess, tempfile, zipfile, json

here = Path(__file__).resolve().parent
if "--" not in sys.argv:
    host = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        env = dict(
            os.environ, BLENDER_USER_RESOURCES=tmp, TEMP=tmp, TMP=tmp, TMPDIR=tmp, PYTHONDONTWRITEBYTECODE="1"
        )
        for k in ("CONFIG", "SCRIPTS", "DATAFILES", "EXTENSIONS"):
            env["BLENDER_USER_" + k] = str(wd / k.lower())
        env.pop("BLENDER_USER_EXTENSIONS_REPOS", None)
        subprocess.run(
            [
                "cl",
                "/nologo",
                "/std:c++17",
                "/utf-8",
                "/EHsc",
                "/MT",
                "/I" + str(here.parents[1]),
                "/I" + str(here.parents[3] / "source/blender/nodes"),
                str(here / "worker.cc"),
            ],
            cwd=tmp,
            check=True,
        )
        subprocess.run(
            [
                host,
                "-b",
                "--factory-startup",
                "--offline-mode",
                "--disable-autoexec",
                "-t",
                "3",
                "--python-exit-code",
                "1",
                "-P",
                __file__ if Path(__file__).is_absolute() else str(here / "verify.py"),
                "--",
                "isolated",
            ],
            env=env,
            cwd=tmp,
            check=True,
            timeout=120,
        )
    sys.exit()

import bpy
import numpy as np

wd = Path.cwd()
ctx = bpy.context
repo = next(r for r in ctx.preferences.extensions.repos if r.module == "user_default")
assert "--factory-startup" in sys.argv and Path(repo.directory).resolve().is_relative_to(wd)
ctx.preferences.extensions.use_node_extensions = True
api = bpy.qcycles_nodes
assert "sequence_samples_v1" in api.FEATURES


def color(name, structure="DYNAMIC", **kw):
    return dict(name=name, id=name, type="NodeSocketColor", structure=structure, **kw)


def effect(name, ins, out):
    return dict(
        id=name,
        label=name,
        compute="cpu",
        gpu_compositor="stage",
        schema=dict(version=1, tree="CompositorNodeTree", inputs=ins, outputs=[out]),
    )


def alias(name):
    return color(name, sample_from="a", offset_port="shift", offset=2)


spec = dict(
    id="qx_time",
    version="0.1.0",
    worker="worker.exe",
    protocol=1,
    platform="windows-x64",
    budget_mb=32,
    dependencies={},
    nodes=[
        effect("source", [color("input")], color("result")),
        effect(
            "combine",
            [
                color("a"),
                color("b"),
                dict(name="Shift", id="shift", type="NodeSocketInt", structure="SINGLE", default=1),
                dict(name="Back", id="back", type="NodeSocketFloat", structure="SINGLE", default=-2),
                alias("future"),
                color("past", sample_from="a", offset_port="back"),
                alias("repeat"),
                color("other", sample_from="b", offset=-3),
            ],
            color("result", structure="CANVAS"),
        ),
    ],
)
with zipfile.ZipFile("qx_time.zip", "w") as z:
    z.write("worker.exe")
    z.writestr("nodes.json", json.dumps(spec))
    z.writestr(
        "blender_manifest.toml",
        """schema_version = "1.0.0"
id = "qx_time"
version = "0.1.0"
name = "Sequence Test"
tagline = "Verify temporal inputs"
maintainer = "QCycles"
type = "add-on"
blender_version_min = "5.3.0"
license = ["SPDX:GPL-2.0-or-later"]
""",
    )
    z.writestr(
        "__init__.py",
        """import bpy
def register(): bpy.qcycles_nodes.register_node_module(__package__, __file__)
def unregister(): bpy.qcycles_nodes.unregister_node_module(__package__)
""",
    )
assert bpy.ops.extensions.package_install_files(
    filepath=str(wd / "qx_time.zip"), repo=repo.module, enable_on_install=True
) == {"FINISHED"}
key = "qx_time@0.1.0"
scene = ctx.scene
r = scene.render
r.engine = "CYCLES"
scene.cycles.samples = 1
scene.cycles.use_denoising = False
r.resolution_x = r.resolution_y = 32
r.resolution_percentage = 100
r.use_compositing = True
r.compositor_precision = "FULL"
r.image_settings.file_format = "OPEN_EXR"
r.image_settings.color_depth = "32"
tree = bpy.data.node_groups.new("Time", "CompositorNodeTree")
tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
scene.compositor_effects.new("Test").node_group = tree


def sequence(prefix, size):
    pic = bpy.data.images.new(prefix, size, size, alpha=True, float_buffer=True)
    pic.alpha_mode = "PREMUL"
    for frame in range(1, 17):
        path = wd / f"{prefix}_{frame:04}.exr"
        pixels = np.full((size, size, 4), frame / 32, dtype=np.float32)
        pixels[:, :, 3] = 1
        pic.pixels.foreach_set(pixels.ravel())
        pic.update()
        pic.save_render(str(path), scene=scene)
    bpy.data.images.remove(pic)
    movie = bpy.data.images.load(str(wd / f"{prefix}_0001.exr"), check_existing=False)
    movie.alpha_mode = "PREMUL"
    movie.source = "SEQUENCE"
    src = tree.nodes.new("CompositorNodeImage")
    src.image = movie
    src.frame_start = 1
    src.frame_duration = 16
    src.frame_offset = 0
    src.use_auto_refresh = True
    src.use_cyclic = True
    return src


a = sequence("first", 32)
b = sequence("second", 16)
b.frame_offset = 1
source = api.new(tree, key, "source")
gain = tree.nodes.new("CompositorNodeExposure")
gain.inputs["Exposure"].default_value = 1
dest = api.new(tree, key, "combine")
assert len(dest.inputs) == 4
offset = tree.nodes.new("FunctionNodeInputInt")
offset.integer = 1
tree.links.new(offset.outputs[0], dest.inputs[2])
tree.links.new(a.outputs[0], source.inputs[0])
tree.links.new(source.outputs[0], gain.inputs[0])
tree.links.new(gain.outputs[0], dest.inputs[0])
tree.links.new(b.outputs[0], dest.inputs[1])
tree.links.new(dest.outputs[0], tree.nodes.new("NodeGroupOutput").inputs[0])
tree_name = tree.name
names = [n.name for n in (a, b, source, gain, dest, offset)]
project = str(wd / "timeline.blend")
bpy.ops.wm.save_as_mainfile(filepath=project)
bpy.ops.wm.open_mainfile(filepath=project, use_scripts=False)
scene = ctx.scene
r = scene.render
tree = bpy.data.node_groups[tree_name]
a, b, source, gain, dest, offset = [tree.nodes[name] for name in names]
assert len(dest.inputs) == 4 and all(dest.inputs[i].is_linked for i in range(3))
print("PASS saved and reopened visible sequence socket graph", flush=True)


def trial(frame, error=None):
    scene.frame_set(frame)
    before = api.status(key)["requests"]
    path = wd / "result.exr"
    path.unlink(missing_ok=True)
    r.filepath = str(path)
    try:
        ok = bpy.ops.render.render(write_still=True) == {"FINISHED"}
    except RuntimeError:
        ok = False
    status = api.status(key)
    print("SEQUENCE", frame, r.compositor_device, status["message"], flush=True)
    assert scene.frame_current == frame
    if error:
        assert not ok and not path.exists() and error in status["message"], status
        return
    assert ok and path.is_file() and status["gpu_staging"] == (r.compositor_device == "GPU"), status
    # Exactly one invocation per unique producer time and one consumer.
    times = [frame, frame + offset.integer + 2, frame + dest.inputs[3].default_value]
    assert status["requests"] - before == 1 + len(set(times)), (before, status)
    pic = bpy.data.images.load(str(path), check_existing=False)
    pixels = np.array(pic.pixels[:]).reshape(-1, 4)
    bpy.data.images.remove(pic)
    exposure = gain.inputs["Exposure"]
    gain_value = np.exp2(times) if exposure.is_linked else 2**exposure.default_value
    expected = np.array([*times, frame - 3 + b.frame_offset]) / 32
    expected[:3] *= gain_value
    np.testing.assert_allclose(pixels, np.broadcast_to(expected, pixels.shape), atol=1e-6, rtol=0)


for device in ("CPU", "GPU"):
    r.compositor_device = device
    for frame in [7, 11, 4, 7]:
        trial(frame)
    clock = tree.nodes.new("CompositorNodeSceneTime")
    tree.links.new(clock.outputs["Frame"], gain.inputs["Exposure"])
    trial(7)
    offset.integer = -2
    trial(7)
    offset.integer = -4
    trial(7)
    tree.nodes.remove(clock)
    offset.integer = 3
    gain.inputs["Exposure"].default_value = 0
    trial(7)
    trial(3, "SEQUENCE_OUT_OF_RANGE")
    trial(13, "SEQUENCE_OUT_OF_RANGE")
    dest.inputs[3].default_value = -1.5
    trial(7, "SEQUENCE_SUBFRAME_UNAVAILABLE")
    dest.inputs[3].default_value = -2
    offset.integer = 1
    gain.inputs["Exposure"].default_value = 1
    trial(7)
    missing = wd / "second_0005.exr"
    held = missing.rename(missing.with_suffix(".held"))
    try:
        trial(7, "SEQUENCE_MISSING_FRAME")
    finally:
        held.rename(missing)
    trial(7)
    # Only this requested frame is large. 896² × RGBA32F fits twice but not three
    # times in the 32 MiB package budget. Include retained sample storage.
    held = missing.rename(missing.with_suffix(".held"))
    try:
        big = bpy.data.images.new("Wide", 896, 896, alpha=True, float_buffer=True)
        big.save_render(str(missing), scene=scene)
        bpy.data.images.remove(big)
        b.image.reload()
        trial(7, "BUDGET_EXCEEDED")
    finally:
        missing.unlink(missing_ok=True)
        held.rename(missing)
        b.image.reload()
    trial(7)
    print("PASS", device, "sparse offsets, varying domains, deduplication, seek, cache, budget and recovery")
