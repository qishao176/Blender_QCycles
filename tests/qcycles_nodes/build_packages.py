# SPDX-License-Identifier: GPL-2.0-or-later
"""Run in a VS x64 developer shell. The ZIPs are build products, never source assets."""
from pathlib import Path
import json
import subprocess
import zipfile

here = Path(__file__).resolve().parent
root = here.parents[1]
out = root / "build" / "qx"
out.mkdir(parents=True, exist_ok=True)
version = "0.1.0"
entry = '''# SPDX-License-Identifier: GPL-2.0-or-later
def register():
    import bpy
    api = getattr(bpy, "qcycles_nodes", None)
    if getattr(api, "PROTOCOL", None) != 1 or not hasattr(api, "register_node_module"):
        raise RuntimeError("UNSUPPORTED_HOST: QCycles Node protocol 1 required")
    api.register_node_module(__name__, __file__)


def unregister():
    import bpy
    bpy.qcycles_nodes.unregister_node_module(__name__)
'''


def build(ident, names, flags):
    manifest = f'''schema_version = "1.0.0"
id = "{ident}"
version = "{version}"
name = "QCycles {ident}"
tagline = "Isolated Mesh Point nodes for QCycles"
maintainer = "QCycles"
type = "add-on"
blender_version_min = "5.3.0"
license = ["SPDX:GPL-2.0-or-later"]
platforms = ["windows-x64"]
'''
    spec = dict(id=ident, version=version, protocol=1, platform="windows-x64",
                worker="worker.exe", dependencies={}, timeout_ms=1200,
                budget_mb=1 if ident == "qx_fault" else 256,
                nodes=[dict(id=name, label=name.replace("_", " ").title(), template="point_text" if ident == "qx_wrangle" else "point")
                       for name in names])
    exe = out / (ident + ".exe")
    subprocess.run(["cl", "/nologo", "/std:c++17", "/EHsc", "/O2", "/MT", "/W4",
                    "/I" + str(root / "source/blender/nodes"), *flags,
                    '/DQX_PACKAGE="' + ident + '@' + version + '"',
                    str(here / "worker.cc"), "/Fe:" + str(exe), "/Fo:" + str(out / (ident + ".obj"))],
                   cwd=out, check=True)
    with zipfile.ZipFile(out / (ident + ".zip"), "w", zipfile.ZIP_DEFLATED) as zip_file:
        zip_file.writestr("blender_manifest.toml", manifest)
        zip_file.writestr("__init__.py", entry)
        zip_file.writestr("nodes.json", json.dumps(spec, indent=2))
        zip_file.write(exe, "worker.exe")


build("qx_demo", ["point_offset", "second_offset", "attribute_filter"], [])
build("qx_fault", "recover cpu_oom gpu_oom readonly bad_read bad_write hang crash late replay "
      "offset size count stride overflow access format malformed status nan wrong_version truncated oversize overrun map_fail".split(), ["/DQX_FAULTS"])

build("qx_wrangle", ["point_wrangle"], ["/DQX_WRANGLE"])
