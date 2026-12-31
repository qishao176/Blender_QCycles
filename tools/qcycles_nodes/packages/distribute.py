# SPDX-License-Identifier: GPL-3.0-or-later
"""Assemble reviewed Win64 builds and examples into individual, offline-installable extensions."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import zipfile

from bind_ofx import entries

ROOT = Path(__file__).resolve().parent
SOURCE = "https://github.com/qishao176/Blender_QCycles/tree/QCycles-nodes/tools/qcycles_nodes/packages"
LIB = ROOT / "src/ofx/library"
MISC_ZIP = "732554afd24d655a3585341ef06ffa0fed54c41d93c8105e854039b367d1302a"
BUNDLED = ("Misc", "CImg", "Shadertoy")
BUILDER_FILES = ("addon.py", "builder.py", "Build_OFX.cmd", "canvas_profiles.py", "Example.glsl",
                 "package.py", "paths.py", "profiles.py", "programs.py", "reactive.json", "scan.py",
                 "socket_ui.py", "NOTICE.txt")
ASSETS = {"ipc", "remesh", "sph", "surface", "xpbd"}
PACKAGES = {
    "qx_controls": ("controls", "Spatial Controls", "选中散布物体，点树脚圆环展开移动轴。点域整数 ID 必须唯一。"),
    "qx_motion_shapes": ("motion", "Motion Shapes", "合成器 N 面板 → 运动图形。NVIDIA CUDA 加速需要兼容驱动。"),
    "qx_nedo_plus": ("nedo", "NeDO+", "需要单独准备 NeDO 推理环境与权重。布料节点 N 面板中预热完成后手动启动。"),
    "qx_ofx_library": ("ofx", "OFX Library", "在合成器 N 面板 → OFX 选择效果。打开内附示例后可按 F12。"),
    "qx_ipc": ("ipc", "IPC", "重新求解前先准备独立 CPython 3.10 和 pyuipc。示例含 14 帧打包烘焙。"),
    "qx_quad_remesh": ("remesh", "Quad Remesh", "在几何节点中添加四边面重拓扑，接入网格。面数是近似目标。"),
    "qx_sph": ("sph", "SPH", "Shift A → SPH · 流体 → 流体模拟 · 发射与消亡。示例含 36 帧打包烘焙。"),
    "qx_surface": ("surface", "Liquid Surface", "独立液面重建需要 velocity 和 density。编辑示例中的上游粒子时另装 qx_sph.zip。"),
    "qx_xpbd": ("xpbd", "XPBD", "在几何节点菜单添加布料或绳索模拟。示例含 48 帧打包烘焙。"),
}
EXTRA = {"motion": ["Motion-" + name for name in ("Kinetic", "Orbit", "Phase", "Pulse")],
         "ofx": ["OFX Canvas"]}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write_zip(path, files):
    with zipfile.ZipFile(path, "x") as out:
        for name, data in sorted(files.items()):
            if name.startswith("/") or "\\" in name or ":" in name or ".." in name.split("/"):
                raise ValueError(name)
            # A Windows checkout and git archive may select different line endings.
            # Only normalize our own top-level texts. Leave upstream files untouched.
            if "/" not in name and (name in {"COPYING", "NOTICE.txt"} or
                                    name.endswith((".py", ".toml", ".cmd", ".md", ".glsl", ".json"))):
                data = data.replace(b"\r\n", b"\n")
            out.writestr(zipfile.ZipInfo(name, (2026, 12, 31, 0, 0, 0)), data,
                         compress_type=zipfile.ZIP_DEFLATED, compresslevel=8)
    print(path.name, path.stat().st_size, flush=True)


def portable_ofx(files, original, misc):
    data = entries({})
    from package import compact, encode
    if original.read("nodes.json") != data["nodes.json"]:
        raise ValueError("Expected the 364-entry OFX Library schema")
    info = json.loads(data["catalog.json"])
    # The template is immutable. Only the local path table is materialized by the trusted add-on.
    for src in info["sources"]:
        name = src["name"]
        if name not in BUNDLED:
            continue
        member = f"{name}.ofx.bundle/Contents/Win64/{name}.ofx"
        src.update(path="ofx/" + member, bundled=True)
        blob = misc.read(member) if misc else original.read(src["path"])
        if sha(blob) != src["sha"]:
            raise ValueError("Wrong version: " + name)
        files[src["path"]] = blob
    count = sum(bool(info["sources"][fx["source"]].get("bundled")) for fx in info["fx"])
    if count != 345:
        raise ValueError("Unexpected portable coverage")
    # Copy copyright, notices and exact source manifests, excluding third-party shader presets.
    archive = misc or original
    prefix = ("" if misc else "ofx/") + "openfx-misc-testing/"
    for item in archive.infolist():
        if item.filename.startswith(prefix) and not item.is_dir():
            name = item.filename.removeprefix(prefix)
            if name in {"LICENSE.txt", "README.txt", "SOURCES.txt"} or name.startswith(("LICENSES/", "sources/")):
                files["ofx/openfx-misc-testing/" + name] = archive.read(item)
    for name in ("SOURCES.txt", "sources/SOURCES-MANIFEST.txt", "LICENSE.txt",
                 "LICENSES/CImg-notice.txt", "LICENSES/Shadertoy/LLVM-LICENSE.TXT"):
        if "ofx/openfx-misc-testing/" + name not in files:
            raise ValueError(name)
    del data["loader.dat"]
    files.update(data)
    files["loader.template"] = encode(info)
    files["catalog.json"] = compact(info).encode()
    files["NOTICE.txt"] = (LIB / "NOTICE.txt").read_bytes()
    files["ofx_child.exe"] = original.read("ofx_child.exe")


def bundled_doc(text, base):
    return re.sub(r"\]\((?!https?://|#)([^)]+)\)", lambda m: "](" + base + "/" + m[1] + ")", text)


def release(base, out, misc):
    guide = (ROOT / "README.md").read_text("utf8")
    sections = {s.partition("\n")[0]: s.partition("\n")[2] for s in guide.split("\n## ")[1:]}
    for ident, (kind, title, intro) in PACKAGES.items():
        folder = {"controls": ROOT.parent / "controls", "motion": ROOT / "src/motion/src",
                  "ofx": LIB / "presets" / ident}.get(kind, ROOT / "src" / kind)
        source = SOURCE.rsplit("/", 1)[0] + "/controls" if kind == "controls" else SOURCE + "/src/" + kind
        manifest = (folder / "blender_manifest.toml").read_bytes()
        version = re.search(rb'(?m)^version = "([^"]+)"', manifest)[1].decode()
        license_id = "2.0" if b"SPDX:GPL-2.0-or-later" in manifest else "3.0"
        files = {"COPYING": (ROOT / f"GPL-{license_id}-or-later.txt").read_bytes()}
        with zipfile.ZipFile(base / (ident + ".zip")) as original:
            files["worker.exe"] = original.read("worker.exe")
            if kind == "ofx":
                portable_ofx(files, original, misc)
            else:
                modules = ["__init__.py", "nodes.json", "blender_manifest.toml"]
                if kind == "motion":
                    modules.extend(["keys.py", "pen.py", "shapes.py", "motion.py", "stack.py",
                                    "stroke.py", "preview.py", "i18n.py"])
                if kind == "nedo":
                    modules.append("solver_plus.py")
                if kind == "ipc":
                    modules.extend(["dispatch.py", "solve.py"])
                for name in modules:
                    files[name] = (folder / name).read_bytes()
                if json.loads(files["nodes.json"]) != json.loads(original.read("nodes.json")):
                    raise ValueError("Incompatible worker schema: " + ident)
                for name in original.namelist():
                    if name in {"THIRD_PARTY.txt", "NOTICE.txt", "LICENSE.txt"} or name.startswith("licenses/"):
                        files[name] = original.read(name)
            if kind in ASSETS:
                files["assets.blend"] = original.read("assets.blend")
        readme = (f"# {title} {version} · QCycles 5.3.1 / Windows x64\n\n{intro}\n\n"
                  f"核对来源后，在偏好设置 → 节点扩展中手动信任节点扩展，从磁盘安装原始 {ident}.zip 并启用。"
                  "需要带 External Node SDK 1.21 或以上相应能力的 QCycles。"
                  "可另外解压此包，从 examples 打开示例，编辑时请另存为。勿把项目保存进扩展安装目录。\n\n"
                  f"[插件源码]({source}) · [构建方法与第三方依赖来源]({SOURCE}#源码重建) · "
                  "[属性速查](ATTRIBUTES.md) · 许可原文见 COPYING。\n\n")
        if kind in ASSETS:
            body = (folder / "README.md").read_text("utf8").replace("../ATTRIBUTES.md", "ATTRIBUTES.md")
            readme += body + "\n"
        if kind in {"surface", "sph"}:
            readme += ("\n若缺少 MSVCP140、VCRUNTIME140 或 VCOMP140，请安装 Microsoft 官方 "
                       "[Visual C++ x64 运行库](https://aka.ms/vs/17/release/vc_redist.x64.exe)。\n")
        for key in {"motion": ["动画与效果", "钢笔和新建曲线"], "ofx": ["OFX 使用方法"],
                    "ipc": ["IPC 可选依赖"], "nedo": ["NeDO+ 使用方法"]}.get(kind, []):
            readme += "\n## " + key + "\n" + bundled_doc(sections[key], SOURCE)
        if kind in {"nedo", "ipc"}:
            tool = "prepare_nedo.py" if kind == "nedo" else "prepare_runtime.py"
            files[tool] = (folder / tool).read_bytes()
            if kind == "ipc":
                readme = readme.replace(SOURCE + "/src/ipc/" + tool, tool)
                readme = readme.replace(" -B src/ipc/" + tool, " -B " + tool)
                readme = readme.replace("下面的命令从源码目录运行，使用解压副本时去掉 src/ipc/ 前缀。",
                                        "请在解压目录执行下列命令。")
                readme = readme.partition("[软刚接触边界]")[0]
        files["README.md"] = readme.encode()
        files["ATTRIBUTES.md"] = bundled_doc((ROOT / "src/ATTRIBUTES.md").read_text("utf8"),
                                               SOURCE + "/src").encode()
        for example in [ident] + EXTRA.get(kind, []):
            name = example + ".blend"
            files["examples/" + name] = (base / name).read_bytes()
            shutil.copyfile(base / name, out / name)
        write_zip(out / (ident + ".zip"), files)

    with zipfile.ZipFile(base / "ofx_library_builder.zip") as original:
        builder = {name: original.read(name) for name in ("scanner.exe", "worker.exe", "ofx_child.exe")}
    builder.update({name: (LIB / name).read_bytes() for name in BUILDER_FILES})
    builder["COPYING"] = (ROOT / "GPL-3.0-or-later.txt").read_bytes()
    builder["README.md"] = ("# OFX Library Builder\n\n解压工具后运行 Build_OFX.cmd，勿安装为扩展。"
                            "需要 Windows x64、Python 3.10+ 和 Tk。仅扫描自己信任且获准使用的 OFX。"
                            "扫描会执行所选代码，生成的 ZIP 绑定本机文件和 SHA-256，仅供本机使用。\n\n"
                            + SOURCE + "/src/ofx/library\n").encode()
    write_zip(out / "ofx_library_builder.zip", builder)
    checks = "".join(f"{sha(p.read_bytes())}  win64/{p.name}\n" for p in sorted(out.iterdir()))
    (out.parent / "SHA256SUMS.txt").write_text(checks, "utf8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=ROOT / "win64", help="Trusted build ZIPs and 14 example files")
    parser.add_argument("--misc", type=Path, help="Pinned upstream archive, required for the first portable build")
    parser.add_argument("--out", type=Path, required=True, help="New parent directory for win64/ and checksums")
    args = parser.parse_args()
    if args.misc and sha(args.misc.read_bytes()) != MISC_ZIP:
        parser.error("Wrong OpenFX-Misc CI build. See README for the required digest.")
    args.out.mkdir(parents=True, exist_ok=False)
    dest = args.out / "win64"
    dest.mkdir()
    if args.misc:
        with zipfile.ZipFile(args.misc) as trusted:
            release(args.base, dest, trusted)
    else:
        release(args.base, dest, None)
