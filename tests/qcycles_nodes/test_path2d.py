# SPDX-License-Identifier: GPL-2.0-or-later
"""Run with --factory-startup in a disposable BLENDER_USER_RESOURCES directory.
Pass -- <qx_path2d.zip> after --python test_path2d.py. No saved user preferences.
"""
import math
import os
from pathlib import Path
import sys

import bpy


root = Path(os.environ["BLENDER_USER_RESOURCES"]).resolve()
assert (root / ".path2d-test").is_file() and not (root / "path.blend").exists()
prefs = bpy.context.preferences.extensions
repo = next(r for r in prefs.repos if r.module == "user_default")
assert Path(repo.directory).resolve().is_relative_to(root)
prefs.use_node_extensions = True
api = bpy.qcycles_nodes
key = "qx_path2d@0.1.0"
package = Path(sys.argv[sys.argv.index("--") + 1]).resolve(strict=True)
assert bpy.ops.extensions.package_install_files(
    filepath=str(package), repo=repo.module, enable_on_install=True) == {"FINISHED"}
assert not api.status(key)["pid"]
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
path = api.new(tree, key, "path")
path.name = "Path"
assert [s.type for s in path.outputs] == ["VECTOR", "VALUE", "VALUE"]
tree.links.new(path.outputs[0], out.inputs[0])
curve = bpy.data.curves.new("Path", 'CURVE')
curve.dimensions = '2D'
users = curve.users
path.curve = curve
assert curve.users == users + 1 and not path.show_curve_gizmo
path.show_curve_gizmo = True
spline = curve.splines.new("BEZIER")
spline.bezier_points.add(4)
for i, p in enumerate(spline.bezier_points):
    p.co = i, 2 * i, 0
    p.handle_left_type = p.handle_right_type = 'FREE'
    p.handle_left = i - 0.25, 2 * i, 0
    p.handle_right = i + 0.25, 2 * i + 2, 0


def check(label, expected, error="2D Curve"):
    scene = bpy.context.scene
    dest = root / (label + ".exr")
    scene.render.filepath = str(dest)
    try:
        result = bpy.ops.render.render(write_still=True)
    except RuntimeError as exc:
        assert expected is None and error in str(exc), str(exc)
    else:
        assert expected is not None and result == {"FINISHED"}
    if expected is None:
        assert not dest.exists()
        print("PASS rejected", label, flush=True)
        return
    image = bpy.data.images.load(str(dest), check_existing=False)
    pixels = tuple(image.pixels[:len(expected)])
    bpy.data.images.remove(image)
    assert all(math.isclose(a, b, abs_tol=1e-5) for a, b in zip(expected, pixels)), (
        label, expected, pixels, api.status(key))
    print("PASS", label, pixels, flush=True)


for label, t, expected in [("start", -1, (0, 0, 0)), ("mid", 0.125, (0.5, 1.75, 0)),
                           ("end", 1, (4, 8, 0)), ("anchor", 0.5, (2, 4, 0))]:
    path.inputs[0].default_value = t
    check(label, expected)
# The Worker still sees the same local-space plane. Only the two inner handles
# move, so a snapshot that reads just the keyed anchors would miss the change.
assert "curve_shape_keys_v1" in api.FEATURES
obj = bpy.data.objects.new("Shape owner", curve)
obj.location = (100, 50, 0)
obj.shape_key_add(name="Basis", from_mix=False)
bend = obj.shape_key_add(name="Bend", from_mix=False)
bend.data[0].handle_right.y += 4
bend.data[1].handle_left.y += 4
path.inputs[0].default_value = 0.125
for frame, value in ((1, 0), (5, 1)):
    bend.value = value
    bend.keyframe_insert(data_path="value", frame=frame)
# Leave only the node as a user of the curve. Geometry dependencies must
# evaluate its embedded Key even without an object in the view layer.
bpy.data.objects.remove(obj, do_unlink=True)
for label, frame, y in (("high", 5, 4.75), ("low", 1, 1.75), ("half", 3, 3.25)):
    scene.frame_set(frame)
    check("key_" + label, (0.5, y, 0))
scene.frame_set(2, subframe=0.5)
check("key_subframe", (0.5, 1.75 + 3 * bend.value, 0))
assert 0 < bend.value < 0.5
scene.frame_set(3)
bend.data[1].handle_left.y += 8
check("key_edit", (0.5, 4.75, 0))
assert spline.bezier_points[1].handle_left.y == 2
# A point appended outside Edit Mode does not extend existing KeyBlocks.
# Reject that transient topology before dispatch, then recover on the same graph.
invalid = curve.copy()
invalid.splines[0].bezier_points.add(1)
path.curve = invalid
requests = api.status(key)["requests"]
check("key_topology", None, "shape keys must match")
assert api.status(key)["requests"] == requests
path.curve = curve
bpy.data.curves.remove(invalid)
check("key_recovered", (0.5, 4.75, 0))
obj = bpy.data.objects.new("Remove keys", curve)
obj.shape_key_clear()
bpy.data.objects.remove(obj, do_unlink=True)
check("key_cleared", (0.5, 1.75, 0))
path.inputs[0].default_value = 0.5
spline.bezier_points[2].co.x = 6
check("edit", (6, 4, 0))
path.inputs[0].default_value = 0.125
for resolution in (1, 64):
    spline.resolution_u = resolution
    check("resolution_" + str(resolution), (0.5, 1.75, 0))
spline.use_cyclic_u = True
path.inputs[0].default_value = 1
check("wrap", (0, 0, 0))
spline.use_cyclic_u = False
requests = api.status(key)["requests"]
curve.dimensions = '3D'
check("wrong_type", None)
curve.dimensions = '2D'
path.curve = None
check("missing", None)
assert api.status(key)["requests"] == requests
path.curve = curve
for frame, value in ((1, 0.5), (3, 1)):
    path.inputs[0].default_value = value
    path.inputs[0].keyframe_insert(data_path="default_value", frame=frame)
scene.frame_set(1)
check("first", (6, 4, 0))
scene.frame_set(3)
check("last", (4, 8, 0))
for index, axis in ((1, 4), (2, 8)):
    tree.links.new(path.outputs[index], out.inputs[0])
    check("single_" + str(index), (axis,))
tree.links.new(path.outputs[0], out.inputs[0])
saved = str(root / "path.blend")
assert bpy.ops.wm.save_as_mainfile(filepath=saved) == {"FINISHED"}
owner = "bl_ext.user_default.qx_path2d"
assert bpy.ops.preferences.addon_disable(module=owner) == {"FINISHED"}
assert bpy.ops.wm.open_mainfile(filepath=saved) == {"FINISHED"}
tree = bpy.data.node_groups["Path"]
node = tree.nodes["Path"]
assert node.curve.name == "Path" and len(node.curve.splines[0].bezier_points) == 5
assert node.show_curve_gizmo and node.outputs[0].is_linked and len(tree.links) == 1
assert bpy.ops.preferences.addon_enable(module=owner) == {"FINISHED"}
check("recovered", (4, 8, 0))
print("PATH2D PASS", api.status(key), flush=True)
