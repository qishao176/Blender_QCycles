# SPDX-FileCopyrightText: 2026 Blender Authors
#
# SPDX-License-Identifier: Apache-2.0

"""Translations for the optional photon caustics and GPU guiding controls.

Keep the English RNA identifiers and the user's language preferences unchanged.
A separate context prevents short method names from reusing unrelated mesh terms.
"""

import bpy

CONTEXT = "CyclesPhotonCaustics"

_GPU_GUIDING_ZH = {
    'Extend Event States to 128': '将事件计数扩展到 128 条',
    'Allow 128 matcher states per LPE phase. Graphs above 64 states use additional path memory. Individual event counts are unchanged': '每个 LPE 阶段允许 128 个匹配状态。超过 64 个状态时会额外占用路径内存。单个事件节点的次数上限不变',
    'Prewarm OptiX Render Kernels': '预热 OptiX 渲染内核',
    'Includes OptiX denoisers': '包含 OptiX 降噪器',
    'Compilation runs synchronously.': '编译期间界面会暂停响应',
    'Progress is shown in the system console.': '可在系统控制台查看进度',
    'Geometry Profile': '几何配置',
    'Render Method': '渲染方法',
    'GPU Surface Path Guiding': 'GPU 表面路径引导',
    'GPU Guiding Training Samples': 'GPU 引导训练采样',
    'Training Samples': '训练样本',
    'GPU Guiding Probability': 'GPU 引导概率',
    'QCycles: Learn a bounded directional distribution on NVIDIA GPUs for reflective surfaces; photon emission keeps its own guiding': '在 NVIDIA GPU 上为反射表面学习容量受限的方向分布；光子发射继续使用自身引导',
    'QCycles: Initial camera samples used to update the guide, then freeze it; included in the render sample budget': '使用前期相机采样更新引导，随后冻结；训练计入渲染采样预算',
    'QCycles: Fraction sampled from the learned guide; the remaining fraction uses the original BSDF': '从学习分布中抽样的比例，其余使用原有 BSDF 抽样',
}

_HDR_PHOTON_ZH = {
    "Far Origin Precision": "远坐标精度修复",
    "QCycles: Reduce triangle self-intersections and photon targeting errors far from the world origin":
        "减少远离世界原点时的三角形自相交和光子瞄准误差",
    "Independent Photon Denoising": "光子独立降噪",
    "DLSS reconstructs only the camera image. Independent photons are added afterwards. Animation history is disabled":
        "DLSS 仅重建相机图，随后叠回独立降噪的光子。此组合不复用动画历史。",
    "Photon Denoiser": "光子降噪器",
    "QCycles: Filter the completed photon image separately from the scene": "在完整光子图计算完成后独立降噪，与场景降噪分开处理",
    "QCycles: Denoise photons with NVIDIA OptiX. Fall back to OpenImageDenoise on CPU or the RGB filter if unavailable": "使用 NVIDIA OptiX 对光子图降噪。不可用时依次回退至 CPU OpenImageDenoise、RGB 滤波",
    "QCycles: Denoise the photon image with OpenImageDenoise on CPU": "使用 CPU 上的 OpenImageDenoise 对光子图降噪",
    "Photon Rendering and Denoising": "光子渲染与降噪",
    "Photon Render Order": "光子渲染方式",
    "Tiling or photon denoising requires a full photon image. Choose before or after scene sampling.":
        "分块或光子独立降噪需要完整光子图，可选择在场景采样前或采样后计算。",
    "Enable Separate Photon Sampling to choose the render order.":
        "启用“光子与场景分开采样”后可选择光子渲染方式。",
    "Choose when to compute photons relative to scene sampling. Simultaneous alternates the two and requires both tiling and photon denoising to be off.":
        "选择光子相对于场景的采样顺序。“同时”交替推进两者，需要关闭分块渲染和光子独立降噪。",
    "Tiling and photon denoising each require a full-frame cache. Deep output keeps combined sampling.":
        "分块渲染或光子独立降噪需要整帧缓存。Deep 输出仍使用联合采样。",
    "When enabled, filter photons once and add them after scene denoising. When disabled, denoise them with the scene if enabled. Noisy Image retains the original photons.":
        "开启后，完整光子图只单独降噪一次，场景降噪后再叠回。关闭时，若开启场景降噪，光子随总层一起降噪。噪点图像保留原始光子。",
    "OptiX filters photons on NVIDIA GPUs. OpenImageDenoise uses the CPU. RGB Color Noise reduces blotches. Preserve Hue filters intensity only.":
        "OptiX 使用 NVIDIA 显卡，OpenImageDenoise 使用 CPU。RGB 彩噪抑制可减少彩斑，保持色相只过滤强度。",
    "OptiX uses adaptive blending at levels 1 to 7. Level 5 protects color bands and 8 uses the full result. Higher RGB levels add filter steps.":
        "OptiX 1 至 7 档自适应混合。5 档保护色带，8 档使用完整结果。RGB 模式随强度增加滤波轮数。",
    "Apply the same filter gains to the photon contributions in Caustics, light groups and LPE. Leave this off for raw passes.":
        "对焦散、灯光组和 LPE 中的光子贡献应用相同增益。关闭可保留原始通道。",
    "Photon Denoising Strength": "光子降噪强度",
    "QCycles: OptiX blends more of the denoised image as strength increases. Level 5 protects color bands and 8 uses the full result. RGB uses more filter steps at higher levels":
        "OptiX 强度越高，降噪结果占比越大。5 档自适应保护色带，8 档使用完整结果。RGB 模式随强度增加滤波轮数",
    "RGB Color Noise": "RGB 彩噪抑制",
    "Preserve Hue": "保持色相",
    "QCycles: Reduce color noise in the finished photon image using local RGB contrast":
        "根据完整光子图的局部 RGB 对比度抑制彩色噪点",
    "QCycles: Smooth intensity without changing the color ratios of each pixel":
        "仅平滑强度，保持每个像素的颜色比例",
    "QCycles: Denoise photons separately and add them after scene denoising. When disabled, photons follow the scene denoising setting":
        "单独处理完整光子图，场景降噪后再叠回。关闭时，光子跟随场景降噪设置",
    "QCycles: Apply the same RGB gains to photon contributions in Caustics, Light Groups and LPE":
        "对焦散、灯光组和 LPE 中的光子贡献应用相同的 RGB 增益",
    "Denoise Photon Passes": "对通道启用降噪",
    "3D Gaussian Surface Density": "表面光子估计",
    "QCycles: Estimate caustics at the first diffuse or rough reflective receiver using local 3D Gaussians fitted to photon flux": "在首个漫反射或粗糙反射接收面，使用光子通量构建的局部三维高斯估计焦散",
    "Maximum Gaussian Support": "高斯最大支持范围",
    "QCycles: Upper bound on three standard deviations in world space before light size scaling": "应用每灯尺寸缩放前，世界空间中三倍标准差的上限",
    "Gaussian Target Neighbors": "高斯目标邻居数",
    "QCycles: Target local support for the covariance fit. Smaller values preserve finer detail": "协方差拟合的目标局部支持数。较小的值保留更多细节",
    "Gaussian Surface Diagnostics": "高斯表面诊断通道",
    "QCycles: Write surface flux, density, radiance, confidence, support and rejection diagnostics": "输出表面通量、密度、辐射度、置信度、支持数和拒绝诊断",
    "Photon Settings Advice": "光子设置建议",
    "GPU memory size unavailable": "无法读取设备显存容量",
    "Photon count may exhaust GPU memory": "每轮光子数过高，显存可能不足",
    "Suggested maximum per round: {:,}": "建议每轮不超过 {:,} 条",
    "{:d} B per slot, full map ≈ {:.1f} MiB": "每个存储槽 {:d} 字节，满图约 {:.1f} MiB",
    "Photon budget: {:.0f} MiB of {:.1f} GiB": "建议预算 {:.0f} MiB，显卡容量 {:.1f} GiB",
    "Reduce photons per round before rendering": "建议先降低每轮光子数再渲染",
    "At suggested memory limit": "已达显存建议上限",
    "The estimate uses 25% of the smallest enabled GPU's total memory and assumes all photons "
    "are stored. It includes hash tables and batch storage. Caustics or LPE passes reserve "
    "one extra receiver crossing per path in this estimate. Complex scenes or repeated "
    "crossings may need a lower count.":
        "按已启用显卡中最小显存的 25% 估算。假设每条发射路径都存下光子，计入哈希表和批次临时空间。"
        "启用焦散通道或 LPE 时，每条路径另估一次接收面穿越。复杂场景或多次穿越可能需要进一步降低光子数。",
    "Probe status": "状态",
    "Waiting for IPR data": "等待 IPR 数据",
    "Collecting observations": "正在收集数据",
    "Sampling": "采样中",
    "Probed rounds / device maps": "抽查轮数 / 各设备图数合计",
    "Coverage evidence": "覆盖判断依据",
    "Sampled surface overlap": "已抽查表面核重叠",
    "Deposit counts only": "仅有落点计数",
    "IPR sample budget": "IPR 采样预算来源",
    "Independent photon samples": "独立光子采样上限",
    "Shared viewport samples": "共用视口采样上限",
    "Camera samples per emission round": "发射间隔（相机样本）",
    "Emitted per device / round": "每台设备每轮发射数",
    "Surface deposits / round": "每台设备每轮表面落点",
    "Volume deposits / round": "每台设备每轮体积落点",
    "Stored / attempted (all devices)": "全部设备累计入图数 / 发射尝试数",
    "Emission rounds / budget": "已发射轮数 / 预算",
    "Isolated / tested": "孤立落点 / 抽查数",
    "Subpixel / in-frame isolated": "孤立足迹中亚像素数 / 视锥内数",
    "Helped by widening / isolated": "展宽后有邻居 / 孤立落点",
    "Deposit count variation": "落点数变异系数",
    "Suggested gather radius": "建议聚集半径",
    "Suggested photons / round": "建议每轮光子数",
    "How the photon count is estimated": "每轮光子数如何估算",
    "An isolated deposit has fewer than 1.75 effective overlapping kernels. "
    "It can still have neighbors. With the scene and radius held fixed, a local "
    "Poisson approximation estimates a trial count aiming for half the tested "
    "deposits to be isolated.":
        "有效重叠核数低于 1.75 的落点记为孤立，它周围仍可能有邻居。保持场景和半径不变时，"
        "面板用局部泊松近似估算每轮可试用的发射数，目标是让约一半受测落点被判为孤立。",
    "The trial uses a conservative lower estimate of the isolated fraction. "
    "It is limited to three times the current count and the device capacity. "
    "This estimates surface coverage. Evaluate image noise separately.":
        "试用值采用孤立比例的保守下界，单次最多增至当前数量的三倍，并受设备容量限制。"
        "此估算衡量表面覆盖情况，图像噪声请通过渲染对比判断。",
    "Rounds / samples (5% count RSE)": "估算轮数 / 样本数（计数相对标准误 5%）",
    "Deposit counts stable at current budget": "当前预算下落点计数已稳定",
    "Check light and caster": "检查灯光和投射物体",
    "Check beam coverage": "检查体积光束覆盖",
    "No volume hits yet": "尚无体积落点",
    "Sparse surface coverage": "表面落点稀疏",
    "Surface kernels overlap": "表面光子核已交叠",
    "Mixed surface coverage": "表面覆盖不均",
    "At capacity": "已达发射上限",
    'HDR Photon Source': 'HDR 光子发射源',
    'Photon Source Contrast': '光源检测阈值',
    'Photon Source Radius': '光源范围倍率',
    'Show Photon Source': '显示光子发射范围',
    'QCycles: Minimum peak brightness relative to the World average for HDR photon emission; lower values accept weaker bright regions': 'HDR 峰值亮度相对环境平均亮度的最低倍数；降低可接受较弱的明亮区域',
    'QCycles: Scale the detected photon source angular radius, up to 90 degrees; emission evaluates the original World shader with its sampling PDF': '缩放检测区域的角半径，最大 90 度；发射按原环境着色器和抽样概率计算能量',
    'QCycles: Draw the actual detected World photon cone as a red viewport overlay during rendered preview': '在渲染预览中用红圈叠加显示实际光子发射区域，不进入最终渲染',
}

_LABELS_ZH = {
    "Negative power subtracts photon caustics on paths without dispersion. "
    "Paths with dispersion contribute zero from this light.": "负功率灯会减去无色散光路的光子焦散。在经过色散的光路上，该灯的光子焦散贡献为零。",
    "Use Relative Motion Blur": "修正为相对运动模糊",
    "Correct Photon Motion Blur": "修正光子运动模糊",
    "Deep Photon Depth Layers": "Deep 光子深度分层",
    "QCycles: Depth resolution for volume photon lighting in Deep EXR; more layers preserve depth detail and use more memory": "Deep EXR 中体积光子光照的深度分辨率；更多层保留更多深度细节并增加内存占用",

    "Photon Strength": "光子强度",
    "Photon Size": "光子尺寸系数",
    "QCycles: Scale this light's caustics in Photon and Light Tracing. A value of 1 preserves the physical light power": "在光子和纯灯端投影中，仅缩放此灯的焦散贡献。设为 1 时保留物理功率",
    "QCycles: Scale this light's final surface and volume photon kernels after reconstruction, preserving their integrated energy": "在重建后缩放此灯光的表面及体积光子核，保持核的积分能量",

    **_HDR_PHOTON_ZH,
    **_GPU_GUIDING_ZH,
    'Compatibility Neighbor Selection': '兼容性邻域选择',
    'Neighbor Evaluations': '邻域求值数',
    'OptiX Photon SER': 'OptiX 光子着色执行重排',
    'QCycles: Sample ellipse reconstruction statistics from compatible neighbors with probability compensation. Adds variance; does not discard photon illumination or change LPE membership': '按兼容性抽样椭圆重建统计，并补偿选择概率。会增加统计方差，不丢弃光子光照，也不改变 LPE 归属',
    'QCycles: Weighted evaluations from up to 32 pilot candidates per photon; sparse neighborhoods are evaluated exactly': '每个光子从最多 32 个统计候选中加权抽样；稀疏邻域完整求值',
    'QCycles: Reorder photon material shading on supported OptiX devices. Performance depends on shader diversity and live state; CPU and CUDA are unaffected': '在支持的 OptiX 设备上重排光子材质着色。性能取决于材质差异与存活状态量；不影响 CPU 和 CUDA',

    'Reconstruction Method': '重建方法',
    'Local Scalar': '局部等比例',
    'Regional Coverage': '区域覆盖',
    'Regional Anisotropic': '区域各向异性',
    'Adaptive Ellipse Multiplier': '椭圆自适应乘数',
    'Statistical Radius Multiplier': '统计半径乘数',
    'Previous Interface Continuity': '上一界面连续性',
    'Reconstruction Neighbors': '重建邻域',
    'Same Light and Receiver': '同灯光与接收面',
    'Last Interface Normal': '上一界面法线',
    'Full Caster Path': '完整投射路径',
    'Caster Path and Normal': '投射路径与法线',
    'Interface Normal Angle': '界面法线夹角',
    "Force Zero Roughness for Photons": "强制光子粗糙度为零",
    "QCycles: Use zero roughness for caustic photon reflection, transmission and coat. Enable on the object for all its materials or on the material for every object using it. Disable both to use shader roughness": "焦散光子的反射、折射及清漆反射按零粗糙度计算。物体开关作用于此物体上的全部材质，材质开关作用于所有使用此材质的物体。任一开启即可生效，两处均关闭时使用着色器粗糙度",
    "QCycles: Ignore material Normal Map and Bump for photon casting, keeping smooth and custom mesh normals and true displacement. Enable on the object for all its materials or on the material for every object using it. Disable both to use shader normals": "投射光子时忽视材质法线贴图与凹凸，保留网格平滑法线、自定义法线和真实置换。物体开关作用于此物体上的全部材质，材质开关作用于所有使用此材质的物体。任一开启即可生效，两处均关闭时使用着色器法线",
    "Force Geometry Normals": "强制使用几何法线",
    "Ignore Material Normals for Photons": "光子忽视材质法线输出",
    "Reflective Caustics": "反射焦散",
    "Refractive Caustics": "折射焦散",
    "QCycles: Allow this material to reflect shadow caustics on objects with Cast Shadow Caustics enabled": "允许此材质在开启投射阴影焦散的物体上产生反射焦散",
    "QCycles: Allow this material to transmit shadow caustics on objects with Cast Shadow Caustics enabled": "允许此材质在开启投射阴影焦散的物体上产生折射焦散",
    "Adaptive Photon Reconstruction": "光子自适应重建",
    "Adaptive Photon Radius": "自适应光子半径",
    "Gradient Protection": "梯度保护",
    "Target Photon Neighbors": "目标邻域光子数",
    "Maximum Radius Multiplier": "最大半径乘数",
    "Gradient Protection Strength": "梯度保护强度",
    "One neighborhood pass per emission round": "每轮发射增加一次邻域分析",
    "Area Light Texture Importance Sampling": "面光纹理重要性采样",
    "Guide photon directions from visible caustics for Area, Sun and zero-radius Point/Spot lights. Area lights use their actual emission positions and textures": "根据可见焦散引导面光、日光和零半径点光／聚光的发射方向。面光使用真实发射位置和纹理",
    "QCycles: Learn where to emit on Area lights from actual textured emission and visible caustics; retains uniform exploration and supports zero Spread independently of directional guiding": "根据真实纹理发光及可见焦散学习面光上的发射位置，保留均匀探索。可独立于方向引导使用，并支持零扩散角",
    "Guides Area, Sun and zero-radius Point/Spot": "引导面光、日光和零半径点光／聚光",
    "Learns textured emission and visible contribution": "学习纹理发光与可见贡献",
    "Zero Spread uses position guiding only": "零扩散角仅使用位置引导",
    "3D Gaussian Emission Guiding": "3D 高斯发射引导",
    "Photon Guiding": "光子路径引导",
    "Gaussian Guiding": "高斯引导",
    "Guides Sun and zero-radius Point/Spot": "引导日光及零半径点光／聚光",
    "Finite lights keep native emission": "有面积的光源沿用原有发射方式",
    "Photon Sampling": "光子采样",
    "Photon Behavior": "光子行为",
    "Photon Presets": "光子预设",
    "Add Photon Preset": "添加光子预设",
    "High Precision": "高精度",
    "High Precision - Dynamic": "高精度-动态",
    "High Precision - Sharp": "高精度-锐利",
    "Force Reflective Caustics": "强制启用反射焦散",
    "Force Refractive Caustics": "强制启用折射焦散",
    "Force Material Caustics": "强制启用材质焦散",
    "Roughness Filter": "粗糙度过滤",
    "Fog": "雾气",
    "Fast": "快速",
    "Preview": "预览",
    "Gather Limit": "聚集求值上限",
    "Photon Noise Strength": "光子噪声强度",
    "Local Neural Bandwidth": "轻量神经网络展宽",
    "QCycles: Use a small pretrained network to refine surface photon width from local coverage, ellipse shape and dispersion": "使用小型预训练网络，根据局部覆盖、椭圆形状和色散微调表面光子的核宽度",
    "Cell Adaptive Neighborhood": "空间单元自适应邻域",
    "Cell statistics and adaptive queries per emission round": "每轮发射执行单元统计与自适应邻域查询",
    "Ellipse Photon Noise Factor": "椭圆光子噪声系数",
    "Rough Photon Spread": "粗糙光子展宽",
    "Caustics": "焦散",
    "Use Photon Cache": "使用光子缓存",
    "Photon Calculation": "光子计算顺序",
    "Simultaneous": "同时",
    "Use Tiling": "分块渲染",
    "Before Sampling": "场景采样前",
    "After Sampling": "场景采样后",
    "Deep output uses combined convergence": "Deep 输出沿用联合收敛与常规采样预算",
    'Separate Photon Sampling': '光子与场景分开采样',
    'Photon Sampling Budget': '光子采样预算',
    'Shared Maximum Samples': '共用最大采样数',
    'Independent Maximum Samples': '独立最大采样数',
    'Maximum Photon Samples': '光子最大采样数',

    "Shadow Caustics Method": "阴影焦散方法",
    "Manifold": "流形（MNEE）",
    "Light Tracing": "纯灯端投影",
    "Choose a Caustics Method": "如何选择焦散方法",
    "Light Tracing Sampling": "灯端投影采样",
    "Mirrors and Volumes": "镜中焦散与体积",
    "Emission Guiding": "发射引导",
    "Select a CUDA or OptiX GPU and use GPU Compute": "请在偏好设置中选择 CUDA 或 OptiX 显卡，并启用 GPU 计算",
    "Use matching GPU models with the same backend": "多卡请使用相同型号并统一选择 CUDA 或 OptiX",
    "Mirror Caustics": "镜中焦散",
    "Photon Fallback Radius": "光子回退半径",
    "Separate Caustic Sampling": "灯光投影与场景分开采样",
    "Viewport limit": "视口焦散上限",
    "Using camera sample limit": "当前使用相机采样上限",
    "Caustic Sampling Budget": "焦散采样预算",
    "Maximum Light Rounds": "最大灯端轮次",
    "Alternate with camera samples": "共用采样，与相机采样交替",
    "Full-frame caustics cached once for all tiles": "全图焦散只计算一次，所有分块共用缓存",
    "Enable reflection or refraction on the casting material. Photon Strength, mesh normals and zero roughness affect light-side caustics only.": "在投射材质上开启反射或折射焦散。光子增益、几何法线和强制零粗糙度只作用于灯端焦散。",
    "Link the light to the first scattering surface. Shadow linking applies between that surface and the light. Linked blockers with volumes are unsupported.": "将灯光关联到第一个散射面。阴影关联作用于灯到该表面的路径。暂不支持焦散灯的阴影关联与体积同时使用。",
    "Use opaque blockers with casting disabled. A marked caster remains a scattering surface. Colored shadows on caustic lights are unsupported.": "请用未勾选焦散投射的不透明物体作挡板。已勾选投射的物体仍会参与散射。焦散灯暂不支持彩色阴影。",
    "For separate reflection and transmission LPEs, match the glass as a caustic caster. Keep camera mirrors and glass as ordinary path events.": "要用 LPE 分离反射和折射焦散，将投射玻璃按焦散投射物匹配。相机前的镜面和玻璃按普通路径事件匹配。",
    "QCycles: World-space radius for indirect caustics. Subpixel queries use the projected pixel footprint": "间接焦散的世界空间查询半径。小于一个像素时，按像素在接收面上的投影查询。",
    "Photon Fallback Radius defaults to 0.0001 and affects only indirect queries. Subpixel queries follow the pixel footprint. Direct projection and Photon Radius are unchanged.": "光子回退半径默认为 0.0001，只控制镜面或折射后的间接查询。小于一个像素时按像素投影查询，不改变直视投影和光子模式的半径。",
    "Render Calculation Order": "渲染计算顺序",
    "Final Light Paths per Round": "终渲每轮灯端路径数",
    "Viewport Light Paths": "视口每轮灯端路径数",
    "Viewport Sample Interval": "视口发射间隔（相机采样数）",
    "Viewport samples below first projection interval": "视口采样数不足一轮，无法显示焦散",
    "Viewport and final render · CUDA or OptiX · Perspective": "视口与终渲 · CUDA 或 OptiX · 透视相机",
    "Point, Spot, Area, Sun or HDR · Mark light and caster": "点光、聚光、面光、太阳或 HDR · 勾选光源与投射体",
    "Automatic reception on supported surfaces": "所有支持的表面自动接收焦散",
    "3D Gaussian · Point / Spot (radius 0)": "3D 高斯引导 · 零半径点光 / 聚光",
    "Use an ideal mirror or glass caster. Leave the receiving surface unmarked.": "在理想镜面或玻璃上开启投射阴影焦散。接收面无需勾选。",
    "A static point or spot learns one 3D Gaussian from previous light paths. At least half of the samples keep the original distribution.": "静止的零半径点光或聚光可从前几轮命中位置拟合单个 3D 高斯，至少保留一半基础采样概率。",
    "In Performance > Memory, choose Before Sampling to preview full-frame caustics. Each tile then shows camera samples and caustics together as it renders.": "在“性能 → 内存”选择“采样前”，先预览全图焦散。随后每个分块会随相机采样更新，实时显示合入焦散的画面。",
    "For depth of field, set the focus distance and F-Stop on a perspective camera. Direct projection and mirror queries both sample the aperture.": "在透视相机上开启景深，设置对焦距离和光圈值。直视投影和镜中焦散查询都会采样光圈。",
    "Fog beams need homogeneous fog and a zero-radius point or spot. Photon Fallback Radius does not widen projected fog beams.": "雾中焦散光束需要均匀雾和零半径点光或聚光。调大“光子回退半径”不会加宽雾中投影的光束。",
    "Without tiling, Light Tracing defaults to Simultaneous. Before Sampling finishes the specified light rounds before camera rendering. The viewport interval has no effect on final renders.": "不分块时，纯灯端投影默认与相机同时采样。选择“采样前”会先完成指定灯端轮次，再渲染场景。视口发射间隔不影响终渲。",
    "QCycles: Follow ideal camera reflections to the receiver. Zero-radius point and spot lights also support refraction and multiple ideal bounces": "沿相机侧的理想镜面反射追踪到接收面。零半径点灯和聚光灯还支持折射和多次理想镜面反弹。",
    "Matching GPUs split the light rounds. Each GPU learns its own guide. The light path budget is shared.": "同型号显卡使用同一后端，按轮次均分工作，各自学习引导。灯端总预算不随卡数增加。",
    "Longer viewport intervals reduce projection updates and can increase noise. Use the Caustics LPE output.": "视口间隔越长，投影更新越少，噪点可能增加。用 LPE 的焦散输出分离贡献。",
    "Simple Deep Color distributes projected light over camera coverage. Physical Deep and Deep LPE are unavailable for Light Tracing.": "简单深度颜色按相机样本覆盖率分配投影亮度。纯灯端投影暂不支持物理 Deep 和 Deep LPE。",
    "Fog beams require a zero-radius point or spot": "雾中焦散光束需零半径点光或聚光",
    "Photon": "光子",
    "Photons per Round": "每轮光子数",
    "Photon Radius": "聚集半径",
    "Photon Footprint": "光子覆盖方式",
    "Fixed Radius": "固定半径",
    "Spectral Differentials": "光谱微分",
    "Differential Ellipse": "微分椭圆（自适应尺寸）",
    "Minimum Photon Radius": "最小光子半径",
    "Photon Scatter": "光子散布",
    "Ellipse Scatter Factor": "椭圆散布系数",
    "Photon reception is automatic": "光子焦散自动接收",
    "Emission Interval": "发射间隔",
    "Use CPU, CUDA or OptiX for photon caustics": "光子焦散支持 CPU、CUDA 或 OptiX",
    "CPU + OptiX test: each device uses the sample budget": "CPU＋OptiX 测试模式：每台设备使用完整采样预算",
    "Each GPU uses the sample budget; results are averaged": "每张显卡使用完整采样预算，结果按样本数平均",
    "Use matching CUDA or OptiX GPUs without CPU": "光子多卡请使用同型号显卡，统一选择 CUDA 或 OptiX，不混用 CPU",
    "Multi-GPU photon rendering in Deep EXR is not supported": "光子多卡渲染暂不支持 Deep EXR",
    "Rolling shutter is not supported": "暂不支持卷帘快门",
    "Sun photon caustics require bounded mesh or VDB volumes": "日光光子焦散需要有边界的网格或 VDB 体积，请勿使用世界体积",
    "OSL is not supported": "暂不支持 OSL",
    "Custom ray visibility is not supported": "暂不支持自定义光线可见性",
    "Shadow catchers are not supported": "暂不支持阴影捕捉器",
    "Light and shadow linking are not supported": "暂不支持光照关联和阴影关联",
    "Shadow linking on caustic lights is not supported": "暂不支持焦散光源本身的阴影关联",
    "CUDA photon caustics may be slow; prefer OptiX": "CUDA 光子焦散性能可能较低，建议优先使用 OptiX",
    "Volumes are not supported": "暂不支持体积物体",
    "Use mesh casters": "请使用网格物体投射焦散",
    "Only Point, Spot, Sun and Area lights are supported": "目前仅支持点光、聚光、日光和面光",
    "Enable Cast Shadow on caustic lights": "请启用焦散光源的投射阴影",
    "Colored caustic shadows are not supported": "暂不支持彩色焦散阴影",
    "Volume shaders are not supported": "暂不支持体积着色器",
    "Enable Shadow Caustics light, caster and receiver": "请启用光源、投射物体和接收物体的阴影焦散",
    "No caustic light or caster: continuing ordinary path tracing":
        "缺少焦散光源或投射物体：继续普通路径追踪",
}

# RNA property and enum tooltips use Blender's default translation context.
_TOOLTIPS_ZH = {
    "QCycles: Smooth color bands from dispersive glass by extending each photon ellipse along the wavelength differential": "沿波长变化导致的落点偏移方向展宽光子椭圆，平滑色散玻璃产生的彩带",
    "With Differential Ellipse, spectral differentials follow how the landing point moves with wavelength. Enable this to reduce colored noise in a smooth glass spectrum.": "微分椭圆模式下，光谱微分追踪落点随波长的偏移。开启后可减少光滑玻璃色带中的杂色。",
    "QCycles: Use shutter-time light transforms, rigid mount pivots and corrected shutter curve endpoints for regular paths":
        "普通光路在快门时刻计算移动灯光，使用刚性父级的共同支点，并修正快门曲线的端点采样",
    "QCycles: Use moving lights, rigid mount pivots and corrected shutter curve endpoints for photon emission and camera gathering":
        "光子发射与相机侧光子查询均使用移动灯光和刚性父级的共同支点，并修正快门曲线的端点采样",
    "QCycles: Share cell occupancy to adapt the statistical search radius; preserves photon power and path identity. Requires statistical radius multiplier above 1": "共享空间单元占据统计，自适应调整统计查询半径；保留光子功率与路径归属。统计半径乘数大于 1 时生效",
    'QCycles: Pilot-neighborhood filter preserving photon power and LPE path membership': '重建邻域筛选；保留光子功率与 LPE 路径归属',
    'QCycles: Use the original local coverage and gradient estimate': '使用原有局部覆盖程度和梯度估计',
    'QCycles: Also compare the shading normal of the last sampled caster interface': '额外比较最后一次采样的投射界面着色法线',
    'QCycles: Also require the same ordered object, material and scattering events': '额外要求投射路径的物体、材质与散射事件按顺序一致',
    'QCycles: Require both matching caster paths and compatible last-interface normals': '同时要求投射路径一致且上一界面法线相容',
    'Maximum angle between last-interface shading normals used in reconstruction statistics': '重建统计中上一界面着色法线之间允许的最大夹角',
    "QCycles: Expand sparse photon kernels using a local coverage estimate. Independent of emission guiding; adds one neighborhood pass per emission round": "根据局部覆盖程度扩大稀疏光子的覆盖范围，与发射引导独立；每轮发射增加一次邻域分析",
    "QCycles: Limit adaptive expansion near reliable photon-flux and color gradients; ignores a statistical noise floor": "在可靠的光通量或颜色梯度附近限制展宽，过滤采样噪声造成的虚假梯度",
    "QCycles: Desired local photon coverage; larger values favor smoother reconstruction": "期望的局部光子覆盖数量，增大有利于平滑稀疏区域",
    "Maximum expansion of the existing circular or elliptical footprint. 1 disables adaptive reconstruction; capped at 4 to bound neighborhood work": "已有圆形或椭圆覆盖范围的最大放大倍率；1 关闭自适应重建，上限 4 用于限制邻域查询开销",
    "QCycles: How strongly reliable gradients limit radius expansion. 0 is coverage-only reconstruction; does not change photon power": "可靠梯度对半径扩大的限制强度；0 仅按覆盖程度重建，不修改光子功率",
    "Learn photon emission from visible caustics. Currently guides Sun and zero-radius Point/Spot lights; finite lights keep their native proposal": "根据当前相机可见的焦散学习光子发射分布，包含经镜面路径看到的贡献。当前引导日光和零半径点光／聚光，有面积的光源沿用原有发射方式",
    "Render large images in tiles to reduce render buffer memory": "将大图分块渲染以减少渲染缓冲占用",
    "QCycles: Calculate caustics before native lighting": "先计算焦散，再计算常规光照",
    "QCycles: Calculate caustics after native lighting": "先计算常规光照，再计算焦散",
    "QCycles: Alternate native lighting and caustic samples": "交替推进场景和焦散采样。分块渲染时不可用",
    "Calculate the photon image first, then add native render tiles": "先计算并显示整图光子贡献，再叠加常规渲染图块",
    "Calculate native render tiles first, then add the photon image": "先计算常规渲染图块，再计算并逐步显示光子贡献",
    'Sample native lighting and photon caustics independently, then combine their normalized estimates': '分别采样常规光照和光子焦散，再合并各自归一化后的结果',
    'QCycles: Use the native maximum sample count for both estimators': '常规光照和光子分别使用常规最大采样数作为上限；停止状态相互独立',
    'Set the photon sample limit separately from native lighting': '单独设置光子上限，不跟随常规光照采样数',
    'Maximum camera samples used to estimate photon caustics; emission interval controls map reuse': '估计光子焦散的最大相机采样数；发射间隔决定每张光子图的复用次数',

    "QCycles: Reconstruct photons with a fixed circular kernel": "使用固定圆形核重建光子密度",
    "QCycles: Propagate ray differentials through specular surfaces to adapt photon size and shape":
        "沿镜面反射和折射传播光线微分，自适应计算每颗光子的椭圆大小与形状",
    "QCycles: Base ellipse semi-axis lower bound; 0 uses five percent of Photon Radius, before adaptive reconstruction":
        "椭圆基础半轴下限；0 表示聚集半径的 5%，自适应重建可在此基础上扩大足迹",

    "Random tangent displacement of the photon lookup per camera sample, "
    "as a fraction of Photon Radius. Breaks up fixed photon spots at the cost of "
    "additional noise and smoothing; 0 disables scattering":
        "每次相机采样沿接收面随机偏移光子查询位置，偏移范围为聚集半径的指定比例。"
        "打散固定光子斑点，但会增加噪声和平滑；设为 0 关闭散布",
    "QCycles: Method for lights and objects with Shadow Caustics enabled":
        "为启用了阴影焦散的光源和物体选择计算方法",
    "Use manifold next-event estimation for shadow caustics":
        "使用流形下一事件估计（MNEE）计算阴影焦散",
    "QCycles: Photon reconstruction helps fill broad, reflected and volumetric caustics. "
    "Small radii can leave gaps and large radii soften edges. Supports CPU, CUDA and OptiX":
        "光子适合大面积、镜中和雾中焦散，可用重建改善连续性。半径过小易留空洞，过大会模糊边缘。支持 CPU、CUDA 和 OptiX。",
    "QCycles: Light Tracing preserves fine lines and sharp edges in directly visible caustics. "
    "Mirror views and fog can be sparse. Requires CUDA or OptiX and a perspective camera":
        "纯灯端投影能保留直视焦散的细线和锐边。镜中和雾中焦散可能呈零散亮点。需使用 CUDA 或 OptiX，并选择透视相机。",
    "QCycles: Total light paths per projection round in the final render, shared across devices":
        "终渲每轮发射的灯端路径总数，多张显卡共用这一预算",
    "QCycles: Light paths per projection round in the rendered viewport": "渲染视口中每轮投影发射的灯端路径数",
    "QCycles: Viewport only. At 1 every camera sample gets a light round. Final renders use the chosen light budget":
        "仅用于视口。设为 1 时每次相机采样均投影一轮。终渲按指定的灯端预算计算。",
    "Volume Spread": "体积扩散",
    "Volume Spread changes the volume radius without widening surface caustics. Start at 5 and check beam edges. Use 1 for the original width.":
        "体积扩散只调整体积半径，表面焦散保持原宽。建议先用 5 检查光束边缘，设为 1 恢复原始宽度。",
    "QCycles: Spread volume caustics only. Photon scales the volume radius. Light Tracing uses a pixel footprint. "
    "5 is the default. 1 restores the original width. Nonpositive values use 1":
        "只调整体积焦散。光子模式下按倍率缩放体积半径，纯灯端投影按像素展宽。默认 5，设为 1 恢复原始宽度，非正值按 1 计算。",
    "QCycles: Sample ordinary lighting and caustics separately, then combine their normalized estimates":
        "单独采样常规光照和焦散，分别归一化后合成",
    "QCycles: Set the caustic sample limit separately from ordinary lighting": "单独设置焦散采样上限，不跟随常规光照采样数",
    "QCycles: Maximum camera samples for Photon or maximum light rounds for Light Tracing":
        "光子模式下限制焦散相机采样数，纯灯端投影模式下限制灯端轮次",
    "Mark a receiver for Manifold caustics. Photon and Light Tracing receive automatically":
        "为流形焦散（MNEE）标记接收物。光子和纯灯端投影会自动接收焦散",
    "QCycles: Number of light paths attempted in each emission round. "
    "More photons reduce noise at the cost of tracing and gathering time":
        "每轮尝试发射的光路数量。增加光子数可降低噪声，但会增加追踪和聚集耗时",
    "QCycles: Base world-space radius for photon density estimation before adaptive reconstruction. "
    "Smaller radii preserve detail but require more photons":
        "自适应重建之前的世界空间基础聚集半径。减小半径可保留细节，但需要更多光子",
    "QCycles: Camera samples between photon emission rounds. "
    "1 emits a new photon map for every sample; larger values reuse each map longer "
    "to reduce emission overhead, but average fewer independent photon maps":
        "两轮光子发射之间的相机采样数。设为 1 时每次采样都发射新光子图；"
        "较大值会更久地复用每张光子图，降低发射开销，但参与平均的独立光子图更少",
}

_ZH = {(CONTEXT, text): translation for text, translation in _LABELS_ZH.items()}
_ZH.update({
    ("*", "Glossy Terminator Smoothing (Disney)"): "高光明暗交界柔化（Disney）",
    ("*", "QCycles: Smooth bumped glossy reflections at the light terminator while preserving the flake normals"):
        "在光照明暗交界处平滑衰减受凹凸影响的高光反射，保留颗粒法线方向",
})
# RNA tooltips and UI callers without an explicit context use the default lookup.
# Keep the guiding labels and descriptions available through both entry points.
_ZH.update({('*', text): translation for text, translation in _GPU_GUIDING_ZH.items()})
for _label in ("Use Relative Motion Blur", "Correct Photon Motion Blur"):
    _ZH[('*', _label)] = _LABELS_ZH[_label]
_ZH.update({('*', text): translation for text, translation in _HDR_PHOTON_ZH.items()})
_DESCRIPTIONS_ZH = {
    'QCycles: Method for lights and objects with Shadow Caustics enabled': '用于已启用阴影焦散的灯光和物体的计算方法',
    'QCycles: Expand sparse photon kernels using a local coverage estimate. Independent of emission guiding; adds one neighborhood pass per emission round': '根据局部覆盖估计展宽稀疏光子核。与发射引导独立，每轮发射后进行邻域重建',
    'QCycles: Limit adaptive expansion near reliable photon-flux and color gradients; ignores a statistical noise floor': '根据可靠的光子通量与颜色梯度限制自适应展宽，排除统计底噪的影响',
    'QCycles: Desired local photon coverage; larger values favor smoother reconstruction': '期望的局部光子覆盖数量；较大值倾向于更平滑的重建',
    'QCycles: Share cell occupancy to adapt the statistical search radius; preserves photon power and path identity. Requires statistical radius multiplier above 1': '共享空间单元占据统计，自适应调整统计查询半径，保留光子功率与路径身份。统计半径乘数必须大于 1',
    'QCycles: Pilot-neighborhood filter preserving photon power and LPE path membership': '筛选用于重建统计的邻居，保留光子功率与 LPE 路径归属',
    'QCycles: How strongly reliable gradients limit radius expansion. 0 is coverage-only reconstruction; does not change photon power': '可靠梯度对半径展宽的限制强度。0 表示仅根据覆盖程度重建；不改变光子功率',
    'Sample native lighting and photon caustics independently, then combine their normalized estimates': '分别采样常规光照与光子焦散，再合并各自归一化后的结果',
    'Maximum camera samples used to estimate photon caustics; emission interval controls map reuse': '用于估计光子焦散的最大相机采样数；发射间隔控制光子图的复用',
    'QCycles: Number of light paths attempted in each emission round. More photons reduce noise at the cost of tracing and gathering time': '每轮发射尝试的光路径数。增加光子可降低噪声，同时增加追踪与聚集耗时',
    'QCycles: Maximum photon evaluations per surface shading point across all lights. 0 evaluates all candidates; a finite limit adds sampling variance while preserving mean energy': '每个表面着色点对所有灯光的光子求值总上限。0 表示计算全部候选；有限上限会增加采样方差，但保留平均能量',
    'QCycles: Base ellipse semi-axis lower bound; 0 uses five percent of Photon Radius, before adaptive reconstruction': '自适应重建前的基础椭圆半轴下限；0 表示使用光子半径的 5%',
    'QCycles: Base world-space radius for photon density estimation before adaptive reconstruction. Smaller radii preserve detail but require more photons': '自适应重建前用于光子密度估计的世界空间基础半径。较小半径保留更多细节，但需要更多光子',
    'QCycles: Smoothly spread photon spots by jittering the lookup in the surface tangent plane. Measured in photon radii; 0 disables spreading. Use Photon Noise Strength for grains': '在表面切平面内抖动查询位置，平滑扩散光点。以光子半径为单位；0 关闭散布。颗粒由光子噪声强度控制',
    'QCycles: Independently spread differential photon footprints, including circular fallbacks. Measured in footprint radii; 0 disables spreading. Does not multiply Photon Scatter': '独立控制微分光子足迹的平滑散布，包含圆形回退；以足迹半径为单位，0 关闭散布。此值不与普通光子散布相乘',
    'QCycles: Blue-noise grains in fixed-radius surface photons and volume photons. 0 keeps smooth kernels; 1 samples full-height grains. Preserves mean energy and converges with samples; does not enlarge photons': '固定半径表面光子与体积光子的蓝噪声颗粒强度。0 保持平滑光子核，1 使用完整幅度的颗粒采样。保留平均能量并随采样收敛；不放大光子',
    'QCycles: Independent blue-noise grain strength in differential footprint mode, including circular fallbacks. Not a multiplier of Photon Noise Strength': '微分足迹模式的独立蓝噪声颗粒强度，也作用于退回圆形足迹的情况。该值不是光子噪声强度的乘数',
    'QCycles: Broaden local footprints around sampled BSDF directions. Preserves native blue-noise query scatter; bounded to four times Photon Radius before adaptive reconstruction. 0 disables widening, not rough BSDF transport': '围绕采样的 BSDF 方向展宽局部足迹，保留蓝噪声查询散布。自适应重建前限制在光子半径的四倍以内。0 关闭展宽，但仍计算粗糙材质的光传输',
    'QCycles: Camera samples between photon emission rounds. 1 emits a new photon map for every sample; larger values reuse each map longer to reduce emission overhead, but average fewer independent photon maps': '两轮光子发射之间的相机采样数。1 表示每次采样都发射新光子图；较大值延长每张图的复用以降低发射开销，但参与平均的独立光子图更少',
    'QCycles: Separate Photon, Light Tracing or Manifold caustics with material color. Combined retains the full image': '单独输出包含材质颜色的光子、纯灯端投影或流形焦散。合成通道仍保留完整画面',
}
for _text, _translation in _DESCRIPTIONS_ZH.items():
    _ZH[(CONTEXT, _text)] = _translation
    _ZH[('*', _text)] = _translation

_REGIONAL_ZH = {
    'QCycles: Choose each photon multiplier from original footprint overlap; keep its ellipse orientation and aspect ratio, using a bounded Gaussian overlap approximation for statistics': '根据原始足迹的重叠为每个光子选择乘数，保留椭圆方向与长宽比；统计阶段使用有界高斯重叠近似',
    'QCycles: Local Scalar and Adaptive Ellipse Multiplier: maximum expansion of each original ellipse. Regional modes: support relative to Gather Radius. 1 disables reconstruction': '局部等比例及椭圆自适应乘数：限制每个原始椭圆的放大倍数。区域模式：限制相对聚集半径的范围。1 关闭重建',
    'QCycles: Normal comparison tolerance; interface continuity compares normals predicted from local derivatives': '法线比较容差；开启上一界面连续性时，比较局部导数预测的法线，而不是直接限制曲面的法线变化',
    'QCycles: Bandwidth estimates preserving individual photon power and path membership': '核宽度估计；各模式均保留单个光子的功率与路径归属',
    'QCycles: Scale the original footprint uniformly using its local neighborhood': '根据局部邻域等比例缩放原始光子足迹',
    'QCycles: Use a separate statistical radius and effective weighted coverage to broaden sparse kernels': '使用独立统计半径与有效加权覆盖，展宽稀疏光子核',
    'QCycles: Also protect directional gradients and differential structure with independent axis expansion': '进一步利用方向梯度与微分结构保护边缘，分别控制不同方向的展宽',
    'QCycles: Statistical radius relative to Gather Radius. Local Scalar: 1 keeps footprint-local statistics; larger values extend coverage statistics while keeping gradient protection local. Larger neighborhoods cost more': '统计范围相对聚集半径计算。局部等比例：1 保留足迹局部统计，大于 1 扩大覆盖统计，梯度保护仍使用局部邻域；扩大范围会增加开销',
    'QCycles: Weight regional neighbors by last-interface position, normal derivatives and scattering identity. Uses 48 bytes per reserved record and GPU scratch lane': '根据上一界面的位置、法线导数与散射身份加权邻域。每个预留记录槽和 GPU 批次暂存槽各占 48 字节',
    'Legacy: maximum axis expansion. Regional modes: maximum support relative to Gather Radius (rough kernels retain their larger bound). 1 disables reconstruction': '原有模式限制半轴放大倍数；区域模式限制相对聚集半径的最大覆盖范围（粗糙光子保留较大的原有边界）。1 关闭重建',
}
for _text, _translation in _REGIONAL_ZH.items():
    _ZH[(CONTEXT, _text)] = _translation
    _ZH[('*', _text)] = _translation
for _text in ('Reconstruction Method', 'Local Scalar', 'Regional Coverage', 'Adaptive Ellipse Multiplier',
              'Regional Anisotropic', 'Statistical Radius Multiplier', 'Previous Interface Continuity',
              'Compatibility Neighbor Selection', 'Neighbor Evaluations', 'OptiX Photon SER',
              'Local Neural Bandwidth',
              'QCycles: Use a small pretrained network to refine surface photon width from local coverage, ellipse shape and dispersion',
              'Cell Adaptive Neighborhood',
              'QCycles: Sample ellipse reconstruction statistics from compatible neighbors with probability compensation. Adds variance; does not discard photon illumination or change LPE membership',
              'QCycles: Weighted evaluations from up to 32 pilot candidates per photon; sparse neighborhoods are evaluated exactly',
              'QCycles: Reorder photon material shading on supported OptiX devices. Performance depends on shader diversity and live state; CPU and CUDA are unaffected'):
    _ZH[('*', _text)] = _LABELS_ZH[_text]
# RNA labels and explicit UI labels can use either translation lookup context.
for _label in ('Reconstruction Neighbors', 'Same Light and Receiver', 'Last Interface Normal', 'Full Caster Path', 'Caster Path and Normal', 'Interface Normal Angle',
               "3D Gaussian Emission Guiding", "Area Light Texture Importance Sampling",
               "Photon Presets", "Add Photon Preset", "High Precision", "Preview",
               "High Precision - Dynamic", "High Precision - Sharp",
               "Force Reflective Caustics", "Force Refractive Caustics", "Force Material Caustics", "Roughness Filter",
               "Force Zero Roughness for Photons",
               "QCycles: Use zero roughness for caustic photon reflection, transmission and coat. Enable on the object for all its materials or on the material for every object using it. Disable both to use shader roughness",
               "QCycles: Ignore material Normal Map and Bump for photon casting, keeping smooth and custom mesh normals and true displacement. Enable on the object for all its materials or on the material for every object using it. Disable both to use shader normals",
               "Force Geometry Normals", "Ignore Material Normals for Photons",
               "Photon Behavior", "Gather Limit", "Reflective Caustics", "Refractive Caustics",
               "QCycles: Allow this material to reflect shadow caustics on objects with Cast Shadow Caustics enabled",
               "QCycles: Allow this material to transmit shadow caustics on objects with Cast Shadow Caustics enabled",
               "Guide photon directions from visible caustics for Area, Sun and zero-radius Point/Spot lights. Area lights use their actual emission positions and textures",
               "QCycles: Learn where to emit on Area lights from actual textured emission and visible caustics; retains uniform exploration and supports zero Spread independently of directional guiding"):
    _ZH[("*", _label)] = _LABELS_ZH[_label]
_ZH.update({
    ("*", "QCycles: Allow this light instance to emit caustic photons independently of other ray visibility"): "允许此灯光实例发射焦散光子，独立于其他射线可见性",
    ("*", "QCycles: Allow the detected World sun region to emit caustic photons independently of other ray visibility"): "允许检测到的世界环境太阳区域发射焦散光子，独立于其他射线可见性",
    ("*", "Generate shadow caustics when the object and material allow them. Every instancer in the instance hierarchy must also enable Cast Shadow Caustics. Only MNEE requires marked receiving objects"): "物体与材质均允许时生成阴影焦散。实例层级中的每个实例对象也必须开启投射阴影焦散。只有 MNEE 需要标记接收物体。",
    ("*", "Generate caustics using the selected Shadow Caustics Method. Mark lights and casting objects. Only MNEE requires marked receiving objects"): "勾选光源和投射体后，使用所选方式生成焦散。只有 MNEE 需要标记接收物体。",
    ("*", "QCycles: Guide emission in Light Tracing for stationary zero-radius Point and Spot lights. Photon mode also supports Area and Sun lights"): "纯灯端投影可对静止的零半径点光与聚光进行发射引导。光子模式还支持引导面光和太阳。",
    ("*", "Photon:"): "光子：",
    ("*", "LT:"): "灯光投影：",
    ("*", "QCycles: Maximum photon evaluations per surface shading point across all lights. 0 evaluates all candidates; a finite limit adds sampling variance while preserving mean energy"): "每个表面着色点跨全部灯光的光子求值数量上限。0 表示评估所有候选；有限上限会增加采样方差，但保持平均能量",
    ("*", "Force Geometry Normals"): "强制使用几何法线",
    ("*", "Ignore material Normal Map and Bump for photon casting, keeping mesh smooth and custom normals. True geometry displacement still applies"): "光子投射忽略材质的法线贴图和凹凸，保留网格平滑与自定义法线；真实几何置换仍然生效",
    ("*", "Caustics"): "焦散",
    ("*", "Render Only"): "仅渲染",
    ("NodeTree", "Render Only"): "仅渲染",
    ("*", "Output Mode"): "输出模式",
    ("*", "Shader Cache Directory"): "着色器缓存目录",
    ("*", "QCycles: Directory for Cycles kernels, CUDA and OptiX disk caches; empty uses a separate per-user QCycles cache. Restart Blender after changing. Explicit cache environment variables take precedence"): "Cycles、CUDA 和 OptiX 的磁盘缓存位置；留空使用当前用户独立的 QCycles 缓存目录。修改后重启 Blender；显式设置的缓存环境变量优先",
    ("*", "Photon"): "光子",
    ("*", "QCycles: Independently spread differential photon footprints, including circular fallbacks. Measured in footprint radii; 0 disables spreading. Does not multiply Photon Scatter"): "独立控制微分光子足迹的平滑散布，包含圆形回退；以足迹半径为单位，0 关闭散布。此值不与普通光子散布相乘",
    ("*", "QCycles: Smoothly spread photon spots by jittering the lookup in the surface tangent plane. Measured in photon radii; 0 disables spreading. Use Photon Noise Strength for grains"): "平滑扩散光点：在表面切平面内扰动光子查询位置；以光子半径为单位，0 关闭扩散。颗粒感由光子噪声强度控制",
    ("*", "Rough Photon Spread"): "粗糙光子展宽",
    ("*", "Photon Noise Strength"): "光子噪声强度",
    ("*", "Ellipse Photon Noise Factor"): "椭圆光子噪声系数",
    ("*", "QCycles: Blue-noise grains in fixed-radius surface photons and volume photons. 0 keeps smooth kernels; 1 samples full-height grains. Preserves mean energy and converges with samples; does not enlarge photons"): "控制圆形表面光子和体积光子内部的蓝噪声颗粒。0 保留平滑光斑，1 采样完整峰值的颗粒；保持平均能量，随采样收敛，不改变光子大小",
    ("*", "QCycles: Independent blue-noise grain strength in differential footprint mode, including circular fallbacks. Not a multiplier of Photon Noise Strength"): "独立控制微分覆盖模式下表面光子的蓝噪声颗粒，包含圆形回退；此值不与光子噪声强度相乘",
    ("*", "QCycles: Broaden local footprints around sampled BSDF directions. Preserves native blue-noise query scatter; bounded to four times Photon Radius before adaptive reconstruction. 0 disables widening, not rough BSDF transport"): "对采样方向附近的光子足迹作局部展宽，保留常规蓝噪声查询散布；自适应重建之前的最大半轴不超过光子半径的四倍；0 仅关闭展宽，仍计算粗糙反射和折射",
    ("*", "LPE Channels"): "LPE 通道",
    ("*", "LPE Channels — Cached"): "LPE 通道 · 已缓存",
    ("*", "LPE Channels — Uncached"): "LPE 通道 · 未缓存",
    ("*", "Show resident LPE data without restarting sampling; returning to the sampled channel keeps its result"): "显示常驻 LPE 数据而不重启采样；返回原采样通道时保留其结果",
    ("*", "QCycles: Render this Render Only output on demand; switching to it restarts sampling"): "按需渲染此“仅渲染”输出；切换到它会重新采样",
    ("*", "LPE Viewer"): "LPE 预览器",
    ("*", "Light data '%s' is shared by '%s' and '%s'. Make it single-user before applying."):
        "灯光数据“%s”由“%s”和“%s”共用。请先将数据设为单用户，再应用。",
    ("*", "LPE Preview Overlay"): "LPE 预览覆盖",
    ("*", "Photon contribution queries can be slower on GPU than CPU."): "有光子时，使用 GPU 查询贡献可能比 CPU 慢。",
    ("*", "Show cached LPE output without restarting viewport sampling"): "读取已缓存的 LPE 输出，不重新开始视口采样",
    ("*", "QCycles: Show the caustics render pass; switching this native pass restarts sampling"): "显示焦散通道；切换这个常规通道会重新渲染",
    ("*", "QCycles: Produce this output only in the final render"): "仅在最终渲染中输出此通道，不为它单独保留视口缓存",
    ("*", "QCycles: Preview this output and refresh it in IPR"): "保留此输出的视口缓存，并在交互渲染中更新",
    ("*", "Legacy caustics selection"): "旧版焦散筛选（兼容读取）",
    ("*", "Caustic paths through the selected Cast Shadow Caustics objects; chain casters in Photon mode, connect a receiver, or output directly for all receivers"): "选择经过投射阴影焦散物体的光路；光子模式可按顺序串接投射物体，也可连接接收物体或直接输出全部接收位置",
    ("*", "Photon or MNEE caustics including material color, separated from ordinary light components; Combined remains complete"): "单独输出包含材质颜色的光子或 MNEE 焦散，不再计入普通光照分量；Combined 保留完整画面",
})
_ZH.update({("*", text): translation for text, translation in _TOOLTIPS_ZH.items()})
_ZH[("*", "QCycles: Render the photon estimator once for the full image in a compact buffer, then combine with native render tiles")] = "使用专用紧凑缓冲计算整张图的光子贡献，再与常规分块结果合成，避免逐块重复发射光子"
_ZH.update({
    ("*", "Nested Dielectric"): "嵌套电介质",
    ("*", "Merge Same Material"): "融合相同材质",
    ("NodeTree", "Photon Path"): "光子光程",
    ("NodeTree", "Photon Capture / Transmission"): "光子捕获／透过",
    ("*", "Photon Capture / Transmission"): "光子捕获／透过",
    ("*", "Capture Gain"): "光子捕获增益",
    ("*", "Transmission Gain"): "光子透过率",
    ("*", "Photon Transmittance"): "光子透过率",
    ("*", "Refract Photons"): "光子透射（折射）",
    ("*", "Refraction Boost"): "透射增强",
    ("*", "QCycles: On glass caustic casters, record incoming caustics and follow the material's reflection and refraction instead of straight-through transmission"): "在投射焦散的玻璃上记录入射焦散，并按材质反射或折射光子。此时忽略直线透过率",
    ("*", "QCycles: Extra transmitted photon energy per refractive interface. Zero preserves the material response, one doubles it"): "每个折射界面附加的透射增益。0 保持材质原有响应，1 使折射后的光子通量翻倍",
    ("*", "QCycles: Scale photon energy recorded at this surface independently of transmission"): "缩放该表面的光子记录能量，不影响透过能量",
    ("*", "QCycles: Straight-through gain when not refracting. Zero blocks, one passes all energy, and values above one amplify it"): "不使用折射时将光子能量乘以直线透过率。0 阻断，1 全部透过，大于 1 时放大能量",
    ("*", "QCycles: Add to a surface shader to control photon capture, straight transmission and refraction independently, without changing ordinary shading"): "通过相加着色器接入表面材质，控制光子记录、直穿与折射，不改变普通着色",
    ("*", 'Photon'): '光子',
    ("*", 'Photon Path'): '光子光程',
    ("*", 'Is Photon Ray'): '是光子射线',
    ("*", 'Is Transparent Ray'): '是透明射线',
    ("*", 'Is Photon Receiver Evaluation'): '是光子接收求值',
    ("*", "QCycles: True while evaluating a custom receiver response for Photon Capture / Transmission. Connecting this output alone does not record photons"): "为“光子捕获／透过”求值自定义接收响应时为真。只连接此输出不会记录光子",
    ("*", 'Photon Ray Length'): '光子射线长度',
    ("*", 'Photon Depth'): '光子深度',
    ("*", 'Diffuse Length'): '漫射长度',
    ("*", 'Glossy Length'): '光泽长度',
    ("*", 'Reflection Length'): '反射长度',
    ("*", 'Reflection Depth'): '反射深度',
    ("*", 'Transmission Length'): '透射长度',
    ("*", 'Volume Length'): '体积长度',
    ("*", 'Volume Depth'): '体积散射深度',
    ("*", 'Volume Layers'): '经过体积层数',
    ("*", 'Output photon caustics separately for each light group, including surface and volume contributions'): '按灯光组单独输出光子焦散，包含表面和体积贡献',
    ("*", 'Portal Depth'): '传送深度',
    ("*", 'QCycles: Read light-side photon path information, surface receiver evaluation, and camera-ray classification'): '读取光源端光子路径信息、表面光子接收求值状态和相机射线分类',
    ("*", "QCycles: Treat overlapping objects sharing this material as one medium. Requires nonzero Medium Priority and Nested Dielectric on every object and instancer"): "将共享此材质的重叠物体视为同一介质。材质优先级须大于零，物体及每层实例均须启用嵌套电介质",
    ("*", "Medium Priority"): "介质优先级",
    ("*", "Disabled (Priority 0)"): "未启用（层级 0）",
    ("*", "Set Medium Priority in material settings"): "在材质设置中指定介质优先级",
    ("*", "Every instancer must opt in; adds medium tracking cost"): "每层实例均须启用；会增加介质跟踪开销",
    ("*", "QCycles: Enable extra medium tracking for closed dielectrics. Requires a positive material Medium Priority and this switch on every instancer"): "为封闭电介质启用额外介质跟踪。材质优先级须大于零，且每层实例均须开启此开关",
    ("*", "QCycles: Zero disables nested dielectric handling for this material. Higher values replace lower values in overlaps. The object and every instancer must also enable Nested Dielectric"): "零表示此材质不参与嵌套电介质。重叠区域由较高优先级取代较低优先级。物体及每层实例均须启用嵌套电介质",
    ("*", "Resolve overlapping closed dielectric objects using explicit priorities"): "通过显式优先级处理相互重叠的封闭电介质物体",
    ("*", "Higher priority replaces lower priority in overlaps; use distinct priorities for overlapping media"): "重叠部分由较高优先级介质占据；重叠介质应使用不同优先级",
    ("*", "QCycles: Photon illumination including reflected, transmitted and indirect views. Event counts stop at the photon receiver, including the receiver itself"): "光子照明包含镜中、透过玻璃及间接看到的贡献。事件只统计到光子记录点，包含接收点本身",
})
for _text, _translation in {
    "Select an OptiX GPU in Preferences": "请在偏好设置中启用一张 OptiX 显卡",
    "Viewport and final render · Combined pass": "视口和最终渲染 · 合成通道",
    "Rendering with Cycles Path Tracing": "当前使用 Cycles 路径追踪",
    "Volume transport needs the native integrator": "体积光传输需要原生积分器",
    "Subsurface scattering needs the native integrator": "次表面散射需要原生积分器",
    "Ray portals need the native integrator": "光线传送需要原生积分器",
    "The shader uses camera or path state": "着色器依赖相机射线或路径状态",
    "The surface needs the native integrator": "此表面特性需要原生积分器",
    "The light configuration needs the native integrator": "此灯光配置需要原生积分器",
    "The camera projection or depth of field needs the native integrator": "此相机投影或景深需要原生积分器",
    "Static surfaces and a pinhole camera": "支持静态表面和针孔相机",
    "Simple Deep Color": "简化 Deep 颜色",
    "Save each input as a PNG image": "将每个输入分别保存为 PNG 图像",
    "QCycles: Save lighting samples with depth in a Deep EXR file": "将带深度的光照样本保存到 Deep EXR 文件",
    "QCycles: Distribute Beauty over depth samples instead of recording physical depth colors. Deep LPE requires physical colors":
        "将完整画面颜色分配到深度样本。关闭后记录实际贡献所属深度的颜色；Deep LPE 始终使用此物理模式",
    "Photon Query Index": "光子查询索引",
    "QCycles: Group photon queries by light and surface or volume":
        "按灯光及表面／体积分组查询光子",
}.items():
    _ZH[(CONTEXT, _text)] = _translation
    _ZH[('*', _text)] = _translation
for _text, _translation in {'Deep Content': 'Deep 内容', 'Occlusion Deep': '遮挡 Deep', 'Contribution Deep': '贡献 Deep', 'QCycles: Lighting contribution or complete occlusion': '选择光照贡献样本或完整遮挡信息', "QCycles: Retain full depth and alpha, including unlit fog and occluding surfaces. Suitable for depth occlusion and inserting objects. Do not composite each light's complete opacity repeatedly": '保留完整深度和 Alpha，包括未被照亮的雾和遮挡表面。适合深度遮挡、插入物体；不要对每盏灯重复叠加同一份完整遮挡。', 'QCycles: Keep only samples contributing to the selected lighting channels. Usually smaller and lighter. RGB preserves camera-path attenuation; alpha describes retained samples only. Add flattened lighting contributions; do not treat this as full scene occlusion. Use Combined Occlusion Deep when full scene occlusion is needed': '只保留对所选光照通道有贡献的样本，通常体积更小、更轻便。RGB 保留相机路径衰减，Alpha 仅代表保留的样本。压平后以加法合成光照；它不是完整场景遮挡，需要完整遮挡时请另输出 Combined 遮挡 Deep。', 'Deep output requires direct lighting inputs from the same Render Layers source.': 'Deep 输出需要直接连接同一场景、同一视图层的光照通道。', 'Deep supports captured lighting passes only. Z, normals, vectors, Cryptomatte and other data passes are unsupported. Render again after connecting lighting inputs.': 'Deep 仅支持已记录的光照通道；不支持 Z、法线、运动矢量、Cryptomatte 等数据通道。连接光照接口后请重新渲染。', 'Failed to write Deep EXR; see render log.': 'Deep EXR 写入失败，请查看渲染日志。'}.items():
    _ZH[("*", _text)] = _translation
for _text, _translation in {
    "IPR detected. GPU sampling is available in this viewport.": "已检测到 IPR，可在该视口使用 GPU 采样",
    "Photon contribution queries can be slower on GPU than CPU.": "查询光子贡献时，GPU 可能比 CPU 慢。",
    "Query Mode": "查询方式", "Detailed Paths": "详细光路", "Total Light": "总灯光",
    "Query Visibility": "查询可见性",
    "QCycles: Use viewport object and collection visibility, including local view": "使用视口内物体与集合的可见性，包括局部视图",
    "QCycles: Use final render object and collection visibility": "使用最终渲染的物体与集合可见性",
    "QCycles: Group all events on the same ordered object and material route": "合计按相同顺序经过物体和材质的全部事件",
    "QCycles: Rank each scattering event sequence separately": "按每条散射事件序列分别排名",
    "Contribution Query": "贡献查询", "Sampling Region": "采样区域", "Sampling Results": "采样结果",
    "Clear Region": "清除", "Event Detail": "事件详细程度", "Compact": "精简", "Detailed": "详细",
    "Object Path": "物体光路", "Material Path": "材质光路",
    "Add Object Path": "添加物体光路", "Add Material Path": "添加材质光路",
    "Local Render": "本次局部渲染", "Unfinished": "未完成", "Waiting for view": "等待视角稳定",
    "Over 1024 pixels. CPU evaluation may be slow.": "选区超过 1024 个像素，使用 CPU 评估可能较慢。",
    "Open a rendered 3D View or Render Result to select pixels": "请打开渲染视口或渲染结果并框选像素",
    "Drag a box in the rendered view or Render Result": "请在渲染视口或渲染结果中拖动框选",
    "Missing or ambiguous datablock": "数据块已丢失或同名", "Query result changed": "查询结果已更新",
    "The current LPE tree is read-only": "当前 LPE 节点树只读",
    "LPE state budget exceeded": "超过当前 LPE 节点图的状态上限",
    "Viewport GPU scene is not resident": "视口 GPU 场景尚未就绪",
    "Viewport projection does not match the selection": "视口投影与选区不匹配",
    "Scene or projection requires the CPU query": "当前场景或相机需要 CPU 查询",
    "Insufficient free memory for the GPU query": "GPU 查询可用显存不足",
    "GPU contribution query interrupted": "GPU 查询已中断",
    "Viewport scene changed": "视口场景已更改",
    "Viewport session closed": "视口渲染会话已关闭",
    "Viewport query superseded": "视口查询已被新请求取代",
    "Could not save contribution query scene": "无法保存贡献查询使用的场景副本",
    "No compatible NVIDIA viewport": "没有兼容的 NVIDIA 渲染视口",
    "Estimated extra GPU memory: %.1f MiB": "预计额外显存 %.1f MiB",
    "Query Device": "查询设备", "CPU fallback": "CPU（未使用视口 GPU）",
    "Light Tracing queries use a compatible viewport or a separate GPU worker.": "纯灯端投影优先使用匹配的渲染视口，否则在独立进程中用 GPU 查询。",
    "GPU query did not complete": "GPU 查询未完成",
    "QCycles: Use a compatible NVIDIA viewport, otherwise use CPU": "有兼容的 NVIDIA 渲染视口时使用 GPU，其余情况使用 CPU",
    "Start Contribution Query": "开始贡献查询", "Resume": "继续", "Paused": "已暂停",
    "Start Query": "开始查询", "Pause Query": "暂停查询", "Resume Query": "继续查询",
    "Query Samples": "采样次数", "Photon Samples": "光子采样", "Completed": "已完成",
    "Sampling": "采样中", "CPU query did not complete": "CPU 查询未完成",
    "Selection is outside the render region": "选区位于渲染区域外",
    "Select a rendered view layer to query contributions": "请选择一个已渲染的视图层以查询贡献",
    "Sampling the intersection with the render region": "仅采样选区与渲染区域的交集",
}.items():
    _ZH[("*", _text)] = _translation
    _ZH[("Operator", _text)] = _translation
# Blender resolves RNA tooltips in the default context. The guide also
# displays the same descriptions as labels in the caustics context.
for _text in (*_TOOLTIPS_ZH, *_DESCRIPTIONS_ZH,
              "QCycles: Render the photon estimator once for the full image in a compact buffer, then combine with native render tiles",
              "QCycles: Guide emission in Light Tracing for stationary zero-radius Point and Spot lights. Photon mode also supports Area and Sun lights"):
    _ZH.setdefault((CONTEXT, _text), _ZH[("*", _text)])
for _text in (
        "QCycles: Depth resolution for volume photon lighting in Deep EXR; more layers preserve depth detail and use more memory",
        "QCycles: Follow ideal camera reflections to the receiver. Zero-radius point and spot lights also support refraction and multiple ideal bounces",
        "QCycles: Scale this light's caustics in Photon and Light Tracing. A value of 1 preserves the physical light power",
        "QCycles: Scale this light's final surface and volume photon kernels after reconstruction, preserving their integrated energy",
        "QCycles: World-space radius for indirect caustics. Subpixel queries use the projected pixel footprint"):
    _ZH.setdefault(("*", _text), _LABELS_ZH[_text])
for _text, _translation in {
    "Progressive Accumulation": "渐进累加",
    "DLSS Progressive Accumulation": "DLSS 渐进累加",
    "DLSS Render": "DLSS 渲染",
    "Render Denoising": "渲染降噪",
    "QCycles: Use this material's reflection and refraction switches on every instance, ignoring object switches and roughness filters":
        "所有使用此材质的物体和实例均按材质的反射、折射开关投射焦散，忽略物体开关和粗糙度过滤",
    "QCycles: Force reflective caustics on this object and its instances regardless of ordinary caster and material switches":
        "对本物体和所含实例强制启用反射焦散，忽略常规投射开关与材质反射开关。材质强制设置优先",
    "QCycles: Force refractive caustics on this object and its instances regardless of ordinary caster and material switches":
        "对本物体和所含实例强制启用折射焦散，忽略常规投射开关与材质折射开关。材质强制设置优先",
    "QCycles: Skip reflective caustics where local roughness exceeds this value, before forcing zero roughness for photons":
        "局部粗糙度高于此值时不产生反射焦散。使用强制光子零粗糙度前的值判断",
    "QCycles: Skip refractive caustics where local roughness exceeds this value, before forcing zero roughness for photons":
        "局部粗糙度高于此值时不产生折射焦散。使用强制光子零粗糙度前的值判断",
    "DLSS disables separate caustic sampling during rendering": "DLSS 渲染期间将关闭焦散独立采样，与场景同步采样",
    "DLSS shares the camera budget and caustics are sampled with the scene": "DLSS 让焦散与场景共用相机采样上限",
    "Path Event Count": "光路事件计数",
    "QCycles: Count events from the light to the camera. For Photon, count up to and including the receiver": "统计从光源到相机的事件。光子插口只统计到光子记录点，包含接收点本身",
    "Scattering to Camera": "到相机的连续散射",
    "QCycles: After the last selected object or material, every remaining scattering step toward the camera must match": "在最后一个选定物体或材质之后，朝向相机的每一步散射都必须匹配",
    "Exact Count": "指定次数",
    "At Least Once": "至少一次",
    "QCycles: Match exactly this many occurrences on the selected path. Set zero to exclude the event": "选定光路中必须恰好出现指定次数。设为 0 表示排除该事件",
    "QCycles: Require the event at least once anywhere along the selected path, allowing other events": "选定光路中至少出现一次指定事件，允许夹杂其他事件",
    "QCycles: Scattering allowed at every step between the selection and the camera": "从选定路径到相机的每一步允许的散射类型",
    "Allow Direct View": "允许直达相机",
    "Require Further Scattering": "必须继续散射",
    "QCycles: Include paths that reach the camera directly, as well as paths with matching extra scattering": "允许选定路径直接到达相机，也允许继续发生匹配的散射",
    "QCycles: Exclude direct views. At least one scattering step must follow the selection and every step must match": "排除直达相机。选定路径之后必须至少再发生一次散射，并且每一步都要匹配",
    "Condition": "条件",
    "QCycles: How to test the number of events on the selected path": "如何检查选定光路中的事件次数",

    "Reduce Density During Navigation": "转动视角时降低采样密度",
    "Navigation Density": "导航采样密度",
    "Sampling Density": "采样密度",
    "Shared keeps the camera limit. Select Independent Maximum Samples to set a different limit":
        "共用上限时，分开采样仍使用相机上限。要改变焦散轮数，请选择“独立最大采样数”",
    "First Frame Samples": "首帧采样数",
    "Subsequent Frame Samples": "后续帧采样数",
    "QCycles: Camera samples for stills, the first animation frame and frames without valid history":
        "单帧、动画首帧以及历史不可用时的相机采样数",
    "QCycles: Camera samples for each consecutive frame with valid history. Increase for fast motion or newly visible detail":
        "历史有效时每帧的相机采样数。快速运动或露出新细节时建议调高",
    "Stills and camera cuts use first frame samples. Consecutive frames reuse history":
        "单帧和切镜使用首帧采样数，连续帧复用历史并使用后续帧采样数",
    "Frame Step above 1 restarts history on each frame": "帧步长大于 1，每帧都将使用首帧采样数",
    "Frame history unavailable. DLSS uses first frame samples for each render":
        "当前设置无法跨帧复用历史，DLSS 每帧使用首帧采样数",
    "DLSS renders the full frame. Tiling is temporarily disabled":
        "DLSS 使用完整画幅，渲染时将暂时关闭分块",
    "QCycles: DLSS needs a single history for the whole frame. Turn off render DLSS to use tiling":
        "DLSS 需要整帧共用一份时序历史，因此关闭分块。关闭渲染降噪中的 DLSS 后可启用分块",
    "QCycles: DLSS samples caustics with the scene using the camera sample limit. Turn off render DLSS to sample separately":
        "DLSS 要求焦散和场景同步采样，共用相机采样上限。关闭渲染降噪中的 DLSS 后可分开采样",
    "QCycles: Tiling or photon denoising requires separate sampling and a full-frame caustic cache":
        "分块渲染或光子独立降噪需要分开采样，并使用完整画幅的焦散缓存",
    "QCycles: DLSS samples photons with the scene and does not use a separate full-frame photon cache":
        "DLSS 渲染时光子和场景同步采样，因此关闭独立的全图光子缓存",
    "Tiling automatically separates caustics and shares one full-frame cache":
        "分块渲染自动启用分开采样，所有分块共用全图焦散缓存",
    "DLSS Denoise Passes": "DLSS 降噪通道",
    "QCycles: Share temporal reconstruction with Combined for lighting passes, light groups and LPE contributions. Deep EXR samples stay raw":
        "光照分量、灯光组和 LPE 贡献与合成图共享 DLSS 时序重建。Deep EXR 保留原始采样",
    "Deep EXR keeps original samples without DLSS reconstruction": "Deep EXR 可以写入，仅返回原始采样质量，不写入 DLSS 重建结果",
    "DLSS requires a supported NVIDIA GPU and path tracing": "DLSS 需要受支持的 NVIDIA 显卡和路径追踪",
    "100% density uses native resolution and keeps temporal reconstruction":
        "100% 密度下使用原生分辨率，仍然进行时序重建",
    "DLSS reconstructs Combined progressively. Raw passes keep the sampling resolution":
        "DLSS 逐样本重建合成图，原始通道保留采样分辨率",
    "Deep output and cropped renders use native resolution":
        "深度 EXR 和裁切渲染使用原生分辨率",
    "QCycles: Use real-time DLSS while navigating and accumulate samples when still. "
    "With this off, Light Edit restarts viewport sampling instead of reusing samples":
        "移动视角时使用实时 DLSS，视角静止时累加采样。关闭后，实时灯光编辑会触发视口重新采样，不复用已有采样",
    "QCycles: Percentage of output pixels traced per sample. DLSS reuses history between samples even at full density":
        "每轮追踪的像素数占输出总像素数的百分比。密度为 100% 时，DLSS 仍会在采样之间复用历史",
    "QCycles: Percentage of output pixels traced per sample before DLSS reconstruction":
        "DLSS 重建前每轮实际追踪的像素数占输出总像素数的百分比",
}.items():
    _ZH[("*", _text)] = _translation

_text = "QCycles: DLSS samples caustics and the scene together. Turn off render DLSS to change the order"
_ZH[(CONTEXT, _text)] = _ZH[("*", _text)] = "DLSS 渲染时焦散和场景必须同时采样。关闭渲染降噪中的 DLSS 后可修改计算顺序"

_ZH[("*", "Insufficient GPU memory for photon preview. Reduce photons per round to resume")] = (
    "光子预览显存不足。请降低每轮光子数以恢复预览")

# The prefix identifies the source of the control in both RNA and the guide.
for _text, _translation in {
    "QCycles: Use NVIDIA DLSS Ray Reconstruction for final renders": "在最终渲染中使用 NVIDIA DLSS 光线重建",
    "QCycles: True during light-side photon tracing": "在光源端追踪光子时为真",
    "QCycles: True after a perfect reflection or refraction": "最近一次散射为理想反射或折射时为真",
    "QCycles: Total photon travel distance, excluding portal jumps": "从发射起累计传播的距离，不计传送跳跃",
    "QCycles: Number of completed scattering events, excluding portals": "已完成的散射次数，不计传送",
    "QCycles: Last photon scatter was diffuse or rough, including rough refraction": "光子上一次散射为漫射或粗糙散射时为真，包括粗糙玻璃的反射与折射",
    "QCycles: Last photon scatter was a mirror reflection": "光子上一次散射为镜面反射时为真",
    "QCycles: Last photon interaction was a straight transparent crossing": "光子上一次交互为透明直穿时为真，包括光子捕获／透过节点的直穿",
    "QCycles: Last photon interaction was a smooth or rough refraction": "光子上一次交互为光滑或粗糙折射时为真，透明直穿不计入",
    "QCycles: Total distance after diffuse or rough scattering, including rough refraction": "漫射或粗糙散射后的累计传播距离，包括粗糙折射",
    "QCycles: Consecutive diffuse or rough photon scatters": "到达当前表面前连续发生的漫射或粗糙散射次数",
    "QCycles: Total distance after mirror reflections": "镜面反射后的累计传播距离",
    "QCycles: Consecutive mirror reflections of the photon": "到达当前表面前光子连续镜面反射的次数",
    "QCycles: Distance traveled after all types of reflection": "各种反射后各段传播距离之和",
    "QCycles: Number of reflections of any type": "所有反射事件的累计次数",
    "QCycles: Distance traveled after refractions": "折射后各段传播距离之和",
    "QCycles: Number of completed refractions": "已完成的折射次数",
    "QCycles: Distance inside participating media, counting overlaps once": "在参与介质内传播的距离，重叠部分只计一次",
    "QCycles: Number of volume scattering events": "已完成的体积散射次数",
    "QCycles: Number of entries into media, including emission inside a medium": "进入介质区域的次数，包括从介质内部发射",
    "QCycles: Number of completed ray portal crossings": "已通过射线传送门的次数",
    "QCycles: True on a camera ray, independent of photon visibility": "相机射线为真，与光子是否可见无关",
    "QCycles: Add a Photon Preset": "添加光子预设",
    "QCycles: Add the selected contribution to the LPE node tree": "将选中的贡献路径加入 LPE 节点树",
    "QCycles: Additional overscan pixels to render on the bottom side": "底部额外渲染的像素数",
    "QCycles: Additional overscan pixels to render on the left side, set all sides to 0 to disable": "左侧额外渲染的像素数，四边均为 0 时关闭",
    "QCycles: Additional overscan pixels to render on the right side": "右侧额外渲染的像素数",
    "QCycles: Additional overscan pixels to render on the top side": "顶部额外渲染的像素数",
    "QCycles: An edited light has a color channel below 0.2, so cached preview edits cannot be trusted there": "编辑过的灯光有颜色通道低于 0.2，该通道的缓存预览可能不准确",
    "QCycles: Apply node light settings to editable source data; linked lights require editable library overrides": "将节点灯光设置应用到可编辑的源数据，链接的灯光需要可编辑的库覆盖",
    "QCycles: Caustic paths through selected caster objects or materials; objects must enable Cast Shadow Caustics. Chain casters in Photon mode, connect a receiver, or output directly for all receivers": "选择经过指定物体或材质的焦散路径。物体须启用投射阴影焦散。光子模式可串联投射体，连接接收面或直接输出到所有接收面",
    "QCycles: Choose how much path detail to show": "选择显示的光路事件细节",
    "QCycles: Choose how photons are reconstructed on a surface": "选择在表面重建光子的方法",
    "QCycles: Choose the device for the contribution query": "选择执行贡献查询的设备",
    "QCycles: Choose the path integration algorithm": "选择光路积分算法",
    "QCycles: Choose when to calculate the photon image relative to scene sampling": "选择光子图和场景的采样顺序",
    "QCycles: Choose whether photons use the scene sample limit or an independent limit": "选择与场景共享采样上限或为光子设置独立上限",
    "QCycles: Choose which object visibility settings to use for the query": "选择查询时使用的物体可见性设置",
    "QCycles: Clear the selected area and query results": "清空选择区域和贡献查询结果",
    "QCycles: Color of shadows cast by the world background light": "世界环境光投射的阴影颜色",
    "QCycles: Compatibility for older receiver-side selections; use the caster Caustics output in new graphs": "兼容旧版接收面选择。新建节点树请使用投射体的焦散输出",
    "QCycles: Compilation threads per device. Negative values reserve that many logical CPUs, zero uses all available CPUs. Driver-managed compilation may differ": "每个设备的编译线程数。负数表示预留的逻辑处理器数量，0 使用全部。驱动程序可能自行调整",
    "QCycles: Compiled lighting, mask and light-edit path states; -1 if unavailable or invalid": "编译后的光照、遮罩和灯光编辑路径状态数。不可用或无效时为 -1",
    "QCycles: Composite the current render result and execute File Output nodes without rendering the scene again": "合成当前渲染结果并执行文件输出节点，无需再次渲染场景",
    "QCycles: Cycles OptiX device ID, or leave empty to warm all available OptiX devices": "Cycles OptiX 设备标识符。留空可预热所有可用的 OptiX 设备",
    "QCycles: Drag to select pixels for a contribution query": "拖动框选要查询光照贡献的像素",
    "QCycles: Enable Cycles and GPU rendering for this scene": "为当前场景启用 Cycles 和 GPU 渲染",
    "QCycles: How overscan padding is controlled": "选择扩边范围的设置方式",
    "QCycles: Internally render past the image border for EXR output while keeping viewport rendering on the native camera frame": "在图像边界外额外渲染用于 EXR 输出的区域，视口保留原相机构图",
    "QCycles: Light path selection and editing nodes": "选择和编辑光路的节点",
    "QCycles: Lower DLSS input resolution while moving the view": "移动视角时降低 DLSS 输入分辨率",
    "QCycles: Maximum number of paths to show": "最多显示的光路数量",
    "QCycles: Named selection or light path slot": "已命名的选择或光路插槽",
    "QCycles: Number of samples per pixel in the query region": "查询区域内每个像素的采样次数",
    "QCycles: Percentage of output pixels sampled during navigation": "移动视角时每轮实际采样的输出像素百分比",
    "QCycles: Percentage of render size to add as overscan to the internal render buffers, set to 0 to disable": "按渲染尺寸百分比扩展内部缓冲区，0 表示关闭",
    "QCycles: Preview a cached LPE contribution over the rendered viewport": "在渲染视口中叠加预览缓存的 LPE 贡献",
    "QCycles: Prewarm built-in Cycles OptiX render kernels and denoisers in the configured driver caches. Runs synchronously without rendering a scene. Excludes OSL shaders and custom OSL cameras": "在驱动缓存中同步预热 Cycles 内置 OptiX 渲染内核和降噪器，无需渲染场景。不包含 OSL 着色器和自定义 OSL 相机",
    "QCycles: Rank individual paths or group them by route": "按独立光路排序或按路径分组",
    "QCycles: Run the query in a separate CPU worker": "在独立的 CPU 进程中执行查询",
    "QCycles: Select the contribution query area": "选择贡献查询的采样区域",
    "QCycles: Selection or AOV name": "选择项或 AOV 的名称",
    "QCycles: Set overscan pixels independently for each side": "分开设置四边的扩边像素数",
    "QCycles: Show abbreviated events": "显示简略的光路事件",
    "QCycles: Show all event details": "显示完整的光路事件",
    "QCycles: Stable native node identifier": "稳定的节点标识符",
    "QCycles: Start or pause sampling in the selected area": "开始或暂停选区采样",
    "QCycles: States needed when previews keep one contribution per edited light": "预览时为每盏编辑过的灯保留一份贡献所需的状态数",
    "QCycles: Tint shadows cast by this light": "调整此灯光投射的阴影颜色",
    "QCycles: Use the same overscan percentage on all four sides": "四边使用相同的扩边百分比",
    "QCycles: Whether this output takes part in the interactive preview": "是否将此输出用于交互预览",
}.items():
    _ZH[("*", _text)] = _translation

for (_ctx, _text), _translation in tuple(_ZH.items()):
    if _text.startswith("QCycles: "):
        _ZH[(_ctx, _text)] = "QCycles: " + _translation
        if _ctx == "*":
            _ZH[(CONTEXT, _text)] = _ZH[(_ctx, _text)]

translations_dict = {"zh_HANS": _ZH, "zh_CN": _ZH}


def register():
    bpy.app.translations.register(__name__, translations_dict)


def unregister():
    bpy.app.translations.unregister(__name__)
