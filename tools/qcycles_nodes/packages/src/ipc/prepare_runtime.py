# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit opt-in dependency installation. Does not edit the environment or Blender preferences."""
import sys
import subprocess
from pathlib import Path

if sys.platform != 'win32' or sys.version_info[:2] != (3, 10) or sys.maxsize < 2**32:
    raise SystemExit("Run using Windows x64 CPython 3.10")
if len(sys.argv) != 2 or not Path(sys.argv[1]).is_absolute():
    raise SystemExit("Pass the absolute path of your QCYCLES_NODE_DEPS directory")
root = Path(sys.argv[1]) / 'pyuipc' / '1.0.1'
root.mkdir(parents=True, exist_ok=False)
subprocess.run([sys.executable, '-m', 'pip', 'install', '--only-binary=:all:',
                '--index-url', 'https://pypi.org/simple', '--no-compile', '--target', root / 'site',
                '--report', root / 'installed.json', 'pyuipc==1.0.1'], check=True)
subprocess.run([sys.executable, '-I', '-S', '-B', '-c',
                'import sys,runpy; sys.path.insert(0,sys.argv[1]); sys.argv=["uipc","doctor","--probe-cuda"]; '
                'runpy.run_module("uipc",run_name="__main__")', str(root / 'site')], check=True)
(root / 'home.txt').write_text(sys.base_prefix + '\n', encoding='utf8')
print('Ready', root)
