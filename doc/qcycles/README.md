# QCycles 用户手册

**简体中文** · [English](en/README.md)　|　Blender 5.3.1 · Cycles 路径追踪　|　[返回项目首页](../../README.md)

这本手册介绍 QCycles 新增的渲染功能和可选修正。每页从界面位置和操作步骤开始，随后列出参数、相互影响和排错方法。括号内的英文可用于核对界面。默认值指新场景中的属性初值，旧文件、启动文件和预设可能保留其他值。

[示例下载与操作图](#示例文件) · [实时灯光编辑](lpe.md#实时灯光编辑)

## 目录

| 章节 | 可以完成的工作 |
| --- | --- |
| 01　[Cycles 功能修复](cycles-fixes.md) | 分别校正移动灯光和光子的快门时间，排查远离原点后的自相交与采样偏差。 |
| 02　[光路表达式（LPE）](lpe.md) | 从一盏灯开始，按物体、材质或事件筛光，预览、调灯并输出通道。 |
| 03　[焦散与材质节点](caustics.md) | 搭建玻璃焦散，选择光子或纯灯端投影（LT），设置预算、光斑、降噪和接收材质。 |
| 04　[Deep EXR](deep-exr.md) | 导出带遮挡的完整画面，或只保存某束光有贡献的深度样本。 |
| 05　[贡献分析](contribution-query.md) | 从画面中的高光反查光源和散射路径，把选中的路径写回 LPE。 |
| 06　[DLSS 预览与渲染](dlss.md) | 在移动视角时降低负载，设置静帧、动画和照明通道的重建方式。 |
| 07　[轻量 GPU 表面路径引导](gpu-guiding.md) | 让间接光更容易采到有效方向，比较同一镜头的噪声和耗时。 |

## 示例文件

在 GitHub 打开下表中的文件，选择 **Download raw file**，用 QCycles 5.3.1 打开下载的 `.blend`。每个文件都可以单独使用，无需外部素材、插件或脚本。进入 **Scripting（脚本）** 工作区，在文本编辑器中选择 `START HERE` 阅读英文练习。若打开文件时关闭了 **加载用户界面**，可自行将一个区域切换为文本编辑器或 LPE 节点编辑器。

**跟着图做**　点表中的“看大图”，按图底部的 1、2、3 依次操作。数字与同色箭头一一对应。点“练习”栏里的链接，可以跳到图文教程。截图把结果和控件排在一起，打开文件后可以保留原来的窗口布局。属性面板中变暗的选项是搜索时未匹配的项目。要找开关，可在属性编辑器顶部的放大镜旁输入开关名称。

**比较两次渲染**　按 `F12` 渲染，等画面完成。要保留第一张，在渲染结果顶部把“槽 1”切换到“槽 2”，按 `Esc` 返回场景。改完设置再按 `F12`，切换两个槽查看差别。

| 文件 | 操作图 | 练习 | 设备 |
| --- | --- | --- | --- |
| [01a-motion.blend](examples/01a-motion.blend) | [看大图](figures/lesson-01a-zh.png) | 在第 2 帧切换[光子运动修正](cycles-fixes.md#相对运动模糊)，比较阴影中亮斑的宽度。 | CPU |
| [01b-far-origin.blend](examples/01b-far-origin.blend) | [看大图](figures/lesson-01b-zh.png) | 切换[远坐标精度修复](cycles-fixes.md#远坐标精度修复)，检查圆盘光斑。 | CPU |
| [02-live-lighting.blend](examples/02-live-lighting.blend) | [看大图](figures/lesson-02-zh.png) | 在 [实时灯光编辑](lpe.md#把主光降低一档) 中单独调暗暖色主光，检查三个 LPE 通道。 | CPU |
| [03a-glass.blend](examples/03a-glass.blend) | [看大图](figures/lesson-03a-zh.png) | 对比[光子和 LT](caustics.md#玻璃球与地面)，查看 `Caustics` 与 `LPE_KeyPhoton`。 | 默认 CPU，LT 需 CUDA 或 OptiX |
| [03b-photon-probe.blend](examples/03b-photon-probe.blend) | [看大图](figures/lesson-03b-zh.png) | 调节[透明测量片](caustics.md#用透明测量片观察光束)的捕获和透过量，比较测量片与地面的光照。 | CPU |
| [04-deep-exr.blend](examples/04-deep-exr.blend) | [看大图](figures/lesson-04-zh.png) | 从同一个渲染层输出[遮挡与贡献](deep-exr.md#分别交付遮挡和一束光)两份 Deep EXR。 | 单设备 CPU |
| [05-query.blend](examples/05-query.blend) | [看大图](figures/lesson-05-zh.png) | 在镜中分别[框选暖色和冷色亮斑](contribution-query.md#从一个高光开始)，找出各自的灯光。 | CPU |
| [06-dlss.blend](examples/06-dlss.blend) | [看大图](figures/lesson-06-zh.png) | 比较[导航和静止预览](dlss.md#启用之前)，检查通道并渲染三帧动画。 | 支持 DLSS 的 NVIDIA 显卡 |
| [07-guiding.blend](examples/07-guiding.blend) | [看大图](figures/lesson-07-zh.png) | 在挡板遮挡的房间中对照[引导开关](gpu-guiding.md#快速设置)、采样数和耗时。 | CUDA 或 OptiX |

**保存位置**　建议把示例下载到可写目录，另存副本后练习。Deep 示例按 `F12` 会向文件旁的 `deep` 文件夹写入两份 EXR。渲染动画会写入 `renders` 文件夹。再次渲染同一帧会覆盖同名输出。部分示例降低了分辨率或采样数，便于快速试调，画面颗粒可能与图例不同。

## 开始使用

1. 使用 QCycles 构建打开场景。在 **渲染属性 → 渲染引擎** 选择 **Cycles**。本手册使用默认的路径追踪（Path Tracing）积分器。新场景无需单独设置积分器。
2. 使用显卡时，在 **编辑 → 偏好设置 → 系统 → Cycles 渲染设备** 选择 OptiX 或 CUDA，勾选 NVIDIA 显卡。回到渲染属性，将 **设备** 设为 **GPU 计算**。首次使用焦散建议只选一张卡，便于排查设备组合。
3. 在窗口顶部确认当前场景和视图层。LPE 节点树、通道开关、运动模糊和降噪许可都受视图层影响。按 `Z` 选择 **渲染** 可进入交互预览（IPR），按 `F12` 渲染当前帧。
4. 可在偏好设置的 **插件** 中启用 **QCycles Production Guide**，在 **3D 视口 → N 侧栏 → QCycles** 集中查看设置。它直接修改当前场景。各章也给出了属性编辑器或节点编辑器里的入口。

## 选择设备和输出

| 任务 | 运行条件 | 容易忽略的限制 |
| --- | --- | --- |
| 光子焦散 | CPU、CUDA 或 OptiX | 多卡须同型号、同后端，光子 Deep 只用单设备。 |
| 纯灯端投影 | CUDA 或 OptiX，透视相机 | 关闭渲染区域。Deep 只支持简单深度颜色，不能输出物理 Deep LPE。 |
| LPE 与贡献查询 | 普通查询默认 CPU，可借用匹配的 NVIDIA 渲染视口 | LT 查询需要 GPU。查询结果来自一次新的局部采样。 |
| DLSS | 构建包含 DLSS，且已启用支持该功能的 NVIDIA 设备 | 正式渲染使用整帧。Deep 保留原始样本。 |
| GPU 表面路径引导 | CUDA 或 OptiX | 作用于相机路径上的合格反射表面。光子发射有独立的引导设置。 |

## 跟着一个镜头练习

以玻璃球投在地面的亮斑为例。先按 [焦散入门](caustics.md#玻璃球与地面) 做出亮斑，再根据目标继续。

- **知道光源，想拆通道**　按 [LPE 示例](lpe.md#输出一盏灯的光子贡献) 把该灯的 `Photon` 插口接到输出，命名为 `KeyPhoton`。
- **只看得到亮斑，想知道来源**　在 [贡献查询](contribution-query.md) 框选亮斑，比较排名靠前的物体光路和材质光路。
- **要把别的物体放到雾中**　按 [Deep EXR](deep-exr.md) 分别写出完整遮挡和灯光贡献。先核对线性原图，再决定平面预览是否使用 [DLSS](dlss.md)。

> [!TIP]
> `Combined` 已经包含参与渲染的焦散。要把单独提取的光照放大到 1.5 倍，可在线性空间计算 `Combined + 0.5 × 该通道`。把整个通道再加一次会使该部分变成两倍。对照时使用相同的采样和降噪条件。

[下一页 · Cycles 功能修复 →](cycles-fixes.md)
