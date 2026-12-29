# Worker failure capture and replay

This opt-in Windows x64 diagnostic stores actual inputs. They can include project images, text programs, geometry, string parameters and paths. Keep captures private. Use only your own trusted captures and matching workers. The file is unencrypted. No upload is performed.

## Capture one failure

In Blender, enable trusted node extensions for the intended package. In the extensions preferences enable debug capture just before reproducing the failure. Turn it off immediately afterwards. The equivalent session-only switch is `bpy.context.preferences.extensions.use_node_debug_capture`. It starts off, cannot enable without trust and resets when trust is revoked.

The console prints each file path. By default look in `%TEMP%\QCycles Node Captures`. To choose another directory set `QCYCLES_NODE_CAPTURE_DIR` to an absolute local path on a fixed drive before launching Blender. The final directory can be created automatically. Files use unique names and never replace existing captures. Delete them manually when done.

Each file has a fixed header from `QX_capture.hh`, a `QX_wire.hh` request with transport handles cleared and the input section including the socket table, parameters and per-frame samples sent to the worker. The header adds frame/subframe, error, section sizes, timeout, and an optional fingerprint of a rejected native geometry candidate. A failed Fill is replayed by repeating Describe with the original input before Fill. The host captures neither a Blender session nor an executable. The input fingerprint detects accidental damage and provides no authentication.

The host skips successful requests, queue and pre-dispatch failures, private resources, preview sessions and retryable device errors. Errors first detected downstream of worker validation are outside this capture point. The input and output limits are 512 MiB each, with a 512 MiB disk reserve and a process ceiling of 128 capture attempts or 2 GiB of captures. Failed writes are best effort and keep the original node error.

## Inspect and replay

From a Visual Studio x64 developer prompt, substitute your actual checkout and local paths. Run the compiler in a separate scratch directory.

```bat
set "ROOT=%USERPROFILE%\src\QCycles-node"
cl /nologo /std:c++17 /EHsc /O2 /MT /I"%ROOT%\source\blender\nodes" "%ROOT%\tools\qcycles_nodes\replay\replay.cc" /Fe:qx_replay.exe
qx_replay.exe "case.qxcapture"
qx_replay.exe "case.qxcapture" "%USERPROFILE%\workers\worker.exe"
```

With only a capture argument the tool prints metadata and performs no worker launch. Supply the matching worker explicitly to replay, optionally followed by its dependency path. No executable path is selected from the capture. The child receives a read-only input, a fresh output, four explicitly inherited control handles and a kill-on-close job. Replay limits are one process, 1 GiB committed memory, and the package timeout capped at 60 seconds or 30 seconds if unspecified. A Windows job limits resources and lifetime. It does not sandbox untrusted code.

Exit 0 means inspection succeeded or the same worker error was observed. Exit 1 means the result changed or requires verification in Blender. Exit 2 indicates a malformed capture, launch problem or unsupported replay environment. Exit 3 reports a matching candidate fingerprint after host rejection. Confirm the original geometry error in Blender. The runner does not execute Blender's native topology, attribute, scene or simulation validators. A fresh process cannot reconstruct persistent history, helper processes, unavailable GPU state, device fallbacks or operator cancellation.

To exercise the isolated development fixture use `tools/qcycles_nodes/tests/variable_geometry/run.py` with `--suite capture`. This separate suite checks opt-in, an actual fractional scene time, worker allocation failure, exit, guard violation, a rejected edge candidate, truncated records, recovery and opt-out. It is excluded from `--suite all` to keep automatic runs free of capture side effects.
