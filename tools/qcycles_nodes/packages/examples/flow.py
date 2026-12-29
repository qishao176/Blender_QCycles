# SPDX-License-Identifier: GPL-3.0-or-later
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import *
from mathutils import Vector
import math, time


def node(g, typ, x, y, label=""):
    n = g.nodes.new(typ)
    n.location = x, y
    n.label = label
    return n


def scene_mesh():
    initial = obj(
        "01   /   Cascade",
        [
            (0.041 * x, 0.041 * y, 0.18 + z * 0.041)
            for x in range(-2, 3)
            for y in range(-2, 3)
            for z in range(5)
        ],
    )
    for p in initial.data.attributes.new("velocity", "FLOAT_VECTOR", "POINT").data:
        p.vector = (0.45, 0, -1.6)
    for i, p in enumerate(initial.data.attributes.new("id", "INT", "POINT").data):
        p.value = i
    source = obj(
        "02   /   Nozzle",
        [
            (0.041 * x - 0.09, 0.041 * y, 0.58)
            for x in range(-3, 4)
            for y in range(-3, 4)
            if x * x + y * y <= 10
        ],
    )
    for p in source.data.attributes.new("velocity", "FLOAT_VECTOR", "POINT").data:
        p.vector = (0.5, 0, -2.47)
    disc = obj(
        "03   /   Deflector",
        [
            (0.032 * x, 0.032 * y, -0.032 * z)
            for x in range(-11, 12)
            for y in range(-11, 12)
            for z in range(2)
            if x * x + y * y <= 115
        ],
    )
    for f, xx in ((1, -0.065), (18, 0.045), (36, -0.055)):
        disc.location.x = xx
        disc.keyframe_insert(data_path="location", frame=f)
    source.hide_render = disc.hide_render = True
    source.display_type = disc.display_type = "WIRE"
    g, a, z, m = tree(initial, "01   |   Particle history")
    a.location = -570, 300
    z.location = 330, 260
    flow = api._new_from_menu(g, "qx_sph@0.1.0", "flow", scene)
    assert flow.node_tree.asset_data
    flow.location = 0, 275
    flow.inputs[4].default_value = 0.02
    flow.inputs[5].default_value = -0.235
    g.links.new(a.outputs[0], flow.inputs[0])
    for i, target in enumerate((source, disc)):
        info = node(g, "GeometryNodeObjectInfo", -365, 130 - i * 290, target.name)
        info.inputs["Object"].default_value = target
        info.transform_space = "RELATIVE"
        g.links.new(info.outputs["Geometry"], flow.inputs[1 + i])
        for p in info.outputs:
            if not p.is_linked:
                p.hide = True
    g.links.new(flow.outputs[0], z.inputs[0])
    ctx.view_layer.objects.active = initial
    initial.select_set(True)
    return initial, m, flow


def surface_mod(initial):
    g, a, z, m = tree(initial, "02   |   Liquid surface")
    a.location = -580, 160
    z.location = 690, 160
    cloud = node(g, "GeometryNodeMeshToPoints", -360, 160)
    cloud.mode = "VERTICES"
    cloud.inputs["Radius"].default_value = 0.02
    g.links.new(a.outputs[0], cloud.inputs[0])
    s = api._new_from_menu(g, key, "surface", scene)
    s.location = -120, 160
    s.width = 226
    s.inputs[1].default_value = 0.02
    s.inputs[2].default_value = 0.65
    s.inputs[3].default_value = 0.56
    g.links.new(cloud.outputs[0], s.inputs[0])
    smooth = node(g, "GeometryNodeSetShadeSmooth", 165, 160)
    g.links.new(s.outputs[0], smooth.inputs[0])
    mat = node(g, "GeometryNodeSetMaterial", 415, 160)
    g.links.new(smooth.outputs[0], mat.inputs[0])
    g.links.new(mat.outputs[0], z.inputs[0])
    return mat, s


def measure(initial):
    mesh = initial.evaluated_get(ctx.evaluated_depsgraph_get()).data
    n = len(mesh.vertices)
    pos = np.empty(n * 3, np.float32)
    mesh.vertices.foreach_get("co", pos)
    print(
        "SAMPLE",
        scene.frame_current,
        n,
        len(mesh.polygons),
        api.status("qx_sph@0.1.0")["message"],
        api.status(key)["message"],
        flush=True,
    )
    if n:
        assert "velocity" in mesh.attributes and "density" in mesh.attributes
        rho = np.empty(n, np.float32)
        mesh.attributes["density"].data.foreach_get("value", rho)
        v = np.empty(n * 3, np.float32)
        mesh.attributes["velocity"].data.foreach_get("vector", v)
        assert np.isfinite(pos).all() and np.isfinite(v).all() and np.isfinite(rho).all()
        print(
            "BOUNDS",
            pos.reshape(-1, 3).min(0),
            pos.reshape(-1, 3).max(0),
            "RHO",
            rho.min(),
            rho.max(),
            flush=True,
        )
        if not mesh.polygons:
            ids = [p.value for p in mesh.attributes["id"].data]
            assert len(set(ids)) == len(ids)
    else:
        raise ValueError("Empty geometry")
    return pos.reshape(-1, 3)


scene.frame_start = 1
scene.frame_end = 36
scene.render.fps = 60
scene.render.engine = "CYCLES"
scene.cycles.samples = 8
initial, m, flow = scene_mesh()
print("NATIVE BAKES", [(b.bake_id, b.node.name) for b in m.bakes], flush=True)
for i in range(1, 37):
    scene.frame_set(i)
    if i in (1, 2, 5, 10, 18, 24, 36):
        measure(initial)
# A frame adds exactly one emitter layer before the drain starts removing particles.
assert 125 < len(measure(initial)) < 125 + 35 * 37
print("SPH STATUS", api.status("qx_sph@0.1.0"), flush=True)
scene.frame_set(1)
mat, s = surface_mod(initial)
for f in (1, 2, 3, 4):
    scene.frame_set(f)
    measure(initial)
scene.frame_set(1)
ctx.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(profile / "scratch.blend"))
assert bpy.ops.object.simulation_nodes_cache_bake(selected=False) == {"FINISHED"}
for b in m.bakes:
    print("CACHE", b.bake_id, b.bake_target, flush=True)
before = api.status("qx_sph@0.1.0")["requests"]
for f in (18, 2, 36, 18):
    scene.frame_set(f)
    coords = measure(initial)
    if f == 18:
        ordered = coords[np.lexsort(coords.T)]
        if "first" in globals():
            np.testing.assert_allclose(first, ordered, atol=1e-6)
        else:
            first = ordered
assert api.status("qx_sph@0.1.0")["requests"] == before
print("PACKED COMPLETE", flush=True)
bpy.ops.wm.save_as_mainfile(filepath=str(kit / "cascade.blend"))
