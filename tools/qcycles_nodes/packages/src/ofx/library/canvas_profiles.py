# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional native output domains for validated profiles of the pinned Misc binary."""
from copy import deepcopy
import math
from scan import MISC

# These are additional entry points for the same OFX IDs. A bare generator
# uses the actual generator context. No stand-in "source" image is created.
GENERATORS = {10, 17, 80, 82, 83, 212}
CANVASES = {3, 93, 119, 120, 129, 156, 157, 216, 232, 240, 241, 243, 244, 247}


def native_control(port, control):
    """Use native single-value sockets only when the binding is unambiguous."""
    if control["width"] != 1:
        return
    kind = control["kind"]
    value = control["d"]
    if kind == "Boolean":
        if value not in (0, 1):
            raise ValueError("Invalid Boolean default")
        control["wire"] = 13
        port.update(type="NodeSocketBool", default=bool(value))
    elif kind in {"Integer", "Integer2D"}:
        if not float(value).is_integer() or not -2**31 <= value < 2**31:
            raise ValueError("Invalid integer default")
        control["wire"] = 12
        port.update(type="NodeSocketInt", default=int(value))
        lo = math.ceil(port.get("soft_min", control["lo"]))
        hi = math.floor(port.get("soft_max", control["hi"]))
        if -2**31 <= lo < hi < 2**31:
            port.update(soft_min=lo, soft_max=hi)
            return
    elif kind == "Choice":
        options = control["options"]
        # A pinned OFX Choice stores the zero-based option index. The SDK
        # preserves that exact integer, independent of display language.
        # Also applies to our explicit view and color-encoding enums.
        if (not 1 <= len(options) <= 256 or len(set(options)) != len(options) or
                control["lo"] != 0 or control["hi"] != len(options) - 1 or
                not float(value).is_integer() or not 0 <= value < len(options) or
                not all(isinstance(v, str) and v.isprintable() and v.strip() == v
                        and v not in {".", ".."} and not set(v).intersection("/\\")
                        and 0 < len(v.encode()) < 64 for v in options)):
            return
        control["wire"] = 20
        port.update(type="NodeSocketMenu", default=int(value),
                    items=[{"id": i, "name": name} for i, name in enumerate(options)])
    else:
        return
    for key in ("soft_min", "soft_max", "subtype"):
        port.pop(key, None)


def extend(catalog, spec):
    """Derive the same variants for the pinned preset and newly scanned subsets."""
    templates = {node["id"]: node for node in spec["nodes"]}
    translations = spec.setdefault("translations", {}).setdefault("zh_HANS", {})
    for base in list(catalog["fx"]):
        if (base.get("canvas") or base["id"] + "_canvas" in templates or base["mode"] != 0 or
                catalog["sources"][base["source"]]["sha"] != MISC or
                base["index"] not in GENERATORS | CANVASES):
            continue
        generator = base["index"] in GENERATORS
        p = deepcopy(base)
        node = deepcopy(templates[p["id"]])
        if p["curve"] or p["identity"] or p["outputs"] or p["button"]:
            raise ValueError("This canvas profile requires a plain CPU effect")
        node["id"] = p["id"] = p["id"] + "_canvas"
        p["canvas"] = 2 if generator else 1
        p["gizmo"] = {}
        node.pop("gizmo", None)
        p["label"] += " · Canvas"
        node["label"] += " · Canvas"
        p["zh"] = (p["zh"] or base["label"]) + (" · 生成器" if generator else " · 独立画幅")
        p["group"] = "Canvas/" + p["cat"]
        node["submenu"] = (["Legacy"] if p["legacy"] else []) + ["Canvas", p["cat"]]
        translations["Canvas"] = "独立画幅"
        translations[node["label"]] = p["zh"] + (" v" + ".".join(map(str, p["version"])) if p["legacy"] else "")
        drop = {"$canvas"}
        if base["index"] == 216:
            # Unit pixel aspect and actual source RoD are the only supported
            # interpretation. The plug-in's alternate format switch requires
            # a different host extension. Never expose an inoperative control.
            drop.update({"boxPar", "useRoD"})
            p["omitted"].update(boxPar="host", useRoD="host")
        if generator:
            # OpenFX Generator omits the General-only frame range.
            drop.update({"$encoding", "frameRange"})
            p["values"].pop("frameRange", None)
            p["images"] = []
            # Size mode, defined by Misc's own extent parameter. The two size
            # ratios default to the scene render width and height.
            p["values"]["extent"] = [1]
        else:
            for image in p["images"]:
                if image["dt"]:
                    image["required"] = False
        p["controls"] = [c for c in p["controls"] if c["param"] not in drop]
        main = {
            "bottomLeft", "blackOutside", "reformat", "intersect", "bbox",
            "reformatType", "boxSize", "boxFixed", "resize", "reformatScale",
            "reformatScaleUniform", "reformatCentered", "addPixels", "boundary",
            "vertical", "view1", "view2", "frameInterval",
        }
        for control in p["controls"]:
            if p["index"] == 216 and control["param"] == "boxSize":
                control.update(lo=1, hi=8192)
            if p["index"] == 216 and control["param"] == "reformatScale":
                control.update(lo=0, hi=8192)
            if control["param"] in main:
                control["group"] = "Main"
        ids = {c["id"] for c in p["images"] + p["controls"]}
        schema = node["schema"]
        schema["inputs"] = [s for s in schema["inputs"] if s["id"] in ids]
        controls = {c["id"]: c for c in p["controls"]}
        for socket in schema["inputs"]:
            if socket["id"] in {"p_boxsize_x", "p_boxsize_y"} and p["index"] == 216:
                socket.update(soft_min=1, soft_max=4096)
            if socket["id"] in controls:
                native_control(socket, controls[socket["id"]])
        output, = schema["outputs"]
        output["structure"] = "CANVAS"
        output.pop("mute", None)
        if not generator:
            output["mute"] = p["images"][0]["id"]
        catalog["fx"].append(p)
        spec["nodes"].append(node)
