# SPDX-License-Identifier: GPL-3.0-or-later
"""Open and render the packed mesh with the test extensions absent and node trust off."""

import bpy
from pathlib import Path
import os
import numpy as np

kit = Path(os.environ["QX_TEST_KIT"])
ctx = bpy.context
assert "--factory-startup" in __import__("sys").argv
assert not bpy.qcycles_nodes.is_trusted()
assert not bpy.qcycles_nodes.packages()
assert bpy.ops.wm.open_mainfile(
    filepath=str(kit / "Liquid Packed.blend"), load_ui=False, use_scripts=False
) == {"FINISHED"}
scene = ctx.scene
ob = bpy.data.objects["01   /   Cascade"]
for frame, count in [(36, 110668), (18, 47336), (2, 5672)]:
    scene.frame_set(frame)
    mesh = ob.evaluated_get(ctx.evaluated_depsgraph_get()).data
    assert len(mesh.polygons) == count
    assert mesh.attributes["velocity"] and mesh.attributes["density"]
scene.cycles.device = "CPU"
scene.cycles.samples = 2
scene.cycles.use_denoising = False
scene.render.resolution_percentage = 25
scene.render.use_motion_blur = True
scene.render.motion_blur_shutter = 0.25


def read(path):
    pic = bpy.data.images.load(str(path), check_existing=False)
    arr = np.array(pic.pixels[:], np.float32)
    bpy.data.images.remove(pic)
    assert arr.size == 320 * 200 * 4 and np.isfinite(arr).all()
    return arr.reshape(-1, 4)


for frame in range(14, 17):
    scene.frame_set(frame)
    path = kit / f"offline_{frame:04}.png"
    scene.render.filepath = str(path)
    assert bpy.ops.render.render(write_still=True) == {"FINISHED"}
    delta = abs(read(path) - read(kit / f"motion_{frame:04}.png"))
    print("OFFLINE DELTA", frame, delta.mean(), delta.max(), flush=True)
    assert delta.mean() < 0.003
assert not bpy.qcycles_nodes.is_trusted()
assert not bpy.qcycles_nodes.packages()
print("PASS no extensions, no trust, downstream surface bake and background motion samples")
