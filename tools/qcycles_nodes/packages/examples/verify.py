# SPDX-License-Identifier: GPL-3.0-or-later
"""Rebuild and test example projects. Pass an empty output directory."""

from pathlib import Path
import sys
import subprocess
import shutil
import os
import tempfile
import time
from contextlib import contextmanager
import argparse


@contextmanager
def profile(parent):
    """Allow worker descendants to release their Windows working directory after exit."""
    directory = Path(tempfile.mkdtemp(dir=parent, prefix="qx-scene-"))
    try:
        yield str(directory)
    finally:
        if directory.resolve().parent != parent or directory.is_symlink():
            raise RuntimeError("Unexpected directory for temporary profile")
        for attempt in range(21):
            try:
                shutil.rmtree(directory)
                break
            except PermissionError as error:
                if attempt == 20 or getattr(error, "winerror", 0) not in (5, 32):
                    raise
                time.sleep(0.1)


here = Path(__file__).resolve().parent
cli = argparse.ArgumentParser()
cli.add_argument("host", type=Path)
cli.add_argument("out", type=Path)
cli.add_argument("--packages", type=Path, default=here.parent / "win64")
stages = ["common", "forces", "flow", "studio", "ipc", "ipc_offline", "reopen", "bake", "offline"]
cli.add_argument("--steps", nargs="+", choices=stages, default=stages)
args = cli.parse_args()
dest = args.out.resolve()
dest.mkdir(exist_ok=True, parents=True)
names = ["qx_ipc"] if "ipc" in args.steps else []
if any(step not in {"ipc", "ipc_offline", "offline"} for step in args.steps):
    names += ["qx_sph", "qx_surface"]
for name in names:
    src = args.packages / (name + ".zip")
    if (dest / src.name).exists():
        if (dest / src.name).read_bytes() != src.read_bytes():
            raise ValueError("Mismatched package " + name)
    else:
        shutil.copy2(src, dest / src.name)
for step in args.steps:
    print("STAGE", step, flush=True)
    with profile(dest) as tmp:
        env = dict(
            os.environ,
            BLENDER_USER_RESOURCES=tmp,
            TEMP=tmp,
            TMP=tmp,
            TMPDIR=tmp,
            PYTHONDONTWRITEBYTECODE="1",
            OPENBLAS_NUM_THREADS="1",
            QX_TEST_KIT=str(dest),
        )
        for n in ("CONFIG", "EXTENSIONS", "SCRIPTS", "DATAFILES"):
            env["BLENDER_USER_" + n] = str(Path(tmp) / n.lower())
        env.pop("BLENDER_USER_EXTENSIONS_REPOS", None)
        if step in {"offline", "ipc_offline"}:
            env.pop("QCYCLES_NODE_DEPS", None)
        subprocess.run(
            [
                args.host.resolve(),
                "-b",
                "--factory-startup",
                "--offline-mode",
                "--disable-autoexec",
                "-t",
                "4",
                "--python-exit-code",
                "2",
                "-P",
                here / (step + ".py"),
                "--",
                "isolated",
            ],
            # Windows may keep a child working directory open briefly after CUDA shutdown.
            cwd=dest,
            env=env,
            check=True,
            timeout=600,
        )
