# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-owned registration for QCycles geometry and compositor extensions. Never import package code here."""

import _bpy
import json
import os
from pathlib import Path
import platform
import re
import sys

PROTOCOL = 1
FEATURES = frozenset({"color_device_v1", "translate_v1", "label_translations_v1",
                      "worker_children_v1", "worker_memory_v1", "optional_timeout_v1"})
_COMPUTE = {"cpu": 0, "gpu": 1, "prefer_gpu": 2}
_modules = {}
_TEMPLATES = {
    # Wire template index, native tree, permanent node type.
    "point": (0, "GeometryNodeTree", "GeometryNodeQXExternal"),
    "point_text": (1, "GeometryNodeTree", "GeometryNodeQXExternal"),
    "layers": (7, "CompositorNodeTree", "CompositorNodeQXExternal"),
    "color": (2, "CompositorNodeTree", "CompositorNodeQXExternal"),
    "mesh_point_text": (3, "GeometryNodeTree", "GeometryNodeQXExternal"),
    "mesh_face_text": (4, "GeometryNodeTree", "GeometryNodeQXExternal"),
    "mesh_corner_text": (5, "GeometryNodeTree", "GeometryNodeQXExternal"),
    "mesh_detail_text": (6, "GeometryNodeTree", "GeometryNodeQXExternal"),
}


TEMPLATES = frozenset(_TEMPLATES)


def _label(value):
    return (isinstance(value, str) and value.isprintable() and value == value.strip()
            and value not in {".", ".."} and not set(value).intersection("/\\")
            and 0 < len(value.encode()) < 64)


def _package_name(root, ident):
    import tomllib
    path = root / "blender_manifest.toml"
    if path.is_file() and path.resolve().parent == root and path.stat().st_size <= 65536:
        with path.open("rb") as manifest:
            name = tomllib.load(manifest).get("name")
            if _label(name):
                return name
    return ident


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
        if tree.bl_idname in {"GeometryNodeTree", "CompositorNodeTree"} and any(
                n.bl_idname in {"GeometryNodeQXExternal", "CompositorNodeQXExternal"} for n in tree.nodes):
            tree.update_tag()


def _schedule_update():
    import bpy
    # Registration runs with restricted bpy.data. Never enter a depsgraph from register().
    if not bpy.app.timers.is_registered(_invalidate):
        bpy.app.timers.register(_invalidate)


def _translations(data, key):
    """Only translate this package's existing display strings, never menu paths or host text."""
    catalog = data.pop("translations", {})
    _check(isinstance(catalog, dict), "translations")
    labels = {data["menu_label"]}
    for node in data["nodes"]:
        labels.update(node["submenu"])
        labels.add(node["label"])
    result = {}
    context = "QX." + key
    for language, entries in catalog.items():
        _check(re.fullmatch(r"[a-z]{2,3}(_[A-Za-z0-9]{2,8}){0,2}", language), "translation locale")
        _check(isinstance(entries, dict) and entries.keys() <= labels and all(map(_label, entries.values())),
               "unknown or invalid translated label")
        messages = {(context, label): value for label, value in entries.items()}
        # A user rename must not match another effect's translated title.
        for node in data["nodes"]:
            if node["label"] in entries:
                messages[context + "." + node["id"], node["label"]] = entries[node["label"]]
        result[language] = messages
    return result


def register_node_module(owner, filename):
    """Read nodes.json next to the extension's __init__.py. No executable paths from a .blend."""
    root = Path(filename).resolve(strict=True).parent
    descriptor = (root / "nodes.json").resolve(strict=True)
    _check(descriptor.parent == root and descriptor.stat().st_size <= 32768, "invalid manifest")
    data = json.loads(descriptor.read_text("utf8"), object_pairs_hook=_unique)
    optional = {"menu_label", "translations", "max_children", "worker_memory_mb", "timeout_ms"}
    _check(set(data) - optional == {"id", "version", "protocol", "platform", "worker",
                                    "dependencies", "nodes", "budget_mb"}, "descriptor fields")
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
    memory = data.setdefault("worker_memory_mb", 512)
    _check(type(memory) is int and 1 <= memory <= 0x7fffffff, "invalid worker_memory_mb")
    children = data.get("max_children", 0)
    _check(type(children) is int and 0 <= children <= 8, "invalid max_children")
    timeout = data.setdefault("timeout_ms", 0)
    _check(type(timeout) is int and 0 <= timeout <= 0x7fffffff, "invalid timeout_ms")
    _check(type(data["budget_mb"]) is int, "limits")
    _check(isinstance(data["nodes"], list) and 1 <= len(data["nodes"]) <= 64, "nodes")
    data.setdefault("menu_label", _package_name(root, ident))
    _check(_label(data["menu_label"]), "package menu label")
    effects = {}
    for node in data["nodes"]:
        _check(set(node) - {"submenu", "compute", "gpu_compositor", "gizmo"} == {"id", "label", "template"} and _identifier(node["id"]), "node identity")
        _check(node["id"] not in effects and node["template"] in _TEMPLATES, "node template")
        _check(_label(node["label"]), "node label")
        path = node.setdefault("submenu", [])
        _check(isinstance(path, list) and len(path) <= 4 and all(map(_label, path)), "relative submenu")
        kind, node["tree"], _ = _TEMPLATES[node["template"]]
        if kind in {2, 7}:
            _check(isinstance(node.get("compute"), str) and node["compute"] in _COMPUTE,
                   "compositor requires compute cpu, gpu or prefer_gpu")
            _check(node.get("gpu_compositor") in ("stage", "reject"), "compositor requires gpu_compositor stage or reject")
            allowed_gizmos = ("none", "translate") if kind == 2 else ("none",)
            _check(node.get("gizmo", "none") in allowed_gizmos, "unsupported gizmo")
        else:
            _check(not {"compute", "gpu_compositor", "gizmo"}.intersection(node), "compositor-only declaration")
        effects[node["id"]] = (kind, _COMPUTE.get(node.get("compute"), 0),
                              node.get("gpu_compositor") == "stage", node.get("gizmo") == "translate")
    key = ident + "@" + data["version"]
    messages = _translations(data, key)
    import bpy
    registered = False
    _check(_bpy._qx_install(key, str(exe), str(dep), [(k, *v) for k, v in effects.items()],
                            data["timeout_ms"], data["budget_mb"], children, memory), "registration or limits")
    try:
        if messages:
            bpy.app.translations.register("QX." + key, messages)
            registered = True
        data["key"] = key
        _modules[owner] = data
        _schedule_update()
    except BaseException:
        _modules.pop(owner, None)
        _bpy._qx_remove(key)
        if registered:
            bpy.app.translations.unregister("QX." + key)
        raise
    return key


def unregister_node_module(owner):
    data = _modules.pop(owner, None)
    if data:
        import bpy
        _bpy._qx_remove(data["key"])
        bpy.app.translations.unregister("QX." + data["key"])
        _schedule_update()


def packages():
    from copy import deepcopy
    return tuple(deepcopy(v) for v in _modules.values())


def _menus(tree_type):
    """Only host-owned package roots. Each subtree is filtered for the active editor."""
    for data in packages():
        nodes = [node for node in data["nodes"] if node["tree"] == tree_type]
        if nodes:
            yield data["key"], data["menu_label"], nodes


def status(key):
    return _bpy._qx_status(key)


def cancel(key):
    _bpy._qx_cancel(key)


def new(tree, key, effect):
    spec = next((n for d in _modules.values() if d["key"] == key
                 for n in d["nodes"] if n["id"] == effect), None)
    _check(spec, "unregistered node")
    _check(tree.bl_idname == spec["tree"], "wrong editor for this template")
    node = tree.nodes.new(_TEMPLATES[spec["template"]][2])
    try:
        node["qx_package"] = key
        node["qx_effect"] = effect
        kind = _TEMPLATES[spec["template"]][0]
        if kind == 7:
            node.qx_layers = True
        elif kind >= 3:
            node.qx_mesh_domain = kind - 2
        if spec.get("gizmo") == "translate":
            node.qx_translate = True
        # Match native nodes. The data name is assigned once, the displayed
        # label follows the interface language without renaming animation paths.
        from bpy.app.translations import pgettext_data
        node.name = pgettext_data(spec["label"], "QX." + key + "." + effect)
        node.label = spec["label"]
        node.width = 340 if spec["template"].endswith("_text") else 200
        tree.update_tag()
        return node
    except BaseException:
        tree.nodes.remove(node)
        raise
