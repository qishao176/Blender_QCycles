# QCycles 节点 SDK 开发指引与验收 1.22

**简体中文** · [English](qcycles_external_node_sdk_showcase.en.md)

这是给扩展作者的入门教程。先跑通下面的双节点包，再按[协议参考](qcycles_external_node_sdk_contract.md)扩展。已有样例可直接看[改包步骤](#从示例改成自己的包)、[排查与交付](#排查与交付)和[源码索引](#何时需要对照源码)。宿主维护者可读[设计](qcycles_external_node_sdk_design.md)。[安装与中文界面](#安装与中文界面)适合只使用插件的人。[验收记录](#v0-内部验收)区分发布目标、实测范围和未验证项，历史数字不代表当前版本承诺。

布料抓取和移动力场的接法见[几何节点的交互式模拟](#几何节点的交互式模拟)。合成节点作者请先看[实时视口合成与插件缓存](#实时视口合成与插件缓存)，再决定哪些分支需要参与每次重绘。

## 1.22 只请求实际使用的数据

一个输入线可以对应多个时间。下面是 CANVAS 节点的 inputs 数组。扩展注册前检查 image_domain_v1 和 sequence_samples_v1。只给 Image 和 Shift 创建插槽，Worker 按清单顺序读取四个输入及各自的数据窗。第 11 帧、Shift 为 −3 时，past 取得第 8 帧，future 取得第 13 帧。两者都经上游处理。把 Shift 接到整数节点就可以改变请求时间。

```json
[
  {"id":"image","name":"Image","type":"NodeSocketColor","structure":"DYNAMIC"},
  {"id":"shift","name":"Shift","type":"NodeSocketInt","structure":"SINGLE","default":-3},
  {"id":"past","name":"Past","type":"NodeSocketColor","structure":"DYNAMIC","sample_from":"image","offset_port":"shift"},
  {"id":"future","name":"Future","type":"NodeSocketColor","structure":"DYNAMIC","sample_from":"image","offset":2}
]
```

给 Image 接入磁盘编号序列。先用原生节点处理序列，再接时域节点。确认当前帧和采样帧都存在。不要靠 Image User 循环或持帧弥补缺图。用 [verify.py](../tools/qcycles_nodes/tests/temporal_inputs/verify.py) 与 [worker.cc](../tools/qcycles_nodes/tests/temporal_inputs/worker.cc) 复现多输入、不同画幅和错误路径。

几何端按需检查 variable_curves_v1 或 variable_instances_v1。位置输入用 POINTS 就能读取网格顶点，无需复制面角。要分配新样条则输出 CURVES，实例输出用 from 选引用来源。显式声明要保留的 id 列。先接原生 Viewer 检查实例域，再在需要顶点的下游接 Realize Instances。见[组件往返测试](../tools/qcycles_nodes/tests/variable_geometry/run.py)。

在 VS x64 开发终端从仓库根目录执行以下命令。把路径换成独立测试宿主，几何测试输出目录应为空。

```bat
python -B tools/qcycles_nodes/tests/temporal_inputs/verify.py build/prod/install/blender.exe
python -B tools/qcycles_nodes/tests/variable_geometry/run.py build/prod/install/blender.exe build/geometry-check --suite native_io
```

## 1.21 实例与回归

- [独立安装包与可编辑示例](../tools/qcycles_nodes/packages/README.md)包含动态点云、液面、布料与绳索、软体接触、重拓扑和多尺寸合成案例。按实际用到的 FEATURES 启用端口，缺能力时在注册阶段报告原因。示例工程保留原生时间范围和原生 Bake。
- [参数与画布](../tools/qcycles_nodes/tests/typed_inputs/verify.py)可在 VS x64 终端中以 Python 直接运行，唯一参数为 Blender 可执行文件。使用临时 ZIP，检查原生连线、保存重开、整数精度、1×1 与单值、CPU 与 GPU 合成的失败恢复。
- [几何、生命周期和组件](../tools/qcycles_nodes/tests/variable_geometry/README.md)覆盖新建点云和网格、无效输出、真实进程退出、原生模拟区回滚、撤销、重做、打包渲染、曲线和实例对照。仅运行自己的受信任测试 Worker。
- 运行仓库 tests/qcycles_nodes 中的 build_packages.py 和 run_windows.ps1 检查既有固定协议、私有连线、时间线及 GPU 合成。测试用隔离的工厂环境。机型相关的数值仅供对照。

## 从空目录做出可拖入的 ZIP

**目标**　在同一个包中提供几何节点「移动网格点」和合成节点「线性增益」。前者把每个点加上向量，保留其他组件和属性。后者把线性预乘图像的 RGB 乘以增益，保留 Alpha。两者共用一个独立 CPU 进程，不需要 GPU、Python 第三方库、Blender 头文件或链接 Blender。

**准备**　使用带 SDK 1.15 的 Windows x64 Blender 5.3、VS 2022 的 x64 Native Tools 命令提示符（安装桌面 C++ 和 Windows SDK）、Python 3。本文示例选择 C++17，其他语言可直接按[小端字节表](qcycles_external_node_sdk_contract.md#控制记录字节表)实现。原版 Blender 仅有同样的版本号不足以启用节点包。在 Blender Python 控制台执行下列命令，预期协议为 1，能力中有 `socket_schema_v1` 和 `node_trust_v1`。

~~~python
import bpy
api = getattr(bpy, "qcycles_nodes", None)
print(getattr(api, "PROTOCOL", None), sorted(getattr(api, "FEATURES", ())))
~~~

**目录**　在新建的 `qx_intro` 目录中保存下列同名文件，均用 UTF-8 无 BOM。另放入 SDK 随附的 [QX_wire.hh](../source/blender/nodes/QX_wire.hh)，这是此 C++ 示例唯一需要的 SDK 文件，可直接从同一版本下载，无需检出仓库。它只定义常量、数据布局和长度检查。下文每个代码块都是对应文件的完整内容。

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

Blender 先读这一份识别扩展。正式发布时替换 ID、名称、维护者和与实际分发内容相符的许可证。使用自己的小写 ID，避免覆盖别人的安装。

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

### 2. __init__.py

这个文件在 Blender 主进程执行。只做能力检查和登记，禁止在模块顶层导入算法、探测 GPU、启动进程、打开授权开关或手工追加菜单。宿主负责从同目录读取描述并生成原生节点。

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

`schema` 的数组顺序决定端口和线上描述的顺序。`id` 用于身份匹配，`name` 为端口名称，`label` 为节点标题。`from` 指定输出继承哪份几何，`mute` 指定按 M 时的旁路。`stage` 允许 GPU 合成器经主存传输，计算设备仍是 CPU。示例主动选用 30 秒超时方便调试，可根据算法调整或省略。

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

每批只有一个主输入、一个参数、一个必需输出。示例从声明推导精确长度，验证三项描述，再读写紧排的 float32。`run` 中的双循环是算法，可先只替换这里。改变端口时同步调整校验、长度和回包。此示例不接收私有令牌、预览三角形或 GPU 指令。固定三项仅是此包的约定。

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

进程常驻，四个启动句柄和两个控制视图随进程退出由系统回收。每次 `run` 的输入和输出视图及句柄在通知前释放。不要在收到新任务后继续读上批内存。宿主可以直接结束进程，持久化缓存不能依赖退出回调。

### 5. pack.py

只打包运行所需的文件。这里用存储模式保留可执行文件原样。额外依赖请显式加入白名单，不打包整个工作目录。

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

### 6. 构建和试装

在 **x64 Native Tools Command Prompt** 进入上述目录。只在编译成功后打包，避免误用旧的 EXE。`/MT` 用于本例静态链接 MSVC 运行库。不要直接双击 Worker，它要等宿主提供四个句柄。

~~~bat
cl /nologo /std:c++17 /EHsc /O2 /MT /utf-8 worker.cc /Fe:worker.exe && python pack.py
~~~

将生成的 **qx_intro.zip** 拖入 Blender 窗口，选择用户仓库并确认。打开「偏好设置 → 节点扩展」，确认来源后开启独立信任开关，勾选「基础示例」。刚启用时 PID 为 0。使用者无需编译器。不要把含文档的开发资料外层 ZIP 当作安装包。

| 在哪里操作 | 怎样连 | 成功信号 |
| --- | --- | --- |
| 立方体 → 几何节点 → 新建修改器 | Shift A → 基础示例 → 移动网格点。组输入 Geometry → Mesh，Moved → 组输出 Geometry | 默认局部 X 加 1，对象变换不变。Delta 改成 (0,0,2) 后改为 Z 加 2。按 M 还原，取消静音恢复 |
| 合成器 → 新建合成节点组 | Shift A → 基础示例 → 颜色工具 → 线性增益。Result 接组输出，Image 先留空，渲染 | 默认输入 (0.25,0.125,0,1) 得 (0.5,0.25,0,1)。节点显示单值警告，仍有结果。数值以场景线性像素为准 |
| 同一合成器 | 把图像节点的 Image 接入，Factor 设为 2，重新渲染 | RGB 翻倍，Alpha 不变。单值警告消失。改变像素后重新求值，同一会话两类节点应复用 PID |

### 7. 从 Python 使用已安装节点

打开几何或合成节点组后，在 Python 控制台执行。调用 `api.new` 时在当前文件里新建节点，先把组名改成实际名称。创建后仍需连到有效输出。脚本可按 `socket.identifier` 找端口，不依赖翻译、用户重命名或可变顺序。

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

在合成节点组中使用 `api.new(tree, key, "gain")`。编辑后让 Blender 正常求值，再调用 `api.status(key)`。查询本身不触发计算。`api.cancel(key)` 放弃包的当前请求，不能撤销已提交的结果。渲染机要在自己的用户配置中预先授权并启用，保存偏好。`--factory-startup` 启动的新配置默认未授权。不要让插件自己修改权限。

## 从示例改成自己的包

### 先确定数据入口

| 需要什么 | 选择 | 实现时要做什么 |
| --- | --- | --- |
| 顶点位置、点权重、任意数量的已支持标量或向量端口 | 几何 `schema`，操作码 8 | 以第一份直接 Mesh 为执行域。把 `delta` 改为 FIELD 时，第二项从一个 Vec3 变为 N 个 Vec3，参数长度改为 12N，shape=2，循环读 `arg[3*i+c]` |
| 读取多域命名属性、选区、参考列或 Text | [MeshBatch](qcycles_external_node_sdk_contract.md#meshbatch-域)，操作码 5 | 专用模板给出声明和数据接口。具体语言、编译器、错误定位由 Worker 实现。只想使用现有运算语言可直接装 Wrangle |
| 图像、遮罩、矢量、单值和多个结果 | 合成 `schema`，操作码 8 或 9 | 遮罩用 Float，方向用 Vector。只对 Color 做颜色语义处理。所有图像在同一操作域内。见下文按需输出 |
| 固定的单图或六路输入布局 | `color` 或 `layers` | 按各自专用操作码解码，不能把专用模板负载当 SocketPlane 表。下方另有完整的 color 声明 |
| 同包内部传递不透明求解状态 | 几何 `NodeSocketBundle` 与 `private_bundle_v1` | 传只读 Ticket，Worker 自己保管内容、监测释放事件。只支持同包直接连接，类型错或缺包时保留无效线。见[私有连线](qcycles_external_node_sdk_contract.md#私有连线-private_bundle_v1) |
| 停在当前帧交互求解 | `preview` 和 `mesh_preview_v1` | 加入显式启动、目标检查和停止流程。同一 tick 重复读取不可推进。历史状态由包负责。见[求解与工具](qcycles_external_node_sdk_contract.md#求解与工具) |
| 新拓扑、外部延迟 Field、任意 ID、合成私有类型、跨进程显存共享 | 按宿主实际能力选择 | 新拓扑参考 1.21 和 1.22 的可变输出。对尚未支持的类型，先评估原生节点预处理或显式转换。扩展传输仍需宿主适配、能力协商和回归，仅修改 JSON 无法获得新能力 |

### 自定义每个节点的悬停说明

基础示例省略可选说明。在支持 `node_description_v1` 的宿主中，将该名称加入 register 的 required 集合。在 `gain` 节点对象中添加 `"description":"Scale linear RGB while preserving alpha"`，并在 `translations.zh_HANS` 下添加 `"description:gain":"调整线性 RGB 增益，保留透明度"`。重新打包安装。分别悬停节点标题和 Shift A 中的菜单项，切换工具提示翻译核对中英文。不同算法应说明输入条件、实际作用和输出，具体错误保留给运行时诊断。参阅[节点说明](qcycles_external_node_sdk_contract.md#节点说明)。

### 改包名、添加效果、更新版本

1. 复制示例到新目录。同步修改 TOML 和 JSON 的 ID、Worker 的 `qx_intro@0.1.0` 以及测试脚本中的 key。`pack.py` 自动使用新的 ID 命名 ZIP。改菜单名、简介或标题时同步改翻译键，删掉已不存在的原文。端口名暂不能加入包词表。
2. 为每个新效果追加一项 `nodes`。例如再加一个亮度算法，可以复制 `gain` 的整项，给它新 ID 和标题，在 Worker 里明确允许这个 ID 并分派对应算法。若只想发布几何节点，可删除合成声明、对应译文、能力要求和 Worker 分派。不要让未知 ID 落入默认算法。
3. 声明顺序变动时同步更改 Worker 的表校验。若要新增参数，按它的原生类型提供输入、默认值、稳定 ID 和实际字节数。不要自行从 .blend 解析参数。程序使用 `node.source` 绑定真正的 Text。自定义私有缓存使用独立版本及输入指纹，避免同包两个实例共享可变状态。
4. 从干净目录构建、检查 ZIP 白名单，先在用户仓库测试再分发。更新时停止预览、渲染和烘焙，保留旧 ZIP 和工程副本，再拖入新 ZIP 确认替换。遵守[工程身份规则](qcycles_external_node_sdk_contract.md#安装版本与工程身份)。禁用只停止使用，卸载移除安装。包外缓存和共享库须另行说明，禁止将用户资源作为卸载清理目标。

### 给原生输入设置软范围

在扩展入口的 `required` 里加入 `"socket_ui_v1"`。下列片段分别用于几何点权重、几何偏移和合成遮罩。FIELD 需要同节点的几何输入。为已有输入加提示时保留其原 ID、名称、结构和默认值。

~~~json
[
  {"id":"weight","name":"Weight","type":"NodeSocketFloat","structure":"FIELD","default":1,"subtype":"FACTOR"},
  {"id":"offset","name":"Offset","type":"NodeSocketVector","structure":"SINGLE","subtype":"TRANSLATION","soft_min":-10,"soft_max":10},
  {"id":"mask","name":"Mask","type":"NodeSocketFloat","structure":"DYNAMIC","default":1,"subtype":"FACTOR"}
]
~~~

在几何编辑器拖动权重，通常会停在 0 和 1。手输 1.25 或接入权重为 2 的命名属性，Worker 应收到原值。合成器可用同一方法测试遮罩。若需显示单位，先确认现有参数的存储单位。完整选项见[数值输入界面](qcycles_external_node_sdk_contract.md#数值输入界面)。

### 多输入和按需输出

以合成遮罩混合为例。以下端口片段替换示例 `gain` 的 `inputs` 和 `outputs`，需要同步实现新的 Worker 分派，不能直接使用上面的三端口 EXE。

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

- 表始终是 5 × 72 = 360 字节。A 是 8×8 图，B 和 Mask 是单值时，A 从 360 开始占 1024 字节，B 从 1384 开始占 16，Mask 从 1400 开始占 4。按每个输入自己的 shape 选取行号，单值读取第 0 行，图像读取当前像素。不要复制常量铺满整张图。
- 对每个像素算 `w = clamp(mask, 0, 1)`。请求 Mix 时按四个预乘分量算 `a + (b - a) * w`。请求 Weight 时写 w。这里用 DYNAMIC 表示 Weight 随操作域变化，即使 w 恰好处处相同，也要写满。
- 仅 Mix 被使用时，Weight 的 access 为 0，Reply.bytes=1024。仅 Weight 被使用时，Weight 从输出偏移 0 开始，Reply.bytes=256。两者都请求时，Weight 从 1024 开始，合计 1280 字节。输出只要一项有错就整批失败。所有输入为单值时两路输出也都是单值。

### 接入自己的 DLL、GPU 或辅助进程

**包内依赖**　把获准分发的库放在 `runtime/`，例如在 `pack.py` 的 `with zipfile.ZipFile` 之前增加 `files.append("runtime/solver.dll")`，需要的二级依赖和许可文件一并列出。保持 `dependencies` 为空对象。Worker 用自身 EXE 的绝对目录解析文件。Windows 可在 Worker 内用 `GetModuleFileNameW` 取路径，`LoadLibraryExW` 指定绝对文件和受限搜索目录，检查架构、导出符号和版本。要向用户报告缺库细节，可按请求延迟加载，失败回传 `ComputationFailed` 与 `Missing solver runtime`，并加入 `diagnostic:Missing solver runtime` 译文。若程序在入口前就因静态依赖缺失退出，只能观察到启动或退出错误。

**共享依赖**　如需用户单独安装，声明 `"dependencies":{"solver":"2.1.0"}`。例如先准备 `NodeDeps\solver\2.1.0\solver.dll`，在包含 NodeDeps 的目录中运行 PowerShell 命令 `$env:QCYCLES_NODE_DEPS = (Resolve-Path .\NodeDeps).Path`，再从该窗口启动 Blender。宿主只预检目录，Worker 从 argv[5] 获取根，拼接固定相对路径并检查文件。不要把依赖写进 Blender 的 PATH，也不要从工程选择要执行的 DLL。

**计算设备**　合成节点只做 GPU 时声明 `"compute":"gpu"`，实现操作码 9。只有具备等价 CPU 实现时才用 `prefer_gpu` 并同时实现 8 和 9。`gpu_compositor` 只控制 Blender 使用 GPU 时是否允许主存暂存。Worker 自己选择设备、分配显存、上传、执行、同步、读回并处理错误。几何 schema 没有 compute 字段，Worker 内部可自行使用设备，仍按操作码 8 的主存协议交付结果。显存不足回传 `GpuOom`。不得假设设备和宿主相同。

**辅助程序和内存**　需要一个包内辅助进程时可加 `"max_children":1` 并检查 `worker_children_v1`。主 Worker 收发宿主消息，辅助程序只接收本包数据。`"worker_memory_mb":8192` 允许整个进程组按需使用至多 8 GiB 系统提交量。批次暂存受 `budget_mb` 和宿主总预算另行约束。大图先算最坏情况下同时请求的全部输出，再核对实际峰值。详见[容量与策略](qcycles_external_node_sdk_contract.md#容量与策略)。

### 几何节点的交互式模拟

**把交互写入和单步解算分成两个节点。** 两者都可以放在原生模拟区内。用独立空物体或可编辑的 Gizmo 输入控制目标，当前值直接送入区内，每步都能读到变化。SDK 的动态 Gizmo 放在修改器顶层节点树中，只写可编辑的控制量，避免直接修改求值结果或模拟缓存。

~~~text
当前控制器 → 交互写入（约束、加速度或源项） ─┐
模拟输入 → 上一步状态、Delta Time ──────────┴→ 单步解算 → 模拟输出
~~~

需要直接修正解算结果时，也可以接成「单步解算 → 交互写入 → 模拟输出」。改位置时同步处理速度、约束和碰撞，避免松手后弹飞。只影响外观的变形放在模拟输出之后。

| 交互 | 推荐接法 | 边界 |
| --- | --- | --- |
| 抓布料 | 按下时锁定唯一整数点 `id`，保留抓取偏移。复制 XPBD 布料组，在单步节点的控制网格分支用「设置位置」移动抓取点。把抓取掩码与原有「固定」取并集，松开时只解除抓取 | 保留初始位置 `qxp_rest`。当前 XPBD 组要求拓扑和点序不变。支持撕裂的解算器需为拆分点分配新 ID，指定继承抓取的一侧或松手 |
| 推动水流 | 在 SPH 的 `Acceleration` 接入重力与局部风力加速度之和。用「位置」到空物体的距离逐步重算权重，球移到哪里就推动哪里的粒子 | 在粒子上计算，液面在区外重建。重建后的网格顶点没有稳定的跨帧身份 |
| 拨开雾气、拖动火把 | 移动笔刷向气体解算器提供速度，按住时注入烟雾密度或燃料与热量，松开后让已有烟火继续演化 | 这是插件设计建议。Grid 接口能读写场，编辑已有活动值不能激活空白区域。扩展活动区、输运和燃烧需插件实现 |

**录制与回放**　在统一的局部坐标系中记录控制器轨迹，另存目标 ID 和启停时间。Gizmo 事件只供临时交互，不会自动录制。每个子步按「注入速率 × 子步秒数」计算注入量，初始化步长为零时不推进。同帧刷新时，重算应从上一次提交的起始状态出发。正式渲染前从有效起点顺播并烘焙，修改输入后先释放受影响的烘焙。

**实测范围**　在 24 fps 下用关键帧驱动空物体，XPBD 布料中心点跟到 0.08 m，解除固定后下落。把半径 0.3 m 的力场从一个 SPH 粒子移到另一个，前者保持速度，后者开始加速。两项都是后台节点测试，未验证鼠标拖动或烟火解算。

### 实时视口合成与插件缓存

**合成器 SDK 主要面向后期制作，不保证实时视口帧率。** 重型节点可能在转动视图时造成卡顿。即使插件在 GPU 上运行，整幅图像的读回、进程间传输和同步仍可能占用每次重绘的大部分时间。交互时可关闭视口合成，或用下文的轻量分支预览。保留完整分支供最终渲染，不能用上一帧结果顶替当前请求。

旋转视图、调整相机或收到 Cycles 的渐进采样更新，都可能在时间线停在同一帧时再次触发合成。一次采样不一定对应一次重绘。**插件作者负责按需计算和管理自己的缓存。** 同一帧的上游像素可能已经变化，静态图形也可能反复收到相同请求。不要按帧号去重，也不要为每次重绘排队启动新任务。

**读取视口设置**　在扩展的 Blender 主线程界面代码中检查各个窗口。布局名和区域下标会随工作区变化，使用当前活动空间读取 `shading.use_compositor`。Worker 不调用 bpy。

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

`DISABLED` 关闭，`CAMERA` 仅在相机视图启用，`ALWAYS` 允许在相机外启用。实际执行还取决于着色模式、场景合成效果和所需输出。可据此显示成本提示或提供预览选项。多个视口可以有不同设置，不能因为某个窗口开启了合成就降低所有请求的质量。

**让原生合成器跳过高成本分支**　如果效果允许简化预览，可在节点组中将「是否为视图」(Is Viewport，`GeometryNodeIsViewport`) 直接接到「切换」(Switch，`GeometryNodeSwitch`) 的条件输入。图像使用颜色类型，True 接原图或轻量效果，False 接完整效果，输出接组输出。只要活动 Viewer 等其他节点没有请求完整分支，视口就能跳过该分支和对应的 Worker 传输。正式渲染走完整分支。请在插件界面说明预览差异。

若两条路径都需要插件，可将同一布尔值接入插件声明的 `NodeSocketBool` 单值输入（`typed_inputs_v1`），并把质量模式纳入缓存键。仅在 Worker 内降低计算精度，仍需支付输入和输出的传输成本。

**按依赖复用**　例如把静态矢量图层与渲染图分开生成，最后用原生 Alpha Over 叠加。采样更新时只要图层自身的输入不变，插件就可以复用已缓存的图层，仍用最新的渲染图合成。

| 计算内容 | 复用条件与失效方式 |
| --- | --- |
| 曲线、文字、图形 | 按实际读取的曲线点、控制柄、字体资源、求值参数、画布尺寸与原点等建立键。只需轮廓时可先缓存轮廓，颜色变化只重做着色 |
| 依赖上游图像的滤镜 | 同帧、同尺寸、同一映射都不能证明像素未变。无法可靠确认输入内容相同时，重新处理当前图像，只复用核函数、查找表等与像素无关的数据 |
| 动画、多帧和多输出 | 纳入实际使用的时间样本、视图、数据域、质量和输出需求。任一依赖改变就重算受影响部分。跳帧、回退、撤销或重开后也要检查，缺帧或失败不能用旧图顶替 |

缓存只保留插件自有数据，不跨请求持有宿主映射、指针或过期令牌。按内存和显存分别限制容量，优先淘汰无人使用且可重算的条目。取消或失败时丢弃未完成结果，Worker 重启后应能从有效输入重建。即使缓存命中，也要完整写回当次请求的输出。Worker 内部复用仍可能产生整幅图像的读回、打包、校验和上传成本。

**交付前验证**　固定帧号旋转视图并等待采样更新，再改曲线、上游像素和分辨率。比较冷缓存与热缓存的结果，检查 F12 和后台渲染不会使用预览图。单独测试一个节点，对比 `bpy.qcycles_nodes.status(key)` 中 `requests`、`input_bytes_total`、`output_bytes_total` 的增量和重绘耗时。这些是包级计数，`input_hits` 仅表示输入映射复用。要判断算法是否重算，请在插件内另计缓存命中和实际计算次数。

### 排查与交付

先看节点上的原生警告或错误详情，再核对 `api.status(key)` 的 message、shape、width、height、backend、requests 和 generation。同包其他节点可能覆盖最近一条包级消息。不要把输入错误、设备分配失败和进程退出混为一类。

| 现象 | 下一步 |
| --- | --- |
| 能安装，不能启用 | 查看独立信任和逐包选择，打印 PROTOCOL 与 FEATURES。检查系统架构、两个清单 ID、包根文件、JSON 未知字段和译文原文。先排除普通 Blender 不支持 |
| 已启用但没有节点或请求数不变 | 核对编辑器类型、包子菜单、注册键、实际输出连接、静音状态和修改器可见性。静态登记及无需求路径不会启动进程 |
| 视口转动卡顿或同帧重复请求 | 按[实时视口合成与插件缓存](#实时视口合成与插件缓存)检查分支需求、画布大小和每次传输量 |
| 视口直连时报 `HOST_GPU_INPUT_LAYOUT` | 检查宿主纹理的格式、尺寸和读回权限。视口颜色纹理可能未声明允许主机读回。若请求计数未增加，先对比原生合成中间结果与直连输入，检查宿主派发前的限制 |
| LAUNCH_FAILED、WORKER_EXIT、BAD_HELLO | 检查 EXE、启动时隐式 DLL、Job 内存、四个参数和包键。首个 Hello 不处理图像或几何，回显身份，布局填零 |
| EXPECTED_SINGLE 或 Worker 自报形状不符 | 分开检查原图是否接入、参数是不是单值、1×1 是否纹理。对允许透传的情况写完整输出，再回传警告 |
| BAD_OUTPUT_LAYOUT、NON_FINITE、OUTPUT_OVERRUN | 复算每个请求输出长度、单位、偏移和末行范围，确认未漏写、无 NaN 或 Inf。不要把保护区算进 bytes |
| BUDGET_EXCEEDED、CPU_OOM、GPU_OOM | 分别检查宿主暂存、Worker 系统提交量和设备可用显存。先缩小测试数据定位，增大一项预算不会扩大另两项 |
| 重新安装后旧节点仍为占位 | 比对 `qx_package`、`qx_effect`、声明快照和端口。恢复对应 ZIP 验证旧工程，避免手改保存字段强行匹配 |

交付前至少检查一次独立用户配置的首次安装、关闭信任、正常求值、静音、未使用输出、保存重开、禁用再启用、卸载重装、受控错误及下一次恢复。几何检查输入未改、UV 和命名属性保留。合成检查单值、1×1 图像、负值、HDR、Alpha、实际目标分辨率及失败时已有输出不被覆盖。在说明中写明支持的平台、运行库、设备、限制、回退、缓存位置、安装和删除步骤。生产发布另看下方故障与压力矩阵。

### 何时需要对照源码

普通包开发不需要阅读 Blender 实现。下表供排查宿主行为、编写新适配器或复现专用参考包使用。路径相对于 SDK 分支根目录。

| 需求 | 文件和定位符 |
| --- | --- |
| 检查当前版本对某个字段的实际接受条件 | `scripts/modules/bpy/qcycles_nodes.py` 的 `register_node_module`、`_schema`、`_translations`、`new`。下划线函数是内部实现，插件不要调用 |
| 其他语言核对二进制布局或维护协议 | `source/blender/nodes/QX_wire.hh` 的 `Task`、`Reply`、`SocketPlane`、`Ticket`、`MeshSchema` |
| 扩展现有声明或定位进程、代次、映射和设备重试 | `source/blender/nodes/intern/qx_worker.cc` 的 `parse_schema`、`Plan::add`、`Child::launch`、`exchange_task`、`attempt` |
| 新增几何域、属性保护、私有令牌 | `source/blender/nodes/geometry/nodes/node_geo_qx_external.cc` 的 `execute_schema`、`parse_bindings`、`allowed_attribute`、`PrivateItem` |
| 变更合成域、主机 GPU 暂存或传输类型 | `source/blender/nodes/composite/nodes/node_composite_qx_external.cc` 的 `ExternalOperation::plan_schema`、`execute_schema`、`read_image`、`upload_image` |
| 复现专用示例、私有引用或语言实现 | `tests/qcycles_nodes/build_packages.py` 的 `schema_nodes`、`build`，`tests/qcycles_nodes/worker.cc` 的 `process_sockets`、`wmain`，`tools/qcycles_nodes/wrangle.hh`。测试故障分支不能用于生产 |
| 修改节点管理页、卸载确认或拖入测试 | `scripts/startup/bl_ui/space_userpref.py` 的 `USERPREF_PT_qcycles_nodes`，`scripts/addons_core/bl_pkg/bl_extension_ops.py` 的 `EXTENSIONS_OT_package_uninstall`，`tests/qcycles_nodes/test_drop.py` 的 `steps` |

### 原生合成节点「采样曲线」

打开开发包的 `Sample-Curve.blend` 就能播放，也可以在本分支合成器按 Shift A → 输入 → 采样曲线。无需安装 ZIP 或打开节点扩展信任。节点引用一个原生曲线物体，物体数据中只能有一条二维贝塞尔样条，允许多个控制点。

1. 在节点中点新建，得到一个含三个自动手柄锚点的曲线物体，或选择已有曲线物体。新建物体会链接到场景集合，默认不参与画面渲染。可在大纲视图选中它，进入 3D 编辑模式，用原生操作增删点或按 V 设置手柄类型，退出编辑模式后继续合成。多个节点能引用同一物体，多个物体也可共用同一个 Curve 数据块。
2. 把原图接到变换，把节点 X、Y 接变换的 X、Y。将变换接到查看器和组输出。局部 XY 从物体原点量起，应用物体世界矩阵（含父级）后取 XY。世界 (0, 0) 对应画面中心，右为正 X，上为正 Y。物体向右移动 30 个单位，结果向右移 30 像素。旋转和非均匀缩放也会影响弧长。图像分辨率改变不会缩放已有坐标。采样不经过相机或几何修改器。
3. 选中采样曲线，开启节点上的操控器图标。打开合成背景，或在同一窗口的图像编辑器选择查看器图像。开启编辑器的操控器和活动节点显示。拖动白色锚点或两侧彩色控制柄，直接修改物体的曲线数据。自动柄拖动后转为对齐，矢量柄拖动后该侧转为自由。Esc 取消，Ctrl Z 撤销。物体的 XY 投影压扁到不可逆时无法拖动，恢复缩放或调整旋转后再试。导线只显示在编辑器中。
4. 选「系数」，首尾帧分别插入 0、1。线性插值可得到近似匀速运动，默认贝塞尔关键帧会缓入缓出。选「长度」可直接指定沿线的像素距离。长度和系数分别保留数值与关键帧。
5. 需要方向时使用切向或法向向量。一个节点每次取一个位置。数据块有多条样条时应先拆开，节点不隐式选第一条。

以下片段假设已有合成树 `tree`、变换节点 `transform` 和二维贝塞尔曲线物体 `obj`。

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
# 按像素定位时改用 sample.mode = 'LENGTH' 和 sample.inputs["Length"]。
~~~

### 独立范例「李萨如轨迹」

此例仅用普通单值端口。无需原生路径、Curve 数据块或 `curve_2d_v1`。在节点扩展面板启用信任，拖入 `qx_trajectory.zip` 并启用程序化运动。打开 `Lissajous.blend`，或在全新空场景的文本编辑器运行 [example.py](../tools/qcycles_nodes/trajectory/example.py)。自己搭图时用 Shift A → 程序化运动 → 李萨如轨迹，连接 X、Y 的方式与前例相同。只运行示例脚本时才会建图。

- [声明](../tools/qcycles_nodes/trajectory/nodes.json)中进度为 Float，中心、振幅、周期数和相位为 Vector，结构均为 SINGLE。每轴计算 `中心 + 振幅 × sin(2π × (进度 × 周期数 + 相位度数 / 360))`。进度可以超出 0 至 1。默认进度 0.25 应得到 (260, 0, 0)。调整 Y 周期数或 X 相位可改变路径形状。
- [注册器](../tools/qcycles_nodes/trajectory/__init__.py)只做能力检查和注册。[Worker](../tools/qcycles_nodes/trajectory/worker.cc)在八个描述符后读取 13 个 float，按需返回位置或独立 X、Y，图像不进入 Worker。可换掉公式复用布局。更改端口时同步更新描述符顺序、ID、类型和校验。
- Windows x64 下保留开发包目录结构，在 x64 Native Tools 命令提示符从根目录运行 `python tools/qcycles_nodes/trajectory/build.py`。两个运动范例都用 [example_worker.hh](../tools/qcycles_nodes/example_worker.hh) 处理进程入口、握手、映射和响应。编译时还需要 `source/blender/nodes/QX_wire.hh`。只拖入生成的安装 ZIP。
- 在下文 PowerShell 回归示例中，把 `.path2d-test`、`test_path2d.py`、`qx_path2d.zip` 分别换成 `.sample-curve-test`、`test_sample_curve.py`、`qx_trajectory.zip`，即可先以关闭信任的出厂配置测试原生采样，再安装程序化范例验证传输、保存及恢复。

### 运动图形包与原生二维曲线

这个例子展示如何让一份 Blender 数据同时服务节点、编辑器和独立进程。用同一个 Curve ID 编辑五个锚点，路径节点始终只有一个。图像直接经过 Blender 的 Transform，Worker 不需要读取任何像素。

1. 确认 `"curve_2d_v1" in bpy.qcycles_nodes.FEATURES`。用 x64 Native Tools 命令提示符在 [path2d 示例目录](../tools/qcycles_nodes/path2d/example.py)运行 `python build.py`，或用开发包附的 `qx_path2d.zip`。把这个安装 ZIP 拖入 Blender，确认安装并在节点扩展中启用信任与运动图形。
2. 在空场景的文本编辑器中打开并运行 `example.py`，或打开随附的示例工程。脚本只需运行一次。它创建原生 Curve、网格底图、标记图、节点树和进度动画，不注册定时器或绘制回调。仅安装插件不会自动向场景写入这些数据。
3. 自己搭图时，在合成器按 Shift A → 运动图形 → 贝塞尔路径（扩展）。选中节点，用曲线选择器指定一条含至少两个点的二维贝塞尔样条。将 X 和 Y 分别接到原生变换的同名输入。位置是单个三维向量，Z 为零。原生变换在这个版本用两个独立的像素输入。
4. 接查看器，开启合成背景、操控器和活动节点显示，点击路径节点上的操控器图标。也可保留合成编辑器，在旁边的图像编辑器打开查看器图像并开启活动节点操控器。保持路径节点为活动节点。拖动白色锚点或两侧控制柄，Esc 取消，Ctrl Z 撤销。点击图标隐藏导线，轨迹和锚点不会写进输出图像。
5. 播放第 1 至 97 帧，或直接为进度插入关键帧。进度先夹到 0 至 1。开放曲线有 N−1 段，闭合曲线有 N 段。每段分配相同参数区间，故路径速度取决于手柄与段长。如需按弧长定位可直接选用上面的原生采样曲线。

**只用 bpy 创建和复用原生数据**　以下代码可放在已有合成节点树 `tree` 的脚本中。给第二个节点的 `curve` 属性赋同一数据块即可共享。要分开编辑，用 `node.curve.copy()`。两个节点的进度、操控器开关和动画仍可独立设置。

~~~python
import bpy

curve = bpy.data.curves.new("Flight", "CURVE")
curve.dimensions = "2D"
spline = curve.splines.new("BEZIER")
spline.bezier_points.add(2)  # 新建时已有一点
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

**操作边界**　画面中心对应 (0, 0)，正 X 向右、正 Y 向上，单位为 Viewer 像素。此示例不反算节点之后的裁剪、缩放或旋转。Viewer 操控器负责移动已有锚点。增删点、手柄模式和拓扑继续用原生曲线编辑或 bpy。需要在三维视图编辑时，可用 `obj = bpy.data.objects.new("Flight", node.curve)` 和 `bpy.context.collection.objects.link(obj)` 把这份数据挂到对象上，编辑完成后退出编辑模式。对象变换和修改器不改变这里读取的局部坐标。共享引用会一起更新。

**曲线形态键**　要让运动路径本身随时间变形，先检查 `"curve_shape_keys_v1" in bpy.qcycles_nodes.FEATURES`。在共享曲线物体上创建 Basis 和目标形态键，调整目标的锚点与手柄，给相对权重或绝对求值时间打关键帧。扩展路径接收局部坐标，采样曲线节点还会应用物体变换。多个形态键共用拓扑，增删点后须保持各键的顶点对应。原生 Viewer 在有形态键时保持编辑保护。可参考[手柄动画与拓扑保护](../tests/qcycles_nodes/test_path2d.py)和[绝对形态键与物体动画](../tests/qcycles_nodes/test_sample_curve.py)。

**开发边界**　查看[声明](../tools/qcycles_nodes/path2d/nodes.json)、[注册器](../tools/qcycles_nodes/path2d/__init__.py)和[独立 Worker](../tools/qcycles_nodes/path2d/worker.cc)。数据布局见[曲线快照](qcycles_external_node_sdk_contract.md#二维曲线快照)。每段取当前锚点 A、它的右手柄 B、下一点的左手柄 C 和下一锚点 D。令 s = 1 − t，使用双精度计算 s³A + 3s²tB + 3st²C + t³D，最后输出 float32。显示细分只影响预览。仅添加类似效果时直接修改插件即可。需要新的 ID 种类、编辑器交互或传输形状时，才需扩展宿主的 `rna_nodetree.cc::def_bezier_path`、`compositor_gizmos.cc::active_path`、`qx_worker.cc::bezier_2d` 和 `node_composite_qx_external.cc::plan_schema`。

**回归方法**　自动化脚本 `tests/qcycles_nodes/test_path2d.py` 在隔离的出厂配置下运行。以下 PowerShell 示例从开发包根目录执行，变量 `$Blender` 指向包含本能力的主程序。在新的临时 PowerShell 会话中使用，完成后关闭该会话。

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

脚本覆盖端点、分段中点、闭合回绕、分辨率 1 与 64、坐标修改、单独请求各输出、动画、错误帧不落盘、禁用后重开再启用。预期打印 `PATH2D PASS`。另用窗口验证两个编辑器的拖动、图标开关、取消、撤销、重做、静音、已动画曲线和关闭信任。用 CPU 与 GPU 合成器各渲染第 1、49、97 帧，标记中心相对于画面中心应为 (−296, −96)、(0, 0)、(290, 92)。检查导线没有写入 EXR。此例 Worker 始终用 CPU，GPU 合成器只消费单值。此测试不覆盖 Worker 设备分配或显存不足。

### 批量创建原生几何操控器

[示例包](../tools/qcycles_nodes/controls/nodes.json)在原始网格的每个点上声明一个移动圆环，再用一个向量输入控制三轴中心，三个标量输入控制范围、方向和高度。[独立 Worker](../tools/qcycles_nodes/controls/worker.cc)计算高度衰减，下游使用原生 Instance on Points。示例需同时支持 `dynamic_gizmo_v1` 与 `gizmo_interaction_v1`。点树脚小圈可展开原生三轴。Shift 单击切换多选，点空白收起。点击中心圆环可切换附属的范围、旋转与高度工具。

本例按物体管理显示，复用宿主对活动物体的筛选。选中 Grove 时可在视口直接编辑树木，取消选择 Grove 或切换到其他活动物体后，Grove 的整组控件隐藏。仅取消选择 Scatter 节点仍能编辑树木。点空白收起三轴与取消选择物体是两个操作。

按[显示约定](qcycles_external_node_sdk_contract.md#插件的-gizmo-显示责任)，若改用插件一键开关，可让 tree、field、extent、direction、height 五项都声明 `"enable":"show_handles"`，并在同一节点提供未连线的 SINGLE Float 输入 `show_handles`。插件面板按钮一次把该值切换到 0 或 1。验证关闭后连已展开的工具也无法拾取，其他插件的控件和几何结果保持不变。

Windows x64 Native Tools 终端在仓库根目录执行下面的命令，替换 Blender 路径。示例创建工厂配置的临时会话，请勿在已有工程直接运行 example.py。

```powershell
python tools/qcycles_nodes/controls/build.py .
python tools/qcycles_nodes/controls/launch.py --blender <blender.exe> --zip qx_controls.zip
python tools/qcycles_nodes/controls/launch.py --blender <blender.exe> --zip qx_controls.zip --test
python tools/qcycles_nodes/controls/launch.py --blender <blender.exe> --zip qx_controls.zip --test-undo
```

[界面测试](../tests/qcycles_nodes/test_dynamic_gizmos.py)用真实窗口事件拖动树旁圆环、中心圆环、三轴、方头杆、旋转环和单轴箭头。核对另七棵树不动、撤销重做、保存重开、三轮重复区、4,225 个点中仅 ID 4224 变化、命名属性和可见性。密集测试将目标点与其余点错开，未评估重叠控件的挑选精度。最后故意传空 Mesh 并关闭扩展信任，预期出现两条修改器回滚提示。单独的 --test-undo 进程模拟 Ctrl+Z 和 Ctrl+Shift+Z，逐步核对网格、节点值和求值结果，覆盖取消、删除物体后恢复和重绑。行为与限制详见[控件契约](qcycles_external_node_sdk_contract.md#动态视口操控器)。

可选的[高负载 IPR 回归](../tests/qcycles_nodes/test_gizmo_ipr.py)需要带 DLSS RR 视口读回探针的 QCycles、支持 OptiX 的设备和可用的 DLSS 驱动。使用临时工厂配置、合成场景和真实窗口事件。以下两种负载分别运行。请先确认机器有足够的空闲内存和显存。

```powershell
python tools/qcycles_nodes/controls/launch.py --blender <blender.exe> --zip qx_controls.zip --test-ipr
$env:QX_IPR_DISTINCT = '1'
$env:QX_IPR_OBJECTS = '8192'
python tools/qcycles_nodes/controls/launch.py --blender <blender.exe> --zip qx_controls.zip --test-ipr
```

默认 128×128 个原生点手柄，2048×2048 面网格和 1024 个共享网格的额外物体。可用 QX_IPR_SIDE、QX_IPR_GRID、QX_IPR_OBJECTS 改变规模。QX_IPR_DISTINCT=1 时改用独立网格数据块，停用大平面作为光源的采样，单独考察大量网格的负担。两种负载不作等量性能对比。手柄全部显示，单独移开被测试的点以免遮挡。密集区的点选精度不在验收范围。

在两个视图层间切换，分别检查红蓝表面。连续快速发出切换请求后只验最终层。日志要有 OptiX 设备、DLSS RR progressive 与 realtime 成功记录，逐轮检查 64 样本的渐进重建 RGBA 尺寸、有限值与主色。测试在 IPR 中拖动、撤销、重做、取消和重启预览。以 Blender 退出码、日志和实际几何共同判断。计时包含依赖图同步、GPU 读回与测试轮询，并非渲染帧率。此用例不测试单独的 DLSS 5 NR 合成节点。

### 在原生界面控制 Gizmo

1. 安装 qx_schema.zip。在几何编辑器中添加 Blend Points，接入同点序的两份网格。将一个原生 Value 同时连接到 Strength 和 Linear Gizmo 的 Value。用 Join Geometry 合并 Moved 与 Linear Gizmo 的 Transform，再接组输出。选中 Value 或固定其输出插槽的操控器。在 3D 视图的操控器弹出面板中打开总开关和活动修改器。保持对应节点编辑器打开。拖动箭头时 Blender 修改 Value，再由常规节点树重新求值。
2. 合成编辑器中添加 Blend Planes。将图像接到 Foreground，将 Mix、Flow 分别接到原生 Displace 的 Image、Displacement。结果连接 Viewer 和组输出。设 Strength 为 0，选中 Blend Planes 并打开背景图、操控器和活动节点开关。拖动十字更新 Horizontal、Vertical。Flow 在图像域上是逐像素向量，即使全图数值相同也不等于 Translate 所需的两个单值。
3. 关闭任一相应开关即可隐藏。合成使用活动节点可见性，几何使用原生选择和插槽固定。只有可编辑、未链接、未受动画控制的轴可写。Worker 无权写 RNA 或绘制界面。

### 声明合成设备与包菜单

下面的 nodes.json 片段是一个完整的合成包声明。对应的扩展清单必须使用 qx_image，包内需提供 worker.exe。每个包只有一个受宿主管理的菜单根，节点可选择相对路径。插件不向 Shift A 直接插入操作符。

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

此例是独立的专用模板包，需实现操作码 3 和 4，不能用前文的 `qx_intro` Worker。注册前检查 `color` 在 `api.TEMPLATES` 中，并检查 `label_translations_v1`、`color_device_v1`、`translate_v1`。可选词表的格式、上下文及限制见[显示文字与翻译](qcycles_external_node_sdk_contract.md#显示文字与翻译)。即使界面显示「增益」，仍使用 bpy.qcycles_nodes.new(tree, "qx_image@0.1.0", "gain") 创建节点。参数通过原生 inputs["Factor"].default_value 编辑。用 packages() 查看启用的描述，status("qx_image@0.1.0") 核对实际尺寸、单值与图像形状、传输字节和 GPU 暂存。跨插件只连接原生端口。需要私有缓存的算法在 Worker 中实现版本校验、持久化、回滚和清理。

## 入门示例实测

Windows x64、Blender 5.3.1、MSVC 2022。直接从本页五个代码块提取文件并使用配套头文件构建。隔离配置下通过原生扩展安装操作符安装生成的 ZIP，注册时没有 Worker。立方体 8 点默认 X 加 1，修改为 Z 加 2 并插入关键帧后验证求值与静音。合成 CPU 全精度输出 8×8 RGBA 32 位 EXR，逐像素检查单值警告、图像输入清除警告、预乘 Alpha 和大于 1 的结果。输入 (0.75,0.25,0.125,0.5) 得到 (1.5,0.5,0.25,0.5)。同包复用 PID，立方体和同尺寸 8×8 图像静音均不增加请求。禁用保留连线，重新启用后新代次恢复求值。

另测 1×1 图像接到 8×8 输出，启用节点时收到 Image，未触发单值警告，输出中一个像素为增益结果，其余透明。**已知未解决情况**　同一小图静音直通到 8×8 组输出时观察到异常像素，尚未定位原因。此组合不计入静音通过项。建议在需对比的路径上先将输入和输出对齐到相同画布尺寸。

上述测试只验证入门示例的 CPU 接入。原生拖入、卸载确认使用独立的测试包。以下矩阵列出项目目标，实际覆盖见后续各版本记录。

## V0 内部验收

| 范围 | 操作 | 必须观察 |
|---|---|---|
| 安装 | 标准 ZIP 安装、启用、禁用、更新、卸载、重装、重复 ID、坏路径、缺依赖、错误版本 | 同一插件状态，登记原子，禁用结束进程 |
| 翻译 | 切换简体中文、英语，重命名、禁用和重新启用。另测非法语言键、未知原文、路径、换行和超长译文 | 仅改变本包显示，保存值与菜单路径不变，其他包词表不受影响。坏声明无残留注册 |
| 非 QCycles | 官方 Blender 和协议不合宿主尝试启用 | 明确拒绝，无节点、子进程、算法加载或残留注册。普通扩展不受影响 |
| 持久化 | 原生 Add、编辑、关键帧、复制、节点组、多对象、Undo/Redo、缺包重开再存与恢复 | socket ID、顺序、链接、数值和真实 ID 引用保留 |
| 空载 | 原生几何回归、空工程、只注册 | 零 Worker，空载时间与原构建比较 |
| 隔离 | A 包两个内部节点，B 包独立故障注入，通过原生连线组合 | 同包同 PID，跨包不同 PID，宿主模块列表无包二进制及专用库 |
| 解算内存 | 旧包默认值、超 4 GiB 上限、父子共同超限、非法字段、批次暂存独立 | 值不截断、不预分配，超限回滚，另一包继续运行，新代次可恢复 |
| 包内辅助进程 | 缺省禁止、显式允许、超额、辅助进程中止、主 Worker 崩溃与空闲退出、挂起、取消、禁用 | 失败回滚、辅助进程句柄变为已退出、下一任务使用新代次、独立包继续计算 |
| 点运算 | 选择掩码、混合组件、UV、材质、命名及匿名属性、空输入 | 与原生 Set Position 等价，不隐式展开实例，不写参考几何 |
| 进程 | 崩溃、无响应、取消、迟到、连续崩溃、升级、退出、重启 | 有时限时按期限结束，无时限时验证独立取消，过期发布为零，进程和句柄可回收 |
| CPU OOM | 受控 Worker 进程内存限制下申请大于限额的空间，另测宿主预算拒绝、映射分配失败及整数加乘溢出 | 明确错误和恢复，不耗尽机器 |
| Worker GPU | 独立设备计算、模拟设备不足与不支持、受限设备堆真实 malloc 失败 | 只有声明等价回退才可尝试一次 CPU。仅严格 GPU 的失败不得写盘，重启后可用 |
| 宿主 GPU | 读回缓冲不足、读回缺失、输出纹理分配失败、上传不一致及校验读回缺失 | 无错误数据发布，无静默回退，保护旧文件，检查其他包 PID 和再次执行 |
| 非法访问 | 独立 Worker 内受保护页非法读、非法写、写只读输入 | 仅故障包退出，宿主及 A 包继续，输入不变 |
| 协议 | 错误 offset、size、stride、类型、权限、输出数量、generation、截断、坏版本、超长、溢出及非有限位置 | 拒绝整批，零部分提交 |
| 副作用 | 故障后检查旧结果、插件缓存、原始几何、工具、多对象、Simulation、Bake 和最终输出 | 成功帧先求值后渲染，失败帧零输出，Packed Bake 完整后发布，插件自己维护检查点 |

每项故障注入模拟真实普通 bug，不因有意制造而免测。每次记录错误、进程存活、原输入与已发布数据、支持路径的恢复重算、其他包结果和资源计数。不得用整机 RAM/VRAM 耗尽做实验。恶意系统攻击、整机资源耗尽和驱动崩溃超出普通进程隔离的保证。

## 首个用户包

自研 Wrangle 语法子集，公开文法、错误和与原版差异。用真实 Text ID 测试 Text Editor、bpy write/clear/from_string、替换、改名、共享、重开、撤销、禁用 Auto Run、编译缓存命中和代码变更。Point 位置与命名列读写，选择集、空值与坏类型，线程数变化时结果一致。用立方体区分 8 Point、6 Face、24 Corner 和一次 Detail。第二输入按同域、同索引读取，测试参考列只读、列顺序变化、编译缓存命中与整条修改器回滚。后续按需验证原生 Linear、Dial、Transform 对可编辑参数的反向绑定及撤销，拒绝只读或不安全写回。

## 性能与发布

记录机器、构建选项、样本数和冷启动、热 IPC、Worker 内核、映射、复制字节、端到端 P50/P95/P99、峰值 RAM、句柄和线程。10 万、100 万、容量允许时 1000 万点，与原生同算法、同选择对照。同包与跨包 1/10/100 节点链。通信次数随任务而非元素增长。记录交互事件延迟和最坏超时，长任务另走显式准备。目标 1000 次崩溃、100 次挂起、1 万次取消与坏协议、100 轮保存恢复、8 小时压力，无宿主崩溃或错误发布。小规模冒烟不得替代长期门槛。Windows x64 首先验证，其他平台逐一验收。跨帧、状态、OFX 和厂商库不阻塞几何基础版本。

## Windows x64 实施与复测

基础验证使用 Blender 5.3.1 Release 精简构建、VS 2022 和 Ninja，关闭 Cycles、Vulkan 和 Release 断言。包含 Cycles 的构建单独验证。以下仅覆盖 Windows x64。`run_windows.ps1` 使用独立配置目录、真实扩展 ZIP 和 Blender 后台命令。下文的拖入安装测试另需图形桌面。两种测试均使用隔离的用户扩展仓库。

在仓库根目录的 x64 Developer PowerShell 中，使用已经安装到 `build/install` 的新版本运行以下命令。

```powershell
python tests/qcycles_nodes/build_packages.py
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Threads 4 -Workbench -Stress -GPU
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Threads 4 -UHD -GPU
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Threads 4 -Layers -GPU
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Threads 4 -LayersHD -GPU
```

### 安装与中文界面

打包脚本将供用户安装的五个节点 ZIP 复制到 `build/qx/install/`。无需解压。上一级 `build/qx/` 还包含构建中间文件、开发样例 `qx_demo.zip` 和主动制造故障的 `qx_fault.zip`、`qx_layers_fault.zip`、`qx_schema_fault.zip`、`qx_private_fault.zip`。故障包只用于隔离测试。

| 安装包 | 编辑器 | Shift A 简体中文路径 | 英文路径 |
| --- | --- | --- | --- |
| `qx_wrangle.zip` | 几何节点 | QCycles 属性运算（Wrangle）→ 网格点属性运算 | QCycles Wrangle → Mesh Point Wrangle |
| `qx_image.zip` | 合成器 | QCycles 颜色 → 增益 | QCycles Color → Gain |
| `qx_layers.zip` | 合成器 | QCycles 图层 → 深度混合 | QCycles Layers → Depth Mix |
| `qx_schema.zip` | 几何及合成 | 插槽示例 → 混合网格点 / 混合图层 | Socket Examples → Blend Points / Blend Planes |
| `qx_private.zip` | 几何节点 | 私有数据示例 → 生成采样 / 读取采样 | Private Samples → Make Samples / Read Samples |

1. 将单个 ZIP 拖入 Blender 窗口，选择用户存储库并确认，或从「偏好设置 → 节点扩展 → 从磁盘安装」选择 ZIP。按 Esc 可取消。首次使用时「信任节点扩展」默认关闭，安装器即使勾选启用也只安装文件。
2. 在「偏好设置 → 节点扩展」查看名称、版本、作者与说明。确认来源后开启「信任节点扩展」，再勾选需要的包。启动插件会在主进程运行注册用 Python。启用后可查看节点路径、设备策略、依赖和进程状态。「管理插件」进入原生插件页，两处共用同一份选择。点击包名前的箭头展开或收起，不影响勾选。空工程中刚启用的包显示空闲，首次求值才启动 Worker。
3. 如需中文显示，在「偏好设置 → 界面」将语言切换至简体中文（`zh_HANS`），开启「界面」和「工具提示」翻译。如需新建节点的名称也用中文，另开启「新建数据」翻译。名称在创建时确定，画布标题随界面语言切换，侧栏的自定义标签保留可编辑原文。进入相应编辑器，打开节点树，从 Shift A 下方选择包菜单。例如反转节点位于「QCycles 颜色 → 通道 → RGB → 反转 RGB」。下文以英文原名描述端口和菜单。未发布的旧点节点已移除，请用当前包的网格点属性运算。
4. **节点信任适用于当前用户配置打开的所有文件。** 无需勾选文件的「可信任源」。关闭总开关后，已选包暂停并保留勾选，可取消单个勾选。重新开启时只恢复仍被选中的包，交互预览须手动重启。处理陌生工程前请关闭节点信任，尤其是可能包含 Text 程序的工程。
5. 在包名右侧点击「卸载」，核对名称和包 ID 后确认，或按 Esc 取消。即使关闭信任、未启用或收起详情，也可卸载用户安装的第三方包。系统仓库只读。只想暂停使用时取消勾选即可。卸载后工程保留缺包节点和连线，重新安装匹配的版本并启用后可恢复求值。

### 1.15 卸载、插件诊断与折叠验收

- 隔离用户仓库中验证了未授权包卸载时按 Esc 取消、确认、重新安装及未提前导入。窗口测试覆盖已运行的 Wrangle 和暂停的图像包。确认后旧进程退出，保留节点链接和 Text，重装启用后恢复。卸载目标按实际仓库和包 ID 定位，其他包仍在。

如果算法允许用原色代替增强结果，先写好所有请求的输出和布局字段，再发送警告。例如下方为 C++ Worker 的最后两步。插件须先确认宿主具备 `worker_warning_v1`。

~~~cpp
reply.status = qx_wire::Ok;
std::snprintf(reply.diagnostic, sizeof(reply.diagnostic), "WARNING Constant input");
~~~

在 `translations.zh_HANS` 增加 `"diagnostic:Constant input": "输入为纯色，已跳过增强。请接入图像"`。将鼠标停在节点标题的警告图标上查看原因。包级诊断只反映最近一次请求，同包另一节点继续运行时应以实际节点的提示为准。

- `test_windows.py` 的 denied 模式检查未授权时展开、收起不导入包。几何预览检查带警告时仍能连续求值。
- `run_windows.ps1 -Schema -GPU -CompositorBackend opengl` 检查 CPU 和 GPU 合成。测试包 `planes_warn` 输出经下游合并后逐像素核对，控制字符后的文本被截断。普通成功清除警告且 PID 不变。带警告的 NaN 仍须失败并保留上一份 EXR。
- 界面验收覆盖原生 ZIP 拖入更新、逐包折叠、逐包启停和总开关。使用隔离配置检查节点警告与管理页的中文提示。故意省略所需运行库时，必须返回明确的依赖错误，补全后应可恢复。

### 1.14 独立信任验收

Windows Release 在隔离配置中完成以下检查。运行 `run_windows.ps1` 时加入 `-Workbench -GPU -CompositorBackend opengl -Stress`，另运行下方拖入测试及其 `--untrusted`、`--gizmo` 模式。

| 场景 | 验收结果 |
| --- | --- |
| 原生 autoexec 开、关各一轮 | 未授权只安装 ZIP，不导入节点包。直接注册也被拒绝。授权后可以启用和计算 Wrangle，普通插件始终可用 |
| 关闭、保存、重开及两次冷启动 | Windows 进程句柄确认 Worker 退出。Text、链接和原生逐包选择保留，恢复授权后只加载已选包，空工程无进程 |
| 管理页与中文 | 原生事件模拟点击总开关、逐包启停和暂停期间取消选择。关闭时仍显示扩展清单和本地化说明，未调用包内入口 |
| 活动预览与输出 | 撤销权限停止预览，恢复后须显式重启。CPU 和 GPU 合成拒绝未授权计算，已有 EXR 内容与更新时间保持不变 |
| 回归 | 原生 M、撤销重做、几何及合成操控器、动画、Bake、故障注入、1,000 次进程重启通过。未重新验证所有设备或平台 |

### 原生拖入安装测试

先完成打包，在有图形桌面的 Windows 上从仓库根目录使用系统 Python 执行。默认启动 `build/prod/install/blender.exe`，也可用第二条命令指定其他已安装的 SDK 构建。两条任选其一。

~~~powershell
python tests/qcycles_nodes/test_drop.py
python tests/qcycles_nodes/test_drop.py "build/install/blender.exe"
~~~

脚本使用独立的 `build/qx/drop-*/` 配置、扩展仓库与临时目录，以窗口模式启动 Blender。默认测试关闭脚本自动运行，使用 `--enable-event-simulate`，并单独授权节点。脚本要求进程正常退出且 `drop.log` 出现 `QX native drop PASS`。`run_windows.ps1` 交叉检查两种 autoexec 状态下的安装、启停、普通扩展、Wrangle、保存重开和独立进程重启。

- 从 `build/qx/install/` 复制三个包并改用含中文和空格的文件名。调用 `preferences.extension_url_drop`，确认原生安装对话框进入绘制，模拟首包 Esc 取消和三个包逐一按 Enter 确认。检查取消后无包目录或注册，确认后在 `user_default` 启用、目标编辑器菜单中已登记节点且尚未启动 Worker。
- 用 `@P.x += 3;` 核对立方体顶点。CPU 合成器串联 Gain 与 Depth Mix，回读 `drop.exr`，8×8 像素均须为 `(0.25, 0.5, 0, 1)`。三个包须有不同的非零 PID。
- 切换 `zh_HANS → en_US → zh_HANS`，核对菜单绘制参数、标题和警告翻译、重命名以及单包禁用和重新启用后的词表。触发 `INVALID_PROGRAM` 并保存节点编辑器截图 `wrangle.png`。
- 在窗口内使用 Blender 事件模拟输入两行代码，确认 Shift+Enter 换行，Esc 丢弃本次编辑，Enter 后点位沿 X 增加 5，Ctrl+Z 和 Ctrl+Shift+Z 恢复对应的原生 Text 内容。保存 `inline.png`。将节点名称改为与译文无关的值，通过 Ctrl+F 分别按中文和英文标题选中节点。通过 F3 搜索「面角属性运算」创建节点，点击「新建」，在第二个编辑框输入代码并检查两份 Text 互不覆盖。
- 后台 `test_wrangle.py` 覆盖两个修改器共享 Text 的失效、几何和属性结果、编译缓存、保存重开、UTF-8、多行末尾空行、链接库与自动执行文本保护。直接写入内联 RNA 视图时，65535 字节程序正常计算，65536 字节产生预期的超限报告，原内容、结果和编译计数不变。此项没有模拟系统剪贴板或耗尽内存。

历史原型曾在独立用户配置中另测同版本覆盖安装。以去掉译文的 0.1.0 包模拟旧安装，先让旧版与网格点 Wrangle 串联求值，再拖入同版本中文包。旧进程退出，新进程代次递增。覆盖期间观察到短暂的修改器回滚警告，请避开渲染与烘焙。重开原工程后连接、Text 引用、属性和参数都保留。两包的 Worker 二进制相同，未覆盖不同宿主版本热切换。

追加运行 `python -B tests/qcycles_nodes/test_drop.py --untrusted` 可复核原生脚本允许、节点信任关闭时的网格点节点。测试检查原始点位不变、没有进程和请求，保存原生节点画布截图供核对中文提示。

自动化从 Blender 的拖入操作器开始，未覆盖操作系统向 Blender 传递真实鼠标拖放事件。截图供人工复核，脚本不判断文字排版或提示框是否完整可见。

### 两行代码生成同心波纹

1. 拖入并启用 `qx_wrangle.zip`。用足够细的平面网格，例如边长 6、每边 193 个点。在几何节点中选择 Shift A → QCycles 属性运算（Wrangle）→ 网格点属性运算，把它接在组输入与组输出之间。
2. 在节点上新建或选择一个 Text。将下列源码粘贴到节点内，按 Enter 确认。手动输入时用 Shift+Enter 换行，按 Esc 放弃本次编辑。包内也附有 `examples/Wrangle_Ripples.vfl`。

~~~c
float r = length(set(@P.x, @P.y, 0));
@P.z += 0.25 * sin(5 * r + @offset.x);
~~~

3. 绑定列表留空。调节偏移 X 改变相位，增加约 6.283 回到原形。修改 0.25 改变振幅，修改 5 改变疏密。仅修改偏移量无需重新编译。
4. 共享同一个 Text 的节点会一起更新，独立修改前给节点换一份 Text。长程序建议在文本编辑器中维护。当前同一编辑区中的原生多行框会共用高度和滚动状态，代码内容由各自绑定决定。

### 从立方体开始

连接 Group Input → Mesh Point Wrangle → Group Output，选择或新建一个 Text，设置 Offset 为 (0, 0, 0.1)，Bindings 填 `f@weight,v@flow`。在节点内或 Text Editor 输入以下源码。Spreadsheet 的点域应出现两列，位置随原始点号沿 Z 移动。

~~~c
f@weight = @ptnum + 1;
v@flow = @offset * @weight;
@P += @flow;
~~~

再连接同点数的第二个 Mesh 到 Reference。只传网格本身，不传实例。Bindings 改为 `f@weight,v@flow,rv@P`，改用下面的源码。每个点朝参考网格相同索引的位置移动四分之一。两个网格的坐标空间与对应关系由节点图保证。

~~~c
@weight = 0.25;
@flow = @ref_P - @P;
@P += @flow * @weight;
~~~

| 菜单 | 效果 ID | Bindings | 对应 Text |
| --- | --- | --- | --- |
| Mesh Point Wrangle | mesh_wrangle | f@weight | `@weight = @ptnum;` |
| Face Wrangle | face_wrangle | f@area_id | `@area_id = @primnum;` |
| Corner Wrangle | corner_wrangle | v@direction | `@direction = set(@vtxnum, 0, 1);` |
| Detail Wrangle | detail_wrangle | 无 | `@value = @numpt; @vector = set(@numpt, @numprim, @numvtx);` |

四种节点都用 `bpy.qcycles_nodes.new(tree, "qx_wrangle@0.1.0", effect)` 创建，`node.source` 绑定 Text。Detail 的 Vector 在默认立方体上为 (8, 6, 24)。可将它连到原生 Store Named Attribute，目标域由该节点选择。需要烘焙时连接原生 Bake 并选择 Packed。插件自己的编译缓存由 Worker 维护。

### 合成器入口

合成器中选择 Shift A → QCycles Color → Gain，连接 Render Layers 的 Image 到 Gain，再连到 Group Output。Factor 为 2 时 RGB 加倍，Alpha 保持不变。另一节点位于 QCycles Color → Channels → RGB → Invert RGB，按预乘 Alpha 做反相插值。测试前确认工程可信。两个节点都在 CPU Worker 计算。GPU Gain 在独立 Worker 创建 D3D11 硬件设备，执行 DirectCompute，支持声明的 CPU 等价回退。CPU 合成器也可用 GPU Gain。单独复测可使用 -ImageOnly -GPU。

Pixel Marker 在图像中心加 X/Y 像素偏移处给红通道加 Factor。使用未旋转且与画布对齐的输入验证控件。激活节点并显示 Viewer 或背景图。X/Y 已链接或已动画时改由原生连线或动画控制。输入有额外变换时应单独核验坐标空间。

在 Blender 建立只有一条 NURBS 的 Curve。在合成器 Shift A → Input → Scene → Curve Position 引用该 Curve。给 Factor 在两帧分别设置 0 和 1，连接 X、Y 到 Translate 的同名输入。此路径不需要 qx_image。坐标值按原样交给下游，单位换算由节点图处理。

### 六路合成输入

启用 qx_layers.zip，在合成器 Shift A → QCycles Layers → Depth Mix 添加节点。程序化创建使用 `bpy.qcycles_nodes.new(tree, "qx_layers@0.1.0", "depth_mix")`。模板为 layers，compute 为 cpu，gpu_compositor 为 stage。连接两张场景线性预乘图到 Image、Overlay，输出接 Group Output。Factor 默认 1，Mask 默认 1，Value 默认 1，Depth 默认 0，Vector 默认零。只输入单值也可以计算。

当 Depth 小于等于 Value 时，用 Mask × Factor 钳制到 [0, 1] 作为混合权重，否则权重为零。Vector.xy 单位为目标像素。向 Overlay 反查的位置为目标坐标加偏移，取 floor(坐标 + 0.5)，越界为透明黑。单值 Overlay 直接广播，Vector.z 保留给其他算法。四通道一同线性插值。Depth 是用户提供的浮点量，和 Value 使用同一单位。它可以是相机距离，也可以是自定义数据。这里没有自动推断相机、运动矢量方向或深度归一化。

原生输入先对齐，Worker 再做偏移采样。用 8×8 图对齐 4×4 Overlay 测居中，用 Translate 的 X=2 测左侧透明边。逐路测试单独决定画布，另测 1×1 纹理、全单值、六路纹理、共享映射有效字节以及缺包重开。对 1 MiB 故障包，128×90 的 Image 可派发，追加 Vector 纹理须预检失败。伪造形状位、步长、长度溢出、非有限输出、写入哨兵及进程退出须保留已写 EXR 和 File Output，不得生成待写文件。每次都要验证其他包存活、故障包换代及恢复后的像素。GPU 请求返回 UNSUPPORTED 时，严格模式失败，仅声明等价 CPU 的模式允许重算。

### 受控显存与传输测试

以下命令用于已有 VS 2022、CUDA 12.9 和兼容硬件的测试环境。可选 qx_cuda.zip 使用本机 GPU 架构编译，仅用于测试。宿主注入只能在显式开启开关的后台测试构建中使用，正常构建默认关闭。运行一次带开关的测试后重新构建普通版本。

~~~powershell
python tests/qcycles_nodes/build_packages.py --cuda-heap "$env:CUDA_PATH_V12_9"
cmake -S . -B build -DWITH_QX_GPU_FAULT_TESTS:BOOL=ON
cmake --build build --target install
pwsh -File tests/qcycles_nodes/run_windows.ps1 -HostGPUFaults -CudaHeap
cmake -S . -B build -DWITH_QX_GPU_FAULT_TESTS:BOOL=OFF
cmake --build build --target install
pwsh -File tests/qcycles_nodes/run_windows.ps1 -CudaHeap
~~~

单测宿主可省略 CUDA 选项，常规打包无需 CUDA。RTX 5070 上独立测试进程确认至少 2 GiB 余量并核对 8 MiB 设备堆上限，单线程顺序验证 4 KiB 分配可读写并释放、16 MiB 返回空指针、4 KiB 再次成功。同一次内核启动、同步、状态回传和清理均需成功才能报告 GPU_OOM。该测试是设备端 malloc 的真实受限失败。并未复现驱动层大额分配失败、整卡显存耗尽或驱动重置。早期私有内存池上限实验中驱动允许了超限申请，未计入通过项。

宿主以 2701 至 2705 五个专用测试值分别跳过读回缓冲分配、跳过输入读回、返回空输出纹理、实际上传不同数据、跳过上传后的校验读回。另用 2706 模拟只有标量纹理时的 GPU 上传校验缓冲分配失败，用 2707 模拟 CPU 私有结果所有者分配失败。错误均由正常检查路径识别。这些是确定性注入，不能推定宿主真实驱动 OOM 已通过。检查新帧不存在或原有 EXR 内容与修改时间不变、原 File Output 留存、新 File Output 无发布、另一包 PID 与像素稳定、后续正常帧仍能写盘。2706 与 2707 使用只有 Mask 为纹理的输入，串接独立包，逐项检查旧 EXR、旧 File Output、待写目录、两个包的 PID、重试像素与重新写盘。独立 CUDA 包失败时另查新进程代次。上述测试均通过。

### 移植至原版

在包含本分支和基线对象的仓库根运行下面的命令。省略 --output 时仅检查，指定输出时使用新的文件名。脚本需要完整基线历史，仅处理已提交版本。

~~~powershell
python -B tools/qcycles_nodes/export_sdk.py HEAD --output build/qx/blender-sdk.patch
~~~

在上游 Blender 5.3.1 的 6dba84d904e6 上先运行 git apply --check，再应用补丁并按原版方式构建。补丁导出器本身留在源仓库。已验证临时索引应用、逐字节重放和 Python 语法，另在独立原版源码上用 VS 2022 和 Ninja 非 Unity 模式编译了所选 24 个目标，包括直接修改的 C++ 和相关生成 RNA。未完成上游完整链接与运行验收。其他基线须独立处理版本差异。不要直接合入 QCycles 的整段历史。

### 实际覆盖

- 在 CPU 和 GPU 合成器内均运行了 32×16 GPU Gain，硬件计算结果与 CPU 样例一致，状态显示 GPU 且无回退。分别覆盖禁用暂存、GPU_OOM 和 UNSUPPORTED 触发的 CPU 重算、严格 GPU 故障、错误布局、错代次、越界、崩溃及超时。重试必须只有一次，异常路径不能重试。
- 曲线测试覆盖本地 XYZ、有理权重、直接修改、控制点动画、Factor 动画、闭合、引用计数、共享 Curve 的库写入和追加、无效输入及恢复。Pixel Marker 的原生插槽、位置像素、描述不匹配、缺包重开与恢复通过。未进行界面拖动或控件撤销实测。
- Wrangle 已验证局部变量、向量赋值、广播、函数、表达式优先级、选择集、参数变化复用编译结果、14 类无效程序及恢复。运行时定位到源码行与原始索引，错误输出不发布。
- 新模板在立方体上核对点、面、面角、单次 Detail 及其串联。覆盖混合标量和向量、八列上限、第二输入变动、参考位置、掩码保留、顺序和类型切换、缺列与长度不符、顶点组及 custom_normal 保护。最后一个面角节点失败时，前面的点和面修改也被撤回。禁用包、重开、重存再启用后保留四种布局、Text、Reference 和输出连线。
- MeshBatch 另测 14 种故障，包含错误域、代次、偏移、步幅、权限、长度、数量、格式、整数溢出、末尾越界、最后一个浮点为 NaN、只读输入写入、受控 CPU 分配失败和突发退出。每次检查已复制结果、输入、前序包 PID 和新代次恢复。正常回复故意改动全部未选元素，宿主仍只写选中行。错误模板和 1 MiB 预算超限均在派发前拒绝。
- 10 万点跨四段同时在 24999 和 25000 号点除零。连续三次均报告第 2 行、第 24999 号点，回滚后恢复，检查分段边界处标量和向量一致。

- 通过记录布局调用核对菜单根、两级子菜单和编辑器隔离。错误路径、顶层注入、未知模板和跨树添加均被拒绝。后台调用两个编辑器的添加操作。另有窗口模式的原生拖入安装测试日志记录三包安装、求值、语言切换与重载通过。未手动点选 Shift A 菜单或验证操作系统拖放。
- 实测单值和 1×1 纹理分流、32×16 透明度和负值、1920×1080 及 3840×2160 输入。输出到 32×16 场景并逐元素检查有限性。单像素纹理只占一个像素。CPU 和 GPU 暂存各注入 11 类合成故障，错误帧及独立 File Output 均未生成，另一包 PID 稳定，恢复后 EXR 像素一致。Deep 直写组合被拒绝。禁用合成包后重开验证参数和连线。
- 512 MiB 暂存预算下 UHD 3840×2160 输入每次映射有效负载 265420800 字节。DCI 4096×2160 在派发前被拒绝，原 PID 保持。一次 CPU 测试约 327 ms，含上传校验的 GPU 暂存约 525 ms。计时包括图像生成、场景合成、画布转换、小尺寸 EXR 写盘和回读，不能作为纯 IPC、4K 最终输出或持续实时吞吐指标。

- 完整 ZIP 安装、原版本覆盖更新、启用、禁用、卸载、协议与依赖预检、禁用脚本执行、同包复用与异包隔离、宿主未映射样例 worker.exe。未接入 SDK 的本机 Blender 5.2.2 和 5.3.1 构建运行 `tests/qcycles_nodes/reject.py` 确认注册入口拒绝。
- Node Editor 添加操作、Text Editor 插入、RNA 三种编辑入口、重绑和真实用户数、全局 Undo/Redo、多实例缓存复用、缺包保存重开与恢复。网格选择、Point 浮点列、Face 错域拒绝、材质和 UV 保留，原生 Set Position 回归。
- 25 类注入逐次检查修改器回滚、输入和其他包继续可用、新代次恢复。包括受 Job 限额约束的实际 VirtualAlloc 失败、模拟 GPU OOM、实际越界映射请求失败、写只读输入及保护页读写访问违规、崩溃、超时、取消、错代次、错请求、协议版本、截断、过大、错误 offset、stride、size、count、format、access、整数乘法溢出、未知状态、非有限值及尾部越界。另测一 MiB 包预算拒绝。没有耗尽系统内存或显存。
- Blender 动画输出测试使用自定义测试渲染引擎读取真实渲染依赖图。三帧分别读到位置 0、1、2，写出不同 PNG。第二帧除零时只有第一帧被调用和写盘。Packed Bake 第二帧失败后恢复重算，重开可乱序读取，拒绝覆盖原有结果。Mesh Point 还验证打包的 weight 与 flow 随帧变化，禁用插件重开后内容正确。
- 禁用 Wrangle 后重开，原生 Packed Bake 可继续出几何，无需插件进程。使用内置 Workbench 成功从这份缓存输出三帧 PNG。早期精简构建循环 1000 次受控进程退出与恢复，另一包 PID 不变，已复制结果保持不变，宿主句柄数 533 → 533。普通故障包的模拟 GPU OOM 只覆盖回传与恢复，真实设备堆单独测试。

### Cycles 动画和 Packed Bake

另建 Windows x64 Release，使用 blender_release.cmake、VS 2022、Ninja、CUDA 12.9 和 OptiX SDK 9.1。启用 Cycles、OpenGL、Vulkan，关闭宿主故障注入。CUDA 预编译目标仅 sm_120。未打包 HIP 或 oneAPI 内核，关闭 DLSS。SDK 本身无需 Cycles。复现时在已安装该构建的源码根目录执行以下命令，先按上文打包 ZIP。

~~~powershell
$exe = (Resolve-Path build/prod/install/blender.exe).Path
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Blender $exe -CyclesGPU CUDA
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Blender $exe -CyclesGPU OPTIX
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Blender $exe -Workbench -Stress -GPU -CompositorBackend opengl
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Blender $exe -ImageOnly -GPU -CompositorBackend vulkan
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Blender $exe -LayersHD -GPU -CompositorBackend vulkan
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Blender $exe -UHD -GPU -CompositorBackend vulkan
~~~

仅 CPU 可用 -Cycles。-CyclesGPU 先测 CPU，再测指定设备。测试环境为 RTX 5070，调试日志确认选用了 CUDA 预编译内核及 OptiX 模块。三种设备均通过以下用例。

- 原生 Text、Mesh Point Wrangle、可动画偏移和 weight 属性驱动三角形位置及发光强度。96×96、8 采样、正交相机、无降噪，按帧回读 32 位 EXR。预期三帧横向重心为 32、48、64 像素，平均强度为 1、2、3。CPU 实测 31.904、47.904、63.913 和 0.994、1.994、2.995，GPU 也在允许的采样误差内。
- 第 2 帧同时提交 Cycles 的 Image 和 Depth 到独立 depth_mix 进程。用透明 Overlay、0.5 Mask 和 6、4 两个阈值检查深度为 5 的前景。CPU 和 CUDA 的像素 Alpha 和分别为 132.688、255.125，OptiX 为 135.375、253.125。与预期半覆盖和全覆盖一致。此组合用 CPU 合成器，两个包不共享进程。
- 令第 2 帧 Wrangle 除零，检查写盘回调和目录都只有第 1 帧。修正后新代次恢复。新建 Packed Bake，故障后可以重算，禁用 Wrangle 并重开工程后再次验证三帧覆盖、位置和属性值。渲染期间该包 PID 始终为零。
- 完整构建另测 1000 次故障进程退出和恢复。句柄由 567 变为 571，从第 100 次到第 1000 次每百次采样均为 571。另一包 PID 及既有结果不变。四线程百万点多列 Wrangle 的 P50 为 98.838 ms，P95 为 105.601 ms。

### Layers 画布与故障验收

可用 -Layers -GPU 运行 CPU 和 GPU 合成器的六路测试。可选 -CompositorBackend opengl 或 vulkan 对 GPU 进程指定后端并禁止自动切换。-LayersHD -GPU 另测每种合成器两帧六路全分辨率 1920×1080，按行核对 32 位 EXR 的全部像素和四个通道。每帧传入 14 个浮点通道，返回 4 个，两个映射共 149299200 字节，桥接预算 306892864 字节。几何、单路和六路的预算不可相互替代。

在精简构建下已经通过单值、1×1、两种画布、六路逐一成为主域、完整纹理、多包失败隔离与恢复、禁止不等价回退、缺包保存和重开。4096×2 纹理横向放大十倍时在原生对齐前拒绝，未提交请求。出现 NaN 的 CPU 输入与 GPU 读回均保留健康的 Worker。上一版 Gain 与 Pixel Marker 工程在无扩展时重开，原链接、插槽与值保留。重新启用后无求值请求时未启动 Worker。

含 Cycles 的 Release 复测 CPU、OpenGL、Vulkan 的六路小图和故障恢复，均通过。以下为同一构建的两帧 1920×1080 实测，完整 EXR 回读逐像素一致。四帧均为 CPU Worker，首帧含启动成本，不能推算持续实时帧率。

| 合成器 | 合成 ms | EXR 写盘 ms |
| --- | --- | --- |
| CPU | 312.41 / 286.13 | 49.53 / 40.12 |
| Vulkan 暂存 | 789.01 / 450.03 | 46.86 / 42.68 |

### UHD 全尺寸输出

单独运行 -UHD -GPU，使 CPU 和 GPU 合成器各处理三帧 3840×2160。直接将带空间编码和交替透明度的浮点图像经 Gain 送往输出，三个增益为 2、0.5、0.25。每帧有效传输 265420800 字节，同一组内 PID 和代次不变。通过 Render Result 保存全尺寸 32 位 RGBA ZIP 压缩 EXR，回读全部 8294400 个像素并逐通道精确核对，六帧均通过。

| 合成器 | 三帧合成耗时 ms | 三帧 EXR 写盘耗时 ms | 三帧 EXR 回读耗时 ms |
| --- | --- | --- | --- |
| CPU | 348.69 / 324.88 / 335.88 | 108.59 / 110.04 / 110.06 | 42.50 / 41.64 / 43.69 |
| GPU 暂存 | 1104.28 / 573.14 / 576.92 | 107.73 / 113.00 / 123.06 | 43.02 / 45.13 / 50.30 |

上表为精简构建。含 Cycles 的 Release 复测同一六帧也逐像素通过，CPU 合成耗时 321.82 / 301.77 / 303.77 ms，Vulkan 暂存为 816.46 / 630.25 / 649.44 ms。两组均使用 CPU Gain Worker。GPU 组覆盖宿主读回、上传和校验。首帧含启动成本。测试图案压缩率高，没有渲染三维场景，样本不足以推断真实镜头的持续吞吐、GPU 解算速率或 DCI 支持。

### 性能采样

精简构建，Ryzen 7 5700X，四线程后台，32 次改变 Offset 参数，前两次不计入分位数。每组的首次耗时包括依赖图变化，并非纯启动时间。表中峰值为同一进程截至该组的工作集高水位，不能作为插件净内存。IPC 字节为输入及输出映射的有效长度，含 MeshSchema，不含控制记录与宿主候选副本。外部位移和原生 Set Position 完成相同操作。多列 Wrangle 另读第二输入的位置、写 weight 和 flow，使用同一几何连接两个输入。

| 点数 | 算法 | 首次 ms | P50 ms | P95 ms | 宿主峰值 MiB | Worker 峰值 MiB | 每次负载 B |
|---:|---|---:|---:|---:|---:|---:|---:|
| 100000 | 原生 | 1.571 | 0.565 | 0.732 | 137.78 | 0 | 0 |
| 100000 | 外部位移 | 27.523 | 3.462 | 4.106 | 139.50 | 5.30 | 2500000 |
| 100000 | 多列 Wrangle | 35.357 | 10.387 | 11.127 | 149.15 | 10.00 | 6900584 |
| 1000000 | 原生 | 7.659 | 4.639 | 5.370 | 190.30 | 0 | 0 |
| 1000000 | 外部位移 | 37.523 | 33.170 | 35.955 | 203.66 | 26.76 | 25000000 |
| 1000000 | 多列 Wrangle | 102.838 | 100.465 | 105.813 | 299.03 | 69.20 | 69000584 |

示例算法很轻，普通位移仍优先选择原生节点。跨进程成本对百万点实时操作明显，需要分别测量更重算法和实际场景。同步等待可阻塞 UI，发起方等待进程和事件并检查取消与可选截止点，尚无独立后台调度服务。进程隔离不等于沙箱。

### 未达到的发布目标

未测交互式 Run Compositor、Viewer 多分支事务、宿主驱动真实显存不足、设备丢失、半精度预览、宿主真实分配器耗尽、其他 GPU 架构、Deadline、多视图层、跨对象间接依赖的烘焙故障事务、跨会话升级锁、交互事件延迟、跨平台、八小时压力及全部长循环。动态几何可以直接渲染，缓存未命中时按实际采样时间补算。使用 Windows 的 Cycles 测试检查未烘焙与已打包场景的运动向量、运动模糊、子帧缓存、采样失败后的时间恢复和重试。支持 DLSS 的集成构建还会在 OptiX 测试中检查 DLSS。暂不支持覆盖已有打包烘焙、外部磁盘烘焙、反馈解算、插件自定义绘制、任意 Gizmo 或几何 3D 控件声明。未保证恶意程序隔离、系统资源耗尽或驱动故障恢复。上述结果限开发验证。

## 1.8 包内辅助进程实测

Windows x64 Release，运行 `tests/qcycles_nodes/build_packages.py` 后通过 `run_windows.ps1` 的 helpers 用例复测。默认包无法创建辅助进程。声明 1 时可启动一个，第二个被拒绝。辅助进程读取 Job 提交上限并调用 C 运行时 abort，主 Worker 收到退出码 3 并报告 COMPUTATION_FAILED HELPER_ABORT。修改器回滚，下一次请求重新启动，独立包 PID 及结果保持正常。

主 Worker 执行中退出、挂起超时、取消、空闲退出和禁用五种场景均提前打开辅助进程同步句柄，确认辅助进程存活后触发故障，在 1500 毫秒等待窗口内确认已退出。空闲退出无需再次求值即可回收。辅助进程的 PID 仅在测试包借用 compilations 字段传递。此轮核实了 Job 上限配置，未单独压测多个后代同时申请内存或 GPU 驱动故障。另运行 1000 次常规故障包退出与恢复，宿主句柄由 567 到 571。

## 1.9 解算内存实测

Windows x64 Release，使用 `build_packages.py` 和 `run_windows.ps1` 的 test、helpers 用例。缺省包仍为 512 MiB。注册阶段拒绝布尔、零、负数、小数、字符串、空值和超出整数范围的声明。大内存包的暂存预算仅为 1 MiB，实测系统返回的进程和 Job 上限均为 8192 MiB。确认系统提交余量后，真实提交 513 MiB 并立即释放，未逐页写入或占满 8 GiB。

另一包限制为 96 MiB。子进程单独提交 56 MiB 成功。主 Worker 持有 48 MiB 时，子进程同一申请被拒绝。主 Worker 回传 CPU_OOM，修改器回滚，两个独立包 PID 不变。下一次使用新代次成功重算。此测试覆盖进程组提交限制，未测试整机耗尽或显存上限。

## 1.10 原生静音与长任务实测

Windows x64 Release。运行 `python tests/qcycles_nodes/test_drop.py` 以及 `tests/qcycles_nodes/run_windows.ps1 -Blender ./build/prod/install/blender.exe -Threads 4 -Workbench -GPU -CompositorBackend opengl`。测试使用隔离配置和工厂键位。

| 操作 | 实测 |
| --- | --- |
| 在几何和合成编辑器发送 M 键，再按 M | Wrangle 顶点坐标与合成 EXR 像素恢复输入，静音时对应包请求数不变。再次按 M 恢复计算，合成 Ctrl Z 与 Ctrl Shift Z 恢复静音状态和连线 |
| 几何链全部静音，保存，禁用一个包并重开 | 位置、属性、UV、Text 和连线保留。重新启用后可直接应用修改器，无新请求。共享组一个实例静音、一个启用时仍阻止 Apply，全部静音后允许 |
| 仅接辅助图、遮罩、数值、向量或深度，主图未接 | CPU 与 GPU 合成器静音结果均和内置亮度/对比度节点的未连接行为一致。缺包且主图已连时静音仍逐像素透传，恢复后报告缺包 |
| 省略超时、显式 0、旧包正值与错误声明 | 受控任务超过 5 秒后正常完成。第二次在 0.2 秒发出取消，3 秒内回滚，下一任务可重新执行。故障包保留 1200 毫秒超时。非法值拒绝注册 |

M 用于在下一次求值中旁路节点。它不能从被阻塞的主线程中断当前求值。上表不承诺任意挂起自动恢复、所有快捷键或所有交互路径已验证。

## 1.11 历史基线 · 原生声明、故障和 Gizmo 实测

Windows x64 Release，四线程，工厂配置。先按上文构建包，再在仓库根目录运行下列命令。使用独立的扩展存储库。窗口事件使用 Blender 自带的模拟事件接口。

~~~powershell
$exe = "./build/prod/install/blender.exe"
./tests/qcycles_nodes/run_windows.ps1 -Blender $exe -Schema -GPU -CompositorBackend opengl
./tests/qcycles_nodes/run_windows.ps1 -Blender $exe -LayersUHD -GPU -CompositorBackend opengl
./tests/qcycles_nodes/run_windows.ps1 -Blender $exe -Workbench -GPU -CompositorBackend opengl
python -B tests/qcycles_nodes/test_drop.py $exe --gizmo
~~~

| 检查 | 本轮结果 |
| --- | --- |
| 注册与策略 | 69 个节点、辅助进程声明 9、2048 MiB 暂存可注册且不启动进程。普通示例包仅保留五个节点。1 MiB 宿主策略拒绝五万点批次，请求数不变，恢复额度后同 PID 成功 |
| 原生形状 | 多网格、点域 Field、动画强度、标量加几何双输出、未改动属性与材质、同包几何和合成共用 PID 均通过。只用几何时少传一个 float。两张彩色图像、遮罩、向量、多个单值、三输出组合和单值路径在 CPU 与 GPU 合成通过 |
| 保存与失效 | 静音不派发。缺包重开保留端口顺序、连线、动画与默认值，恢复后重新求值。声明篡改不覆盖旧 EXR。未支持的类型或结构、重复 ID、非有限默认值均拒绝 |
| 多输出事务 | CPU 与 OpenGL 各 14 种注入，包括末列 NaN、只读区写入、越界、畸形布局、过时代次、退出、受限 CPU 分配和模拟 GPU OOM。每次检查旧 EXR、对照包 PID、出错包重启代次和下一次像素 |
| 宿主和设备 | 专用构建运行 2701 至 2708。2708 在标量与颜色纹理就绪后模拟向量分配失败。多输出路径验证旧 EXR 和恢复。原有测试另核对 File Output 目录。CUDA Worker 在 8 MiB 设备堆中实际经历 4 KiB 成功、16 MiB 失败、4 KiB 恢复。未耗尽整卡，不外推到驱动或其他设备后端 |
| 原生交互 | ZIP 拖入对话框、中文标题、Linear 选中与固定、3D 总开关与活动修改器、实际拖动改变网格。合成背景拖动、撤销重做、总开关与活动节点开关、关闭背景、失活、静音、链接、动画以及解除后再次拖动均通过。未验证 Dial、Transform 的拖动或图像编辑器中的交互 |

### 成本分解

以下为同一次正常构建中 32 次改动 Offset 的后 30 次中位数，单位 ms。无包与已启用包的原生图都不含外部节点。首次安装含读 ZIP、原生启用和注册共约 213 ms。原生图没有派发请求。两组差异在本次测量波动内，缺少与完全未打补丁的相同构建直接对照。

| 点数 | 原生无包 | 原生已启用包 | 旧 Point | 声明 Offset | 多列 Wrangle |
| --- | ---: | ---: | ---: | ---: | ---: |
| 100000 | 0.655 | 0.656 | 2.689 | 2.483 | 8.885 |
| 1000000 | 4.632 | 4.562 | 27.417 | 24.453 | 83.598 |

百万点旧与新位移双向分别为 25000000 和 24000228 字节。旧版另传选择集，新例固定全部点。Worker 峰值工作集分别为 26.77 与 25.82 MiB。两组 p95 为 28.55 与 26.95 ms。首次版本逐个浮点串行检查并单独复制，新例曾测得 41.35 ms。将复制和有限值检查合为一次遍历后保留完整校验。不同采样批次不能用来保证固定提速比例。

临时计时构建另测百万点声明路径。输入准备约 0.013 ms，映射及候选创建 0.048 ms，输入复制校验和输出预填 8.62 ms，句柄准备约 0.013 ms，等待回复 8.11 ms（内含 Worker 循环及首次触页约 7.49 ms），结果复制和校验 2.01 ms，原生候选与提交约 1.99 ms。分项有嵌套，未单独计量注册表查找、调度和页面回收。临时计时不进入交付版本。

六个全尺寸平面每帧实际传输 597196800 字节，预算估算 1227571264 字节。2048 MiB 示例通过 3840×2160 两帧完整 32 位 RGBA EXR 逐像素回读。正常构建 CPU 合成 829 / 823 ms，OpenGL 暂存 2034 / 1458 ms，均为 CPU Worker。另一次分段测量的第二帧 GPU 输入准备约 447 ms，输出上传和回读校验约 81 ms，Worker 循环约 462 ms。首帧含初始化。未测试六路 DCI、跨进程 GPU 共享或持续实时吞吐。

## 1.12 私有资源、复用与交互

安装 qx_private 后，连接「生成采样」的 Samples 到两个「读取采样」的 Source。将各 Value 连接到两个 Store Named Attribute 的浮点值，串联几何并输出。默认两个值均为 3。下面的端口只传同包引用，内部数据格式由 Worker 决定。

~~~json
{"id":"samples","name":"Samples","type":"NodeSocketBundle","structure":"SINGLE","private_type":"samples","version":1}
~~~

~~~powershell
$exe = "./build/prod/install/blender.exe"
./tests/qcycles_nodes/run_windows.ps1 -Blender $exe -Threads 4 -Workbench -GPU -CompositorBackend opengl -Stress
./tests/qcycles_nodes/run_windows.ps1 -Blender $exe -Threads 4 -Workbench -GPU -CompositorBackend opengl -Chains
./tests/qcycles_nodes/run_windows.ps1 -Blender $exe -Threads 4 -Workbench -GPU -CompositorBackend vulkan -Schema
~~~

| Windows x64 Release 检查 | 结果和限制 |
| --- | --- |
| 私有分叉 | 一次生成 64 KiB，两个消费者，共 3 请求，双向表及负载合计 540 字节。100 次编辑检查宿主和 Worker 句柄，静音后无新请求 |
| 无效连接 | 错类型、版本、包均保留无效线，双方 PID 和请求为零，另一有效分支结果正确。原生剪贴板、撤销重做、缺包重存、重开再启用通过。脚本核对 is_valid，红色来自原生绘制规则 |
| 故障 | 引用错误、资源超限、读取者崩溃及挂起取消均回滚，回收闲置映射，下一代次恢复。另测 1000 次重启，宿主句柄 571 至 575，对照包继续运行 |
| 预算与语言 | 全局预算压至 1 MiB 验证回收其他包闲置块和临界批次复用。65 条短语句通过，超过指令上限拒绝。删除独立的 64 条语句上限和 Bindings 长度限额，保留列数和列名约束 |
| 合成 | OpenGL、Vulkan 声明路径通过。专用注入构建验证宿主 2701 至 2708、既有 EXR 和 File Output 保护。CUDA 设备端 8 MiB 堆内 4 KiB 成功、16 MiB 失败、4 KiB 恢复。未耗尽物理显存，未测驱动复位 |
| 隔离构建 | 未接入 SDK 的 Blender 5.3.1 拒绝启用六个测试包。更改 Evaluation 布局后必须重编全部调用者，精简注入构建混用了旧对象并曾异常退出，补编后重跑通过 |

### 连续链耗时

同机四线程，每列为 2、4、8 节点整链中位数，单位毫秒。丢弃前两轮。几何含原生求值和读取，图像为 512×256，含渲染和 EXR 写入，末帧全图检查在计时外。GPU 行为 OpenGL 合成、CPU Worker 和暂存。不同进程峰值不可相减为算法净占用。

| 场景 | 1.11 | 1.12 |
| --- | --- | --- |
| 百万点原生 | 6.676 / 9.783 / 16.427 | 6.598 / 9.952 / 17.655 |
| 百万点声明 Offset | 51.069 / 94.116 / 192.884 | 42.392 / 76.869 / 152.320 |
| 合成 CPU | 10.743 / 18.308 / 34.180 | 9.777 / 15.608 / 26.640 |
| 合成 GPU 暂存 | 19.583 / 33.044 / 61.199 | 17.837 / 30.428 / 56.130 |

百万点共 196 次调用，新建 1 个输入映射、195 次命中、196 个输出映射。每次仍写入 12,000,228 字节并读出 12,000,000 字节。8 节点组 112 次请求的每请求平均分配、输入填充、交换、校验分别约 0.031、5.069、7.886、2.025 ms。进程峰值工作集宿主 240.7 MiB、Worker 25.9 MiB。GPU 暂存组峰值分别 327.7、7.0 MiB。未单测显存峰值、纯算法时间、驱动传输或提交耗时。原生无包不发请求。未提供普通图像或几何的零拷贝，也未测跨进程设备共享。

### 抓取与解算验收

- 后台 zones 用例保持帧号不变，Object Info 连接外部位移，连续移动与重复读取分别验证更新和无新增请求。重复区 3 次迭代派发 3 次。同一修改器里外挂可在模拟区内外按需执行。上游单独原生模拟修改器、下游普通外部修改器可更新。
- 本机独立工具实验采用可信 WorkSpaceTool 和模态操作器，射线命中固定拓扑布面的最近面顶点，独立控制物体传递索引与局部位移。原生节点组合权重与固定边界，Worker 更新目标，原生 Cloth 修改器在下一步使用动态固定组。直改布料对象并强制刷新曾令模拟停滞。改用独立输入后，在重开的工程播放时用事件模拟验证连续拖拽、停住时邻点仍运动、释放与 Esc 解除约束。示例只验证单点抓取，未验证任意模型、碰撞或神经推理。工具与示例工程不随基座分发。

## 1.13 暂停时间线的持续求解

需要多个独立几何输入时检查 `preview_mesh_inputs_v1`，将主网格放在第一份 Geometry 输入，后续 Geometry 可留空。需要边域时再检查 `surface_preview_v1` 并选用 `"preview": "surface"`。以下是两个输入声明，示例 Worker 和原生拆边测试见 `tests/qcycles_nodes/worker.cc` 的 `preview_surface` 及 `test_windows.py`。

```json
[
  {"id":"amount","name":"Amount","type":"NodeSocketFloat","structure":"EDGE_FIELD","default":0.25},
  {"id":"select","name":"Select","type":"NodeSocketBool","structure":"EDGE_FIELD","default":false}
]
```

surface 模式下，按 `$corners` 的顶点索引展开位置并清零 `$split` 即可透传网格。需要分离时写入边掩码和分离后的面角位置。辅助网格的三角索引仍指向它自己的顶点。帧号和帧率读取 `$time`，同帧重复读取不推进时序状态。详见[求解与工具](qcycles_external_node_sdk_contract.md#求解与工具)。

在几何节点声明中添加 `"preview": "triangles"`，若不需要三角索引则用 `"mesh"`。参照 `tests/qcycles_nodes/build_packages.py` 的 qx_preview 包和 `worker.cc` 的 QX_PREVIEW 路径。该包故意包含故障注入，只用于测试。用户工具确认目标后在主线程执行以下操作，变量分别指向原对象、顶层几何修改器和该组中的桥接节点。

~~~python
api = bpy.qcycles_nodes
if "mesh_preview_v1" not in api.FEATURES:
    raise RuntimeError("UNSUPPORTED_HOST")
api.start_preview(obj, modifier, node, hz=30)
# 用户点击停止时调用
# api.stop_preview(node["qx_package"])
~~~

| 验收 | Windows x64 Release 实测 |
| --- | --- |
| 普通求值与预览 | 启动前零请求。后台测试手动驱动同一个定时回调，按 tick 偏移，重复求值不重复推进。共享节点组第二个对象保持输入，拒绝第二个活动会话 |
| 失效和恢复 | 静音、取消、重开、撤销、重做、停用均停止。受控退出、CPU/GPU OOM 状态注入、NaN 导致停止，回收 PID 和闲置映射，重新启动从第一步开始。此处 OOM 是协议错误回传测试 |
| 正式输出 | 活动实例进入 Workbench 渲染时第一帧失败且没有 PNG，Packed Bake 在第一帧拒绝。普通逐帧渲染和 Packed Bake 保持可用 |
| 独立本机研究包 | 原生 ZIP 安装入口、示例重开、神经布料 CUDA 推理、按住抓扯继续求解、松开和 Esc 释放、复制独立网格、停止复位通过。重启后修改静止形态会结束会话并保留首次错误，原始编辑和独立副本均保留。示例、上游算法和运行库均不随基座分发 |

本机研究样例使用 625 点、1152 个三角形，时间线停在第 1 帧。一次冷启动约 21.6 秒，随后 0.55 秒增加 25 次请求，每次双向 31928 字节。异步线程合并待处理输入，内部可多步计算。刷新频率、网络推理速度与实际物理时间彼此独立。桥接仍使用 CPU 映射，每次重新传输网格和拓扑，未实现 GPU 共享。未验证碰撞、任意拓扑、镜头级历史回放、长期内存稳定性、交互延迟上界或生产级动画缓存。

## 原生模拟区样例

隔离工厂配置运行 tests/qcycles_nodes/test_windows.py 的 --zones 与 --simulation。qx_schema 中 sim_full 在区外以第一帧为起点按恒速解析重建，在显式循环或反馈区内取用户的 delta_time。sim_step 只取用户传入的步长。把前者放在原生区前后，在区内用 Repeat 执行三轮 full 后再运行 step，迭代编号和所在区由返回坐标验证。样例有故障注入开关，仅供验收。

用相连的两个区、嵌套组和动画故障依次验证非有限值、CPU/GPU OOM、Worker 退出与取消。跳过失败帧后检查数值，防止只回滚显示几何。原生 Split Edges 检验撕裂拓扑提交与继承。第三帧中断 Packed Bake，再试、保存及重开。原生 RenderEngine 探针检查六帧和乱序子帧采样。最后覆盖同包多节点、两物体、堆叠修改器和撤销重做。
