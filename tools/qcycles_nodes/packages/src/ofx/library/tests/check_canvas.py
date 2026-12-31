# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise a locally built, trusted OFX ZIP from a private Blender installation."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

MISC = "86575ac85f0ab0a08e971212dfd6dca9406a2081bdb3a39a24f152d587a00df0"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--blender", type=Path, required=True)
    p.add_argument("--package", type=Path, required=True, help="Trusted local OFX Library ZIP")
    p.add_argument("--out", type=Path, required=True, help="Parent of a new isolated directory")
    p.add_argument("--gpu", action="store_true", help="GPU compositor, OFX still runs on CPU")
    p.add_argument("--alongside", type=Path, help="Also install a trusted full local Library ZIP with --sequence")
    suite = p.add_mutually_exclusive_group()
    suite.add_argument("--viewer", action="store_true", help="Run a separate non-background Viewer check")
    suite.add_argument("--renew", action="store_true", help="Verify reuse and recycling of the isolated child")
    suite.add_argument("--sequence", action="store_true", help="Test the local OFX Sequence ZIP from bind_ofx.py")
    suite.add_argument("--subframe", action="store_true", help="Test TimeBlur rejection with the full local Library ZIP")
    suite.add_argument("--size", choices=("1080p", "uhd"), help="Render a larger solid and a four-node pipeline")
    args = p.parse_args()
    if args.alongside and not args.sequence:
        p.error("--alongside requires --sequence")
    blender = args.blender.resolve(strict=True)
    package = args.package.resolve(strict=True)
    with zipfile.ZipFile(package) as z:
        catalog = json.loads(z.read("catalog.json"))
        effects = [fx for fx in catalog["fx"] if fx.get("canvas")]
        expected = {3, 10, 17, 80, 82, 83, 93, 119, 120, 129, 156, 157, 212, 216, 232, 240, 241, 243, 244, 247}
        if args.sequence:
            expected = {119, 120, 129, 157, 243, 244}
            if catalog["key"].split("@")[0] != "qx_ofx_sequence":
                p.error("Expected a ZIP built with bind_ofx.py --sequence")
        if len(effects) != len(expected) or {fx["index"] for fx in effects} != expected:
            p.error("Unexpected pinned Misc profiles in the package")
        wire = [c.get("wire") for fx in effects for c in fx["controls"]]
        if not args.sequence and [wire.count(t) for t in (12, 13, 20)] != [24, 86, 22]:
            p.error("Expected the typed Misc profiles with native Int, Bool and Menu controls")
        for index in {fx["source"] for fx in effects}:
            source = catalog["sources"][index]
            if source.get("bundled"):
                member = "ofx/Misc.ofx.bundle/Contents/Win64/Misc.ofx"
                if (source["path"] != member or source["sha"] != MISC or
                        hashlib.sha256(z.read(member)).hexdigest() != MISC):
                    p.error("Expected the pinned bundled open-source Misc.ofx")
                continue
            path = Path(source["path"]).resolve(strict=True)
            if (source["sha"] != MISC or path.name.lower() != "misc.ofx" or
                    str(path).startswith("\\\\") or hashlib.sha256(path.read_bytes()).hexdigest() != MISC):
                p.error("Expected the pinned local open-source Misc.ofx")
    args.out.mkdir(parents=True, exist_ok=True)
    wd = Path(tempfile.mkdtemp(dir=args.out.resolve(), prefix="ofx_canvas_"))
    print(wd, flush=True)
    if args.subframe:
        sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
        from bind_ofx import sequence_entries
        with zipfile.ZipFile(package) as z:
            probe = sequence_entries({n: z.read(n) for n in z.namelist()}, probe=True)
        package = wd / "qx_ofx_sequence_probe.zip"
        with zipfile.ZipFile(package, "x", zipfile.ZIP_DEFLATED) as z:
            for name, data in probe.items():
                z.writestr(name, data)
    env = dict(os.environ)
    env.pop("QX_SIDE_ZIP", None)
    if args.alongside:
        env["QX_SIDE_ZIP"] = str(args.alongside.resolve(strict=True))
    for key in ("QCYCLES_NODE_DEPS", "BLENDER_USER_EXTENSIONS_REPOS", "BLENDER_SYSTEM_SCRIPTS",
                "BLENDER_SYSTEM_EXTENSIONS", "QX_OFX_PRIVATE_TRACE", "QX_OFX_NO_REUSE", "PYTHONOPTIMIZE"):
        env.pop(key, None)
    for key in ("TEMP", "TMP", "TMPDIR", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA",
                "BLENDER_USER_RESOURCES"):
        env[key] = str(wd)
    for name in ("config", "extensions", "scripts", "datafiles"):
        env["BLENDER_USER_" + name.upper()] = str(wd / name)
    selected = args.size or ("renew" if args.renew else "viewer" if args.viewer else "canvas")
    if args.sequence:
        selected = "sequence"
    elif args.subframe:
        selected = "subframe"
    env.update(PYTHONDONTWRITEBYTECODE="1", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1",
               OFX_PLUGIN_PATH="", QX_OFX_LAB_TRACE="1", QX_HOME=str(wd), QX_ZIP=str(package),
               QX_DEVICE="GPU" if args.gpu else "CPU", QX_CANVAS_TEST=selected)
    mode = "--no-window-focus" if args.viewer else "--background"
    command = [blender, mode, "--factory-startup", "--offline-mode", "--disable-autoexec",
               "-t", "3", "--python-exit-code", "2", "--python", Path(__file__).with_name("canvas_scene.py").resolve()]
    startup = None
    if os.name == "nt":
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
    with (wd / "blender.log").open("xb") as log:
        result = subprocess.run(command, startupinfo=startup, cwd=wd, env=env, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=subprocess.STDOUT, timeout=240)
    output = (wd / "blender.log").read_text("utf8", "replace")
    if result.returncode or "LAB DONE" not in output or "Traceback" in output:
        raise SystemExit(output[-1800:])
    data = json.loads((wd / "results.json").read_text("utf8"))
    failures = [item["case"] for item in data["runs"] if not item.get("ok")]
    expected_count = {"viewer": 3, "renew": 66, "canvas": 140, "sequence": 30,
                      "subframe": 2, "1080p": 6, "uhd": 6}[selected]
    if len(data["runs"]) != expected_count or len({r["case"] for r in data["runs"]}) != expected_count:
        raise SystemExit(f"Expected {expected_count} distinct checks in {selected}")
    if failures:
        raise SystemExit(f"Failed {failures}")
    print(f"Passed {len(data['runs'])} checks on {data['device']}")


if __name__ == "__main__":
    main()
