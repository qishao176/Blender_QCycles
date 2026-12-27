# SPDX-License-Identifier: GPL-2.0-or-later
import bpy
from pathlib import Path
import zipfile

out = Path(__file__).resolve().parents[2] / "build" / "qx"
if not out.is_dir():
    out = Path.cwd() / "build/qx"
assert not hasattr(bpy, "qcycles_nodes")
for ident in ("qx_demo", "qx_wrangle", "qx_image", "qx_layers"):
    with zipfile.ZipFile(out / (ident + ".zip")) as z:
        entry = z.read("__init__.py")
    context = {"__name__": ident}
    exec(compile(entry, ident + "/__init__.py", "exec"), context)
    try:
        context["register"]()
    except RuntimeError as ex:
        assert "UNSUPPORTED_HOST" in str(ex)
        print("REJECTED", bpy.app.version, ident, ex)
    else:
        raise AssertionError("incompatible host accepted")
    assert not hasattr(bpy.types, "GeometryNodeQXExternal")
    assert not hasattr(bpy.types, "CompositorNodeQXExternal")
