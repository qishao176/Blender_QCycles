# SPDX-License-Identifier: GPL-3.0-or-later
"""Factories for menu groups and the two native node group assets."""
import bpy

KEY = 'qx_xpbd@0.1.0'


def _build(tree, rope):
    link = tree.links.new

    def port(name, kind, desc, value=None, limits=None, *, field=False, output=False, panel=None):
        kwargs = {'parent': panel} if panel else {}
        s = tree.interface.new_socket(name=name, in_out='OUTPUT' if output else 'INPUT',
                                      socket_type='NodeSocket' + kind, **kwargs)
        s.description = desc
        if value is not None:
            s.default_value = value
        if limits is not None:
            s.min_value, s.max_value = limits
        if not field and not output and kind != 'Geometry':
            s.force_non_field = True
        return s

    port('边链' if rope else '布料', 'Geometry',
         '无分叉的网格边链，可先用曲线转网格' if rope else '三角面或四边面，保持拓扑和点序不变')
    port('碰撞网格', 'Geometry', '同一局部空间，支持移动或形变。请先实现实例')
    port('固定', 'Bool', '点域。固定点跟随当前帧输入网格的对应顶点', False, field=True)
    port('加速度', 'Vector', '点域。包含重力的局部加速度，单位 m/s²', (0, 0, -9.81), field=True)
    port('质量', 'Float', '点域。每个顶点的质量，单位千克', .01, (.00001, 10), field=True)
    port('边刚度倍率', 'Float', '边域。控制结构弹簧的拉伸刚度', 1., (0., 10.), field=True)
    port('拉伸刚度', 'Float', '零关闭拉伸约束。四边面还会沿对角线抵抗剪切', 15000., (0., 1.e7))
    port('弯曲刚度', 'Float', '隔点距离约束，零关闭' if rope else '等距弯曲约束，零关闭',
         80. if rope else .025, (0., 1.e5 if rope else 100.))
    port('阻尼', 'Float', '每秒指数衰减系数，零关闭', 1.25, (0., 100.))
    contact = tree.interface.new_panel('碰撞')
    port('启用碰撞', 'Bool', '关闭时不进行粒子与碰撞面的接触求解', True, panel=contact)
    port('碰撞间距', 'Float', '每个顶点到碰撞面的距离，零关闭。单位米', .015, (0., 10.), panel=contact)
    port('摩擦', 'Float', '接触时相对于碰撞面的切向摩擦系数', .36, (0., 1.), panel=contact)
    quality = tree.interface.new_panel('解算')
    port('子步', 'Int', '将原生模拟区分配的时间等分为多个子步', 5, (1, 64), panel=quality)
    port('迭代', 'Int', '每个子步内的约束投影次数', 4, (1, 64), panel=quality)
    port('几何数据', 'Geometry', '保留原网格拓扑、材质与属性', output=True)
    port('速度', 'Vector', '点域 velocity，单位米每秒', output=True)
    port('接触', 'Bool', '点域 xpbd_contact，本帧内是否发生接触修正', output=True)
    port('应变', 'Float', '边域 xpbd_strain，相对初始长度的变化率', output=True)

    def new(kind, x, y, title=''):
        node = tree.nodes.new(kind)
        node.location = (x, y)
        node.label = title
        return node

    def attr(name, kind, x, y):
        node = new('GeometryNodeInputNamedAttribute', x, y, name)
        node.data_type = kind
        node.inputs['Name'].default_value = name
        return node.outputs['Attribute']

    def store(mesh, name, kind, value, x, y, domain='POINT'):
        node = new('GeometryNodeStoreNamedAttribute', x, y, name)
        node.domain = domain
        node.data_type = kind
        node.inputs['Name'].default_value = name
        link(mesh, node.inputs[0])
        link(value, node.inputs['Value'])
        return node.outputs[0]

    source = new('NodeGroupInput', -1660, 280)
    inp = source.outputs
    initial = store(inp[0], 'qxp_rest', 'FLOAT_VECTOR',
                    new('GeometryNodeInputPosition', -1570, 590).outputs[0], -1340, 610)
    initial = store(initial, 'velocity', 'FLOAT_VECTOR',
                    attr('velocity', 'FLOAT_VECTOR', -1330, 355), -1110, 610)
    # Evaluate incoming attributes/fields again on each frame. They are not
    # carried in the history, so edits and animated pins take effect immediately.
    live = store(inp[0], 'qxp_pin', 'BOOLEAN', inp['固定'], -1340, 50)
    live = store(live, 'qxp_accel', 'FLOAT_VECTOR', inp['加速度'], -1110, 50)
    live = store(live, 'qxp_mass', 'FLOAT', inp['质量'], -880, 50)
    live = store(live, 'qxp_gain', 'FLOAT', inp['边刚度倍率'], -650, 50, 'EDGE')
    triangles = new('GeometryNodeTriangulate', -1070, -270, '碰撞表面')
    triangles.inputs['Quad Method'].default_value = 'Fixed'
    link(inp[1], triangles.inputs['Mesh'])
    enter = new('GeometryNodeSimulationInput', -625, 585)
    end = new('GeometryNodeSimulationOutput', 1360, 585)
    if not enter.pair_with_output(end):
        raise RuntimeError('Could not create a native simulation zone')
    # Blender localizes a newly created state item's name with the UI language.
    end.state_items[0].name = '解算网格'
    end.state_items.new('GEOMETRY', '上次碰撞网格')
    link(initial, enter.inputs['解算网格'])
    link(triangles.outputs[0], enter.inputs['上次碰撞网格'])
    link(triangles.outputs[0], end.inputs['上次碰撞网格'])
    solver = bpy.qcycles_nodes.new(tree, KEY, 'rope' if rope else 'cloth')
    solver.location = (-345, 360)
    solver.width = 210
    solver.label = 'XPBD · 单步绳索' if rope else 'XPBD · 单步布料'
    link(enter.outputs['解算网格'], solver.inputs[0])
    link(live, solver.inputs[1])
    link(triangles.outputs[0], solver.inputs[2])
    link(enter.outputs['上次碰撞网格'], solver.inputs[3])
    link(enter.outputs['Delta Time'], solver.inputs[4])
    params = new('NodeGroupInput', -630, -300)
    for socket in list(solver.inputs)[5:]:
        link(params.outputs[socket.name], socket)
    for node in (source, params):
        for socket in node.outputs:
            socket.hide = not socket.is_linked

    # Index-preserving scatter keeps UVs, material assignments, custom columns
    # and vertex groups on the native mesh. The worker never needs those arrays.
    def sample(x, name, kind, domain='POINT'):
        node = new('GeometryNodeSampleIndex', x, 325, name or '位置')
        node.data_type = kind
        node.domain = domain
        link(solver.outputs[0], node.inputs['Geometry'])
        value = (attr(name, kind, x-50, 25) if name else
                 new('GeometryNodeInputPosition', x-50, 25).outputs[0])
        link(value, node.inputs['Value'])
        link(new('GeometryNodeInputIndex', x-50, -180).outputs[0], node.inputs['Index'])
        return node.outputs[0]

    update = new('GeometryNodeSetPosition', 245, 595, '保留属性和材质')
    link(enter.outputs['解算网格'], update.inputs[0])
    link(sample(20, None, 'FLOAT_VECTOR'), update.inputs['Position'])
    state = update.outputs[0]
    fields = [('velocity', 'FLOAT_VECTOR', 'POINT'), ('xpbd_contact', 'BOOLEAN', 'POINT'),
              ('xpbd_strain', 'FLOAT', 'EDGE')]
    for j, (name, kind, domain) in enumerate(fields):
        x = 315 + j*310
        state = store(state, name, kind, sample(x, name, kind, domain), x+200, 595, domain)
    link(state, end.inputs['解算网格'])
    clean = new('GeometryNodeRemoveAttribute', 1595, 595)
    link(end.outputs['解算网格'], clean.inputs[0])
    clean.inputs['Name'].default_value = 'qxp_rest'
    dest = new('NodeGroupOutput', 1870, 590)
    link(clean.outputs[0], dest.inputs[0])
    for j, (name, kind, _) in enumerate(fields):
        link(attr(name, kind, 1595, 365-j*180), dest.inputs[j+1])
    for node in tree.nodes:
        node.select = node == solver
    tree.nodes.active = solver


def _add(tree, rope):
    name = 'XPBD · 绳索模拟' if rope else 'XPBD · 布料模拟'
    data = bpy.data.node_groups.new(name, 'GeometryNodeTree')
    group = tree.nodes.new('GeometryNodeGroup')
    try:
        _build(data, rope)
        data.description = ('无面网格边链，支持逐点固定、动态碰撞和原生模拟区烘焙' if rope else
                            '三角面或四边面布料，支持逐点固定、动态碰撞和原生模拟区烘焙')
        data.asset_mark()
        data.asset_data.description = data.description
        group.node_tree = data
        group.label = name
        group.width = 250
        return group
    except BaseException:
        tree.nodes.remove(group)
        bpy.data.node_groups.remove(data)
        raise


def register():
    api = bpy.qcycles_nodes
    if not {'simulation_zone_v1', 'menu_group_v1', 'variable_mesh_v1'} <= api.FEATURES:
        raise RuntimeError('XPBD 需要支持网格输入、模拟区和节点组菜单的 QCycles SDK')
    api.register_node_module(__package__, __file__, menu_groups={
        'cloth': lambda tree, scene: _add(tree, False),
        'rope': lambda tree, scene: _add(tree, True),
    })


def unregister():
    bpy.qcycles_nodes.unregister_node_module(__package__)
