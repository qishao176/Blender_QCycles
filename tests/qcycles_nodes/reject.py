# SPDX-License-Identifier: GPL-2.0-or-later
import bpy
import os
from pathlib import Path
import sys
import zipfile

out = Path(__file__).resolve().parents[2] / "build" / "qx"
if not out.is_dir():
    out = Path.cwd() / "build/qx"
ident = "qx_demo"
with zipfile.ZipFile(out / (ident + ".zip")) as z:
    entry = z.read("__init__.py")
context = {"__name__": ident}
exec(compile(entry, "qx_demo/__init__.py", "exec"), context)
assert not hasattr(bpy, "qcycles_nodes")
try:
    context["register"]()
except RuntimeError as ex:
    assert "UNSUPPORTED_HOST" in str(ex)
    print("REJECTED", bpy.app.version, ex)
else:
    raise AssertionError("incompatible host accepted")
assert not hasattr(bpy.types, "GeometryNodeQXExternal")
