# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
from bpy.props import BoolProperty

KEY = 'qx_sph@0.1.0'


def group_for(scene, replay):
    title = 'SPH · 起始帧回放' if replay else 'SPH · 单步流体'
    tree = bpy.data.node_groups.new(title, 'GeometryNodeTree')

    def port(name, kind, value=None, low=None, high=None, output=False):
        p = tree.interface.new_socket(name=name, in_out='OUTPUT' if output else 'INPUT',
                                      socket_type='NodeSocket' + kind)
        if value is not None:
            p.default_value = value
        if low is not None:
            p.min_value, p.max_value = low, high
        if kind == 'Float' and not output:
            p.force_non_field = True
        return p

    port('粒子', 'Geometry').description = '网格顶点或点云，物体局部空间'
    port('碰撞采样点', 'Geometry').description = '使用密集表面点，间距不超过粒子直径。请先实现实例'
    if replay:
        port('起始秒', 'Float', scene.frame_start * scene.render.fps_base / scene.render.fps)
    else:
        port('Delta Time', 'Float', 0.0, 0, 0.25).description = '连接原生模拟区的 Delta Time，单位秒'
    port('加速度', 'Vector', (0, 0, -9.81)).description = '局部坐标，单位 m/s²，按粒子求值'
    port('粒子半径', 'Float', 0.025, 0.005, 0.5)
    port('最大子步秒', 'Float', 1/1200, 0.00001, 0.005)
    if replay:
        port('回放帧间隔', 'Float', scene.render.fps_base / scene.render.fps, .001, 1)
    port('粒子网格', 'Geometry', output=True)
    port('点云', 'Geometry', output=True)
    port('速度', 'Vector', output=True)
    port('密度', 'Float', output=True)

    def new(kind, x, y, label=''):
        n = tree.nodes.new(kind)
        n.location = (x, y)
        n.label = label
        return n

    link = tree.links.new
    inp = new('NodeGroupInput', -1570, 80)
    dest = new('NodeGroupOutput', 1090, 150)

    def to_mesh(source, y):
        sep = new('GeometryNodeSeparateComponents', -1340, y)
        link(source, sep.inputs[0])
        pts = new('GeometryNodePointsToVertices', -1130, y - 100)
        link(sep.outputs['Point Cloud'], pts.inputs['Points'])
        join = new('GeometryNodeJoinGeometry', -930, y)
        link(sep.outputs['Mesh'], join.inputs[0])
        link(pts.outputs[0], join.inputs[0])
        return join.outputs[0]

    def store(source, key, kind, value, x, y):
        n = new('GeometryNodeStoreNamedAttribute', x, y, key)
        n.domain = 'POINT'
        n.data_type = kind
        link(source, n.inputs[0])
        n.inputs['Name'].default_value = key
        if isinstance(value, bpy.types.NodeSocket):
            link(value, n.inputs['Value'])
        else:
            n.inputs['Value'].default_value = value
        return n.outputs[0]

    def attr(key, kind, x, y):
        n = new('GeometryNodeInputNamedAttribute', x, y, key)
        n.data_type = kind
        n.inputs['Name'].default_value = key
        return n.outputs['Attribute']

    fluid = to_mesh(inp.outputs[0], 475)
    walls = to_mesh(inp.outputs[1], -60)
    ident = new('GeometryNodeInputID', -920, 310)
    fluid = store(fluid, 'id', 'INT', ident.outputs[0], -730, 480)
    velocity = attr('velocity', 'FLOAT_VECTOR', -910, 140)
    fluid = store(fluid, 'sph_velocity', 'FLOAT_VECTOR', velocity, -730, 170)
    fluid = store(fluid, 'sph_accel', 'FLOAT_VECTOR', inp.outputs[3], -525, 480)
    fluid = store(fluid, 'sph_wall', 'FLOAT', 0.0, -315, 480)
    walls = store(walls, 'sph_wall', 'FLOAT', 1.0, -315, 80)
    join = new('GeometryNodeJoinGeometry', -80, 200, '临时合并采样点')
    link(fluid, join.inputs[0])
    link(walls, join.inputs[0])
    interval = inp.outputs[6] if replay else 0.0
    packed = store(join.outputs[0], 'sph_interval', 'FLOAT', interval, -80, 500)
    config = new('ShaderNodeCombineXYZ', -80, -240, '秒 · 半径 · 子步上限')
    if replay:
        clock = new('GeometryNodeInputSceneTime', -820, -435)
        diff = new('ShaderNodeMath', -610, -435)
        diff.operation = 'SUBTRACT'
        link(clock.outputs['Seconds'], diff.inputs[0])
        link(inp.outputs[2], diff.inputs[1])
        clamp = new('ShaderNodeMath', -395, -435)
        clamp.operation = 'MAXIMUM'
        clamp.inputs[1].default_value = 0
        link(diff.outputs[0], clamp.inputs[0])
        link(clamp.outputs[0], config.inputs[0])
    else:
        link(inp.outputs[2], config.inputs[0])
    link(inp.outputs[4], config.inputs[1])
    link(inp.outputs[5], config.inputs[2])
    node = bpy.qcycles_nodes.new(tree, KEY, 'replay' if replay else 'step')
    node.location = (140, 180)
    node.label = 'SPlisHSPlasH · WCSPH'
    node.width = 220
    node.inputs['Bindings'].default_value = 'v@sph_velocity,f@sph_density,f@sph_wall,v@sph_accel,f@sph_interval'
    for item in ('Reference', 'Bindings', 'Selection'):
        node.inputs[item].hide = True
    link(packed, node.inputs[0])
    link(config.outputs[0], node.inputs['Offset'])
    delete = new('GeometryNodeDeleteGeometry', 425, 175, '移除边界点')
    delete.domain = 'POINT'
    link(node.outputs[0], delete.inputs[0])
    link(attr('sph_wall', 'FLOAT', 155, -120), delete.inputs['Selection'])
    clean = new('GeometryNodeRemoveAttribute', 630, 200)
    clean.inputs['Name'].default_value = 'sph_wall'
    link(delete.outputs[0], clean.inputs[0])
    result = store(clean.outputs[0], 'velocity', 'FLOAT_VECTOR',
                   attr('sph_velocity', 'FLOAT_VECTOR', 630, -90), 850, 200)
    result = store(result, 'density', 'FLOAT', attr('sph_density', 'FLOAT', 860, -135), 1060, 200)
    for i, name in enumerate(('sph_accel', 'sph_velocity', 'sph_density', 'sph_interval')):
        remove = new('GeometryNodeRemoveAttribute', 1280 + i*190, 200)
        remove.inputs['Name'].default_value = name
        link(result, remove.inputs[0])
        result = remove.outputs[0]
    dest.location = (2290, 160)
    link(result, dest.inputs[0])
    cloud = new('GeometryNodeMeshToPoints', 2030, 50)
    cloud.mode = 'VERTICES'
    link(result, cloud.inputs['Mesh'])
    link(inp.outputs[4], cloud.inputs['Radius'])
    link(cloud.outputs[0], dest.inputs[1])
    link(attr('velocity', 'FLOAT_VECTOR', 2030, -205), dest.inputs[2])
    link(attr('density', 'FLOAT', 2030, -410), dest.inputs[3])
    return tree


def add_solver(tree, scene, replay=False):
    inner = group_for(scene, replay)
    group = tree.nodes.new('GeometryNodeGroup')
    group.node_tree = inner
    group.width = 230
    group.label = 'SPH · 起始帧回放' if replay else 'SPH · 单步流体'
    return group


class QXSPH_OT_add(bpy.types.Operator):
    bl_idname = 'node.qx_sph_add'
    bl_label = '添加 SPH 流体'
    bl_options = {'REGISTER', 'UNDO'}
    replay: BoolProperty(name='从起始帧回放', default=False)

    @classmethod
    def poll(cls, ctx):
        space = ctx.space_data
        return (space and space.type == 'NODE_EDITOR' and space.tree_type == 'GeometryNodeTree'
                and space.edit_tree is not None and space.edit_tree.is_editable)

    def execute(self, ctx):
        tree = ctx.space_data.edit_tree
        group = add_solver(tree, ctx.scene, self.replay)
        for n in tree.nodes:
            n.select = n == group
        tree.nodes.active = group
        group.location = ctx.space_data.cursor_location
        return {'FINISHED'}


def menu(self, ctx):
    if QXSPH_OT_add.poll(ctx):
        self.layout.separator()
        for replay, label in ((False, 'SPH · 单步流体'), (True, 'SPH · 起始帧回放')):
            self.layout.operator('node.qx_sph_add', text=label).replay = replay


def register():
    if 'simulation_zone_v1' not in bpy.qcycles_nodes.FEATURES:
        raise RuntimeError('需要带原生模拟区支持的 QCycles SDK')
    bpy.qcycles_nodes.register_node_module(__package__, __file__)
    bpy.utils.register_class(QXSPH_OT_add)
    bpy.types.NODE_MT_add.append(menu)


def unregister():
    bpy.types.NODE_MT_add.remove(menu)
    bpy.utils.unregister_class(QXSPH_OT_add)
    bpy.qcycles_nodes.unregister_node_module(__package__)
