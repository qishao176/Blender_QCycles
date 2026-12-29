# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional Windows runner: psutil in the launching Python, nvidia-smi on PATH.
Use the same arguments as verify.py except --steps. Device memory is device-wide.
"""

import json
from pathlib import Path
import subprocess
import sys
import time

import psutil


def device():
    return int(
        subprocess.check_output(
            ["nvidia-smi", "-i", "0", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            text=True,
            timeout=5,
        ).strip()
    )


for stage in ("common", "flow", "studio", "ipc", "reopen"):
    start = device()
    usage = dict(
        stage=stage,
        rss_mib=0,
        commit_mib=0,
        worker_rss_mib=0,
        device_start_mib=start,
        device_peak_mib=start,
        samples=0,
    )
    args = [
        sys.executable,
        "-B",
        "-X",
        "utf8",
        Path(__file__).with_name("verify.py"),
        *sys.argv[1:],
        "--steps",
        stage,
    ]
    began = time.perf_counter()
    next_gpu = began
    with subprocess.Popen(args) as child:
        parent = psutil.Process(child.pid)
        while child.poll() is None:
            try:
                rss = commit = workers = 0
                for p in parent.children(recursive=True):
                    try:
                        mem = p.memory_info()
                        rss += mem.rss
                        commit += mem.private
                        if p.name().lower() == "worker.exe":
                            workers += mem.rss
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                for key, value in [("rss_mib", rss), ("commit_mib", commit), ("worker_rss_mib", workers)]:
                    usage[key] = max(usage[key], round(value / 1048576, 1))
                usage["samples"] += 1
            except psutil.NoSuchProcess:
                break
            if time.perf_counter() >= next_gpu:
                usage["device_peak_mib"] = max(usage["device_peak_mib"], device())
                next_gpu = time.perf_counter() + 0.32
            time.sleep(0.06)
        if child.wait():
            raise SystemExit("Failed " + stage)
    usage["process_seconds"] = round(time.perf_counter() - began, 3)
    print("USAGE", json.dumps(usage), flush=True)
