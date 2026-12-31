# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in, local NeDO adapter environment. No Blender or user preference changes."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

COMMIT = "c9134bfb432291fb196ecbac6e19c8f402718c62"
SOURCE = "ed3f0f82084853110ddb5ebdb49c2a8fb6fb36a13b3fb3d2bdba1a844e482e44"
MODEL = "checkpoints/2026-12-05.pt"
PIN = "2be06733c735120e89ad008b1a79e216290a3026db9b83d5cb6389e06b3c498f"


def check(root):
    for item in ("runtime/python.exe", "runtime/python311.dll", "upstream/config.yaml",
                 "upstream/nedo/model.py", "upstream/nedo/solver/solver.py"):
        if not (root / item).is_file():
            raise FileNotFoundError(item)
    if hashlib.sha256((root / "upstream" / MODEL).read_bytes()).hexdigest() != PIN:
        raise ValueError("Unexpected NeDO model")
    # Check dependencies without loading weights, initializing CUDA or warming kernels.
    subprocess.run([root / "runtime/python.exe", "-I", "-B", "-c",
                    "import sys, importlib.util as util; "
                    "assert sys.version_info[:2]==(3,11) and sys.maxsize>2**32; "
                    "missing=[m for m in 'torch triton numpy scipy warp yaml trimesh'.split() "
                    "if util.find_spec(m) is None]; "
                    "sys.exit('Missing modules: '+', '.join(missing) if missing else 0)"], check=True)
    print("Verified layout, Python modules and checkpoint digest. GPU and inference not tested.")


def prepare(root, source):
    if sys.version_info[:2] != (3, 11) or sys.maxsize < 2**32:
        raise SystemExit("Run with a standard Windows x64 CPython 3.11 installation")
    if root.exists():
        raise FileExistsError(root)
    if hashlib.sha256(source.read_bytes()).hexdigest() != SOURCE:
        raise ValueError("Expected the original GitHub ZIP of zhojyu/nedo at " + COMMIT)
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root.parent, prefix="nedo_") as stage:
        unpack = Path(stage) / "ready"
        runtime = unpack / "runtime"
        runtime.mkdir(parents=True)
        # Copy only the local interpreter and stdlib, never the user's installed packages.
        base = Path(sys.base_prefix)
        for name in ("python.exe", "python311.dll", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
            if (base / name).is_file():
                shutil.copy2(base / name, runtime / name)
        for name in ("Lib", "DLLs", "include", "libs"):
            shutil.copytree(base / name, runtime / name, ignore=shutil.ignore_patterns(
                "site-packages", "__pycache__", "*.pyc", "*.pyo", "sitecustomize.py", "usercustomize.py"))
        with zipfile.ZipFile(source) as upstream:
            for item in upstream.namelist():
                rel = item.removeprefix("nedo-" + COMMIT + "/")
                if rel in {"LICENSE", "config.yaml", MODEL} or (rel.startswith("nedo/") and rel.endswith((".py", ".cu"))):
                    target = unpack / "upstream" / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(upstream.read(item))
        site = runtime / "Lib/site-packages"
        pip = [sys.executable, "-I", "-B", "-m", "pip", "--isolated", "install", "--only-binary=:all:",
               "--target", site, "--no-compile", "--index-url", "https://pypi.org/simple"]
        # Use the official PyTorch wheel, without exposing other dependencies to additional indices.
        torch = ("https://download.pytorch.org/whl/cu128/torch-2.7.0%2Bcu128-cp311-cp311-win_amd64.whl"
                 "#sha256=bf88f647d76d79da9556ca55df49e45aff1d66c12797886364343179dd09a36c")
        subprocess.run([*pip, torch, "numpy==1.26.4", "scipy==1.15.1", "PyYAML==6.0.2",
                        "warp-lang==1.18.0", "trimesh==5.1.1", "triton-windows==3.3.1.post21",
                        "packaging", "psutil", "colorama", "setuptools", "--report", unpack / "wheels.json"],
                       check=True)
        check(unpack)
        unpack.rename(root)
    print("Prepared", root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Local absolute QX_NEDO_ROOT directory")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="Only inspect a trusted existing environment")
    action.add_argument("--source", type=Path, help="User-provided official NeDO ZIP with permitted checkpoint")
    args = parser.parse_args()
    if os.name != "nt" or not args.root.is_absolute() or len(args.root.drive) != 2:
        parser.error("Expected a local Windows drive")
    if args.check:
        check(args.root)
    else:
        prepare(args.root, args.source)
