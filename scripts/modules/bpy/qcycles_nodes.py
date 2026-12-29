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
                      "worker_children_v1", "worker_memory_v1", "optional_timeout_v1", "native_references_v1",
                      "socket_schema_v1", "resource_policy_v1", "private_bundle_v1", "mesh_preview_v1",
                      "node_trust_v1", "worker_warning_v1", "node_description_v1", "curve_2d_v1",
                      "curve_shape_keys_v1", "socket_ui_v1", "preview_mesh_inputs_v1", "initially_hidden_inputs_v1",
                      "surface_preview_v1", "simulation_zone_v1", "dynamic_gizmo_v1", "gizmo_interaction_v1",
                      "menu_group_v1", "curve_defaults_v1", "curve_splines_v1", "variable_mesh_v1", "image_domain_v1", "typed_inputs_v1",
                      "curve_controls_v1", "sparse_grid_values_v1", "create_grid_v1", "refresh_panel_v1",
                      "variable_curves_v1", "variable_instances_v1", "sequence_samples_v1"})
_COMPUTE = {"cpu": 0, "gpu": 1, "prefer_gpu": 2}
_modules = {}
_menu_groups = {}
_curve_factories = {}
_TEMPLATES = {
    # Wire template index, native tree, permanent node type.
    "mesh_point": (0, "GeometryNodeTree", "GeometryNodeQXExternal"),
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


def _package_info(root, ident):
    import tomllib
    path = root / "blender_manifest.toml"
    if path.is_file() and path.resolve().parent == root and path.stat().st_size <= 65536:
        with path.open("rb") as manifest:
            info = tomllib.load(manifest)
            name = info.get("name")
            return name if _label(name) else ident, info.get("tagline")
    return ident, None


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
        if tree.bl_idname not in {"GeometryNodeTree", "CompositorNodeTree"}:
            continue
        for node in tree.nodes:
            if node.bl_idname in {"GeometryNodeQXExternal", "CompositorNodeQXExternal"}:
                # One tree-wide refresh picks up registered UI hints and private links,
                # including files opened before their extension was enabled.
                node.socket_value_update(bpy.context)
                tree.update_tag()
                break


def _schedule_update():
    import bpy
    # Registration runs with restricted bpy.data. Never enter a depsgraph from register().
    if not bpy.app.timers.is_registered(_invalidate):
        bpy.app.timers.register(_invalidate)


def _description(text):
    return (isinstance(text, str) and text.isprintable() and text == text.strip()
            and 0 < len(text.encode("utf8")) <= 1024)


def _node_tip(key, effect):
    from bpy.app.translations import pgettext_tip
    for package in _modules.values():
        if package["key"] == key:
            for node in package["nodes"]:
                if node["id"] == effect:
                    if "description" in node:
                        return pgettext_tip(node["description"], "QX.Description." + key + "." + effect)
                    return pgettext_tip(node["label"], "QX." + key)
    return ""


def _translations(data, key, tagline):
    """Only translate this package's existing display strings, never menu paths or host text."""
    catalog = data.pop("translations", {})
    _check(isinstance(catalog, dict), "translations")
    descriptions = {"description:" + n["id"]: n for n in data["nodes"] if "description" in n}
    labels = {data["menu_label"]}
    if isinstance(tagline, str) and tagline:
        labels.add(tagline)
    for node in data["nodes"]:
        labels.update(node["submenu"])
        labels.add(node["label"])
    result = {}
    context = "QX." + key
    for language, entries in catalog.items():
        _check(re.fullmatch(r"[a-z]{2,3}(_[A-Za-z0-9]{2,8}){0,2}", language), "translation locale")
        _check(isinstance(entries, dict), "translation entries")
        messages = {}
        for label, value in entries.items():
            if label in descriptions and label not in labels:
                node = descriptions[label]
                _check(_description(value), "invalid description translation")
                messages["QX.Description." + key + "." + node["id"], node["description"]] = value
            elif label.startswith("diagnostic:") and label not in labels:
                source = label.removeprefix("diagnostic:")
                _check(bool(re.fullmatch(r"[ -~]{1,255}", source)) and source == source.strip()
                       and isinstance(value, str) and value.isprintable() and 0 < len(value.encode()) <= 255,
                       "invalid diagnostic translation")
                messages["QX.Diagnostic." + key, source] = value
            else:
                _check(label in labels and _label(value), "unknown or invalid translated label")
                messages[context, label] = value
        # A user rename must not match another effect's translated title.
        for node in data["nodes"]:
            if node["label"] in entries:
                messages[context + "." + node["id"], node["label"]] = entries[node["label"]]
        result[language] = messages
    return result


# Advertise only native shapes with an implemented snapshot adapter. The compact
# host string is saved on the node so reopening never depends on an installed ZIP.
_TYPED_INPUTS = {name: ("SINGLE",) for name in
                 ("NodeSocketInt", "NodeSocketBool", "NodeSocketString", "NodeSocketMenu")}
SOCKET_SCHEMA = {
    "GeometryNodeTree": {**_TYPED_INPUTS, "NodeSocketBundle": ("SINGLE",), "NodeSocketClosure": ("SINGLE",),
                         "NodeSocketGeometry": ("SINGLE", "MESH", "POINTS", "CURVES", "INSTANCES", "VOLUME"),
                         "NodeSocketFloat": ("SINGLE", "FIELD", "EDGE_FIELD", "GRID"),
                         "NodeSocketBool": ("EDGE_FIELD", "SINGLE", "GRID"),
                         "NodeSocketInt": ("SINGLE", "GRID"),
                         "NodeSocketVector": ("SINGLE", "FIELD", "GRID")},
    "CompositorNodeTree": _TYPED_INPUTS | {name: ("SINGLE", "DYNAMIC")
                           for name in ("NodeSocketFloat", "NodeSocketVector", "NodeSocketColor")},
}


_SOCKET_UNITS = {
    "NodeSocketInt": {"NONE"},
    "NodeSocketFloat": {"NONE", "FACTOR", "PERCENTAGE", "PIXEL", "ANGLE", "DISTANCE", "TIME",
                        "TIME_ABSOLUTE", "MASS", "FREQUENCY", "WAVELENGTH", "COLOR_TEMPERATURE"},
    "NodeSocketVector": {"NONE", "FACTOR", "PERCENTAGE", "PIXEL", "TRANSLATION", "XYZ",
                         "EULER", "VELOCITY", "ACCELERATION"},
}


def _socket_ui(port, index):
    """Registration-only display hints. Keep the saved structural signature byte-identical."""
    import math
    import struct
    typ = port["type"]
    unit = port.get("subtype", "NONE")
    _check(isinstance(unit, str) and unit in _SOCKET_UNITS.get(typ, ()), "invalid socket subtype")
    if typ == "NodeSocketInt":
        lo = port.get("soft_min", -2**31)
        hi = port.get("soft_max", 2**31 - 1)
        _check(type(lo) is type(hi) is int and -2**31 <= lo < hi < 2**31, "invalid integer bounds")
        return f"u {index} NONE {lo} {hi}"
    bounds = []
    for key, fallback in (("soft_min", 0), ("soft_max", 1 if unit == "FACTOR" else 100)):
        if key not in port and unit not in {"FACTOR", "PERCENTAGE"}:
            bounds.append(None)
            continue
        v = port.get(key, fallback)
        _check(type(v) in {float, int} and abs(v) <= 3.40282346e38 and math.isfinite(v),
               "invalid soft bound")
        bounds.append(struct.unpack("f", struct.pack("f", v))[0])
    lo, hi = bounds
    limit = float.fromhex("0x1.fffffep+127")
    _check((lo if lo is not None else -limit) < (hi if hi is not None else limit),
           "empty soft range")
    return f"u {index} {unit} " + " ".join("-" if v is None else format(v, ".9g") for v in bounds)


def _curve_gizmo(node):
    gizmo = node.get("gizmo")
    return gizmo == {"type": "curve_2d"} or (
        isinstance(gizmo, dict) and gizmo.keys() == {"type", "splines"}
        and gizmo["type"] == "curve_2d" and gizmo["splines"] is True)


def _schema(node, *, registration=False):
    import math
    s = node["schema"]
    _check(isinstance(s, dict) and set(s) == {"version", "tree", "inputs", "outputs"}
           and type(s["version"]) is int and s["version"] == 1, "UNSUPPORTED_SCHEMA")
    tree = s["tree"]
    _check(isinstance(tree, str) and tree in SOCKET_SCHEMA, "UNSUPPORTED_TREE")
    comp = tree == "CompositorNodeTree"
    _check(isinstance(s["outputs"], list), "outputs must be a list")
    variable = any(isinstance(port, dict) and port.get("structure") in {"MESH", "POINTS", "CURVES", "INSTANCES", "GRID", "VOLUME", "CANVAS"}
                   for port in s["outputs"])
    if variable:
        _check(len(s["outputs"]) == 1 and "preview" not in node and node.get("gizmo", "none") == "none",
               "variable outputs require a single geometry or canvas")
    lines = ["1I" if comp and variable else "1C" if comp else "1G"]
    ui = []
    dynamic_images, controls, sampled = set(), set(), set()
    grid_inputs = set()
    inputs, seen, bypass = {}, set(), set()
    for side in ("inputs", "outputs"):
        output = side == "outputs"
        _check(isinstance(s[side], list) and s[side], "schema requires inputs and outputs")
        for port in s[side]:
            required = {"id", "name", "type", "structure"}
            private = (isinstance(port, dict) and port.get("type") == "NodeSocketBundle"
                       and bool({"private_type", "version"} & port.keys()))
            if isinstance(port, dict) and port.get("type") == "NodeSocketMenu":
                required.add("items")
            if private:
                required |= {"private_type", "version"}
            optional = {"from", "mute"} if output else {"default", "soft_min", "soft_max", "subtype", "hide"}
            if output and isinstance(port, dict) and port.get("structure") in {"GRID", "VOLUME"}:
                if port["structure"] == "VOLUME":
                    required.add("grid_type")
                if "from" not in port:
                    required |= {"grid_name", "voxel_size"}
            if not output and comp and variable and isinstance(port, dict) and "sample_from" in port:
                optional = {"sample_from", "offset", "offset_port"}
            if isinstance(port, dict) and port.get("structure") in {"MESH", "POINTS", "CURVES", "INSTANCES"}:
                optional.add("attributes")
            _check(isinstance(port, dict) and required <= port.keys()
                   and port.keys() <= required | optional, "port fields")
            ident, name, typ, shape = (port[k] for k in ("id", "name", "type", "structure"))
            # SocketPlane.id holds 40 bytes including the terminating NUL.
            _check(_identifier(ident) and len(ident) < 40 and ident not in seen and _label(name), "port ID or name")
            _check(type(port.get("hide", False)) is bool, "hide requires a boolean")
            seen.add(ident)
            if not private and typ in {"NodeSocketBundle", "NodeSocketClosure"}:
                _check(not variable and "preview" not in node and "default" not in port
                       and (not output or typ in inputs.values()), "invalid native reference")
            if variable:
                _check(typ != "NodeSocketBundle" and shape not in {"FIELD", "EDGE_FIELD"} and
                       (typ != "NodeSocketGeometry" or shape in {"MESH", "POINTS", "CURVES", "INSTANCES", "VOLUME"}), "variable port")
            else:
                _check(shape not in {"MESH", "POINTS", "CURVES", "INSTANCES"}, "variable output required")
            _check(not output or shape == "GRID" or typ not in _TYPED_INPUTS, "parameter types are input-only")
            if typ == "NodeSocketInt":
                _check(type(port.get("default", 0)) is int and -2**31 <= port.get("default", 0) < 2**31, "integer default")
            _check(isinstance(typ, str) and (shape in SOCKET_SCHEMA[tree].get(typ, ())
                   and (shape != "VOLUME" or output)
                   or (comp and output and shape == "CANVAS" and typ == "NodeSocketColor"))
                   and not (output and shape in {"FIELD", "EDGE_FIELD"})
                   and (shape != "EDGE_FIELD" or node.get("preview") == "surface"), "UNSUPPORTED_SOCKET or structure")
            if typ == "NodeSocketBool":
                _check(type(port.get("default", False)) is bool, "boolean default required")
            if port.keys() & {"soft_min", "soft_max", "subtype"}:
                ui.append(_socket_ui(port, len(inputs)))
            if private:
                _check(_identifier(port["private_type"]) and type(port["version"]) is int
                       and 1 <= port["version"] <= 0xffffffff and "default" not in port,
                       "invalid private type or version")
                typ += "#" + port["private_type"] + "@" + str(port["version"])
            geometry = typ == "NodeSocketGeometry"
            source, mute = port.get("from", "-"), port.get("mute", "-")
            if shape == "GRID":
                _check(variable and not port.keys() & {"default", "soft_min", "soft_max", "subtype", "hide"},
                       "grid requires variable output and no value defaults")
                if not output:
                    grid_inputs.add(ident)
            if output and shape in {"GRID", "VOLUME"} and "from" not in port:
                name_id, size = port["grid_name"], port["voxel_size"]
                _check(_identifier(name_id) and type(size) in (float, int) and 1.5e-5 <= size <= 1e5
                       and "mute" not in port, "invalid new grid")
                if shape == "VOLUME":
                    _check(port["grid_type"] in ("FLOAT", "VECTOR", "BOOL", "INT"), "invalid grid type")
                    shape += ":NodeSocket" + port["grid_type"].title()
                shape += f":{name_id}:{size:.9g}"
            if output:
                needs_source = (geometry and (not variable or shape == "INSTANCES")) or shape == "GRID"
                if needs_source:
                    _check(isinstance(source, str) and inputs.get(source) == typ and
                           (shape != "GRID" or source in grid_inputs), "output requires a matching source")
                else:
                    _check("from" not in port, "unexpected output source")
                if "mute" in port:
                    _check(isinstance(mute, str) and inputs.get(mute) == typ and mute not in sampled and
                           (mute in grid_inputs) == (shape == "GRID"), "invalid mute path")
                    bypass.add(mute)
                    _check(len(bypass) == 1, "UNSUPPORTED multiple mute sources")
            else:
                inputs[ident] = typ
                if "sample_from" in port:
                    base = port["sample_from"]
                    control = port.get("offset_port", "-")
                    offset = port.get("offset", 0)
                    _check(typ == "NodeSocketColor" and shape == "DYNAMIC"
                           and isinstance(base, str) and base in dynamic_images
                           and isinstance(control, str) and (control == "-" or control in controls)
                           and type(offset) in (int, float) and abs(offset) <= 2**31 and math.isfinite(offset),
                           "invalid sequence sample")
                    sampled.add(ident)
                    shape = f"SAMPLE:{base}:{control}:{offset}"
                elif typ == "NodeSocketColor" and shape == "DYNAMIC":
                    dynamic_images.add(ident)
                elif typ in {"NodeSocketFloat", "NodeSocketInt"} and shape == "SINGLE":
                    controls.add(ident)
            if typ == "NodeSocketString":
                value = port.get("default", "")
                _check(isinstance(value, str) and "\x00" not in value and len(value.encode()) < 1024,
                       "invalid text default")
                lines.append(f"i {ident} {typ} SINGLE:{value.encode().hex()} - - 0 0 0 0 {name}")
                continue
            if typ == "NodeSocketMenu":
                items = port["items"]
                _check(isinstance(items, list) and 1 <= len(items) <= 256, "menu size")
                ids, labels = set(), set()
                for item in items:
                    _check(isinstance(item, dict) and set(item) == {"id", "name"} and
                           type(item["id"]) is int and 0 <= item["id"] < 2**31 and item["id"] not in ids
                           and _label(item["name"]) and item["name"] not in labels, "invalid menu item")
                    ids.add(item["id"])
                    labels.add(item["name"])
                value = port.get("default", items[0]["id"])
                _check(type(value) is int and value in ids, "unknown menu default")
                encoded = "".join(f":{item['id']},{item['name'].encode().hex()}" for item in items)
                lines.append(f"i {ident} {typ} SINGLE{encoded} - - {value} 0 0 0 {name}")
                continue
            width = 0 if private else {"NodeSocketFloat": 1, "NodeSocketVector": 3, "NodeSocketColor": 4,
                     "NodeSocketGeometry": 0, "NodeSocketBundle": 0, "NodeSocketClosure": 0,
                     "NodeSocketInt": 1, "NodeSocketBool": 1}[typ]
            _check(not geometry or "default" not in port, "geometry has no default")
            values = port.get("default", 0 if width == 1 else [0] * width)
            if typ == "NodeSocketBool":
                values = int(values)
            if width == 1:
                values = [values]
            _check(isinstance(values, list) and len(values) == width and
                   all(type(v) in {float, int} and abs(v) <= 3.40282346e38 and math.isfinite(v) for v in values),
                   "invalid socket default")
            defaults = " ".join(format(v, ".9g") for v in values + [0] * (4 - width))
            if typ == "NodeSocketInt":
                defaults = f"{values[0]} 0 0 0"
            if "attributes" in port:
                cols = port["attributes"]
                _check(isinstance(cols, list) and len(cols) <= 32, "attribute columns")
                names = set()
                for col in cols:
                    _check(isinstance(col, dict) and set(col) == {"name", "domain", "type"}
                           and _identifier(col["name"]) and len(col["name"]) < 40
                           and col["name"] != "position" and col["name"] not in names
                           and col["domain"] in {"POINTS": ("POINT",), "CURVES": ("POINT", "CURVE", "KNOT"),
                                                "INSTANCES": ("INSTANCE",),
                                                "MESH": ("POINT", "EDGE", "FACE", "CORNER")}[port["structure"]]
                           and (port["structure"] != "CURVES" or
                                ((col["name"] == "nurbs_knots") == (col["domain"] == "KNOT") and
                                 (col["domain"] != "KNOT" or col["type"] == "FLOAT")))
                           and (port["structure"] != "INSTANCES" or col["name"] != "id" or col["type"] == "INT")
                           and col["type"] in ("FLOAT", "VECTOR", "INT", "BOOL"), "attribute column")
                    names.add(col["name"])
                    shape += ":" + col["name"] + "," + col["domain"] + "," + col["type"]
            lines.append(f"{side[0]} {ident} {typ} {shape} {source} {mute} {defaults} {name}")
    if any(p["structure"] == "FIELD" for p in s["inputs"]):
        _check("NodeSocketGeometry" in inputs.values(), "FIELD requires a mesh input")
    if _curve_gizmo(node):
        _check(comp, "UNSUPPORTED_GIZMO")
        # Only the installed worker declares its input layout. Never trust the saved tree.
        lines[0] = "1M" if registration and node["gizmo"].get("splines") else "1B"
    elif node.get("gizmo", "none") != "none":
        gizmo = node["gizmo"]
        _check(comp and isinstance(gizmo, dict) and gizmo.keys() == {"type", "image", "x", "y"}
               and gizmo["type"] == "translate", "UNSUPPORTED_GIZMO")
        image, x, y = (gizmo[k] for k in ("image", "x", "y"))
        fixed = {p["id"] for p in s["inputs"] if p["type"] == "NodeSocketFloat" and p["structure"] == "SINGLE"}
        _check(all(map(_identifier, (image, x, y))) and inputs.get(image) == "NodeSocketColor"
               and x != y and {x, y} <= fixed, "invalid translate binding")
        _check(all(p.get("subtype", "NONE") in {"NONE", "PIXEL"} for p in s["inputs"]
                   if p["id"] in {x, y}), "translate requires pixel units")
        lines[0] += f" {image} {x} {y}"
    if "simulation" in node:
        mode = node["simulation"]
        _check(not comp and "preview" not in node and mode in ("full", "step")
               and all("private_type" not in p for side in ("inputs", "outputs") for p in s[side]),
               "UNSUPPORTED_SIMULATION")
        if mode == "step":
            _check(any(p["id"] == "delta_time" and p["type"] == "NodeSocketFloat"
                       and p["structure"] == "SINGLE" for p in s["inputs"]), "missing delta_time")
        lines[0] = "1F" if mode == "full" else "1D"
    if "preview" in node:
        mode = node["preview"]
        meshes = [k for k, v in inputs.items() if v == "NodeSocketGeometry"]
        _check(not comp and mode in ("mesh", "triangles", "surface") and meshes
               and (mode != "mesh" or len(meshes) == 1)
               and s["outputs"][0].get("from") == meshes[0]
               and s["outputs"][0].get("mute", meshes[0]) == meshes[0]
               and not any(t.startswith("NodeSocketBundle") for t in inputs.values())
               and len(s["outputs"]) == 1 and s["outputs"][0]["type"] == "NodeSocketGeometry",
               "UNSUPPORTED_PREVIEW")
        lines[0] = {"triangles": "1T", "mesh": "1P", "surface": "1S"}[mode]
    if registration:
        lines.extend(ui)
    return tree, "\n".join(lines) + "\n"


def _policy(name, default, minimum=1):
    value = int(os.environ.get("QCYCLES_NODE_" + name, default))
    _check(minimum <= value <= 0x7fffffff, "invalid host policy " + name)
    return value


def is_trusted():
    """User preference for node packages, independent of file script permissions."""
    import bpy
    return bpy.context.preferences.extensions.use_node_extensions


def _package_descriptor(directory):
    """Identify the SDK descriptor without importing the package."""
    path = Path(directory) / "nodes.json"
    try:
        if not path.is_file():
            return None
        size = path.stat().st_size
        if path.is_symlink() or size > _policy("MANIFEST_KIB", 1024) * 1024:
            return {}  # Do not import a package with an unreadable descriptor.
        with path.open("rb") as stream:
            data = json.loads(stream.read(size + 1))
        return data if isinstance(data, dict) and {"worker", "protocol", "nodes"} <= data.keys() else None
    except (OSError, ValueError, RecursionError):
        return {}


def _panel_labels(directory, info):
    # Cache only plain labels. A suspended package cannot register translations.
    data = _package_descriptor(directory)
    if data is None:
        return None
    labels = {}
    menu = data.get("menu_label", info["name"])
    catalog = data.get("translations")
    if _label(menu) and isinstance(catalog, dict):
        for language, entries in catalog.items():
            if isinstance(entries, dict):
                labels[language] = {key: entries[key] for key in (menu, info["description"])
                                    if _label(entries.get(key))}
    return menu if _label(menu) else info["name"], labels


def _sync_trust():
    # Loading preferences replaces UserDef without running individual RNA updates.
    _bpy._qx_sync_trust()
    if not is_trusted():
        _suspend()


def _suspend():
    import addon_utils
    _stop_previews()
    for owner in tuple(_modules):
        if addon_utils.check(owner)[1]:
            addon_utils.disable(owner, default_set=False, refresh_handled=True)
        else:
            unregister_node_module(owner)


def _installed():
    """Use the same non-executable manifest cache as Preferences > Add-ons."""
    import addon_utils
    import bpy
    language = bpy.app.translations.locale if bpy.context.preferences.view.use_translate_interface else None
    for mod in addon_utils.modules(refresh=False):
        name = mod.__name__
        if not addon_utils.check_extension(name):
            continue
        if not hasattr(mod, "_qx_nodes"):
            mod._qx_nodes = _panel_labels(Path(mod.__file__).parent, addon_utils.module_bl_info(mod))
        if mod._qx_nodes is None and name not in _modules:
            continue
        info = addon_utils.module_bl_info(mod).copy()
        if mod._qx_nodes:
            title, labels = mod._qx_nodes
            entries = labels.get(language, {})
            info["name"] = entries.get(title, info["name"])
            info["description"] = entries.get(info["description"], info["description"])
        yield name, info, _modules.get(name)


def register_node_module(owner, filename, *, menu_groups=None, curve_factories=None):
    """Read nodes.json next to the extension's __init__.py. No executable paths from a .blend."""
    _check(is_trusted(), "NODE_EXTENSIONS_DISABLED")
    root = Path(filename).resolve(strict=True).parent
    descriptor = (root / "nodes.json").resolve(strict=True)
    _check(descriptor.parent == root and descriptor.stat().st_size <= _policy("MANIFEST_KIB", 1024) * 1024, "invalid manifest")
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
    _check(isinstance(data["dependencies"], dict) and all(map(_identifier, data["dependencies"])), "dependencies")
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
    _check(type(children) is int and 0 <= children < 0x7fffffff
           and children <= _policy("MAX_CHILDREN", 0x7ffffffe, 0), "invalid max_children")
    timeout = data.setdefault("timeout_ms", 0)
    _check(type(timeout) is int and 0 <= timeout <= 0x7fffffff, "invalid timeout_ms")
    _check(type(data["budget_mb"]) is int and 1 <= data["budget_mb"] <= 0x7fffffff, "limits")
    _check(isinstance(data["nodes"], list) and data["nodes"], "nodes")
    name, tagline = _package_info(root, ident)
    data.setdefault("menu_label", name)
    _check(_label(data["menu_label"]), "package menu label")
    effects = {}
    for node in data["nodes"]:
        layout = "schema" if "schema" in node else "template"
        _check(set(node) - {"description", "submenu", "compute", "gpu_compositor", "gizmo",
                            "preview", "simulation", "dynamic_gizmos"} == {"id", "label", layout}
               and _identifier(node["id"]) and node["id"] not in effects, "node identity")
        _check(_label(node["label"]), "node label")
        if "description" in node:
            _check(_description(node["description"]), "node description")
        path = node.setdefault("submenu", [])
        _check(isinstance(path, list) and len(path) <= 4 and all(map(_label, path)), "relative submenu")
        code = ""
        if layout == "schema":
            node["tree"], code = _schema(node, registration=True)
            kind = 9 if node["tree"] == "CompositorNodeTree" else 8
        else:
            _check("simulation" not in node and "preview" not in node and node["template"] in _TEMPLATES, "node template")
            kind, node["tree"], _ = _TEMPLATES[node["template"]]
        if "dynamic_gizmos" in node:
            from . import qx_gizmos
            qx_gizmos.validate(node)
        if kind in {2, 7, 9}:
            _check(isinstance(node.get("compute"), str) and node["compute"] in _COMPUTE,
                   "compositor requires compute cpu, gpu or prefer_gpu")
            _check(node.get("gpu_compositor") in ("stage", "reject"), "compositor requires gpu_compositor stage or reject")
            if kind == 9 and code.startswith("1I\n"):
                _check(node["compute"] == "cpu", "canvas uses CPU wire operations, GPU compositor staging is allowed")
            allowed_gizmos = ("none", "translate") if kind == 2 else ("none",)
            _check(kind == 9 or node.get("gizmo", "none") in allowed_gizmos, "unsupported gizmo")
        else:
            _check(not {"compute", "gpu_compositor", "gizmo"}.intersection(node), "compositor-only declaration")
        effects[node["id"]] = (kind, _COMPUTE.get(node.get("compute"), 0),
                              node.get("gpu_compositor") == "stage", node.get("gizmo") == "translate", code,
                               node.get("description", ""))
    if menu_groups is not None:
        _check(isinstance(menu_groups, dict) and set(menu_groups) <= effects.keys()
               and all(callable(factory) for factory in menu_groups.values()), "menu group factories")
    if curve_factories is not None:
        allowed = {n["id"] for n in data["nodes"] if _curve_gizmo(n)}
        _check(isinstance(curve_factories, dict) and set(curve_factories) <= allowed
               and all(callable(fn) for fn in curve_factories.values()), "curve factories")
    key = ident + "@" + data["version"]
    messages = _translations(data, key, tagline)
    import bpy
    registered = False
    _check(_bpy._qx_install(key, str(exe), str(dep), [(k, *v) for k, v in effects.items()],
                            data["timeout_ms"], data["budget_mb"], children, memory), "registration or limits")
    try:
        if messages:
            bpy.app.translations.register("QX." + key, messages)
            registered = True
        data["key"] = key
        if any("dynamic_gizmos" in n for n in data["nodes"]):
            qx_gizmos.ensure_registered()
        _modules[owner] = data
        if curve_factories:
            _curve_factories[key] = dict(curve_factories)
        if menu_groups:
            _menu_groups[key] = dict(menu_groups)
        _schedule_update()
    except BaseException:
        _modules.pop(owner, None)
        _curve_factories.pop(key, None)
        _menu_groups.pop(key, None)
        _bpy._qx_remove(key)
        if registered:
            bpy.app.translations.unregister("QX." + key)
        raise
    return key


def unregister_node_module(owner):
    data = _modules.pop(owner, None)
    if data:
        import bpy
        if any("dynamic_gizmos" in n for n in data["nodes"]):
            from . import qx_gizmos
            qx_gizmos.discard(data["key"])
        _curve_factories.pop(data["key"], None)
        _menu_groups.pop(data["key"], None)
        stop_preview(data["key"])
        _bpy._qx_remove(data["key"])
        bpy.app.translations.unregister("QX." + data["key"])
        _schedule_update()


def gizmo_events(owner):
    """Drain this enabled extension's recent UI events on the main thread."""
    if not is_trusted() or owner not in _modules:
        return ()
    from . import qx_gizmos
    return qx_gizmos.drain(_modules[owner]["key"])


def gizmo_selection(owner, modifier, node, control, *, ids=None):
    """Query or replace a control's transient set of stable IDs in the active 3D view."""
    _check(is_trusted() and owner in _modules, "gizmo package unavailable")
    from . import qx_gizmos
    return qx_gizmos.selection(_modules[owner]["key"], modifier, node, control, ids)


def packages():
    from copy import deepcopy
    return tuple(deepcopy(v) for v in _modules.values())


def _menus(tree_type):
    """Only host-owned package roots. Each subtree is filtered for the active editor."""
    for data in packages():
        nodes = [node for node in data["nodes"] if node["tree"] == tree_type]
        if nodes:
            yield data["key"], data["menu_label"], nodes


def _new_from_menu(tree, key, effect, scene):
    """Only the Add operator may ask an enabled extension to build a user-facing group."""
    factory = _menu_groups.get(key, {}).get(effect)
    if factory is None:
        return new(tree, key, effect, scene=scene)
    _check(is_trusted() and tree.is_editable and any(
        n["id"] == effect and n["tree"] == tree.bl_idname
        for p in _modules.values() if p["key"] == key for n in p["nodes"]), "invalid group target")
    group = factory(tree, scene)
    _check(group and group.id_data == tree and group.type == 'GROUP' and group.node_tree,
           "invalid menu group")
    return group


def status(key):
    return _bpy._qx_status(key)


def cancel(key):
    _bpy._qx_cancel(key)


# Preview clocks are transient UI state. A pulse authorizes at most one new
# Worker update, even if Blender evaluates the same object more than once.
_previews = {}


def preview_active(key):
    return key in _previews


def preview_matches(obj, modifier, node):
    item = _previews.get(node.get("qx_package"))
    return bool(item and item[0] == obj and item[2] == modifier and item[3] == node)


def stop_preview(key):
    """Discard this package's interactive state and release its supervised job."""
    _end_preview(key, False)


def _end_preview(key, in_timer):
    import bpy
    item = _previews.pop(key, None)
    if not item:
        return
    obj, pulse = item[:2]
    _bpy._qx_cancel(key)
    if not in_timer and bpy.app.timers.is_registered(pulse):
        bpy.app.timers.unregister(pulse)
    if not _previews:
        for handlers in _preview_handlers():
            if _stop_previews in handlers:
                handlers.remove(_stop_previews)
    try:
        obj.update_tag()
    except (ReferenceError, RuntimeError):
        pass


def _preview_handlers():
    import bpy
    h = bpy.app.handlers
    return h.load_pre, h.undo_pre, h.redo_pre


def _stop_previews(*args):
    for key in tuple(_previews):
        stop_preview(key)


def start_preview(obj, modifier, node, *, hz=30):
    """Explicit preview of one top-level modifier node. Never advances scene time."""
    import bpy
    import math
    _check(is_trusted(), "NODE_EXTENSIONS_DISABLED")
    _check(type(hz) in (int, float) and math.isfinite(hz) and hz > 0, "preview frequency")
    key = node.get("qx_package")
    _check(not bpy.app.is_job_running("RENDER") and not preview_active(key)
           and modifier.id_data == obj and modifier.type == 'NODES' and modifier.show_viewport
           and modifier.node_group == node.id_data and not node.mute
           and node.bl_idname == 'GeometryNodeQXExternal', "invalid or busy preview target")
    spec = next((n for d in _modules.values() if d["key"] == key
                 for n in d["nodes"] if n["id"] == node.get("qx_effect")), None)
    _check(spec and spec.get("preview") and node.get("qx_schema") == _schema(spec)[1],
           "unregistered preview node")
    uid, mid, name = obj.session_uid, modifier.persistent_uid, node.name
    layer = bpy.context.view_layer
    tree = node.id_data
    session = 0

    def pulse():
        nonlocal session
        if key not in _previews or _previews[key][1] != pulse:
            return None
        try:
            # Keep the session visible to the render guard until the job exits.
            if bpy.app.is_job_running("RENDER"):
                return 0.1
            if (bpy.context.view_layer != layer or
                    node.mute or node.name != name or modifier.node_group != tree or
                    not modifier.show_viewport or obj.session_uid != uid or
                    modifier.persistent_uid != mid or node.get("qx_package") != key or
                    node.get("qx_effect") != spec["id"] or not obj.visible_get(view_layer=layer)):
                return finish()
            session = _bpy._qx_preview(key, session, uid, mid, name)
            if not session:
                return finish()
            obj.update_tag()
            layer.update()
            state = status(key)
            if not state["preview_ready"] or not state["pid"]:
                return finish()
            return 1.0 / hz
        except (ReferenceError, RuntimeError, AttributeError, KeyError):
            return finish()
        except Exception:
            finish()
            raise

    def finish():
        # A timer removes itself by returning None.
        if key in _previews and _previews[key][1] == pulse:
            _end_preview(key, True)
        return None

    if not _previews:
        for handlers in _preview_handlers():
            handlers.append(_stop_previews)
    _previews[key] = (obj, pulse, modifier, node)
    bpy.app.timers.register(pulse, first_interval=0.0)


def new_curve(node, scene=None):
    """Populate a fresh native ID on explicit creation only. Never run on load or evaluation."""
    import bpy
    key, effect = node.get("qx_package"), node.get("qx_effect")
    spec = next((n for p in _modules.values() if p["key"] == key for n in p["nodes"]
                 if n["id"] == effect and _curve_gizmo(n)), None)
    _check(is_trusted() and node.bl_idname == "CompositorNodeQXExternal" and node.id_data.is_editable
           and spec is not None,
           "unavailable curve node")
    curve = bpy.data.curves.new(node.name, 'CURVE')
    try:
        curve.dimensions = '2D'
        factory = _curve_factories.get(key, {}).get(effect)
        if factory:
            factory(node, curve, scene or bpy.context.scene)
        else:
            spline = curve.splines.new('BEZIER')
            spline.bezier_points.add(1)
            for pt, x in zip(spline.bezier_points, (-100, 100)):
                pt.co = x, 0, 0
                pt.handle_left_type = pt.handle_right_type = 'VECTOR'
        _check(curve.dimensions == '2D' and len(curve.splines) > 0
               and (spec["gizmo"].get("splines") or len(curve.splines) == 1)
               and all(s.type == 'BEZIER' and len(s.bezier_points) >= 2 for s in curve.splines),
               "invalid default curve")
        node.curve = curve
    except BaseException:
        if not curve.users:
            bpy.data.curves.remove(curve)
        raise
    return curve


def refresh_panel(node, *, inputs=None, outputs=None):
    """Update visible sockets by stable identifier from a main-thread UI operator.

    Omitted sides stay unchanged. Connected sockets remain visible. No schema,
    value, link or animation path is recreated. Call without arguments to redraw.
    """
    import bpy
    _check(node.bl_idname in {"GeometryNodeQXExternal", "CompositorNodeQXExternal"}
           and node.get("qx_package"), "expected an external node")
    changes = []
    for sockets, visible in ((node.inputs, inputs), (node.outputs, outputs)):
        if visible is None:
            continue
        _check(not isinstance(visible, str), "expected a collection of socket IDs")
        ids = set(visible)
        _check(ids <= {s.identifier for s in sockets}, "unknown socket ID")
        for socket in sockets:
            hidden = socket.identifier not in ids and not socket.is_linked
            if socket.hide != hidden:
                changes.append((socket, hidden))
    for socket, hidden in changes:
        socket.hide = hidden
    for wm in bpy.data.window_managers:
        for window in wm.windows:
            for area in window.screen.areas:
                if area.type == "NODE_EDITOR":
                    area.tag_redraw()


def new(tree, key, effect, *, scene=None, initialize_curve=True):
    spec = next((n for d in _modules.values() if d["key"] == key
                 for n in d["nodes"] if n["id"] == effect), None)
    _check(spec, "unregistered node")
    _check(tree.bl_idname == spec["tree"], "wrong editor for this node")
    node = tree.nodes.new("GeometryNodeQXExternal" if spec["tree"] == "GeometryNodeTree"
                          else "CompositorNodeQXExternal")
    try:
        node["qx_package"] = key
        node["qx_effect"] = effect
        kind = _TEMPLATES[spec["template"]][0] if "template" in spec else None
        if kind is None:
            node["qx_schema"] = _schema(spec)[1]
            node.qx_has_schema = True
            for i, port in enumerate(p for p in spec["schema"]["inputs"] if "sample_from" not in p):
                if port.get("hide", False):
                    node.inputs[i].hide = True
        elif kind == 7:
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
        node.width = 340 if spec.get("template", "").endswith("_text") else 200
        if initialize_curve and _curve_gizmo(spec):
            new_curve(node, scene)
        tree.update_tag()
        return node
    except BaseException:
        tree.nodes.remove(node)
        raise
