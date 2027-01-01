# QCycles Node SDK 1.22 developer guide and validation

[简体中文](qcycles_external_node_sdk_showcase.md) · **English**

Start with the [two-node extension](#build-a-drag-and-drop-zip-from-scratch), then consult the [protocol reference](qcycles_external_node_sdk_contract.md) in Chinese. If you already have a package, see [adapting the example](#adapt-the-example), [troubleshooting](#troubleshooting-and-delivery) and the [source index](#where-to-look-in-the-source). Host maintainers can consult the [design notes](qcycles_external_node_sdk_design.md) in Chinese. For installation, see [installing and testing translations](#installation-and-chinese-localization). The [validation record](#v0-acceptance-checklist) distinguishes release targets from measured results and untested cases. Historical timings describe specific builds and hardware.

See [interactive simulation in Geometry Nodes](#interactive-simulation-in-geometry-nodes) for cloth grabs and moving force fields. Before you decide which branches to run on each redraw, read [Real-time viewport compositing and plugin caches](#real-time-viewport-compositing-and-plugin-caches).

## 1.22 Request only the data you use

A single link can supply samples from different times. This `inputs` array for a `CANVAS` node requires `image_domain_v1` and `sequence_samples_v1`. Check both before registration. Blender creates only the Image and Shift sockets. The worker reads four inputs in manifest order, each with its own data window. At frame 11 with Shift set to −3, `past` receives frame 8 and `future` receives frame 13, both processed upstream. Connect an integer node to Shift to change the requested time.

```json
[
  {"id":"image","name":"Image","type":"NodeSocketColor","structure":"DYNAMIC"},
  {"id":"shift","name":"Shift","type":"NodeSocketInt","structure":"SINGLE","default":-3},
  {"id":"past","name":"Past","type":"NodeSocketColor","structure":"DYNAMIC","sample_from":"image","offset_port":"shift"},
  {"id":"future","name":"Future","type":"NodeSocketColor","structure":"DYNAMIC","sample_from":"image","offset":2}
]
```

Connect a numbered image sequence on disk to Image, with native processing upstream of the temporal node. Check that the current and sampled frames all exist. Do not use Image User cycling or frame holds to hide missing files. Run [verify.py](../tools/qcycles_nodes/tests/temporal_inputs/verify.py) with [worker.cc](../tools/qcycles_nodes/tests/temporal_inputs/worker.cc) to exercise multiple inputs, different image dimensions and error paths.

For geometry, check `variable_curves_v1` or `variable_instances_v1` as needed. Read mesh vertex positions through `POINTS` to avoid copying face corners. Use `CURVES` to allocate splines and `from` to select the source of instance references. Declare the `id` column explicitly to keep it. Inspect the instance domain with a native Viewer, then add Realize Instances downstream if you need vertices. See the [component round-trip tests](../tools/qcycles_nodes/tests/variable_geometry/run.py).

Run these commands from the repository root in a VS x64 developer shell. Use the path to your isolated test host and an empty output directory for the geometry test.

```bat
python -B tools/qcycles_nodes/tests/temporal_inputs/verify.py build/prod/install/blender.exe
python -B tools/qcycles_nodes/tests/variable_geometry/run.py build/prod/install/blender.exe build/geometry-check --suite native_io
```

## 1.21 Examples and regression tests

- The [installable packages and editable examples](../tools/qcycles_nodes/packages/README.md) cover varying point counts, liquid surfaces, cloth and ropes, soft-body contact, retopology and mixed image sizes. Check the `FEATURES` you use and report missing capabilities during registration. Examples keep the native time range and Bake data.
- Run [parameter and canvas tests](../tools/qcycles_nodes/tests/typed_inputs/verify.py) with Python in a VS x64 shell, passing only the Blender executable. Temporary ZIPs exercise native links, save and reopen, integer precision, 1×1 images versus single values, and recovery in CPU and GPU compositing.
- [Geometry, lifecycle and components](../tools/qcycles_nodes/tests/variable_geometry/README.md) covers new point clouds and meshes, invalid results, actual process exits, Simulation Zone rollback, undo, redo, packed renders, curves and instances. Run only trusted test workers.
- Use `build_packages.py` and `run_windows.ps1` under `tests/qcycles_nodes` to check fixed layouts, private links, timeline evaluation and GPU compositing in an isolated factory profile. Hardware-specific numbers are for comparison.

## Build a drag-and-drop ZIP from scratch

**Goal** Build one package with a Geometry Nodes effect called Move Points and a compositor effect called Linear Gain. Move Points adds a vector to each mesh point while preserving other components and attributes. Linear Gain scales scene-linear premultiplied RGB and keeps alpha. Both run in one separate CPU worker. You need no GPU, third-party Python libraries or Blender headers. The worker runs without linking to Blender.

**Prerequisites** Use a Windows x64 build of Blender 5.3 with SDK 1.15 support, the VS 2022 x64 Native Tools Command Prompt with Desktop development with C++ and the Windows SDK installed, and Python 3. This example uses C++17. Other languages can implement the [little-endian layouts](qcycles_external_node_sdk_contract.md#控制记录字节表) directly. A matching Blender version alone does not indicate SDK support. Run the following in Blender's Python Console. Expect protocol 1 and both `socket_schema_v1` and `node_trust_v1`.

~~~python
import bpy
api = getattr(bpy, "qcycles_nodes", None)
print(getattr(api, "PROTOCOL", None), sorted(getattr(api, "FEATURES", ())))
~~~

**Directory** Create `qx_intro` and save the files below as UTF-8 without a BOM. Add [QX_wire.hh](../source/blender/nodes/QX_wire.hh) from the same SDK revision. This is the only SDK file the C++ example needs. It defines constants, layouts and length checks. You can download it without checking out the repository. Each source block below contains a complete file.

~~~text
qx_intro/
    QX_wire.hh
    blender_manifest.toml
    __init__.py
    nodes.json
    worker.cc
    pack.py
~~~

### 1. blender_manifest.toml

Blender reads this file first. For distribution, use your own lowercase ID to avoid overwriting another extension. Update the name, maintainer and license to match the contents.

~~~toml
schema_version = "1.0.0"
id = "qx_intro"
version = "0.1.0"
name = "Studio Basics"
tagline = "Move mesh points and adjust linear gain"
maintainer = "Example Studio"
type = "add-on"
blender_version_min = "5.3.0"
license = ["SPDX:GPL-2.0-or-later"]
platforms = ["windows-x64"]
~~~

### 2. `__init__.py`

This module runs in Blender's main process. Limit it to checking capabilities and registering the package. Do not import algorithm libraries, probe GPUs, launch processes, enable trust or append menus at module scope. The host reads the adjacent declaration and builds the native nodes.

~~~python
# SPDX-License-Identifier: GPL-2.0-or-later
import bpy

def register():
    api = getattr(bpy, "qcycles_nodes", None)
    required = {"socket_schema_v1", "node_trust_v1", "label_translations_v1",
                "worker_warning_v1", "optional_timeout_v1", "worker_memory_v1",
                "color_device_v1"}
    if (getattr(api, "PROTOCOL", None) != 1 or
            not required.issubset(getattr(api, "FEATURES", ())) or
            not callable(getattr(api, "register_node_module", None)) or
            not callable(getattr(api, "unregister_node_module", None))):
        raise RuntimeError("UNSUPPORTED_HOST")
    if not api.is_trusted():
        raise RuntimeError("NODE_EXTENSIONS_DISABLED")
    api.register_node_module(__name__, __file__)

def unregister():
    bpy.qcycles_nodes.unregister_node_module(__name__)
~~~

### 3. nodes.json

The `schema` arrays determine socket order and wire descriptor order. Use `id` for identity, `name` for the socket name and `label` for the node title. `from` identifies the geometry inherited by an output. `mute` selects the bypass when the user presses M. `stage` allows the GPU compositor to transfer data through host memory while the worker computes on the CPU. The example sets a 30-second timeout for debugging. Adjust or omit it for your algorithm.

~~~json
{
  "id": "qx_intro", "version": "0.1.0", "protocol": 1,
  "platform": "windows-x64", "worker": "worker.exe", "dependencies": {},
  "budget_mb": 1024, "worker_memory_mb": 512, "timeout_ms": 30000,
  "menu_label": "Studio Basics",
  "translations": {
    "zh_HANS": {
      "Studio Basics": "基础示例",
      "Move mesh points and adjust linear gain": "移动网格点并调整线性增益",
      "Move Points": "移动网格点", "Color Tools": "颜色工具",
      "Linear Gain": "线性增益",
      "diagnostic:Constant input": "输入是单值颜色，已按常量计算",
      "diagnostic:Nonfinite result": "结果超出浮点数范围"
    }
  },
  "nodes": [
    {
      "id": "move", "label": "Move Points",
      "schema": {
        "version": 1, "tree": "GeometryNodeTree",
        "inputs": [
          {"id":"mesh","name":"Mesh","type":"NodeSocketGeometry","structure":"SINGLE"},
          {"id":"delta","name":"Delta","type":"NodeSocketVector","structure":"SINGLE","default":[1,0,0]}
        ],
        "outputs": [
          {"id":"moved","name":"Moved","type":"NodeSocketGeometry","structure":"SINGLE","from":"mesh","mute":"mesh"}
        ]
      }
    },
    {
      "id": "gain", "label": "Linear Gain", "submenu": ["Color Tools"],
      "compute": "cpu", "gpu_compositor": "stage",
      "schema": {
        "version": 1, "tree": "CompositorNodeTree",
        "inputs": [
          {"id":"image","name":"Image","type":"NodeSocketColor","structure":"DYNAMIC","default":[0.25,0.125,0,1]},
          {"id":"factor","name":"Factor","type":"NodeSocketFloat","structure":"SINGLE","default":2}
        ],
        "outputs": [
          {"id":"result","name":"Result","type":"NodeSocketColor","structure":"DYNAMIC","mute":"image"}
        ]
      }
    }
  ]
}
~~~

### 4. worker.cc

Each batch here has one primary input, one parameter and one required output. The example derives exact lengths from the declaration, validates three descriptors and accesses tightly packed float32 data. Start by replacing the nested loop in `run`. When changing sockets, update validation, lengths and the reply together. This worker accepts no private tokens, preview triangles or GPU commands. The three-entry layout is specific to this example.

~~~cpp
// SPDX-License-Identifier: GPL-2.0-or-later
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <cmath>
#include <cstring>
#include <cwchar>
#include <new>
#include "QX_wire.hh"
using namespace qx_wire;
static_assert(sizeof(void*) == 8 && sizeof(float) == 4);

struct Section {
    HANDLE h;
    void *data;
    Section(uint64_t value, DWORD access, size_t bytes)
        : h(reinterpret_cast<HANDLE>(value)),
          data(MapViewOfFile(h, access, 0, 0, bytes)) {}
    Section(const Section &) = delete;
    Section &operator=(const Section &) = delete;
    ~Section() {
        if (data) UnmapViewOfFile(data);
        if (h) CloseHandle(h);
    }
};

template<size_t N>
bool same(const char (&field)[N], const char *name) {
    return std::strncmp(field, name, N) == 0;
}

bool plane(const SocketPlane &p, const char *id, uint32_t type, uint32_t shape,
           uint32_t access, uint32_t stride, uint64_t offset, uint64_t count) {
    return same(p.id, id) && p.type == type && p.shape == shape &&
           p.access == access && p.stride == stride &&
           p.offset == offset && p.count == count;
}

uint32_t run(const Task &t, Reply &r) {
    const bool geo = same(t.effect, "move");
    const uint64_t n = t.count;
    const uint32_t w = t.header.reserved, h = t.reserved;
    // No private leases, programs or topology in this package.
    if (t.header.opcode != SocketBatch || (!geo && !same(t.effect, "gain")) ||
        !n || n > max_points || t.column != 3 || t.source_size || t.release_event ||
        t.session || t.tick || t.triangles || !t.input || !t.output ||
        (geo ? (w || h) : (uint64_t(w) * h != n))) {
        if (t.input) CloseHandle(reinterpret_cast<HANDLE>(t.input));
        if (t.output) CloseHandle(reinterpret_cast<HANDLE>(t.output));
        if (t.release_event) CloseHandle(reinterpret_cast<HANDLE>(t.release_event));
        return Unsupported;
    }

    // n <= INT32_MAX, at most 16 bytes per element, 64-bit arithmetic.
    const uint32_t channels = geo ? 3 : 4;
    const uint32_t step = channels * 4, param = geo ? 12 : 4;
    const uint64_t table = 3 * sizeof(SocketPlane), bytes = n * step;
    Section in(t.input, FILE_MAP_READ, table + bytes + param);
    Section out(t.output, FILE_MAP_WRITE, bytes);
    if (!in.data || !out.data) return MappingFailed;
    SocketPlane p[3];
    std::memcpy(p, in.data, sizeof(p));
    const uint32_t shape = p[0].shape, type = geo ? Positions : RGBA;
    if ((geo ? shape != MeshVertices :
               !(shape == ImagePlane || (shape == Single && n == 1))) ||
        !plane(p[0], geo ? "mesh" : "image", type, shape, 1, step, table, n) ||
        !plane(p[1], geo ? "delta" : "factor", geo ? Vec3 : Scalar,
               Single, 1, param, table + bytes, 1) ||
        !plane(p[2], geo ? "moved" : "result", type, shape, 2, step, 0, n)) {
        return Unsupported;
    }

    const auto *src = reinterpret_cast<const float *>(
        static_cast<const unsigned char *>(in.data) + table);
    const float *arg = src + n * channels;
    auto *dst = static_cast<float *>(out.data);
    for (uint64_t i = 0; i < n; ++i) {
        for (uint32_t c = 0; c < channels; ++c) {
            const uint64_t k = i * channels + c;
            float v = geo ? src[k] + arg[c] : (c == 3 ? src[k] : src[k] * arg[0]);
            if (!std::isfinite(v)) {
                strcpy_s(r.diagnostic, "Nonfinite result");
                return ComputationFailed;
            }
            dst[k] = v;
        }
    }
    if (!geo && shape == Single)
        strcpy_s(r.diagnostic, "WARNING Constant input");
    r.bytes = bytes;
    r.count = bytes / 4;
    r.stride = 4;
    r.format = SocketPlanes;
    r.access = 2;
    return Ok;
}

int wmain(int argc, wchar_t **argv) {
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    if (argc != 5 && argc != 6) return 1;
    HANDLE h[4]{};
    for (int i = 0; i < 4; ++i) {
        wchar_t *end = nullptr;
        h[i] = reinterpret_cast<HANDLE>(std::wcstoull(argv[i+1], &end, 10));
        if (!h[i] || *end || !SetHandleInformation(h[i], HANDLE_FLAG_INHERIT, 0))
            return 2;
    }
    const void *tasks = MapViewOfFile(h[0], FILE_MAP_READ, 0, 0, sizeof(Task));
    void *replies = MapViewOfFile(h[1], FILE_MAP_WRITE, 0, 0, sizeof(Reply));
    if (!tasks || !replies) return 3;
    uint64_t generation = 0;
    while (WaitForSingleObject(h[2], INFINITE) == WAIT_OBJECT_0) {
        Task t;
        std::memcpy(&t, tasks, sizeof(t));
        if (t.header.signature != magic || t.header.protocol != version ||
            !same(t.package, "qx_intro@0.1.0") || !t.header.generation) return 4;
        Reply r{};
        r.header = t.header;
        std::memcpy(r.package, t.package, sizeof(r.package));
        if (!generation) {
            if (t.header.opcode != Hello) return 5;
            generation = t.header.generation;
        } else {
            if (t.header.generation != generation || t.header.opcode == Hello) return 6;
            try { r.status = run(t, r); }
            catch (const std::bad_alloc &) { r.status = CpuOom; }
            catch (...) { r.status = ComputationFailed; }
        }
        std::memcpy(replies, &r, sizeof(r));
        if (!SetEvent(h[3])) return 7;
    }
    return 8;
}
~~~

The worker stays alive. Windows reclaims its four startup handles and two control views on exit. Release the input and output views and handles for each `run` before signaling completion. Never read a previous batch after receiving a new task. The host may terminate a worker directly, so persistent caches cannot rely on exit callbacks.

### 5. pack.py

Package only runtime files. This example uses ZIP storage without compression for the executable. List extra dependencies explicitly and keep the rest of the working directory out of the ZIP.

~~~python
# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import json
import zipfile

root = Path(__file__).resolve().parent
spec = json.loads((root / "nodes.json").read_text(encoding="utf8"))
target = root / (spec["id"] + ".zip")
files = ["blender_manifest.toml", "__init__.py", "nodes.json", spec["worker"]]
with zipfile.ZipFile(target, "w") as z:
    for name in files:
        z.write(root / name, name)
with zipfile.ZipFile(target) as z:
    assert z.namelist() == files and z.testzip() is None
print(target)
~~~

### 6. Build and install

Open the directory in the **x64 Native Tools Command Prompt**. Package only after a successful build to avoid shipping an old EXE. `/MT` links the MSVC runtime statically in this example. The worker expects four handles from the host and cannot be started by double-clicking it.

~~~bat
cl /nologo /std:c++17 /EHsc /O2 /MT /utf-8 worker.cc /Fe:worker.exe && python pack.py
~~~

Drag **qx_intro.zip** into Blender, select a user repository and confirm. In Preferences → Node Extensions, verify the source, enable Trust Node Extensions and enable Studio Basics. Its initial PID is 0. End users need no compiler. Install the extension ZIP directly, leaving the outer developer archive with its documentation unpacked.

| Where | Connections | Expected result |
| --- | --- | --- |
| Cube → Geometry Nodes → new modifier | Shift A → Studio Basics → Move Points. Connect Group Input Geometry to Mesh and Moved to Group Output Geometry | Local X increases by 1 with no object transform change. Set Delta to (0,0,2) for Z +2 instead. Press M to bypass and again to resume |
| Compositor → new compositor node group | Shift A → Studio Basics → Color Tools → Linear Gain. Connect Result to Group Output, leave Image unlinked and render | The default (0.25,0.125,0,1) gives (0.5,0.25,0,1) in scene-linear values. The single-value warning still allows a result |
| Same compositor | Connect an Image node to Image, set Factor to 2 and render again | RGB doubles, alpha is unchanged and the warning disappears. Change pixels and reevaluate. Both node types should reuse the same PID in this session |

### 7. Use installed nodes from Python

Open a geometry or compositor node group. In the Python Console, substitute its actual name before calling `api.new`. This adds a node to the current file. Connect it to a demanded output. Find sockets by `socket.identifier` to avoid depending on translation, renaming or order.

~~~python
import bpy
api = bpy.qcycles_nodes
key = "qx_intro@0.1.0"
print(api.is_trusted(), [p["key"] for p in api.packages()])
print(api.status(key))
tree = bpy.data.node_groups["Geometry Nodes"]
node = api.new(tree, key, "move")
delta = next(s for s in node.inputs if s.identifier == "delta")
delta.default_value = (0, 0, 2)
delta.keyframe_insert(data_path="default_value", frame=1)
~~~

In a compositor group, use `api.new(tree, key, "gain")`. Allow normal evaluation after editing and call `api.status(key)`. A query never triggers evaluation. `api.cancel(key)` abandons the package's current request and leaves committed results intact. On a render machine, grant trust and enable the package in its own profile, then save preferences. A fresh `--factory-startup` profile defaults to untrusted. Extensions must leave permission changes to the user.

## Adapt the example

### Choose a data interface

| Need | Interface | Implementation |
| --- | --- | --- |
| Vertex positions, point weights and any number of supported scalar or vector sockets | Geometry `schema`, opcode 8 | The first direct mesh supplies the evaluation domain. Changing `delta` to FIELD changes the second entry from one Vec3 to N Vec3s. Use 12N bytes, shape=2 and `arg[3*i+c]` |
| Named attributes on several domains, selections, reference columns or Text | [MeshBatch](qcycles_external_node_sdk_contract.md#meshbatch-域), opcode 5 | The template provides a declaration and transport. The worker implements language, compiler and error locations. Install Wrangle for an existing expression language |
| Images, masks, vectors, constants and multiple results | Compositor `schema`, opcode 8 or 9 | Use Float for masks and Vector for directions. Apply color semantics only to Color. Ordinary image planes share the operation domain. See [outputs on demand](#multiple-inputs-and-outputs-on-demand) |
| Fixed single-image or six-input layout | `color` or `layers` | Decode their dedicated opcodes. These payloads have no SocketPlane table. A full color declaration follows |
| Opaque solver state within a package | Geometry `NodeSocketBundle` with `private_bundle_v1` | Send a read-only Ticket. Keep content in the worker and monitor the release event. Only direct same-package links work. Invalid types and missing packages leave invalid links visible. See [private links](qcycles_external_node_sdk_contract.md#私有连线-private_bundle_v1) |
| Interactive solving at a paused frame | `preview` and `mesh_preview_v1` | Implement explicit start, target validation and stop. Repeat reads at a tick must leave state unchanged. The package owns history. See [solvers and tools](qcycles_external_node_sdk_contract.md#求解与工具) |
| New topology, external lazy fields, arbitrary IDs, private compositor types or shared GPU memory | Check the host's negotiated capabilities | For new topology see the variable outputs in 1.21 and 1.22. For unsupported types consider native preprocessing or explicit conversion. Extending transport requires host support, capability checks and regression tests. JSON alone cannot add capabilities |

### Custom node tooltips

Studio Basics omits optional descriptions. On a host with `node_description_v1`, add it to the `required` set in `register`. Add `"description":"Scale linear RGB while preserving alpha"` to `gain` and `"description:gain":"调整线性 RGB 增益，保留透明度"` under `translations.zh_HANS`. Repackage and install. Hover over the node title and Shift A entry with tooltip translation on and off. Explain input requirements, operation and output for each effect. Reserve specific failures for runtime diagnostics. See [node descriptions](qcycles_external_node_sdk_contract.md#节点说明).

### Rename a package, add effects and update versions

1. Copy the example into a new directory. Update both manifest IDs, `qx_intro@0.1.0` in the worker and the test key. `pack.py` names the ZIP from the ID. When changing a menu, summary or title, update translation keys and remove obsolete source strings. Socket names are outside the package vocabulary.
2. Append one `nodes` entry per effect. For brightness, copy `gain`, assign a new ID and title, then explicitly accept and dispatch that ID in the worker. A geometry-only package can remove the compositor entry, translations, capability requirements and dispatch. Reject unknown IDs.
3. Update worker table checks when reordering declarations. New parameters need their native input type, default, stable ID and exact byte count. Never parse parameters out of a .blend file. Bind real Text data with `node.source`. Version private caches independently and fingerprint inputs so two instances never accidentally share mutable state.
4. Build from a clean directory, inspect the ZIP file list and test in a user repository before release. Before updating, stop previews, renders and bakes. Keep the previous ZIP and a project copy, drag in the new ZIP and confirm replacement. Follow [project identity rules](qcycles_external_node_sdk_contract.md#安装版本与工程身份). Disabling stops use. Uninstalling removes the installation. Document external caches and shared libraries separately and never remove user resources on uninstall.

### Soft ranges for native inputs

Add `"socket_ui_v1"` to the entry point's `required` set. These examples cover geometry point weights, offsets and compositor masks. FIELD needs geometry on the same node. When adding hints to existing inputs, keep IDs, names, structures and defaults.

~~~json
[
  {"id":"weight","name":"Weight","type":"NodeSocketFloat","structure":"FIELD","default":1,"subtype":"FACTOR"},
  {"id":"offset","name":"Offset","type":"NodeSocketVector","structure":"SINGLE","subtype":"TRANSLATION","soft_min":-10,"soft_max":10},
  {"id":"mask","name":"Mask","type":"NodeSocketFloat","structure":"DYNAMIC","default":1,"subtype":"FACTOR"}
]
~~~

Drag a weight in the geometry editor. It normally stops at 0 and 1. Type 1.25 or connect a named weight attribute of 2 and check that the worker receives the original value. Test masks in the compositor the same way. Verify the stored unit before adding display units. See [numeric input UI](qcycles_external_node_sdk_contract.md#数值输入界面).

### Multiple inputs and outputs on demand

For a masked compositor mix, replace the `inputs` and `outputs` of `gain` with the following declarations. Update the worker dispatch too. The earlier three-socket EXE cannot execute this layout.

~~~json
{
  "inputs": [
    {"id":"a","name":"A","type":"NodeSocketColor","structure":"DYNAMIC"},
    {"id":"b","name":"B","type":"NodeSocketColor","structure":"DYNAMIC"},
    {"id":"mask","name":"Mask","type":"NodeSocketFloat","structure":"DYNAMIC","default":1}
  ],
  "outputs": [
    {"id":"mix","name":"Mix","type":"NodeSocketColor","structure":"DYNAMIC","mute":"a"},
    {"id":"weight","name":"Weight","type":"NodeSocketFloat","structure":"DYNAMIC"}
  ]
}
~~~

- The table always occupies 5 × 72 = 360 bytes. With an 8×8 A and single B and Mask values, A starts at 360 and occupies 1024 bytes, B starts at 1384 and occupies 16, and Mask starts at 1400 and occupies 4. Index each input using its own shape. Read row 0 for a constant and the current pixel for an image. Avoid expanding constants to full images.
- Compute `w = clamp(mask, 0, 1)` per pixel. When Mix is requested, compute `a + (b - a) * w` for each premultiplied component. For Weight, write w. Weight uses DYNAMIC, so fill the whole operation domain even when all values agree.
- With only Mix requested, Weight has access 0 and `Reply.bytes=1024`. With only Weight requested, it starts at output offset 0 and `Reply.bytes=256`. With both requested, Weight starts at 1024 and the total is 1280 bytes. Any invalid output fails the batch. If all inputs are single values, both outputs are single values.

### Integrate a DLL, GPU or helper process

**Bundled dependencies** Place redistributable libraries in `runtime/`. For example, add `files.append("runtime/solver.dll")` before `with zipfile.ZipFile` in `pack.py`. Include transitive dependencies and licenses and leave `dependencies` empty. Resolve files from the worker executable's absolute directory. On Windows use `GetModuleFileNameW` and `LoadLibraryExW` with an absolute path and restricted search directories. Check architecture, exports and version. For a useful missing-library message, load on demand and return `ComputationFailed` with `Missing solver runtime`. Supply a `diagnostic:Missing solver runtime` translation. A missing static dependency before entry can only produce a launch or exit error.

**Shared dependencies** For separate installation, declare `"dependencies":{"solver":"2.1.0"}`. Prepare `NodeDeps\solver\2.1.0\solver.dll`, run `$env:QCYCLES_NODE_DEPS = (Resolve-Path .\NodeDeps).Path` in PowerShell from the parent of NodeDeps, then launch Blender there. The host checks the directory. The worker receives the root in `argv[5]`, appends a fixed relative path and checks the file. Leave Blender's PATH alone. Never select executable DLLs from project data.

**Compute device** For a GPU-only compositor effect, declare `"compute":"gpu"` and implement opcode 9. Use `prefer_gpu` only with an equivalent CPU path and both opcodes 8 and 9. `gpu_compositor` controls host-memory staging under GPU compositing. The worker selects its device, allocates memory, uploads, executes, synchronizes, reads back and handles errors. Geometry schemas have no compute field. They can use a device internally while returning host memory through opcode 8. Report device memory exhaustion as `GpuOom`. The worker and host may use different devices.

**Helpers and memory** For one package helper, add `"max_children":1` and check `worker_children_v1`. Only the primary worker handles host messages. Helpers receive data from their own package. `"worker_memory_mb":8192` allows up to 8 GiB of system commit across the process group. The package `budget_mb` and global host staging limit apply separately. Budget for all requested outputs at once and check measured peaks. See [capacity and policy](qcycles_external_node_sdk_contract.md#容量与策略).

### Interactive simulation in Geometry Nodes

**Use one node to write interaction inputs and another to advance the simulation.** Both can run inside a native Simulation Zone. Drive the target with a separate Empty or an editable gizmo input. Pass the current control values directly into the zone so the solver sees changes at each step. Keep SDK gizmos on the modifier’s top-level tree. Write to editable controls, never to evaluated geometry or the simulation cache.

~~~text
Live control → Write constraints, acceleration or sources ─┐
Simulation Input → Previous state and Delta Time ──────────┴→ Solver step → Simulation Output
~~~

To correct a result directly, use Solver step → Apply edit → Simulation Output. When moving points, reconcile velocity, constraints and collisions to avoid a kick on release. Put display-only deformation after Simulation Output.

| Interaction | Suggested setup | Limits |
| --- | --- | --- |
| Grab cloth | On press, lock unique integer point `id` values and retain the grab offset. Duplicate the XPBD cloth group. Use Set Position on the step node’s control mesh branch to move only the grabbed points. OR the grab mask with the original pin mask (`固定`). On release, clear only the grab mask. | Preserve `qxp_rest`. The current XPBD group requires fixed topology and point order. With a tear-capable solver, assign unique IDs to split points and either choose a side to retain the grab or let go. |
| Push water | Feed gravity plus local acceleration into SPH’s `Acceleration`. At each step, weight particles by the distance from Position to an Empty. Move the sphere to affect a different set of particles. | Apply the field to particles. Rebuild the surface outside the zone. Surface vertices have no guaranteed identity across frames. |
| Part fog or drag a torch | Use a moving brush to inject velocity into a gas solver. While held, add smoke density or supply fuel and heat. On release, let the existing smoke or flame evolve. | This is a plugin design suggestion. Editing active grid values cannot activate empty space. The plugin must handle domain expansion, transport and combustion. |

**Recording and playback.** Record the controller path in a consistent local space, target IDs and press/release times. Gizmo events are transient. Integrate rates once per substep using its actual duration. Do not advance at zero elapsed time or accumulate extra steps on a redraw. Replay from a valid starting state and bake before final rendering. Free affected bakes before revising inputs.

**Test scope.** At 24 fps, a keyframed Empty lifted the center of an XPBD cloth mesh to 0.08 m. The point fell on release. When a field of radius 0.3 m moved between two SPH particles, the first kept its velocity and the second began to accelerate. Both tests ran in background mode. Mouse interaction and gas simulation were not tested.

### Real-time viewport compositing and plugin caches

**The compositor SDK targets post-production. Real-time viewport frame rates are not guaranteed.** Heavy nodes can make navigation stutter. Even with GPU processing, full-frame readback, transfers between processes and synchronization can dominate redraw time. Disable viewport compositing while navigating or use the lightweight preview branch below. Keep the full branch for final renders and never substitute a previous frame for the requested result.

Orbiting the view, moving the camera or receiving a progressive sampling update from Cycles can trigger compositing again at the same timeline frame. Samples and redraws need not correspond one to one. **Plugin authors are responsible for computing on demand and managing their own caches.** Upstream pixels can change within a frame, while static graphics may receive identical requests repeatedly. Never deduplicate by frame number alone or queue a fresh background job for every redraw.

**Read the viewport settings** on Blender's main thread in your extension's UI code. Inspect each window and its active spaces because layout names and area indices vary with the workspace. Read `shading.use_compositor` here. The worker must never call `bpy`.

~~~python
import bpy

def viewport_compositor_settings():
    if bpy.app.background:
        return
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                shading = area.spaces.active.shading
                yield window.scene.name, shading.type, shading.use_compositor

print(list(viewport_compositor_settings()))
~~~

`DISABLED` turns compositing off. `CAMERA` limits it to camera view. `ALWAYS` also allows it outside camera view. Actual evaluation depends on shading mode, enabled compositor effects and requested outputs. Use these settings for cost warnings or preview options. Different viewports can have different settings. Never lower the quality of all requests just because one viewport has compositing enabled.

**Let the compositor skip an expensive branch.** If the effect supports a simplified preview, connect Is Viewport (`GeometryNodeIsViewport`) directly to the condition on Switch (`GeometryNodeSwitch`) inside the group. Select Color for images. Feed the original image or a lightweight effect into True, the full effect into False, and connect the switch output to Group Output. The viewport can skip the full branch and its worker transfers unless another consumer such as an active Viewer requests it. Final renders take the full branch. Explain preview differences in your UI.

If both paths need the plugin, connect the same boolean to a declared single-value `NodeSocketBool` input (`typed_inputs_v1`). Include quality mode in your cache key. Reducing precision inside the worker alone still incurs input and output transfer costs.

**Cache by dependency.** For example, generate a static vector layer separately from the render and combine them with native Alpha Over. As samples arrive, the plugin can reuse that layer while its inputs remain unchanged. Blender still composites it over the latest render.

| Work | Reuse and invalidation |
| --- | --- |
| Curves, text and graphics | Key entries by the points, handles, fonts, evaluated parameters, canvas size and origin actually used. Cache outlines separately so color changes only require shading |
| Filters that read upstream images | Frame, dimensions and mapping identity cannot prove the pixels are unchanged. If you cannot establish content equality reliably, process the current image and reuse only pixel-independent data such as compiled kernels and lookup tables |
| Animation, temporal effects and multiple outputs | Include the actual time samples, views, domains, quality and requested outputs. Recompute affected parts when dependencies change. Check again after jumps, reverse playback, undo or reopening. Never substitute an old image for missing data or a failed result |

Cache only data owned by the plugin. Do not retain host mappings, pointers or expired tokens across requests. Bound system memory and VRAM separately. Evict unused, recomputable entries first. Discard incomplete results on cancellation or failure. After a worker restart, rebuild from valid inputs. Even on a cache hit, write every requested output in full. Worker-side reuse can still incur full-image readback, packing, validation and upload costs.

**Before shipping**, hold the frame fixed, orbit the view and let sampling progress. Then edit curves, upstream pixels and resolution. Compare cold and warm results and verify that F12 and background renders never use preview images. Isolate one node and compare redraw times with deltas in `requests`, `input_bytes_total` and `output_bytes_total` from `bpy.qcycles_nodes.status(key)`. These are package counters. `input_hits` measures input mapping reuse only. Count cache hits and actual computations separately inside the plugin.

### Troubleshooting and delivery

Check the native warning or error details, then inspect `message`, `shape`, `width`, `height`, `backend`, `requests` and `generation` in `api.status(key)`. Other nodes in the same package can overwrite its latest message. Distinguish input errors, device allocation failures and process exits.

| Symptom | Next check |
| --- | --- |
| Installs but fails to enable | Verify SDK support, independent trust and per-package enablement. Print PROTOCOL and FEATURES. Check architecture, both manifest IDs, root files, unknown JSON fields and translation source strings |
| Enabled but no nodes or requests | Check editor type, submenu, registration key, output connections, mute and modifier visibility. Static registration and unused paths never launch a worker |
| Orbiting stalls or requests repeat at one frame | Check branch demand, canvas size and transfer volume using [the viewport cache guide](#real-time-viewport-compositing-and-plugin-caches) |
| Direct viewport input reports `HOST_GPU_INPUT_LAYOUT` | Check texture format, dimensions and host readback usage. The viewport color texture may lack host-read access. If the request counter stays flat, compare a native intermediate result with the direct input and check host conditions before dispatch |
| LAUNCH_FAILED, WORKER_EXIT, BAD_HELLO | Check the EXE, startup DLLs, Job memory, four arguments and package key. The initial Hello echoes identity with zero layout fields and processes no image or geometry |
| EXPECTED_SINGLE or worker shape mismatch | Check whether an image is connected, whether the parameter is single and whether 1×1 is a texture. For permitted pass-throughs write the whole output before returning a warning |
| BAD_OUTPUT_LAYOUT, NON_FINITE, OUTPUT_OVERRUN | Recompute lengths, units, offsets and the last row for each requested output. Check for missing writes, NaN and Inf. Exclude guard bytes from the byte count |
| BUDGET_EXCEEDED, CPU_OOM, GPU_OOM | Examine host staging, worker system commit and free device memory independently. Start with smaller data. Raising one limit leaves the others unchanged |
| Placeholder nodes after reinstall | Compare `qx_package`, `qx_effect`, saved schema and sockets. Restore the matching ZIP to test older projects. Avoid editing saved fields to force a match |

Before shipping, test first install in an isolated profile, trust off, evaluation, mute, unused outputs, save and reopen, disable and enable, uninstall and reinstall, a controlled error and recovery on the next request. Check that geometry inputs stay intact and UVs and named attributes survive. For compositing cover single values, 1×1 images, negative values, HDR, alpha, target dimensions and preservation of existing output on failure. Document platforms, runtimes, devices, limits, fallback, cache locations, installation and removal. For production releases use the fault and stress matrix below too.

### Where to look in the source

Most extension authors can use the SDK directly. For host debugging, new adapters and specialized examples, these paths are relative to the SDK repository root.

| Task | File and symbols |
| --- | --- |
| Check field validation in this version | `scripts/modules/bpy/qcycles_nodes.py`, especially `register_node_module`, `_schema`, `_translations` and `new`. Underscored functions are internal and should never be called by extensions |
| Implement layouts in another language or maintain the protocol | `source/blender/nodes/QX_wire.hh` defines `Task`, `Reply`, `SocketPlane`, `Ticket` and `MeshSchema` |
| Extend declarations or investigate processes, generations, mappings and device retry | `source/blender/nodes/intern/qx_worker.cc`, particularly `parse_schema`, `Plan::add`, `Child::launch`, `exchange_task` and `attempt` |
| Geometry domains, attribute protection and private tokens | `source/blender/nodes/geometry/nodes/node_geo_qx_external.cc`, particularly `execute_schema`, `parse_bindings`, `allowed_attribute` and `PrivateItem` |
| Compositing domains, GPU staging and transport types | `source/blender/nodes/composite/nodes/node_composite_qx_external.cc`, particularly `ExternalOperation::plan_schema`, `execute_schema`, `read_image` and `upload_image` |
| Specialized samples, private references and language implementation | `schema_nodes` and `build` in `tests/qcycles_nodes/build_packages.py`, `process_sockets` and `wmain` in `tests/qcycles_nodes/worker.cc`, plus `tools/qcycles_nodes/wrangle.hh`. Keep test fault paths out of production |
| Package manager, uninstall confirmation and drop tests | `USERPREF_PT_qcycles_nodes` in `scripts/startup/bl_ui/space_userpref.py`, `EXTENSIONS_OT_package_uninstall` in `scripts/addons_core/bl_pkg/bl_extension_ops.py` and `steps` in `tests/qcycles_nodes/test_drop.py` |

### Native Sample Curve compositor node

Play `Sample-Curve.blend` from the developer kit or choose Shift A → Input → Sample Curve in this branch's compositor. No ZIP or extension trust is required. The node references a native curve object whose data must contain one 2D Bézier spline with two or more control points.

1. Choose New to create a curve object with three anchors and automatic handles, or select an existing curve. New objects join the scene collection and default to hidden from renders. Select the object in the Outliner and enter Edit Mode in 3D to add or delete points or press V for handle types. Exit Edit Mode to resume compositing. Nodes can share objects and objects can share Curve data.
2. Connect your image to Transform, connect X and Y to the corresponding Transform inputs, and send Transform to Viewer and Group Output. Coordinates start at the object's origin. Apply its world matrix including parents, then take XY. World (0, 0) is the image center. X increases rightward and Y upward. Moving 30 units right shifts the result 30 pixels. Rotation and nonuniform scale affect arc length. Resolution changes leave existing coordinates unchanged. Sampling bypasses the camera and geometry modifiers.
3. Select Sample Curve and enable its gizmo icon. Use the compositor backdrop or open the Viewer image in an Image Editor in the same window. Enable gizmos and Active Node. Drag white anchors or colored handles to edit the curve data. Dragging an automatic handle makes it aligned. Dragging a vector handle frees that side. Esc cancels and Ctrl Z undoes. A singular XY projection prevents dragging. Restore scale or adjust rotation. Guides appear only in the editor.
4. In Factor mode keyframe 0 and 1 at the endpoints. Linear interpolation approximates constant speed. Default Bézier keys ease in and out. Length mode accepts distance along the path in pixels. Each mode retains its own values and keys.
5. Use Tangent or Normal for direction. Each node samples one position. Split multi-spline data first. The node never silently picks the first spline.

This snippet assumes a compositor tree `tree`, Transform node `transform` and 2D Bézier curve object `obj`.

~~~python
sample = tree.nodes.new("CompositorNodeBezierPath")
sample.object = obj
sample.show_curve_gizmo = True
sample.mode = 'FACTOR'
for frame, value in ((1, 0.0), (97, 1.0)):
    sample.inputs["Factor"].default_value = value
    sample.inputs["Factor"].keyframe_insert(data_path="default_value", frame=frame)
for axis in ("X", "Y"):
    tree.links.new(sample.outputs[axis], transform.inputs[axis])
# For pixel distances use sample.mode = 'LENGTH' and sample.inputs["Length"].
~~~

### Standalone Lissajous Trajectory

This example uses only ordinary single values. It needs no native path, Curve data or `curve_2d_v1`. Enable trust in Node Extensions, drag in `qx_trajectory.zip` and enable Procedural Motion. Open `Lissajous.blend` or run [example.py](../tools/qcycles_nodes/trajectory/example.py) in the Text Editor of a new empty scene. To build it yourself, choose Shift A → Procedural Motion → Lissajous Trajectory and connect X and Y as before. Only the example script builds the graph automatically.

- The [declaration](../tools/qcycles_nodes/trajectory/nodes.json) uses Float for progress and Vector for center, amplitude, cycles and phase. All are SINGLE. Each axis computes `center + amplitude × sin(2π × (progress × cycles + phase_degrees / 360))`. Progress can exceed 0–1. At the default 0.25 expect (260, 0, 0). Change Y cycles or X phase to alter the path.
- The [registration module](../tools/qcycles_nodes/trajectory/__init__.py) checks capabilities and registers. The [worker](../tools/qcycles_nodes/trajectory/worker.cc) reads 13 floats after eight descriptors and returns position or separate X and Y on demand. Images stay in Blender. To reuse the layout, replace the formula. If sockets change, update descriptor order, IDs, types and validation.
- On Windows x64 preserve the kit directory structure. From its root in an x64 Native Tools shell, run `python tools/qcycles_nodes/trajectory/build.py`. Both motion examples use [example_worker.hh](../tools/qcycles_nodes/example_worker.hh) for startup, handshake, mappings and replies. Building also needs `source/blender/nodes/QX_wire.hh`. Drag in only the resulting install ZIP.
- In the PowerShell test below substitute `.sample-curve-test`, `test_sample_curve.py` and `qx_trajectory.zip` for `.path2d-test`, `test_path2d.py` and `qx_path2d.zip`. This first tests native sampling in a factory profile with trust off, then installs the procedural example to verify transport, persistence and recovery.

### Motion graphics and native 2D curves

Share Blender data across a node, the editor and an independent worker. Edit five anchors in one Curve ID with a single path node. The image runs through Blender's Transform, so the worker reads no pixels.

1. Check `"curve_2d_v1" in bpy.qcycles_nodes.FEATURES`. Run `python build.py` in the [path2d example directory](../tools/qcycles_nodes/path2d/example.py) from an x64 Native Tools prompt, or use `qx_path2d.zip` from the developer kit. Drag the ZIP into Blender, confirm, enable trust and enable Motion Graphics.
2. Open and run `example.py` once in an empty scene's Text Editor, or open the supplied project. The script creates native Curve data, a grid background, a marker image, the tree and progress animation without timers or draw callbacks. Installation alone adds nothing to the scene.
3. For a manual setup choose Shift A → Motion Graphics → Bezier Path in the compositor. Pick a 2D Bézier spline with at least two points. Connect X and Y to the matching native Transform inputs. Position is a single 3D vector with Z zero. This Transform uses two separate pixel inputs.
4. Connect a Viewer, enable Backdrop, Gizmos and Active Node, then turn on the path node's gizmo icon. Alternatively, leave the compositor open and show the Viewer image with active-node gizmos in an adjacent Image Editor. Keep the path node active. Drag white anchors or handles on either side. Esc cancels and Ctrl Z undoes. Toggle the icon to hide guides. Paths and anchors never appear in the output image.
5. Play frames 1–97 or keyframe progress. Progress clamps to 0–1. Open curves have N−1 segments and closed curves have N. Each gets an equal parameter interval, so speed depends on handles and segment length. For arc length use native Sample Curve.

**Create and reuse native data from bpy.** Run this with an existing compositor tree `tree`. Assign the same data to another node's `curve` to share it, or use `node.curve.copy()` to edit independently. Each node retains its own progress, gizmo visibility and animation.

~~~python
import bpy

curve = bpy.data.curves.new("Flight", "CURVE")
curve.dimensions = "2D"
spline = curve.splines.new("BEZIER")
spline.bezier_points.add(2)  # A new spline already has one point.
for p, xy in zip(spline.bezier_points, [(-220, -80), (0, 125), (240, -30)]):
    p.co = (*xy, 0)
    p.handle_left_type = p.handle_right_type = "AUTO"

node = bpy.qcycles_nodes.new(tree, "qx_path2d@0.1.0", "path")
node.curve = curve
node.show_curve_gizmo = True
tree.nodes.active = node
for frame, progress in ((1, 0.0), (97, 1.0)):
    node.inputs[0].default_value = progress
    node.inputs[0].keyframe_insert(data_path="default_value", frame=frame)
~~~

**Editing limits** The image center is (0, 0), measured in Viewer pixels with positive X rightward and positive Y upward. This example does not invert downstream cropping, scaling or rotation. Viewer gizmos move existing anchors. Use native curve editing or bpy for topology and handle modes. For 3D editing attach the data with `obj = bpy.data.objects.new("Flight", node.curve)` and `bpy.context.collection.objects.link(obj)`. Exit Edit Mode afterwards. Object transforms and modifiers leave the local coordinates read here unchanged. Shared references update together.

**Curve shape keys** To animate the path itself check `"curve_shape_keys_v1" in bpy.qcycles_nodes.FEATURES`. Add Basis and target keys to the shared curve object, edit target anchors and handles, then animate relative weights or absolute evaluation time. The extension receives local coordinates. Sample Curve also applies object transforms. Keys share topology, so preserve point correspondence after adding or deleting points. Native Viewer editing remains protected when shape keys exist. See [handle animation and topology checks](../tests/qcycles_nodes/test_path2d.py) and [absolute keys and object animation](../tests/qcycles_nodes/test_sample_curve.py).

**Implementation** Review the [declaration](../tools/qcycles_nodes/path2d/nodes.json), [registration](../tools/qcycles_nodes/path2d/__init__.py), [worker](../tools/qcycles_nodes/path2d/worker.cc) and [curve snapshot layout](qcycles_external_node_sdk_contract.md#二维曲线快照). Each segment uses anchor A, its right handle B, the next left handle C and next anchor D. With s = 1 − t compute s³A + 3s²tB + 3st²C + t³D in double precision and return float32. Display subdivisions affect preview only. Similar effects need only plugin changes. New ID types, interactions or transport layouts may require host work in `rna_nodetree.cc::def_bezier_path`, `compositor_gizmos.cc::active_path`, `qx_worker.cc::bezier_2d` and `node_composite_qx_external.cc::plan_schema`.

**Regression test** Run `tests/qcycles_nodes/test_path2d.py` in an isolated factory profile. Start a temporary PowerShell session at the kit root with `$Blender` pointing to a compatible executable. Close the session afterwards.

~~~powershell
$dir = Join-Path ([IO.Path]::GetTempPath()) ("path2d_" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $dir | Out-Null
New-Item -ItemType File -Path "$dir/.path2d-test" | Out-Null
$env:BLENDER_USER_RESOURCES = $dir
$env:BLENDER_USER_CONFIG = "$dir/config"
$env:BLENDER_USER_EXTENSIONS = "$dir/extensions"
$env:BLENDER_USER_SCRIPTS = "$dir/scripts"
$env:BLENDER_USER_DATAFILES = "$dir/datafiles"
& $Blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python ./tests/qcycles_nodes/test_path2d.py -- ./qx_path2d.zip
~~~

Expect `PATH2D PASS` for endpoints, segment midpoints, cyclic wrap, resolutions 1 and 64, coordinate edits, individual output requests, animation, no file on a failed frame, and disable, reopen and enable. In a window check dragging in both editors, visibility, cancel, undo, redo, mute, animated curves and trust off. Render frames 1, 49 and 97 with CPU and GPU compositing. Marker centers relative to the image center should be (−296, −96), (0, 0) and (290, 92). Check the EXR for unwanted guides. This worker always uses CPU. GPU compositing consumes single values only. Worker GPU allocation and VRAM exhaustion are outside this test.

### Batch native geometry gizmos

The [sample](../tools/qcycles_nodes/controls/nodes.json) declares a move ring at each original mesh point, one vector input for a three-axis center and scalar inputs for extent, direction and height. Its [worker](../tools/qcycles_nodes/controls/worker.cc) computes height falloff. Native Instance on Points runs downstream. Check both `dynamic_gizmo_v1` and `gizmo_interaction_v1`. Click a tree's base ring to expand native axes. Shift-click toggles multiple selections. Click empty space to collapse them. The center ring toggles range, rotation and height controls.

The example uses active-object filtering. Selecting Grove enables tree editing. Deselect Grove or activate another object to hide all its controls. Deselecting the Scatter node alone still permits tree editing. Collapsing axes by clicking empty space is separate from deselecting the object.

For a package-wide toggle following the [visibility rules](qcycles_external_node_sdk_contract.md#插件的-gizmo-显示责任), declare `"enable":"show_handles"` on tree, field, extent, direction and height. Add an unlinked SINGLE Float input `show_handles` to that node. A panel button sets it to 0 or 1. With it off, even expanded controls must be unpickable. Check that other extensions and geometry results remain unchanged.

Run these commands from the repository root in a Windows x64 Native Tools shell with your Blender path. The example uses a temporary factory session. Do not run example.py inside an existing project.

```powershell
python tools/qcycles_nodes/controls/build.py .
python tools/qcycles_nodes/controls/launch.py --blender <blender.exe> --zip qx_controls.zip
python tools/qcycles_nodes/controls/launch.py --blender <blender.exe> --zip qx_controls.zip --test
python tools/qcycles_nodes/controls/launch.py --blender <blender.exe> --zip qx_controls.zip --test-undo
```

The [UI test](../tests/qcycles_nodes/test_dynamic_gizmos.py) sends real window events to drag tree rings, the center, three axes, box handles, rotation rings and arrows. Verify that seven other trees stay put, undo and redo work, saves reopen, three repeat iterations work, only ID 4224 of 4,225 points changes, and named attributes and visibility survive. The dense test separates the target to avoid overlap. It does not measure overlapping picks. An empty mesh and disabled trust deliberately produce two modifier rollback messages. A separate `--test-undo` process tests Ctrl Z and Ctrl Shift Z, checking mesh, node values and evaluation after each step, including cancellation, object deletion, restoration and rebinding. See the [gizmo contract](qcycles_external_node_sdk_contract.md#动态视口操控器).

The optional [heavy IPR test](../tests/qcycles_nodes/test_gizmo_ipr.py) requires QCycles with a DLSS RR viewport readback probe, an OptiX device and a compatible DLSS driver. It uses a temporary factory profile, a synthetic scene and real window events. Run each workload separately after checking free system memory and VRAM.

```powershell
python tools/qcycles_nodes/controls/launch.py --blender <blender.exe> --zip qx_controls.zip --test-ipr
$env:QX_IPR_DISTINCT = '1'
$env:QX_IPR_OBJECTS = '8192'
python tools/qcycles_nodes/controls/launch.py --blender <blender.exe> --zip qx_controls.zip --test-ipr
```

Defaults are 128×128 native point handles, a 2048×2048 face grid and 1024 extra objects sharing mesh data. Adjust `QX_IPR_SIDE`, `QX_IPR_GRID` and `QX_IPR_OBJECTS`. `QX_IPR_DISTINCT=1` uses separate mesh data and disables light sampling of the large plane to isolate mesh count. The loads are not comparable benchmarks. All handles remain visible. Move the test point clear of occlusion. Dense picking precision is outside acceptance.

Switch between two view layers and check their red and blue surfaces. After a rapid series of switches verify the final layer only. Require OptiX device logs and successful DLSS RR progressive and realtime records. Check the dimensions, finite RGBA and dominant color of the 64-sample progressive reconstruction each time. Test dragging, undo, redo, cancellation and restarting IPR. Inspect the Blender exit code, log and geometry together. Timings include dependency graph synchronization, GPU readback and polling. They do not measure rendering FPS. The separate DLSS 5 NR compositor node is outside this test.

### Control gizmos in the native UI

1. Install qx_schema.zip. Add Blend Points in the Geometry Nodes editor and connect two meshes with matching point order. Connect one native Value to both Strength and the Linear Gizmo Value. Use Join Geometry to combine Moved and Linear Gizmo Transform, then connect Group Output. Select Value or pin its output gizmo. Enable the master and Active Modifier options in the 3D Viewport gizmo popover. Leave the corresponding node editor open. Dragging the arrow edits Value and triggers ordinary evaluation.
2. Add Blend Planes in the compositor. Connect an image to Foreground, Mix to Displace Image and Flow to Displacement. Connect the result to Viewer and Group Output. Set Strength to 0, select Blend Planes and enable Backdrop, Gizmos and Active Node. Drag the cross to edit Horizontal and Vertical. Flow is a per-pixel vector even when uniform. Translate expects two single values.
3. Disable the relevant toggle to hide controls. Compositor visibility follows the active node. Geometry follows native selection and socket pinning. Only editable, unlinked, unanimated axes accept writes. Workers cannot write RNA or draw the UI.

### Declare compositor devices and package menus

This is a complete compositor nodes.json declaration. Use qx_image in the extension manifest and include worker.exe. The host manages one menu root per package. Nodes may specify relative paths. Let the host populate the Shift A menu.

~~~json
{
  "id": "qx_image", "version": "0.1.0", "protocol": 1,
  "platform": "windows-x64", "worker": "worker.exe", "dependencies": {},
  "budget_mb": 512, "menu_label": "QCycles Color",
  "translations": {
    "zh_HANS": {
      "QCycles Color": "QCycles 颜色", "Channels": "通道", "RGB": "RGB",
      "Gain": "增益", "Invert RGB": "反转 RGB",
      "Pixel Marker": "像素标记", "GPU Gain": "GPU 增益"
    }
  },
  "nodes": [
    {"id": "gain", "label": "Gain", "template": "color",
     "compute": "cpu", "gpu_compositor": "stage"},
    {"id": "invert_rgb", "label": "Invert RGB", "template": "color",
     "compute": "cpu", "gpu_compositor": "stage", "submenu": ["Channels", "RGB"]},
    {"id": "marker", "label": "Pixel Marker", "template": "color",
     "compute": "cpu", "gpu_compositor": "stage", "gizmo": "translate"},
    {"id": "gpu_gain", "label": "GPU Gain", "template": "color",
     "compute": "prefer_gpu", "gpu_compositor": "stage"}
  ]
}
~~~

This separate template package needs opcodes 3 and 4 and its own worker. Before registration check `color` in `api.TEMPLATES` along with `label_translations_v1`, `color_device_v1` and `translate_v1`. See [display strings and translation](qcycles_external_node_sdk_contract.md#显示文字与翻译) for optional vocabulary, contexts and limits. Even when the translated label is “增益”, use `bpy.qcycles_nodes.new(tree, "qx_image@0.1.0", "gain")` and edit native `inputs["Factor"].default_value`. Inspect `packages()` for enabled declarations and `status("qx_image@0.1.0")` for dimensions, single versus image shape, bytes and staging. Use native sockets across extensions. The worker owns version checks, persistence, rollback and cleanup for private caches.

## Introductory example results

Windows x64, Blender 5.3.1 and MSVC 2022. The five source blocks were extracted and built with the matching header. The native extension installer accepted the ZIP in an isolated profile. Registration launched no worker. Eight cube points moved by X +1 by default. Z +2, keyframing, evaluation and mute were checked. CPU full precision compositing produced 8×8 32-bit RGBA EXR. Pixel checks covered the single-value warning, clearing it for image input, premultiplied alpha and values above 1. Input (0.75,0.25,0.125,0.5) gave (1.5,0.5,0.25,0.5). Both nodes reused a PID. Muting the cube and matching 8×8 image added no requests. Disabling retained links and reenabling restored evaluation in a new generation.

A 1×1 texture connected to an 8×8 output arrived as Image with no constant warning. One pixel showed gain and the rest were transparent. **Known issue in this test** Bypassing that small image to the 8×8 group output produced unexpected pixels. The cause remained open. This case is excluded from the mute passes. Match canvas sizes first for comparisons.

These checks cover CPU use of the introductory package. Native drag and drop and uninstall confirmation used separate test packages. The next matrix describes targets. The versioned results below give actual coverage.

## V0 acceptance checklist

| Scope | Exercise | Required observations |
|---|---|---|
| Installation | Standard ZIP, enable, disable, update, uninstall, reinstall, duplicate ID, invalid path, missing dependency and wrong version | Consistent extension state, atomic registration and worker exit on disable |
| Localization | Switch Simplified Chinese and English, rename, disable and reenable. Try invalid languages, unknown originals, paths, newlines and excessive length | Only this package's display changes. Saved values, menu paths and other dictionaries stay intact. Failed registration leaves nothing behind |
| Unsupported hosts | Enable in stock Blender or an incompatible protocol version | Explicit refusal with no nodes, child process, algorithm loading or leftover registration. Ordinary extensions still work |
| Persistence | Add, edit, animate, duplicate, group, share across objects, undo, redo, reopen and save without package, restore | Socket IDs, order, links, values and actual ID references survive |
| Idle | Native geometry regression, empty file and registration only | No workers. Compare idle timing with the original build |
| Isolation | Two nodes of package A and independent fault injection in B, joined by native links | One PID per package, distinct across packages. No package binaries or specialist libraries loaded in the host |
| Solver memory | Old defaults, limits over 4 GiB, aggregate parent and child overrun, invalid fields and separate batch staging | No truncation or preallocation. Roll back at the limit, keep other packages active and recover in a new generation |
| Helper processes | Default denial, explicit opt-in, excess children, helper abort, worker crash or idle exit, hang, cancel and disable | Rollback, signaled exit handles, new generation for the next task and continued independent work |
| Point operations | Selection, mixed components, UVs, materials, named and anonymous attributes, empty input | Match native Set Position, preserve instances and keep reference geometry read-only |
| Processes | Crash, hang, cancel, late results, repeated crashes, update, exit and restart | Honor deadlines where configured. Verify independent cancellation without one. No stale publication or leaked handles and processes |
| CPU OOM | Request more than a controlled worker limit. Separately test host budget rejection, failed mappings and arithmetic overflow | Clear error and recovery without exhausting the machine |
| Worker GPU | Independent computation, simulated insufficient memory and unsupported paths, real malloc failure on a bounded heap | Allow one CPU retry only for declared equivalence. Strict GPU failure writes nothing. Verify recovery on restart |
| Host GPU | Insufficient readback buffer, missing readback, texture allocation failure, inconsistent upload and missing verification readback | No corrupt publication or silent fallback. Protect existing files. Check the other PID and retry |
| Invalid access | Guarded-page reads and writes and attempted writes to read-only inputs inside a separate worker | Only the faulty package exits. The host and A continue with unchanged inputs |
| Protocol | Invalid offset, size, stride, type, access, count, generation, truncation, bad version, excessive length, overflow and nonfinite positions | Reject the entire batch without partial commit |
| Side effects | Inspect previous results, caches, original geometry, tools, multiple objects, Simulation, Bake and final outputs after faults | Evaluate before rendering. Failed frames produce no output. Publish Packed Bake only when complete. Plugins manage their checkpoints |

Injected failures represent ordinary software defects and still need testing. Record errors, process survival, original input, published data, recovery on supported paths, other package results and resource counts. Never exhaust system RAM or VRAM to test a limit. Ordinary process isolation cannot cover malicious system attacks, system-wide exhaustion or driver crashes.

## First user package

Wrangle implements a documented language subset with its own grammar, errors and differences from the original. Test actual Text IDs through the Text Editor and bpy `write`, `clear` and `from_string`. Cover replacement, renaming, sharing, reopen, undo, Auto Run disabled, compiler cache hits and code edits. Check point positions, named column reads and writes, selection, missing values, bad types and consistency across thread counts. A cube distinguishes 8 points, 6 faces, 24 corners and one detail invocation. Read input two at the same domain and index. Test read-only references, column reordering, compiler reuse and modifier rollback. For native Linear, Dial and Transform controls verify editable writeback and undo where available. Reject read-only or unsafe edits.

## Performance and release

Record hardware, build options, sample count, cold start, warm IPC, worker kernel time, mappings, bytes copied, end-to-end P50/P95/P99, peak RAM, handles and threads. Compare identical native algorithms and selections on 100,000, 1 million and, when feasible, 10 million points. Test 1/10/100 nodes within and across packages. Communication should scale with the number of tasks. Measure interaction latency and worst timeout. Use explicit preparation for long work. Targets include 1,000 crashes, 100 hangs, 10,000 cancellations and malformed protocol cases, 100 save and recovery cycles and eight hours under load with no host crash or bad publication. Short smoke tests leave endurance targets open. Validate Windows x64 first and each other platform separately. Temporal, stateful, OFX and vendor support can ship independently of basic geometry.

## Windows x64 implementation and retesting

Baseline checks used a minimal Blender 5.3.1 Release build with VS 2022 and Ninja, Cycles, Vulkan and Release assertions disabled. Cycles builds were tested separately. Results here cover Windows x64 only. `run_windows.ps1` uses a separate profile, real extension ZIPs and Blender background commands. Drag and drop additionally needs a desktop. Both use isolated user repositories.

Run from the repository root in x64 Developer PowerShell after installing the new build to `build/install`.

```powershell
python tests/qcycles_nodes/build_packages.py
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Threads 4 -Workbench -Stress -GPU
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Threads 4 -UHD -GPU
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Threads 4 -Layers -GPU
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Threads 4 -LayersHD -GPU
```

### Installation and Chinese localization

The packager copies five installable ZIPs to `build/qx/install/`. Leave them compressed. The parent `build/qx/` also holds intermediates, developer sample `qx_demo.zip` and deliberately faulty `qx_fault.zip`, `qx_layers_fault.zip`, `qx_schema_fault.zip` and `qx_private_fault.zip`. Use fault packages only in isolation.

| Package | Editor | Shift A in Simplified Chinese | English |
| --- | --- | --- | --- |
| `qx_wrangle.zip` | Geometry Nodes | QCycles 属性运算（Wrangle）→ 网格点属性运算 | QCycles Wrangle → Mesh Point Wrangle |
| `qx_image.zip` | Compositor | QCycles 颜色 → 增益 | QCycles Color → Gain |
| `qx_layers.zip` | Compositor | QCycles 图层 → 深度混合 | QCycles Layers → Depth Mix |
| `qx_schema.zip` | Both | 插槽示例 → 混合网格点 / 混合图层 | Socket Examples → Blend Points / Blend Planes |
| `qx_private.zip` | Geometry Nodes | 私有数据示例 → 生成采样 / 读取采样 | Private Samples → Make Samples / Read Samples |

1. Drop one ZIP into Blender, choose a user repository and confirm. Alternatively choose Preferences → Node Extensions → Install from Disk. Esc cancels. Trust Node Extensions defaults off. Until granted, installation copies files only even if Enable is selected.
2. Review name, version, author and description in Preferences → Node Extensions. Verify the source before enabling trust and selecting packages. Enabling runs registration Python in the main process. Inspect node paths, device policy, dependencies and worker status. Manage Add-ons opens the native page with the same selection. The disclosure arrow changes only the details. A newly enabled package in an empty file remains idle until first evaluation.
3. In Preferences → Interface, choose Simplified Chinese (`zh_HANS`) and enable Interface and Tooltips translation. Enable New Data for translated names on creation. Names are assigned at creation. Canvas titles follow the UI language. Custom sidebar labels keep editable originals. Open a node tree in the appropriate editor and choose the package under Shift A. For example, QCycles Color → Channels → RGB → Invert RGB appears as “QCycles 颜色 → 通道 → RGB → 反转 RGB”. This guide uses English socket and menu labels. Use Mesh Point Wrangle in place of the removed unpublished point node.
4. **Node trust applies to every file opened with this profile.** The file's Trusted Source option is independent. Turning trust off suspends selected packages and preserves their checkboxes. Deselect any you no longer need. Restoring trust loads only those still selected. Restart interactive previews explicitly. Turn trust off before opening unfamiliar projects, especially ones with Text programs.
5. Click Uninstall beside a package and verify its name and ID. Confirm or press Esc. User-installed third-party packages can be removed even when disabled, collapsed or untrusted. System repositories are read-only. To pause use, clear the checkbox. Projects retain missing nodes and links after removal. Install and enable a matching version to restore evaluation.

### 1.15 Uninstall, diagnostics and panel folding

- An isolated repository verified Esc, confirmation, reinstall and no premature import for an untrusted package. Window tests covered running Wrangle and a suspended image package. Confirmation stopped the old process and retained links and Text. Reinstallation restored evaluation. The actual repository and package ID scoped the removal. Other packages remained installed.

When an algorithm permits the original color in place of an enhancement, fill every requested output and layout field before sending a warning. These are the last two steps in a C++ worker. Check `worker_warning_v1` first.

~~~cpp
reply.status = qx_wire::Ok;
std::snprintf(reply.diagnostic, sizeof(reply.diagnostic), "WARNING Constant input");
~~~

Add `"diagnostic:Constant input": "输入为纯色，已跳过增强。请接入图像"` under `translations.zh_HANS`. Hover over the node's warning icon for details. Package diagnostics show the most recent request, so check the specific node if another effect in the same package ran later.

- Denied mode in `test_windows.py` checks that expanding or collapsing an untrusted package never imports it. Geometry preview must continue evaluating through warnings.
- `run_windows.ps1 -Schema -GPU -CompositorBackend opengl` checks both devices. Compare downstream combined `planes_warn` results pixel by pixel. Text after a control character is truncated. Ordinary success clears the warning without changing PID. A NaN with a warning must still fail and preserve the previous EXR.
- UI checks include ZIP replacement by drop, package folding and individual and global toggles. Verify localized node warnings and management messages in isolation. A deliberately missing runtime must produce a clear dependency error and allow recovery once supplied.

### 1.14 Independent trust checks

Windows Release passed the following in isolated profiles. Add `-Workbench -GPU -CompositorBackend opengl -Stress` to `run_windows.ps1` and run the drop test below in default, `--untrusted` and `--gizmo` modes.

| Scenario | Observed result |
| --- | --- |
| Native autoexec on and off | Without trust only files were installed. Import and direct registration were denied. Once trusted, Wrangle enabled and evaluated. Ordinary add-ons continued working |
| Disable, save, reopen and two cold starts | Windows process handles confirmed exit. Text, links and package selections survived. Restoring trust loaded selected packages only. Empty files started no workers |
| Management UI and Chinese | Native simulated events operated trust and package checkboxes including deselection while suspended. Disabled packages still showed manifests and localized descriptions without running package entry points |
| Active preview and output | Revoking trust stopped preview. Restoring required explicit restart. CPU and GPU compositing rejected untrusted work while preserving EXR bytes and timestamps |
| Regression | Native M, undo and redo, geometry and compositor gizmos, animation, Bake, fault injection and 1,000 process restarts passed. Device and platform coverage was limited |

### Native drag-and-drop installation test

Package first. On a Windows desktop run system Python from the repository root. Choose the default `build/prod/install/blender.exe` or specify another installed SDK build with the second command.

~~~powershell
python tests/qcycles_nodes/test_drop.py
python tests/qcycles_nodes/test_drop.py "build/install/blender.exe"
~~~

The script launches a window with a private `build/qx/drop-*/` profile, repository and temporary directory. The default disables script autoexecution, uses `--enable-event-simulate` and grants node trust separately. Require normal exit and `QX native drop PASS` in `drop.log`. `run_windows.ps1` cross-checks both autoexec settings, installation, toggles, ordinary add-ons, Wrangle, save and reopen, and process restart.

- Copy three packages from `build/qx/install/` using names with Chinese characters and spaces. Call `preferences.extension_url_drop`, confirm the native dialog draws, simulate Esc on the first attempt and Enter for all three installations. Cancellation must leave no directory or registration. Confirmation enables the package in `user_default` and registers menu entries without starting a worker.
- Check cube vertices with `@P.x += 3;`. Chain Gain and Depth Mix on the CPU compositor and read `drop.exr`. All 8×8 pixels must be `(0.25, 0.5, 0, 1)`. The three packages must have distinct nonzero PIDs.
- Switch `zh_HANS → en_US → zh_HANS`. Check menu draw parameters, title and warning translations, renaming and vocabulary after toggling one package. Trigger `INVALID_PROGRAM` and save `wrangle.png` from the node editor.
- Simulate two lines of source in a Blender window. Shift Enter inserts a newline, Esc discards, Enter moves points by X +5, and Ctrl Z and Ctrl Shift Z restore the corresponding native Text. Save `inline.png`. Rename the node independently of translations and find it by either language's title with Ctrl F. Use F3 to find Corner Wrangle (“面角属性运算”), choose New, enter source in the second box and verify separate Text data.
- Background `test_wrangle.py` covers invalidation of shared Text across two modifiers, geometry and attribute results, compiler cache, save and reopen, UTF-8, trailing blank lines, linked libraries and protection of autoexecuting text. Direct inline RNA writes accepted 65,535 bytes. At 65,536 the expected limit error preserved prior content, results and compile count. No OS clipboard simulation or memory exhaustion was involved.

An earlier isolated prototype tested same-version replacement. A 0.1.0 package without translations represented the old install. After chaining it with Mesh Point Wrangle, dropping the localized ZIP stopped the old worker and incremented generation. Replacement briefly produced a modifier rollback warning. Avoid updates during rendering or baking. Reopening preserved links, Text references, attributes and parameters. Both ZIPs used identical workers. Switching host versions live was outside scope.

Run `python -B tests/qcycles_nodes/test_drop.py --untrusted` to check Mesh Point with scripts allowed and node trust off. Original positions must remain unchanged with no PID or requests. The test saves a native node editor screenshot for checking the Chinese message.

Automation starts at Blender's drop operator. OS delivery of physical drag events, text layout and complete tooltip visibility require separate manual checks.

### Concentric ripples in two lines

1. Drop and enable `qx_wrangle.zip`. Use a dense grid, for example a 6-unit square with 193 points per side. Choose Shift A → QCycles Wrangle → Mesh Point Wrangle and insert it between Group Input and Group Output.
2. Create or select Text on the node. Paste this code inline and press Enter. Shift Enter inserts a line and Esc discards edits. The package includes `examples/Wrangle_Ripples.vfl`.

~~~c
float r = length(set(@P.x, @P.y, 0));
@P.z += 0.25 * sin(5 * r + @offset.x);
~~~

3. Leave Bindings empty. Offset X changes phase, repeating after about 6.283. Change 0.25 for amplitude and 5 for frequency. Changing only the offset requires no recompilation.
4. Nodes sharing Text update together. Assign separate Text before independent editing. Maintain long programs in the Text Editor. Native multiline boxes in one region currently share height and scroll state. Each binding determines its own content.

### Start with a cube

Connect Group Input → Mesh Point Wrangle → Group Output. Select or create Text, set Offset to (0, 0, 0.1) and Bindings to `f@weight,v@flow`. Enter this in the node or Text Editor. Two columns should appear on the Spreadsheet point domain. Points move along Z according to their original index.

~~~c
f@weight = @ptnum + 1;
v@flow = @offset * @weight;
@P += @flow;
~~~

Connect a second mesh of equal point count to Reference. Supply the mesh itself without instances. Set Bindings to `f@weight,v@flow,rv@P` and use the following source. Each point moves one quarter of the way toward the matching reference index. The graph must ensure compatible coordinate spaces and correspondence.

~~~c
@weight = 0.25;
@flow = @ref_P - @P;
@P += @flow * @weight;
~~~

| Menu | Effect ID | Bindings | Text |
| --- | --- | --- | --- |
| Mesh Point Wrangle | mesh_wrangle | f@weight | `@weight = @ptnum;` |
| Face Wrangle | face_wrangle | f@area_id | `@area_id = @primnum;` |
| Corner Wrangle | corner_wrangle | v@direction | `@direction = set(@vtxnum, 0, 1);` |
| Detail Wrangle | detail_wrangle | None | `@value = @numpt; @vector = set(@numpt, @numprim, @numvtx);` |

Create each node with `bpy.qcycles_nodes.new(tree, "qx_wrangle@0.1.0", effect)` and bind Text to `node.source`. Detail returns Vector (8, 6, 24) for the default cube. Connect it to Store Named Attribute and select the domain there. For baking connect native Bake and choose Packed. The worker maintains its compiler cache.

### Compositor entry points

Choose Shift A → QCycles Color → Gain. Connect Render Layers Image to Gain and then to Group Output. Factor 2 doubles RGB and preserves alpha. QCycles Color → Channels → RGB → Invert RGB interpolates inversion with premultiplied alpha. Verify project trust first. Both effects run on CPU workers. GPU Gain creates a D3D11 hardware device in a separate worker, runs DirectCompute and allows the declared equivalent CPU fallback. The CPU compositor can also use GPU Gain. Retest with `-ImageOnly -GPU`.

Pixel Marker adds Factor to red at the image center plus X/Y pixel offsets. Check controls on an unrotated, canvas-aligned input. Activate the node and show the Viewer or backdrop. Linked or animated X/Y follow native connections or animation. Check the coordinate space separately for transformed inputs.

Create a Curve with one NURBS spline. In Shift A → Input → Scene → Curve Position reference that Curve, keyframe Factor at 0 and 1 on two frames and connect X and Y to Translate. This path needs no qx_image. Coordinates pass through unchanged. Use the graph for unit conversion.

### Six compositor inputs

Enable qx_layers.zip and choose Shift A → QCycles Layers → Depth Mix or call `bpy.qcycles_nodes.new(tree, "qx_layers@0.1.0", "depth_mix")`. The template is layers with cpu compute and stage for gpu_compositor. Connect scene-linear premultiplied images to Image and Overlay and the result to Group Output. Factor, Mask and Value default to 1. Depth and Vector default to zero. All-single input is valid.

When Depth ≤ Value use Mask × Factor clamped to [0, 1] as weight. Otherwise use zero. Vector.xy is measured in destination pixels. Look up Overlay at the destination plus the offset, rounded with `floor(coordinate + 0.5)`. Return transparent black outside. Broadcast a single Overlay. Vector.z is reserved. Interpolate all four channels linearly. Depth is user-supplied in the same units as Value, such as camera distance or custom data. No camera, vector direction or depth normalization is inferred.

Blender aligns inputs before the worker samples offsets. Check centering with an 8×8 image and 4×4 Overlay and a transparent left edge with Translate X=2. Test each input as canvas, a 1×1 texture, all singles, six textures, mapped payload size and reopening without a package. With a 1 MiB fault package, a 128×90 Image should dispatch and adding a Vector texture should fail preflight. Bad shape bits, stride, length overflow, nonfinite output, guard writes or worker exits must preserve EXR and File Output and create no pending file. Verify unrelated packages survive, the failing generation changes and recovery pixels match. GPU UNSUPPORTED fails strict mode. Only declared CPU equivalence allows recomputation.

### Controlled VRAM and transfer tests

These commands assume VS 2022, CUDA 12.9 and compatible hardware. The optional qx_cuda.zip targets the local GPU architecture for tests only. Host fault injection requires an explicitly enabled background test build. Normal builds disable it. Restore a normal build afterwards.

~~~powershell
python tests/qcycles_nodes/build_packages.py --cuda-heap "$env:CUDA_PATH_V12_9"
cmake -S . -B build -DWITH_QX_GPU_FAULT_TESTS:BOOL=ON
cmake --build build --target install
pwsh -File tests/qcycles_nodes/run_windows.ps1 -HostGPUFaults -CudaHeap
cmake -S . -B build -DWITH_QX_GPU_FAULT_TESTS:BOOL=OFF
cmake --build build --target install
pwsh -File tests/qcycles_nodes/run_windows.ps1 -CudaHeap
~~~

Omit CUDA for host-only tests or normal packaging. On an RTX 5070 an isolated process checked at least 2 GiB free and an 8 MiB device heap limit. One thread allocated, accessed and freed 4 KiB, got null for 16 MiB and succeeded again at 4 KiB. Kernel launch, synchronization, status transfer and cleanup all had to succeed before reporting GPU_OOM. This exercises real bounded device malloc failure. It does not cover large driver allocations, whole-device exhaustion or driver reset. An earlier private pool test allowed the excess allocation and was excluded.

Host test values 2701–2705 respectively skip readback buffer allocation, skip input readback, return a null output texture, upload different data and skip verification readback. Value 2706 simulates verification buffer allocation failure with only a scalar texture. Value 2707 simulates a CPU private result owner allocation failure. Normal checks detected each injected error. Real host driver OOM remains unverified. Tests required a missing new frame or unchanged existing EXR bytes and timestamp, preserved File Output, no new publication, stable unrelated PID and pixels, and successful later writes. For 2706 and 2707 a Mask-only texture chained with a second package checked previous files, pending directories, both PIDs, retry pixels and subsequent writes. The CUDA failure also checked a new generation. All these checks passed.

### Port to upstream Blender

Run from a repository with both the branch and baseline objects. Omit `--output` for validation only. For output choose a new filename. The exporter requires full baseline history and accepts only committed revisions.

~~~powershell
python -B tools/qcycles_nodes/export_sdk.py HEAD --output build/qx/blender-sdk.patch
~~~

On upstream Blender 5.3.1 at `6dba84d904e6` run `git apply --check` first, then apply and build normally. The exporter itself stays in the source repository. Temporary-index application, byte-exact replay and Python syntax passed. A separate upstream checkout built 24 selected targets in VS 2022 with Ninja and Unity disabled, including changed C++ and generated RNA. Full upstream linking and runtime validation remain open. Adapt other baselines separately. Avoid merging the entire QCycles history into upstream.

### Coverage observed

- A 32×16 GPU Gain ran under both CPU and GPU compositors. Hardware results matched the CPU example and status showed GPU with no fallback. Tests covered disabled staging, CPU recomputation after GPU_OOM and UNSUPPORTED, strict GPU failure, malformed layouts, wrong generations, overruns, crashes and timeouts. Only eligible failures may retry, at most once.
- Curve tests covered local XYZ, rational weights, direct edits, control point and Factor animation, cyclic curves, reference counts, library writing and appending shared Curve data, invalid input and recovery. Pixel Marker passed native socket, pixel position, schema mismatch, missing-package reopen and recovery checks. This round did not exercise dragging or control undo.
- Wrangle passed locals, vector assignment, broadcasting, functions, expression precedence, selection, compiler reuse across parameter changes, 14 invalid program categories and recovery. Runtime errors identified the source line and original index without publishing failed output.
- A cube verified point, face, corner, single Detail and chained templates. Checks included scalar and vector columns, the eight-column limit, second-input changes, reference positions, mask preservation, order and type changes, missing or mismatched columns, vertex groups and `custom_normal` protection. Failure at the last corner node reverted earlier point and face edits. Disable, reopen, resave and reenable preserved all four layouts, Text, Reference and output links.
- MeshBatch covered 14 more faults including domain, generation, offset, stride, access, length, count, format, integer overflow, overrun, NaN at the final float, writing to read-only input, controlled CPU allocation failure and sudden exit. Each run checked copied results, inputs, upstream PID and next-generation recovery. A successful reply deliberately changed all unselected elements. The host wrote selected rows only. Wrong templates and excess over a 1 MiB budget failed before dispatch.
- With 100,000 points in four chunks, division by zero at indices 24999 and 25000 consistently reported line 2, point 24999 across three runs. Recovery after rollback and scalar and vector consistency at chunk boundaries passed.

- Recorded layout calls verified the package root, two submenu levels and editor isolation. Invalid paths, top-level injection, unknown templates and additions to the wrong tree were rejected. Both editors' add operators ran in background. Window logs covered three ZIPs, evaluation, language switching and reload. Manual Shift A clicks and OS drops remained untested.
- Tests distinguished single values and 1×1 textures, checked alpha and negatives at 32×16, and accepted 1920×1080 and 3840×2160 inputs. A 32×16 scene output was checked for finite components. A one-pixel texture occupied one pixel. Each of CPU and GPU staging received 11 injected compositor faults. Failed frames and separate File Outputs were absent. An unrelated PID stayed stable and recovered EXR pixels matched. Direct Deep writes were rejected in combination. Disabling the package and reopening retained parameters and links.
- With 512 MiB staging, the UHD 3840×2160 input used 265420800 payload bytes per request. DCI 4096×2160 was refused before dispatch and the PID stayed unchanged. One CPU run took about 327 ms and GPU staging with upload verification took about 525 ms. These include image generation, scene compositing, canvas conversion, writing a small EXR and reading it back. They cannot establish IPC cost, final 4K output time or sustained throughput.

- Tests covered ZIP install, same-version replacement, enable, disable, uninstall, protocol and dependency preflight, disabled script execution, reuse within packages and isolation across packages. The host never mapped the sample worker.exe. Local Blender 5.2.2 and 5.3.1 builds without the SDK rejected registration through `tests/qcycles_nodes/reject.py`.
- Coverage included adding in the Node Editor, inserting in the Text Editor, three RNA editing paths, rebinding and real user counts, global undo and redo, multi-instance cache reuse, saving and reopening without a package and recovery. Geometry checks included selection, float Point columns, wrong-domain Face rejection, materials and UVs, and native Set Position.
- Each of 25 injections checked modifier rollback, intact inputs, independent packages and new-generation recovery. Cases included real Job-limited VirtualAlloc failure, simulated GPU OOM, an actual failed out-of-range mapping, read-only writes, guard-page read and write violations, crash, timeout, cancellation, incorrect generation, request, protocol version, truncation, excess length, offset, stride, size, count, format, access, multiplication overflow, unknown status, nonfinite values and trailing overrun. A separate test rejected a batch under a 1 MiB package budget. System memory and VRAM were never exhausted.
- A custom RenderEngine read the actual render dependency graph for animation. Positions 0, 1 and 2 produced distinct PNGs. When frame 2 divided by zero only frame 1 reached the render callback and disk. Packed Bake recovered by recomputing after frame 2 failed. Reopened data supported arbitrary reads and resisted overwrite. Mesh Point also verified animated packed weight and flow after reopening with the extension disabled.
- With Wrangle disabled after reopen, native Packed Bake supplied geometry without a worker. Workbench rendered three PNGs from it. An early minimal build completed 1,000 controlled exit and recovery cycles. The unrelated PID and copied results remained stable. Host handles stayed at 533. Simulated GPU OOM covered error reporting and recovery. The real device heap was tested separately.

### Cycles animation and Packed Bake

A separate Windows x64 Release build used blender_release.cmake, VS 2022, Ninja, CUDA 12.9 and OptiX SDK 9.1. Cycles, OpenGL and Vulkan were enabled. Host fault injection and DLSS were disabled. CUDA precompilation targeted only sm_120. HIP and oneAPI kernels were omitted. The SDK itself has no Cycles dependency. Package the ZIPs as above, then run the commands from the source root with that build installed.

~~~powershell
$exe = (Resolve-Path build/prod/install/blender.exe).Path
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Blender $exe -CyclesGPU CUDA
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Blender $exe -CyclesGPU OPTIX
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Blender $exe -Workbench -Stress -GPU -CompositorBackend opengl
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Blender $exe -ImageOnly -GPU -CompositorBackend vulkan
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Blender $exe -LayersHD -GPU -CompositorBackend vulkan
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Blender $exe -UHD -GPU -CompositorBackend vulkan
~~~

For CPU only use `-Cycles`. `-CyclesGPU` runs CPU first and then the specified device. Debug logs on an RTX 5070 confirmed precompiled CUDA kernels and OptiX modules. All three devices passed the following checks.

- Native Text, Mesh Point Wrangle, animated offset and weight controlled triangle position and emission. Render 96×96 with eight samples, orthographic camera and no denoising. Read 32-bit EXR each frame. Expected horizontal centroids were 32, 48 and 64 pixels and mean intensities 1, 2 and 3. CPU measured 31.904, 47.904, 63.913 and 0.994, 1.994, 2.995. GPU results were also within sampling tolerance.
- Frame 2 sent Cycles Image and Depth to a separate depth_mix process. A transparent Overlay, 0.5 Mask and thresholds 6 and 4 tested a foreground depth of 5. CPU and CUDA alpha sums were 132.688 and 255.125. OptiX measured 135.375 and 253.125. These matched expected half and full coverage. This used CPU compositing with separate package processes.
- A frame 2 Wrangle division by zero left only frame 1 in write callbacks and on disk. Correction recovered with a new generation. A new Packed Bake could be recomputed after failure. With Wrangle disabled, reopening confirmed coverage, position and attributes across all three frames. The package PID stayed at zero throughout that render.
- The full build repeated 1,000 worker exits and recoveries. Handles rose from 567 to 571 and measured 571 every 100 cycles from 100 to 1,000. The other PID and existing results stayed unchanged. Four-thread million-point multicolumn Wrangle measured P50 98.838 ms and P95 105.601 ms.

### Layers canvas and fault checks

Run `-Layers -GPU` for six inputs with both compositors. Use `-CompositorBackend opengl` or `vulkan` to fix the GPU backend and disable automatic switching. `-LayersHD -GPU` adds two full 1920×1080 frames per compositor and checks all four channels of each 32-bit EXR row. Each frame sends 14 float channels and returns four. The two mappings total 149299200 bytes, with a bridge budget of 306892864 bytes. Calculate geometry, single-image and six-input budgets separately.

The minimal build passed single values, 1×1, two canvases, each input defining the domain, full textures, multi-package failure isolation and recovery, refusal of nonequivalent fallback, missing packages and reopen. A 4096×2 texture scaled tenfold horizontally failed before native alignment without a request. NaN in CPU input or GPU readback preserved the healthy worker. Previous Gain and Pixel Marker projects retained links, sockets and values when reopened without extensions. Reenabling without demand started no worker.

The Cycles Release build passed small six-input images and fault recovery with CPU, OpenGL and Vulkan. The following two 1920×1080 frames per configuration matched every pixel after EXR readback. All four frames used a CPU worker. First frames include startup. These are not sustained frame rates.

| Compositor | Compositing ms | EXR write ms |
| --- | --- | --- |
| CPU | 312.41 / 286.13 | 49.53 / 40.12 |
| Vulkan staging | 789.01 / 450.03 | 46.86 / 42.68 |

### Full-size UHD output

Run `-UHD -GPU` separately for three 3840×2160 frames on each compositor. Feed a spatially encoded float image with alternating alpha through Gain at 2, 0.5 and 0.25. Each frame transferred 265420800 payload bytes. PID and generation stayed constant within each group. Render Result saved full-size ZIP-compressed 32-bit RGBA EXRs. Exact channel comparisons of all 8294400 pixels passed for all six frames.

| Compositor | Compositing ms per frame | EXR write ms per frame | EXR readback ms per frame |
| --- | --- | --- | --- |
| CPU | 348.69 / 324.88 / 335.88 | 108.59 / 110.04 / 110.06 | 42.50 / 41.64 / 43.69 |
| GPU staging | 1104.28 / 573.14 / 576.92 | 107.73 / 113.00 / 123.06 | 43.02 / 45.13 / 50.30 |

The table covers the minimal build. The Cycles Release build also matched all six frames. CPU compositing took 321.82 / 301.77 / 303.77 ms and Vulkan staging took 816.46 / 630.25 / 649.44 ms. Both used CPU Gain. GPU staging covered host readback, upload and verification. First frames include startup. The pattern compresses well and uses no 3D scene. This sample cannot establish sustained shot throughput, GPU computation rate or DCI support.

### Performance samples

Minimal build, Ryzen 7 5700X, four background threads, 32 Offset changes with the first two excluded from percentiles. First timings include dependency graph changes. Each peak is the process working-set high-water mark through that group, unsuitable for attributing memory to the plugin alone. IPC bytes count useful input and output lengths including MeshSchema, excluding control records and host candidate copies. External offset matches native Set Position. Multicolumn Wrangle also reads reference positions and writes weight and flow with the same geometry on both inputs.

| Points | Algorithm | First ms | P50 ms | P95 ms | Host peak MiB | Worker peak MiB | Payload B |
|---:|---|---:|---:|---:|---:|---:|---:|
| 100000 | Native | 1.571 | 0.565 | 0.732 | 137.78 | 0 | 0 |
| 100000 | External offset | 27.523 | 3.462 | 4.106 | 139.50 | 5.30 | 2500000 |
| 100000 | Multicolumn Wrangle | 35.357 | 10.387 | 11.127 | 149.15 | 10.00 | 6900584 |
| 1000000 | Native | 7.659 | 4.639 | 5.370 | 190.30 | 0 | 0 |
| 1000000 | External offset | 37.523 | 33.170 | 35.955 | 203.66 | 26.76 | 25000000 |
| 1000000 | Multicolumn Wrangle | 102.838 | 100.465 | 105.813 | 299.03 | 69.20 | 69000584 |

Prefer native nodes for simple offsets. Process overhead matters at one million interactive points. Measure heavier algorithms and real scenes independently. Synchronous waits can block the UI. The caller waits on processes and events and checks cancellation and optional deadlines. There is no separate background scheduling service. Process isolation alone provides no sandbox.

### Release targets still open in this baseline

Unverified in this round were interactive Run Compositor, multi-branch Viewer transactions, real driver OOM, device loss, half-precision preview, actual host allocator exhaustion, other GPU architectures, Deadline, multiple view layers, indirect cross-object bake failures, cross-session upgrade locking, interaction latency, other platforms, eight-hour stress and the full endurance suite. Dynamic geometry can render directly and recompute on a cache miss at the actual sample time. Use Windows Cycles tests for motion vectors, blur, subframe caches, restoration and retry after sample failure in both unbaked and packed scenes. Integrated DLSS builds also check DLSS with OptiX. At this baseline overwriting packed bakes, external disk bake, feedback solving, plugin drawing, arbitrary gizmos and 3D geometry control declarations were unsupported. See later sections for subsequent tests. No guarantees cover malicious programs, system-wide exhaustion or driver recovery. These results describe development validation.

## 1.8 Helper process results

Windows x64 Release, `tests/qcycles_nodes/build_packages.py` followed by the helpers case in `run_windows.ps1`. Default packages could start no helpers. Declaring one allowed the first and refused the second. The helper read the Job commit limit and called C runtime abort. The primary worker received exit code 3 and reported COMPUTATION_FAILED HELPER_ABORT. The modifier rolled back. The next request restarted, preserving the independent PID and results.

Tests opened a synchronization handle and confirmed the helper was alive before each of five events covering worker exit during execution, hang timeout, cancellation, idle exit and disable. All helpers exited within 1500 ms. Idle cleanup required no further evaluation. Only the test package repurposed `compilations` for the helper PID. This round checked Job configuration without concurrent descendant allocation stress or GPU driver faults. Another 1,000 ordinary exit and recovery cycles changed host handle count from 567 to 571.

## 1.9 Solver memory results

Windows x64 Release using `build_packages.py` and the test and helpers cases in `run_windows.ps1`. The default remained 512 MiB. Registration rejected booleans, zero, negatives, fractions, strings, null and out-of-range integers. With a staging budget of just 1 MiB the large package had measured process and Job limits of 8192 MiB. After checking available system commit the test committed and immediately released 513 MiB without touching every page or filling 8 GiB.

Another package had a 96 MiB limit. Its child committed 56 MiB alone. With the primary holding 48 MiB the same request failed. The primary returned CPU_OOM and the modifier rolled back. Two independent package PIDs stayed unchanged. Recomputation succeeded in a new generation. This tested group commit limits without exhausting the machine or testing VRAM limits.

## 1.10 Native mute and long-running tasks

Windows x64 Release. Run `python tests/qcycles_nodes/test_drop.py` and `tests/qcycles_nodes/run_windows.ps1 -Blender ./build/prod/install/blender.exe -Threads 4 -Workbench -GPU -CompositorBackend opengl` with isolated profiles and factory keymaps.

| Action | Observed result |
| --- | --- |
| Press M twice in geometry and compositor editors | While muted, Wrangle positions and EXR pixels matched inputs without new requests. The second M resumed evaluation. Compositor Ctrl Z and Ctrl Shift Z restored mute state and links |
| Mute all geometry nodes, save, disable a package and reopen | Positions, attributes, UVs, Text and links survived. After reenabling, Apply worked without requests. A shared group with one muted and one active instance still blocked Apply until both were muted |
| Connect only auxiliary image, mask, value, vector or depth with no main image | CPU and GPU mute matched native Brightness/Contrast behavior for unconnected input. With the main image linked and package missing, mute still passed pixels exactly. Unmuting reported the missing package |
| No timeout, explicit 0, legacy positive and invalid declarations | A controlled task completed after more than 5 seconds. A second task canceled at 0.2 seconds rolled back within 3 seconds. The next task worked. The fault package retained 1200 ms. Invalid values failed registration |

M bypasses the node on the next evaluation. It cannot interrupt an already blocked main thread. These tests leave arbitrary hang recovery, other shortcuts and other interaction paths open.

## 1.11 Historical baseline for native declarations, faults and gizmos

Windows x64 Release, four threads and factory settings. Build packages as above and run from the repository root. Tests use a separate extension repository and Blender's event simulation API for windows.

~~~powershell
$exe = "./build/prod/install/blender.exe"
./tests/qcycles_nodes/run_windows.ps1 -Blender $exe -Schema -GPU -CompositorBackend opengl
./tests/qcycles_nodes/run_windows.ps1 -Blender $exe -LayersUHD -GPU -CompositorBackend opengl
./tests/qcycles_nodes/run_windows.ps1 -Blender $exe -Workbench -GPU -CompositorBackend opengl
python -B tests/qcycles_nodes/test_drop.py $exe --gizmo
~~~

| Check | Result |
| --- | --- |
| Registration and policy | A declaration with 69 nodes, 9 helpers and 2048 MiB staging registered without starting a worker. The ordinary sample had five nodes. A host policy of 1 MiB rejected 50,000 points with no request. Restoring the limit succeeded with the same PID |
| Native shapes | Multiple meshes, point fields, animated strength, scalar and geometry outputs, untouched attributes and materials, and a shared geometry and compositor PID passed. Geometry alone omitted one float. CPU and GPU compositing passed two color images, mask, vector, singles, combinations of three outputs and all singles |
| Persistence and invalidation | Mute dispatched nothing. Reopen without a package preserved socket order, links, animation and defaults. Restoration reevaluated. Altered declarations never replaced existing EXR. Unsupported types or structures, duplicate IDs and nonfinite defaults were rejected |
| Multi-output transaction | 14 injections each on CPU and OpenGL included final-column NaN, read-only writes, overrun, malformed layout, stale generation, exit, bounded CPU allocation and simulated GPU OOM. Each checked the previous EXR, control PID, restart generation and next pixels |
| Host and device | A dedicated build ran 2701–2708. Case 2708 failed vector allocation after scalar and color textures were ready. Multi-output checked EXR preservation and recovery. Existing tests also checked File Output. CUDA's 8 MiB heap saw 4 KiB succeed, 16 MiB fail and 4 KiB recover. Physical VRAM remained available. No extrapolation to drivers or other devices |
| Native interaction | ZIP drop dialog, Chinese titles, Linear selection and pinning, master and Active Modifier toggles and mesh changes by dragging passed. Compositor backdrop drag, undo and redo, visibility, disabling backdrop, deactivation, mute, links, animation and subsequent drag passed. Dial, Transform and Image Editor dragging remained untested here |

### Cost breakdown

Medians in ms use the final 30 of 32 Offset changes in one normal build. Neither native graph contained external nodes. Initial ZIP read, native enable and registration totaled about 213 ms. Native graphs sent no requests. Differences fell within measured variation. A matched unpatched build was unavailable for direct comparison.

| Points | Native without package | Native with package enabled | Legacy Point | Schema Offset | Multicolumn Wrangle |
| --- | ---: | ---: | ---: | ---: | ---: |
| 100000 | 0.655 | 0.656 | 2.689 | 2.483 | 8.885 |
| 1000000 | 4.632 | 4.562 | 27.417 | 24.453 | 83.598 |

At one million points the old and new offset payloads totaled 25000000 and 24000228 bytes respectively. The older path also sent selection. The newer sample used all points. Worker peaks were 26.77 and 25.82 MiB and P95 times were 28.55 and 26.95 ms. Earlier separate serial checks and copies measured 41.35 ms for the new sample. Combining copy and finite checks into one pass retained full validation. Separate runs cannot establish a fixed speedup.

A temporary timing build measured one million points on the schema path. Input preparation took about 0.013 ms, mappings and candidate creation 0.048 ms, checked input copy and output prefill 8.62 ms, handle preparation 0.013 ms, waiting for reply 8.11 ms including about 7.49 ms for worker loop and first page touches, checked result copying 2.01 ms and native candidate and commit 1.99 ms. Some timings overlap. Registry lookup, scheduling and page reclamation were not isolated. Instrumentation was excluded from release.

Six full-resolution planes transferred 597196800 bytes per frame with an estimated budget of 1227571264 bytes. The 2048 MiB example passed full pixel readback for two 3840×2160 32-bit RGBA EXRs. Normal CPU compositing took 829 / 823 ms and OpenGL staging 2034 / 1458 ms, both on CPU workers. Another instrumented second frame took about 447 ms for GPU input preparation, 81 ms for output upload and readback verification and 462 ms in the worker loop. First frames include initialization. Six-input DCI, interprocess GPU sharing and sustained real-time throughput were untested.

## 1.12 Private resources, reuse and interaction

Install qx_private and connect Make Samples → Samples to Source on two Read Samples nodes. Connect each Value to the float input of a Store Named Attribute node. Chain geometry through them and output it. Both default values are 3. These sockets carry only same-package references. The worker defines the internal layout.

~~~json
{"id":"samples","name":"Samples","type":"NodeSocketBundle","structure":"SINGLE","private_type":"samples","version":1}
~~~

~~~powershell
$exe = "./build/prod/install/blender.exe"
./tests/qcycles_nodes/run_windows.ps1 -Blender $exe -Threads 4 -Workbench -GPU -CompositorBackend opengl -Stress
./tests/qcycles_nodes/run_windows.ps1 -Blender $exe -Threads 4 -Workbench -GPU -CompositorBackend opengl -Chains
./tests/qcycles_nodes/run_windows.ps1 -Blender $exe -Threads 4 -Workbench -GPU -CompositorBackend vulkan -Schema
~~~

| Windows x64 Release check | Results and limits |
| --- | --- |
| Private fan-out | One 64 KiB resource, two consumers, 3 requests and 540 bytes of tables and payloads in both directions. Host and worker handles were checked across 100 edits. Muting added no requests |
| Invalid links | Wrong type, version or package kept invalid links with zero PIDs and requests at both ends. An independent valid branch remained correct. Native clipboard, undo and redo, resave while missing, reopen and reenable passed. Scripts checked is_valid. Native drawing determines the red color |
| Faults | Reference errors, resource limits, reader crash and cancellation of a hang rolled back, reclaimed idle mappings and recovered next generation. Another 1,000 restarts moved host handles from 571 to 575. The control package kept running |
| Budget and language | A 1 MiB global budget tested reclaiming idle blocks from other packages and reusing borderline batches. 65 short statements passed. Excess instructions failed. The separate 64-statement and Bindings length limits were removed, retaining column count and name constraints |
| Compositing | OpenGL and Vulkan schema paths passed. An injection build checked 2701–2708 and EXR and File Output protection. CUDA's 8 MiB device heap handled 4 KiB success, 16 MiB failure and 4 KiB recovery. No physical VRAM exhaustion or driver reset |
| Isolated build | Blender 5.3.1 without the SDK refused six packages. Rebuild every caller after changing the Evaluation layout. A minimal injection build exited abnormally with stale objects, then passed after rebuilding |

### Chain timings

Same machine, four threads. Each cell gives median whole-chain milliseconds for 2, 4 and 8 nodes after discarding two runs. Geometry includes native evaluation and readback. Images are 512×256 with render and EXR write, excluding final full-frame verification. GPU uses OpenGL compositing with staging and a CPU worker. Subtracting peaks from different processes cannot establish net algorithm memory.

| Scenario | 1.11 | 1.12 |
| --- | --- | --- |
| One million points, native | 6.676 / 9.783 / 16.427 | 6.598 / 9.952 / 17.655 |
| One million points, schema Offset | 51.069 / 94.116 / 192.884 | 42.392 / 76.869 / 152.320 |
| CPU compositing | 10.743 / 18.308 / 34.180 | 9.777 / 15.608 / 26.640 |
| GPU staging | 19.583 / 33.044 / 61.199 | 17.837 / 30.428 / 56.130 |

The million-point run made 196 calls with one new input mapping, 195 hits and 196 output mappings. Each still wrote 12,000,228 bytes and read 12,000,000. Across 112 requests in the eight-node group, allocation, packing, exchange and validation averaged about 0.031, 5.069, 7.886 and 2.025 ms per request. Peak working sets were 240.7 MiB host and 25.9 MiB worker. GPU staging peaks were 327.7 and 7.0 MiB respectively. VRAM peak, pure compute, driver transfers and commit were not isolated. Native graphs without a package sent no requests. Ordinary image and geometry transport still copies data. Interprocess device sharing was untested.

### Grab and solver checks

- The background zones case kept the frame fixed with Object Info feeding an external offset. Moving the object updated results. Repeated reads added no requests. Three Repeat Zone iterations dispatched three times. External nodes evaluated on demand inside and outside simulation in the same modifier. A native simulation modifier could also feed a separate downstream external modifier.
- A local experiment used a trusted WorkSpaceTool and modal operator to pick the nearest face vertex on a fixed-topology cloth ray hit. A separate control object supplied index and local displacement. Native nodes combined weights with pinned boundaries, the worker updated the target and native Cloth used the dynamic pin group on its next step. Direct edits and forced refresh on the cloth object had stalled simulation. After separating inputs, simulated events during playback in a reopened project verified continuous drag, adjacent motion while holding still, release and Esc. Only single-point grabbing was tested. Arbitrary meshes, collisions and neural inference remained open. The tool and project are separate from the base SDK.

## 1.13 Continuous solving on a paused timeline

For multiple independent geometry inputs check `preview_mesh_inputs_v1`. The first Geometry must be the primary mesh. Later Geometry sockets may be empty. For edges also check `surface_preview_v1` and choose `"preview": "surface"`. The following shows two input declarations. See `preview_surface` in `tests/qcycles_nodes/worker.cc` and native edge split tests in `test_windows.py`.

```json
[
  {"id":"amount","name":"Amount","type":"NodeSocketFloat","structure":"EDGE_FIELD","default":0.25},
  {"id":"select","name":"Select","type":"NodeSocketBool","structure":"EDGE_FIELD","default":false}
]
```

For surface pass-through expand positions by the vertex indices in `$corners` and clear `$split`. To separate edges write the edge mask and resulting corner positions. Auxiliary triangle indices still address their own vertices. Read frame and frame rate from `$time`. Repeated reads at the same frame must not advance temporal state. See [solvers and tools](qcycles_external_node_sdk_contract.md#求解与工具).

Add `"preview": "triangles"` to the geometry node declaration or use `"mesh"` without triangle indices. Refer to qx_preview in `tests/qcycles_nodes/build_packages.py` and the QX_PREVIEW path in `worker.cc`. This package deliberately injects faults and is for testing only. After the tool confirms the target, run the following on the main thread. The variables refer to the original object, its top-level Geometry Nodes modifier and the bridge node in that group.

~~~python
api = bpy.qcycles_nodes
if "mesh_preview_v1" not in api.FEATURES:
    raise RuntimeError("UNSUPPORTED_HOST")
api.start_preview(obj, modifier, node, hz=30)
# Call when the user clicks Stop.
# api.stop_preview(node["qx_package"])
~~~

| Check | Windows x64 Release results |
| --- | --- |
| Regular evaluation and preview | Zero requests before start. The background test manually drove the same timer callback with offsets by tick. Repeated evaluation made no extra steps. A second object sharing the group retained its input. A second active session was rejected |
| Invalidation and recovery | Mute, cancel, reopen, undo, redo and disable stopped preview. Controlled exit, CPU/GPU OOM status injection and NaN stopped it and reclaimed the PID and idle mappings. Restart began at step one. OOM here tested protocol reporting |
| Formal output | An active instance failed the first Workbench frame with no PNG and refused Packed Bake at frame one. Regular frame rendering and Packed Bake remained available |
| Separate local research package | Native ZIP install, reopen, CUDA neural cloth inference, continued solving while dragging, release, Esc, independent mesh copy and stop/reset passed. Editing the rest shape after restart ended the session while preserving the first error, original edits and separate copy. The base SDK omits this example, upstream algorithm and runtimes |

The local research example used 625 points and 1152 triangles at frame 1. One cold start took about 21.6 seconds, then 25 more requests in 0.55 seconds at 31928 bytes round trip each. An asynchronous thread coalesced pending inputs and could take multiple internal steps. Refresh rate, neural inference speed and physical time were independent. The CPU mapping still carried mesh and topology every request without GPU sharing. Collisions, arbitrary topology, shot history replay, long-term memory stability, maximum interaction latency and production animation caching remained untested.

## Native Simulation Zone examples

Run `tests/qcycles_nodes/test_windows.py` with `--zones` and `--simulation` in isolated factory profiles. Outside a zone qx_schema's sim_full reconstructs constant-speed motion analytically from the first frame. In explicit loops or feedback zones it consumes the user's delta_time. sim_step uses only the supplied step. Place sim_full before and after a native zone. Inside it, run three full iterations in Repeat followed by step. Returned coordinates verify iteration index and zone context. This sample includes fault injection for validation only.

With two connected zones, nested groups and animated faults, check nonfinite output, CPU/GPU OOM, worker exit and cancellation. Inspect values after skipping the failed frame to detect rollback limited to displayed geometry. Native Split Edges verifies torn topology commit and inheritance. Interrupt Packed Bake on frame three, retry, save and reopen. A native RenderEngine probe checks six frames and out-of-order subframe samples. Finish with multiple nodes in one package, two objects, stacked modifiers and undo and redo.
