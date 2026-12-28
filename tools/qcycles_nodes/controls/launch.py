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
mode = parser.add_mutually_exclusive_group()
mode.add_argument('--test', action='store_true')
mode.add_argument('--test-undo', action='store_true')
mode.add_argument('--test-ipr', action='store_true', help="OptiX/DLSS heavy viewport test")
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
flag = '--test-undo' if args.test_undo else '--test' if args.test else '--demo'
if args.test_ipr:
    flag = '--test-ipr'
    env.update(CYCLES_DLSS_TEST_VIEWPORT_RGBA=str(wd / 'ipr.rgba'), CYCLES_DLSS_TEST_VIEWPORT_SAMPLE='64')
    cmd.extend(['--debug-cycles', '--log', 'cycles', '--log-level', 'debug',
                '--window-geometry', '80', '80', '1500', '950'])
if flag != '--demo':
    cmd.append('--enable-event-simulate')
cmd.extend(['-P', root / 'example.py', '--', args.zip.resolve(), flag])
if flag == '--demo':
    sys.exit(subprocess.run(cmd, cwd=wd, env=env).returncode)
with (wd / 'result.log').open('wb') as stream:
    result = subprocess.run(cmd, cwd=wd, env=env, stdout=stream, stderr=subprocess.STDOUT,
                            timeout=600 if args.test_ipr else 125)
log = (wd / 'result.log').read_text('utf8', 'replace')
if not args.test_ipr:
    print(log[-3000:])
marker = 'PASS undo stress' if args.test_undo else 'PASS dynamic'
if args.test_ipr:
    import re
    rr = re.findall(r'DLSS RR (progressive|realtime) .*? result (\d+)', log)
    print('DLSS RR calls', len(rr))
    if {kind for kind, code in rr} != {'progressive', 'realtime'} or any(code != '1' for kind, code in rr):
        sys.exit('Missing or failed native DLSS Ray Reconstruction')
    marker = 'PASS IPR'
    print('\n'.join(line for line in log.splitlines() if line.startswith('QX ')))
sys.exit(result.returncode or int(marker not in log or 'Traceback' in log or 'ERROR' in log
                                 or 'Blender quit' not in log))
