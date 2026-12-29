# SPDX-License-Identifier: GPL-3.0-or-later
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import *
from mathutils import Vector
import math

bpy.ops.wm.open_mainfile(filepath=str(kit / "cascade.blend"), load_ui=False, use_scripts=False)
scene = ctx.scene
ctx.preferences.filepaths.save_version = 0
initial = bpy.data.objects["01   /   Cascade"]
disc = bpy.data.objects["03   /   Deflector"]
source = bpy.data.objects["02   /   Nozzle"]
scene.frame_set(15)
g = initial.modifiers[-1].node_group


def material(name, color, metal, rough, glass=0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    p = m.node_tree.nodes.get("Principled BSDF")
    for k, v in [
        ("Base Color", color + (1,)),
        ("Metallic", metal),
        ("Roughness", rough),
        ("Transmission Weight", glass),
        ("IOR", 1.335),
    ]:
        p.inputs[k].default_value = v
    m.diffuse_color = color + (1,)
    return m


water = material("01 · Fluorite", (0.18, 0.72, 0.81), 0.08, 0.085, 0.88)
titanium = material("02 · Brushed gold", (0.58, 0.215, 0.043), 0.86, 0.23)
slate = material("03 · Satin", (0.015, 0.035, 0.055), 0.42, 0.33)
base = material("04 · Blue enamel", (0.006, 0.013, 0.032), 0.21, 0.36)
silver = material("05 · Silver", (0.47, 0.64, 0.7), 0.88, 0.16)


def disk(name, r, z, d, m, parent=None, x=0, bevel=0.006):
    bpy.ops.mesh.primitive_cylinder_add(vertices=128, radius=r, depth=d, location=(x, 0, z))
    o = ctx.object
    o.name = name
    o.data.materials.append(m)
    o.parent = parent
    for f in o.data.polygons:
        f.use_smooth = len(f.vertices) == 4
    b = o.modifiers.new("Edge highlights", "BEVEL")
    b.width = bevel
    b.segments = 4
    return o


disk("Emitter", 0.166, 0.695, 0.29, slate, x=-0.09)
disk("Collar", 0.171, 0.607, 0.074, titanium, x=-0.09)
disk("Lip", 0.151, 0.55, 0.045, silver, x=-0.09)
disk("Bore", 0.14, 0.529, 0.01, slate, x=-0.09, bevel=0.002)
disk("Deflector", 0.353, -0.017, 0.053, titanium, disc)
disk("Inlay", 0.328, -0.046, 0.012, silver, disc, bevel=0.003)
disk("Foot", 0.315, -0.069, 0.041, slate, disc)
disk("Shaft", 0.174, -0.245, 0.35, titanium, disc)
disk("Stage", 12, -0.48, 0.12, base)
for r in (0.73, 0.74, 0.95, 1.1, 1.113):
    bpy.ops.mesh.primitive_torus_add(
        major_radius=r, minor_radius=0.002, major_segments=180, minor_segments=6, location=(0, 0, -0.418)
    )
    ctx.object.data.materials.append(silver)


def aim(o, target):
    o.rotation_euler = (Vector(target) - o.location).to_track_quat("-Z", "Y").to_euler()


def light(name, pos, wh, color, power, target=(0, 0, 0.15)):
    bpy.ops.object.light_add(type="AREA", location=pos)
    l = ctx.object
    l.name = name
    l.data.shape = "RECTANGLE"
    l.data.energy = power
    l.data.size, l.data.size_y = wh
    l.data.color = color
    aim(l, target)


light("North", (-1, 1.25, 1.8), (2, 0.52), (0.58, 0.84, 1), 125)
light("Rim", (1.4, 0.65, 0.41), (0.19, 2), (0.27, 0.72, 1), 68)
light("Amber", (-1.1, -0.13, 0.32), (0.17, 1.26), (1, 0.52, 0.26), 38)
light("Softbox", (0, -1.1, 1.62), (1.4, 0.95), (0.82, 0.91, 1), 64)
light("Cyan", (0.03, 1.45, -0.21), (2.4, 0.3), (0.13, 0.43, 1), 47)
bpy.ops.object.camera_add(location=(1.03, -2.28, 1.01))
camera = ctx.object
aim(camera, (-0.01, 0, 0.165))
camera.data.lens = 49
scene.camera = camera
scene.world.color = (0.012, 0.03, 0.053)
scene.world.use_nodes = True
scene.world.node_tree.nodes.get("Background").inputs[0].default_value = (0.035, 0.06, 0.14, 1)
scene.render.resolution_x, scene.render.resolution_y = 1280, 800
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.film_transparent = False
scene.cycles.samples = 20
scene.cycles.use_denoising = True
scene.cycles.max_bounces = 8
scene.view_settings.look = "AgX - Medium High Contrast"
scene.view_settings.exposure = -0.3
bpy.ops.object.select_all(action="DESELECT")
initial.select_set(True)
ctx.view_layer.objects.active = initial
for a in ctx.screen.areas:
    if a.type == "VIEW_3D":
        a.spaces.active.region_3d.view_perspective = "CAMERA"
        a.spaces.active.overlay.show_overlays = False
        a.spaces.active.shading.color_type = "MATERIAL"
        a.spaces.active.shading.light = "STUDIO"
for n in g.nodes:
    if n.bl_idname == "GeometryNodeSetMaterial":
        n.inputs["Material"].default_value = water


def render(name):
    scene.render.filepath = "//" + name + ".png"
    bpy.ops.wm.save_as_mainfile(filepath=str(kit / (name + ".blend")), compress=True)
    prefs = ctx.preferences.addons["cycles"].preferences
    prefs.compute_device_type = "OPTIX"
    prefs.get_devices()
    for d in prefs.devices:
        d.use = d.type == "OPTIX"
    scene.cycles.device = "GPU"
    scene.cycles.samples = 8 if "draft" in sys.argv else 40
    scene.render.resolution_percentage = 50 if "draft" in sys.argv else 100
    scene.render.filepath = str(kit / (name + ".png"))
    print("RENDER", name, api.status("qx_sph@0.1.0"), api.status(key), flush=True)
    assert bpy.ops.render.render(write_still=True) == {"FINISHED"}
    scene.render.resolution_percentage = 100
    scene.cycles.device = "CPU"
    scene.cycles.samples = 20


render("qx_surface")
if "draft" not in sys.argv:
    initial.modifiers.remove(initial.modifiers[-1])
    bpy.data.node_groups.remove(g)
    g, a, z, m = tree(initial, "02   |   Suspended droplets")
    a.location = -530, 200
    z.location = 550, 200

    def new(t, x, y):
        n = g.nodes.new(t)
        n.location = x, y
        return n

    ico = new("GeometryNodeMeshIcoSphere", -530, -70)
    ico.inputs["Radius"].default_value = 0.0185
    ico.inputs["Subdivisions"].default_value = 2
    mat = new("GeometryNodeSetMaterial", -290, -70)
    mat.inputs["Material"].default_value = water
    g.links.new(ico.outputs[0], mat.inputs[0])
    smooth = new("GeometryNodeSetShadeSmooth", -70, -70)
    g.links.new(mat.outputs[0], smooth.inputs[0])
    inst = new("GeometryNodeInstanceOnPoints", 180, 180)
    g.links.new(a.outputs[0], inst.inputs["Points"])
    g.links.new(smooth.outputs[0], inst.inputs["Instance"])
    g.links.new(inst.outputs[0], z.inputs[0])
    render("qx_sph")
print("ART PASS", flush=True)
