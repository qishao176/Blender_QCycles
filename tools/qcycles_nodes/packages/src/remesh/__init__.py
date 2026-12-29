# SPDX-License-Identifier: GPL-3.0-or-later
"""QuadriFlow is loaded by a separate worker. Build the Blender group only on Add."""
import bpy

KEY = "qx_quad_remesh@0.1.0"


def add_remesh(tree, scene):
    chinese = bpy.app.translations.locale.lower().startswith("zh")

    def tr(en, zh):
        return zh if chinese else en

    title = tr("QuadriFlow Remesh", "QuadriFlow 四边形重拓扑")
    group = bpy.data.node_groups.new(title, 'GeometryNodeTree')
    group.description = tr("Create quads with a new topology and source point indices",
                           "重建四边形网格，提供新拓扑属性和最近的原网格顶点索引")
    group.color_tag = 'GEOMETRY'

    def socket(name, kind, tip, *, output=False, domain='POINT', default=None, limits=None):
        s = group.interface.new_socket(name=name, socket_type='NodeSocket' + kind,
                                      in_out='OUTPUT' if output else 'INPUT')
        s.description = tip
        if output and kind != 'Geometry':
            s.attribute_domain = domain
        if default is not None:
            s.default_value = default
            s.force_non_field = True
        if limits:
            s.min_value, s.max_value = limits
        return s

    socket(tr("Mesh", "网格"), "Geometry",
           tr("Manifold surface. Realize instances first and remove loose geometry",
              "流形表面。请先实现实例并移除松散几何"))
    socket(tr("Target Faces", "目标面数"), "Int",
           tr("Approximate number of quads, not an exact count", "目标四边形数，解算结果会有偏差"),
           default=500, limits=(16, 50000))
    socket(tr("Seed", "种子"), "Int",
           tr("Change the starting field to try another layout", "更换初始方向场，尝试不同的布线"),
           default=0, limits=(0, 2147483647))
    socket(tr("Allow Open Surfaces", "允许开放曲面"), "Bool",
           tr("Allow open surfaces with constrained boundaries", "开放曲面始终使用边界约束。关闭此选项只接受封闭网格"), default=True)
    socket(tr("Preserve Sharp", "保留锐边"), "Bool",
           tr("Detect hard edges by a 60 degree angle, independent of marked sharp edges",
              "按 60 度夹角识别锐边，忽略手工锐边标记"), default=False)
    socket(tr("Adaptive Scale", "自适应尺寸"), "Bool",
           tr("Vary quad size with curvature", "按表面曲率调整四边形尺寸"), default=False)
    socket(tr("Quads", "四边形网格"), "Geometry",
           tr("New topology. Transfer material, UVs and other attributes explicitly",
              "新建拓扑。材质、UV 和其他属性需要另行传递"), output=True)
    fields = [
        ("qx_source_index", "Int", "INT", "POINT", tr("Source Index", "原网格索引"),
         tr("Nearest original vertex, for Sample Index", "最近的原始顶点，可连接采样索引节点")),
        ("qx_valence", "Int", "INT", "POINT", tr("Valence", "顶点度数"),
         tr("Number of edges at a vertex", "每个顶点相连的边数")),
        ("qx_boundary", "Bool", "BOOLEAN", "EDGE", tr("Boundary", "边界边"),
         tr("Edges used by a single quad", "仅关联一个面的开放边")),
        ("qx_quality", "Float", "FLOAT", "FACE", tr("Quad Quality", "四边形质量"),
         tr("Projected area metric. A square scores one", "投影面积指标，正方形为 1")),
    ]
    for attr, kind, data_type, domain, name, tip in fields:
        socket(name, kind, tip + " (" + attr + ")", output=True, domain=domain)

    def node(kind, x, y):
        obj = group.nodes.new(kind)
        obj.location = (x, y)
        return obj

    link = group.links.new
    source = node('NodeGroupInput', -640, 190)
    triangles = node('GeometryNodeTriangulate', -420, 350)
    link(source.outputs[0], triangles.inputs['Mesh'])
    core = bpy.qcycles_nodes.new(group, KEY, "remesh")
    core.location = (-155, 310)
    core.width = 205
    link(triangles.outputs['Mesh'], core.inputs[0])
    for i in range(1, 6):
        link(source.outputs[i], core.inputs[i])
    dest = node('NodeGroupOutput', 430, 290)
    link(core.outputs[0], dest.inputs[0])
    for i, (attr, kind, data_type, domain, name, tip) in enumerate(fields):
        reader = node('GeometryNodeInputNamedAttribute', 150, 140 - i * 170)
        reader.data_type = data_type
        reader.inputs['Name'].default_value = attr
        link(reader.outputs['Attribute'], dest.inputs[i + 1])
    group.nodes.active = core
    external = tree.nodes.new('GeometryNodeGroup')
    external.node_tree = group
    external.width = 230
    external.label = title
    return external


def register():
    api = bpy.qcycles_nodes
    if not {"variable_mesh_v1", "menu_group_v1"} <= api.FEATURES:
        raise RuntimeError("Quad Remesh requires variable_mesh_v1 and menu_group_v1")
    api.register_node_module(__package__, __file__, menu_groups={"remesh": add_remesh})


def unregister():
    bpy.qcycles_nodes.unregister_node_module(__package__)
