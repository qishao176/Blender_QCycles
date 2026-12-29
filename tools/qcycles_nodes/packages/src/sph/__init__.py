# SPDX-License-Identifier: GPL-3.0-or-later
import bpy

KEY = 'qx_sph@0.1.0'


def group_for(scene, replay):
    title = 'SPH · 起始帧回放' if replay else 'SPH · 单步流体'
    tree = bpy.data.node_groups.new('.' + title, 'GeometryNodeTree')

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


def add_flow(tree, scene):
    """The simulation stores particles only. Each modifier owns its own native bake."""
    g = bpy.data.node_groups.new("SPH · Flow", 'GeometryNodeTree')
    def port(label, kind, value=None, out=False):
        p = g.interface.new_socket(name=label, socket_type='NodeSocket' + kind,
                                   in_out='OUTPUT' if out else 'INPUT')
        if value is not None:
            p.default_value = value
            if kind == "Float":
                p.force_non_field = True
        return p
    port("Initial Particles", "Geometry")
    port("Emitter per Frame", "Geometry").description = "New points, with velocity in local units per second"
    port("Collision Samples", "Geometry").description = "Surface points at most two radii apart"
    port("Acceleration", "Vector", (0, 0, -9.81))
    port("Radius", "Float", .025).min_value = .005
    port("Drain Below Z", "Float", -2.)
    port("Particles", "Geometry", out=True)
    port("Point Cloud", "Geometry", out=True)
    def new(kind, x, y, label=''):
        node = g.nodes.new(kind)
        node.location = x, y
        node.label = label
        return node
    link = g.links.new
    src = new("NodeGroupInput", -1350, 200)
    dst = new("NodeGroupOutput", 1030, 200)
    start = new("GeometryNodeSimulationInput", -1060, 320)
    end = new("GeometryNodeSimulationOutput", 535, 280)
    start.pair_with_output(end)
    end.state_items[0].name = "Geometry"
    link(src.outputs[0], start.inputs["Geometry"])
    time = new("GeometryNodeInputSceneTime", -1300, -170)
    index = new("GeometryNodeInputIndex", -1110, -310)
    base = new("FunctionNodeIntegerMath", -1100, -100, "Frame ID range")
    base.operation = 'MULTIPLY'
    base.inputs[1].default_value = 50000
    link(time.outputs["Frame"], base.inputs[0])
    uid = new("FunctionNodeIntegerMath", -885, -100)
    uid.operation = 'ADD'
    link(base.outputs[0], uid.inputs[0])
    link(index.outputs[0], uid.inputs[1])
    birth = new("GeometryNodeSetID", -665, -40, "Emitter IDs")
    link(src.outputs[1], birth.inputs[0])
    link(uid.outputs[0], birth.inputs["ID"])
    join = new("GeometryNodeJoinGeometry", -460, 260)
    link(start.outputs["Geometry"], join.inputs[0])
    # Native simulation initialization has zero elapsed time. Adding a layer
    # there would produce two coincident layers on the first actual step.
    emit = new("GeometryNodeSwitch", -450, 20, "Emit only on a time step")
    emit.input_type = 'GEOMETRY'
    link(start.outputs["Delta Time"], emit.inputs["Switch"])
    link(birth.outputs[0], emit.inputs["True"])
    link(emit.outputs[0], join.inputs[0])
    step = add_solver(g, scene)
    step.location = -200, 270
    link(join.outputs[0], step.inputs[0])
    link(src.outputs[2], step.inputs[1])
    link(start.outputs["Delta Time"], step.inputs[2])
    link(src.outputs[3], step.inputs[3])
    link(src.outputs[4], step.inputs[4])
    position = new("GeometryNodeInputPosition", -435, -260)
    sep = new("ShaderNodeSeparateXYZ", -220, -260)
    link(position.outputs[0], sep.inputs[0])
    drain = new("FunctionNodeCompare", 25, -180, "Drain")
    drain.data_type = 'FLOAT'
    drain.operation = 'LESS_THAN'
    link(sep.outputs[2], drain.inputs[0])
    link(src.outputs[5], drain.inputs[1])
    delete = new("GeometryNodeDeleteGeometry", 275, 230)
    delete.domain = 'POINT'
    link(step.outputs[0], delete.inputs[0])
    link(drain.outputs[0], delete.inputs["Selection"])
    link(delete.outputs[0], end.inputs["Geometry"])
    link(end.outputs["Geometry"], dst.inputs[0])
    cloud = new("GeometryNodeMeshToPoints", 780, 30)
    cloud.mode = 'VERTICES'
    link(end.outputs["Geometry"], cloud.inputs["Mesh"])
    link(src.outputs[4], cloud.inputs["Radius"])
    link(cloud.outputs[0], dst.inputs[1])
    g.asset_mark()
    g.asset_data.description = "SPH · emitter, sampled collider and drain. Bake particles before rendering."
    group = tree.nodes.new("GeometryNodeGroup")
    group.node_tree = g
    group.width = 225
    return group


def register():
    api = bpy.qcycles_nodes
    if not {'simulation_zone_v1', 'menu_group_v1'} <= api.FEATURES:
        raise RuntimeError('需要带模拟区和节点组菜单支持的 QCycles SDK')
    api.register_node_module(__package__, __file__, menu_groups={
        'flow': add_flow,
        'step': add_solver,
        'replay': lambda tree, scene: add_solver(tree, scene, replay=True),
    })


def unregister():
    bpy.qcycles_nodes.unregister_node_module(__package__)
