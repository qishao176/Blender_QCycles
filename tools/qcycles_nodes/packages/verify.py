# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline registration and node-construction smoke test for trusted release ZIPs."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

root = Path(__file__).resolve().parent
if '--' not in sys.argv:
    blender = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="qx_packages_") as tmp:
        wd = Path(tmp)
        env = dict(os.environ, BLENDER_USER_RESOURCES=tmp, TMP=tmp, TEMP=tmp, TMPDIR=tmp,
                   PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="1")
        for name in ("CONFIG", "EXTENSIONS", "SCRIPTS", "DATAFILES"):
            env["BLENDER_USER_" + name] = str(wd / name.lower())
        for name in ("QCYCLES_NODE_DEPS", "BLENDER_USER_EXTENSIONS_REPOS"):
            env.pop(name, None)
        subprocess.run([blender, "-b", "--factory-startup", "--offline-mode", "--disable-autoexec",
                        "-t", "4", "--python-exit-code", "2", "-P", Path(__file__).resolve(),
                        "--", "check"], cwd=wd, env=env, check=True, timeout=240)
    sys.exit(0)

import bpy
api = bpy.qcycles_nodes
prefs = bpy.context.preferences
repo = next(r for r in prefs.extensions.repos if r.module == 'user_default')
assert '--factory-startup' in sys.argv and not bpy.data.filepath
assert Path(repo.directory).resolve().is_relative_to(Path.cwd())
prefs.extensions.use_node_extensions = True
count = 0
total = 0
for file in sorted((root / 'win64').glob("qx_*.zip")):
    with zipfile.ZipFile(file) as z:
        assert z.testzip() is None
        spec = json.loads(z.read("nodes.json"))
    key = spec["id"] + "@" + spec["version"]
    assert bpy.ops.extensions.package_install_files(filepath=str(file), repo=repo.module,
                                                  enable_on_install=True) == {'FINISHED'}
    pkg = next(p for p in api._modules.values() if p['key'] == key)
    assert len(pkg['nodes']) == len(spec['nodes'])
    trees = {}
    for n in pkg['nodes']:
        kind = n['tree']
        if kind not in trees:
            trees[kind] = bpy.data.node_groups.new("Smoke", kind)
        tree = trees[kind]
        node = api.new(tree, key, n['id'])
        assert node['qx_effect'] == n['id']
        tree.nodes.remove(node)
        total += 1
    for tree in trees.values():
        bpy.data.node_groups.remove(tree)
    count += 1
    print("PASS", file.name, key, len(pkg["nodes"]), hashlib.sha256(file.read_bytes()).hexdigest(), flush=True)
assert count and total
print("PASS registration", count, "packages", total, "nodes", flush=True)
