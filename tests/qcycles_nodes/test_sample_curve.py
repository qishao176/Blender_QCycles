# SPDX-License-Identifier: GPL-2.0-or-later
"""Run with --factory-startup in a disposable BLENDER_USER_RESOURCES directory.
Pass -- <qx_trajectory.zip> after --python test_sample_curve.py. No saved user preferences.
"""
import math
import os
from pathlib import Path
import sys

import bpy


root = Path(os.environ["BLENDER_USER_RESOURCES"]).resolve()
assert (root / ".sample-curve-test").is_file() and not (root / "path.blend").exists()
prefs = bpy.context.preferences.extensions
repo = next(r for r in prefs.repos if r.module == "user_default")
assert Path(repo.directory).resolve().is_relative_to(root)
api = bpy.qcycles_nodes
assert not prefs.use_node_extensions and not api.packages()
scene = bpy.context.scene
render = scene.render
render.resolution_x = render.resolution_y = 8
render.resolution_percentage = 100
render.use_compositing = True
render.compositor_device, render.compositor_precision = "CPU", "FULL"
render.image_settings.file_format = "OPEN_EXR"
render.image_settings.color_mode, render.image_settings.color_depth = "RGBA", "32"
tree = bpy.data.node_groups.new("Path", "CompositorNodeTree")
tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
scene.compositor_effects.new("Path").node_group = tree
out = tree.nodes.new("NodeGroupOutput")
path = tree.nodes.new("CompositorNodeBezierPath")
path.name = "Path"
assert path.mode == 'FACTOR'
assert [s.name for s in path.inputs if s.enabled] == ["Factor"]
assert [s.name for s in path.outputs] == ["Position", "Tangent", "Normal", "X", "Y"]
tree.links.new(path.outputs[0], out.inputs[0])
curve = bpy.data.curves.new("Path", 'CURVE')
curve.dimensions = '2D'
obj = bpy.data.objects.new("Motion", curve)
scene.collection.objects.link(obj)
obj.hide_render = True
users = obj.users
path.object = obj
assert obj.users == users + 1 and not path.show_curve_gizmo
path.show_curve_gizmo = True
spline = curve.splines.new("BEZIER")
spline.bezier_points.add(2)
for p, x in zip(spline.bezier_points, (0, 2, 10)):
    p.co = x, 0, 0
    p.handle_left_type = p.handle_right_type = 'FREE'
    p.handle_left = p.handle_right = p.co


def check(label, expected):
    scene = bpy.context.scene
    dest = root / (label + ".exr")
    scene.render.filepath = str(dest)
    try:
        result = bpy.ops.render.render(write_still=True)
    except RuntimeError as exc:
        assert expected is None and '2D curve object' in str(exc), str(exc)
    else:
        assert expected is not None and result == {"FINISHED"}
    if expected is None:
        assert not dest.exists()
        return
    image = bpy.data.images.load(str(dest), check_existing=False)
    pixels = tuple(image.pixels[:len(expected)])
    bpy.data.images.remove(image)
    assert len(pixels) == len(expected)
    assert all(math.isclose(a, b, abs_tol=1e-5) for a, b in zip(expected, pixels)), (
        label, expected, pixels)
    print("PASS", label, pixels, flush=True)


assert path.inputs["Factor"].inferred_structure_type == "SINGLE"
assert all(s.inferred_structure_type == "SINGLE" for s in path.outputs)
# Unequal segments with collapsed handles distinguish arc length from local parameter.
for label, t, x in (("start", -1, 0), ("middle", 0.5, 5), ("end", 2, 10)):
    path.inputs["Factor"].default_value = t
    check(label, (x, 0, 0))
obj.location = (20, -3, 10)
obj.scale = (2, 5, 1)
obj.rotation_euler.z = math.pi / 2
path.inputs["Factor"].default_value = 0.5
check("transform", (20, 7, 0))
tree.links.new(path.outputs["Tangent"], out.inputs[0])
check("rotated", (0, 1, 0))
tree.links.new(path.outputs["Position"], out.inputs[0])
path.mode = 'LENGTH'
path.inputs["Length"].default_value = 5
check("scaled_length", (20, 2, 0))
# Replacing the object's data must re-evaluate the same node, without stale pointers.
other = curve.copy()
other.splines[0].bezier_points[0].co.x = 1
obj.data = other
path.inputs["Length"].default_value = 0
check("alternate_data", (20, -1, 0))
obj.data = curve
bpy.data.curves.remove(other)
check("restored_data", (20, -3, 0))
obj.location = (0, 0, 0)
obj.rotation_euler.z = 0
obj.scale = (1, 1, 1)
assert [s.name for s in path.inputs if s.enabled] == ["Length"]
for t, x in ((-1, 0), (5, 5), (50, 10)):
    path.inputs["Length"].default_value = t
    check("length_" + str(t), (x, 0, 0))
for output, expected in (("Tangent", (1, 0, 0)), ("Normal", (0, -1, 0)), ("X", (10,)), ("Y", (0,))):
    tree.links.new(path.outputs[output], out.inputs[0])
    check(output, expected)
tree.links.new(path.outputs["Position"], out.inputs[0])
spline.use_cyclic_u = True
path.inputs["Length"].default_value = 15
check("closing_segment", (5, 0, 0))
path.inputs["Length"].default_value = 20
check("wrap", (0, 0, 0))
spline.use_cyclic_u = False
extra = curve.splines.new('BEZIER')
extra.bezier_points.add(1)
check("multiple", None)
curve.splines.remove(extra)
curve.dimensions = '3D'
check("wrong_type", None)
curve.dimensions = '2D'
path.mode = 'FACTOR'
path.inputs["Factor"].default_value = 0.5
check("recovered", (5, 0, 0))
path.mode = 'LENGTH'
path.object = None
check("missing", None)
path.object = obj
curve.splines.clear()
spline = curve.splines.new('BEZIER')
spline.bezier_points.add(1)
for p in spline.bezier_points:
    p.handle_left_type = p.handle_right_type = 'FREE'
    p.co = p.handle_left = p.handle_right = (0, 0, 0)
check("collapsed", (0, 0, 0))
tree.links.new(path.outputs["Tangent"], out.inputs[0])
check("zero_direction", (0, 0, 0))
# Two units in X scaled by 3 and four units in Y give ten pixels of travel.
spline.bezier_points.add(1)
for p, co in zip(spline.bezier_points, ((0, 0, 0), (2, 0, 0), (2, 4, 0))):
    p.handle_left_type = p.handle_right_type = 'FREE'
    p.co = p.handle_left = p.handle_right = co
obj.scale.x = 3
path.mode = 'FACTOR'
path.inputs["Factor"].default_value = 0.5
tree.links.new(path.outputs["Position"], out.inputs[0])
check("nonuniform_factor", (5, 0, 0))
obj.scale.x = 1
# Cubic (0,0), (0,2), (2,2), (2,0) has speed 6*(1-2t+2t*t), length 4.
curve.splines.clear()
spline = curve.splines.new('BEZIER')
spline.bezier_points.add(1)
a, b = spline.bezier_points
for p in (a, b):
    p.handle_left_type = p.handle_right_type = 'FREE'
a.co = 0, 0, 0
a.handle_right = 0, 2, 0
b.co = 2, 0, 0
b.handle_left = 2, 2, 0
path.mode = 'LENGTH'
tree.links.new(path.outputs["Tangent"], out.inputs[0])
path.inputs["Length"].default_value = 1.1875  # t = 0.25
check("curved_tangent", (0.6, 0.8, 0))
tree.links.new(path.outputs["Normal"], out.inputs[0])
check("curved_normal", (0.8, -0.6, 0))
tree.links.new(path.outputs["Position"], out.inputs[0])
for resolution in (1, 64):
    spline.resolution_u = resolution
    check("resolution_" + str(resolution), (0.3125, 1.125, 0))
for frame, value in ((1, 2), (3, 4)):
    path.inputs["Length"].default_value = value
    path.inputs["Length"].keyframe_insert(data_path="default_value", frame=frame)
for frame, x in ((1, 0), (3, 12)):
    obj.location.x = x
    obj.keyframe_insert(data_path="location", index=0, frame=frame)
scene.frame_set(1)
saved = str(root / "path.blend")
assert bpy.ops.wm.save_as_mainfile(filepath=saved) == {"FINISHED"}
assert bpy.ops.wm.open_mainfile(filepath=saved) == {"FINISHED"}
tree = bpy.data.node_groups["Path"]
path = tree.nodes["Path"]
assert path.object == bpy.data.objects["Motion"] and path.object.data.name == "Path"
assert path.object.hide_render and path.show_curve_gizmo and path.mode == 'LENGTH'
assert not bpy.context.preferences.extensions.use_node_extensions and not api.packages()
check("saved", (1, 1.5, 0))
bpy.context.scene.frame_set(3)
check("animated", (14, 0, 0))
# Absolute shape keys on a native path require neither extension trust nor a
# registered Worker. Blend before the animated object transform and arc length.
obj = path.object
basis = obj.shape_key_add(name="Basis", from_mix=False)
shift = obj.shape_key_add(name="Shift", from_mix=False)
keys = obj.data.shape_keys
keys.use_relative = False
basis.interpolation = shift.interpolation = 'KEY_LINEAR'
for point in shift.data:
    for attr in ("co", "handle_left", "handle_right"):
        getattr(point, attr).y += 8
for f, value in ((1, basis.frame), (3, shift.frame)):
    keys.eval_time = value
    keys.keyframe_insert(data_path="eval_time", frame=f)
# The active key and its editor-only solo switch must not override animation.
obj.active_shape_key_index = 0
obj.show_only_shape_key = True
path.mode = 'FACTOR'
path.inputs['Factor'].default_value = 0.5
for f, expected in ((3, (13, 9.5, 0)), (1, (1, 1.5, 0)), (2, (7, 5.5, 0))):
    bpy.context.scene.frame_set(f)
    check("absolute_" + str(f), expected)
assert obj.data.splines[0].bezier_points[0].co.y == 0
assert not bpy.context.preferences.extensions.use_node_extensions and not api.packages()
print("NATIVE SAMPLE CURVE PASS", flush=True)

# Replace the entire source with the standalone procedural example. No curve or path input.
tree.nodes.remove(path)
out = next(node for node in tree.nodes if node.type == 'GROUP_OUTPUT')
prefs = bpy.context.preferences.extensions
prefs.use_node_extensions = True
key = "qx_trajectory@0.1.0"
package = Path(sys.argv[sys.argv.index("--") + 1]).resolve(strict=True)
assert bpy.ops.extensions.package_install_files(
    filepath=str(package), repo="user_default", enable_on_install=True) == {"FINISHED"}
assert not api.status(key)["pid"]
path = api.new(tree, key, "lissajous")
assert not path.curve
tree.links.new(path.outputs[0], out.inputs[0])
path.inputs[0].default_value = 0.25
check("trajectory", (260, 0, 0))
path.inputs[1].default_value = 5, 8, 11
path.inputs[4].default_value = 0, 90, 0
check("phase", (265, -127, 11))
for i, value in ((1, 265), (2, -127)):
    tree.links.new(path.outputs[i], out.inputs[0])
    check("component_" + str(i), (value,))
saved = str(root / "trajectory.blend")
assert bpy.ops.wm.save_as_mainfile(filepath=saved) == {"FINISHED"}
owner = "bl_ext.user_default.qx_trajectory"
assert bpy.ops.preferences.addon_disable(module=owner) == {"FINISHED"}
assert bpy.ops.wm.open_mainfile(filepath=saved) == {"FINISHED"}
assert len(bpy.data.node_groups["Path"].links) == 1
assert bpy.ops.preferences.addon_enable(module=owner) == {"FINISHED"}
check("restored", (-127,))
print("TRAJECTORY PASS", api.status(key), flush=True)
