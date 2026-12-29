# SPDX-License-Identifier: GPL-3.0-or-later
import bpy, os, sys
from pathlib import Path
import numpy as np

ctx = bpy.context
kit = Path(os.environ["QX_TEST_KIT"])
repo = next(r for r in ctx.preferences.extensions.repos if r.module == "user_default")
profile = Path(os.environ["BLENDER_USER_RESOURCES"]).resolve()
assert profile.parent == kit.resolve() and profile.name.startswith("qx-scene-")
assert Path(repo.directory).resolve().is_relative_to(profile)
ctx.preferences.extensions.use_node_extensions = True
api = bpy.qcycles_nodes
key = "qx_surface@0.1.0"
which = Path(sys.argv[sys.argv.index("-P") + 1]).stem
for name in ("qx_ipc",) if which == "ipc" else ("qx_surface", "qx_sph"):
    assert bpy.ops.extensions.package_install_files(
        filepath=str(kit / (name + ".zip")), repo=repo.module, enable_on_install=True
    ) == {"FINISHED"}
    with bpy.data.libraries.load(str(Path(repo.directory) / name / "assets.blend"), assets_only=True) as (
        lib,
        selected,
    ):
        assert lib.node_groups
    print("REGISTERED", name, flush=True)
scene = ctx.scene
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)


def obj(name, points):
    data = bpy.data.meshes.new(name)
    data.from_pydata(points, [], [])
    data.update()
    ob = bpy.data.objects.new(name, data)
    scene.collection.objects.link(ob)
    return ob


def tree(ob, name):
    g = bpy.data.node_groups.new(name, "GeometryNodeTree")
    for direction in ("INPUT", "OUTPUT"):
        g.interface.new_socket(name="Geometry", in_out=direction, socket_type="NodeSocketGeometry")
    mod = ob.modifiers.new(name, "NODES")
    mod.node_group = g
    mod.bake_target = "PACKED"
    a = g.nodes.new("NodeGroupInput")
    z = g.nodes.new("NodeGroupOutput")
    return g, a, z, mod


def sample(ob):
    mesh = ob.evaluated_get(ctx.evaluated_depsgraph_get()).data
    info = api.status(key)
    print("RESULT", len(mesh.vertices), len(mesh.edges), len(mesh.polygons), info, flush=True)
    assert "OK" in info["message"]
    if not mesh.vertices:
        return
    a = np.array([p.vector[:] for p in mesh.attributes["velocity"].data])
    d = np.array([p.value for p in mesh.attributes["density"].data])
    assert np.isfinite(a).all() and np.isfinite(d).all()
    print("FIELDS", a.min(axis=0), a.max(axis=0), d.min(), d.max(), flush=True)
    return len(mesh.vertices), a, d


if which == "common":
    for n in (5, 0, 9):
        ob = obj(
            "Particles",
            [(i * 0.05, j * 0.05, k * 0.05) for i in range(n) for j in range(n) for k in range(n)],
        )
        for v in ob.data.attributes.new("velocity", "FLOAT_VECTOR", "POINT").data:
            v.vector = (0.75, -1, 2)
        for d in ob.data.attributes.new("density", "FLOAT", "POINT").data:
            d.value = 1000.0
        g, a, z, m = tree(ob, "Liquid")
        node = api._new_from_menu(g, key, "surface", scene)
        g.links.new(a.outputs[0], node.inputs[0])
        g.links.new(node.outputs[0], z.inputs[0])
        rec = sample(ob)
        if n:
            assert (
                rec[0] > 100
                and np.allclose(rec[1], [0.75, -1, 2], atol=1e-4)
                and np.allclose(rec[2], 1000, atol=0.002)
            )
        else:
            assert rec is None
    print("SIMPLE PASS")
