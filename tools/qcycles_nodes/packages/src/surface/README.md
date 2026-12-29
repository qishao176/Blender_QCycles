# Liquid Surface 0.1

[属性速查表](../ATTRIBUTES.md)列出输入、输出及内部保留名称。

在几何节点菜单添加 Liquid Surface。将 SPH 的粒子网格或点云连接到 Particles。需要点域的 velocity 向量与 density 浮点属性。没有 SPH 时，先用原生「存储命名属性」建立这两列。定位于物体局部空间，不隐式实现实例。输出为新三角网格，带插值后的同名属性。下游重新分配材质。包内 assets.blend 可手动追加。

Particle Radius 和模拟保持一致。Voxel Size ÷ Radius 越小越精细，范围 0.35 至 2。Iso Threshold 建议从 0.6 起。可选一次平滑，插值在最终顶点位置计算。点太稀会生成分离水滴或合法空网格。限制为一百万输入点、估计一亿二千万体素、四百万输出顶点、八百万三角形，另受内存预算约束。原生模拟区只保存粒子，液面放在区外。多线程下顶点和面顺序不保证稳定，适合按帧重建，不能假定拓扑恒定或逐顶点插值运动模糊。

CPU 算法来自 InteractiveComputerGraphics/splashsurf，MIT，提交 c648496678dfe31a899391957c62ed9878de729f。实际构建的依赖和原文见 THIRD_PARTY.txt 和 licenses。需要 Windows x64 MSVC 运行时。
