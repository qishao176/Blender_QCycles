# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare two complete check_canvas runs for the same pinned OFX Library ZIP."""

import argparse
import csv
import json
from pathlib import Path


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def read(path, device):
    data = json.loads(path.read_text("utf8"))
    require(data["device"] == device and not data["failed"], (path, "device or failed run"))
    require(data["background"] and data["menu_items"] == 169, (path, "mode or menu"))
    expected = {
        "NodeSocketFloat": 85,
        "NodeSocketMenu": 22,
        "NodeSocketInt": 24,
        "NodeSocketVector": 15,
        "NodeSocketBool": 86,
    }
    require(data["typed_counts"] == expected, (path, "controls"))
    runs = {row["case"]: row for row in data["runs"]}
    require(len(runs) == len(data["runs"]) == 140, (path, "missing or duplicate cases"))
    for name, row in runs.items():
        state = row["status"]
        require(row["ok"] and state["backend"] == "CPU", (name, device, "worker"))
        if row["requests"]:
            require(state["gpu_staging"] == (device == "GPU"), (name, device, "staging"))
    return data, runs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cpu", type=Path, help="CPU results.json")
    parser.add_argument("gpu", type=Path, help="GPU results.json")
    args = parser.parse_args()
    cpu, lhs = read(args.cpu, "CPU")
    gpu, rhs = read(args.gpu, "GPU")
    for key in ("package", "sha", "protocol", "blender", "features"):
        require(cpu[key] == gpu[key], ("mismatched runs", key))

    with Path(__file__).with_name("canvas_cases.csv").open(encoding="utf8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    require(len(rows) == 140 and {r["case"] for r in rows} == lhs.keys() == rhs.keys(), "case set")
    passed = rejected = baseline = 0
    for row in rows:
        name = row["case"]
        a, b = lhs[name], rhs[name]
        require(a["effect"] == b["effect"] == row["effect"], (name, "effect"))
        for key in ("wrote", "reject", "render_size", "domain", "requests"):
            require(a.get(key) == b.get(key), (name, key))
        if row["cpu_gpu_result"] == "rejected":
            require(
                a["reject"] and not a["wrote"] and not a.get("pixel_sha") and not b.get("pixel_sha"),
                (name, "expected rejection"),
            )
            rejected += 1
        else:
            require(a["wrote"] and not a["reject"] and len(a["pixel_sha"]) == 64, (name, "missing output"))
            require(a["pixel_sha"] == b["pixel_sha"], (name, "CPU/GPU pixel mismatch"))
            baseline += a["pixel_sha"] == row["pixel_sha256"]
            passed += 1
    require((passed, rejected) == (128, 12), (passed, rejected))
    print(f"PASS {passed} matching RGBA pairs, {rejected} rejected pairs, staging checked")
    print(f"Exact matches against recorded CPU hashes: {baseline}/{passed}")


if __name__ == "__main__":
    main()
