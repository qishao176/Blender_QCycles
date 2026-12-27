# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-owned registration for QCycles Point extensions. Never import package code here."""

import _bpy
import json
import os
from pathlib import Path
import platform
import re
import sys

PROTOCOL = 1
_modules = {}


def _check(ok, detail):
    if not ok:
        raise ValueError("QCycles: " + detail)


def _identifier(value):
    return isinstance(value, str) and re.fullmatch("[a-z][a-z0-9_]{0,39}", value)


def _version(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}", value)


def _unique(pairs):
    result = dict(pairs)
    _check(len(result) == len(pairs), "duplicate descriptor key")
    return result


def _invalidate():
    import bpy
    for tree in bpy.data.node_groups:
        if tree.bl_idname == "GeometryNodeTree" and any(
                n.bl_idname == "GeometryNodeQXExternal" for n in tree.nodes):
            tree.update_tag()


def _schedule_update():
    import bpy
    # Registration runs with restricted bpy.data. Never enter a depsgraph from register().
    if not bpy.app.timers.is_registered(_invalidate):
        bpy.app.timers.register(_invalidate)


def register_node_module(owner, filename):
    """Read nodes.json next to the extension's __init__.py. No executable paths from a .blend."""
    root = Path(filename).resolve(strict=True).parent
    descriptor = (root / "nodes.json").resolve(strict=True)
    _check(descriptor.parent == root and descriptor.stat().st_size <= 32768, "invalid manifest")
    data = json.loads(descriptor.read_text("utf8"), object_pairs_hook=_unique)
    _check(set(data) == {"id", "version", "protocol", "platform", "worker",
                         "dependencies", "nodes", "timeout_ms", "budget_mb"}, "descriptor fields")
    _check(type(data["protocol"]) is int and data["protocol"] == PROTOCOL, "UNSUPPORTED_PROTOCOL")
    _check(sys.platform == "win32" and platform.machine().lower() in ("amd64", "x86_64")
           and data["platform"] == "windows-x64", "UNSUPPORTED_PLATFORM")
    ident = data["id"]
    _check(_identifier(ident) and ident == owner.split(".")[-1] and _version(data["version"]), "identity")
    _check(owner not in _modules and all(item["id"] != ident for item in _modules.values()), "duplicate package")
    _check(re.fullmatch(r"[a-zA-Z0-9_-]{1,60}\.exe", data["worker"]), "unsafe worker path")
    exe = (root / data["worker"]).resolve(strict=True)
    _check(exe.parent == root and exe.is_file(), "worker outside package")
    _check(isinstance(data["dependencies"], dict) and len(data["dependencies"]) <= 16, "dependencies")
    dep = ""
    if data["dependencies"]:
        dep = os.environ.get("QCYCLES_NODE_DEPS", "")
        _check(dep and Path(dep).is_absolute(), "set QCYCLES_NODE_DEPS")
        dep = Path(dep).resolve(strict=True)
        for name, version in data["dependencies"].items():
            _check(_identifier(name) and _version(version), "invalid dependency")
            entry = (dep / name / version).resolve(strict=True)
            _check(entry.is_relative_to(dep) and entry.is_dir(), "missing dependency " + name)
    _check(type(data["timeout_ms"]) is int and type(data["budget_mb"]) is int, "limits")
    _check(isinstance(data["nodes"], list) and 1 <= len(data["nodes"]) <= 64, "nodes")
    effects = {}
    for node in data["nodes"]:
        _check(set(node) == {"id", "label", "template"} and _identifier(node["id"]), "node identity")
        _check(node["id"] not in effects and node["template"] in {"point", "point_text"}, "node template")
        _check(isinstance(node["label"], str) and node["label"].isprintable()
               and 0 < len(node["label"].encode()) < 64, "label")
        effects[node["id"]] = int(node["template"] == "point_text")
    key = ident + "@" + data["version"]
    _check(_bpy._qx_install(key, str(exe), str(dep), list(effects.items()),
                            data["timeout_ms"], data["budget_mb"]), "registration or limits")
    try:
        data["key"] = key
        _modules[owner] = data
        _schedule_update()
    except BaseException:
        _modules.pop(owner, None)
        _bpy._qx_remove(key)
        raise
    return key


def unregister_node_module(owner):
    data = _modules.pop(owner, None)
    if data:
        _bpy._qx_remove(data["key"])
        _schedule_update()


def packages():
    from copy import deepcopy
    return tuple(deepcopy(v) for v in _modules.values())


def status(key):
    return _bpy._qx_status(key)


def cancel(key):
    _bpy._qx_cancel(key)


def new(tree, key, effect):
    _check(tree.bl_idname == "GeometryNodeTree", "expected Geometry Nodes")
    spec = next((n for d in _modules.values() if d["key"] == key
                 for n in d["nodes"] if n["id"] == effect), None)
    _check(spec, "unregistered node")
    node = tree.nodes.new("GeometryNodeQXExternal")
    try:
        node["qx_package"] = key
        node["qx_effect"] = effect
        node.label = spec["label"]
        node.width = 200
        tree.update_tag()
        return node
    except BaseException:
        tree.nodes.remove(node)
        raise
