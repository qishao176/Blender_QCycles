# QCycles 节点 SDK 开发指引与验收 1.2

下表列出发布目标。实测范围见末尾记录，不能视为全部通过。依据[设计](qcycles_external_node_sdk_design.md)与[协议](qcycles_external_node_sdk_contract.md)。先过 V0 隔离，再发布 Wrangle。没有原生 GPU 路径时也必须测试模拟 GPU OOM 回传，真实设备分配失败单列待验，不得外推。

## 编写扩展

从 tests/qcycles_nodes/build_packages.py 及 worker.cc 开始。复制标准 ZIP 清单和薄注册入口，换成自己的包 ID、三段版本和获准的独立可执行程序。可执行程序可使用其他语言实现。按 QX_wire.hh 的字段布局读写，先做 HELLO，再按操作码派发批次，释放视图及句柄后通知完成。不要在 Python 注册入口导入算法或加载第三方 DLL。

下面的 nodes.json 片段是一个完整的合成包声明。对应的扩展清单必须使用 qx_image，包内需提供 worker.exe。每个包只有一个受宿主管理的菜单根，节点可选择相对路径。插件不向 Shift A 直接插入操作符。

~~~json
{
  "id": "qx_image", "version": "0.1.0", "protocol": 1,
  "platform": "windows-x64", "worker": "worker.exe", "dependencies": {},
  "timeout_ms": 1200, "budget_mb": 512, "menu_label": "QCycles Color",
  "nodes": [
    {"id": "gain", "label": "Gain", "template": "color"},
    {"id": "invert_rgb", "label": "Invert RGB", "template": "color", "submenu": ["Channels", "RGB"]}
  ]
}
~~~

使用 bpy.qcycles_nodes.new(tree, "qx_image@0.1.0", "gain") 创建节点。参数通过原生 inputs["Factor"].default_value 编辑。用 packages() 查看启用的描述，status("qx_image@0.1.0") 核对实际尺寸、单值与图像形状、传输字节和 GPU 暂存。跨插件只连接原生端口。需要私有缓存的算法在 Worker 中实现版本校验、持久化、回滚和清理。

## V0 内部验收

| 范围 | 操作 | 必须观察 |
|---|---|---|
| 安装 | 标准 ZIP 安装、启用、禁用、更新、卸载、重装、重复 ID、坏路径、缺依赖、错误版本 | 同一插件状态，登记原子，禁用结束进程 |
| 非 QCycles | 官方 Blender 和协议不合宿主尝试启用 | 明确拒绝，无节点、子进程、算法加载或残留注册。普通扩展不受影响 |
| 持久化 | 原生 Add、编辑、关键帧、复制、节点组、多对象、Undo/Redo、缺包重开再存与恢复 | socket ID、顺序、链接、数值和真实 ID 引用保留 |
| 空载 | 原生几何回归、空工程、只注册 | 零 Worker，空载时间与原构建比较 |
| 隔离 | A 包两个内部节点，B 包独立故障注入，通过原生连线组合 | 同包同 PID，跨包不同 PID，宿主模块列表无包二进制及专用库 |
| 点运算 | 选择掩码、混合组件、UV、材质、命名及匿名属性、空输入 | 与原生 Set Position 等价，不隐式展开实例，不写参考几何 |
| 进程 | 崩溃、无响应、取消、迟到、连续崩溃、升级、退出、重启 | 预算内结束，无永久等待，过期发布为零，进程和句柄可回收 |
| CPU OOM | 受控 Worker 进程内存限制下申请大于限额的空间，另测宿主预算拒绝、映射分配失败及整数加乘溢出 | 明确错误和恢复，不耗尽机器 |
| GPU OOM | 模拟设备分配失败并验证完整诊断通道。将来在受限设备分配器上单测真实 API 失败 | 分开报告模拟与真实结果，不触发驱动重置 |
| 非法访问 | 独立 Worker 内受保护页非法读、非法写、写只读输入 | 仅故障包退出，宿主及 A 包继续，输入不变 |
| 协议 | 错误 offset、size、stride、类型、权限、输出数量、generation、截断、坏版本、超长、溢出及非有限位置 | 拒绝整批，零部分提交 |
| 副作用 | 故障后检查旧结果、插件缓存、原始几何、工具、多对象、Simulation、Bake 和最终输出 | 成功帧先求值后渲染，失败帧零输出，Packed Bake 完整后发布，插件自己维护检查点 |

每项故障注入模拟真实普通 bug，不因有意制造而免测。每次记录错误、进程存活、原输入与已发布数据、支持路径的恢复重算、其他包结果和资源计数。不得用整机 RAM/VRAM 耗尽做实验。恶意系统攻击、整机资源耗尽和驱动崩溃超出普通进程隔离的保证。

## 首个用户包

自研 Wrangle 语法子集，公开文法、错误和与原版差异。用真实 Text ID 测试 Text Editor、bpy write/clear/from_string、替换、改名、共享、重开、撤销、禁用 Auto Run、编译缓存命中和代码变更。Point 位置与命名列读写，选择集、空值与坏类型，线程数变化时结果一致。未来用立方体区分 8 Point、6 Face、24 Corner 和一次 Detail。后续按需验证原生 Linear、Dial、Transform 对可编辑参数的反向绑定及撤销，拒绝只读或不安全写回。

## 性能与发布

记录机器、构建选项、样本数和冷启动、热 IPC、Worker 内核、映射、复制字节、端到端 P50/P95/P99、峰值 RAM、句柄和线程。10 万、100 万、容量允许时 1000 万点，与原生同算法、同选择对照。同包与跨包 1/10/100 节点链。通信次数随任务而非元素增长。记录交互事件延迟和最坏超时，长任务另走显式准备。目标 1000 次崩溃、100 次挂起、1 万次取消与坏协议、100 轮保存恢复、8 小时压力，无宿主崩溃或错误发布。小规模冒烟不得替代长期门槛。Windows x64 首先验证，其他平台逐一验收。跨帧、状态、OFX 和厂商库不阻塞几何基础版本。

## Windows x64 实施与复测

使用 Blender 5.3.1 Release 精简构建、VS 2022 和 Ninja，关闭 Cycles、Vulkan 和 Release 断言。以下仅覆盖 Windows x64。测试脚本使用独立配置目录、真实扩展 ZIP 和 Blender 后台命令，不接触用户扩展仓库。

在仓库根目录的 x64 Developer PowerShell 中，使用已经安装到 `build/install` 的新版本运行以下命令。

```powershell
python tests/qcycles_nodes/build_packages.py
pwsh -File tests/qcycles_nodes/run_windows.ps1 -Threads 4 -Workbench -Stress -GPU
```

生成文件位于 `build/qx`。几何包为 qx_wrangle.zip，合成测试包为 qx_image.zip。qx_fault.zip 会主动制造故障，仅供隔离测试。qx_demo.zip 为几何开发样例。通过 Preferences → Node Extensions 安装或进入 Add-ons 管理。确认工程可信并允许执行，再到 Geometry Nodes 添加菜单选择 Shift A → QCycles Wrangle → Point Wrangle。连接网格，绑定原生 Text，示例见开发契约。为输出显式连接原生 Bake 节点并选择 Packed 即可保存标准几何。宿主不负责保存插件内部缓存。

合成器中选择 Shift A → QCycles Color → Gain，连接 Render Layers 的 Image 到 Gain，再连到 Group Output。Factor 为 2 时 RGB 加倍，Alpha 保持不变。另一节点位于 QCycles Color → Channels → RGB → Invert RGB，按预乘 Alpha 做反相插值。测试前确认工程可信。CPU 和 GPU 合成器均可用，示例算法运行在 CPU Worker。单独复测可使用 -ImageOnly -GPU。

### 实际覆盖

- 通过记录布局调用核对菜单根、两级子菜单和编辑器隔离。错误路径、顶层注入、未知模板和跨树添加均被拒绝。后台调用两个编辑器的添加操作。未进行鼠标点选或界面截图测试。
- 实测单值和 1×1 纹理分流、32×16 透明度和负值、1920×1080 及 3840×2160 输入。输出到 32×16 场景并逐元素检查有限性。单像素纹理只占一个像素。CPU 和 GPU 暂存各注入 11 类合成故障，错误帧及独立 File Output 均未生成，另一包 PID 稳定，恢复后 EXR 像素一致。Deep 直写组合被拒绝。禁用合成包后重开验证参数和连线。
- 4K 输入每次映射有效负载 265420800 字节。一次 CPU 测试约 329 ms，GPU 暂存约 415 ms。计时包括图像生成、场景合成、画布转换、小尺寸 EXR 写盘和回读，不能作为纯 IPC、4K 最终输出或持续实时吞吐指标。

- 完整 ZIP 安装、原版本覆盖更新、启用、禁用、卸载、协议与依赖预检、禁用脚本执行、同包复用与异包隔离、宿主未映射样例 worker.exe。另一未装 SDK 的本机 Blender 5.3.1 构建运行 `tests/qcycles_nodes/reject.py` 确认注册入口拒绝。
- Node Editor 添加操作、Text Editor 插入、RNA 三种编辑入口、重绑和真实用户数、全局 Undo/Redo、多实例缓存复用、缺包保存重开与恢复。网格选择、Point 浮点列、Face 错域拒绝、材质和 UV 保留，原生 Set Position 回归。
- 25 类注入逐次检查修改器回滚、输入和其他包继续可用、新代次恢复。包括受 Job 限额约束的实际 VirtualAlloc 失败、模拟 GPU OOM、实际越界映射请求失败、写只读输入及保护页读写访问违规、崩溃、超时、取消、错代次、错请求、协议版本、截断、过大、错误 offset、stride、size、count、format、access、整数乘法溢出、未知状态、非有限值及尾部越界。另测一 MiB 包预算拒绝。没有耗尽系统内存或显存。
- Blender 动画输出测试使用自定义测试渲染引擎读取真实渲染依赖图。三帧分别读到位置 0、1、2，写出不同 PNG。第二帧除零时只有第一帧被调用和写盘。Packed Bake 第二帧失败后恢复重算，重开可乱序读取，拒绝覆盖原有结果。
- 禁用 Wrangle 后重开，原生 Packed Bake 可继续出几何，无需插件进程。使用内置 Workbench 成功从这份缓存输出三帧 PNG。循环 1000 次受控进程退出与恢复，另一包 PID 不变，已复制结果保持不变，宿主句柄数 533 → 533。模拟 GPU OOM 只覆盖回传与恢复，实际 GPU OOM 未验。

### 性能采样

四线程后台，32 次改变 Offset 参数，前两次不计入分位数。每组的首次耗时包括依赖图变化，并非纯启动时间。表中峰值为同一进程截至该组的工作集高水位，不能作为插件净内存。IPC 字节为输入及输出数组的总长度，不含控制记录与宿主候选副本。

| 点数 | 算法 | 首次 ms | P50 ms | P95 ms | 宿主峰值 MiB | Worker 峰值 MiB | 每次负载 B |
|---:|---|---:|---:|---:|---:|---:|---:|
| 100000 | 原生 | 1.778 | 0.655 | 0.779 | 136.85 | 0 | 0 |
| 100000 | 外部 | 27.626 | 3.535 | 3.874 | 138.58 | 5.36 | 2500000 |
| 1000000 | 原生 | 7.485 | 4.662 | 5.521 | 188.33 | 0 | 0 |
| 1000000 | 外部 | 35.339 | 33.395 | 36.124 | 201.69 | 26.81 | 25000000 |

示例算法很轻，普通位移仍优先选择原生节点。跨进程成本对百万点实时操作明显，需要分别测量更重算法和实际场景。同步等待可阻塞 UI，当前监管由发起方按截止时间等待进程和事件，尚无独立后台调度服务。进程隔离不等于沙箱。

### 未达到的发布目标

未测交互式 Run Compositor、Viewer 多分支事务、真实 GPU OOM、宿主真实分配器耗尽、全量 Cycles 构建、Deadline、多视图层和运动模糊、跨对象间接依赖的烘焙故障事务、跨会话升级锁、交互事件延迟、跨平台、八小时压力及全部长循环。引擎在渲染过程中请求重新解算子帧时需要预先烘焙。暂不支持覆盖已有打包烘焙、外部磁盘烘焙、反馈解算、插件自定义界面或 Gizmo。未保证恶意程序隔离、系统资源耗尽或驱动故障恢复。上述结果限开发验证。
