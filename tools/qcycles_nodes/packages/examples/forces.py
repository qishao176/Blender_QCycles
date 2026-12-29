# SPDX-License-Identifier: GPL-3.0-or-later
"""Time-varying force and collision inputs to the menu asset, with analytic free-flight controls."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent))
from common import *

scene.frame_start = 1
scene.frame_end = 16
scene.render.fps = 50
initial = obj("Pair", [(-0.2, 0.0, 0.13), (0.2, 0.0, 0.13)])
graph, src, dst, mod = tree(initial, "Collide")
flow = api._new_from_menu(graph, "qx_sph@0.1.0", "flow", scene)
graph.links.new(src.outputs[0], flow.inputs[0])
graph.links.new(flow.outputs[0], dst.inputs[0])
force = initial.data.attributes.new("force", "FLOAT_VECTOR", "POINT")
force.data[0].vector = (-1, 0, -9.81)
force.data[1].vector = (1, 0, -9.81)
named = graph.nodes.new("GeometryNodeInputNamedAttribute")
named.data_type = "FLOAT_VECTOR"
named.inputs["Name"].default_value = "force"
graph.links.new(named.outputs[0], flow.inputs[3])
assert flow.inputs[3].is_linked and flow.inputs[3].links[0].is_valid
wall = obj("Barrier", [(x * 0.035, y * 0.035, 0) for x in range(-11, 12) for y in range(-5, 6)])
info = graph.nodes.new("GeometryNodeObjectInfo")
info.transform_space = "RELATIVE"
info.inputs["Object"].default_value = wall
graph.links.new(info.outputs["Geometry"], flow.inputs[2])


def run(target):
    for f in range(1, target + 1):
        scene.frame_set(f)
    mesh = initial.evaluated_get(ctx.evaluated_depsgraph_get()).data
    result = np.array([(*v.co, *w.vector) for v, w in zip(mesh.vertices, mesh.attributes["velocity"].data)])
    assert result.shape == (2, 6) and np.isfinite(result).all()
    assert api.status("qx_sph@0.1.0")["message"] == "step OK"
    return result


first = run(2)
np.testing.assert_allclose(first[:, 3:], [[-0.02, 0, -0.1962], [0.02, 0, -0.1962]], atol=2.0e-6)
hit = run(12)
assert hit[:, 2].min() > 0
wall.location.x = 2.0
free = run(12)
np.testing.assert_allclose(free[:, 3:], [[-0.22, 0, -2.1582], [0.22, 0, -2.1582]], atol=2.0e-5)
assert free[:, 2].max() < 0
wall.location.x = 0.0
np.testing.assert_allclose(run(12), hit, atol=2.0e-6)
force.data[0].vector = (0, 0, 3.0)
initial.data.update()
edited = run(2)
np.testing.assert_allclose(edited[0, 3:], [0, 0, 0.06], atol=2.0e-6)
np.testing.assert_allclose(edited[1], first[1], atol=2.0e-6)
print("PASS point acceleration, edit, moving barrier, replay", hit[:, 2], free[:, 2])
