# QCycles 节点 SDK 约定 1.3-draft

本契约取代旧 Suite 草案。与[设计](qcycles_external_node_sdk_design.md)及[测试计划](qcycles_external_node_sdk_showcase.md)一起读。协议试验期，不能推定跨版本兼容。

## 扩展入口

使用标准 Blender 扩展 ZIP 和最小 register/unregister。先检查 bpy.qcycles_nodes 的注册能力和协议主版本，缺失报 UNSUPPORTED_HOST，不得导入计算代码、注册 UI、修改偏好或启动进程。描述只含有边界的数据。声明包 ID、版本、平台架构、协议、相对 Worker 路径、依赖列表和节点列表。每个节点指定稳定局部 ID、显示名和已知模板。可选 ID 绑定由模板定义，原生操控器仅接受已支持的声明，未知必需能力拒绝整个包。禁止重复 ID、路径逃逸、任意 Python 表达式和跨包调用。

包启用期间由可信 bpy 入口登记，退出期间注销。只信任用户启用的安装路径。依赖在用户指定目录按 ID 和明确版本预检，模块只在子进程加载。平台或运行时不合报错，不用非等价实现替代。普通 Blender Python 插件不享受 Worker 隔离。

## 声明与端口形状

扩展入口先检查协议主版本，再检查所需模板是否包含于 bpy.qcycles_nodes.TEMPLATES。包提供 nodes.json 数据，主机按 template 确定允许的原生树和固定端口。menu_label 可选，缺省读取 blender_manifest.toml 的 name，不可用时用包 ID。submenu 为零至四个相对菜单名组成的列表。标题和各级名称为 1 至 63 字节可打印 UTF-8，禁止首尾空白、斜线、反斜线、单点或双点。未知字段或无效路径使整个包注册失败。空列表表示在包菜单内直接显示该节点。

| 模板 | 原生树 | 输入类型与结构 | 输出 |
| --- | --- | --- | --- |
| point、point_text | GeometryNodeTree | Geometry 单值、Selection 布尔 Field、Offset 向量单值、Attribute 字符串单值 | Geometry 单值 |
| color | CompositorNodeTree | Image 颜色 Dynamic、Factor 浮点 Single、可选 X/Y 像素浮点 Single | Image 颜色 Dynamic，保持输入实际形状 |

宿主决定有效链接和隐式类型转换。Field 由宿主按域求值。传输中的连续列不是 Blender List。当前模板不接受任意数组、Grid、自定义 socket 或用户指定的结构覆盖。不得把 1×1 纹理降为单值，或把浮点数组误解为多通道图像。

## Wire v1 目标

宿主启动每包独立的可执行程序，双方先 HELLO 验证协议、包和代次。每个任务只交付一次完整输入和受限输出。控制记录有固定宽度、明确字节序和上限。消息、资源通过本会话私有句柄传递。不传原始指针、对象地址、STL、可执行回调或函数表。Host 负责发起任务、取消和退出，Worker 只能答复状态、诊断及结果。无运行期反向 RPC。不同请求不能保留彼此视图。实例之间只共享不可变编译产物等资源。

以当前安装版本、私有会话、Worker generation 和 request ID 识别请求，宿主同时校验取消代次。重启、取消、卸载后拒绝迟到结果。共享映射输入仅授予读取，输出独占未提交区域。校验长度、偏移、步幅、元素数、类型、权限、预期尺寸、对齐和加乘溢出。任何来自 Worker 的长度均不得决定宿主分配。CPU 预算超限、OS 分配失败、Worker 崩溃、超时、取消、协议损坏和 GPU OOM 必须能区分。GPU 后端及依赖由 Worker 选择，首版不要求 GPU 资源共享。禁止主进程直接或间接装载包库。

## Point 模板

原生几何输入和输出。Point 位置为三个 float32，Selection 是按原始索引对齐的布尔掩码。可带固定类型的命名 float32 列和单值向量参数。位置仅通过专用通道修改。调用原生 allow_procedural_attribute_access 和 attribute_name_is_anonymous，拒绝匿名、受保护及内建名称。普通隐藏名如 .custom 可用。Point 模板另要求已有列的域、类型完全匹配，不静默替换异型数据。经原生属性访问器读写并向几何日志登记 Read 和 Write。未选元素保持原值，新建列未选部分初始化为零。空几何显式定义，不允许把失败解释为成功的空输出。所有更改在独立候选上完成，校验后提交。不得修改其他输入、属性和组件，不隐式 realize 或替换拓扑。

Wrangle 读取宿主绑定的 Text 快照，在 Worker 内编译。每个元素只写自身，引用其他元素时只能读冻结快照。禁止无序 scatter、访问主机文件或执行宿主脚本。数值参数变化不应触发重新编译。V1 首包仅 Point，未来 Primitive 限 Mesh Face，Vertex 映射 Corner，Detail 每次任务执行一次，考虑普通输出或 Bundle。不引入伪 Detail 属性域。多输入通过显式输入编号绑定，参考输入只读。未来若支持动态绑定，先由宿主发起一次受限准备并审核静态访问表。

## Color 模板

每个 color 节点必须声明 compute 和 gpu_compositor。入口检查 bpy.qcycles_nodes.FEATURES 的 color_device_v1，使用 translate 时还需 translate_v1。旧试验包需补齐声明后重新打包，宿主拒绝猜测设备策略。没有匹配包时保留已保存的节点、参数和连线。几何模板不接受这些字段。

| 字段 | 合法值 | 行为 |
| --- | --- | --- |
| compute | cpu | Worker 仅执行 CPU 任务 |
| compute | gpu | 仅 GPU，失败终止本次求值 |
| compute | prefer_gpu | 作者保证无副作用及等价 CPU 结果。仅有效 GPU_OOM 或 UNSUPPORTED 允许一次 CPU 重试 |
| gpu_compositor | stage 或 reject | GPU 合成器允许主存暂存，或在派发前拒绝。CPU 合成器也可调用 GPU Worker |
| gizmo | 省略、none 或 translate | 仅 translate 启用追加在 Factor 后的两个原生像素插槽，保留原有插槽索引 |

ColorBatch 为操作码 3，ColorBatchGPU 为 4。请求中 Header.reserved 是宽，Task.reserved 是高，count 为宽乘高，column 为 1 表示单值颜色、0 表示二维纹理，offset[0] 为单个 Factor，offset[1] 和 offset[2] 为 X/Y，未声明时均为零。无源码、选择字节或命名属性。每像素 16 字节，按 Blender 内存顺序紧排场景线性预乘 RGBA float32，不钳制 HDR 或负值。回复回显完整 Header、包键及 count，stride 为 16，offset 为零，access 为 2，bytes 为 count × 16。format 取 2 表示图像、3 表示单值。宽和元素数同时校验，禁止改变尺寸或形状。保留纹理数据窗、显示窗、变换及原生采样设置，不传出宿主对象。

暂存预算按每像素 64 字节及 64 字节哨兵预检，覆盖双映射、私有副本和可能的 GPU 读回。512 MiB 可容纳 3840×2160，4096×2160 超限。首版不分块。单边上限沿用本分支合成器的 CPU 32768、GPU 8192。GPU staging 表示宿主传输方式，不能据此推断 Worker 使用 GPU。宿主忽略过期回复，任何非有限输出、形状错误或不可回退的错误均终止合成，禁止写出失败帧。只接受二维 RGBA16F 或 RGBA32F 可读纹理。读回检查布局与有限性，独立输出纹理按目标精度转换和回读逐字节校验，复用读回缓冲。宿主错误 HOST_GPU_READBACK_CPU_OOM、HOST_GPU_READBACK_INVALID、HOST_GPU_OUTPUT_ALLOCATION_FAILED 和 HOST_GPU_UPLOAD_VERIFY_FAILED 均不得触发 Worker 回退。

尝试回退前先核对操作码、请求、代次、包键、状态、尾部哨兵。允许回退的 GPU 错误回复必须将 offset、bytes、count、stride、format、access 清零。只允许当次 GPU 执行失败，握手失败不可回退。关闭本包 Worker 后从原始输入建立全新映射与进程，沿用总截止时间和取消代次。取消后不得发布。status 的 backend 为最近请求的设备，fallback 记录触发 CPU 重试的原因，gpu_staging 只记录宿主纹理传输。声明等价性需要包作者提供测试，宿主无法从协议推断算法是否等价。

## 宿主交互与路径

translate 复用节点编辑器背景图和图像编辑器 Viewer 的原生 Translate 控件。只对声明一致、当前有效的节点开放。X/Y 已链接、被动画或驱动控制时禁止写回，带 NLA 的树保守禁用控件。依旧允许由连线或动画驱动算法。拖动校验树会话 ID、节点标识符和两个属性，不自动插帧，使用原生撤销。扩展不得提供绘制、拖动或反向 RPC 回调。

Curve Position 使用传统 Curve ID，限一条一维 NURBS，阶数 2 到 64。Factor 为有限 Single，夹到 0 至 1 后按有效结点区间求值。闭合时 1 等同于 0。输出 X/Y/Z 为曲线局部坐标，不自动转换像素、弧长、物体变换或修改器。无效权重、缺失和多条曲线在求值时报错。曲线纯引用，不复制控制点到节点存储或交给插件。

## 失败及可观测性

所有请求须可诊断，至少含包、操作、代次、请求、结果或错误。超时不能由心跳无限延长。故障时关闭资源，无法安全恢复时结束本包进程，重新握手后重试新请求。坏数据不得进入场景、已发布结果或缓存。普通修改器、渲染前逐帧解算、新建原生 Packed Bake 可以运行。Tool、Apply 和反馈解算等未保护路径须提前拒绝。插件私有缓存的生成、提交、保存、恢复和清理完全由插件负责。插件退出时不得留下冒充完整状态的部分文件。不得把取消变成自动重试。生产发布必须记录测试平台、实际支持集和未验证边界。

## Windows x64 参考实现

- ZIP 使用 Blender 扩展入口及 `nodes.json`。见 `tests/qcycles_nodes/build_packages.py`。包 ID 和三段式版本组合成精确键，更新到不同版本时保留旧节点为占位。静态模板 `point` 和 `point_text` 共享固定 socket 序列 Geometry、Selection、Offset、Attribute 及一个 Geometry 输出。Text 是节点的 `source` 属性。仅在信任程序执行的工程内计算。
- 本机依赖根来自 `QCYCLES_NODE_DEPS`，例如声明 `{"solver":"2.1.0"}` 会预检根目录下的 `solver/2.1.0`。库文件及实际二进制兼容性由 Worker 复核。主进程不加载依赖，不改变搜索路径。
- 进程入口按顺序接受十进制任务映射、回复映射、任务事件、完成事件句柄，最后可附依赖根目录。包内私有缓存完全归 Worker 管理。设备工作结束、读写视图释放后才能发送完成事件。禁止跨请求保留映射。严禁把插件缓存路径作为用户工程给出的启动参数。
- `source/blender/nodes/QX_wire.hh` 为布局依据。小端 Header 32 字节，Task 65808 字节，Reply 400 字节。HELLO 与执行请求都必须回显 Header 和固定 64 字节包键。Task 的 input 和 output 是独立的映射句柄。Point 操作码 2 先复制 xyz 数组，再复制可选浮点列，输入末尾为逐点选择字节。Reply 的 stride 为每点总负载 12 或 16 字节，数据按列连续排列。offset 必须为零，format 为 1，access 为 2。输出末尾 64 字节越界检测区不计入 bytes，插件不得写入。
- 包默认单通道同步。每次启动独立 Job，单进程，512 MiB 进程提交限制。描述允许 100 到 5000 毫秒、1 到 512 MiB 批量暂存预算。实际点数受预算与一千万点上限双重限制。宿主在等待事件时检查截止时间和取消代次，超时结束该包，后续请求重新握手。此上限不覆盖操作系统启动延迟、Blender 自有几何分配、所有包总内存或显存。
- `bpy.qcycles_nodes.packages()` 返回已启用声明副本。`new(tree, key, effect)` 创建桥接节点。`status(key)` 提供 PID、进程代次、请求计数、上一次负载字节、编译数、形状、宽高、GPU 暂存标记和消息。`cancel(key)` 取消该包当前代次，不能撤销已经发布的数据。

## Point Wrangle 子集

这是独立实现的 VEX 风格表达式语言，不含 SideFX 编译器或运行时，未承诺原版兼容。使用 Mesh Point 和原生 Text ID。每个选中点按语句顺序写回自身，原始点编号在选择后仍然有效。

- 读写 @P 或 v@P，以及 Attribute 绑定的一个命名 Point 浮点列，例如 @weight 或 f@weight。该子集要求列名仅含 ASCII 字母、数字或下划线，保留 P、ptnum、offset。只读 @ptnum 和 @offset。向量支持 .x、.y、.z。
- float 和 vector 局部变量、标量广播、括号、常见四则运算优先级、赋值与四种复合赋值、分号、行注释与块注释。函数包括 set、dot、length、sin、cos、sqrt、abs、floor、ceil、min、max、clamp、lerp。
- 64 KiB 源码，最多 64 条语句、16 个局部变量、32 层表达式、512 条内部指令。最多缓存 8 个程序，按完整源码和绑定列名匹配。参数变化无需重编。错误报告源行号，运行时错误还报告点编号。诊断按固定回复长度过滤可打印 ASCII。
- 不支持循环、跨点写入、任意宿主代码、拓扑修改和多输入。除零、负数开方、非有限值或类型错误令整批失败。首版顺序批处理，未来并行时每个点仍只有一个写入者。

将 Attribute 设为 weight，Offset 设为 (1, 0, 0)，在 Text 中输入下面的程序并绑定到节点。

~~~c
float scale = clamp(1 + @ptnum * 2, 1, 4);
vector delta = @offset * scale;
@P += delta + set(0, @weight, -1);
f@weight = dot(v@P, set(1, 0, 0));
~~~
