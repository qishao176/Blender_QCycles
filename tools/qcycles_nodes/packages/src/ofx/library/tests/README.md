# OFX Library 2.1 独立画幅与原生控件验收

2.1.1 分发包内含 Misc、CImg、Shadertoy。下方历史基线还用了另行准备的 BaldavengerOFX 和 GPUGain。直接测试随包效果时，把下文的 `$local` 设为 `(Resolve-Path 'win64/qx_ofx_library.zip').Path`，跳过本机路径绑定。仅在测试其他本机绑定、单独建包或序列变体时需要指定 `$misc`。

本次在 Windows x64 的 QCycles 5.3.1 构建上，通过安装本地 ZIP、创建合成节点、执行原生渲染和回读 32 位 RGBA EXR 验证。仅使用可信的本地开源插件与合成图，没有测试商业插件。预设保留原 344 个入口，增加 **20 个独立画幅入口**，共 364 个入口、340 种 OFX 标识和版本组合、201 个唯一 OFX 标识。新增项复用原有的 OFX 标识，其中 17 个是当前版本，3 个是历史版本。

| 验收项 | 实测结果 | 范围 |
| --- | --- | --- |
| 原 344 个入口 | 每项两轮，688 次与既有 F32 基线比对，最大 RGBA 误差 5.96e-8，两遍差值 0 | CPU 合成器。326 项 CPU Render，17 项设备 Render，TrackerPM 1.1 一项走 IsIdentity 直通 |
| 新 20 个入口的默认输入 | CPU 与 GPU 合成器各 20/20，全部为有限像素 | OFX 本体均为 CPU |
| 画幅专项 | 两种合成器各 140/140，其中 128 次成功写图，12 次预期拒绝且没有落图 | 119 次有逐像素参考或恢复对照，另 9 次用于记录基图或观察参数变化。CPU 与 GPU 的 128 对像素摘要一致 |
| 独立 Viewer | CPU 与 GPU 合成器各 3/3 | 单独的非后台进程。核对主输出、48×32 预览、复用为 96×64。保留原 Viewer、主输出连线和关闭的背景开关 |
| 画幅控件 | 232 个参数插槽的类型和默认值通过，169 个菜单项逐个写入读回 | 原生连线、恢复默认值、关键帧、回跳、保存和重开 |
| 重用与重启 | 连续 66 次改变尺寸，像素差值均为 0，第 65 次更换子进程 | 同一画幅每次请求使用两条子进程消息，达到 128 条消息后重新创建进程 |

画幅专项的最大 RGBA 绝对误差为 1.304e-7，Alpha 绝对误差为 2.385e-8。首批 125 项在改用原生控件前后，像素摘要、拒绝结果和输出范围一致。原 344 项的本机 F32 基线与历史批处理脚本未随包发布。该组用已有基线检查回归，不代表每个算法都获得了独立第三方参考验证。17 个设备入口含 CUDA 14 项，OpenGL、OpenCL Buffer、OpenCL Image 各 1 项，均有设备计时和输出传输记录。新 20 项在 GPU 合成器中通过主存中转，不能据此推断插件使用了 GPU。

## 复现画幅专项

需要支持 `image_domain_v1` 和 `typed_inputs_v1` 的 Windows x64 QCycles 构建、对应版本的预设 ZIP、完整可信的本机开源 Misc 包及其依赖。测试只接受下列固定版本的 `Misc.ofx`。建议使用独立 Blender 安装。以下 PowerShell 命令从 `tools/qcycles_nodes/packages` 运行。将 `$blender` 和 `$misc` 分别设为本机可执行文件与 `Misc.ofx.bundle/Contents/Win64/Misc.ofx` 的真实文件路径。

~~~powershell
$tests = (Resolve-Path 'src/ofx/library/tests').Path
$out = Join-Path ([System.IO.Path]::GetTempPath()) ("ofx-check-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $out | Out-Null
$local = Join-Path $out "local.zip"
python -B bind_ofx.py $local $misc --package win64/qx_ofx_library.zip
python -B "$tests/check_canvas.py" --blender $blender --package $local --out $out
python -B "$tests/check_canvas.py" --blender $blender --package $local --out $out --gpu
python -B "$tests/check_canvas.py" --blender $blender --package $local --out $out --viewer
python -B "$tests/check_canvas.py" --blender $blender --package $local --out $out --gpu --viewer
~~~

此次使用 NatronGitHub/openfx-misc 的 natron_testing 开发构建 openfx-misc-build-windows_msvc_x64-testing.zip，提交 68844cfa7dbfbb6967b33dc73820de5d620c3f6f。压缩包 SHA-256 为 732554afd24d655a3585341ef06ffa0fed54c41d93c8105e854039b367d1302a。同名构建可滚动更新，复测请核对下方 Misc.ofx 摘要。Misc 及其各组件适用上游 SOURCES 列明的独立条款，请保留对应的许可与源码说明。Builder 包含建包程序，完整 C++ 源码见[同一版本源码目录](../)，许可原文见 [GPL](../../../../GPL-3.0-or-later.txt)。

绑定工具核对二进制摘要并创建新的本机 ZIP，保留原预设包标识。直接绑定本机 Misc 的预设包已经通过 140 项 CPU 检查。**本机 ZIP 记录本地路径，应留在本机。** 不需要将插件安装到系统目录。运行器会在 `$out` 下逐次创建隔离目录并打印位置。每次从空白工程启动，使用临时配置、离线模式和独立扩展目录。`results.json`、`blender.log` 和 EXR 留在该目录中。运行器逐轮验证返回码和用例。记录两次运行打印的目录，分别赋给 $cpu 和 $gpu。在上述命令目录运行下列比较，检查 128 对输出的像素、画幅、12 对拒绝和实际发出请求时的 GPU 中转标志。另列出与本次基准逐字节一致的结果数，供跨机器比较。

~~~powershell
python -B "$tests/compare_canvas.py" "$cpu/results.json" "$gpu/results.json"
~~~

后台成功应打印 `Passed 140 checks`，带 `--viewer` 应打印 `Passed 3 checks`。Viewer 需要可用的桌面会话。日志中的预期缺帧等错误须与 `canvas_cases.csv` 核对。零退出码和返回的图像同时通过检查才算成功。

可选的进程和大图检查独立运行，默认不会分配 UHD 图像。`--renew` 执行 66 次交替尺寸的请求。每个 `--size` 检查执行 6 次，单色和四节点链路各 3 次。查看 `results.json` 的 `seconds` 获取每次从渲染到写入的用时。

~~~powershell
python -B "$tests/check_canvas.py" --blender $blender --package $local --out $out --renew
python -B "$tests/check_canvas.py" --blender $blender --package $local --out $out --size 1080p
python -B "$tests/check_canvas.py" --blender $blender --package $local --out $out --size 1080p --gpu
python -B "$tests/check_canvas.py" --blender $blender --package $local --out $out --size uhd
python -B "$tests/check_canvas.py" --blender $blender --package $local --out $out --size uhd --gpu
~~~

如需从扫描器重新生成子集，先将可信的 `ofx_library_builder.zip` 解压到实验目录，在含有 `package.py`、Worker 和扫描器的目录运行以下命令，沿用上面的变量。扫描时 --trusted 会运行整个指定二进制中的插件，--indices 仅筛选打包项。

~~~powershell
$subset = Join-Path $out "subset.zip"
python -B package.py $misc --trusted --indices "3,10,17,80,82,83,93,119,120,129,156,157,212,216,232,240,241,243,244,247" --out $subset
~~~

实测扫描 255 项，选取 20 项后生成 20 个固定画幅与 20 个独立画幅入口。将前述检查命令的 `$local` 改为 `$subset`，CPU 通过 140 项并与完整包一致。子集具有不同的包标识。打开随预设提供的 `OFX Canvas.blend` 示例时请使用完整预设或其本地绑定版。示例不需要外部图像素材。场景尺寸 960×540，含 10 个 OFX 节点，Reformat 宽度在第 1、37、73 帧依次为 360、288、360。三帧在 CPU 渲染、重开文件及另一进程 GPU 合成重渲之间逐像素一致。

## 独立 OFX Sequence 包

在支持 `sequence_samples_v1` 的构建上，沿用上文的 `$misc`、`$tests`、`$blender` 和 `$out`。使用前核对可信的本机 Misc 二进制和官方预设 ZIP。以下命令只向新目录写入本机绑定包，保持原始 OFX Library 的端口、节点和安装不变。

~~~powershell
$seq = Join-Path $out 'qx_ofx_sequence.zip'
python -B bind_ofx.py --sequence $seq $misc --package win64/qx_ofx_library.zip
python -B "$tests/check_canvas.py" --blender $blender --package $seq --out $out --sequence
python -B "$tests/check_canvas.py" --blender $blender --package $seq --out $out --sequence --gpu
~~~

可选 `--alongside $local` 同时安装前文绑定的完整 OFX Library，验证并存。两个包的标识不同。绑定器校验 Misc SHA、OFX 标识、主次版本和插槽布局，保留原 Worker 和 OFX 子进程文件。生成的包包含本机路径，仅供本机使用。该选项使用已验证的固定采样计划，没有把 OFX 规则写入宿主。默认绑定仍生成原 364 项。

在 Blender 的扩展菜单从磁盘安装 `qx_ofx_sequence.zip`，手动启用节点扩展信任和该包。打开测试目录里的 `OFX Sequence.blend`，让 `stamp_0001.exr` 至 `stamp_0022.exr` 与工程同目录。播放范围为第 6 至 22 帧，图中顺序为图像序列、OFX Grade、原生 Exposure、FrameBlend、输出。每个时间效果只需连接一路图像。播放器和合成器需要能读到当前帧，邻帧由 Blender 单独计算。默认示例第 11 帧取第 6、8、10 帧，上游曝光加一档，Alpha 保持原值后参与平均。也可在合成器的 OFX Sequence 菜单中手动加节点。历史版本位于 Legacy，侧栏需勾选历史版本。

| 时间节点 | 原生取样时刻 |
| --- | --- |
| FrameBlend 3.1 | T−5、T−3、T−1 |
| FrameBlend 2.1 | T−4、T−2、T |
| TimeOffset 2.0 | T−2 |
| TimeOffset 1.1 | T+3 |

另含 Grade 和 Merge Plus，供用户对一条或两条序列做前置处理。时间参数固定在已验证配置，不提供任意偏移编辑、自动边界补帧或子帧插值。输入应为可读取的单视图图像序列。当前版本对上游动画依赖、嵌套跨帧、非序列、越界与缺帧明确报错。可使用原库的显式输入节点处理手中已有的不同时间样本。

`--sequence` 测试共 30 项，含 23 张实际输出与 7 项预期拒绝。帧源是两组内容逐帧不同的 32 位 RGBA EXR，验证真实 OFX 子进程、版本差异、上游编辑失效、回跳、缓存后缺帧、修改尺寸和保存重开。CPU 与 GPU 指 Blender 合成器，OFX 效果本身使用 CPU。单独复测 TimeBlur 时用完整本机库执行 `python -B "$tests/check_canvas.py" --blender $blender --package $local --out $out --subframe`。该临时探针请求 T+0.05 等小数帧，检查 `SEQUENCE_SUBFRAME_UNAVAILABLE`、没有写图和重新连接正常帧后的恢复，未收录为用户可用节点。

## 如何查看证据

- [matrix.csv](matrix.csv) 以 `effect` 为 SDK 入口标识，`bundle` 与 `ofx_index` 定位具体二进制中的插件，`ofx_id` 和 `version` 用于区分实现版本。`mode` 区分固定画幅、独立画幅和真正生成器。`ofx_backend` 是插件实际运算后端。`route` 区分 Render 与 IsIdentity。`cpu_compositor_runs`、`gpu_compositor_runs` 只统计各入口单独的默认输入检查。`rgba_compares` 对旧入口指两次基线比较，对新入口指额外 140 个用例中该节点作为末端输出且具有像素对照的次数，每个用例只计一次。`reference` 区分算法参考、参数响应和恢复对照。空白表示无此项数据。
- [canvas_inputs.csv](canvas_inputs.csv) 给出参数名、分量、插槽标识、类型、协议类型、默认值、软范围和真实菜单序号与标签。额外的 57 路 RGBA 和 27 路 Alpha 图像输入不计入这 232 个参数。
- [canvas_cases.csv](canvas_cases.csv) 逐行记录两种合成后端一致的成功结果或预期拒绝、包请求数、相对首张图左下角的宽高和原点、误差及动作状态。`pixel_sha256` 取 EXR 回读后由下向上的连续 F32 RGBA 像素字节。`ofx_report` 为去除进程号的诊断，长消息可能截断。只在有数值参考时填写误差。离线测试使用不对称、含负值和高亮的预乘图，默认容差 2e-5。

## 画幅和时间语义

六个生成器为 Solid、Constant、CheckerBoard、ColorBars、ColorWheel 和 Rand。它们通过 Generator 上下文工作，无需占位源图。无图时以渲染尺寸作为项目尺寸，有图时以第一张真实图的尺寸和左下角作为参考。测试覆盖负原点、奇数尺寸裁切、重设原点、缩放、平移、边界扩展、独立 Alpha 遮罩、不同尺寸的叠加及独立左右图。Crop 开启透明边时，48×32、原点 (18, 6) 变为 50×34、原点 (17, 5)，实际内容位置保持不动。ColorBars 2.0 的 RGB 模式输出不透明，RGBA 模式的直通 Alpha 为 0，关联后全透明。PAL 色条另有按列构造的像素参考。CheckerBoard、ColorWheel 和 Rand 验证参数变化和恢复，不声称完整复刻算法。

时间项使用 22 张各不相同的 F32 EXR，经原生 Image 序列和显式连线提供。用 T 表示当前时刻。自动连接工具仅补全已声明的整数邻帧插槽，保留手动连接。每个样本可以有自己的尺寸与位置。

| 插件 | 实测时间请求 |
| --- | --- |
| FrameBlend 3.1 | 间隔 2 取 T−5、T−3、T−1，间隔 3 取 T−5、T−2 |
| FrameBlend 2.1 | 间隔 2 取 T−4、T−2、T，间隔 3 取 T−3、T |
| TimeOffset 2.0 / 1.1 | 已取 T−2 与 T+3。2.0 请求缺失的 T−0.5 时拒绝 |
| TimeBlur 2.0 / 1.1 | T 及 T+0.05 到 T+0.45，每组 9 个非整数时刻。断开 T+0.25 拒绝，接回恢复 |

TimeBlur 的十个插槽各接一张不同的真实图像，验证的是 OFX 子帧请求与样本匹配。Blender 没有在此测试中自动重算任意子帧的上游图。FrameBlend 已验证 11→16→11、上游编辑、恢复及稀疏样本。原生 Switch 的分支请求序列为 1、2、1。显式连接但 OFX 不读取的支路仍可能由 Blender 求值，断开后请求数由 2 降为 1。12 次拒绝分别来自超大画幅、空缩放、半像素相对原点及 9 次真实样本缺失。均检查了无输出和之后的恢复。

## 实现边界和下一步

- 使用 OpenFX HostSupport 的 Property Suite 和 Loader 自有宿主实现。生命周期覆盖 Load、Describe、DescribeInContext、CreateInstance、参数变更通知、GetClipPreferences、帧和区域查询、BeginSequenceRender、Render、EndSequenceRender、DestroyInstance 与 Unload。128 次成功输出的末端节点中，GetRegionOfDefinition 有 126 次回应 0、2 次回应 14，GetRegionsOfInterest 有 20 次回应 0、108 次回应 14，GetFramesNeeded 仅在请求时间访问的节点调用，68 次均回应 0。14 表示采用标准默认处理。ROI 仅作查询及校验，宿主提供整张已连接的真实输入，不声称按 tile 拉取。
- 原生输入包括 86 个 Boolean、24 个整数分量和 22 个 Choice，分别用协议类型 13、12、20。18 个单整数与 6 个二维整数分量保留 i32。菜单使用固定二进制的 0 起选项序号和原名。缺乏可验证元数据时保留原映射。另有 85 个 Float 和 15 个 RGB Vector，本批没有字符串参数。Int 和 Bool 可直接设关键帧，当前宿主的 Menu 自身不可设关键帧，已验证原生菜单 Switch 的布尔输入在 over 与 plus 之间切换并回跳。A/B 模式互拷验证静态参数和图像连线。
- SDK 负责图像数据域与两阶段输出核准。Loader 在独立子进程中处理 OFX 动作、检查样本、保留本次实例，并在填充输出后检查哨兵与有限像素。每次请求重新创建实例。只支持方像素、整数相对原点、单个 RGBA 输出，每边至多 8192，面积至多 16,588,800 像素。私有输入、输出及控制数据总预算 1248 MiB。未支持任意时间区间重采样、独立画幅专用 Gizmo、厂商私有交互、跨进程设备纹理共享和非单位像素比例。外部几何变换须先在上游落成真实像素。
- 优先改进 Loader 的上游样本准备和大画幅传输，分别测量内存与收益。若进一步支持通用按需求值，SDK 只需安全地取得真实上游样本和处理生命周期、取消及失效。OFX 帧规划、插值、区域、预乘和设备策略继续由 Loader 解释。

### 实测开销

下表为毫秒。每种组合执行三次，取改变参数后的第二、三次均值。使用 Blender `-t 3` 和单采样 CPU Cycles，计时包含 `bpy.ops.render.render(write_still=True)` 至 EXR 写入，不含脚本回读。共 24 次结果的像素最大误差均为 0。GPU 列包含主存中转。数据用于比较此次测试环境中的开销，无法外推到其他设备。

| 尺寸 | CPU 合成 Solid | CPU 合成 Solid→Crop→Grade→Merge | GPU 合成 Solid | GPU 合成同一链路 |
| --- | ---: | ---: | ---: | ---: |
| 1920×1080 | 103.2 | 379.7 | 128.1 | 513.2 |
| 3840×2160 | 407.2 | 1468.1 | 572.3 | 2062.2 |

### 2.1.0 历史快照 SHA-256

当前分发 ZIP 请核对 [SHA256SUMS.txt](../../../../SHA256SUMS.txt)。以下为原始回归快照。

| 文件 | SHA-256 |
| --- | --- |
| Misc.ofx | `86575ac85f0ab0a08e971212dfd6dca9406a2081bdb3a39a24f152d587a00df0` |
| blender.exe | `4a137f4f8ce67eea8d5d0772e3e10ac1686d9b4ef99cade038183b8481eb186f` |
| qx_ofx_library.zip | `5fea957edf4d4197f6f3f2c3ff1a211fe330bd6490f3d3a1cac1e21d6752b908` |
| ofx_library_builder.zip | `6b0b9e421d199a38c2a9ce6ac08f5eea7163e05b3242b2d8fc565501e70eef51` |
| OFX Canvas.blend | `1398bf76b2a9213a50ddf53ceebb7459d551dc8837334259009f0cf7e040622e` |

扩展清单版本为 2.1.0，原预设的 SDK 包标识沿用 `qx_ofx_library@2.0.0`，私有绑定格式为 `QXOFX2.8`。重新绑定本地路径会改变 ZIP 摘要。
