# SPDX-License-Identifier: GPL-2.0-or-later
"""Build the standalone example from an x64 Native Tools prompt."""
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

here = Path(__file__).resolve().parent
include = here if (here / "QX_wire.hh").is_file() else here.parents[2] / "source/blender/nodes"
dest = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path.cwd()
dest.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory() as build:
    subprocess.run(["cl", "/nologo", "/std:c++17", "/O2", "/W4", "/MT", "/EHsc", "/utf-8",
                    "/I" + str(include), str(here / "worker.cc"), "/Fe:worker.exe"], cwd=build, check=True)
    with zipfile.ZipFile(dest / "qx_trajectory.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("__init__.py", "blender_manifest.toml", "nodes.json", "example.py"):
            z.write(here / name, name)
        z.write(Path(build) / "worker.exe", "worker.exe")
print(dest / "qx_trajectory.zip")
