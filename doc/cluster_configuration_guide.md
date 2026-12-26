# Cluster Configuration Guide / 群集配置指南

## Prewarm a render node / 预热渲染节点

On Windows, run `qcycles_prewarm_optix.bat` next to the QCycles `blender.exe`. Use the same OS account and cache settings as the render worker. One invocation warms every available OptiX GPU on the node in sequence. To call the operator directly from PowerShell, use the command below.

在 Windows 上运行 QCycles 的 `blender.exe` 旁的 `qcycles_prewarm_optix.bat`，使用与渲染进程相同的账户和缓存设置。脚本在后台依次预热本机所有可用的 OptiX GPU。如需从 PowerShell 直接调用同一接口，可运行下列命令。

```powershell
.\blender.exe -b --log cycles --log-level info --python-exit-code 1 --python-expr "import bpy; bpy.ops.cycles.prewarm_optix_cache()"
```

The log shows progress for each GPU. Exit code `0` indicates success. If interrupted, run the command again to reuse completed entries. The first run can take tens of minutes. Run it again after changing the QCycles kernels, GPU model or NVIDIA driver.

日志会显示每张 GPU 的进度，退出码 `0` 表示成功。中断后重新运行同一命令即可复用已写入的条目。首次预热可能需要数十分钟。更换 QCycles 内核、GPU 型号或 NVIDIA 驱动后，请重新运行。

## Prewarm a single combination / 预热指定组合

To compile only the static triangle, standard SVM and photon caustics combination, use the following operator before rendering. Reuse the same shader cache for the render.

只验证静态三角网格、常规 SVM 着色和光子焦散时，可以这样调用。渲染时使用相同的缓存目录，等操作返回 `FINISHED` 后再启动测试。

```python
import bpy

result = bpy.ops.cycles.prewarm_optix_cache(
    geometry_profile=1, method='PHOTON', shading='SVM', cpu_threads=4)
assert result == {'FINISHED'}
```

| Option / 选项 | Values / 可选值 |
| --- | --- |
| `geometry_profile` | `0` for all or a log profile number from 1 to 16。0 表示全部，1–16 对应日志中的几何组合编号 |
| `method` | `ALL`, `MNEE`, `PHOTON`, `LIGHT_TRACING` |
| `shading` | `ALL`, `SVM`, `SUBSURFACE`, `RAYTRACE` |

The default call warms all combinations and denoisers. Selecting a subset skips denoisers. Compute the geometry profile as 1 plus the flags for ribbon hair (1), point clouds (2), object motion (4) and thick hair (8).

不指定组合时沿用全量预热，包含降噪器。指定部分组合时跳过降噪器。几何组合编号从 1 开始，有带状毛发加 1，有点云加 2，有物体运动加 4，有实体毛发加 8。

## Compilation threads / 编译线程数

The Python operator accepts an optional per-device `cpu_threads` budget. The default `-2` leaves two logical CPUs free, with at least one compilation thread. Positive values are capped at the logical CPU count. Zero requests all logical CPUs and negative values reserve CPUs. The viewport and regular renders use the default independently of prior prewarm calls.

预热接口可以通过 `cpu_threads` 指定每台设备的编译线程预算。默认值 `-2` 表示逻辑处理器数减 2，最少使用 1 个线程。正数指定线程数，上限为逻辑处理器总数。零表示全部，负数表示预留数量。视口和常规渲染独立使用默认值，手动预热不会改变后续会话的设置。

```python
import bpy
import os

# Choose one call. The second example is for an idle worker.
bpy.ops.cycles.prewarm_optix_cache(cpu_threads=8)
# bpy.ops.cycles.prewarm_optix_cache(cpu_threads=os.cpu_count() or 1)
```

The budget applies to the OptiX module task pool and Windows CUDA PTX assembly with `ptxas`. Windows looks for CUDA Toolkit 12.9 in Program Files, then checks `CUDA_PATH`. Set `CYCLES_CUDA_PTXAS` to an absolute compiler path to override discovery or to `0` to disable external assembly. The native cache under `CYCLES_CACHE_PATH/ptxas` is separate from the driver cache. Preserve this directory on workers. The first run may recompile even with a warm driver cache. The driver handles fallback if assembly is unavailable or fails. Driver threads are outside this budget.

线程预算适用于 OptiX 模块任务池和 Windows 下的 CUDA PTX 汇编。Windows 先查找 Program Files 下的 CUDA Toolkit 12.9，再检查 `CUDA_PATH`。可将 `CYCLES_CUDA_PTXAS` 设为编译器绝对路径，或设为 `0` 关闭外部汇编。工作节点请保留 `CYCLES_CACHE_PATH/ptxas` 下的原生内核缓存。它与驱动缓存独立，首次使用时即使驱动已有缓存也可能重新编译。工具不可用或汇编失败时回退到驱动，驱动自行管理的线程不受此预算约束。

Viewport and final renders check available physical RAM before starting external CUDA assembly and again before creating OptiX modules. Below 25 GiB or if the query fails, Cycles uses the CUDA driver JIT and the session's normal OptiX task pool. Cached native kernels remain usable. Explicit prewarming is exempt. This check does not interrupt compilation already in progress.

视口和最终渲染会在启动外部 CUDA 汇编前、创建 OptiX 模块前分别检查可用物理内存。低于 25 GiB 或查询失败时，Cycles 使用 CUDA 驱动即时编译和渲染会话原有的 OptiX 任务池。已有原生内核缓存仍可复用。手动预热不受此限制，已经开始的编译也不会被中断。

## Cache location / 缓存位置

The command uses the Cycles shader cache directory configured in Preferences. To set a dedicated location on a Windows worker, run the following before launching Blender. Give the render service the same environment so that later jobs find both caches. Use a local directory on each worker.

默认使用偏好设置中配置的 Cycles 着色器缓存目录。如需在 Windows 节点上指定位置，可在启动 Blender 前执行下列命令。渲染服务也应使用相同的环境变量，以便后续任务同时命中 CUDA 和 OptiX 缓存。每个节点使用自己的本地目录。

```powershell
$cacheRoot = Join-Path $env:LOCALAPPDATA 'QCycles\worker-cache'
$env:CUDA_CACHE_PATH = Join-Path $cacheRoot 'cuda'
$env:OPTIX_CACHE_PATH = Join-Path $cacheRoot 'optix'
New-Item -ItemType Directory -Force -Path $env:CUDA_CACHE_PATH, $env:OPTIX_CACHE_PATH | Out-Null
```

The prewarm checks that the worker can create and remove a file under an explicit `CUDA_CACHE_PATH` before compiling kernel profiles. A failure names the directory. Check the worker account's permissions and whether a path component points to a regular file.

指定 `CUDA_CACHE_PATH` 后，预热会先检查渲染服务账户能否在目录内创建并删除文件。若检查失败，报错会列出目录。请检查服务账户的写权限，以及路径中是否有一段指向了普通文件。

## Scope and verification / 覆盖范围与验证

Prewarming covers the built-in render kernels and OptiX denoisers, including motion blur, curves and point clouds. It warms MNEE, Photon and Light Tracing separately. VCM is CPU-only and excluded from GPU builds and prewarming. Native material closures and repeat zones use the shared shader kernels. Custom OSL shaders and cameras compile from their scene data separately.

预热覆盖内置渲染内核及 OptiX 降噪器，包括运动模糊、曲线和点云。MNEE、光子焦散和灯光投射（LT）分别预热。VCM 仅保留 CPU 实现，不参与 GPU 构建或预热。原生材质的闭包与重复区共用着色内核。自定义 OSL 着色器和 OSL 相机仍需按具体场景单独编译。

To verify reuse, rerun the first command in a new process with `--log-level debug` and look for `Cache hit for key`. On one RTX 5070, the warm run took 20 seconds inside the operator and recorded 832 hits with zero misses. The two caches occupied about 705 MiB together. These figures depend on the build, GPU and driver.

要验证复用，在新的 Blender 进程中重新运行第一条命令，将日志级别改为 `--log-level debug`，查找 `Cache hit for key`。一次 RTX 5070 实测中，热缓存下接口耗时 20 秒，命中 832 次、未命中 0 次，两份缓存合计约 705 MiB。实际耗时和大小取决于构建、GPU 和驱动。
