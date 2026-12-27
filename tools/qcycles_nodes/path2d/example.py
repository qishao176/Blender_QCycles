# SPDX-License-Identifier: GPL-2.0-or-later
"""Run once in the Text Editor of an empty scene after installing Motion Graphics."""

import bpy


def make_image(tree, name, location, width, height, color):
    image = bpy.data.images.new(name, width, height, alpha=True)
    image.pixels[:] = [c for y in range(height) for x in range(width)
                       for c in color(x - width // 2, y - height // 2)]
    image.update()
    image.pack()
    node = tree.nodes.new("CompositorNodeImage")
    node.image = image
    node.location = location
    node.hide = True
    return node


def grid(x, y):
    value = 0.12 if not x or not y else 0.05 if not x % 30 or not y % 30 else 0
    return (0.04 + value, 0.09 + value, 0.15 + value, 1)


def marker(x, y):
    radius = (x * x + y * y) ** 0.5
    if radius < 14:
        return (1, 0.33, 0.05, 1)
    if 17 < radius < 20:
        return (1, 0.81, 0.48, 1)
    return (0, 0, 0, 0)


def create():
    api = bpy.qcycles_nodes
    key = "qx_path2d@0.1.0"
    if not any(package["key"] == key for package in api.packages()):
        raise RuntimeError("Install and enable Motion Graphics first")
    scene = bpy.context.scene
    if scene.compositor_effects:
        raise RuntimeError("Use a new scene without existing compositor effects")

    # Native Blender data. No object transform, Python driver or embedded script.
    curve = bpy.data.curves.new("Motion Path", 'CURVE')
    curve.dimensions = '2D'
    spline = curve.splines.new('BEZIER')
    coords = [(-296, -96), (-155, 116), (0, 0), (150, -115), (290, 92)]
    spline.bezier_points.add(len(coords) - 1)
    for p, (x, y) in zip(spline.bezier_points, coords):
        p.co = x, y, 0
        p.handle_left_type = p.handle_right_type = 'AUTO'

    tree = bpy.data.node_groups.new("Bezier Motion", "CompositorNodeTree")
    tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    scene.compositor_effects.new("Bezier Motion").node_group = tree
    path = api.new(tree, key, "path")
    path.location, path.width = (-450, 180), 220
    path.curve = curve
    path.show_curve_gizmo = True

    width, height = 720, 420
    background = make_image(tree, "Grid", (-180, 365), width, height, grid)
    dot = make_image(tree, "Marker", (-450, 265), width, height, marker)
    transform = tree.nodes.new("CompositorNodeTransform")
    transform.location = (-175, 260)
    tree.links.new(dot.outputs[0], transform.inputs[0])
    for axis in ("X", "Y"):
        tree.links.new(path.outputs[axis], transform.inputs[axis])
    over = tree.nodes.new("CompositorNodeAlphaOver")
    over.location = (35, 285)
    tree.links.new(background.outputs[0], over.inputs[0])
    tree.links.new(transform.outputs[0], over.inputs[1])
    viewer = tree.nodes.new("CompositorNodeViewer")
    out = tree.nodes.new("NodeGroupOutput")
    viewer.location, out.location = (260, 285), (260, 120)
    for destination in (viewer, out):
        tree.links.new(over.outputs[0], destination.inputs[0])
    tree.nodes.active = viewer
    for node in tree.nodes:
        node.select = node == path
    tree.nodes.active = path
    render = scene.render
    render.resolution_x, render.resolution_y, render.resolution_percentage = width, height, 100
    render.use_compositing = True
    render.compositor_device = "CPU"
    scene.frame_start, scene.frame_end = 1, 97
    for at, value in ((1, 0), (97, 1)):
        path.inputs[0].default_value = value
        path.inputs[0].keyframe_insert(data_path="default_value", frame=at)
    scene.frame_set(49)
    tree.update_tag()
    return tree, path, curve


if __name__ == "__main__":
    create()
