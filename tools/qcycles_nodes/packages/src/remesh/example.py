# SPDX-License-Identifier: GPL-3.0-or-later
"""Procedural comparison scene. Used only by verify_remesh.py in a clean Blender process."""
import math

import bpy
from mathutils import Vector

KEY = "qx_quad_remesh@0.1.0"
SOURCE = "01 · Dense triangles"
RESULT = "02 · QuadriFlow"


def trefoil(rows=176, columns=28):
    def path(t):
        return 0.6 * Vector((math.sin(t) + 2 * math.sin(2 * t),
                             math.cos(t) - 2 * math.cos(2 * t), -math.sin(3 * t)))

    positions, faces = [], []
    for i in range(rows):
        t = math.tau * i / rows
        center = path(t)
        direction = (path(t + 0.001) - path(t - 0.001)).normalized()
        side = direction.cross(Vector((0, 0, 1))).normalized()
        up = direction.cross(side)
        for j in range(columns):
            a = math.tau * j / columns
            positions.append(center + 0.312 * (side * math.cos(a) + up * math.sin(a)))
            p = i * columns + j
            q = i * columns + (j + 1) % columns
            r = ((i + 1) % rows) * columns + (j + 1) % columns
            s = ((i + 1) % rows) * columns + j
            faces.extend(((p, q, r), (p, r, s)))
    mesh = bpy.data.meshes.new("Trefoil · shared input")
    mesh.from_pydata(positions, [], faces)
    mesh.shade_smooth()
    mesh.update()
    return mesh


def body_material(name, color, roughness=0.43, metallic=0.0):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1)
    mat.use_nodes = True
    shader = mat.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = mat.diffuse_color
    shader.inputs["Roughness"].default_value = roughness
    shader.inputs["Metallic"].default_value = metallic
    return mat


def node(tree, kind, x, y):
    item = tree.nodes.new(kind)
    item.location = (x, y)
    return item


def make_modifier(obj, title):
    tree = bpy.data.node_groups.new(title, 'GeometryNodeTree')
    tree.is_modifier = True
    tree.interface.new_socket(name="Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    tree.interface.new_socket(name="Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    modifier = obj.modifiers.new(name=title, type='NODES')
    modifier.node_group = tree
    return tree


def attach_solver(obj, target, material=None):
    tree = make_modifier(obj, "Quad Remesh")
    source = node(tree, 'NodeGroupInput', -560, 180)
    group = bpy.qcycles_nodes._new_from_menu(tree, KEY, "remesh", bpy.context.scene)
    group.location = (-330, 180)
    group.inputs[1].default_value = target
    tree.links.new(source.outputs[0], group.inputs[0])
    result = group.outputs[0]
    if material:
        smooth = node(tree, 'GeometryNodeSetShadeSmooth', -30, 180)
        assign = node(tree, 'GeometryNodeSetMaterial', 195, 180)
        assign.inputs["Material"].default_value = material
        tree.links.new(result, smooth.inputs[0])
        tree.links.new(smooth.outputs[0], assign.inputs[0])
        result = assign.outputs[0]
    output = node(tree, 'NodeGroupOutput', 440 if material else 35, 180)
    tree.links.new(result, output.inputs[0])
    for item in tree.nodes:
        item.select = item == group
    tree.nodes.active = group
    return group


def overlay(collection, target, color, radius):
    """Render real mesh edges. A shader wireframe would also draw hidden diagonals."""
    title = target.name + " · edges"
    obj = bpy.data.objects.new(title, bpy.data.meshes.new(title))
    collection.objects.link(obj)
    obj.hide_viewport = True
    obj.visible_shadow = False
    tree = make_modifier(obj, title)
    link = tree.links.new
    source = node(tree, 'GeometryNodeObjectInfo', -665, 100)
    source.transform_space = 'RELATIVE'
    source.inputs["Object"].default_value = target
    curves = node(tree, 'GeometryNodeMeshToCurve', -440, 100)
    link(source.outputs["Geometry"], curves.inputs["Mesh"])
    circle = node(tree, 'GeometryNodeCurvePrimitiveCircle', -440, -120)
    circle.inputs["Resolution"].default_value = 6
    circle.inputs["Radius"].default_value = radius
    tubes = node(tree, 'GeometryNodeCurveToMesh', -190, 100)
    link(curves.outputs[0], tubes.inputs["Curve"])
    link(circle.outputs[0], tubes.inputs["Profile Curve"])
    material = node(tree, 'GeometryNodeSetMaterial', 70, 100)
    material.inputs["Material"].default_value = body_material(title, color, 0.66)
    link(tubes.outputs[0], material.inputs[0])
    dest = node(tree, 'NodeGroupOutput', 325, 100)
    link(material.outputs[0], dest.inputs[0])


def mark_asset(tree):
    # This is a local asset only. Adding the package never creates a user asset library.
    tree.asset_mark()
    asset = tree.asset_data
    asset.author = "QCycles Node Kit"
    asset.description = "QuadriFlow remeshing with generated topology fields. Needs qx_quad_remesh."
    for tag in ("QCycles", "QuadriFlow", "Retopology"):
        asset.tags.new(tag)


def make_scene():
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    for collection in list(bpy.data.collections):
        bpy.data.collections.remove(collection)
    bpy.data.orphans_purge(do_recursive=True)
    scene = bpy.context.scene
    scene.name = "QuadriFlow · Topology"
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 16
    scene.cycles.max_bounces = 3
    scene.cycles.diffuse_bounces = 1
    scene.cycles.glossy_bounces = 1
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = 'OPENIMAGEDENOISE'
    scene.cycles.denoising_use_gpu = False
    scene.cycles.use_adaptive_sampling = False
    scene.render.resolution_x, scene.render.resolution_y = 1152, 648
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = "//qx_quad_remesh.png"
    scene.render.use_file_extension = True
    scene.view_settings.view_transform = 'AgX'
    scene.view_settings.look = 'AgX - Medium High Contrast'
    world = bpy.data.worlds.new("Slate")
    scene.world = world
    world.color = (0.1, 0.12, 0.15)

    pair = bpy.data.collections.new("01 · Inspect these meshes")
    studio = bpy.data.collections.new("02 · Render setup")
    scene.collection.children.link(pair)
    scene.collection.children.link(studio)

    def studio_object(name, data, location):
        obj = bpy.data.objects.new(name, data)
        studio.objects.link(obj)
        obj.location = location
        obj.hide_viewport = True
        return obj

    mesh = trefoil()
    mesh.materials.append(body_material("Amber", (0.88, 0.37, 0.13), 0.42, 0.12))
    a = bpy.data.objects.new(SOURCE, mesh)
    b = bpy.data.objects.new(RESULT, mesh)
    pair.objects.link(a)
    pair.objects.link(b)
    for obj, x in ((a, -2.26), (b, 2.26)):
        obj.location = (x, 0.40, 0)
        obj.show_wire = True
        obj.show_all_edges = True
    group = attach_solver(b, 720, body_material("Jade", (0.055, 0.49, 0.42), 0.32, 0.08))
    mark_asset(group.node_tree)
    overlay(studio, a, (0.10, 0.032, 0.009), 0.0038)
    overlay(studio, b, (0.005, 0.03, 0.027), 0.007)
    floor = bpy.data.meshes.new("Slate")
    floor.from_pydata([(-18, -18, 0), (18, -18, 0), (18, 18, 0), (-18, 18, 0)], [], [(0, 1, 2, 3)])
    floor.materials.append(body_material("Matte slate", (0.021, 0.030, 0.046), 0.82))
    studio_object("Backdrop", floor, (0, 0, -1.12))

    for name, location, power, color, size in (
            ("Key", (-3.5, 4.0, 5.5), 630, (1.0, 0.91, 0.80), 4.8),
            ("Fill", (4.5, -1.0, 6.0), 430, (0.81, 0.93, 1.0), 4.5),
            ("Rim", (2.8, 4.8, 2.4), 345, (0.72, 0.87, 1.0), 2.5)):
        light = bpy.data.lights.new(name, 'AREA')
        light.energy, light.color, light.size = power, color, size
        obj = studio_object(name, light, location)
        obj.rotation_euler = (-obj.location).to_track_quat('-Z', 'Y').to_euler()

    ink = body_material("Lettering", (0.8, 0.88, 0.98))
    for x, label in ((-2.26, "DENSE  TRIANGLES"), (2.26, "QUADRIFLOW  QUADS")):
        font = bpy.data.curves.new(label, 'FONT')
        font.size, font.space_character = 0.175, 1.35
        font.body, font.align_x, font.align_y = label, 'CENTER', 'CENTER'
        font.materials.append(ink)
        studio_object(label, font, (x, -2.045, -1.09))

    camera = bpy.data.cameras.new("Topology")
    camera.type = 'ORTHO'
    camera.ortho_scale = 9.34
    scene.camera = studio_object("Camera", camera, (0, 0, 12))
    b.select_set(True)
    bpy.context.view_layer.objects.active = b
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type != 'VIEW_3D':
                continue
            space = area.spaces.active
            space.shading.color_type = 'MATERIAL'
            space.overlay.show_floor = False
            space.overlay.show_axis_x = False
            space.overlay.show_axis_y = False
            space.overlay.show_cursor = False
            space.region_3d.view_rotation = (1, 0, 0, 0)
            space.region_3d.view_location = (0, 0, 0)
            space.region_3d.view_distance = 6.5
            space.region_3d.view_perspective = 'ORTHO'
    text = bpy.data.texts.new("Quick start · 使用说明")
    text.write("先启用 QCycles 的节点扩展并安装 qx_quad_remesh.zip。\n"
               "选择右侧物体，在几何节点中调整目标面数、种子和曲率自适应。\n"
               "两侧共用输入网格。渲染时独立的原生节点组显示真实网格边。\n"
               "原网格索引对应最近顶点，需要传递属性时可连接采样索引节点。\n\n"
               "Enable QCycles node extensions and install qx_quad_remesh.zip first.\n"
               "Select the right object and adjust Target Faces or Seed in Geometry Nodes.\n"
               "The meshes share their source. Press F12 to compare the real mesh edges.\n")
    return b
