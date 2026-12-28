# SPDX-License-Identifier: GPL-2.0-or-later
"""Run the controls example with a private Blender profile."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument('--test', action='store_true')
parser.add_argument('--blender', type=Path, default=root / 'Blender/blender.exe')
parser.add_argument('--zip', type=Path, default=root / 'qx_controls.zip')
args = parser.parse_args()
work = root.parents[1] / 'work/dynamic' if root.parent.name == 'outputs' else Path(tempfile.gettempdir())
work.mkdir(parents=True, exist_ok=True)
wd = Path(tempfile.mkdtemp(prefix='qx_gizmos_', dir=work))
env = dict(os.environ, BLENDER_USER_RESOURCES=str(wd), TMP=str(wd), TEMP=str(wd), TMPDIR=str(wd),
           PYTHONDONTWRITEBYTECODE='1', OPENBLAS_NUM_THREADS='1')
for part in ('CONFIG', 'EXTENSIONS', 'SCRIPTS', 'DATAFILES'):
    env['BLENDER_USER_' + part] = str(wd / part.lower())
for variable in ('QCYCLES_NODE_DEPS', 'BLENDER_USER_EXTENSIONS_REPOS'):
    env.pop(variable, None)
print(wd, flush=True)
cmd = [args.blender.resolve(), '--factory-startup', '--disable-autoexec', '--offline-mode',
       '-t', '4', '--python-exit-code', '2']
if args.test:
    cmd.append('--enable-event-simulate')
cmd.extend(['-P', root / 'example.py', '--', args.zip.resolve(), '--test' if args.test else '--demo'])
if not args.test:
    sys.exit(subprocess.run(cmd, cwd=wd, env=env).returncode)
with (wd / 'result.log').open('wb') as stream:
    result = subprocess.run(cmd, cwd=wd, env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=75)
log = (wd / 'result.log').read_text('utf8', 'replace')
print(log[-3000:])
sys.exit(result.returncode or int('PASS dynamic' not in log or 'Traceback' in log or 'ERROR' in log))
