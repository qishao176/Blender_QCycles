# SPDX-License-Identifier: GPL-3.0-or-later
"""Rebuild one package in a VS x64 developer shell. Does not scan or install plug-ins."""
import argparse
import json
import os
import shutil
from pathlib import Path
from bind_ofx import entries
import subprocess
import tempfile
import zipfile

root = Path(__file__).resolve().parent
sdk = Path(os.getenv("QX_SDK", root.parents[2])).resolve()
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("name", choices=["nedo", "motion", "sph", "library", "controls"])
parser.add_argument("--out", type=Path, default=root / "dist")
parser.add_argument("--cpu-only", action="store_true", help="Build Motion Shapes without CUDA")
args = parser.parse_args()
if args.cpu_only and args.name != "motion":
    parser.error("--cpu-only applies only to motion")
dest = args.out.resolve()
dest.mkdir(parents=True, exist_ok=True)
ofx = args.name == "library"
src = root / "src" / ("ofx" if ofx else "") / args.name


def compile_exe(directory, source, exe, extra=()):
    subprocess.run(["cl", "/nologo", "/MT", "/std:c++17", "/O2", "/EHsc", "/utf-8",
                    *includes, src / source, *extra, "/Fe:" + str(directory / exe)],
                   cwd=directory, check=True)


def archive(name, entries):
    with zipfile.ZipFile(dest / name, "x", zipfile.ZIP_DEFLATED) as z:
        for key, path in entries.items():
            z.write(path, key)
    print(dest / name)


def motion_cuda(work):
    nvcc = shutil.which("nvcc")
    if not nvcc:
        raise RuntimeError("Use CUDA Toolkit 12.x on PATH or build motion --cpu-only")
    ptx = work / "motion.ptx"
    subprocess.run([nvcc, "--ptx", "--std=c++17", "-arch=compute_75", "--fmad=false",
                    "-o", ptx, src / "kernels.cu"], check=True, cwd=work)
    # A byte array also works with MSVC's string literal length limit.
    data = ptx.read_bytes() + b"\0"
    with (work / "motion_ptx.hh").open("w", encoding="ascii") as hdr:
        hdr.write("static const unsigned char motion_ptx[] = {\n")
        for i in range(0, len(data), 32):
            hdr.write(",".join(map(str, data[i:i+32])) + ",\n")
        hdr.write("};\n")
    includes.extend(["/DMOTION_CUDA", "/I" + str(work),
                     "/I" + str(Path(nvcc).resolve().parents[1] / "include")])


def build(work):
    names = ["__init__.py", "blender_manifest.toml", "nodes.json"]
    entry = src
    worker = work / "worker.exe"
    if args.name == "controls":
        import sys
        if (dest / "qx_controls.zip").exists():
            raise FileExistsError(dest / "qx_controls.zip")
        subprocess.run([sys.executable, sdk / "tools/qcycles_nodes/controls/build.py", dest], check=True)
        return
    if not ofx:
        if args.name == "sph":
            # Build SPlisHSPlasH and link the adapter first (native.cmd, compile.cmd).
            worker = src / "worker.exe"
            names.append("THIRD_PARTY.txt")
            name = "qx_sph"
        else:
            if args.name == "motion" and not args.cpu_only:
                motion_cuda(work)
            compile_exe(work, "worker.cc", worker.name)
            if args.name == "motion":
                entry = src / "src"
                names.extend(["keys.py", "pen.py", "shapes.py", "motion.py"])
                name = "qx_motion_shapes"
            else:
                names.append("solver_plus.py")
                name = "qx_nedo_plus"
        files = {n: entry / n for n in names}
        if args.cpu_only:
            data = json.loads(files["nodes.json"].read_text("utf8"))
            for node in data["nodes"]:
                node["compute"] = "cpu"
            files["nodes.json"] = work / "nodes.json"
            files["nodes.json"].write_text(json.dumps(data, ensure_ascii=False), "utf8")
        archive(name + ".zip", {**files, "worker.exe": worker})
        return

    openfx = Path(os.environ["OFX"]).resolve()
    support = openfx / "HostSupport"
    headers = [openfx / "include", support / "include", sdk / "source/blender/nodes",
               sdk / "tools/qcycles_nodes"]
    headers.extend([Path(os.environ["VIEW_HEADERS"]), Path(os.environ["QX_CUDA"]) / "include"])
    includes.extend("/I" + str(p.resolve()) for p in headers)
    prop = [support / "src/ofxhPropertySuite.cpp"]
    compile_exe(work, "worker.cc", "worker.exe")
    compile_exe(work, "ofx_child.cc", "ofx_child.exe", prop)
    binaries = {n: work / n for n in ["worker.exe", "ofx_child.exe"]}
    binaries["NOTICE.txt"] = src / "NOTICE.txt"
    compile_exe(work, "host.cpp", "scanner.exe", prop)
    builder = {p.name: p for p in src.iterdir()
               if p.suffix in {".py", ".cmd", ".json", ".glsl"}}
    archive("ofx_" + args.name + "_builder.zip",
            {**builder, **binaries, "scanner.exe": work / "scanner.exe",
             "COPYING": root / "GPL-3.0-or-later.txt"})
    with zipfile.ZipFile(dest / "qx_ofx_library.zip", "x", zipfile.ZIP_DEFLATED) as package:
        for n, data in entries({}).items():
            package.writestr(n, data)
        for n, file in binaries.items():
            package.write(file, n)


if __name__ == "__main__":
    includes = []
    with tempfile.TemporaryDirectory() as folder:
        build(Path(folder))
