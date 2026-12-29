# SPDX-License-Identifier: GPL-3.0-or-later
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import *

key = "qx_ipc@0.1.0"
rest = [(-0.11, -0.10, 0.045), (0.12, -0.10, 0.045), (0.0, 0.12, 0.045), (0.0, 0.0, 0.28)]
solid = [(-0.62, -0.5, 0.0), (0.62, -0.5, 0.0), (0.0, 0.68, 0.0), (0.0, 0.0, -0.31)]
faces = [(0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)]


def tetra(name, p, rev):
    shape = bpy.data.meshes.new(name)
    shape.from_pydata(p, [], [tuple(reversed(f)) if rev else f for f in faces])
    shape.update()
    ob = bpy.data.objects.new(name, shape)
    scene.collection.objects.link(ob)
    return ob


soft = tetra("FEM   /   Gel", rest, False)
hard = tetra("ABD   /   Fixed", solid, True)
scene.frame_start = 1
scene.frame_end = 14
scene.render.fps = 50
ctx.preferences.filepaths.save_version = 0
ctx.view_layer.objects.active = soft
soft.select_set(True)
g, a, z, m = tree(soft, "01   |   IPC contact")
a.location = -550, 250
z.location = 390, 210
step = api._new_from_menu(g, key, "step", scene)
step.location = 0, 225
info = g.nodes.new("GeometryNodeObjectInfo")
info.location = -320, 75
info.transform_space = "RELATIVE"
info.inputs["Object"].default_value = hard
g.links.new(a.outputs[0], step.inputs[0])
g.links.new(info.outputs["Geometry"], step.inputs[1])
g.links.new(step.outputs[0], z.inputs[0])


def state(f):
    scene.frame_set(f)
    mesh = soft.evaluated_get(ctx.evaluated_depsgraph_get()).data
    print(
        "IPC",
        f,
        api.status(key)["message"],
        api.status(key)["requests"],
        [v.co.z for v in mesh.vertices],
        flush=True,
    )
    assert "ipc_rest" in mesh.attributes and "velocity" in mesh.attributes
    return np.array(
        [tuple(v.co) + tuple(w.vector) for v, w in zip(mesh.vertices, mesh.attributes["velocity"].data)]
    )


states = {}
for i in range(1, 15):
    states[i] = state(i)
for i in [14, 7, 2, 11]:
    assert np.allclose(states[i], state(i), atol=1.0e-6)
assert 0.006 < states[11][0, 2] < 0.011
bpy.ops.wm.save_as_mainfile(filepath=str(profile / "draft.blend"))
assert bpy.ops.object.simulation_nodes_cache_bake(selected=False) == {"FINISHED"}
expected = state(11)
assert np.allclose(states[11], expected, atol=1.0e-6)
print("IPC STATUS", api.status(key), flush=True)
np.save(kit / "ipc_states.npy", np.stack(list(states.values())))
bpy.ops.wm.save_as_mainfile(filepath=str(kit / "ipc.baked.blend"))
bpy.ops.wm.open_mainfile(filepath=str(kit / "ipc.baked.blend"), load_ui=False, use_scripts=False)
soft = bpy.data.objects["FEM   /   Gel"]
scene = ctx.scene
prev = api.status(key)["requests"]
for i in (11, 3, 6, 7, 11):
    assert np.allclose(states[i], state(i), atol=1.0e-6)
assert prev == api.status(key)["requests"]
print("IPC BAKE PASS")
from mathutils import Vector


def material(name, color, metal, rough, glass=0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    p = m.node_tree.nodes.get("Principled BSDF")
    for k, v in [
        ("Base Color", color + (1,)),
        ("Metallic", metal),
        ("Roughness", rough),
        ("Transmission Weight", glass),
        ("IOR", 1.42),
    ]:
        p.inputs[k].default_value = v
    m.diffuse_color = color + (1,)
    return m


gel = material("Citrine", (1, 0.26, 0.026), 0.18, 0.13, 0.67)
onyx = material("Midnight", (0.009, 0.028, 0.065), 0.76, 0.22)
foil = material("Amber", (0.78, 0.36, 0.071), 0.87, 0.27)
hard = bpy.data.objects["ABD   /   Fixed"]
hard.data.materials.append(onyx)
soft.data.materials.append(gel)
for ob, b in ((soft, 0.019), (hard, 0.008)):
    mod = ob.modifiers.new("Polished edges", "BEVEL")
    mod.width = b
    mod.segments = 7
    mod.harden_normals = True
    ob.modifiers.new("Face normals", "WEIGHTED_NORMAL")
# Downstream native geometry is independent of simulation state.
g, a, z, _ = tree(soft, "03   |   Surface finish")
a.location = -300, 80
z.location = 300, 80
p = g.nodes.new("GeometryNodeSetMaterial")
p.inputs["Material"].default_value = gel
g.links.new(a.outputs[0], p.inputs[0])
g.links.new(p.outputs[0], z.inputs[0])
for r in (0.159, 0.169, 0.215, 0.218, 0.254):
    bpy.ops.mesh.primitive_torus_add(
        major_radius=r, minor_radius=0.00067, major_segments=160, minor_segments=6, location=(0, 0, 0.0001)
    )
    ctx.object.data.materials.append(foil)


def aim(o):
    o.rotation_euler = (Vector((0, 0, 0.11)) - o.location).to_track_quat("-Z", "Y").to_euler()


for loc, power, col, w, h in [
    ((-0.4, 0.2, 0.47), 32, (1, 0.65, 0.38), 0.22, 0.5),
    ((0.5, 0.3, 0.26), 23, (0.42, 0.78, 1), 0.07, 0.48),
    ((-0.2, -0.4, 0.37), 16, (1, 1, 1), 0.39, 0.17),
    ((0, 0.58, 0.1), 5, (0.21, 0.55, 1), 1.0, 0.1),
]:
    bpy.ops.object.light_add(type="AREA", location=loc)
    l = ctx.object
    l.data.shape = "RECTANGLE"
    l.data.energy = power
    l.data.size = w
    l.data.size_y = h
    l.data.color = col
    aim(l)
bpy.ops.object.camera_add(location=(0.42, -1.14, 0.56))
scene.camera = ctx.object
aim(scene.camera)
scene.camera.data.lens = 82
scene.world.use_nodes = True
scene.world.node_tree.nodes.get("Background").inputs[0].default_value = (0.013, 0.038, 0.09, 1)
scene.view_settings.look = "AgX - Medium High Contrast"
scene.view_settings.exposure = -0.65
bpy.ops.object.select_all(action="DESELECT")
soft.select_set(True)
ctx.view_layer.objects.active = soft
for area in ctx.screen.areas:
    if area.type == "VIEW_3D":
        area.spaces.active.region_3d.view_perspective = "CAMERA"
        area.spaces.active.overlay.show_overlays = False
        area.spaces.active.shading.color_type = "MATERIAL"
scene.render.engine = "CYCLES"
scene.cycles.samples = 32
scene.cycles.use_denoising = True
scene.render.resolution_x = 1080
scene.render.resolution_y = 720
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = "//qx_ipc.png"
scene.frame_set(6)
bpy.ops.wm.save_as_mainfile(filepath=str(kit / "qx_ipc.blend"), compress=True)
prefs = ctx.preferences.addons["cycles"].preferences
prefs.compute_device_type = "OPTIX"
prefs.get_devices()
for d in prefs.devices:
    d.use = d.type == "OPTIX"
scene.cycles.device = "GPU"
scene.render.filepath = str(kit / "qx_ipc.png")
assert bpy.ops.render.render(write_still=True) == {"FINISHED"}
assert prev == api.status(key)["requests"]
print("IPC RENDER PASS")
