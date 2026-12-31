# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit dependency setup. Never edit Blender preferences or global environment variables."""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

if sys.platform != "win32" or sys.version_info[:2] != (3, 10) or sys.maxsize < 2**32:
    raise SystemExit("Run using Windows x64 CPython 3.10")
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("deps", type=Path, help="Absolute QCYCLES_NODE_DEPS directory")
parser.add_argument("--check", action="store_true", help="Inspect an existing installation without downloading")
args = parser.parse_args()
if not args.deps.is_absolute() or len(args.deps.drive) != 2:
    parser.error("Expected a local absolute Windows path")
root = args.deps / "pyuipc" / "1.0.1"
if args.check:
    home = Path((root / "home.txt").read_text("utf8").strip())
    for path in (home / "python310.dll", home / "python.exe", root / "site/uipc/__init__.py",
                 root / "site/pyuipc-1.0.1.dist-info/METADATA"):
        if not home.is_absolute() or not path.is_file():
            raise FileNotFoundError(path)
    print("Verified CPython and pyuipc layout. CUDA not probed.")
    sys.exit(0)
if root.exists():
    raise FileExistsError(root)
root.parent.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(dir=root.parent, prefix="prepare_") as tmp:
    stage = Path(tmp) / "ready"
    stage.mkdir()
    subprocess.run([sys.executable, "-I", "-m", "pip", "--isolated", "install", "--only-binary=:all:",
                    "--index-url", "https://pypi.org/simple", "--no-compile", "--target", stage / "site",
                    "--report", stage / "installed.json", "pyuipc==1.0.1"], check=True)
    subprocess.run([sys.executable, "-I", "-S", "-B", "-c",
                    'import sys,runpy; sys.path.insert(0,sys.argv[1]); sys.argv=["uipc","doctor","--probe-cuda"]; '
                    'runpy.run_module("uipc",run_name="__main__")', str(stage / "site")], check=True)
    (stage / "home.txt").write_text(sys.base_prefix + "\n", encoding="utf8")
    stage.rename(root)
print("Ready", root)
