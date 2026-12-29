# SPDX-License-Identifier: GPL-3.0-or-later
import bpy

KEY = 'qx_ipc@0.1.0'


def contact(tree, scene):
    g = bpy.data.node_groups.new('IPC · Tetrahedral Contact', 'GeometryNodeTree')
    for name in ('Soft Tetrahedra', 'Fixed Tetrahedra'):
        g.interface.new_socket(name=name, in_out='INPUT', socket_type='NodeSocketGeometry')
    young = g.interface.new_socket(name='Young Modulus', in_out='INPUT', socket_type='NodeSocketFloat')
    young.default_value, young.min_value, young.max_value = 40000., 1000., 1.e8
    young.force_non_field = True
    g.interface.new_socket(name='State', in_out='OUTPUT', socket_type='NodeSocketGeometry')

    def new(kind, x, y=160):
        n = g.nodes.new(kind)
        n.location = (x, y)
        return n

    src, dst = new('NodeGroupInput', -1100), new('NodeGroupOutput', 640)
    link = g.links.new
    state = src.outputs[0]
    for i, key in enumerate(('ipc_rest', 'velocity')):
        store = new('GeometryNodeStoreNamedAttribute', -850+i*230)
        store.domain = 'POINT'
        store.data_type = 'FLOAT_VECTOR'
        store.inputs['Name'].default_value = key
        link(state, store.inputs['Geometry'])
        if i == 0:
            link(new('GeometryNodeInputPosition', -1050, -95).outputs[0], store.inputs['Value'])
        else:
            vel = new('GeometryNodeInputNamedAttribute', -850, -140)
            vel.data_type = 'FLOAT_VECTOR'
            vel.inputs['Name'].default_value = key
            link(vel.outputs[0], store.inputs['Value'])
        state = store.outputs[0]
    a, z = new('GeometryNodeSimulationInput', -350), new('GeometryNodeSimulationOutput', 375)
    a.pair_with_output(z)
    z.state_items[0].name = 'State'
    step = bpy.qcycles_nodes.new(g, KEY, 'step')
    step.location = (0, 170)
    link(state, a.inputs['State'])
    link(a.outputs['State'], step.inputs[0])
    link(src.outputs[1], step.inputs[1])
    link(a.outputs['Delta Time'], step.inputs[2])
    link(src.outputs[2], step.inputs[3])
    link(step.outputs[0], z.inputs['State'])
    link(z.outputs['State'], dst.inputs[0])
    g.asset_mark()
    g.asset_data.description = 'Use 4 successive vertices per closed tetrahedron. Bake this simulation before rendering.'
    node = tree.nodes.new('GeometryNodeGroup')
    node.node_tree = g
    node.width = 240
    return node


def register():
    if not {'variable_mesh_v1', 'simulation_zone_v1'} <= bpy.qcycles_nodes.FEATURES:
        raise RuntimeError('This host needs the variable mesh SDK and native simulation zones')
    bpy.qcycles_nodes.register_node_module(__package__, __file__, menu_groups={'step': contact})


def unregister():
    bpy.qcycles_nodes.unregister_node_module(__package__)
