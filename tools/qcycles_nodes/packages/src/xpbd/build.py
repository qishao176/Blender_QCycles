# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the offline package against a pinned, clean upstream checkout."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

PBD_VERSION = 'f8bf0670f95d94cd3231fedc3777c193dc369e02'
HERE = Path(__file__).resolve().parent


def write_zip(path, files):
    with zipfile.ZipFile(path, 'w') as z:
        for name, source in sorted(files.items()):
            z.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), source.read_bytes(),
                       compress_type=zipfile.ZIP_DEFLATED)


def build(pbd, output, blender):
    blender = blender.resolve(strict=True)
    pbd = pbd.resolve(strict=True)
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    work = output / 'build'
    work.mkdir(exist_ok=True)

    def git(*args):
        return subprocess.check_output(['git', '-C', pbd, *args], text=True).strip()

    if git('rev-parse', 'HEAD') != PBD_VERSION or git('status', '--porcelain'):
        raise RuntimeError('Expected an unmodified PositionBasedDynamics checkout at ' + PBD_VERSION)
    subprocess.run(['cmake', '-G', 'Ninja', '-S', HERE, '-B', work, '-DCMAKE_BUILD_TYPE=Release',
                    '-DPBD_SOURCE:PATH=' + str(pbd)], check=True, cwd=work)
    subprocess.run(['cmake', '--build', work, '--target', 'worker', '-j', '2'], check=True)
    subprocess.run([work / 'worker.exe', '--check'], check=True, cwd=work)

    files = {name: HERE / name for name in ('__init__.py', 'blender_manifest.toml', 'nodes.json',
                                           'README.md', 'NOTICE.txt')}
    files['worker.exe'] = work / 'worker.exe'
    files['licenses/PBD.txt'] = pbd / 'LICENSE'
    files['licenses/GPL-3.0-or-later.txt'] = HERE.parents[1] / 'GPL-3.0-or-later.txt'
    for name in ('README', 'MPL2', 'BSD', 'MINPACK', 'APACHE'):
        files['licenses/Eigen-' + name + '.txt'] = pbd / 'extern/eigen' / ('COPYING.' + name)
    out = output / 'qx_xpbd.zip'
    # Keep the previous good ZIP intact if the isolated export or its readback fails.
    with tempfile.TemporaryDirectory(dir=output, prefix='asset_build_') as dirname:
        scratch = Path(dirname)
        bootstrap = scratch / out.name
        write_zip(bootstrap, files)
        subprocess.run([sys.executable, '-B', HERE / 'verify.py', blender, scratch, '--mode', 'assets'],
                       check=True, cwd=scratch)
        files['assets.blend'] = scratch / 'assets.blend'
        write_zip(bootstrap, files)
        bootstrap.replace(out)
    print(hashlib.sha256(out.read_bytes()).hexdigest(), out)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pbd', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--blender', type=Path, required=True, help='Matching QCycles executable')
    args = parser.parse_args()
    build(args.pbd, args.out, args.blender)
