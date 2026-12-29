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


def port(name, typ, **kw):
    return dict(name=name, id=name, type="NodeSocket" + typ, structure="SINGLE", **kw)


params = [
    port("index", "Int", default=16777217, soft_min=-1, soft_max=20000000),
    port("enabled", "Bool", default=True),
    port("caption", "String", default="海水"),
    port("mode", "Menu", default=9, items=[dict(id=9, name="Soft"), dict(id=27, name="Hard")]),
]
spec = dict(
    id="qx_parameters",
    version="0.1.0",
    worker="worker.exe",
    protocol=1,
    platform="windows-x64",
    budget_mb=32,
    dependencies={},
    nodes=[],
)
for tree, effect, extra, out in [
    ("Geometry", "mesh", [port("source", "Geometry")], port("result", "Geometry", **{"from": "source"})),
    ("Compositor", "color", [], port("result", "Color")),
]:
    spec["nodes"].append(
        dict(
            id=effect,
            label=effect,
            schema=dict(version=1, tree=tree + "NodeTree", inputs=params + extra, outputs=[out]),
        )
    )
spec["nodes"][-1].update(compute="cpu", gpu_compositor="stage")
spec["nodes"].append(
    dict(
        id="canvas",
        label="Canvas",
        compute="cpu",
        gpu_compositor="stage",
        schema=dict(
            version=1,
            tree="CompositorNodeTree",
            inputs=[port("test", "Int"), dict(port("source", "Color"), structure="DYNAMIC")],
            outputs=[dict(port("result", "Color"), structure="CANVAS")],
        ),
    )
)
with zipfile.ZipFile("qx_parameters.zip", "w") as z:
    z.write("worker.exe")
    z.writestr("nodes.json", json.dumps(spec))
    z.writestr(
        "blender_manifest.toml",
        """schema_version = "1.0.0"
id = "qx_parameters"
version = "0.1.0"
name = "Parameter Test"
tagline = "Verify typed inputs"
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
    filepath=str(wd / "qx_parameters.zip"), repo=repo.module, enable_on_install=True
) == {"FINISHED"}
key = "qx_parameters@0.1.0"
ob = ctx.object
g = bpy.data.node_groups.new("Shape", "GeometryNodeTree")
for s in ("INPUT", "OUTPUT"):
    g.interface.new_socket(name="Geometry", socket_type="NodeSocketGeometry", in_out=s)
ob.modifiers.new("Test", "NODES").node_group = g
m = api.new(g, key, "mesh")
g.links.new(g.nodes.new("NodeGroupInput").outputs[0], m.inputs[-1])
g.links.new(m.outputs[0], g.nodes.new("NodeGroupOutput").inputs[0])
scene = ctx.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 1
scene.cycles.use_denoising = False
r = scene.render
r.resolution_x = r.resolution_y = 32
r.resolution_percentage = 100
r.use_compositing = True
r.compositor_device = "CPU"
r.compositor_precision = "FULL"
r.image_settings.file_format = "OPEN_EXR"
r.image_settings.color_depth = "32"
t = bpy.data.node_groups.new("Color", "CompositorNodeTree")
t.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
scene.compositor_effects.new("Test").node_group = t
c = api.new(t, key, "color")
t.links.new(c.outputs[0], t.nodes.new("NodeGroupOutput").inputs[0])


def check(value):
    point = bpy.data.objects["Cube"].evaluated_get(ctx.evaluated_depsgraph_get()).data.vertices[0]
    print("POSITION", point.co[:], api.status(key)["message"], flush=True)
    assert point.co.x == value
    ctx.scene.render.filepath = str(wd / "fields.exr")
    assert bpy.ops.render.render(write_still=True) == {"FINISHED"}
    pic = bpy.data.images.load(str(wd / "fields.exr"), check_existing=False)
    print("COLOR", pic.pixels[:4], api.status(key)["message"], flush=True)
    assert np.allclose(pic.pixels[:4], [value / 32, 2, -0.25, 1])
    bpy.data.images.remove(pic)


print("TYPED", [(s.bl_idname, s.default_value) for s in c.inputs], flush=True)
check(9)
for n in (c, m):
    n.inputs[3].default_value = "Hard"
    for s in n.inputs[:4]:
        animated = s.bl_rna.properties["default_value"].is_animatable
        print("keyframes", s.bl_idname, animated, flush=True)
        assert animated == (s.bl_idname in {"NodeSocketInt", "NodeSocketBool"})
        if animated:
            assert s.keyframe_insert(data_path="default_value", frame=1)
check(27)
menus = []
for tree, target in [(g, m), (t, c)]:
    for index, (suffix, name, value) in enumerate(
        [
            ("Int", "integer", 16777217),
            ("Bool", "boolean", True),
            ("String", "string", "海水"),
            ("Menu", "value", "Soft"),
        ]
    ):
        src = tree.nodes.new("FunctionNodeInput" + suffix)
        link = tree.links.new(src.outputs[0], target.inputs[index])
        setattr(src, name, value)
        assert link.is_valid and link.from_socket.type == link.to_socket.type
        if suffix == "Menu":
            menus.append(src)
check(9)
for src in menus:
    src.value = "Hard"
check(27)
print("PASS linked Int, Bool, String and Menu in both node trees", flush=True)
bpy.ops.wm.save_as_mainfile(filepath=str(wd / "test.blend"))
bpy.ops.wm.open_mainfile(filepath=str(wd / "test.blend"), use_scripts=False)
check(27)
print("PASS typed inputs")

scene = ctx.scene
bpy.data.objects["Cube"].modifiers.clear()
ctx.view_layer.update()
tree = scene.compositor_effects[0].node_group
dest = next(n for n in tree.nodes if n.type == "GROUP_OUTPUT")
node = api.new(tree, key, "canvas")
tree.links.new(node.outputs[0], dest.inputs[0])
one = tree.nodes.new("CompositorNodeImage")
one.image = bpy.data.images.new("One pixel", 1, 1, float_buffer=True)


def sample(mode, error=None):
    node.inputs[0].default_value = mode
    destfile = wd / (str(mode) + ".exr")
    scene.render.filepath = str(destfile)
    if destfile.exists():
        destfile.unlink()
    try:
        ok = bpy.ops.render.render(write_still=True) == {"FINISHED"}
    except RuntimeError:
        ok = False
    info = api.status(key)
    print("CANVAS", mode, info["message"], "written", destfile.exists(), flush=True)
    if error:
        assert not ok and not destfile.exists() and error in info["message"] and not info["pid"]
        return
    assert ok and info["pid"]
    assert info["gpu_staging"] == (device == "GPU"), info
    pic = bpy.data.images.load(str(destfile), check_existing=False)
    np.testing.assert_allclose(
        pic.pixels[(16 * 32 + 16) * 4 : (16 * 32 + 16) * 4 + 4], [2.5, -0.125, mode, 0.5]
    )
    bpy.data.images.remove(pic)
    assert ("WARNING sampled" if mode == 1 else "canvas OK") in info["message"]


for device in ("CPU", "GPU"):
    scene.render.compositor_device = device
    sample(0)
    link = tree.links.new(one.outputs[0], node.inputs[1])
    sample(1)
    tree.links.remove(link)
    for code, error in enumerate(
        (
            "BAD_IMAGE_DOMAIN",
            "BAD_IMAGE_DOMAIN",
            "OUTPUT_BUDGET_EXCEEDED",
            "BAD_OUTPUT_TYPE",
            "BAD_OUTPUT_TYPE",
            "BAD_DECLARATION",
            "NON_FINITE",
            "BAD_OUTPUT_LAYOUT",
        ),
        2,
    ):
        sample(code, error)
        sample(0)
    print("PASS canvas", device, "1x1, single, warning, fault recovery", flush=True)
