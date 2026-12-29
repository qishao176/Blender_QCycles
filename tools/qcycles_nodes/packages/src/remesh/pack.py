# SPDX-License-Identifier: GPL-3.0-or-later
"""Package a Release build and its exact license notices. No build in the SDK checkout."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent


def eigen_notices(eigen):
    """Include additional notices even for templates whose instantiation is optional."""
    root = eigen / "Eigen"
    version = (root / "Version").read_text("utf8")
    fields = re.findall(r"^#define EIGEN_(?:MAJOR|MINOR|PATCH|PRERELEASE)_VERSION (.+)$", version, re.M)
    if fields != ["5", "0", "1", '"dev"']:
        raise ValueError("Review third-party notices before using a different Eigen revision")
    src = root / "src"
    paths = [
        src / p for p in ("Core/arch/Default/BFloat16.h", "Core/arch/Default/Half.h",
                          "Core/util/MKL_support.h", "Geometry/AlignedBox.h", "LU/arch/InverseSize4.h",
                          "OrderingMethods/Amd.h", "OrderingMethods/Eigen_Colamd.h",
                          "SparseCholesky/SimplicialCholesky_impl.h", "SparseCore/SparseColEtree.h")
    ]
    paths += [p for p in sorted((src / "SparseLU").glob("*.h"))
              if "Xerox Corporation" in p.read_text("utf8")]
    for path in paths:
        text = path.read_text("utf8")
        header, marker, _ = text.partition("\n#ifndef ")
        if not marker or "Copyright" not in header or "#include" in header:
            raise ValueError(f"Review Eigen header notice in {path}")
        yield path.relative_to(eigen).as_posix() + "\n" + header.strip()
    ilut = src / "IterativeLinearSolvers/IncompleteLUT.h"
    text = ilut.read_text("utf8")
    section = text[text.index(" * NOTE : The following implementation"):].split("*/", 1)[0]
    yield ilut.relative_to(eigen).as_posix() + "\n" + section.rstrip()


def notices(sdk, eigen):
    qf = sdk / "extern/quadriflow"
    spdx = sdk / "release/license/spdx"
    lemon = qf / "3rd/lemon-1.3.1"
    notices = [
        "QCycles Quad Remesh. Worker and extension licensed under GPL-3.0-or-later.\n"
        "Adapted from Blender intern/quadriflow/quadriflow_capi.cpp (2019 Blender Authors),\n"
        "CMake configuration (2019 Blender Foundation) and the QCycles worker example and wire\n"
        "definitions (GPL-2.0-or-later). See LICENSE.txt and the source supplied beside this package.",
        "QuadriFlow (Blender fork, upstream 27a6867, https://github.com/hjwdzh/QuadriFlow).\n"
        "The build omits the external SAT integration. The actual upstream LICENSE.txt follows.\n"
        "loader.cpp copyright 2017 Jingwei. All rights reserved.\n\n"
        + (qf / "LICENSE.txt").read_text("utf8"),
        "Boykov-Kolmogorov max flow patch. Copyright (c) 2006 Stephan Diederich,\n"
        "Copyright (c) 2024 Blender Authors.\n" + (spdx / "MIT.txt").read_text("utf8"),
        "LEMON 1.3.1\n" + (lemon / "LICENSE").read_text("utf8"),
    ]
    headers = set()
    for file in sorted((lemon / "lemon").rglob("*")):
        if file.suffix not in {".h", ".cc"}:
            continue
        text = file.read_text("utf8", errors="replace")
        block = re.match(r"/\*.*?\*/", text, re.S)
        if block and "Copyright" in block.group(0):
            headers.add(block.group(0))
    notices.extend(sorted(headers))
    pcg = (qf / "3rd/pcg32/pcg32/pcg32.h").read_text("utf8").split("*/", 1)[0] + "*/"
    notices += [
        pcg + "\n" + (spdx / "Apache-2.0.txt").read_text("utf8"),
        "Eigen 5.0.1-dev. Blender's pinned source revision:\n"
        "https://gitlab.com/libeigen/eigen/-/tree/8a1083e9bf41b91fdea6546681f806154efdc25a\n"
        "Unmodified headers with EIGEN_MPL2_ONLY. See source headers for individual authors.\n"
        + (spdx / "MPL-2.0.txt").read_text("utf8"),
    ]
    notices.append("Additional notices from included Eigen headers. Intel MKL is not linked.")
    notices.extend(eigen_notices(eigen))
    return "\n\n".join(notices).encode("utf8")


def archive(path, files):
    with zipfile.ZipFile(path, "w") as package:
        for name, data in sorted(files.items()):
            package.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sdk", type=Path)
    parser.add_argument("worker", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--blender", required=True, type=Path, help="QCycles host for the group asset")
    parser.add_argument("--eigen", type=Path, help="Same include directory used by CMake")
    args = parser.parse_args()
    if args.eigen is None:
        cache = args.worker.parent / "CMakeCache.txt"
        entry = re.search(r"^EIGEN_INCLUDE_DIR:PATH=(.+)$", cache.read_text("utf8"), re.M) if cache.is_file() else None
        if not entry:
            parser.error("Specify --eigen or keep CMakeCache.txt beside the worker")
        args.eigen = Path(entry.group(1))
    args.out.mkdir(parents=True, exist_ok=True)
    metadata = json.loads((ROOT / "nodes.json").read_text("utf8"))
    path = args.out / (metadata["id"] + ".zip")
    files = {name: (ROOT / name).read_bytes() for name in (
        "__init__.py", "nodes.json", "blender_manifest.toml", "README.md")}
    files["LICENSE.txt"] = (args.sdk / "release/license/spdx/GPL-3.0-or-later.txt").read_bytes()
    files["THIRD_PARTY.txt"] = notices(args.sdk, args.eigen)
    files[metadata["worker"]] = args.worker.read_bytes()
    if metadata["id"].encode() + b"@" + metadata["version"].encode() not in files[metadata["worker"]]:
        raise RuntimeError("The worker identity does not match the package")
    # Generate the asset using the same registered menu factory that users invoke.
    with tempfile.TemporaryDirectory(prefix="asset-", dir=args.out.resolve()) as wd:
        staged = Path(wd) / path.name
        archive(staged, files)
        subprocess.run([sys.executable, "-X", "utf8", ROOT / "verify_remesh.py", args.blender,
                        staged, wd, "--export-asset"], check=True, timeout=120)
        files["assets.blend"] = (Path(wd) / "assets.blend").read_bytes()
        archive(staged, files)
        staged.replace(path)
    print(path, hashlib.sha256(path.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
