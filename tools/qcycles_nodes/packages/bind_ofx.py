# SPDX-License-Identifier: GPL-3.0-or-later
"""Recreate one pinned preset without loading OFX code. Never changes the input ZIP."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import zipfile

root = Path(__file__).resolve().parent


def entries(locations):
    src = root / "src/ofx/library"
    snapshot = src / "presets/qx_ofx_library"
    sys.path.insert(0, str(src))
    from package import encode
    catalog = json.loads((snapshot / "catalog.json").read_bytes())
    files = catalog.get("sources", [catalog])
    for filename, candidate in locations.items():
        matches = [f for f in files if Path(f["path"]).name.lower() == filename.lower()]
        if len(matches) != 1:
            raise ValueError("Expected a unique preset filename: " + filename)
        path = Path(candidate).resolve(strict=True)
        if (not path.is_file() or path.suffix.lower() != ".ofx" or len(path.drive) != 2
                or path.name.lower() != filename.lower()):
            raise ValueError("Expected a local Win64 OFX file: " + filename)
        with path.open("rb") as stream:
            checksum = hashlib.sha256()
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(block)
            digest = checksum.hexdigest()
        if digest != matches[0]["sha"]:
            raise ValueError("Different OFX version. Use the builder for " + filename)
        matches[0]["path"] = str(path)
    data = encode(catalog)
    nodes = (snapshot / 'nodes.json').read_bytes()
    ident = json.loads(nodes)["id"]
    code = (src / "addon.py").read_text("utf8").replace("qxstudio", ident).replace("QXSTUDIO", ident.upper())
    return {"__init__.py": code.encode(),
            "nodes.json": nodes, "blender_manifest.toml": (snapshot / "blender_manifest.toml").read_bytes(),
            "catalog.json": json.dumps(catalog, ensure_ascii=False, separators=(",", ":")).encode(),
            "loader.dat": data}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("binary", nargs="+", type=Path, help="Trusted local files matching the snapshot")
    args = parser.parse_args()
    if args.output.suffix.lower() != ".zip":
        parser.error("Expected a new ZIP path")
    locations = {p.name.lower(): p for p in args.binary}
    if len(locations) != len(args.binary):
        parser.error("Duplicate OFX filename")
    entries_to_write = entries(locations)
    with zipfile.ZipFile(root / "win64" / "qx_ofx_library.zip") as original:
        for n in ["worker.exe", "ofx_child.exe", "NOTICE.txt"]:
            entries_to_write[n] = original.read(n)
    with zipfile.ZipFile(args.output, "x", zipfile.ZIP_DEFLATED) as result:
        for n, blob in entries_to_write.items():
            result.writestr(n, blob)
    print(args.output)
