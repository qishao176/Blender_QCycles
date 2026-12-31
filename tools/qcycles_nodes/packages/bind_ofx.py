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
    from canvas_profiles import extend
    spec = json.loads((snapshot / 'nodes.json').read_bytes())
    extend(catalog, spec)
    data = encode(catalog)
    nodes = json.dumps(spec, ensure_ascii=False, separators=(',', ':')).encode()
    ident = spec["id"]
    code = (src / "addon.py").read_text("utf8").replace("qxstudio", ident).replace("QXSTUDIO", ident.upper())
    return {"__init__.py": code.encode(),
            "nodes.json": nodes, "blender_manifest.toml": (snapshot / "blender_manifest.toml").read_bytes(),
            "catalog.json": json.dumps(catalog, ensure_ascii=False, separators=(",", ":")).encode(),
            "loader.dat": data}


def sequence_entries(bound, *, probe=False):
    """A separate add-on using the released CPU workers and local, pinned Misc binary."""
    src = root / "src/ofx/library"
    sys.path.insert(0, str(src))
    from package import compact, encode, manifest
    from scan import MISC

    # The released Misc versions anchor FrameBlend at opposite ends. Pin
    # temporal settings together with the sampled planes, never silently
    # reuse the original plan after changing the interval or local time.
    # Each tuple includes the OFX identity and exact major/minor. An index
    # in a different binary or an edited catalog is not an effect identity.
    plans = {
        119: ("net.sf.openfx.FrameBlend", (3, 1), (-5, -3, -1)),
        120: ("net.sf.openfx.FrameBlend", (2, 1), (-4, -2, 0)),
        129: ("net.sf.openfx.GradePlugin", (3, 0), ()),
        157: ("net.sf.openfx.MergePlus", (3, 0), ()),
        243: ("net.sf.openfx.timeOffset", (2, 0), (-2,)),
        244: ("net.sf.openfx.timeOffset", (1, 1), (3,)),
    }
    if probe:
        # An integer sequence cannot provide these samples. This profile
        # is only used to test rejection and is absent from the user ZIP.
        plans = {240: ("net.sf.openfx.TimeBlur", (2, 0), tuple(i / 20 for i in range(1, 10)))}
    name = "qx_ofx_sequence_probe" if probe else "qx_ofx_sequence"
    title = "OFX Sequence Probe" if probe else "OFX Sequence"
    info, spec = (json.loads(bound[k]) for k in ("catalog.json", "nodes.json"))
    fx = [f for f in info["fx"] if f.get("canvas") and f["index"] in plans]
    if len(fx) != len(plans) or {f["index"] for f in fx} != plans.keys():
        raise ValueError("Missing pinned Misc profiles")
    sources = {f["source"] for f in fx}
    if len(sources) != 1 or info["sources"][next(iter(sources))]["sha"] != MISC:
        raise ValueError("Expected only the pinned Misc binary")
    info.update(key=name + "@" + spec["version"], title=title, fx=fx,
                sources=[info["sources"][next(iter(sources))]])
    ids = {f["id"] for f in fx}
    spec.update(id=name, menu_label=title, nodes=[n for n in spec["nodes"] if n["id"] in ids])
    tr = spec["translations"]["zh_HANS"]
    for f in fx:
        f["source"] = 0
        uid, version, plan = plans[f["index"]]
        if (f["uid"], tuple(f["version"])) != (uid, version):
            raise ValueError(f"Expected {uid} {version} in the pinned Misc catalog")
        if not plan:
            continue
        offsets = tuple(t for t in plan if t)
        if uid == "net.sf.openfx.FrameBlend":
            if f["values"]["frameRange"] != [-5, 0] or f["values"]["absolute"] != [0]:
                raise ValueError("Expected relative FrameBlend range from T-5 through T")
            f["values"]["frameInterval"] = [2]
            f["controls"] = [c for c in f["controls"] if c["param"] in {"mix", "operation", "decay"}
                             or c["param"].startswith("NatronOfxParamProcess")]
        else:
            f["controls"] = []
            if uid == "net.sf.openfx.timeOffset":
                f["values"]["timeOffset"] = [-offsets[0]]
        images = [im for im in f["images"] if im["clip"] == "Source" and im["dt"] in (0, *offsets)]
        if (not images or images[0]["dt"] != 0 or any(im["ch"] != 4 for im in images)
                or sorted(im["dt"] for im in images[1:]) != list(offsets)):
            raise ValueError("Unexpected sequence socket layout")
        f["images"] = images
        f["sequence"] = ", ".join(f"T{t:+g}" if t else "T" for t in plan)
        node = next(n for n in spec["nodes"] if n["id"] == f["id"])
        declared = {p["id"]: p for p in node["schema"]["inputs"]}
        for im in images[1:]:
            declared[im["id"]].update(sample_from=images[0]["id"], offset=im["dt"])
        node["schema"]["inputs"] = [declared[p["id"]] for p in images + f["controls"]]
        suffix = " · Subframes" if probe else " · " + f["sequence"]
        f["label"] = f["label"].removesuffix(" · Canvas") + suffix
        f["zh"] = f["zh"].removesuffix(" · 独立画幅") + suffix
        node["label"] = node["label"].removesuffix(" · Canvas") + suffix
        node["description"] = f["hint"] = "Connect one image sequence. Fixed frame samples " + f["sequence"]
        tr[node["label"]] = f["zh"]
    used = {v for n in spec["nodes"] for v in [n["label"], *n["submenu"]]}
    spec["translations"]["zh_HANS"] = {k: v for k, v in tr.items() if k in used}
    # The child reads all declared planes. RNA and the panel only have
    # sockets for visible inputs. Keep controls aligned with those sockets.
    payload = encode(info)
    for f in fx:
        if f.get("sequence"):
            f["images"] = f["images"][:1]
    code = (src / "addon.py").read_text("utf8").replace("qxstudio", name).replace("QXSTUDIO", name.upper())
    table = "loader.template" if info["sources"][0].get("bundled") else "loader.dat"
    return {**bound, "__init__.py": code.encode(), "blender_manifest.toml": manifest(name, title).encode(),
            "nodes.json": compact(spec).encode(), "catalog.json": compact(info).encode(), table: payload}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("binary", nargs="+", type=Path, help="Trusted local files matching the snapshot")
    parser.add_argument("--package", type=Path, default=root / "win64" / "qx_ofx_library.zip",
                        help="Matching, trusted OFX Library ZIP built with these sources")
    parser.add_argument("--sequence", action="store_true",
                        help="Build a separate OFX Sequence add-on for the pinned Misc.ofx")
    args = parser.parse_args()
    if args.output.suffix.lower() != ".zip":
        parser.error("Expected a new ZIP path")
    locations = {p.name.lower(): p for p in args.binary}
    if len(locations) != len(args.binary):
        parser.error("Duplicate OFX filename")
    if args.sequence and set(locations) != {"misc.ofx"}:
        parser.error("--sequence requires the pinned Misc.ofx only")
    entries_to_write = entries(locations)
    with zipfile.ZipFile(args.package) as original:
        from package import BINDING_VERSION
        prefix_size = 4 + len(BINDING_VERSION.encode())
        # Avoid pairing a regenerated catalog with binaries from a different build.
        table = "loader.template" if "loader.template" in original.namelist() else "loader.dat"
        if (original.read("nodes.json") != entries_to_write["nodes.json"] or
                original.read(table)[:prefix_size] != entries_to_write["loader.dat"][:prefix_size]):
            parser.error("Rebuild the matching OFX library ZIP before rebinding")
        for n in ["worker.exe", "ofx_child.exe", "NOTICE.txt"]:
            entries_to_write[n] = original.read(n)
        entries_to_write["COPYING"] = (root / "GPL-3.0-or-later.txt").read_bytes()
        if table == "loader.template" and not args.sequence:
            # Retain the portable core when binding an optional library on a workstation.
            from package import compact, encode
            original_info = json.loads(original.read("catalog.json"))
            info = json.loads(entries_to_write["catalog.json"])
            if original_info["fx"] != info["fx"] or len(original_info["sources"]) != len(info["sources"]):
                parser.error("Unexpected Library catalog")
            for old, source in zip(original_info["sources"], info["sources"]):
                if old["sha"] != source["sha"] or old["name"] != source["name"]:
                    parser.error("Mismatched Library pin")
                if old.get("bundled") and Path(source["path"]).name.lower() not in locations:
                    if hashlib.sha256(original.read(old["path"])).hexdigest() != source["sha"]:
                        parser.error("Damaged bundled OFX")
                    source.update(old)
            entries_to_write.update({name: original.read(name) for name in original.namelist()
                                     if name.startswith("ofx/")})
            entries_to_write["catalog.json"] = compact(info).encode()
            entries_to_write["loader.template"] = encode(info)
            del entries_to_write["loader.dat"]
    if args.sequence:
        entries_to_write = sequence_entries(entries_to_write)
    with zipfile.ZipFile(args.output, "x", zipfile.ZIP_DEFLATED) as result:
        for n, blob in entries_to_write.items():
            result.writestr(n, blob)
    print(args.output)
