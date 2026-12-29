# SPDX-License-Identifier: GPL-3.0-or-later
"""Build one simulation package, bootstrap native assets in an isolated Blender, then zip."""

from pathlib import Path
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
SDK = ROOT.parents[2]
REVISION = "c648496678dfe31a899391957c62ed9878de729f"


def export():
    import bpy

    ctx = bpy.context
    wd = Path.cwd()
    repo = next(r for r in ctx.preferences.extensions.repos if r.module == "user_default")
    assert "--factory-startup" in sys.argv and Path(repo.directory).resolve().is_relative_to(wd)
    ctx.preferences.extensions.use_node_extensions = True
    name = sys.argv[-1]
    archive = wd / ("qx_" + name + ".zip")
    with zipfile.ZipFile(archive) as package:
        spec = json.loads(package.read("nodes.json"))
    key = spec["id"] + "@" + spec["version"]
    assert bpy.ops.extensions.package_install_files(
        filepath=str(archive), repo=repo.module, enable_on_install=True
    ) == {"FINISHED"}
    api = bpy.qcycles_nodes
    tree = bpy.data.node_groups.new("Asset build", "GeometryNodeTree")
    node = api._new_from_menu(tree, key, dict(sph="flow", ipc="step", surface="surface")[name], ctx.scene)
    if name == "surface":
        tree.name = "Liquid Surface"
        inp = tree.nodes.new("NodeGroupInput")
        out = tree.nodes.new("NodeGroupOutput")
        inp.location, out.location = (-290, 80), (310, 80)
        for i, port in enumerate(spec["nodes"][0]["schema"]["inputs"]):
            s = tree.interface.new_socket(name=port["name"], in_out="INPUT", socket_type=port["type"])
            if "default" in port:
                s.default_value = port["default"]
                s.force_non_field = True
            if "soft_min" in port:
                s.min_value, s.max_value = port["soft_min"], port["soft_max"]
            tree.links.new(inp.outputs[i], node.inputs[i])
        tree.interface.new_socket(name="Mesh", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        tree.links.new(node.outputs[0], out.inputs[0])
        tree.asset_mark()
        tree.asset_data.description = "SPH point cloud with velocity and density → liquid surface"
    else:
        tree = node.node_tree
    assert tree.asset_data
    bpy.data.libraries.write(str(wd / "assets.blend"), {tree}, compress=True)


def rust_notices(src, work, checkout):
    """Include installed crate notices, not the build machine's paths or the crates themselves."""
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
    if revision != REVISION or subprocess.check_output(["git", "status", "--porcelain"], cwd=checkout):
        raise ValueError("Use a clean checkout of InteractiveComputerGraphics/splashsurf at " + REVISION)
    for f in ("Cargo.toml", "Cargo.lock", "surface.rs"):
        shutil.copy2(src / f, work / f)
    cargo = work / "Cargo.toml"
    cargo.write_text(cargo.read_text().replace("../splashsurf", checkout.as_posix()), "utf8")
    subprocess.run(["cargo", "build", "--locked", "--release", "-j", "4"], cwd=work, check=True)
    data = json.loads(
        subprocess.check_output(
            [
                "cargo",
                "metadata",
                "--locked",
                "--format-version",
                "1",
                "--filter-platform",
                "x86_64-pc-windows-msvc",
            ],
            cwd=work,
        )
    )
    runtime = Path(subprocess.check_output(["rustc", "--print", "sysroot"], text=True).strip())
    doc = runtime / "share/doc/rust"
    notices = {
        "licenses/Rust-library.html": doc / "COPYRIGHT-library.html",
        "licenses/Rust-MIT.txt": doc / "licenses/MIT.txt",
        "licenses/Rust-Apache.txt": doc / "licenses/Apache-2.0.txt",
    }
    index = []
    for record in data["packages"]:
        n = record["name"]
        if n == "qx_surface":
            continue
        root = Path(record["manifest_path"]).parent
        files = [
            f
            for f in root.iterdir()
            if f.is_file() and f.name.upper().startswith(("LICENSE", "COPYING", "NOTICE"))
        ]
        if n == "splashsurf_lib":
            files = [checkout / "LICENSE"]
        if n == "fxhash":
            f = work / "fxhash.txt"
            f.write_text(
                "\n".join((root / "lib.rs").read_text("utf8").splitlines()[:9])
                + "\nSee Rust-MIT.txt and Rust-Apache.txt.",
                "utf8",
            )
            files = [f]
        if not files:
            raise ValueError("Missing license for " + n)
        index.append(f"{n} {record['version']}  {record['license']}")
        for f in files:
            notices["licenses/" + n + "/" + f.name] = f
    (work / "THIRD_PARTY.txt").write_text("splashsurf " + REVISION + "\n" + "\n".join(index), "utf8")
    notices["THIRD_PARTY.txt"] = work / "THIRD_PARTY.txt"
    return notices, Path(data["target_directory"]) / "release/qx_surface.lib"


def build(args, wd):
    name = args.name
    src = ROOT / "src" / name
    files = {f: src / f for f in ("blender_manifest.toml", "nodes.json", "__init__.py", "README.md")}
    files["COPYING"] = ROOT / "GPL-3.0-or-later.txt"
    if name == "sph":
        files.update({"worker.exe": args.sph_worker, "THIRD_PARTY.txt": src / "THIRD_PARTY.txt"})
    else:
        flags = [
            "cl",
            "/nologo",
            "/O2",
            "/std:c++17",
            "/EHsc",
            "/utf-8",
            "/Feworker.exe",
            "/I" + str(ROOT.parent),
            "/I" + str(SDK / "source/blender/nodes"),
            src / "worker.cc",
        ]
        if name == "surface":
            notices, lib = rust_notices(src, wd, args.splashsurf.resolve())
            files.update(notices)
            flags.extend(
                [
                    "/MD",
                    "/link",
                    lib,
                    "advapi32.lib",
                    "userenv.lib",
                    "ws2_32.lib",
                    "ntdll.lib",
                    "bcrypt.lib",
                    "synchronization.lib",
                ]
            )
        else:
            flags.append("/MT")
            for f in ("solve.py", "dispatch.py"):
                files[f] = src / f
        subprocess.run(flags, cwd=wd, check=True)
        files["worker.exe"] = wd / "worker.exe"
    package = wd / ("qx_" + name + ".zip")
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as z:
        for path, source in sorted(files.items()):
            z.writestr(
                zipfile.ZipInfo(path, (2026, 1, 1, 0, 0, 0)),
                source.read_bytes(),
                compress_type=zipfile.ZIP_DEFLATED,
            )
    env = dict(
        os.environ,
        BLENDER_USER_RESOURCES=str(wd),
        TEMP=str(wd),
        TMP=str(wd),
        TMPDIR=str(wd),
        PYTHONDONTWRITEBYTECODE="1",
    )
    for k in ("CONFIG", "SCRIPTS", "DATAFILES", "EXTENSIONS"):
        env["BLENDER_USER_" + k] = str(wd / k.lower())
    env.pop("BLENDER_USER_EXTENSIONS_REPOS", None)
    subprocess.run(
        [
            args.host.resolve(),
            "-b",
            "--factory-startup",
            "--offline-mode",
            "--disable-autoexec",
            "-t",
            "2",
            "--python-exit-code",
            "1",
            "-P",
            Path(__file__).resolve(),
            "--",
            name,
        ],
        cwd=wd,
        env=env,
        check=True,
        timeout=120,
    )
    with zipfile.ZipFile(package, "a", zipfile.ZIP_DEFLATED) as z:
        z.write(wd / "assets.blend", "assets.blend")
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / package.name).open("xb") as output:
        output.write(package.read_bytes())


if __name__ == "__main__":
    if "--" in sys.argv:
        export()
    else:
        p = argparse.ArgumentParser(description=__doc__)
        p.add_argument("name", choices=["sph", "surface", "ipc"])
        p.add_argument("--host", type=Path, required=True)
        p.add_argument("--sph-worker", type=Path)
        p.add_argument("--splashsurf", type=Path)
        p.add_argument("--out", type=Path, required=True)
        args = p.parse_args()
        with tempfile.TemporaryDirectory() as tmp:
            build(args, Path(tmp))
