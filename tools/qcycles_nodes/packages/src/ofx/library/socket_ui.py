# SPDX-License-Identifier: GPL-3.0-or-later
"""Map verified OFX display metadata onto QCycles numeric input sockets only."""
import math
import struct


def single(value):
    return struct.unpack("f", struct.pack("f", value))[0]


def numeric_ui(control, fields):
    width = control["width"]
    if width not in (1, 3):
        return {}, "color"
    mode = control["mode"]
    kind = control["kind"]
    seq = lambda key: [control[key]] if width == 1 else control[key]
    low, high = max(seq("lo")), min(seq("hi"))
    # Blender uses one pair of limits for all components of a vector.
    if low >= high:
        return {}, "empty common range"
    subtype = {}
    values = fields.get(control["param"], {}).get("v", [])
    start = control["offset"]
    values = values[start:start + width]
    if kind in ("Boolean", "Choice"):
        # Keep the button or menu. These bounds also apply to an exposed raw socket.
        lo, hi, source = low, high, "discrete"
    elif mode == 3:
        # Adapter offsets are pixels relative to a reference, not absolute OFX coordinates.
        lo, hi, source = -10000, 10000, "pixel offset"
        subtype = {"subtype": "PIXEL"}
    elif mode == 2:
        # Original display values are in project coordinates. The adapter stores a ratio.
        lo, hi, source = (-2 if low < 0 else 0), 2, "ratio"
    elif len(values) == width and mode in (0, 1):
        lo, hi = max(row[4] for row in values), min(row[5] for row in values)
        source = "OFX display"
        # Ignore unbounded scanner sentinels, including one-sided ranges.
        if not (math.isfinite(lo) and math.isfinite(hi) and -1e6 < lo < hi < 1e6):
            lo, hi, source = low, high, "admissible"
    else:
        lo, hi, source = low, high, "adapter"
    lo, hi = max(lo, low), min(hi, high)
    if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi and single(lo) < single(hi)):
        return {}, "no common display interval"
    if lo == 0 and hi == 1 and kind not in ("Boolean", "Choice") and mode != 3:
        return {"subtype": "FACTOR"}, source
    # Do not turn degrees into radians, or unbounded sentinels into slider limits.
    if lo > -1e6:
        subtype["soft_min"] = int(lo) if int(lo) == lo else lo
    if hi < 1e6:
        subtype["soft_max"] = int(hi) if int(hi) == hi else hi
    return subtype, source if subtype else "unbounded"


def apply_hints(data, info, spec):
    """Use the exact source digest, version, index and device variant used by the Worker."""
    lookup = {}
    for bundle in data:
        for row in bundle["rows"]:
            for variant in row.get("variants", [row]):
                k = (bundle["sha"], variant["uid"], tuple(variant["version"]),
                     variant["index"], variant.get("mode", 1) if variant["gpu"] else 0)
                lookup[k] = variant["fields"]
    effects = {fx["id"]: fx for fx in info["fx"]}
    report = []
    for node in spec["nodes"]:
        fx = effects[node["id"]]
        sha = info["sources"][fx["source"]]["sha"]
        fields = lookup[sha, fx["uid"], tuple(fx["version"]), fx["index"], fx["mode"]]
        ports = {port["id"]: port for port in node["schema"]["inputs"]}
        for control in fx["controls"]:
            port = ports[control["id"]]
            attrs, reason = numeric_ui(control, fields)
            port.update(attrs)
            report.append((node["id"], node["label"], port["id"], reason, attrs.get("subtype", ""),
                           attrs.get("soft_min", 0 if attrs.get("subtype") == "FACTOR" else ""),
                           attrs.get("soft_max", 1 if attrs.get("subtype") == "FACTOR" else "")))
    return report
