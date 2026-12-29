# IPC · CUDA 0.1

[属性速查表](../ATTRIBUTES.md)列出输入、输出及内部保留名称。

此包单独依赖 Windows x64 CPython 3.10、官方 PyPI pyuipc 1.0.1 和兼容 NVIDIA 驱动。仅在独立进程加载它们。ZIP 不分发 Python、libuipc、CUDA、驱动或其他运行库。安装脚本见同目录 prepare_runtime.py。先配置 QCYCLES_NODE_DEPS 的绝对路径，再启动 Blender。对受信任的包手动启用节点扩展。

在几何节点中添加 Tetrahedral Contact。每连续四个顶点必须构成一个独立、非退化、闭合的四面体，面必须是三角形，初始形状不得穿插。第一路为软体，第二路为固定仿射刚体。使用局部坐标、米、秒和帕。默认 Young Modulus 为 40000 Pa。求解步长须在 0 至 50 毫秒之间，0 表示初始化。每路最多 4096 顶点。重力沿负 Z。仅支持无摩擦接触和 BDF1。没有通用体网格划分、双向自由刚体反馈、BDF2 历史或自动恢复任意私有状态。

外层原生模拟区保存几何、ipc_rest 和 velocity。节点不继承其他列和材质。每次求值按显式输入重建 CUDA World，避免刷新或重试推进隐式时钟。这样会增加初始化和传输成本。示例用原生 Packed Bake，修改上游前需先删除烘焙。此处保存的是节点的输入状态，并非通用 libuipc 检查点。

依赖来源为 https://pypi.org/project/pyuipc/1.0.1/ 和 https://github.com/spiriMirror/libuipc 。pyuipc 的 LICENSE 和 NOTICE 在独立安装的 dist-info/licenses 下。项目主许可为 Apache-2.0，NOTICE 另列 Eigen MPL-2.0 部分。请遵守所安装版本含 CUDA 运行库的条款。
