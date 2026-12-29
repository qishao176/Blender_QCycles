# SPDX-License-Identifier: GPL-3.0-or-later
"""Re-evaluate the saved, packed particles. Reject stale surfaces and fabricated time samples."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent))
from common import *

assert bpy.ops.wm.open_mainfile(filepath=str(kit / "qx_surface.blend"), load_ui=False, use_scripts=False) == {
    "FINISHED"
}
scene = ctx.scene
initial = bpy.data.objects["01   /   Cascade"]
g = initial.modifiers[-1].node_group
surface = next(n for n in g.nodes if n.get("qx_effect") == "surface")
sph = "qx_sph@0.1.0"
attempts = api.status(sph)["requests"]


def snapshot(frame):
    scene.frame_set(frame)
    mesh = initial.evaluated_get(ctx.evaluated_depsgraph_get()).data
    n = len(mesh.vertices)
    assert n and len(mesh.loops) == 3 * len(mesh.polygons)
    pos = np.empty(n * 3, np.float32)
    mesh.vertices.foreach_get("co", pos)
    v = np.empty(n * 3, np.float32)
    d = np.empty(n, np.float32)
    mesh.attributes["velocity"].data.foreach_get("vector", v)
    mesh.attributes["density"].data.foreach_get("value", d)
    fields = np.column_stack((pos.reshape(-1, 3), v.reshape(-1, 3), d))
    assert np.isfinite(fields).all() and (d >= 0).all()
    # Independent of vertex indices, triangle order and cyclic face rotations.
    order = np.lexsort(fields[:, :3].T)
    index = np.empty(n, np.int32)
    index[order] = np.arange(n)
    vi = np.empty(len(mesh.loops), np.int32)
    mesh.loops.foreach_get("vertex_index", vi)
    tris = index[vi].reshape(-1, 3)
    tri = np.take_along_axis(tris, (np.argmin(tris, axis=1)[:, None] + np.arange(3)) % 3, axis=1)
    print("MESH", frame, n, len(tri), api.status(key)["message"], flush=True)
    return fields[order], tri[np.lexsort(tri.T)]


def same(lhs, rhs):
    np.testing.assert_allclose(lhs[0], rhs[0], rtol=1.0e-5, atol=2.0e-6)
    np.testing.assert_array_equal(lhs[1], rhs[1])


reference = snapshot(18)
counts = {len(snapshot(f)[0]) for f in (2, 36, 8)}
assert len(counts) == 3
same(reference, snapshot(18))
spacing = surface.inputs[2]
before = spacing.default_value
spacing.default_value = 1.0
assert len(reference[0]) != len(snapshot(18)[0])
spacing.default_value = before
same(reference, snapshot(18))
print("SURFACE STATUS", api.status(key), flush=True)
scene.cycles.device = "CPU"
scene.cycles.samples = 2
scene.cycles.use_denoising = False
scene.render.use_motion_blur = True
scene.render.motion_blur_shutter = 0.25
scene.render.resolution_percentage = 25
# Preserve the baked simulation range. Moving its start to 14 would request
# shutter samples outside that range on the first frame.
for frame in range(14, 17):
    scene.frame_set(frame)
    scene.render.filepath = str(kit / f"motion_{frame:04}.png")
    assert bpy.ops.render.render(write_still=True) == {"FINISHED"}
frames = []
for frame in range(14, 17):
    image = bpy.data.images.load(str(kit / f"motion_{frame:04}.png"), check_existing=False)
    pixels = np.array(image.pixels[:], dtype=np.float32).reshape(-1, 4)
    assert np.isfinite(pixels).all() and pixels[:, :3].std() > 0.05
    frames.append(pixels[:, :3])
    bpy.data.images.remove(image)
diff = [np.mean(abs(a - b)) for a, b in zip(frames, frames[1:])]
print("FRAME DIFF", diff)
assert min(diff) > 0.001
assert api.status(sph)["requests"] == attempts
print("PASS packed particles, topology and fields, edited spacing, background motion frames")
