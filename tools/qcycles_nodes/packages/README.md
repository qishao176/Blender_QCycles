# QCycles 外部节点包 · Windows x64

适用于带 [External Node SDK 1.20](../../../doc/qcycles_external_node_sdk_contract.md) 的 QCycles 5.3.1。每项只保留一个当前版本。下载表中的 ZIP，在偏好设置中允许可信节点扩展，再拖入 QCycles 安装并启用。包内有可执行文件，请先核对来源和 [SHA-256](SHA256SUMS.txt)。

| 安装包 | 版本 | 功能与运行条件 | 源码 |
| --- | --- | --- | --- |
| [NeDO+](win64/qx_nedo_plus.zip) · [示例](win64/qx_nedo_plus.blend) | 0.4.1 | 布料、碰撞、风场、抓取、撕裂预览。需要自行准备下述 CUDA 运行环境和权重 | [nedo](src/nedo) |
| [SPH](win64/qx_sph.zip) · [示例](win64/qx_sph.blend) | 0.1.1 | CPU 粒子流体。几何节点添加菜单中使用单步流体或起始帧回放节点组。需 MSVC、OpenMP 运行库 | [sph](src/sph) |
| [Motion Shapes](win64/qx_motion_shapes.zip) · [示例](win64/qx_motion_shapes.blend) | 0.4.0 | 合成器矢量图形、钢笔、曲线形态键。多样条、Alt + S 半径、路径效果、逐字动画与重复器 | [motion](src/motion) |
| [OFX Library](win64/qx_ofx_library.zip) · [示例](win64/qx_ofx_library.blend) | 2.0.2 | 适配当前分支的标准版，协议包键 2.0.0。344 个预设条目需匹配的本地 OFX 插件 | [library](src/ofx/library) |
| [Spatial Controls](win64/qx_controls.zip) · [示例](win64/qx_controls.blend) | 0.1.0 | 原生动态 Gizmo，按活动物体显示，使用唯一整数点 ID。点选圆环展开移动轴 | [controls](../controls) |

## 打开示例

先启用对应 ZIP，再从文件菜单打开旁边的同名 `.blend`，保留加载界面选项。试验修改请另存副本。示例使用本版 SDK，SPH 需要 `menu_group_v1`。

- NeDO+ 示例接有碰撞、风场和原生查看器。选中布料节点，按 N 打开 NeDO+，点击“查看解算结果”，再预热并手动启动时间线。若编辑器缺少物体上下文，取消固定并选中布料物体。查看器可独立取用结果，也可与下游并联，原有连线保留。
- 时间线和选中节点上方的青绿色线表示 NeDO+ 仍保留的临时预览帧，最多 250 帧。N 面板显示首尾。时间线需开启缓存显示。回退会截断后续记录，停止后清除，不能代替烘焙。
- SPH 示例从起始帧播放，使用原生模拟区，未预烘焙。新建时在几何节点编辑器按 Shift A，进入“SPH · 流体”，选择“单步流体”或“起始帧回放”。
- Spatial Controls 示例选中散布物体，点击树脚圆环展开移动轴。Motion Shapes 示例在不同帧查看曲线形态。OFX 示例用内嵌色卡测试 Grade，仍需路径和版本匹配的 OpenFX-Misc。合成示例可按 F12 渲染。

## 动画与效果

打开 [Orbit 动效示例](win64/Motion-Orbit.blend)，按 F12 看当前帧。第 1 到 96 帧演示逐字入场、环形阵列、动态弧线和形态键。起始显示第 49 帧。旁边的 qx_motion_shapes.blend 仍是钢笔与形态键练习。

在合成器按 N，打开「运动图形」。以下按钮保留原输出，结果接到查看器预览，接到组输出参与渲染。把鼠标停在参数上按 I 可记录动画。

- **从曲线添加路径效果** 与原形状共享数据块。创建时复制常量并保留已连接的输入来源。原节点上的常量动画不会自动复制。可先做锯齿、直边圆角、收缩膨胀、扭转和抖动，再修剪描边。钢笔显示变形前的路径。将场景时间的秒输出连接到抖动时间可播放，种子固定时可重现。
- **修剪与虚线** 的偏移按圈计算，可跨过接缝。起点和终点取 0 到 1，终点不大于起点时无描边。虚线长度和间隔均大于零时生效，位移按像素计算。起点渐细与终点渐细按可见弧长占比控制。宽度波动和波长叠加到顶点半径上。每条样条各自计长。
- **重复器** 适用于首个输出为图像的节点。复制数包含原图，支持小数末份淡入。每份累加平移、旋转，缩放按乘数累积。将位移设为零，旋转设为 360° 除以份数，调节轴心可做环形阵列。使用预乘 RGBA，后面的副本在上，超出画布的部分裁切。单次至多 256 份，并限制变换采样总量。
- **径向填充与描边** 从形状遮罩生成，可接底图和两端颜色。中心坐标相对画面中心，半径单位为像素。遮罩组合提供并、减、交和差异。
- **逐字动画** 创建原生合成节点组，默认从当前帧到 36 帧后记录进度。起点到进度之间的字可见。反向切换顺序，过渡字数控制同时入场的范围。字号、字距、入场高度、角度、缩放、颜色和位置可打帧。单行等距，最多 64 个字符槽。更长文字需另建组，复杂字形、连字和双向文本请用原生整段文字。中文请在字体插槽选择有对应字形的字体。
- **沿曲线排字** 选择仅有一条样条的共享曲线物体对应节点。可调整路径中心、路径字距和跟随切线。采样使用原生曲线物体的世界变换，形状绘制使用局部坐标。创建时闭合的路径按圈回绕，开放路径在端点截停。改变开闭状态后需要重新建组。

当前路径效果按固定顺序执行。重复器使用已渲染图像。尚无任意顺序矢量操作栈、精确矢量布尔与等距偏移、多段虚线样式、独立端帽与连接样式、任意多重文字选择器和模板交换。图形运算在 CPU Worker 中执行，GPU 合成器通过传输接口使用结果。

## 钢笔和新建曲线

Motion Shapes 0.4.0 需要支持 `curve_splines_v1` 的新宿主。OFX Library 2.0.2 需要包含 `curve_defaults_v1` 的宿主。请退出旧版本，启动更新后的 QCycles，再安装新版运动图形 ZIP。安装版本与节点协议标识分别管理，检查记录里的 0.2.0 和 2.0.0 是协议版本。

- 在合成器添加曲线节点时自动分配独立数据。选取框下的 **＋ 新建** 随时可以按预设重新创建并绑定，旧曲线不会被改写。原生采样曲线引用物体，曲线位置引用 NURBS 数据，运动图形使用二维贝塞尔，OFX 根据当前通道建立折线。共享已有曲线的入口保留共享关系。
- 在可编辑的合成树里，未选中运动图形节点时点标题栏的 **新建钢笔路径**。选中形状后点 **钢笔画布** 编辑现有曲线，在画布标题栏点 **另画路径** 开始草稿。可复用已有的查看器图像。若已有查看器连接了其他结果，请按需手动接线，工具会保留原来的连线。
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

在此目录运行 `python -B verify.py "D:\QCycles\blender.exe"`。脚本使用独立工厂配置离线安装 [win64](win64) 下的五个节点包，逐个创建并移除节点，检查 SPH 的两个组入口，再打开六个示例核对节点包标识。请只用可信的本地构建和发布文件。见[安装记录](verification.txt)。检查包含 16 个外部曲线条目的默认值、菜单入口和独立新建。

运行 `python -B verify_motion_render.py "D:\QCycles\blender.exe" --gpu` 可分别检查 CPU 渲染与 GPU 合成传输。无 GPU 时省略最后一个参数。

运行 `python -B verify_motion_ui.py "D:\QCycles\blender.exe"` 可在临时配置下打开测试窗口，使用 Blender 内部事件测试原生曲线节点、钢笔画布、增删点、手柄、形态键、撤销重做和退出。请让窗口保持可见，等待测试自动关闭。

本次安装和创建检查覆盖 359 个节点条目，其中 OFX 含版本、设备变体。另测了 NeDO+ 时间线播放、抓取、滚轮和暂停。用本地 OpenFX-Misc 重新绑定路径后，Grade、Invert、Mirror 共五个入口分别完成两次 CPU 测试。建包工具用 GPUGain 生成了本机 ZIP。创建成功不能证明每项效果、所有设备或生产场景渲染正确。

## 源码重建

从同一提交检出仓库，在 VS 2022 x64 Native Tools 终端进入 `tools\qcycles_nodes\packages`。Python 3.10+，每次指定空的输出目录或使用默认 dist 下未占用的文件名。源码与 ZIP 一同提供。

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
