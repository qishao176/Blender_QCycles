# Quad Remesh · 四边形重拓扑

[属性速查表](../ATTRIBUTES.md)列出输入、输出及内部保留名称。

通过几何节点调用独立的 QuadriFlow CPU 进程，重建可继续编辑的四边形网格。适用于支持 `variable_mesh_v1` 和 `menu_group_v1` 的 QCycles 5.3 Windows x64。官方原版 Blender 缺少这套节点接口。

## 使用

1. 在 QCycles 偏好设置中启用受信任的节点扩展，从磁盘安装 `qx_quad_remesh.zip`。
2. 在几何节点添加菜单的 **四边形重拓扑** 分类里选择 **QuadriFlow 四边形重拓扑**。英文菜单为 **Quad Remesh → QuadriFlow Remesh**。
3. 输入单一网格。实例应先实现，混合几何应先分离。节点组用 Blender 原生三角化处理四边形和多边形。直接调用底层 `remesh` 效果时，需传入三角网格。
4. 打开同名示例文件，选右侧物体调整参数。两侧共享同一输入网格。F12 会渲染真实网格边，左侧为输入，右侧为重拓扑结果。当前文件内的节点组已标为资产。ZIP 根目录另有独立的 `assets.blend`，可以通过 **文件 → 追加 → NodeTree** 复用同一节点组。该资产没有外链，求值时仍需启用本扩展。安装扩展不会注册全局资产库或场景面板。

| 参数 | 含义 |
| --- | --- |
| 目标面数 | 原生整数，16 至 50,000，默认 500。算法按尺寸估计面数，最终数量会有偏差 |
| 种子 | 非负整数。更改初始方向场可获得不同布线 |
| 允许开放曲面 | 默认开启，开放边界始终受约束。关闭时遇到边界将报错并回滚 |
| 保留锐边 | 按约 60 度的面夹角检测特征，忽略手工锐边标记 |
| 自适应尺寸 | 根据曲率调整局部尺寸，可能增加耗时 |

## 输出与属性

输出是新网格。材质、UV、顶点组、形态键、旧 ID、速度及自定义属性不会自动复制。材质可在下游通过 **设置材质** 赋予。点域数据可用 **采样索引** 传递，将原始网格接到其几何输入，选择点域和所需类型，把节点组的 **原网格索引** 接入索引。此映射按物体局部空间最近顶点选择，等距取最小索引。相邻薄层可能采到另一侧，UV 接缝则需要单独的面角域投射。

| 字段名 | 域和类型 | 含义 |
| --- | --- | --- |
| `qx_source_index` | POINT INT | 最近的原始顶点索引，仅针对此次输入有效 |
| `qx_valence` | POINT INT | 顶点相连的边数 |
| `qx_boundary` | EDGE BOOL | 仅与一个四边面相邻的边 |
| `qx_quality` | FACE FLOAT | 两条对角线叉积的模乘 2 后，除以四条边的长度平方和。正方形为 1，极瘦的面接近 0 |

四项也作为原生字段插槽输出。质量指标无法检测全部自交或折叠。多次重拓扑时，每次生成的索引指向该次的直接输入。拓扑和索引可能随动画变化，需要稳定顶点关联时，请先固定结果。

## 适用范围与故障处理

- 使用法线绕序一致的流形曲面，移除松散顶点、孤立边、重复面、零面积面和非流形点。空输入返回空网格。单次输入上限为 100 万顶点及三角化后的 100 万面，仍受内存与超时约束。
- 插件检查边的方向、逐顶点相连的面扇、四边形面积、网格岛数量、整体欧拉示性数和有无开放边界。局部几何质量及曲面同胚仍需目视检查。极小网格岛、锐角和薄壁可能导致求解失败，建议分岛、调整目标面数或种子。
- 一些锐边立方体在特定面数下会产生无效四边形或拓扑变化。节点报告失败，宿主回滚当前修改器。请查看节点提示并换用其他面数。开放面关闭边界约束的路径在该库版本会导致进程异常，插件不提供这条路径。
- 运行时采用单个 CPU Worker，独立于 Blender 进程。未启用 GPU、TBB、OpenMP、MiniSAT 或外部子程序。申请的宿主暂存预算为 512 MiB，Worker 上限 2048 MiB，超时 120 秒，宿主可以施加更严格的限制。仅在最近一次完整输入和输出负载合计不超过 32 MiB 时保留一次精确匹配缓存。该缓存仅存于进程内。
- 通过 `DescribeOutput` 和 `FillOutput` 两阶段交付。先校验并解算，在请求号和进程代次一致的情况下写回拓扑与四项属性。不把句柄、缓存或算法状态写入工程。

## 构建和回归

使用 VS 2022 x64 开发者 PowerShell、CMake 3.24 以上、Ninja 和 Python 3.10 以上。下例在本源码目录运行。将路径改成对应的开发树和支持该 SDK 的宿主。构建与测试写入独立目录。

~~~powershell
$sdk = (Resolve-Path ../../../../..).Path
$eigen = "$sdk/lib/windows_x64/eigen/include/eigen3"
$build = Join-Path $env:TEMP ("qx-remesh-" + [guid]::NewGuid())
$hostExe = "D:/QCycles/bin/blender.exe"
cmake -S . -B "$build" -G Ninja -DCMAKE_BUILD_TYPE=Release -DQCYCLES_SOURCE="$sdk" -DEIGEN_INCLUDE_DIR="$eigen"
cmake --build "$build" -j2
python pack.py "$sdk" "$build/qx_quad_remesh.exe" "$build/dist" --blender "$hostExe" --eigen "$eigen"
python verify_remesh.py "$hostExe" "$build/dist/qx_quad_remesh.zip" "$build/tests" --stress
~~~

回归脚本在独立临时配置中从磁盘安装 ZIP，经实际添加菜单创建节点组，追加包内原生资产并比较二者网格结果，检查原生 QuadriFlow 对照、目标变化、种子、曲率、上游修改、属性传递、静音、两节点串联、无效输入回滚和恢复。`--stress` 加测 327,680 个三角面。随后另起全新宿主安装相同包，打开保存的示例，比较网格摘要并执行 Cycles CPU 渲染。`--existing 路径` 可以单独重开并验证现有示例。输出保存在指定目录的 `build.json`、`render.json`、`.blend` 和 PNG 中。完整对照需要启用原生 QuadriFlow、Cycles、OpenImageDenoise 的宿主。

## 来源与许可

本插件和 Worker 采用 GPL-3.0-or-later。源码位于 QCycles 的 `tools/qcycles_nodes/packages/src/remesh`。二进制包带有 `LICENSE.txt` 和 `THIRD_PARTY.txt`。分发二进制时请一并提供对应源码和构建说明。

- 使用 Blender `extern/quadriflow` 分支，参考树 `5b7b3c725653cdf12909f6a0278c18baf31be11f`，上游 `27a6867`。`README.blender` 的 MIT 标签与 `LICENSE.txt` 正文有差异，包内按实际三条款及后续 Enhancements 段落完整保留。独立构建仅在构建目录生成移除 MiniSAT 探测的副本，未修改原始库。
- 求解调用顺序和边界约束参考 Blender `intern/quadriflow/quadriflow_capi.cpp`，复用 SDK 的 `QX_wire.hh` 和示例握手代码。独立 Worker 未链接 Blender。
- 内含 LEMON 1.3.1 的 Boost Software License、PCG32 的 Apache-2.0 和最大流补丁的 MIT 声明。Eigen 头文件报告 5.0.1-dev，Blender 固定版本为 `8a1083e9bf41b91fdea6546681f806154efdc25a`，启用 `EIGEN_MPL2_ONLY`。`THIRD_PARTY.txt` 还收录 Eigen 头文件附带的授权与版权声明，包含矩阵求逆、半精度、稀疏求解和排序等代码的上游条款。打包脚本直接从构建用的 Eigen 目录读取这些声明。使用 MSVC 静态运行库，运行时无需安装外部数值库。
