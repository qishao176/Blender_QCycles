# SPDX-License-Identifier: GPL-3.0-or-later
"""Regenerate source notices only. Build the install ZIP with build_liquids.py."""

from pathlib import Path
import subprocess

w = Path(__file__).resolve().parent
licenses = {}
u = w / "upstream"
licenses[
    "SPlisHSPlasH 3.0.0 " + subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=u).decode().strip()
] = (u / "LICENSE").read_text()
for lib in (w / "b/extern").glob("*/src/Ext_*/LICENSE"):
    licenses[
        lib.parent.name
        + " "
        + subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=lib.parent).decode().strip()
    ] = lib.read_text("utf8", "replace")
assert len(licenses) == 4
for lib in (u / "extern/eigen").glob("COPYING.*"):
    licenses["Eigen " + lib.name] = lib.read_text("utf8", "replace")
licenses["tinyexpr"] = (u / "extern/tinyexpr/LICENSE").read_text()
licenses["partio"] = (
    next((u / "extern/partio").rglob("Partio.h")).read_text("utf8", "replace").split("*/")[0] + "*/"
)
licenses["zlib"] = (u / "extern/zlib/src/zlib.h").read_text().split("*/")[0] + "*/"
licenses["RSA Data Security, Inc. MD5 Message-Digest Algorithm"] = (u / "extern/md5/md5.cpp").read_text(
    "utf8", "replace"
).split("*/")[0] + "*/"
(w / "THIRD_PARTY.txt").write_text(
    "\n\n".join(title + "\n" + body for title, body in licenses.items()), "utf8"
)
print(list(licenses.keys())[:4])
