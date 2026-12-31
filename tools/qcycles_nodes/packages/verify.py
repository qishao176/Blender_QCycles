# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline registration and node-construction smoke test with matching examples for trusted release ZIPs."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

root = Path(__file__).resolve().parent
if '--' not in sys.argv:
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('blender', type=Path)
    cli.add_argument('--deps', type=Path, help='Explicit dependency directory for IPC registration')
    args = cli.parse_args()
    blender = args.blender.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="qx_packages_") as tmp:
        wd = Path(tmp)
        env = dict(os.environ, BLENDER_USER_RESOURCES=tmp, TMP=tmp, TEMP=tmp, TMPDIR=tmp,
                   PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="1")
        for name in ("CONFIG", "EXTENSIONS", "SCRIPTS", "DATAFILES"):
            env["BLENDER_USER_" + name] = str(wd / name.lower())
        for name in ("QCYCLES_NODE_DEPS", "BLENDER_USER_EXTENSIONS_REPOS"):
            env.pop(name, None)
        if args.deps:
            env['QCYCLES_NODE_DEPS'] = str(args.deps.resolve(strict=True))
        subprocess.run([blender, "-b", "--factory-startup", "--offline-mode", "--disable-autoexec",
                        "-t", "4", "--python-exit-code", "2", "-P", Path(__file__).resolve(),
                        "--", "check"], cwd=wd, env=env, check=True, timeout=240)
    sys.exit(0)

import bpy
api = bpy.qcycles_nodes
prefs = bpy.context.preferences
repo = next(r for r in prefs.extensions.repos if r.module == 'user_default')
assert '--factory-startup' in sys.argv and not bpy.data.filepath
assert Path(repo.directory).resolve().is_relative_to(Path.cwd())
prefs.extensions.use_node_extensions = True


def check_curve(tree, key, effect, node):
    old = node.curve
    assert old and old.dimensions == "2D" and len(old.splines) == 1
    spline = old.splines[0]
    points = spline.bezier_points
    assert spline.type == "BEZIER" and len(points) >= 2
    assert spline.use_cyclic_u == (effect == "vector_curve")
    coords = [tuple(p.co) for p in points]
    if key.startswith("qx_ofx_library@"):
        addon = sys.modules["bl_ext.user_default.qx_ofx_library"]
        spec = addon.FX[effect]
        channel = int(addon.socket(node, spec, "curve_channel").default_value + .5)
        knots = spec["lanes"][channel][1]
        assert len(coords) == len(knots)
        for point, (x, y) in zip(points, knots):
            assert point.handle_left_type == point.handle_right_type == "VECTOR"
            assert abs(point.co.x - (320 * x / spec["xspan"] - 160)) < .001
            assert abs(point.co.y - (200 * y - 100)) < .001
    other = api._new_from_menu(tree, key, effect, bpy.context.scene)
    points[0].co.x += 1
    new = api.new_curve(node)
    assert new == node.curve and new != old and other.curve not in (old, new)
    assert abs(points[0].co.x - coords[0][0] - 1) < .001
    for curve in (new, other.curve):
        assert [tuple(p.co) for p in curve.splines[0].bezier_points] == coords
    tree.nodes.remove(other)


curves = {}
count = 0
total = 0
examples = {}
checksums = {name: digest for digest, name in (line.split("  ", 1)
             for line in (root / "SHA256SUMS.txt").read_text("utf8").splitlines())}
for path in (root / "win64").glob("*"):
    if path.suffix in {".zip", ".blend"}:
        assert hashlib.sha256(path.read_bytes()).hexdigest() == checksums["win64/" + path.name]
skipped = set()
assert {'win64/' + p.name for p in (root/'win64').iterdir() if p.suffix in {'.blend', '.zip'}} == set(checksums)
for file in sorted((root / 'win64').glob("qx_*.zip")):
    with zipfile.ZipFile(file) as z:
        assert z.testzip() is None
        spec = json.loads(z.read("nodes.json"))
        import tomllib
        manifest = tomllib.loads(z.read("blender_manifest.toml").decode())
        assert manifest["id"] == spec["id"] == file.stem
        assert len(z.namelist()) == len({n.casefold() for n in z.namelist()})
        assert {"__init__.py", spec["worker"], "COPYING", "README.md", "ATTRIBUTES.md"} <= set(z.namelist())
        assert z.read("examples/" + file.stem + ".blend") == file.with_suffix(".blend").read_bytes()
        for member in z.namelist():
            if member.startswith("examples/"):
                assert z.read(member) == (file.parent / Path(member).name).read_bytes()
        if file.stem == "qx_ipc":
            assert "prepare_runtime.py" in z.namelist()
        if file.stem == "qx_nedo_plus":
            assert "prepare_nedo.py" in z.namelist()
        if file.stem == "qx_ofx_library":
            catalog = json.loads(z.read("catalog.json"))
            assert "loader.dat" not in z.namelist() and "loader.template" in z.namelist()
            core = {s["name"]: s for s in catalog["sources"] if s.get("bundled")}
            assert set(core) == {"Misc", "CImg", "Shadertoy"}
            assert {n for n in z.namelist() if n.endswith(".ofx")} == {s["path"] for s in core.values()}
            assert all(hashlib.sha256(z.read(s["path"])).hexdigest() == s["sha"] for s in core.values())
            assert len(catalog["fx"]) == 364
            assert sum(bool(catalog["sources"][p["source"]].get("bundled")) for p in catalog["fx"]) == 345
            assert "ofx/openfx-misc-testing/sources/SOURCES-MANIFEST.txt" in z.namelist()
        if spec["id"] in {"qx_ipc", "qx_quad_remesh", "qx_sph", "qx_surface", "qx_xpbd"}:
            assert "assets.blend" in z.namelist()
    if spec["id"] == "qx_ipc" and not os.getenv("QCYCLES_NODE_DEPS"):
        print("SKIP IPC registration and example. Pass --deps to test with pyuipc.")
        skipped.add(file.with_suffix(".blend"))
        continue
    key = spec["id"] + "@" + spec["version"]
    assert bpy.ops.extensions.package_install_files(filepath=str(file), repo=repo.module,
                                                  enable_on_install=True) == {'FINISHED'}
    pkg = next(p for p in api._modules.values() if p['key'] == key)
    if spec["id"] == "qx_ofx_library":
        addon = sys.modules["bl_ext.user_default.qx_ofx_library"]
        folder = Path(repo.directory) / spec["id"]
        bound = (folder / "loader.dat").read_bytes()
        for source in addon.INFO["sources"]:
            if source.get("bundled"):
                assert not source["unavailable"]
                assert Path(source["path"]).is_relative_to(folder.resolve())
                assert source["path"].encode("utf-16le") in bound
        print("PASS portable OFX path table and pinned binaries", flush=True)
    assert len(pkg['nodes']) == len(spec['nodes'])
    trees = {}
    for n in pkg['nodes']:
        kind = n['tree']
        if kind not in trees:
            trees[kind] = bpy.data.node_groups.new("Smoke", kind)
        tree = trees[kind]
        node = api.new(tree, key, n['id'])
        assert node['qx_effect'] == n['id']
        if api._curve_gizmo(n):
            check_curve(tree, key, n["id"], node)
            curves[spec["id"]] = curves.get(spec["id"], 0) + 1
        tree.nodes.remove(node)
        total += 1
    for tree in trees.values():
        bpy.data.node_groups.remove(tree)
    if spec["id"] in {"qx_ipc", "qx_quad_remesh", "qx_sph", "qx_surface", "qx_xpbd"}:
        lib = Path(repo.directory) / spec["id"] / "assets.blend"
        with bpy.data.libraries.load(str(lib), assets_only=True) as (data, selected):
            assert data.node_groups
            selected.node_groups = list(data.node_groups)
        for asset in selected.node_groups:
            assert asset and asset.library is None and asset.type == 'GEOMETRY'
            bpy.data.node_groups.remove(asset)
        print("PASS append", spec["id"], len(selected.node_groups), flush=True)
        for effect in api._menu_groups.get(key, {}):
            outer = bpy.data.node_groups.new("Menu test", "GeometryNodeTree")
            group = api._new_from_menu(outer, key, effect, bpy.context.scene)
            assert group.type == 'GROUP' and group.node_tree
            if effect != "flow":
                assert any(n.get("qx_effect") == effect for n in group.node_tree.nodes)
            else:
                assert any(n.type == "SIMULATION_OUTPUT" for n in group.node_tree.nodes)
            inner = group.node_tree
            bpy.data.node_groups.remove(outer)
            bpy.data.node_groups.remove(inner)
    examples[file.with_suffix(".blend")] = key
    count += 1
    print("PASS", file.name, key, len(pkg["nodes"]), hashlib.sha256(file.read_bytes()).hexdigest(), flush=True)
assert curves == {"qx_motion_shapes": 5, "qx_ofx_library": 13}, curves
print("PASS curve defaults, menu and independent New", curves, flush=True)
assert count and total
assert set(examples) | skipped == set((root / "win64").glob("qx_*.blend"))
examples[root / "win64/OFX Canvas.blend"] = examples[root / "win64/qx_ofx_library.blend"]
for title in ("Orbit", "Phase", "Pulse", "Kinetic"):
    examples[root / f"win64/Motion-{title}.blend"] = examples[root / "win64/qx_motion_shapes.blend"]
for path, key in examples.items():
    assert path.is_file()
    assert bpy.ops.wm.open_mainfile(filepath=str(path), use_scripts=False, load_ui=False) == {'FINISHED'}
    assert any(n.get("qx_package") == key for tree in bpy.data.node_groups for n in tree.nodes)
    print("PASS example", path.name, hashlib.sha256(path.read_bytes()).hexdigest(), flush=True)
print("PASS registration", count, "packages", total, "nodes", flush=True)
