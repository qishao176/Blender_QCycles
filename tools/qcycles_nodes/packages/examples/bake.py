# SPDX-License-Identifier: GPL-3.0-or-later
"""Produce a downstream mesh Bake as an independent background-rendering alternative."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent))
from common import *

assert bpy.ops.wm.open_mainfile(filepath=str(kit / "qx_surface.blend"), load_ui=False, use_scripts=False) == {
    "FINISHED"
}
scene = ctx.scene
ob = bpy.data.objects["01   /   Cascade"]
mod = ob.modifiers[-1]
tree = mod.node_group
end = next(n for n in tree.nodes if n.type == "GROUP_OUTPUT")
final = tree.nodes.new("GeometryNodeBake")
final.label = "Delivery mesh"
final.location = end.location
end.location.x += 290
if not final.bake_items:
    final.bake_items.new("GEOMETRY", "Geometry")
tree.links.new(end.inputs[0].links[0].from_socket, final.inputs[0])
tree.links.new(final.outputs[0], end.inputs[0])
scene.frame_set(1)
ctx.view_layer.objects.active = ob
ob.select_set(True)
mod.bake_target = "PACKED"
target = next(b for b in mod.bakes if b.node.type == "BAKE")
target.bake_mode = "ANIMATION"
before = api.status(key)["requests"]
assert bpy.ops.object.geometry_node_bake_single(
    session_uid=ob.session_uid, modifier_name=mod.name, bake_id=target.bake_id
) == {"FINISHED"}
after = api.status(key)["requests"]
assert after - before >= 36
assert api.status("qx_sph@0.1.0")["requests"] == 0
for f in (36, 18, 2, 15):
    scene.frame_set(f)
    mesh = ob.evaluated_get(ctx.evaluated_depsgraph_get()).data
    print("BAKED MESH", f, len(mesh.vertices), len(mesh.polygons))
    assert len(mesh.polygons) and mesh.attributes["velocity"] and mesh.attributes["density"]
assert api.status(key)["requests"] == after
scene.render.filepath = "//Liquid-####.png"
assert bpy.ops.wm.save_as_mainfile(filepath=str(kit / "Liquid Packed.blend"), compress=True) == {"FINISHED"}
print("PASS downstream bake", after - before)
