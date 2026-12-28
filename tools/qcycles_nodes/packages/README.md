# QCycles 外部节点包 · Windows x64

适用于带 [External Node SDK 1.20](../../../doc/qcycles_external_node_sdk_contract.md) 的 QCycles 5.3.1。每项只保留一个当前版本。下载表中的 ZIP，在偏好设置中允许可信节点扩展，再拖入 QCycles 安装并启用。包内有可执行文件，请先核对来源和 [SHA-256](SHA256SUMS.txt)。

| 安装包 | 版本 | 功能与运行条件 | 源码 |
| --- | --- | --- | --- |
| [NeDO+](win64/qx_nedo_plus.zip) · [示例](win64/qx_nedo_plus.blend) | 0.4.1 | 布料、碰撞、风场、抓取、撕裂预览。需要自行准备下述 CUDA 运行环境和权重 | [nedo](src/nedo) |
| [SPH](win64/qx_sph.zip) · [示例](win64/qx_sph.blend) | 0.1.1 | CPU 粒子流体。几何节点添加菜单中使用单步流体或起始帧回放节点组。需 MSVC、OpenMP 运行库 | [sph](src/sph) |
| [Motion Shapes](win64/qx_motion_shapes.zip) · [示例](win64/qx_motion_shapes.blend) | 0.6.0 | NVIDIA CUDA 加速、矢量操作栈、高级描边、钢笔与逐字动画 | [motion](src/motion) |
| [OFX Library](win64/qx_ofx_library.zip) · [示例](win64/qx_ofx_library.blend) | 2.0.2 | 适配当前分支的标准版，协议包键 2.0.0。344 个预设条目需匹配的本地 OFX 插件 | [library](src/ofx/library) |
| [Spatial Controls](win64/qx_controls.zip) · [示例](win64/qx_controls.blend) | 0.1.0 | 原生动态 Gizmo，按活动物体显示，使用唯一整数点 ID。点选圆环展开移动轴 | [controls](../controls) |

## 打开示例

先启用对应 ZIP，再从文件菜单打开旁边的同名 `.blend`，保留加载界面选项。试验修改请另存副本。示例使用本版 SDK，SPH 需要 `menu_group_v1`。

- NeDO+ 示例接有碰撞、风场和原生查看器。选中布料节点，按 N 打开 NeDO+，点击“查看解算结果”，再预热并手动启动时间线。若编辑器缺少物体上下文，取消固定并选中布料物体。查看器可独立取用结果，也可与下游并联，原有连线保留。
- 时间线和选中节点上方的青绿色线表示 NeDO+ 仍保留的临时预览帧，最多 250 帧。N 面板显示首尾。时间线需开启缓存显示。回退会截断后续记录，停止后清除，不能代替烘焙。
- SPH 示例从起始帧播放，使用原生模拟区，未预烘焙。新建时在几何节点编辑器按 Shift A，进入“SPH · 流体”，选择“单步流体”或“起始帧回放”。
- Spatial Controls 示例选中散布物体，点击树脚圆环展开移动轴。Motion Shapes 示例在不同帧查看曲线形态。OFX 示例用内嵌色卡测试 Grade，仍需路径和版本匹配的 OpenFX-Misc。合成示例可按 F12 渲染。

## 动画与效果

只安装一个 Motion Shapes 0.6.0 ZIP。请重启到更新后的 QCycles，再拖入 ZIP 并启用。13 个效果在首次求值时优先使用 NVIDIA CUDA，运行只需兼容驱动。若设备明确不可用且 CPU 重试成功，本次启用期间沿用 CPU。重新启用插件可重新探测。部分几何准备和大半径倒角仍由 CPU 计算。详见[实测和限制](Motion-GPU.md)。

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

Motion Shapes 0.6.0 需要支持 `curve_splines_v1` 的新宿主。OFX Library 2.0.2 需要包含 `curve_defaults_v1` 的宿主。请退出旧版本，启动更新后的 QCycles，再安装新版运动图形 ZIP。安装版本与节点协议标识分别管理，检查记录里的 0.2.0 和 2.0.0 是协议版本。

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

**自有插件建议使用 [OFX Library 建包工具](win64/ofx_library_builder.zip)**。解压后运行 `Build_OFX.cmd`，需 Python 3.10+ 和 Tk。手动添加已信任并允许在独立宿主中运行的 Win64 OFX，扫描后勾选需要的条目，生成新的本机节点 ZIP。扫描会执行插件代码。包记录本机路径和文件摘要，换机器或升级插件后需重新生成。建包工具单独运行，无需安装到 Blender。

预设包适合使用与[目录快照](src/ofx/library/presets/qx_ofx_library/catalog.json)相同版本的用户。默认从 `C:\Program Files\Common Files\OFX\Plugins\名称.ofx.bundle\Contents\Win64\名称.ofx` 取用，按 SHA-256 核对。目录不同可在本目录用下列命令生成新 ZIP。可同时指定多个文件，未指定的保留默认路径。缺失或版本不符的效果无法运算。仓库不含第三方 OFX 插件、厂商运行库或驱动。

~~~powershell
python -B bind_ofx.py local.zip "D:\OFX\Misc.ofx.bundle\Contents\Win64\Misc.ofx"
~~~

## NeDO+ 使用方法

在启动 QCycles 前将环境变量 `QX_NEDO_ROOT` 设为可信的本地绝对路径。该目录下需要两个子目录。

- `runtime` 包含独立的 64 位 Python 3.11、python311.dll 及依赖。验证环境使用 PyTorch 2.7.0+cu128、Warp 1.18.0、NumPy 1.26.4、SciPy 1.15.1 和上游推理依赖。
- `upstream` 包含 [NeDO 源码](https://github.com/zhojyu/nedo/tree/c9134bfb432291fb196ecbac6e19c8f402718c62)、config.yaml 和 checkpoints/2026-12-05.pt。按上游说明取得模型并核对使用条件。插件检查权重摘要，仓库不附权重、数据集或 Python 环境。

在几何节点编辑器选中布料节点，打开 N 面板，点击预热，再选择实时或时间线播放。时间线预览请逐帧播放，抓取事件未写入正式模拟区烘焙。

## 验证

在此目录运行 `python -B verify.py "D:\QCycles\blender.exe"`。脚本使用独立工厂配置离线安装 [win64](win64) 下的五个节点包，逐个创建并移除节点，检查 SPH 的两个组入口，再打开九个示例核对节点包标识。请只用可信的本地构建和发布文件。见[安装记录](verification.txt)。检查包含 18 个外部曲线条目的默认值、菜单入口和独立新建。

运行 `python -B verify_motion_render.py "D:\QCycles\blender.exe" --gpu` 可分别检查 CPU 渲染与 GPU 合成传输。无 GPU 时省略最后一个参数。

运行 `python -B verify_motion_ui.py "D:\QCycles\blender.exe"` 可在临时配置下打开测试窗口，使用 Blender 内部事件测试原生曲线节点、钢笔画布、增删点、手柄、形态键、撤销重做和退出。请让窗口保持可见，等待测试自动关闭。

本次安装和创建检查覆盖 361 个节点条目，其中 OFX 含版本、设备变体。另测了 NeDO+ 时间线播放、抓取、滚轮和暂停。用本地 OpenFX-Misc 重新绑定路径后，Grade、Invert、Mirror 共五个入口分别完成两次 CPU 测试。建包工具用 GPUGain 生成了本机 ZIP。创建成功不能证明每项效果、所有设备或生产场景渲染正确。

## 源码重建

从同一提交检出仓库，在 VS 2022 x64 Native Tools 终端进入 `tools\qcycles_nodes\packages`。Python 3.10+，每次指定空的输出目录或使用默认 dist 下未占用的文件名。源码与 ZIP 一同提供。重建 Motion Shapes 时需在 PATH 中提供 nvcc，验证使用 CUDA Toolkit 12.9 和 MSVC 14.44。

~~~bat
python -B build.py controls
python -B build.py motion
python -B build.py nedo
~~~

OFX 需设置 `OFX` 指向 [ASWF OpenFX](https://github.com/AcademySoftwareFoundation/openfx/tree/aace78e0b263f3b3b63d5e6df5af345b2847c10f) 根目录，`VIEW_HEADERS` 指向 [OpenFX-Misc](https://github.com/NatronGitHub/openfx-misc/tree/68844cfa7dbfbb6967b33dc73820de5d620c3f6f) 对应的 openfx/include，含 nuke/fnOfxExtensions.h。设置 `QX_CUDA` 指向含 CUDA 和 OpenCL 头的工具包根目录，验证使用 12.9。执行 `python -B build.py library` 生成预设和建包工具。预设清单、插槽与目录快照均随源码提供。参阅 [OFX 版权声明](src/ofx/library/NOTICE.txt)。

SPH 另需 CMake、Ninja、Git。为避免 Windows 深路径限制，可将 src/sph 复制到短路径后在该目录执行下列命令。核对 [SPlisHSPlasH 3.0.0 源码](https://github.com/InteractiveComputerGraphics/SPlisHSPlasH/tree/043c373094728d599f4b3999a043fe6520bae662) 版本。CMake 获取固定版本的依赖。pack.py 输出 dist/qx_sph.zip。

~~~bat
git clone --branch 3.0.0 --depth 1 https://github.com/InteractiveComputerGraphics/SPlisHSPlasH.git upstream
git -C upstream rev-parse HEAD
native.cmd
compile.cmd
python -B pack.py
~~~

SPH 静态链接依赖的源码见上述上游树（含 [Eigen 等](https://github.com/InteractiveComputerGraphics/SPlisHSPlasH/tree/043c373094728d599f4b3999a043fe6520bae662/extern)）、[CompactNSearch](https://github.com/InteractiveComputerGraphics/CompactNSearch/tree/4d07da2ed7c3f7fe084c9b7f22273d045d7ead51)、[Discregrid](https://github.com/InteractiveComputerGraphics/Discregrid/tree/ddf20dc0480874bf02e0bdc6ded76c1f101b17fb) 和 [GenericParameters](https://github.com/InteractiveComputerGraphics/GenericParameters/tree/a4e2744eea526270cfe38b826440d09f66473316)。见[第三方声明](src/sph/THIRD_PARTY.txt)。

各扩展以清单和源码中的许可声明为准。随附 [GPL-2.0-or-later](GPL-2.0-or-later.txt) 和 [GPL-3.0-or-later](GPL-3.0-or-later.txt)。
