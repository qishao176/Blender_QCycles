# SPDX-License-Identifier: GPL-3.0-or-later
"""Reference calculation outside Blender, against the separate pyuipc environment."""

from pathlib import Path
import os
import sys

if len(sys.argv) != 2:
    raise SystemExit("Pass the directory of the freshly rendered IPC example.")
root = Path(os.environ["QCYCLES_NODE_DEPS"])
sys.path[:0] = [str(root / "pyuipc/1.0.1/site"), str(Path(__file__).resolve().parents[1] / "src/ipc")]
import numpy as np
from solve import solve

states = np.load(Path(sys.argv[1]) / "ipc_states.npy", allow_pickle=False)
rest = np.array(
    [[-0.11, -0.10, 0.045], [0.12, -0.10, 0.045], [0.0, 0.12, 0.045], [0.0, 0.0, 0.28]], np.float32
).astype(float)
solid = np.array(
    [[-0.62, -0.5, 0.0], [0.62, -0.5, 0.0], [0.0, 0.68, 0.0], [0.0, 0.0, -0.31]], np.float32
).astype(float)
np.testing.assert_array_equal(states[0, :, :3], rest)


def reference(collider):
    return np.hstack(solve(rest, rest, np.zeros_like(rest), collider, float(np.float32(0.02)), 40000, 10))


contact = reference(solid)
free = reference([])
print("IPC maxima, position and velocity", np.abs(states[10] - contact).max(axis=0))
print("IPC vs free, min height", contact[:, 2].min(), free[:, 2].min())
assert contact[:, 2].min() > 0 > free[:, 2].min()
np.testing.assert_allclose(states[10], contact, atol=1.0e-5, rtol=1.0e-4)
print("PASS direct continuous CUDA world vs explicit restored steps")
