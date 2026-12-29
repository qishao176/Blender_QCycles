# QCycles 节点 SDK 约定 1.22-draft

本契约取代旧 Suite 草案。与[设计](qcycles_external_node_sdk_design.md)及[开发指引与验收](qcycles_external_node_sdk_showcase.md)一起读。协议试验期，不能推定跨版本兼容。

## 声明速查

初次开发请直接使用[可编译的双节点示例](qcycles_external_node_sdk_showcase.md#从空目录做出可拖入的-zip)。识别宿主用 `api.PROTOCOL` 和 `api.FEATURES`，其中 `api = bpy.qcycles_nodes`。文档版 1.22、Wire 主版本 1、插槽 schema 版本 1、扩展安装版本、节点包版本各有用途。不要用 Blender 的版本号或界面文字替代能力检测。

### nodes.json 根对象

必填字段必须全部出现。字段名区分大小写。对象不接受重复键，未知字段导致注册失败。JSON 用 UTF-8 无 BOM。下表整数均不接受 true、false、null 或小数。ID 通用规则为 `[a-z][a-z0-9_]{0,39}`，版本为三段各 1 至 4 位 ASCII 十进制数字，例如 `1.2.0`。**端口 ID 另有 39 字节上限**。

| 字段 | 必填 | 取值、默认及作用 |
| --- | --- | --- |
| `id` | 是 | 包 ID，与扩展清单 ID 及实际模块名最后一段相同。同名包不可同时登记 |
| `version` | 是 | 节点包版本，参与 `id@version` 精确匹配。按字面比较，不做版本范围协商 |
| `protocol`、`platform` | 是 | 整数 1、字符串 `windows-x64`。清单中对应的是复数 `platforms` 列表 |
| `worker` | 是 | 根目录实际文件，匹配 `[a-zA-Z0-9_-]{1,60}\.exe`，解析后仍须直接位于包根。不可含参数 |
| `dependencies` | 是 | 无外部依赖填 `{}`，否则为依赖 ID 到三段版本字符串的对象 |
| `nodes` | 是 | 非空对象数组。节点 ID 在包内跨编辑器唯一 |
| `budget_mb` | 是 | 每批宿主暂存 MiB，正整数，最大 2147483647。参阅[容量与策略](#容量与策略) |
| `worker_memory_mb` | 否 | 进程组提交量 MiB，默认 512。使用时检查 `worker_memory_v1` |
| `max_children` | 否 | 同时存活的后代数，默认 0。检查 `worker_children_v1` |
| `timeout_ms` | 否 | 排队至完成的总毫秒数，缺省或 0 不设包级时限。后台、正式渲染与受保护烘焙另有宿主上限。检查 `optional_timeout_v1` |
| `menu_label`、`translations` | 否 | 包菜单标题及包作用域词表。提供词表时检查 `label_translations_v1` |

### nodes 数组的每项

| 字段 | 规则 |
| --- | --- |
| `id`、`label` | 必填。效果 ID 写入 Task.effect，标题可翻译。不要把本地化文字写入协议 |
| `schema` 或 `template` | 必须二选一。前者的对象用下文端口规则，检查 `socket_schema_v1`。后者是[专用适配器](#专用数据适配器)名称字符串，须存在于 `api.TEMPLATES` |
| `description` | 可选，节点工具提示，使用时检查 `node_description_v1`。详见[节点说明](#节点说明) |
| `submenu` | 可选，相对包根的标题数组，默认空。树类型由声明决定，无需再填顶层 tree |
| `compute`、`gpu_compositor` | 所有合成节点必填，几何禁止。见[设备策略](#合成器设备策略与-color-模板) |
| `dynamic_gizmos` | 几何 schema 可选。检查 `dynamic_gizmo_v1`，带交互策略时还检查 `gizmo_interaction_v1`。见[动态视口操控器](#动态视口操控器) |
| `gizmo` | 仅合成。省略时无操控器。schema 用绑定对象，color 模板用字符串，详见下文。按类型检查 `translate_v1` 或 `curve_2d_v1` |
| `preview` | 可选，只用于符合[预览约束](#求解与工具)的几何 schema，检查 `mesh_preview_v1` |

### 安装版本与工程身份

- `blender_manifest.toml` 的 `version` 供 Blender 管理安装和升级。`nodes.json` 的 `version` 与包 ID 组成 `qx_package`。Worker 须识别这一完整字符串。`qx_effect` 是本包节点 ID。初版推荐两个版本相同。
- 仅修复实现且维持端口和语义时，可单独提升安装版本，保留节点包版本及原生声明快照。主机还核对实际端口和保存的 `qx_schema`，包括端口名、顺序、默认值和关联。不要只看版本号判定可以恢复。对界面翻译用词表。
- 不兼容变更使用新节点包版本并同步更新 Worker 校验。旧版本节点按缺包保留，没有自动迁移。若需同包保留旧功能，可沿用旧声明并为新功能分配新效果 ID。升级前在副本测试旧文件、动画、重开和回退，保留原 ZIP。一次只能登记同一个包 ID 的一个版本。

### bpy 入口

| 调用 | 返回值与时机 |
| --- | --- |
| `api.is_trusted()` | 当前用户的节点权限。不能代表某个包已安装、已选中或已加载 |
| `api.register_node_module(__name__, __file__)` | 在 register 中调用，成功返回包键。失败时让异常向上传递，禁止悄悄切到进程内算法 |
| `api.unregister_node_module(__name__)` | 在 unregister 中调用，停止本包预览、移除登记与词表。无需自己终止 Worker |
| `api.packages()` | 当前登记描述副本组成的元组，含 key、节点 tree 等派生字段。禁用或暂停包不在其中。副本不能直接写回 nodes.json |
| `api.new(tree, key, effect)` | 返回原生节点。未注册或编辑器不匹配时抛错。没有自动连线或强制求值 |
| `api.status(key)`、`api.cancel(key)` | 读取包级最近状态或取消当前代次。面向整包。诊断字段见[参考实现](#windows-x64-参考实现) |
| `api.start_preview` 等 | 仅用户主动开启的预览，参数见[求解与工具](#求解与工具) |

## 扩展入口

使用标准 Blender 扩展 ZIP 和最小 register/unregister。先检查 bpy.qcycles_nodes 的注册能力和协议主版本，缺失报 UNSUPPORTED_HOST，不得导入计算代码、注册 UI、修改偏好或启动进程。描述只含有边界的数据。声明包 ID、版本、平台架构、协议、相对 Worker 路径、依赖列表和节点列表。每个节点指定稳定局部 ID、显示名和版本化声明，专用适配器按下表指定模板。可选 ID 绑定由宿主适配器定义，原生操控器仅接受已支持的声明，未知必需能力拒绝整个包。禁止重复 ID、路径逃逸、任意 Python 表达式和跨包调用。

包启用期间由可信 bpy 入口登记，退出期间注销。只信任用户启用的安装路径。依赖在用户指定目录按 ID 和明确版本预检，模块只在子进程加载。平台或运行时不合报错，不用非等价实现替代。普通 Blender Python 插件不享受 Worker 隔离。安装和启用不能改变工程的脚本执行权限。节点权限独立于脚本自动执行，默认关闭。

### 节点扩展授权

- 能力名为 `node_trust_v1`。插件通过 `bpy.qcycles_nodes.is_trusted()` 查询总开关。用户界面和受信任的管理脚本可在主线程设置 `bpy.context.preferences.extensions.use_node_extensions`。插件不得自行开启、要求开启原版脚本权限或从工程恢复权限。
- 标准扩展的根目录必须包含 `blender_manifest.toml`、`__init__.py` 和 `nodes.json`。宿主在导入前识别包含 `protocol`、`worker`、`nodes` 的描述，禁止把节点声明藏在运行期生成的文件中。无法安全检查的根目录描述在未授权时按节点包处理。普通扩展不需节点权限。即使绕过常规入口，未授权调用 `register_node_module` 也会报 `NODE_EXTENSIONS_DISABLED`，原生注册拒绝。
- 总开关和原生逐包启用共同决定是否运行。关闭时不能启用新包或自动导入已选节点包。暂停时 `addon_utils.check(owner)` 可返回 `(True, False)`，分别表示保留选择、当前未加载。此时 `packages()` 不再返回它。重新授权时按原生清单恢复，注册失败不得留下 Worker 或部分节点。
- 开关覆盖几何、合成、持续预览和后台求值。关闭时丢弃未完成的计算、停止预览并回收进程，需计算的节点按原有失败路径回滚，渲染失败不覆盖已提交输出。静音、缺包保存和未使用输出规则保持不变。不得把开关、Worker 句柄或预览会话写进 .blend。

## 原生静音

按 M 或设 `node.mute = True` 时，声明节点按输出的 mute 规则旁路。专用适配器中几何只旁路 Geometry，合成只旁路 Image。Reference、Overlay、Mask、Depth、控制量及其他辅助输入都不能替代主输入。Detail 额外的 Value、Vector 输出不自动映射到控制量。主输入未连接时使用原生节点树的未连接语义，不承诺透传节点上的常量。保存和重开保留静音标记、原有链接、参数和 ID。缺包节点允许用户主动静音，取消静音后恢复正常的注册、信任和求值检查。

静音不向该节点派发请求。同包的其他节点仍可运行。已启动的进程可继续空闲，静音不终止在途请求。预检查跳过已静音的桥接节点及静音组实例。存在其他未静音桥接路径时继续保守执行原有保护，不能用静音掩盖错误或绕过保护。

## 声明与端口形状

扩展入口先检查协议主版本及所需能力。包提供 nodes.json 数据。menu_label 可选，缺省读取 blender_manifest.toml 的 name，不可用时用包 ID。submenu 为零至四个相对菜单名组成的列表。标题和各级名称为 1 至 63 字节可打印 UTF-8，禁止首尾空白、斜线、反斜线、单点或双点。未知字段或无效路径使整个包注册失败。空列表表示在包菜单内直接显示该节点。

### 包内节点组菜单

需要以组合节点作为添加入口时，先检查 `"menu_group_v1" in api.FEATURES`。可信扩展可用 `api.register_node_module(__package__, __file__, menu_groups={"step": add_solver})` 为本包已声明的节点 ID 提供工厂。沿用包名、相对子菜单和翻译。节点组入口放在所属包内，不向根添加菜单重复挂载。仅用于包装的内部组可用点号开头的名称，避免重复出现在通用组菜单。

用户通过添加操作选择该条目时，工厂接收目标节点树和当前场景，在目标树创建并返回一个已关联原生组的组节点。使用 `api.new(tree, key, effect)` 仍得到原始外部节点，可用于搭建组内图。回调只由启用的扩展注册，注销即移除，工程只保存原生节点组和节点数据。读档和求值不运行组工厂。

发布独立节点包时，在 ZIP 旁放同名的 `.blend` 参考工程，列明外部依赖。参考工程不自动预热或启动预览，不内嵌安装器。独立建包工具无需对应工程。

### 原生插槽声明 v1

入口检查 `"socket_schema_v1" in api.FEATURES`。每个节点恰选一种 `schema` 或专用 `template`。新声明包含 version（整数 1）、tree、非空 inputs 和 outputs，顺序即原生声明顺序。每个端口必须有 id、name、type、structure。端口 id 匹配 `[a-z][a-z0-9_]{0,38}`，在该节点内跨方向唯一。Python 与原生层均限制为最多 39 字节。name 服从标题约束。单值参数使用原生输入，动画支持见分类型说明。数值输入可设有限 default，分别为一个数、3 个数或 4 个数，缺省各分量为零。

| tree | type | 输入 | 输出 |
| --- | --- | --- | --- |
| GeometryNodeTree | NodeSocketGeometry | SINGLE | SINGLE，必填 from 指向一个几何输入 ID |
| GeometryNodeTree | NodeSocketFloat、NodeSocketVector | SINGLE 或 FIELD | SINGLE |
| GeometryNodeTree | NodeSocketFloat、NodeSocketBool | EDGE_FIELD，仅 surface 预览 | 无 |
| GeometryNodeTree | NodeSocketBundle | SINGLE，原生或包内私有 | SINGLE，原生或包内私有 |
| GeometryNodeTree | NodeSocketClosure | SINGLE，原生引用 | SINGLE，选择同类输入 |
| GeometryNodeTree | NodeSocketFloat、NodeSocketVector、NodeSocketInt、NodeSocketBool | GRID | GRID，from 指定同类型 GRID 输入 |
| CompositorNodeTree | NodeSocketFloat、NodeSocketVector、NodeSocketColor | SINGLE 或 DYNAMIC | SINGLE 或 DYNAMIC |

- 输出可用 mute 指向同类型输入。当前仅支持一个共同来源，多个输出可共用。没有声明的连接不参与旁路。几何的 from 和 mute 分别指定组件继承与静音来源。
- 输入可选布尔字段 `hide`，需检查 `initially_hidden_inputs_v1`。只在 api.new 创建节点时设置原生插槽的初始可见性。隐藏不会禁用求值、连线或动画，插件应校验交互工具占用的输入。
- 普通几何适配只处理非空直接 Mesh 的位置，多个输入按点索引等长。辅助网格与边域预览的例外见[求解与工具](#求解与工具)。FIELD 只按第一份 Mesh 的 Point 域求值，要求至少一份几何输入。位置更新不隐式 realize，不改其他组件、命名属性、材质或 UV。需要多域命名列或 Text 的 Wrangle 继续使用 MeshBatch。几何 SINGLE 描述的是一个 GeometrySet，线上只取位置视图。
- 合成要求 compute 和 gpu_compositor，设备规则与下文相同。DYNAMIC 输入是原生单值或经过操作域对齐的二维平面。DYNAMIC 输出在全单值时返回单值，有图像时与操作域一致。SINGLE 只收发单值。Mask 使用 Float，向量保留三分量，Color 为场景线性预乘 RGBA。禁止将数值平面按颜色管理处理。
- 目前不支持 List、表外 Grid 类型、其他原生类型、外部 Field 输出或任意绘制。可先查 `api.SOCKET_SCHEMA`，不匹配在注册阶段报 UNSUPPORTED，整包不启用。单值与数组、1×1 图像和单值严格区分。
- 可选合成 `"gizmo":{"type":"translate","image":"foreground","x":"horizontal","y":"vertical"}` 用实际输入 ID 绑定一个 Color 和两个不同的 SINGLE Float。沿用原生活动节点开关。几何可用原生连线和 pin_gizmo，也可使用独立的 dynamic_gizmos。Worker 只接收参数值。
- `qx_schema` 是宿主保存的声明快照，脚本不应改写。匹配时核对精确包版本、效果、快照、实际 ID、顺序和类型。缺包时只重建原生端口。更新不自动迁移动画索引或链接，不能把旧 ID 改作新用途。

### 模式切换与面板刷新

检查 refresh_panel_v1。插件可在主线程操作器或属性更新回调中调用 `bpy.qcycles_nodes.refresh_panel(node, inputs={"mode", "gain"})`。可选 outputs 同样接收端口 ID 集合。未指定的一侧不变，空集合隐藏该侧全部未连接端口。已连接端口保持可见，隐藏只影响绘制，不能用来跳过输入求值。先校验两侧 ID 再更新，保留输入值、连线与动画路径。不传集合时仅请求节点编辑器重绘。自定义按钮、标签和分组由插件的原生 Panel 根据模式绘制。接口不会轮询模式，也不会在 Worker 中调用 UI。

### 骨骼数据

当前可用原生 Bone Info 指定骨架和骨骼名，将 Exists、Rest Length、Envelope 等值接入支持的参数输入。姿态矩阵可经原生节点拆成向量后传递，若需保留剪切则拆成矩阵列。插件应记录约定的空间和列顺序。当前没有整套骨架、父子索引、约束或写回姿态的 Worker 接口。

### 开发者调试

节点扩展设置中的 Debug Capture 仅在信任扩展后可启用，本次会话有效，撤销信任会关闭。默认关闭，不复制调试输入、不写捕获文件。启用后失败请求可能包含私人图像、几何、文本程序与参数。请在复现后关闭并妥善保管本地文件。独立工具的构建、回放方式、限制及退出码见 [Replay 手册](../tools/qcycles_nodes/replay/README.md)。原生校验失败只能离线比较候选摘要，最终需要 Blender 确认。

### 1.22 按需数据与所有权

以下能力按 FEATURES 分别协商。协议主版本不变。未声明采样口不启动时间求值。插件不能从 Worker 回调 bpy、改变场景时间、提交任意地址或把私有资源写入历史。继续使用只读输入映射、宿主预算检查、独立候选、校验后发布。没有新增 CPU 或 GPU 零拷贝通道。仅回收没有活跃使用者的临时结果，实例、模拟历史和烘焙仍由原生系统持有。

**sequence_samples_v1** 需要 image_domain_v1 和 CANVAS 输出。先声明 DYNAMIC 颜色输入，再用相同端口类型声明 sample_from 指向其 ID。采样口只在 Worker 布局和 $domains 中占位，不创建新插槽，不可作为静音路径或另一次采样的来源。目标时间为场景帧加子帧、常量 offset（默认为 0）及可选 offset_port 的值之和。offset_port 必须是先声明的 SINGLE 整数或浮点输入。可以关联多个独立序列，乱序或重复声明。每个采样都必须成功，不能以当前帧、最近帧或黑图代替。采样数由声明确定，Worker 运行中不能追加请求。

宿主只调度源插槽的上游依赖。第一版适用于有编号的单层单视图磁盘序列及可按时间求值的上游运算。检查 ImageUser 范围、文件存在及实际解码。循环、静帧、缺帧、不可用子帧、未能安全求值的动画依赖、嵌套时域请求、跨组或区域边界不提供替代值。插件负责时间窗、插值和边界策略。宿主不替插件解释时间算法。

**variable_curves_v1** 和 **variable_instances_v1** 沿用两阶段输出，几何端口可独立选用 MESH、POINTS、CURVES、INSTANCES，允许输入输出组件、计数和拓扑不同。各端口按 attributes 取用或创建列，不自动继承未声明属性。仅支持一个可变结果，使用原生 Join Geometry 组合。非空输入缺少组件时拒绝，POINTS 仍可读网格顶点。几何输入按端口需要读取组件，未隐式实现化。

- CURVES 的 OutputShape.kind 为 15，points 为控制点数，edges 为样条数，faces 为自定义结点总数，无自定义结点时为零，余项为零。依次为 float3 位置、样条数加一的 i32 偏移、每条一个 i32 原生样条类型及声明列。偏移从零严格递增至点数。空结果仍写一个零。基础布局支持 Poly、Catmull Rom。POINT/FLOAT radius 非负，CURVE/BOOL cyclic 使用原生语义。仅控制点快照不足以重建贝塞尔手柄或 NURBS 权重。
- INSTANCES 的 kind 为 16，points 为实例数，余项为零。依次为所有实例的列主序 float4x4 有限仿射矩阵、i32 引用索引及 INSTANCE 列。保留 id 时显式声明 INT 并按实例关系传递。输出必须用 from 指定宿主输入。若为 INSTANCES 则索引指向该输入的引用表，否则只有索引 0 表示该输入的原生几何集合。宿主校验并持有引用，Worker 不能创建任意数据块引用。需要展开时显式连接 Realize Instances。
- 输入拓扑平面类型 21 至 24 依次为 CurveStarts、CurveTypes、ReferenceIndices、InstanceTransforms。曲线域为 19，实例域为 20。接收方按类型和域识别。自定义结点域 KnotData 为 21，和拓扑平面类型是独立字段。

### 原生曲线、稀疏体积与引用

按需检查下列 FEATURES。几何树使用原有 Wire 1，不把原生对象地址交给 Worker。

**curve_controls_v1** 在 CURVES 上按 attributes 声明。混合样条中 POINT 列覆盖全部控制点，CURVE 列覆盖全部样条。写出 Bézier 时须同时声明 POINT/VECTOR 的 handle_left、handle_right 和 POINT/INT 的 handle_type_left、handle_type_right。位置为绝对坐标，左右模式分别使用原生枚举 0 至 3。移动控制点时，插件负责同步移动相应手柄。可选 POINT/FLOAT 的 radius、tilt，POINT/VECTOR 的 custom_normal，CURVE/BOOL 的 cyclic 和 CURVE/INT 的 resolution、normal_mode。

写出 NURBS 须声明 POINT/FLOAT 的 nurbs_weight 和 CURVE/INT 的 nurbs_order、knots_mode。模式 0 至 3 由 Blender 生成结点。模式 4 另需声明 `{"name":"nurbs_knots","domain":"KNOT","type":"FLOAT"}`，按样条顺序只拼接自定义结点，每条为控制点数加阶数，周期延伸由宿主计算。宿主在发布前检查列、偏移、原生求值条件、结点有效区间与派生缓存预算。仅适用几何曲线，不包含二维参数曲面。

**sparse_grid_values_v1** 用原生 GRID 传递活动值。输入不设 default 或 attributes。每个输入按顺序提供端口同名的 Positions 和名为 value 的值列，两者均为 PointData。一行代表一个活动体素或一个活动瓦片，坐标与 Grid to Points 一致，瓦片使用最小索引位置。值为 Scalar、Vec3、Int32 或 Boolean，整数按位传输。输出用 from 指定源，返回 NewPoints、原行数、原顺序的原始 XYZ 位和修改后的值。宿主保留源树、变换、非活动值、背景与元数据，校验后写入独立候选。编辑模式保持拓扑。需要改变拓扑可选择下述创建模式。MaskGrid 不等同于 BoolGrid。

**create_grid_v1** 在几何树内直接创建稀疏 Grid 或带一个具名 Grid 的 Volume。输入可只含参数，无需源体积。以下每一行都是单独的输出声明。

```json
{"id":"fog","name":"Fog","type":"NodeSocketFloat","structure":"GRID","grid_name":"density","voxel_size":0.05}
```

```json
{"id":"smoke","name":"Smoke","type":"NodeSocketGeometry","structure":"VOLUME","grid_name":"density","grid_type":"FLOAT","voxel_size":0.05}
```

GRID 使用原生 Float、Vector、Int 或 Bool 插槽。VOLUME 使用 Geometry 插槽，grid_type 为 FLOAT、VECTOR、INT 或 BOOL。创建时不指定 from 或 mute。grid_name 遵守端口标识符规则，最长 40 字节。voxel_size 为包声明的统一体素边长，范围 0.000015 至 100000，宿主还会验证变换行列式。零背景、原点为零，每个索引乘边长得到物体空间位置。当前不提供任意仿射变换、任意背景或单次多栅格输出。可用原生 Store Named Grid 组合多个栅格。

先返回 OutputShape(NewPoints, n, 0, 0, 0, 0)。随后写 n 个 float3 整数索引，再写 n 个对应值。每轴绝对值上限 16777215。允许空结果、负索引及显式活动零值，拒绝重复索引、分数、非有限数和非法布尔值。Int 和 Bool 分别使用 i32 与 0/1 的四字节表示。宿主按实际涉及的稀疏树分支估算内存，校验并创建独立候选。只有成功才发布。此布局中的位置是索引，区别于编辑模式的物体空间采样位置。

**native_references_v1** 在固定布局中声明 NodeSocketBundle 或 NodeSocketClosure 的 SINGLE，省略 private_type、version 和 default。宿主持有实际数据。Worker 收到 Int32，0 表示空值，否则是从 1 开始的输入端口序号，包含其他类型输入。输出仅可返回 0 或本次存在的同类输入编号。编号不可跨请求保存。用原生 Combine / Separate Bundle 组装或拆分成员，用 Evaluate Closure 调用闭包。Worker 不能读取闭包环境或直接调用求值器。带 private_type 和 version 的 Bundle 仍按同包票据规则校验，不能与公开引用互接。

### 1.21 可选端口与可变结果

宿主保留 Wire 1 和原有固定布局。下列三种能力彼此独立，注册前逐个检测所用的 FEATURES。包携带的声明及保存的结构签名决定布局。未请求的组件、列、时刻和依赖不随任务发送。固定几何、私有 Bundle、预览和二维曲线继续使用各自已有的处理路径。

**typed_inputs_v1**　两棵节点树可声明 SINGLE 输入。使用相同类型的 Blender 原生输出连线。输入的缺省值、链接、动画和撤销归 Blender 管理。Worker 获得本次求值的只读数据。

| 类型 | SocketPlane.type | stride | 取值和编辑方式 |
| --- | ---: | ---: | --- |
| NodeSocketInt | 12 | 4 | i32，整数 default、soft_min、soft_max，不经 Float。可打帧 |
| NodeSocketBool | 13 | 4 | 布尔 default，线上仅 i32 的 0 或 1。可打帧 |
| NodeSocketString | 19 | 1024 | UTF-8，最多 1023 字节，不含内嵌 NUL，零填满余下字节。可连线，默认值不可打帧 |
| NodeSocketMenu | 20 | 4 | items 为 1 至 256 个含 id 和 name 的对象，名称与非负 i32 ID 各自唯一。默认首项，default 可改为其中的 ID。线上传 ID。可连线，不直接打帧，可通过原生 Switch 切换 |

**variable_mesh_v1**　几何树使用结构 MESH 或 POINTS。输入与输出均为 NodeSocketGeometry。仅允许一个输出，不写 from，可声明同类型 mute。可用纯参数生成、改变拓扑、接收多个不同规模的独立组件。在 1.22 中，混合输入只读取所声明的组件。非空输入缺少目标组件时报错。POINTS 接收点云或网格顶点。各插槽可选 attributes 数组，每个端口最多 32 列，每列准确给出 name、domain、type，名称遵循端口 ID 约束，不能重复或覆盖 position。列按声明顺序读取或新建。不自动重采样不同域、转换数据类型或继承 UV 与材质。空域不读列值。原生保护属性、非法命名和自定义法线不可任意写入。

- 点、边、面、面角的 domain 为 POINT、EDGE、FACE、CORNER，平面 shape 依次为 15 至 18。POINTS 只有点域。FLOAT、VECTOR、INT、BOOL 的 type 依次为 1、3、12、13，步幅为 4、12、4、4 字节。id 建议用点域 INT，velocity 用点域 VECTOR。
- 描述阶段输入表按端口顺序展开。网格先传 Positions、EdgePairs、FaceStarts、VertexIndices、EdgeIndices，type 分别为 5、14、15、16、17。同一端口使用相同 ID，几何数据后紧跟该输入的列。点云只传 Positions 及列。空平面 access、offset、count 均为 0。面起点表即使空网格也有一个 0。模拟角色另有末尾的 $simulation。没有结果端口描述符。
- 新网格依次存放 P 个 float3 坐标、E 个 int2 边端点、F+1 个 i32 面起点、C 个 i32 面角顶点和 C 个 i32 面角边，再按声明写出列。新点云依次存放坐标和列。每个计数小于 2147483647。宿主独立核对零起点、末位等于 C、每面至少三角、索引范围、非自环边、面角与边关联、原生网格有效性、列域长度、布尔及浮点值。空网格有 4 字节，空点云可为 0 字节。二者可以正常提交。
- 本模式不与私有连线、交互预览、FIELD 或 EDGE_FIELD 同一声明混用。可在上游将任意原生场存为请求域上的命名属性，在下游以 Named Attribute 读取。只改位置时可在原曲线或原实例上按 ID 或已证实等序的索引回写。引用、样条及变换留在原生几何中。协议没有隐式实现实例、任意曲线拓扑、体积或外部惰性场输出。

**image_domain_v1**　合成树用一个 NodeSocketColor 输出，structure 为 CANVAS。它是仅用于输出的特例，不列在 SOCKET_SCHEMA 的通用结构中。通过 FEATURES 检查 image_domain_v1，保存前缀 1I。可用纯参数生成。动态输入保持各自的实际数据窗。末尾 $domains 为 type 18、shape 1、stride 16 的输入平面，每个输入对应一个小端 u32 宽、u32 高、i32 x、i32 y。单值为四个零，1×1 图像仍为图像。以首张实际图像的数据窗左下角为相对原点，没有图像时用原生渲染尺寸。像素原点由原生显示窗、数据偏移和位移计算。暂拒绝未实现的旋转、缩放和非整像素相对原点。输出原点为相对同一基准的有符号偏移。尺寸必须正数，CPU 每边至多 32768，GPU 合成每边至多 8192，偏移绝对值不超过 16777216。传输场景线性预乘 float RGBA。预算另行检查。当前传整幅数据窗，未协商分块、深度或多层输出。

**两阶段写入**　可变结果采用 CPU 映射协议。CANVAS 声明 compute 为 cpu，gpu_compositor 可选择 stage 或 reject。Worker 内部可自行使用 GPU。status.backend 记录请求类型，gpu_staging 只记录宿主纹理暂存。

1. DescribeOutput 操作码 10。输入映射只读，输出只准填写 OutputShape 的 6 个小端 u32。首字为 NewMesh 12、NewPoints 13 或 CanvasRGBA 14。接着为 P、E、F、C，画幅改为宽、高、x 位型、y 位型。保留字必须为零。Reply 的 offset、bytes、count、stride、format、access 依次为 0、24、1、24、首字、2。
2. 宿主按声明和受限计数自行算出结果 B 字节。检查类型、整数范围、乘加上界、输入租约、包预算、共享暂存池、系统提交和物理内存。保守增量为 6B 加尾部保护区。压力下仅尝试释放自身可重算样本的缓存引用，重新检查可用量，失败即停止。不释放原始数据块、必要历史、其他消费者的所有权或未提交的缓冲。
3. FillOutput 操作码 11。沿用同一进程代次、请求、取消标记和总截止时间。input 为零，count 为 B。不得持有上一阶段的映射。仅在独立输出区填充约定数据，无前导表。Reply 同上各字段为 0、B、B/4、4、SocketPlanes 6、2。B 为零时不要写数据。Worker 负责在两阶段之间保存或重建当次候选。
4. 宿主核对回复、尾部保护区和私有快照。在释放包执行锁前验证几何候选，失败回收进程，禁止对外公布部分结果。仅成功可合并两个阶段的 WARNING。提交前再核对取消代次。模拟区仍以原生修改器的受保护求值为提交边界。可变输出不加入旧的固定长度结果缓存。

**时间与资源**　普通合成节点只消费原生图已调度的输入。可以显式连接不同 Image User 偏移、独立时间样本及参数，未提供的真实时间样本必须由调用方报告缺失。现有机制不能令 Worker 临时反向请求任意上游子图在任意子帧求值。禁止 Worker 修改全局帧、重入依赖图或用当前帧顶替缺帧。异步 GPU 私有资源不得写入工程、跨包或充当唯一模拟历史。不要从插件收到的计数推断几何引用身份、坐标变换或时间推进策略。

### 数值输入界面

使用下列可选字段前检查 `"socket_ui_v1" in bpy.qcycles_nodes.FEATURES`。下表说明 Float 与 Vector 输入，覆盖几何 SINGLE、FIELD、浮点 EDGE_FIELD 和合成 SINGLE、DYNAMIC。输出、颜色、几何体、Bundle 及固定模板不接受这些字段。使用 typed_inputs_v1 的 SINGLE 整数输入也支持 soft_min 和 soft_max，边界必须是有符号 32 位整数，下限严格小于上限。省略的一侧取 i32 极值，subtype 仅接受 NONE。

| 字段 | 语义 |
| --- | --- |
| `soft_min`、`soft_max` | 原生拖动下限、上限。可以只给一侧。显式边界必须是有限的 float32 可表示数值，禁止布尔值。换算到 float32 后有效下限须小于上限。向量共用一组范围 |
| `subtype` | 可选的原生显示子类型，大小写敏感。两类均可用 `NONE`、`FACTOR`、`PERCENTAGE`、`PIXEL`。合成平移操控器的两个坐标只可用 NONE 或 PIXEL，均按像素显示 |
| Float 专用子类型 | `ANGLE`、`DISTANCE`、`TIME`、`TIME_ABSOLUTE`、`MASS`、`FREQUENCY`、`WAVELENGTH`、`COLOR_TEMPERATURE` |
| Vector 专用子类型 | `XYZ`、`TRANSLATION`、`EULER`、`VELOCITY`、`ACCELERATION` |

FACTOR 缺省范围为 0 到 1，PERCENTAGE 为 0 到 100。普通输入缺省沿用原生范围。平移操控器无显式边界时保留 ±10000 像素。显式指定单侧时，另一侧沿用子类型缺省值或浮点极限。范围按存储单位填写，角度与欧拉角用弧度。百分数 50 在线上仍是 50。

软范围只影响交互。默认值、手输、关键帧、驱动、连接的字段或图像不会被 SDK 钳制。算法仍需校验自己的合法域。界面提示只随包注册，不进入 `qx_schema` 或 Worker 协议。缺包时回到基础插槽，恢复同一结构的包后重新应用提示。调整提示不能改变存储单位或使旧工程数值改义。

### 二维曲线快照

合成 schema 声明 `"gizmo":{"type":"curve_2d"}`，要求能力 `curve_2d_v1`。注册时绑定原生 Curve ID 及可选的宿主操控器，保存的声明首行为 `1B`。用 `node.curve` 引用数据块，`node.show_curve_gizmo` 决定显示。开关默认关闭，与求值和传输无关。不能在同一声明里另加 translate。ID 和连线按 Blender 规则计数、撤销与保存，缺包保留引用。普通合成节点不会收到额外数据。

- 默认快照读取求值后的传统二维 Curve，要求恰好一条 BEZIER 样条，至少两个锚点。不读取对象变换、修改器、编辑模式缓冲区或曲线显示网格。空引用、多样条、三维或类型不符时本次失败，拒绝发布。
- 需要形态键的扩展在注册前检查 `"curve_shape_keys_v1" in bpy.qcycles_nodes.FEATURES`。此能力在 `curve_2d_v1` 上增加求值语义，协议和端口不变。宿主从依赖图当前求值的 Curve 与 Key 读取相对权重或绝对求值时间，调用 Blender 原生混合，再打包局部锚点和两侧手柄。无需场景中存在对应物体。未绑定形态键的曲线沿用原路径。
- 每个形态键的元素数须与样条一致。拓扑不符、形态键数据不完整或混合后坐标非有限时，在发送请求前失败。原生混合的额外暂存计入包预算，默认布局不传输倾斜、半径和填充。宿主仅从求值副本读取数据，形态键的创建、插帧和拓扑同步由扩展在原始数据块上完成。
- 在所有声明输入和输出描述之后追加一个保留 ID 为 `$curve` 的 SocketPlane。Task.column 包括这一项，Task.count 仍由普通端口的图像域决定。type=3、access=1、stride=12、shape=3（开放）或 4（闭合），count=3N。每个点按左手柄、锚点、右手柄顺序给出三个 xyz 向量，均为小端 float32，按本地 XY 求值。数组排在只读输入负载末尾。禁止写回曲线、传递指针或将这个保留 ID 用作插槽。
- 支持多样条的包先检查 `curve_splines_v1`，在 gizmo 的 `type: curve_2d` 旁声明 `"splines": true`。这是注册时协商的传输能力，保存的节点仍为 1B。此时仅接受一条或多条二维 BEZIER 样条，每条至少两点。`$curve` 的 shape 为 9，按原生样条顺序连续打包所有点。随后追加只读 Scalar `$splines`（shape=10，stride=4，count 为样条数），每项为精确 float32 有符号锚点数，正数开放、负数闭合，绝对值之和须等于 `$curve.count / 3`。最后是只读 Scalar `$radius`（shape=11，stride=4，每个锚点一个有限 float32 原生半径，顺序与坐标一致）。即使只有一条也发送这三个平面。坐标和半径按完整拓扑求值形态键。选点、连线方向、填充、描边和交互由扩展处理。未声明该能力的节点继续要求单样条。
- 示例有 1 入 3 出和一个快照，描述区 360 字节。进度占 4 字节，五个点占 180 字节。只请求 X、Y 时输出共 8 字节，合计 552 字节。仅请求位置时输出 12 字节。Worker 仍须验证每项的类型、顺序、访问、偏移、长度、乘加和有效数值。
- 原生操控器只支持单条样条。图标只影响活动节点的编辑器预览。只读引用不可拖动。带形态键或曲线自身有活动动作、驱动或 NLA 时，不提供交互覆盖。可动画的进度输入不受此限。操控器在主线程按当前上下文解析树、节点与数据块，不接受插件绘制函数或 Worker 发来的编辑命令。

### SocketBatch 传输

操作码 8 请求 CPU，9 请求 GPU。沿用原有握手与回退条件。Task.column 是描述数，Task.count 为点数或像素数，无域时为 1。几何两个尺寸字段均为 0，合成按 ColorBatch 填写。只读映射从字节 0 开始依序放置全部输入、输出描述，紧接输入负载。输出映射从 0 开始只放请求的负载，末尾由宿主保留哨兵。

每个 SocketPlane 共 72 字节，依次为 40 字节以零结尾的 ID，四个 uint32（type、shape、access、stride）和两个 uint64（offset、count）。type 为 1 标量、3 向量、4 颜色、5 位置、6 私有引用。stride 分别为 4、12、16、12、32 字节，前四种使用 float32 分量。shape 为 0 单值、1 图像、2 网格点，曲线快照另用 3、4。单值只传一个元素。access 为 1 只读输入、2 请求的输出、0 未使用输出。未使用输出 count 和 offset 均为 0。其余 offset 为所在映射内的字节位置，按表顺序紧密排列。Worker 在访问前验证布局，按列批量读取。宿主从不接受 Worker 指定的布局。

成功回复 format=6，access=2，offset=0，stride=4，bytes 等于请求的全部输出字节，count=bytes/4。任一未写、非有限、长度不符、越界、代次失配或不可恢复的设备错误均使本批失效。宿主在复制时校验同一份字节，独立准备所有要发布的结果。status.bytes 包含表和双向有效负载，不含控制消息、保护区及 GPU 拷贝。

### 私有连线 private_bundle_v1

注册前检查同名能力。两端指定 `type: NodeSocketBundle`、`structure: SINGLE`，必填 private_type（通用 ID，最长 40 字节）、version（1 至 4294967295 的整数）。无默认值。端口 ID 可以不同。类型名、类型版本、包 ID 与包版本必须完全一致，mute 旁路同样检查。只接受同包几何桥接节点直接连接。未匹配或缺包时保持原生无效线，不构建此边的执行依赖，不为类型检查发起调用。私有必需输入未连接时接收节点输出原生默认值，其他有效分支照常执行。重新启用或修改连线时重新验证。

Private 平面只传一个 Ticket，依次为四个小端 uint64，分别是生产者的 generation、request、从零开始的 SocketPlane 索引、所占字节数。紧排地址用 memcpy。前三项由宿主决定，最后一项为正且存活合计受 worker_memory_mb 限制，不以此值分配宿主内存。仅当请求有私有输出时 Task.release_event 为带 SYNCHRONIZE 权限的回收事件。一次生产的分叉共享同一租约。Worker 保持数据只读至事件通知，回收后关闭句柄。样例在下一批前清理，空闲时可保留末批。所有者、代次、取消状态或租约不符禁止消费。

租约最多覆盖本次修改器求值。日志和 Viewer 只保留弱引用。禁止将引用写入文件、Bake、下一帧、其他进程或跨包连接。插件负责私有内容、同步和实际设备预算，宿主只验证引用和外层数据。禁止指针或任意资源句柄。

### 容量与策略

- 使用超过旧版容量的声明须检查 `resource_policy_v1`。budget_mb 是每批桥接暂存上限，允许 1 至 2147483647 MiB 整数。计入共享映射、候选副本、声明表、保护区及所需读回和上传临时空间。SocketBatch 保守估算为双向有效字节两倍加 64，GPU 另计向量读回填充与可复用上传缓冲。旧操作码仍按各自公式。所有批次共享宿主暂存额度，持有至消费完成。额度不会预分配。
- `QCYCLES_NODE_STAGING_MB` 设置宿主总暂存 MiB，缺省为物理内存一半。单批还须小于等于当时可用物理内存与可提交量较小者的一半。此检查无法防止其他进程并发耗尽资源。Blender 自身几何、域对齐、已提交结果、插件进程和显存另计。
- `QCYCLES_NODE_MANIFEST_KIB` 设置单包清单 KiB，缺省 1024，按实际文件大小预检。取消固定 64 节点限制。`QCYCLES_NODE_MAX_CHILDREN` 可进一步降低辅助进程数，0 表示只准主 Worker。上述环境策略在启动前配置。
- 数组长度受原生有符号索引和溢出检查保护。Wire v1 Task 源码区固定 65536 字节，MeshSchema 固定八列，扩容需协商新布局。Wrangle v1 的索引和计数使用 float32，超过 2^24 的执行域拒绝，避免不同元素编号相同。512 条指令、16 个局部量、32 层表达式为参考解释器自身的寄存器、栈与计算量策略，其他 Worker 不受约束。DirectCompute 示例只实现一维调度，超过每组 256 线程乘以设备 API 的组数上限则返回 UNSUPPORTED。

### 专用数据适配器

仅需下表的专用语义时检查 bpy.qcycles_nodes.TEMPLATES。未发布的 point 系列及操作码 2 已移除。

| 模板 | 原生树 | 输入类型与结构 | 输出 |
| --- | --- | --- | --- |
| mesh_point、mesh_point_text、mesh_face_text、mesh_corner_text | GeometryNodeTree | Geometry 单值、Selection 布尔 Field、Offset 向量单值、Bindings 字符串单值、Reference 几何单值 | Geometry 单值 |
| mesh_detail_text | GeometryNodeTree | Geometry 单值、Offset 向量单值 | Geometry、Value 浮点、Vector 三维向量，均为单值 |
| color | CompositorNodeTree | Image 颜色 Dynamic、Factor 浮点 Single、可选 X/Y 像素浮点 Single | Image 颜色 Dynamic，保持输入实际形状 |
| layers | CompositorNodeTree | Image 和 Overlay 颜色、Mask 和 Value 浮点、Vector 三维向量、Depth 浮点，六路均为 Dynamic。Factor 为浮点 Single | Image 颜色 Dynamic，仅六路全为单值时输出单值 |

宿主决定有效链接和隐式类型转换。Field 由宿主按域求值。传输中的连续列不是 Blender List。当前模板不接受任意数组、未声明的 Grid、自定义 socket 或用户指定的结构覆盖。不得把 1×1 纹理降为单值，或把浮点数组误解为多通道图像。

## 显示文字与翻译

`nodes.json` 可选顶层字段 `translations`。声明此字段的扩展应在调用 `register_node_module` 前检查 `"label_translations_v1" in getattr(bpy.qcycles_nodes, "FEATURES", ())`，缺失时报 `UNSUPPORTED_HOST`。不提供译文的包可省略字段和此项能力检查。翻译不改变 Wire 协议。

以下片段适用于声明了菜单 `QCycles Color`、子菜单 `Channels` 和标题 `Gain` 的包。只需列出有译文的原文。

~~~json
{
  "translations": {
    "zh_HANS": {
      "QCycles Color": "QCycles 颜色",
      "Channels": "通道",
      "Gain": "增益"
    }
  }
}
~~~

- 第一层键为 Blender 语言代码，须完整匹配 `[a-z]{2,3}(_[A-Za-z0-9]{2,8}){0,2}`。每个语言对应一个原文到译文的对象。普通标签原文只能取本包生效的 `menu_label`、扩展清单的 `tagline`、各节点的 `label` 和 `submenu` 的单级名称。管理页可以在未启用时直接读取包名和简介的静态译文，不能提前注册词表或执行扩展。同一原文在同一包和语言内共用一条译文。
- 普通标签译文与标题遵循相同的 1 至 63 字节 UTF-8 规则。整份 `nodes.json` 受宿主 `QCYCLES_NODE_MANIFEST_KIB` 策略限制，默认 1024 KiB，包含译文和 JSON 转义。重复键、非法语言键、未知原文或不合法译文均使整包注册失败。不得提交全局词表、任意翻译上下文或格式化回调。
- 宿主用 `QX.<包ID>@<版本>` 翻译菜单和管理面板中的包内名称。节点编辑器标题用 `QX.<包ID>@<版本>.<节点ID>`，只登记该节点的默认标题。把 Gain 节点重命名为 GPU Gain 仍按用户输入显示，改回 Gain 时恢复该节点的译文。禁用包时撤销其词表，缺少匹配译文时显示原文。
- `node.name` 只在新建时按节点的专属翻译上下文和 Blender 的新数据名称偏好赋值，重名由 Blender 添加唯一后缀。切换语言、禁用包和重开都不批量重命名节点。引用时避免把名称当作包或算法标识。
- `node.label`、`qx_package`、`qx_effect`、`qx_path`、socket 标识、Text 源码和属性名保持原值。`packages()` 返回原文描述，不包含译文字典。脚本使用稳定 ID 和原始端口名称。
- 宿主按 Blender 的界面与工具提示开关分别翻译显示文字和警告。宿主的 `QX` 诊断上下文不向包开放。对于带详情的 `INVALID_PROGRAM`、`WORKER_EXIT`，只翻译代码部分，保留行号、索引等详情。Worker 消息按纯文本处理，`status()` 保留经边界检查的原文。

### 节点说明

在每个节点对象中写 `"description":"Scale linear RGB while preserving alpha"`，在 `translations.zh_HANS` 中写 `"description:gain":"调整线性 RGB 增益，保留透明度"`。冒号后使用本包实际的效果 ID。注册前检查 `node_description_v1`。原文和译文均为 1 至 1024 字节可打印 UTF-8 单行文本，不含首尾空白。没有原文、效果 ID 不匹配或字段值非法时拒绝登记。避免用 `description:` 前缀命名普通标题。

节点标题悬停和 Shift A 添加菜单按 `QX.Description.<包键>.<效果ID>` 查找，受工具提示翻译开关控制。相同原文可按效果分别翻译。说明只保存在已注册描述中，不写入工程、不参与端口快照，也不启动 Worker。节点重命名不影响说明。没有专用说明时标题悬停使用宿主类型的通用提示，菜单使用本节点标题。清单 tagline 仅描述整个包。运行时问题由 Worker 的 diagnostic 单独报告。

### 节点警告与错误详情

- 通过 `worker_warning_v1` 探测。沿用 400 字节 Reply。成功时可在 `diagnostic[256]` 写入 `WARNING ` 加一条非空的可打印 ASCII 消息，建议以 NUL 结尾。宿主最多读 256 字节，遇到首个非打印字符即停止。一次回复对应一条警告，不能触发回调。
- 仅 `status = Ok` 且输出通过全部校验时接受警告。正常提交、保留 Worker，可继续预览、渲染或烘焙。原生节点日志记录 Warning，包级状态为 `<effect> WARNING <message>`，后续普通成功清除最近警告。警告不能把失败、越界、非有限值或资源错误变成有效输出。未使用或静音节点不产生新的求值事件。
- 在本包的 `translations` 中用 `diagnostic:` 加诊断原文为键，给出警告正文或 `COMPUTATION_FAILED` 的详情译文。原文为 1 至 255 字节可打印 ASCII，无首尾空格，不能与普通标签同键。译文为 1 至 255 字节可打印 UTF-8。仅在 `QX.Diagnostic.<包ID>@<版本>` 下按字面匹配，不执行格式化。可选的 ` code=` 及后续设备码原样保留。宿主错误类别始终由宿主翻译。

## 节点内编辑源码

仅声明程序的几何模板在绑定可编辑 Text 后显示原生多行框。宿主通过隐藏的 `Text.qx_source` 视图访问原生行，不增加序列化字符串、插槽、UI 回调或协议字段。插件脚本继续使用 `node.source`、`Text.as_string()`、`from_string()`、`clear()` 和 `write()`。共享 Text 的节点共同使用确认后的内容。编辑权限与计算信任分别判断。

多行框采用 LF。按 UTF-8 编码计算，`as_string()` 最多 65535 字节，Worker 输入还包含末尾 LF，总长最多 65536 字节。超限提交报告错误并保留原文。过长、不可编辑、缺失或标记自动执行的 Text 不提供内联写入。过长时隐藏视图可能返回空串，完整原文仍用 `as_string()` 读取。此限制约束提交和传输，不限制输入控件的临时内存。共享 Text 改写后光标回到开头，确认相同内容保留光标。

## Wire v1 目标

宿主每包只启动一个主 Worker，双方先 HELLO 验证协议、包和代次。每个任务只交付一次完整输入和受限输出。控制记录有固定宽度、明确字节序和上限。消息、资源通过本会话私有句柄传递。不传原始指针、对象地址、STL、可执行回调或函数表。Host 负责发起任务、取消和退出，Worker 只能答复状态、诊断及结果。无运行期反向 RPC。不同请求不能保留彼此视图。实例之间只共享不可变编译产物等资源。

以当前安装版本、私有会话、Worker generation 和 request ID 识别请求，宿主同时校验取消代次。重启、取消、卸载后拒绝迟到结果。共享映射输入仅授予读取，输出独占未提交区域。校验长度、偏移、步幅、元素数、类型、权限、预期尺寸、对齐和加乘溢出。禁止按 Worker 提供的字节长度直接分配。可变结果只申报受限计数，由宿主根据本地声明计算缓冲大小。CPU 预算超限、OS 分配失败、Worker 崩溃、超时、取消、协议损坏和 GPU OOM 必须能区分。GPU 后端及依赖由 Worker 选择，当前不传递跨进程 GPU 资源。禁止主进程直接或间接装载包库。

## 控制记录字节表

以下表格足以手工编码 Wire v1。所有偏移均从所属结构起点算起，数字为字节。u32、u64 是小端无符号整数，f32 为 IEEE 754 单精度。数组按固定容量占位。ASCII 身份字段以 NUL 终止，其余空间填零。源码用明确长度截取。不同语言不要传递本地字符串对象、平台 long、size_t、布尔对象或指针。检查结构总长及关键偏移后再启动。

### 启动和收发顺序

1. 宿主按需在包目录启动主程序，命令行形式为 `worker.exe TASK REPLY READY DONE [DEPS_ROOT]`。argv[1..4] 是本进程已继承的 HANDLE 的十进制数值。argv[5] 仅在声明共享依赖时提供，使用 Unicode 读取。没有 stdin/stdout 协议，不搜索端口，不主动连接 Blender。
2. 清除四个句柄的继承标志。TASK 用 FILE_MAP_READ 映射 65808 字节，REPLY 用 FILE_MAP_WRITE 映射 400 字节。READY 只授予 SYNCHRONIZE，DONE 只授予 EVENT_MODIFY_STATE。两事件均自动复位，无需调用 ResetEvent。这两份控制映射可常驻。
3. 等待 READY 后读取 Task，核对魔数、协议、包键及代次。第一个操作是 Hello，不映射负载。记录非零 generation，把清零后的 Reply 写入完整 Header、64 字节 package，status=0，再置 DONE。首批计算与 Hello **可以共用同一个 request**。不要按 request 单独去重。
4. 后续每次 READY 对应一个批次。按操作码、效果和本包声明交叉验证输入。Task.input 和 Task.output 中非零的句柄已复制到本 Worker，分别用 FILE_MAP_READ 和 FILE_MAP_WRITE，从 0 映射所需的精确长度。句柄数值允许复用。不要按句柄做缓存键。控制记录不单独提供映射容量，必须从可信的布局规则推导长度，核对表中每个范围，再访问数据。
5. 等待设备写入完成，释放已映射的**批次**视图并对每个非零批次句柄执行 CloseHandle，包括失败路径。回显 Header、package，写完 Reply 后仅置一次 DONE。回到等待状态。私有引用的 release_event 按[独立租约规则](#私有连线-private_bundle_v1)处置。不能把 DONE 视为宿主已接受结果的确认。
6. 没有退出消息、心跳、反向请求或保证执行的析构阶段。协议错误、取消、超时或停用可能直接终止整个 Job。身份不可信、控制视图或事件不可用时应退出。可识别的算法错误应答复状态，避免只留下进程退出码。下一次启动必须重新握手。

### Header · 32 字节

| 偏移 | 字段 | 类型 | 内容 |
| --- | --- | --- | --- |
| 0、4 | signature、protocol | u32 × 2 | `0x31584e51`、1 |
| 8 | opcode | u32 | 1 Hello，3/4 Color CPU/GPU，5 Mesh，6/7 Layers CPU/GPU，8/9 Socket CPU/GPU，10 DescribeOutput，11 FillOutput。2 不使用 |
| 12 | reserved | u32 | Hello 或几何 Socket 为 0，合成为宽度，MeshBatch 为域号 |
| 16、24 | generation、request | u64 × 2 | 进程代次及宿主请求编号，原样回显。不可作为跨会话永久 ID |

### Task · 65808 字节 · 宿主写入

| 偏移 | 字段 | 类型 | 内容 |
| --- | --- | --- | --- |
| 0 | header | Header | 32 字节 |
| 32、40 | input、output | u64 × 2 | 本批输入和候选输出映射句柄，Hello 均为 0，FillOutput 的 input 为 0 |
| 48 | count | u64 | 执行域行数或像素数 N，Socket 无域时为 1，FillOutput 为候选数据的精确字节数 B |
| 56 | column | u32 | Socket 描述数、Mesh 每行输出浮点数、Color 单值标记或 Layers 单值位图 |
| 60 | source_size | u32 | 有效源码字节数 0 至 65536 |
| 64 | offset | f32[3] | 专用模板向量参数或 Factor/X/Y。Socket 参数见各平面 |
| 76 | reserved | u32 | 合成高度、Mesh 每行输入浮点数，几何 Socket 为 0 |
| 80、144 | package、effect | char[64] 各一 | 包键、效果 ID。Hello 无效果 |
| 208 | release_event | u64 | 有请求的私有输出时使用，其他为 0 |
| 216、224、232 | session、tick、triangles | u64 × 3 | 仅预览，分别为会话、刷新序号、三角形数 |
| 240 | reserved_bytes | byte[32] | 保留，不作私有扩展 |
| 272 | source | byte[65536] | 前 source_size 个字节有效，不假设 NUL 终止 |

### Reply · 400 字节 · Worker 写入

| 偏移 | 字段 | 类型 | 内容 |
| --- | --- | --- | --- |
| 0 | header | Header | 原样回显 32 字节，包括 reserved |
| 32、40、48 | offset、bytes、count | u64 × 3 | 输出起点 0、有效总字节数、按操作码解释的数量 |
| 56、60、64 | stride、format、access | u32 × 3 | 成功批次的步长、格式、权限 2。上述六个布局字段在 Hello 或失败时全部填 0 |
| 68 | status | u32 | 0 成功，其余见状态表 |
| 72 | compilations | u64 | Worker 报告的编译计数，不使用填 0 |
| 80 | package | char[64] | 从 Task 的偏移 80 逐字节复制 64 字节 |
| 144 | diagnostic | char[256] | 建议最多 255 字节可打印 ASCII 再补 NUL。警告前缀也占空间，翻译见[节点警告与错误详情](#节点警告与错误详情) |

| status | 宿主诊断 | 使用条件 |
| --- | --- | --- |
| 0 Ok | OK 或 WARNING | 正常完整输出，或带可恢复提示的完整输出 |
| 1 CpuOom | CPU_OOM | Worker 私有内存申请失败 |
| 2 GpuOom | GPU_OOM | Worker 设备内存不足 |
| 3 InvalidProgram | INVALID_PROGRAM | 用户程序不合法，可附行号和原因 |
| 4 Unsupported | UNSUPPORTED | 算法、形状或设备能力不支持 |
| 5 ComputationFailed | COMPUTATION_FAILED | 运算失败，可附稳定、可翻译的具体原因 |
| 6 MappingFailed | MAPPING_FAILED | 无法映射本批数据 |

未知状态触发 BAD_STATUS。只有 3 和 5 会把失败详情附在错误类别后。设备不足不要伪装成 5，否则失去设备错误分类。只有[显式声明等价回退](#合成器设备策略与-color-模板)且 2 或 4 通过回包校验时才可能重新派发 CPU 任务。

### SocketPlane · 72 字节

| 偏移 | 字段 | 类型 | 检查 |
| --- | --- | --- | --- |
| 0 | id | char[40] | 与声明顺序和稳定端口 ID 一致，必须有 NUL |
| 40、44 | type、shape | u32 × 2 | 1/3/4/5/6 分别为 Scalar/Vec3/RGBA/Positions/Private。0/1/2 分别为 Single/ImagePlane/MeshVertices，3/4 为 BezierOpen/BezierCyclic |
| 48、52 | access、stride | u32 × 2 | 1 输入、2 需要的输出、0 未使用输出。每元素字节数依类型为 4/12/16/12/32 |
| 56、64 | offset、count | u64 × 2 | 所在映射内的字节偏移、元素数，未使用的输出两者均为 0 |

**通用解码方法**　先核对声明项数 K，输入游标从 `72 × K` 开始，输出游标从 0 开始。依次核对 ID、方向、类型、形状、步长及期望数量，跳过 access=0 的输出。使用各自游标作为预期 offset，每项检查 `stride > 0 && cursor <= limit && count <= (limit - cursor) / stride` 后再累加。limit 取实现的可用长度上限，再核对所需映射是否成功。拒绝空洞、覆盖、重叠、未知字段组合及不符合声明的形状。预览三角形尾部另行检查。数据紧排，无保证的 SIMD 对齐。成功时只按输出游标回报 bytes，不包含输入表和 64 字节保护区。

**算例**　入门包 `move` 处理 8 个点时，输入表为 [0,216)，mesh 为 [216,312)，delta 为 [312,324)，独立输出 moved 为 [0,96)。Reply 为 `offset=0, bytes=96, count=24, stride=4, format=6, access=2`。面板显示 324 + 96 = 420 字节。注意 Task.count=8，Reply.count=24。`gain` 的 8×8 图像则为 216 + 1024 + 4 + 1024 = 2268 字节。单值颜色及 1×1 纹理均为 252 字节，必须用 shape 区分。

## MeshBatch 属性保护

原生几何输入和输出。Point 位置为三个 float32，Selection 是按原始索引对齐的布尔掩码。可带命名 float32 或 float3 列和单值向量参数。位置仅通过专用通道修改。调用原生 allow_procedural_attribute_access 和 attribute_name_is_anonymous，拒绝匿名、受保护及内建名称，另行拒绝顶点组及 custom_normal。所有域要求已有列的域、类型完全匹配，不静默替换异型数据。经原生属性访问器读写并向几何日志登记 Read 和 Write。未选元素保持原值，新建列未选部分初始化为零。空几何显式定义，不允许把失败解释为成功的空输出。所有更改在独立候选上完成，校验后提交。不得修改其他输入、属性和组件，不隐式 realize 或替换拓扑。

## MeshBatch 域

操作码 5 同时服务无 Text 的 mesh_point（qx_mesh_domain 为 0）及持有原生 Text 的四个 mesh_*_text 域（1 至 4）。域与声明不符时停止。Detail 停用 Selection、Bindings 和 Reference。

| 域 | 权限和形状 | 保留符号 |
| --- | --- | --- |
| Point | Mesh 点，每点一个可写位置，允许零列 | @P、只读 @ptnum |
| Face | Mesh 面，对应 Primitive，至少一列可写 | 只读 @primnum |
| Corner | Mesh 面角，对应 Vertex，至少一列可写 | 只读 @vtxnum |
| Detail | 每次调用一行，透传几何，输出 Value 和 Vector，初值均为零 | @value、@vector、只读 @numpt、@numprim、@numvtx |

非 Detail 模板只处理直接 Mesh 组件，空域直接透传。Selection 由宿主按原生域求值，索引来自未压缩的原始域。面和面角没有 @P，禁止通过多个面或面角写同一顶点。Detail 没有属性域。三个计数来自直接 Mesh 的点、面、面角，缺少 Mesh 时均为零。为保证 float32 整数精确性，任一计数超过 2^24 时拒绝 Detail。

Bindings 是逗号分隔列表，各项可有首尾 ASCII 空格。最多八列，读写列 f@name 和 v@name 分别为原生 Float 与 Float3。读取和写入同一列的操作按语句顺序执行。缺失的可写列初始化为零，已存在的必须精确匹配域和类型。所有声明的可写列都会发布，包括程序未使用的列。执行上述属性保护规则，禁止覆盖异型列或删除原属性。

rf@name 与 rv@name 只读取第二个几何输入 Reference 的现有列，在程序中使用 @ref_name。Point 另允许 rv@P 读取 @ref_P。Reference 须在当前域具有相同元素数，每行按原始索引对应。宿主不比较拓扑、不匹配 ID、不转换空间，调用者负责对应关系。只有显式绑定的列会传输。带 Text 的列名匹配 ASCII [A-Za-z_][A-Za-z0-9_]{0,62}。保留 ref_ 前缀、P、offset、ptnum、primnum、vtxnum、numpt、numprim、numvtx、value、vector，专用 rv@P 除外。同侧禁止重名，两个输入间允许同名。

### MeshBatch 映射

- Header.reserved 为域编号。Task.count 为行数 N，Task.reserved 为输入每行浮点总数 I，Task.column 为输出每行浮点总数 O。Task.offset 为向量参数。源码由 source 和 source_size 给出。
- 输入开头是 584 字节 MeshSchema。两个 uint32 分别为域和绑定数，随后固定八个 MeshColumn。每列是 64 字节零结尾名称、uint32 宽度 1 或 3、uint32 参考标志 0 或 1。未使用的槽位填零。Worker 重新核对实际域、列数、宽度和总宽。
- 后接 N × I 个 float32 和 N 个选择字节。Point 先放 N 个 xyz，其后按声明顺序存整列，向量列内部逐行 xyz 交错。Face 和 Corner 省略位置。输出仅含位置和可写列，顺序不变，无列头、参考列或掩码。Detail 限 N=1、I=O=4、零列，输入为三个计数和一个零，选择字节为 1。输出顺序为 Value、Vector.xyz。
- 回复回显 Header 和包键。format=4，access=2，offset=0，count=N，stride=4×O，bytes=N×stride。这里的 stride 是每行总字节数，实际按列存储。宿主校验回复、64 字节尾部保护区及私有副本的全部浮点值。只按宿主的原始选择集写候选，任一列失败、超时或代次失效均放弃整批。
- 暂存预检为 584 + 64 + N × (8 × (I + O) + 2 − P) 字节，Point 的 P 为 12，位置直接从 Mesh 复制到输入映射，其余域 P 为 0，含输入快照、输入映射、两份掩码、输出映射、私有副本及哨兵。status.bytes 只统计两个映射的有效负载 584 + N × (4 × (I + O) + 1)。Blender 几何写时复制、Field 求值和 Worker 私有内存另计。

## 合成器设备策略与 Color 模板

每个 color 或 layers 节点必须声明 compute 和 gpu_compositor。color 入口检查 bpy.qcycles_nodes.FEATURES 的 color_device_v1，使用 translate 时还需 translate_v1。layers 入口直接检查 bpy.qcycles_nodes.TEMPLATES 中的 layers，该模板包含上述设备策略。旧试验包需补齐声明后重新打包，宿主拒绝猜测设备策略。没有匹配包时保留已保存的节点、参数和连线。几何模板不接受这些字段。

| 字段 | 合法值 | 行为 |
| --- | --- | --- |
| compute | cpu | Worker 仅执行 CPU 任务 |
| compute | gpu | 仅 GPU，失败终止本次求值 |
| compute | prefer_gpu | 作者保证无副作用及等价 CPU 结果。仅有效 GPU_OOM 或 UNSUPPORTED 允许一次 CPU 重试 |
| gpu_compositor | stage 或 reject | GPU 合成器允许主存暂存，或在派发前拒绝。CPU 合成器也可调用 GPU Worker |
| gizmo | 省略、none 或 translate | 仅 color 的 translate 启用追加在 Factor 后的两个原生像素插槽，保留原有插槽索引 |

ColorBatch 为操作码 3，ColorBatchGPU 为 4。请求中 Header.reserved 是宽，Task.reserved 是高，count 为宽乘高，column 为 1 表示单值颜色、0 表示二维纹理，offset[0] 为单个 Factor，offset[1] 和 offset[2] 为 X/Y，未声明时均为零。无源码、选择字节或命名属性。每像素 16 字节，按 Blender 内存顺序紧排场景线性预乘 RGBA float32，不钳制 HDR 或负值。回复回显完整 Header、包键及 count，stride 为 16，offset 为零，access 为 2，bytes 为 count × 16。format 取 2 表示图像、3 表示单值。宽和元素数同时校验，禁止改变尺寸或形状。保留纹理数据窗、显示窗、变换及原生采样设置，不传出宿主对象。

暂存预算按每像素 64 字节及 64 字节哨兵预检，覆盖双映射、私有副本和可能的 GPU 读回。512 MiB 可容纳 3840×2160，4096×2160 超限。首版不分块。单边上限沿用本分支合成器的 CPU 32768、GPU 8192。GPU staging 表示宿主传输方式，不能据此推断 Worker 使用 GPU。宿主忽略过期回复，任何非有限输出、形状错误或不可回退的错误均终止合成，禁止写出失败帧。只接受二维 RGBA16F 或 RGBA32F 可读纹理。读回检查布局与有限性，独立输出纹理按目标精度转换和回读逐字节校验，复用读回缓冲。宿主错误 HOST_GPU_READBACK_CPU_OOM、HOST_GPU_READBACK_INVALID、HOST_GPU_OUTPUT_ALLOCATION_FAILED 和 HOST_GPU_UPLOAD_VERIFY_FAILED 均不得触发 Worker 回退。

尝试回退前先核对操作码、请求、代次、包键、状态、尾部哨兵。允许回退的 GPU 错误回复必须将 offset、bytes、count、stride、format、access 清零。只允许当次 GPU 执行失败，握手失败不可回退。关闭本包 Worker 后从原始输入建立全新映射与进程，沿用可选总截止时间和取消代次。取消后不得发布。status 的 backend 为最近请求的设备，fallback 记录触发 CPU 重试的原因，gpu_staging 只记录宿主纹理传输。声明等价性需要包作者提供测试，宿主无法从协议推断算法是否等价。

Worker 可在首次 GPU 请求初始化设备。若确认**整个包**在当前启用期内均无可用 GPU 后端，可在返回 `Unsupported` 时将 `diagnostic` 设为精确的 `GPU_UNAVAILABLE` 并以 NUL 结束。仅对 `prefer_gpu`，宿主在完成上述校验且新进程的 CPU 重试成功后，记住该包的结果。同一注册内后续 `prefer_gpu` 请求直接派发 CPU，状态为 `backend=CPU`、`fallback=GPU_UNAVAILABLE`。停用再启用会重新探测。只声明 `gpu` 的效果仍严格使用 GPU。显存不足、暂时忙碌、单一算法或输入限制不得发此标记。普通 `Unsupported` 和 `GpuOom` 仍逐次处理。该可选提示不改变 Wire 布局，未识别提示的宿主只对本批重试。

## Layers 模板

注册入口检查 `"layers" in bpy.qcycles_nodes.TEMPLATES`。保留 Image、Factor、X、Y 的标识与顺序，停用 X/Y，追加 Overlay、Mask、Value、Vector、Depth。持久化 qx_layers 标志，在缺包时保留链接与默认值。不得与 qx_translate 混用。模板与已保存标志不符时停止。模板仅支持一个颜色输出。

六个平面的固定顺序为 Image RGBA、Overlay RGBA、Mask R、Value R、Vector XYZ、Depth R。颜色是场景线性预乘数据，其余平面按数值读取，不隐式钳制或做颜色转换。链接仍服从原生插槽转换。第一个非单值平面决定原生 OperationDomain。Blender 按各输入的变换、显示窗、数据窗、插值和边界选项完成采样。对齐后按同一像素索引关联。原生采样不会重投影向量或自动选择最近表面，算法若要求深度保边、特定空间或单位，须在输入端显式处理。GPU 标量读 R16F 或 R32F，三维向量读 RGB 或 RGBA 浮点纹理，忽略可能存在的第四通道。未声明额外采样器或任意重映射接口。

- 操作码 6 为 LayersBatch，7 为 LayersBatchGPU。尺寸、Factor、输出步幅与颜色模板一致，X/Y 保留为零。Task.column 的低六位分别表示以上六个平面是否为 Single，其他位必须为零。全单值时宽、高和 count 均为 1。1×1 纹理位为零。输出格式 `5 | (column << 8)`，严格回显形状。
- 所有平面顺序紧排，无头部、无对齐填充。每个平面以 float32 存储，通道数依次为 4、4、1、1、3、1。单值平面仅存一个元素，其余存 N 个元素，N 为宽乘高。Worker 按位判断广播，复算 offsets，不接受外部偏移。输入和输出拒绝非有限值。回复映射只含 N 个 RGBA。预检失败不终止健康 Worker。CPU 结果共享经过校验的宿主私有副本。GPU 暂存先释放不再使用的输入，缺少四通道缓冲时再为上传校验分配空间。两种路径都不共享 Worker 可写的结果映射。
- 设 F 为输入浮点数之和。status.bytes 为 4F + 16N。宿主预检为 8F + 32N + 64 字节，另在 Vector 为纹理时保留 4N 字节。在原生输入处理前检查各输入数据尺寸、预计变换后画布及预算，域对齐后按实际结果复核。该限制覆盖桥接暂存。上游节点及 Blender 的原生类型转换、域对齐所用内存另计。六个全尺寸平面共需 148N + 64 字节，512 MiB 可接受 1920×1080，会在派发前拒绝 3840×2160。当前 qx_layers 示例声明 2048 MiB，在宿主额度足够时可以传输六路完整 UHD。只有 Image 为纹理时需要 64N + 144 字节。不可套用单路 UHD 结果推算六路 UHD 吞吐。

## 宿主交互与路径

translate 复用节点编辑器背景图和图像编辑器 Viewer 的原生 Translate 控件。只对声明一致、当前有效且未静音的节点开放。节点编辑器中须启用背景图、操控器和活动节点开关。X/Y 已链接、被动画或驱动控制时禁止写回，带 NLA 的树保守禁用控件。依旧允许由连线或动画驱动算法。拖动校验树会话 ID、节点标识符和两个属性，不自动插帧，使用原生撤销。扩展不得提供绘制、拖动或反向 RPC 回调。

原生采样曲线 `CompositorNodeBezierPath` 引用原生曲线物体，和直接绑定 Curve 的扩展共用 Viewer 操控器的编辑保护。它独立于扩展信任、包注册与 Worker，不产生 IPC。可用 `hasattr(bpy.types, "CompositorNodeBezierPath")` 检测。实现见 `node_composite_qx_curve_position.cc::BezierPathOperation` 和 `rna_nodetree.cc::def_compositor_sample_path`。

- `object` 指向传统曲线物体，`object.data` 必须恰含一条二维 BEZIER 样条、至少两个锚点。可闭合。采样修改器前的求值曲线。形态键与二维曲线快照共用原生混合，不受物体活动形态键或独显开关影响。局部点 (x, y, 0, 1) 乘求值物体的世界矩阵后取 XY，单位像素，世界 XY 零点为画面中心。先变换控制点再计算弧长、切向和法向。没有相机透视、深度或修改器变形。无引用、多样条、非有限数据、编辑模式缓冲区和非单值输入均不能发布结果。
- `mode` 为 FACTOR 时，Factor 是总弧长比例。为 LENGTH 时，Length 是从起点沿线的距离。两者都接受有限 Float 单值，按可用范围夹取。闭合路径的终点取起点。直接对三次贝塞尔的速度做有界自适应数值积分，再反求段内参数。显示分辨率不参与采样。结果为浮点近似。
- Position、Tangent、Normal 为单值三维向量，Z 为零。切向沿曲线前进方向归一化，平面法向为 (Ty, −Tx, 0)。折点优先取下一有效段，开放末端取最后有效段。整条零长时位置为首点，两个方向为零。X、Y 是位置的同名分量。合成器没有几何域 Field 上下文，不提供沿线「值」输入输出、类型下拉、所有曲线或曲线编号。
- `show_curve_gizmo` 仅控制交互，静音或不满足编辑保护时不写回。Node 新建操作符 `node.new_bezier_path` 需要对应节点的 UI 上下文。脚本直接设置 `node.object`。新建物体默认 `hide_render=True`，引用现有物体不改可见性。

Viewer 直接编辑曲线点的 co、handle_left 和 handle_right。按 Blender 的部分选择规则，拖动 AUTO 手柄会切换到对齐，拖动 VECTOR 手柄会将该侧切换到自由。对齐时保留对侧长度，自由时对侧不随动。拖动锚点时移动整个三元组并重算自动和矢量手柄。Esc 还原坐标和类型。原生节点用投影矩阵的 XY 线性部分反算局部位移，近奇异变换禁用拖动。扩展示例仍使用原来局部像素坐标和只读快照，协议不变。编辑器不向 Worker 发送鼠标事件。

Curve Position 使用传统 Curve ID，限一条一维 NURBS，阶数 2 到 64。Factor 为有限 Single，夹到 0 至 1 后按有效结点区间求值。闭合时 1 等同于 0。输出 X/Y/Z 为曲线局部坐标，不自动转换像素、弧长、物体变换或修改器。无效权重、缺失和多条曲线在求值时报错。曲线纯引用，不复制控制点到节点存储或交给插件。

## 失败及可观测性

所有请求须可诊断，至少含包、操作、代次、请求、结果或错误。超时不能由心跳无限延长。故障时关闭资源，无法安全恢复时结束本包进程，重新握手后重试新请求。坏数据不得进入场景、已发布结果或缓存。普通修改器、渲染逐帧或子帧求值、新建原生 Packed Bake 可以运行。渲染可以复用视口或渲染阶段已有的有效几何解算结果。未命中时按本次输入求值，失败时取消输出。普通几何节点应由声明的输入决定结果，变化的参数须经输入传递。包状态的 geometry_hits 记录宿主直接复用的解算次数，这类命中不增加 requests 和传输字节。input_hits 只统计 Worker 请求中的输入映射复用。Tool 和未保护的历史写入路径须提前拒绝。应用修改器时检查目标本身及其前方启用视口求值的修改器。后方修改器及已关闭的前置修改器不阻止原生 Apply。目标即使关闭也要检查，因为 Apply 会强制执行目标。插件私有缓存的生成、提交、保存、恢复和清理完全由插件负责。插件退出时不得留下冒充完整状态的部分文件。不得把取消变成自动重试。生产发布必须记录测试平台、实际支持集和未验证边界。

## Windows x64 参考实现

- ZIP 使用 Blender 扩展入口及 `nodes.json`。精确键取自节点包 ID 和 `nodes.json` 版本，见[安装版本与工程身份](#安装版本与工程身份)。Text 是节点的 `source` 属性。仅在已授权节点扩展并启用该包时计算。
- 本机依赖根来自 `QCYCLES_NODE_DEPS`，例如声明 `{"solver":"2.1.0"}` 会预检根目录下的 `solver/2.1.0`。库文件及实际二进制兼容性由 Worker 复核。主进程不加载依赖，不改变搜索路径。
- 进程入口按顺序接受十进制任务映射、回复映射、任务事件、完成事件句柄，最后可附依赖根目录。包内私有缓存完全归 Worker 管理。设备工作结束、读写视图释放后才能发送完成事件。禁止跨请求保留映射。严禁把插件缓存路径作为用户工程给出的启动参数。
- `source/blender/nodes/QX_wire.hh` 为布局依据。小端 Header 32 字节，Task 65808 字节，Reply 400 字节。HELLO 与执行请求都必须回显 Header 和固定 64 字节包键。Task 的 input 和 output 是独立的映射句柄。Task.release_event 占原保留区首八字节，source 从字节 272 开始。输出末尾 64 字节越界检测区不计入 bytes，插件不得写入。
- 包默认单通道同步。每个主 Worker 启动时新建独立 Windows Job。单进程及整个 Job 的系统提交内存上限均取自注册时的 `worker_memory_mb`。批量暂存预算按包声明及全局策略核准。暂存预算不涵盖 Blender 自有几何分配、所有包总内存或显存。
- `bpy.qcycles_nodes.packages()` 返回已启用声明副本。`new(tree, key, effect)` 创建桥接节点。`status(key)` 提供 PID、进程代次、请求计数、上一次负载字节、编译数、形状、宽高、GPU 暂存标记和消息。`cancel(key)` 取消该包当前代次，不能撤销已经发布的数据。

- status 的 input_maps、output_maps、input_hits 与 idle_bytes 分别统计映射创建、输入复用和当前闲置字节。input_bytes_total、output_bytes_total 按方向累计。allocation_ns、packing_ns、exchange_ns 和 validation_ns 是成功请求的累计耗时，交换包含握手、调度、IPC 和算法。宿主独占闲置输入区，Worker 每次仍须释放句柄。结果映射不复用。

## 请求时间与取消

- 协议 1 新增宿主能力 `optional_timeout_v1`。包在 `nodes.json` 省略顶层 `timeout_ms` 或声明整数 0 时不设包级时限，`packages()` 返回 0。声明 1 到 2147483647 的整数时按毫秒计时。拒绝布尔、负数、浮点、字符串、空值和越界值。使用省略、0 或超出旧版范围的声明前先检查此能力。旧包已声明的正值继续生效。
- 后台进程、正式渲染和受保护烘焙的宿主请求上限默认 300000 毫秒。可在启动前用环境变量 `QCYCLES_NODE_OUTPUT_TIMEOUT_MS` 设置 1 到 2147483647 的十进制整数。空值、0、负数、越界或非法值使用默认值。进程首次使用时读取，包声明的正值与宿主上限取较小者。此限制适用于单次 Worker 请求，不能用作整帧、整个作业或系统调用的硬时限。普通前台交互仍按包声明。等待时轮询包的取消代次，后台及正式输出还会检查 Blender 中断状态，合成器同时检查当前求值的取消状态。
- 计时从进入包请求开始。排队、启动、握手、辅助进程、计算和等价回退共用截止点。等待通道逾期返回 QUEUE_TIMEOUT，不杀占用通道的其他任务。执行中超时返回 TIMEOUT，回收该包进程组，下次请求重新握手。系统调用和清理可能延后实际返回。
- 不限时仍检查进程退出与取消代次。宿主按短等待间隔轮询，不用心跳延长截止点。无限等待时不能保证挂起自动恢复。同步 UI 没有专用中止按钮，调用者须确保有可用的独立取消路径。取消放弃未提交的输出，不自动重试。

## 解算内存

- `nodes.json` 顶层可选 `worker_memory_mb`，单位 MiB。省略时为 512。允许 1 到 2147483647 的整数，以有符号 32 位参数表示。布尔值、零、负数、浮点、字符串、空值及溢出均拒绝注册。没有无限制哨兵。使用该字段时先检查 `worker_memory_v1` 能力。Wire 仍为协议 1。
- Windows x64 将 MiB 转为字节后同时设置 JobMemoryLimit 和 ProcessMemoryLimit。该值限制主 Worker 与所有后代合计的系统提交量，不预分配、不保证分配成功、不限制 GPU 显存。过小可能使进程无法启动，过大可能使系统先于 Job 耗尽内存。多个包的额度独立，宿主不为它们预留整机容量。
- `budget_mb` 是独立的宿主每批暂存预算，详见上文容量与策略。提高解算上限不会扩大可传输的几何或图像尺寸。超出暂存预算在派发前报 BUDGET_EXCEEDED。包内分配失败应回传 CPU_OOM。来不及回传的进程异常按 WORKER_EXIT 处理，宿主不能仅凭退出推断 OOM。
- 注册后可通过 `bpy.qcycles_nodes.packages()` 查看两项值。改动限额须重新注册包，旧进程组退出后新限额才生效。禁止从工程数据或运行时请求调高限额。

## 包内辅助进程

- `nodes.json` 顶层可选 `max_children`，为 0 至 2147483646 的整数，缺省 0，另受宿主策略约束。布尔值、浮点数和越界值均拒绝注册。声明时先检查 `worker_children_v1` 能力。Wire 仍为协议 1，HELLO、取消代次及共享映射均只面向主 Worker。状态中的 PID 是最近一次调度记录的主 Worker PID，不是实时进程清单。
- 宿主在主 Worker 恢复执行前将其纳入 Job。并发进程总数上限为 1 + max_children，计入所有层级的后代。禁止脱离 Job、借其他包启动、访问其他包的服务或把辅助进程注册为第二个主 Worker。所有进程合计使用同一份 Job 内存额度。映射预算、系统提交量和 GPU 显存是不同指标。
- 主 Worker 应立即清除四个启动句柄的继承标志。辅助进程默认不继承句柄。需要私有管道时使用显式允许列表，仅传必需的管道端点。禁止转交宿主握手、请求和结果句柄或 Blender 指针。辅助进程只能使用包内协议及私有数据，交付 Blender 的候选结果由主 Worker 验证、写入并提交。
- 任务等待包含辅助进程的启动、数据传输和计算，禁止通过子任务延长截止期。辅助进程异常、回复无效或资源不足时丢弃相关结果，返回明确错误。主 Worker 无响应时依靠独立取消或包主动声明的超时。执行中取消、任务失败或禁用时回收本包进程组。主 Worker 空闲退出也触发回收。后续任务使用新的代次。新任务不会恢复未提交的旧数据。辅助进程的单独退出由主 Worker 监测，宿主不能代替它判断算法是否成功。

## Wrangle 语言子集

这是独立实现的 VEX 风格表达式语言，不含 SideFX 编译器或运行时，未承诺原版兼容。程序使用原生 Text ID，在 Worker 内编译。每个选中元素按语句顺序写回自身，原始编号在选择后仍然有效。

- 四域 Wrangle 使用上表对应域的符号。列可按宽度使用 f@ 或 v@ 前缀，或由 @ 自动匹配。所有域均可读取 @offset。
- Point 可写 @P 或 v@P，向量支持 .x、.y、.z。
- float 和 vector 局部变量、标量广播、括号、常见四则运算优先级、赋值与四种复合赋值、分号、行注释与块注释。函数包括 set、dot、length、sin、cos、sqrt、abs、floor、ceil、min、max、clamp、lerp。
- 含协议末尾 LF 最多 64 KiB 源码，最多 16 个局部变量、32 层表达式、512 条内部指令。最多缓存 8 个程序，按完整源码和规范化的有序布局匹配，包括域、列名、类型宽度和参考标志。参数、属性值与行数变化无需重编。错误报告源行号，运行时错误还报告域与原始编号。诊断按固定回复长度过滤可打印 ASCII。
- 不支持循环、跨元素写入、任意宿主代码、拓扑修改、跨行采样或第三个输入。除零、负数开方、非有限计算结果或类型错误令整批失败。参考包在 65536 行起切分为四个不重叠区间，主执行线程负责一个区间，其他三个使用包内线程。所有线程汇合后按索引顺序报告最早失败行。

Mesh Point Wrangle 将 Bindings 设为 f@weight，Offset 设为 (1, 0, 0)，在 Text 中输入下面的程序并绑定到节点。

~~~c
float scale = clamp(1 + @ptnum * 2, 1, 4);
vector delta = @offset * scale;
@P += delta + set(0, @weight, -1);
f@weight = dot(v@P, set(1, 0, 0));
~~~

## 求解与工具

协议 1 的 `mesh_preview_v1` 是按需协商的几何预览能力，使用前检查 `bpy.qcycles_nodes.FEATURES`。节点顶层可选 `"preview": "mesh"`、`"triangles"` 或 `"surface"`。仅适用于 socket_schema_v1 的 GeometryNodeTree。第一份 Geometry 输入是主网格，唯一的 Geometry 输出必须从它派生，声明 mute 时也只能指向它。mesh 只允许一个几何输入。可附加已支持的数值或 Field 输入，不能带私有 Bundle、其他输出或模板。普通节点省略此项。保存的声明首行分别为 `1P`、`1T` 和 `1S`。

原生几何查看器可单独消费预览输出，也能与下游或组输出并联。激活查看器时，编辑器必须具有目标物体上下文。只固定节点树而没有物体 ID 时，应提示恢复物体上下文。查看器不会替代修改器的最终输出，抓取写回仍须单独验证目标。

扩展可用 Blender 绘制回调显示自己的预览缓存。只标示当前会话实际保留、可回看的帧，回跳、失效与淘汰后同步更新，停止预览或卸载时清除。时间线遵循用户的缓存显示设置。临时范围不能当作原生模拟区烘焙依赖。

- 主线程调用 `start_preview(obj, modifier, node, hz=30)`。频率须为有限正数，代表请求刷新频率，不保证实际帧率或每秒物理时间。只允许可见对象的顶层节点，按包独占。工具通过 `preview_matches(obj, modifier, node)` 验证当前目标，用 `preview_active(key)` 和 `stop_preview(key)` 查询及结束会话。启动和停止由可信 UI 或用户脚本控制，打开工程不自动开始。非活动实例透传，不派发预览请求。
- SocketBatch 使用 Task 的字节 216、224、232 各一个小端 uint64，依次为 session、tick、triangles。普通请求全零。会话和刷新序号从非零开始，同一 tick 可重复求值，重复读取不得额外推进。按会话、进程代次及 tick 区分状态，旧代次不能续接。tick 不代表时间线帧号。进程退出后需重新显式启动。
- mesh 只传已有列，triangles 模式在只读输入最后追加 triangles × 3 个小端 int32 顶点索引，来自 Blender 当前三角化，每个索引位于 [0, count)。索引尾部不计入 column，长度与预算检查包含这部分。无三角形拒绝。Worker 须核对各列、乘加、范围、拓扑和自身算法的退化条件。输出仅位置，宿主验证并复制到独立候选，保留其余原生组件和属性。
- `preview_mesh_inputs_v1` 允许 triangles 和 surface 在主网格之外接收独立点数的辅助网格。每个辅助输入在原位置使用 Positions / AuxiliaryVertices (5)，在所有声明的端口后按输入顺序追加同 ID 的 TriangleIndices (7) / AuxiliaryTriangles (6) 列。两列步长都是 12 字节，分别为 f32 xyz 和三个小端 int32 局部顶点索引，各自 count 为点数和三角形数。空输入两列的 access、offset、count 均为零。实例须先实现。非空网格必须有三角形。Task.count、Task.triangles 和 FIELD 始终对应主网格。
- `surface_preview_v1` 支持在主网格边域求值 `EDGE_FIELD`。类型为 NodeSocketFloat 或 NodeSocketBool。布尔默认值须为 JSON 布尔值，省略为 false。线上分别为 EdgeScalar (8) 或 EdgeBoolean (9)，形状 SurfaceEdges (7)，每边一个 f32，布尔严格为 0 或 1。边域和点域输入都按原网格索引求值。
- surface 在辅助索引后依次追加三列，均计入 Task.column。只读 `$corners` 为 CornerIndices (10) / SurfaceCorners (8)，每个原始面角三个 int32，依次为点、边、面索引。只读 `$time` 为 Vec3 / Single，三个 f32 分别是求值帧、每秒帧数和保留零。可写 `$split` 为 EdgeBoolean / SurfaceEdges，每条原边一个 0 或 1。主三角形尾部在本模式下索引面角，不索引点。几何输出为 Positions / SurfaceCorners，按原始面角顺序返回 xyz。几何列和掩码均计入 Reply.bytes 和 Reply.count。
- 宿主只在候选网格上按掩码调用 Blender 原生 split_edges，沿用原生属性传播。仍指向同一顶点的面角坐标须完全一致。掩码非法、位置冲突、非有限数或预算不足时拒收并终止预览。算法自行管理分裂后的粒子对应、状态、步长和回看策略。宿主不推断断裂条件，也不以刷新次数替代场景时间。需要时间线驱动时，由工具在帧变化时标记活动对象更新，禁止在回调中递归求值。
- 每次派发都要及时答复。同包 Worker 可在内部线程合并待处理输入，只返回已完成的稳定副本。异步任务须在答复前复制所需输入，禁止保留宿主映射供后台访问。建议限制待处理队列并明确预热、合并、取消及失败行为。status 的 preview_ready 仅表示当前刷新收到通过协议和数据校验的答复，预热时可以返回输入并附可打印 ASCII 提示，不意味着物理收敛。计算不得回调 bpy。无超时时阻塞的同步接口仍可能阻塞 UI。
- 用户信任的工具可以在主线程拾取、更新原生参数和显式复制已求值网格。工具不获得 Worker 通道，须核对命中对象、点序和空间，处理释放、取消与保存。停止预览撤销本包代次并回收活动进程组，其他包继续工作。瞬态状态不会写进 .blend。正式渲染实际请求此节点时，无论预览是否启动，都只透传主输入并报告 `PREVIEW_ONLY` 警告。渲染不读取临时会话，也不因该警告中断。受保护 Bake 不能把临时预览或未启动时的透传误记为解算结果。端口透传、正式逐帧求值及历史缓存的区别见设计第 7 节。

## 原生模拟区和解算角色

协商 `simulation_zone_v1`。普通几何外部节点不需要额外标记，可在原生 Simulation 和 Repeat 区按需执行。可选的节点顶层字段 `simulation` 仅适用于 GeometryNodeTree 的 socket_schema_v1，不与 preview 或私有票据混用。角色只描述时间和状态的用法，不强制具体算法、设备、布线或时间积分方法。

- `"simulation": "full"` 保存为 1F。完整模拟器通常在区外使用，拥有自己的初始状态、预热、子步、有效检查点和回放策略。按场景帧和输入重建目标结果。两台模拟器串联各算各的，按需执行意味着未请求的分支可以完全不算。区内可消费显式状态和图传入的时间增量，按每次显式迭代求解。若具体插件不能这样工作，应检查上下文并报告不支持。
- `"simulation": "step"` 保存为 1D。单步解算器声明标识为 delta_time 的 NodeSocketFloat / SINGLE 输入。连接 Simulation Input 的 Delta Time（秒）或图中显式分配后的值。状态来自输入几何、字段与其他原生数据，候选状态送往 Simulation Output。区外也可用于显式的一步。零增量的初始化和允许的子步由插件负责。不得私自开时钟。
- 两种角色都在全部声明列之后附加一个只读 `$simulation` 列，类型 SimulationInfo (11)，Single，count 1，stride 40。按 QX_wire.hh 中 SimulationSample 用 memcpy 读取。依次为原生计算上下文哈希的两个 u64、求值帧（含子帧）和帧率两个 f32、节点标识、最近的 Simulation Output 标识、最近的 Repeat 迭代序号三个 i32，以及场景会话标识 u32。缺省区标识和迭代序号为 −1，首轮为 0。上下文包含外层组和迭代路径，不能跨进程重开作为持久身份。
- 同帧同输入重复求值、并行请求、回放或重试允许重算相同候选。参数变化必须从前一有效状态重算，禁止把请求数当作步数。历史相关的全步节点须自行验证输入历史和检查点，缺少有效历史时明确失败。SDK 没有私有状态提交通知。缓存只能是可丢弃的派生数据，不能依赖 Worker 常驻，不能将私有票据、设备指针或未提交的结果当作正式历史。要持久化的状态经 Blender 可烘焙数据和显式连线传递。
- 开启物体的逐帧模拟缓存。同一外部几何节点修改器中所有被求值的模拟区共享提交边界。修改器失败时保留历史和修改器输入。编辑时替换当前帧并失效其后历史。原生跳帧仍最多给出一帧增量，并可能标记缓存无效。需要每帧历史时使用逐帧播放或新建 Packed Bake。只读渲染按需检查实际请求的模拟区。下游原生 Bake 命中时直接使用它，未被请求的上游无需另行烘焙或保留历史。整数帧读取有效的精确状态，子帧可以用相邻整数帧插值。模拟结束后保持末帧。历史失效、缺少所需样本或无法解码模拟帧时报告警告并使用模拟区输入，继续执行下游。该路径不补算、不推进、不写回历史，不将警告升级为帧失败。输出可能与完整解算不同。实际执行的 Worker 退出、超时、取消、协议错误、非有限值或内存失败仍中止受影响的输出。新建的受保护打包任务一起成功或取消，保留原有模拟历史。禁止替换已有打包结果、磁盘写入和破坏性 Calculate to Frame。不同修改器的普通视口提交彼此独立。
- 临时预览与私有资源不能写入模拟历史。写入历史时，同一修改器内有连接的此类节点仍受保护。输出完全未连线的外部几何节点不参与预检，连到 Viewer、Bake 或嵌套组的路径保留检查。活动预览物体也不写入本物体其他修改器的模拟区。不要把临时预览经其他物体间接作为正式输入。正式抓取应通过可重放的关键帧、物体轨迹或已烘焙输入进入原生求值。实时鼠标事件不自动录制。


## 动态视口操控器

宿主能力 `dynamic_gizmo_v1`。几何 schema 节点可在与 `schema` 同级的位置放置非空的 `dynamic_gizmos` 数组。宿主从已注册的包描述解析绑定，普通 Worker 只见几何与输入值。该能力无需新的 Wire 字段。桌面界面中使用 Blender 原生 GizmoGroup，后台模式只执行节点计算。

```json
"dynamic_gizmos": [
  {"id":"each","style":"MOVE","attribute":"position","ids":"id","size":0.115},
  {"id":"grab","style":"BALL","input":"center","size":0.78},
  {"id":"angle","style":"DIAL","input":"angle","origin":"center","size":1.03}
]
```

| 字段 | 含义 |
| --- | --- |
| id | 声明内唯一 ID，遵循包标识符规则。不可用显示名作为端口引用 |
| style | MOVE 是原生移动圆环。BALL 组合中心圆环和主题色 XYZ 三轴。ARROW 是沿轴增减标量的箭头，SCALE 是控制一个标量的方头杆，DIAL 是以弧度写回的视向旋转环 |
| input 或 attribute | 只能指定一个。MOVE 和 BALL 写 Vector，其他三种写 Float。input 指向同节点 SINGLE 端口，attribute 指向活动物体原始 Mesh 的 POINT 域 FLOAT_VECTOR 或 FLOAT。position 会直接改原始顶点，想保留原始位置时可改写自建的偏移列 |
| ids、mask | 只用于 attribute。ids 必填，指向唯一 INT 点属性。mask 可选，指向 BOOLEAN 点属性，仅为真的行显示。不做点序回退或自动生成 ID。列名遵循标识符规则 |
| origin | 可选局部三元组，默认零。也可指向同节点 SINGLE 向量端口或同网格的向量属性，取决于绑定来源。向量目标加到原点上。ARROW 的位置还沿轴叠加标量值，SCALE 与 DIAL 以原点为中心 |
| axis | ARROW 或 SCALE 的局部非零方向，分别默认 +Z 和 −X。按物体变换换算位移。SCALE 的方头样式本身不缩放几何 |
| color、size | 可选 RGB 三元组，分量 0 到 1。BALL 的三条轴沿用用户主题。size 为大于等于 1e-7 且不超过 1e7 的世界空间显示尺寸，默认 1 |
| enable | 可选，指定未连线的 SINGLE Float 开关，非零显示。插件决定何时启用和哪些行可用。没有基于点数、鼠标距离的自动激活 |

一次批量读取每组声明的点列。以物体、修改器、树、节点、声明 ID 和稳定点 ID 区分目标，保留原生控件实例，按变化更新。原生控件分别参与 Blender 绘制和拾取，不保证单次 GPU 绘制。重叠时由 Blender 决定命中次序。重复区内按声明显示一次，不为每轮复制同一写入目标。若需逐轮操控，先把各轮的可编辑值存到控制网格的独立 ID 上。不会反向编辑求值副本、实例引用或模拟缓存。

目前只扫描活动且选中的物体在对象模式下可见的几何节点修改器顶层树，包括树内的区，不递归子组。总操控器和修改器操控器开关必须开启。静音、失配、缺包、禁用信任、渲染期间不可操作。只读、已连线、对应动画或驱动控制的目标禁止写入。NLA 轨保守禁用，Mesh 带动画、形态键或多用户时不开放点编辑。共享节点树的输入仍然共享。数据重复、缺失或非有限时相应组不显示。稳定 ID 须由插件或作者在增删、重排后维护。拖动期间不应更换数据所有者。Esc 恢复仍有效的目标，确认后可撤销，值沿用 Blender 保存机制，不自动录制事件。交互用于正式动画时仍需按模拟契约将输入显式关键帧化或烘焙。

### 插件的 Gizmo 显示责任

**插件必须自行管理自己创建的 Gizmo，至少采用以下一种方式。**

- **按使用场景自动隐藏。** 插件应明确控件属于哪个节点、物体或专用工具。创建控件的节点或物体不再选中，或退出需要控件的操作场景时，按其归属自动隐藏整组控件。例如节点编辑工具随节点选择显示，物体编辑工具随活动物体选择显示，抓取工具只在抓取模式中显示。
- **提供一键开关。** 插件可在自己的节点面板或工具面板提供清晰的“显示操控器”开关，一键隐藏或恢复本插件的 Gizmo。标明开关作用于哪个节点、物体或整个插件。关闭后中心、点、已展开的轴和跟随控件均应隐藏，不再参与拾取。重新开启时仍须满足宿主的可见性和可编辑性条件。

插件不得通过改动 Blender 的总操控器、修改器操控器开关或其他插件的设置来隐藏自己的控件。隐藏控件不应改变几何或解算结果。仅收起附属手柄、保留所有基础圆环，不能代替整组隐藏。

当前宿主按活动物体筛选，不统一要求节点编辑器选中节点。插件若需要节点级显示条件，应自行管理。整组控件可共用同一个 `enable` 输入，包含 `follow` 控件在内的每项声明都要引用它。`enable` 读取未连线的 SINGLE Float，零值、非有限值或已连线时隐藏。插件自行提供一键操作。下文的临时选集只表示控件目标的选择。

### 临时选择与显示策略

在 `dynamic_gizmo_v1` 基础上协商 `gizmo_interaction_v1`。由包按控件声明是否需要交互状态。以下示例在所属物体选中且可操作时保留中心移动控件，点击单个点才展开它的 XYZ。点击中心可显示额外的旋转环。

```json
"dynamic_gizmos": [
  {"id":"point","style":"MOVE","attribute":"position","ids":"id","size":0.115,
   "interaction":{"click":"SELECT","shift_click":"TOGGLE","drag":"SELECT",
                  "outside":"CLEAR","active":{"style":"BALL","size":0.78},"events":true}},
  {"id":"center_handle","style":"BALL","input":"center","size":0.78,
   "interaction":{"click":"TOGGLE","outside":"CLEAR"}},
  {"id":"turn","style":"DIAL","input":"angle","origin":"center",
   "interaction":{"follow":"center_handle","visible":false}}
]
```

- `interaction` 为可选非空对象。宿主用原生 CLICK 和 CLICK_DRAG 区分点击与拖动，拖动沿用 Blender 的命中、阈值、吸附、取消和撤销。没有自定义绘制、执行表达式或 Worker 回调。
- `click`、`shift_click`、`drag`、`release`、`cancel` 分别对应单击、Shift 单击、开始拖动、拖动后值发生变化、取消或最终值未变。结束时按原生控件退出后的目标数值判定，拖回原位和 Esc 都算 cancel。只提供手势边界，不逐像素通知。目标失效时不保证结束通知。使用 SELECT 替换本控件的选集，ADD 追加，TOGGLE 切换，REMOVE 移除，CLEAR 清空，KEEP 不变。缺省 KEEP，shift_click 缺省沿用 click，cancel 缺省 RESTORE 恢复拖动之前的选集。多个 ID 同时展开时仍逐个编辑。
- `outside` 缺省 KEEP，可设 CLEAR。仅有此类活动选集时，在 3D 视图的普通左键单击中用场景射线判断空白。命中表面时交还原生选择，未命中则消费本次单击，保留物体选择。射线不代表所有非网格对象、线框和叠加元素的可拾取范围。
- `visible` 是未选中时是否可见，`active.visible` 是选中时是否可见，均默认 true。可在 `active` 中覆写 size、color、style。允许 MOVE 与 BALL 切换，或 ARROW 与 SCALE 切换，沿用声明的轴和数据绑定。DIAL 保持 DIAL。显示策略不会越过 mask、enable 或原生数据写入检查。
- `follow` 引用同节点另一个具有 interaction 的独立控件，按相同点 ID 列关联，或在两个输入控件之间关联。跟随者没有自己的选集，不能再声明动作，禁止链式和循环引用。没有来源时按未选中显示。
- 选集区分物体、修改器、树、节点、包、控件和实际数据，在同一会话的视图间共享。纯选择只请求重绘，不改场景数据、不创建撤销步骤、不写 .blend。切换物体保留各自状态。撤销、重做、读入文件会清空选集和事件，旧绑定不能写回。注销时清理该包。重新绑定、重命名或目标不再可用时不保证保留选择。
- 可信扩展可以在主线程 3D 视图上下文调用 `api.gizmo_selection(__name__, modifier, node, "point", ids=[101, 104])` 替换临时选集，省略 ids 查询，空序列清空，返回 frozenset。使用登记时的模块名。点使用稳定整数，输入只有 0。未知、遮罩外或类型不符的 ID 会整批拒绝。不要在计算、绘制或依赖图回调中修改选集。
- 显式启用 `events: true` 后，主线程 `api.gizmo_events(__name__)` 取走该包最近至多 256 个事件并清空队列。每项仅含 object_uid、modifier_uid、tree_uid、node（当时的节点名称）、effect、control、target（稳定 ID）、part（原生部件）、phase、selected。outside 的 target 与 part 为空。脚本直接设置选集不生成鼠标事件。这些通知供临时工具使用，不能作为动画、状态重建或模拟时钟。后台模式不提供视口交互。

## 曲线默认值与新建按钮

带有 `curve_defaults_v1` 的宿主在添加菜单、搜索和 `bpy.qcycles_nodes.new` 创建声明了 `curve_2d` 的节点时，为每个节点分配一份独立的二维贝塞尔曲线。节点数据块下方始终显示带加号的“新建”按钮。已有曲线时点击它，按相同规则另建并绑定独立曲线，无需先清空引用。重新指定数据块不会改写原曲线。复制、打开工程和求值不主动创建或替换数据。

受信任的扩展可在 `register_node_module` 传入 `curve_factories={effect_id: factory}`。回调 `factory(node, curve, scene)` 只填充宿主分配的空 Curve，提供一条至少含两点的二维贝塞尔样条。已协商多样条的节点可提供多条，每条至少两点。偏好形状、通道和尺寸由扩展决定。未声明回调时使用开放的直线。回调不持有 RNA 引用，不修改旧曲线、其他节点、场景或连线。失败时丢弃未绑定的曲线。注销包时移除回调。

需要自己建立预设或共享已有数据时传入 `new(..., initialize_curve=False)`，显式指定场景可用 `scene=`。可用 `new_curve(node, scene)` 重新创建默认值。原生合成器菜单中的采样曲线使用二维贝塞尔物体，曲线位置使用带有效权重的 NURBS。原生底层 `tree.nodes.new` 不自动往场景添加对象。
