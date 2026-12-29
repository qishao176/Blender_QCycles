# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the saved IPC simulation without any installed extension or solver runtime."""

import os
from pathlib import Path
import sys

import bpy
import numpy as np

kit = Path(os.environ["QX_TEST_KIT"])
ctx = bpy.context
api = bpy.qcycles_nodes
assert "--factory-startup" in sys.argv and not bpy.data.filepath
assert "QCYCLES_NODE_DEPS" not in os.environ and not api.is_trusted() and not api.packages()
assert bpy.ops.wm.open_mainfile(filepath=str(kit / "qx_ipc.blend"), load_ui=False, use_scripts=False) == {
    "FINISHED"
}
scene = ctx.scene
scene.cycles.samples = 2
scene.cycles.use_denoising = False
scene.cycles.device = "CPU"
scene.render.resolution_percentage = 25
scene.render.use_motion_blur = True
scene.render.motion_blur_shutter = 0.25
images = []
for f in (3, 11):
    scene.frame_set(f)
    frame = kit / f"contact_{f:04}.png"
    scene.render.filepath = str(frame)
    assert bpy.ops.render.render(write_still=True) == {"FINISHED"}
    image = bpy.data.images.load(str(frame), check_existing=False)
    rgba = np.asarray(image.pixels[:], dtype=np.float32).reshape(-1, 4)
    bpy.data.images.remove(image)
    assert np.isfinite(rgba).all() and rgba[:, :3].std() > 0.05
    images.append(rgba[:, :3])
assert np.mean(abs(images[0] - images[1])) > 0.001

# Temporarily hide only the post-simulation display modifiers to inspect the stored four vertices.
body = scene.objects["FEM   /   Gel"]
for modifier in list(body.modifiers)[1:]:
    modifier.show_viewport = False
states = np.load(kit / "ipc_states.npy", allow_pickle=False)
assert states.shape == (14, 4, 6)
for f in (14, 3, 11, 1, 7, 11):
    scene.frame_set(f)
    mesh = body.evaluated_get(ctx.evaluated_depsgraph_get()).data
    assert len(mesh.vertices) == 4 and "velocity" in mesh.attributes and "ipc_rest" in mesh.attributes
    actual = [(*v.co, *w.vector) for v, w in zip(mesh.vertices, mesh.attributes["velocity"].data)]
    np.testing.assert_allclose(actual, states[f - 1], rtol=0, atol=1e-6)
assert not api.is_trusted() and not api.packages()
print("PASS offline IPC packed positions, velocities, motion blur and frame variation")
