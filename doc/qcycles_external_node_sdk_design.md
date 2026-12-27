# QCycles 外部节点 SDK 设计 RFC 1.0

决策基线为 QCycles-node，源自 QCycles-dev ed9adf30d68，Blender 5.3.1。本版替代 v0.7 及其增补。本文定义要求，交付状态以[验收记录](qcycles_external_node_sdk_showcase.md)为准。[开发契约](qcycles_external_node_sdk_contract.md)单独演进。

## 1. 范围和优先级

首期仅 Geometry Nodes。优先级依次为工程不损坏、故障有界、可维护、真实任务性能和接口广度。V0 用内部 Point Offset、属性操作和独立故障包验证宿主。V1 首个用户包是自研 VEX 风格 Point Wrangle，公布语法子集和差异。原版 VEX 需要另行取得授权并确认可用接口与用户运行时，不随包分发 SideFX 组件。

| 层 | 责任 |
|---|---|
| Blender | 既有 Extensions/Add-ons 生命周期、节点树、RNA、真实 ID 用户数、连接、撤销、依赖图、执行域、Field 求值、结果所有权和错误传播 |
| QCycles 适配层 | 一个永久几何桥接类型、静态描述表、可信路径校验、快照、进程监管、预算、诊断、私有候选结果与提交 |
| 每包独立可执行 Worker | 算法、编译、临时内存、设备与运行库、包内缓存和内部函数。不得取得宿主对象或操作 UI |
| 用户与管理员 | 明确信任代码、配置依赖和部署版本，决定工程程序是否允许执行 |

只冻结小型 wire protocol。语言、编译器、C++ 标准、运行库、CUDA 版本均由作者选择，满足平台架构、协议、依赖和授权约束即可。SDK helper、DLL Runner 与自有 ABI 仅在包进程内。不同包只经原生节点连线交换结果，可以各自在自己的进程加载相同磁盘库。禁止跨包函数调用、服务发现、代理 RPC 或连接其他包 Worker。不构建依赖求解器。

## 2. 生命周期

安装、更新、禁用和卸载直接使用 Blender ZIP 生命周期。独立 Preferences 节点扩展视图展示同一扩展的 ID、版本、节点、所需库、PID 和最近错误。无第二个安装器、包目录或启用位。最小可信 bpy 入口先检查真实 registry API 和协议能力，再一次性登记经过验证的静态描述。普通 Blender 可能允许安装 ZIP，但启用必须先报 UNSUPPORTED_HOST。协议不合必须在登记或启动前失败。普通扩展路径保持不变。

传统 Add-on 的 Python 本身在主进程执行，沿用 Blender 原有信任模型。SDK 只接受数据，拒绝计算回调、绘制回调、任意宿主表达式和第三方算法库。此约束不能约束任意另写的主进程 Python。依赖路径仅从本机可信设置解析，按名称、版本和架构预检。只向对应子进程传入选择，不修改父进程 PATH、不从 .blend 接受启动路径、不联网补库。

注册时不启动进程。宿主按会话、包身份和版本管理 Worker。同包串行复用，算法状态按请求隔离。禁止同一 Worker 混用包版本。停用时先停止接单、撤销代次、取消、结束受控子进程，再释放资源及注册记录。更新失效受影响树，已有文件缺少完全匹配的描述时冻结为占位，重新启用后恢复。跨会话文件锁和版本切换须在生产发布前实测。

## 3. 最小宿主接入

- 一个 GeometryNodeQXExternal 使用 geo_node_type_base、NOD_REGISTER_NODE、declare 和 geometry_node_execute。安装任意数量的包都不增加 bNodeType 或每包 RNA。V0 固定 Point 端口模板，稳定标识和顺序随模板版本保存。缺包不撤销类型，不把 poll 当成缺包处理。未来增加模板时必须保留旧声明。
- 原生 socket 默认值承载可连接参数。节点保存包、效果、版本、模板、必要的绑定和标签，运行时对象不得进入 .blend。node_socket.cc 的 refresh_node_sockets_and_panels 会移除未声明端口，RNA 动画路径还使用索引。禁止缺包时返回空声明、无迁移改变顺序或复用旧 ID。
- Wrangle 使用 bNode 的 Text ID 引用和 RNA selector。允许 Text Editor 与 bpy.data.texts 编辑。编辑、write、clear、from_string、换绑、撤销、重开、库重载必须失效。宿主生成有上限的不可变 UTF-8 快照，程序信任与模块信任独立。编译缓存使用源码内容、语言版本、绑定类型和后端，不绑定数值参数。
- 原生 3D 操控器是可选能力。将来只允许 Linear、Dial、Transform 映射到明确可编辑的 RNA/socket，尊重驱动、链接、只读库和撤销。未支持的必需声明拒绝，不能借此建立 UI 回调。V0 可仅使用已有原生节点连线。
- 执行保留 GeometrySet，Selection 等输入 Field 在明确的输入和域上用 FieldEvaluator 批量求值。只传需要的列、掩码和必要拓扑。保留材质、UV、匿名属性、Bundle 和未修改组件，不隐式展开实例。所有写入经属性访问检查、候选副本和更新通知完成。
- 普通 LazyFunctionForGeometryNode 回调在当前求值内交付结果，不能返回后再向原 socket 写入。监管独立于任务调度线程，不持注册表锁等待 Worker。同步等待必须有总预算，交互场景测 UI 最坏延迟。长任务走显式准备和重新标记机制，未验证前禁止重任务实时自动执行。

## 4. 故障边界

每次回复验证实例、请求、Worker 及计算代次、资源范围和数据语义。先复制为宿主私有候选，校验这份副本，再检查撤销和代次，最后一次发布。COMPLETE 不证明对方已放弃写权限。失败不得把旧缓存、空几何或旁路冒充有效输出。区分节点诊断、顶层求值失败和副作用提交。未保护的 Tool、Apply、Simulation、Bake、最终输出组合必须预先拒绝。仅写节点 warning 不能满足发布要求。

正常缺内存、显存不足、算术溢出、访问违规、越界和畸形回复均在强制隔离范围。即使由测试代码主动触发也必须隔离。对应任务失败、原输入与已发布结果不变、其他包可继续、资源可回收、下一次可恢复。宿主先限量后分配，Worker 设进程资源上限。恶意代码攻击系统、整机耗尽与 GPU 驱动重置在进程隔离保证之外。进程隔离不构成安全沙箱。禁止以这些例外豁免普通故障测试。

## 5. 延期与许可

外部惰性 Field、复杂拓扑、更多组件和设备 interop 独立评估。GPU 由 Worker 创建与管理，可用 CPU staging 时记录完整成本。随机时间访问仅请求已有只读快照，可乱序。反馈解算按 step 顺序，优先复用 Simulation Zone 与 Bake，检查点须匹配输入、时间和状态格式。禁止修改全局帧、递归重渲或依赖 Worker 内存作为唯一历史。

合成器桥接、原生合成、Motion Path 的 Curve ID、2D gizmo、可选独立 OFX Bridge、材质、程序化纹理、Cycles/SVM 均不进入首期。未来合成须单独保护 Run Compositor、Viewer 缓存、File Output 与 Deep 直写。核心不做厂商兼容。宿主、SDK、示例、算法、模型与所需第三方库分别审核许可证及分发权，进程边界不提供许可豁免。
