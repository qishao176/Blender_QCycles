# QCycles 外部节点包 · Windows x64

适用于带 [External Node SDK 1.21](../../../doc/qcycles_external_node_sdk_contract.md) 的 QCycles 5.3.1。每个 qx_*.zip 都能单独从磁盘安装，内附 examples、使用说明、属性表和许可。另行解压示例即可打开。ofx_library_builder.zip 是独立工具。下载表中的 ZIP，在偏好设置的「节点扩展」中手动开启「信任节点扩展」，通过「从磁盘安装」或拖入 QCycles 安装并启用。此开关与自动运行 Python 脚本独立。包内有可执行文件，请先核对来源和 [SHA-256](SHA256SUMS.txt)。

[节点自定义属性与几何命名属性](src/ATTRIBUTES.md)列出可编辑的控制项、模拟状态、保留名称及其域和类型。

| 安装包 | 版本 | 功能与运行条件 | 源码 |
| --- | --- | --- | --- |
| [NeDO+](win64/qx_nedo_plus.zip) · [示例](win64/qx_nedo_plus.blend) | 0.4.2 | 布料、碰撞、风场、抓取、撕裂预览。需要自行准备独立 CUDA 环境和权重，包内有准备工具 | [nedo](src/nedo) |
| [SPH](win64/qx_sph.zip) · [示例](win64/qx_sph.blend) | 0.2.1 | SPlisHSPlasH，原生模拟区、发射、消亡、力场与碰撞。需 MSVC、OpenMP 运行库 | [sph](src/sph) |
| [Liquid Surface](win64/qx_surface.zip) · [示例](win64/qx_surface.blend) | 0.1.1 | splashsurf 从点云或顶点生成变拓扑液面和速度、密度列。示例与 SPH 一同使用 | [surface](src/surface) |
| [XPBD](win64/qx_xpbd.zip) · [示例](win64/qx_xpbd.blend) | 0.1.1 | PositionBasedDynamics 布料和绳索，两组原生模拟资产 | [xpbd](src/xpbd) |
| [IPC](win64/qx_ipc.zip) · [示例](win64/qx_ipc.blend) | 0.1.1 | 软四面体与固定仿射刚体接触。需独立 CPython 3.10、pyuipc 1.0.1、NVIDIA CUDA 设备 | [ipc](src/ipc) |
| [Quad Remesh](win64/qx_quad_remesh.zip) · [示例](win64/qx_quad_remesh.blend) | 0.1.1 | 独立 QuadriFlow 进程，重建四边面与输出属性，目标面数为近似值 | [remesh](src/remesh) |
| [Motion Shapes](win64/qx_motion_shapes.zip) · [示例](win64/qx_motion_shapes.blend) | 0.6.1 | NVIDIA CUDA 加速、矢量操作栈、高级描边、钢笔与逐字动画 | [motion](src/motion) |
| [OFX Library](win64/qx_ofx_library.zip) · [示例](win64/qx_ofx_library.blend) | 2.1.1 | 345 个随包入口（含 20 个独立画幅）和 19 个外接入口。保留原节点 ID，另有 [Canvas 示例](win64/OFX%20Canvas.blend) | [library](src/ofx/library) |
| [Spatial Controls](win64/qx_controls.zip) · [示例](win64/qx_controls.blend) | 0.1.1 | 原生动态 Gizmo，按活动物体显示，使用唯一整数点 ID。点选圆环展开移动轴 | [controls](../controls) |

## 分发与运行条件

- **只需安装对应插件**。Spatial Controls、XPBD 和 Quad Remesh 使用 CPU。Motion Shapes 使用 NVIDIA CUDA 驱动。OFX Library 自带三个开源组件，OpenGL 入口另需兼容的显卡驱动。
- **系统运行库**。SPH、Liquid Surface 使用 [Microsoft Visual C++ x64 运行库](https://aka.ms/vs/17/release/vc_redist.x64.exe)，SPH 还使用其中的 VCOMP140。重算 Liquid Surface 示例的上游粒子需要另外启用 SPH。
- **外部推理或求解环境**。IPC 和 NeDO+ 的 ZIP 均附带准备脚本。先解压到临时目录，按下文准备依赖，再启动 QCycles 并从原始 ZIP 安装。仅打开项目或注册节点不会自动联网下载。
- 再分发时保留 ZIP 中的许可、第三方声明和对应源码获取说明。源码与构建脚本见本目录及相邻的 controls。分发修改版本时需提供匹配的源码与修改记录。不要转发绑定个人路径的 ZIP、第三方商业 OFX 或不具备再分发权的模型。

## 打开示例

先启用对应 ZIP，再从文件菜单打开旁边的同名 `.blend`，保留加载界面选项。试验修改请另存副本。示例使用本版 SDK，SPH 需要 `menu_group_v1`。

- NeDO+ 示例接有碰撞、风场和原生查看器。选中布料节点，按 N 打开 NeDO+，点击“查看解算结果”，再预热并手动启动时间线。若编辑器缺少物体上下文，取消固定并选中布料物体。查看器可独立取用结果，也可与下游并联，原有连线保留。
- 时间线和选中节点上方的青绿色线表示 NeDO+ 仍保留的临时预览帧，最多 250 帧。N 面板显示首尾。时间线需开启缓存显示。回退会截断后续记录，停止后清除，不能代替烘焙。
- SPH 与 Liquid Surface 使用同一组 36 帧原生打包粒子。前者实例化粒子，后者从点云重建液面。新建时在几何节点编辑器按 Shift A，进入“SPH · 流体”，选择“流体模拟 · 发射与消亡”。单步组和起始帧回放组也可单独使用。
- XPBD 示例已烘焙 48 帧，IPC 示例已烘焙 14 帧。在保存的时间范围内播放。修改模拟输入前请先另存副本并释放对应烘焙，按顺序播放或重新烘焙后再渲染。保留首帧快门前所需的样本。仅有粒子缓存时，调整区外重建参数可以直接复算。qx_surface.blend 只保存了粒子烘焙，仍需启用 Liquid Surface 并安装 MSVC 运行库。若要交付无需插件的网格序列，在液面下游添加原生 Bake，目标设为 Packed，类型设为 Animation，烘焙并保存副本。更改重建参数后须重烘焙最终网格。
- 几何包内的 assets.blend 可解压后通过文件菜单追加原生节点组，不会自动修改资产库。模拟区保留历史，几何节点组菜单创建可编辑的本地副本。Liquid Surface 也提供直接添加的无状态裸节点。
- Spatial Controls 示例选中散布物体，点击树脚圆环展开移动轴。Motion Shapes 示例在不同帧查看曲线形态。OFX 示例用内嵌色卡测试 Grade，使用随包的 OpenFX-Misc。合成示例可按 F12 渲染。

## IPC 可选依赖

示例查看与重新求解分开验收。已在无插件、无外部运行库的临时配置中复验打包示例的四面体位置、速度和运动模糊出图。启用 IPC 重新求解之前，从插件 ZIP 提取 [prepare_runtime.py](src/ipc/prepare_runtime.py)。下面的命令从源码目录运行，使用解压副本时去掉 src/ipc/ 前缀。由用户在独立的 Windows x64 CPython 3.10 环境中执行下面的准备脚本。它在新目录下从官方 PyPI 取指定版本的预编译包与依赖，记录实际安装清单并探测 CUDA。若 pyuipc/1.0.1 已存在会拒绝覆盖。home.txt 指向本机 Python，不能直接复制到另一台机器。脚本不写全局环境，启动宿主时也要在该进程的环境中提供同一依赖根目录。ZIP 内无 CUDA 库、驱动、Python 或 pyuipc。

~~~powershell
$env:QCYCLES_NODE_DEPS = Join-Path $HOME "QCyclesDependencies"
py -3.10 -B src/ipc/prepare_runtime.py $env:QCYCLES_NODE_DEPS
py -3.10 -B src/ipc/prepare_runtime.py --check $env:QCYCLES_NODE_DEPS
# 准备成功后，从同一个窗口启动实际的 QCycles
& "D:\QCycles\blender.exe"
~~~

[软刚接触边界](src/ipc/README.md) · [364 项 OFX 矩阵](src/ofx/library/tests/matrix.csv) · [OFX 复现与已知差异](src/ofx/library/tests/README.md)

## 动画与效果

只需安装 Motion Shapes 0.6.1 ZIP。请重启到更新后的 QCycles，再拖入 ZIP 并启用。13 个效果在首次求值时优先使用 NVIDIA CUDA，运行只需兼容驱动。若设备明确不可用且 CPU 重试成功，本次启用期间沿用 CPU。重新启用插件可重新探测。部分几何准备和大半径倒角仍由 CPU 计算。详见[实测和限制](Motion-GPU.md)。

打开示例后按 F12 查看当前帧。选中合成器节点，按 N 打开「运动图形」，把鼠标停在数值上按 I 可打帧。

| 可编辑示例 | 试一试 | 帧数 |
| --- | --- | --- |
| [Phase](win64/Motion-Phase.blend) | 选中矢量栈，调整旋转或移动第三层，让同一条椭圆组成 43 道轮廓。 | 96 |
| [Pulse](win64/Motion-Pulse.blend) | 调整高级描边的端帽、线型和虚线位移。 | 72 |
| [Kinetic](win64/Motion-Kinetic.blend) | 展开逐字动画，移动选择器范围或给单字打帧。 | 96 |
| [Orbit](win64/Motion-Orbit.blend) | 查看环形阵列、弧线与逐字入场。打开时停在第 49 帧。 | 96 |

[钢笔练习](win64/qx_motion_shapes.blend) 保留了原生曲线和形态键。所有示例均为每秒 24 帧。

- **预览此节点** 可选择图像、填充或描边等输出，优先复用原生查看器，保留多选和原输出。最终渲染请接到组输出。手动运行模式需点击标题栏的运行按钮。
- **从原始曲线创建矢量栈** 后，按从上到下的顺序应用操作。A 到 H 八个槽位支持 11 种操作，包括变换、重复、扭转、圆角、抖动、反转、顶点宽度及逐条或依次裁切。箭头换序时连线和关键帧跟随原槽。移除带绑定的层后可恢复，解除绑定才能释放槽位。非零环绕可合并同向轮廓，奇偶规则可镂空。裁切成开放路径后只画描边。
- **从原始曲线添加高级描边** 后，可选平头、圆头、方头与斜接、圆角、斜角。三段虚线的长度、间隔和位移可打帧。端点半径跟随原生形态键。创建新分支时共享原始曲线，沿用公共输入连线和常量当前值。原节点的常量动画与额外变形不会自动复制。
- **矢量重复器** 在绘制前变换路径。**图像重复器** 可以叠加透明度，支持末份淡入。两者最多 256 份。复杂度超出预算时请减少副本、分段或线宽。遮罩支持并、减、交、差异。可接渐变或径向填充和描边。
- **逐字动画** 创建原生合成节点组，可自动给进度打帧。支持按字数折行、行对齐、随机顺序和最多三组独立选择器。用 N 面板选择单字，修改位移、旋转、缩放、颜色和透明度。共享组的副本会共享单字修改。旧组保留原结构，新控制项需新建组。
- **沿曲线排字** 需要只有一条贝塞尔样条的共享曲线物体，沿切线单行排版。每组最多 64 个 Unicode 码点，空格占一槽，超出部分截断。中文需选支持相应字形的字体。复杂连字或双向排版请用原生整段文字。

## 钢笔和新建曲线

Motion Shapes 0.6.1 需要支持 `curve_splines_v1` 的新宿主。OFX Library 2.1.1 需要 `curve_defaults_v1`、`typed_inputs_v1` 和 `image_domain_v1`。Motion Shapes 的节点数据、运算程序和示例沿用原版。安装版本与节点协议标识分别管理，检查记录里的 0.2.0 和 2.0.0 是协议版本。

- 在合成器添加曲线节点时自动分配独立数据。选取框下的 **＋ 新建** 随时可以按预设重新创建并绑定，旧曲线不会被改写。原生采样曲线引用物体，曲线位置引用 NURBS 数据，运动图形使用二维贝塞尔，OFX 根据当前通道建立折线。共享已有曲线的入口保留共享关系。
- 在合成器按 **N → 运动图形**。面板第一项随选中状态切换。未选中可编辑的形状时点 **新建钢笔路径**，选中形状后点 **钢笔画布** 编辑已有曲线。草稿中点 **返回钢笔画布** 继续绘制。再次打开会复用已有查看器，保留原输出连线。
- 在独立画布按 **N → 运动图形 → 钢笔工具**，可用 **新样条**、**另画路径**、形态键和草稿操作。合成器和图像编辑器的顶栏保持 Blender 原样。
- 添加节点、开启钢笔和 **预览此节点** 都会保留合成器背景图开关。已有图像编辑器可直接显示 Viewer。需要在合成器上编辑时，请手动开启背景图和操控器。
- 钢笔默认等长对称拖动手柄，Alt 拖手柄可单独调整一侧。在独立画布完成草稿后，选点按 **V** 可切换对称、对齐、自由、自动、矢量。对齐保留另一侧的长度。关闭钢笔改用原生查看器操控器时遵循 Blender 的原生手柄类型。
- 从空白处直接拖框或按 **B** 后拖框。Shift 加选，Ctrl 减选，Shift 单击切换单点。按 **G / R / S** 移动、旋转、缩放所选点和手柄，跨样条共用选点中心。左键或 Enter 确认，右键或 Esc 取消。形态键记录坐标，手柄模式由各帧共用。
- English UI follows Blender. Use **N → Motion Graphics → Pen Canvas**. Select points with **B**, transform with **G / R / S**, and choose a handle type with **V**. Preview Node keeps the backdrop setting intact.
- 在独立画布上单击落点，按住拖动拉出切线，点绿色首点闭合，Enter 完成开放路径，Backspace 撤回一点，Esc 放弃草稿。草稿只在本次编辑中保留，先完成再保存。另画路径完成后绑定一条新曲线，旧曲线的动画不迁移。
- 按住 Alt 查看左下角操作提示。选中开放路径首点向前延伸，尾点向后延伸。中间点或闭合路径从所选点后插入，保留后段，允许交叉。Alt 点线段优先原位分割。Alt 拖动新点可拉手柄。
- 左键点画布空白处取消选点，再 Alt 单击空白处，或点击 **新样条**，可在相同 Curve 内画另一条路径。Enter 完成或点首点闭合。N 面板切换、删除样条。开放样条只描边，闭合样条按奇偶规则填充，可做镂空。新增样条一次草稿最多 1002 个点。拓扑变化同步所有形态键。
- 选点后按 **Alt + S**，左右移动调整半径，Shift 精调，左键或 Enter 确认，Esc 或右键取消。N 面板点半径可输入准确数值。半径 1 保持节点描边宽度，0 可收尖。确认后写入原生半径，已有形态键时自动记录当前帧。
- 完成后左键选顶点，按 Delete 删点。开放路径至少保留两个点，闭合曲线至少三个。拖动顶点移动它，Alt 拖顶点拉出切线，Alt 拖手柄单独调整一侧。K 记录形态键，N 打开运动图形面板。原合成背板上请先点中控制点，未进入钢笔编辑时 Delete 仍是 Blender 的删除节点快捷键。节点遮挡控制点时请使用独立画布。

## OFX 使用方法

**直接安装 qx_ofx_library.zip**。在本机可写的扩展仓库启用后，插件根据实际安装位置自动生成 loader.dat。无需安装 Natron、设置 OFX_PLUGIN_PATH 或向系统 OFX 目录复制文件。更换目录后重新启用即可。原工程使用的 qx_ofx_library@2.0.0、插槽和连线保持不变。二进制摘要不匹配时不会加载对应文件。

- 随包的 Misc 有 275 个入口，含 20 个独立画幅。CImg 有 68 个入口。Shadertoy 提供 CPU 和 OpenGL 两条路径，使用本包的 15 份着色器预设。总计 345 个入口，包含版本和计算路径变体。要求 Windows x64 及 SSE4.2。使用上游 CI 构建，未捆绑上游第三方着色器预设集。
- 另外保留 15 个 [BaldavengerOFX](https://github.com/baldavenger/BaldavengerOFX/tree/3360e980f29772a8644cb28538af81e95d01034f) 入口和 [GPUGain](https://github.com/AcademySoftwareFoundation/openfx/tree/aace78e0b263f3b3b63d5e6df5af345b2847c10f/Support/Plugins/GPUGain) 的 4 个计算入口。它们对应单独构建的二进制，涉及静态 CUDA 运行库或额外源码条款，未随包提供。这 19 项不计入开箱可用数。OFX 面板会隐藏缺失项，已保存的节点仍保留。打开「计算诊断与本地依赖」查看状态。
- OpenFX-Misc 来源为 [68844cf 对应源码与构建脚本](https://github.com/NatronGitHub/openfx-misc/releases/download/natron-sources/openfx-misc-68844cfa7dbfbb6967b33dc73820de5d620c3f6f-src.tar.xz)。源归档 SHA-256 为 10f6f08e0cc51eac1843f0e09b9f12b45313d628d61dd10e5034bd5f571b26cc。包内 ofx/openfx-misc-testing 下保留了 SOURCES.txt、sources/SOURCES-MANIFEST.txt、LICENSES 和镜像位置，包括依赖的源码与构建信息。详见 [源代码归档](https://github.com/NatronGitHub/openfx-misc/releases/tag/natron-sources) 和 [第三方源归档](https://github.com/NatronGitHub/openfx-misc/releases/tag/natron-sources-upstream-1)。

**自有插件建议使用 [OFX Library 建包工具](win64/ofx_library_builder.zip)**。解压后运行 `Build_OFX.cmd`，需 Python 3.10+ 和 Tk。手动添加已信任并允许在独立宿主中运行的 Win64 OFX，扫描后勾选需要的条目，生成新的本机节点 ZIP。扫描会执行插件代码。包记录本机路径和文件摘要，换机器或升级插件后需重新生成。建包工具单独运行，无需安装到 Blender。

已有完全匹配的可选组件时，默认从 C:\Program Files\Common Files\OFX\Plugins 下的标准 bundle 目录读取。也可以在仓库的 tools/qcycles_nodes/packages 中用 [bind_ofx.py](bind_ofx.py) 绑定不同的本地路径，保留随包的核心效果。只适用于[同一摘要](src/ofx/library/presets/qx_ofx_library/catalog.json)的文件。其他版本请使用建包工具扫描为独立节点。以下命令仅生成本机专用 ZIP，不能作为分发包。

~~~powershell
python -B bind_ofx.py local.zip "D:\OFX\GPUGain.ofx.bundle\Contents\Win64\GPUGain.ofx"
~~~

## NeDO+ 使用方法

在启动 QCycles 前将环境变量 `QX_NEDO_ROOT` 设为可信的本地绝对路径。该目录下需要两个子目录。

- `runtime` 包含独立的 64 位 Python 3.11、python311.dll 及依赖。验证环境使用 PyTorch 2.7.0+cu128、Warp 1.18.0、NumPy 1.26.4、SciPy 1.15.1 和上游推理依赖。
- `upstream` 包含 [NeDO 源码](https://github.com/zhojyu/nedo/tree/c9134bfb432291fb196ecbac6e19c8f402718c62)、config.yaml 和 checkpoints/2026-12-05.pt。按上游说明取得模型并核对使用条件。插件检查权重摘要，仓库不附权重、数据集或 Python 环境。

**新电脑准备**。在已有 Windows x64 标准 CPython 3.11（带开发头和 pip）和兼容 NVIDIA 驱动的机器上，从上游取得 [固定提交的 ZIP](https://codeload.github.com/zhojyu/nedo/zip/c9134bfb432291fb196ecbac6e19c8f402718c62) 并确认使用条件。将其保存为 nedo.zip。脚本只接受指定归档及模型摘要。在插件解压目录运行下列命令。首次准备会从 PyPI 与 PyTorch 官方站下载运行库，需预留数 GB。已有环境只运行 --check。脚本不修改 Blender 的 Python、不写全局环境变量。

~~~powershell
$env:QX_NEDO_ROOT = Join-Path $HOME "QCyclesDependencies\NeDO"
py -3.11 -B prepare_nedo.py $env:QX_NEDO_ROOT --source .\nedo.zip
py -3.11 -B prepare_nedo.py $env:QX_NEDO_ROOT --check
& "D:\QCycles\blender.exe"
~~~

本插件通过指定版本的源码直接调用推理模块，独立 Python 3.11 配置与上游训练项目声明的 Python 3.12+ 环境不同。--check 检查解释器、必需模块布局与权重摘要，GPU 和实际解算请在插件中预热后确认。

在几何节点编辑器选中布料节点，打开 N 面板，点击预热，再选择实时或时间线播放。时间线预览请逐帧播放，抓取事件未写入正式模拟区烘焙。

## 验证

在此目录运行 `python -B verify.py "D:\QCycles\blender.exe"`。脚本使用独立工厂配置离线安装 [win64](win64) 下的节点包，逐个创建并移除节点，检查原生资产、组菜单及示例。加上 `--deps $env:QCYCLES_NODE_DEPS` 检查全部 9 包、387 个入口及 14 个示例。未提供此参数时明确跳过 IPC 安装与示例。请只用可信的本地构建和发布文件。检查包含 18 个外部曲线条目的默认值、菜单入口和独立新建。

运行 `python -B verify_motion_render.py "D:\QCycles\blender.exe" --gpu` 可分别检查 CPU 渲染与 GPU 合成传输。无 GPU 时省略最后一个参数。

运行 `python -B verify_motion_ui.py "D:\QCycles\blender.exe"` 可在临时配置下打开测试窗口，使用 Blender 内部事件测试原生曲线节点、钢笔画布、增删点、手柄、形态键、撤销重做和退出。请让窗口保持可见，等待测试自动关闭。

注册、实际运算和数值对照分开记录。此前的 NeDO+ 预览与本次正式模拟区使用不同的时间与缓存机制。

## 源码重建

### 重新生成分发 ZIP

现有仓库已包含审核过的 Windows 构建。运行 `python -B distribute.py --out dist-release`，从当前 win64 和源码生成九个独立 ZIP、一个建包工具及十四个同名或补充示例，并写出 SHA256SUMS.txt。目标必须为新目录。脚本仅读取本地文件，不执行插件或编译。发布前在匹配的宿主上运行 verify.py 和 OFX 画幅检查。

若从下方步骤的编译产物开始，请把九个插件 ZIP、建包工具及所有示例放在同一个可信目录，另传 `--base 该目录 --misc 上游ZIP`。原始 [OpenFX-Misc Windows x64 MSVC 构建](https://github.com/NatronGitHub/openfx-misc/releases/tag/natron_testing) 的文件名为 openfx-misc-build-windows_msvc_x64-testing.zip，SHA-256 为 732554afd24d655a3585341ef06ffa0fed54c41d93c8105e854039b367d1302a。同名 CI 文件会更新。若不匹配，请使用当前发布包作为基底，不能直接替换二进制摘要。

### 重新编译 Worker

从同一提交检出仓库，在 VS 2022 x64 Native Tools 终端进入 `tools\qcycles_nodes\packages`。Python 3.10+，每次指定空的输出目录或使用默认 dist 下未占用的文件名。源码与 ZIP 一同提供。重建 Motion Shapes 时需在 PATH 中提供 nvcc，验证使用 CUDA Toolkit 12.9 和 MSVC 14.44。

~~~bat
python -B build.py controls
python -B build.py motion
python -B build.py nedo
~~~

OFX 需设置 `OFX` 指向 [ASWF OpenFX](https://github.com/AcademySoftwareFoundation/openfx/tree/aace78e0b263f3b3b63d5e6df5af345b2847c10f) 根目录，`VIEW_HEADERS` 指向 [OpenFX-Misc](https://github.com/NatronGitHub/openfx-misc/tree/68844cfa7dbfbb6967b33dc73820de5d620c3f6f) 对应的 openfx/include，含 nuke/fnOfxExtensions.h。设置 `QX_CUDA` 指向含 CUDA 和 OpenCL 头的工具包根目录，验证使用 12.9。执行 `python -B build.py library` 生成预设和建包工具。预设清单、插槽与目录快照均随源码提供。参阅 [OFX 版权声明](src/ofx/library/NOTICE.txt)。

SPH 另需 CMake、Ninja、Git。为避免 Windows 深路径限制，可将 src/sph 复制到短路径后在该目录执行下列命令。核对 [SPlisHSPlasH 3.0.0 源码](https://github.com/InteractiveComputerGraphics/SPlisHSPlasH/tree/043c373094728d599f4b3999a043fe6520bae662) 版本。CMake 获取固定版本的依赖。pack.py 仅刷新许可证，回到本目录以 build_liquids.py 创建含原生资产的包。下方使用 PowerShell，$blender、$splashsurf、$pbd 和 $sphWorker 指向已核对的宿主、两个源仓库及编译后的 worker.exe。

~~~bat
git clone --branch 3.0.0 --depth 1 https://github.com/InteractiveComputerGraphics/SPlisHSPlasH.git upstream
git -C upstream rev-parse HEAD
.\native.cmd
.\compile.cmd
python -B pack.py
~~~

从本目录运行。splashsurf 使用 [c648496](https://github.com/InteractiveComputerGraphics/splashsurf/tree/c648496678dfe31a899391957c62ed9878de729f) 的干净检出、随附 Cargo.lock、Rust MSVC x64 和 MSVC 14.44。XPBD 使用 [PositionBasedDynamics 2.2.2](https://github.com/InteractiveComputerGraphics/PositionBasedDynamics/tree/f8bf0670f95d94cd3231fedc3777c193dc369e02)。重拓扑采用 Blender 树内 QuadriFlow，见[构建与许可](src/remesh/README.md)。IPC 的外部依赖采用 [pyuipc 1.0.1](https://pypi.org/project/pyuipc/1.0.1/)。

~~~powershell
python -B build_liquids.py sph --host $blender --sph-worker $sphWorker --out dist
python -B build_liquids.py surface --host $blender --splashsurf $splashsurf --out dist
python -B build_liquids.py ipc --host $blender --out dist
python -B src/xpbd/build.py --blender $blender --pbd $pbd --out dist
python -B examples/verify.py $blender example-run --packages dist
py -3.10 -I -S -B examples/compare_ipc.py example-run
~~~

示例生成脚本的 studio 与 ipc 步骤使用 OptiX，默认全流程需要上述 IPC 依赖。无 IPC 时可用 --steps common forces flow studio reopen bake offline。无 OptiX 时可将 win64/qx_surface.blend 复制到新建的空输出目录，只运行 --steps reopen bake offline，沿用默认 win64 下的 ZIP。offline 依赖前两步生成的参考图与最终网格烘焙。

SPH 静态链接依赖的源码见上述上游树（含 [Eigen 等](https://github.com/InteractiveComputerGraphics/SPlisHSPlasH/tree/043c373094728d599f4b3999a043fe6520bae662/extern)）、[CompactNSearch](https://github.com/InteractiveComputerGraphics/CompactNSearch/tree/4d07da2ed7c3f7fe084c9b7f22273d045d7ead51)、[Discregrid](https://github.com/InteractiveComputerGraphics/Discregrid/tree/ddf20dc0480874bf02e0bdc6ded76c1f101b17fb) 和 [GenericParameters](https://github.com/InteractiveComputerGraphics/GenericParameters/tree/a4e2744eea526270cfe38b826440d09f66473316)。见[第三方声明](src/sph/THIRD_PARTY.txt)。

各扩展以清单和源码中的许可声明为准。随附 [GPL-2.0-or-later](GPL-2.0-or-later.txt) 和 [GPL-3.0-or-later](GPL-3.0-or-later.txt)。
