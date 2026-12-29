# SPDX-License-Identifier: GPL-2.0-or-later
"""Check the SDK against Blender's own Grid to Points, including an active tile."""


def _graph(tree, kind, tile):
    create, link = tree.nodes.new, tree.links.new
    topo = create('GeometryNodeCubeGridTopology')
    topo.inputs['Bounds Min'].default_value = (-2, 1, 0.5)
    topo.inputs['Bounds Max'].default_value = (4, 5, 1.5)
    for axis, size in zip('XYZ', (8, 8, 8) if tile else (3, 4, 2)):
        topo.inputs['Resolution ' + axis].default_value = size
    if not tile:
        topo.inputs['Min X'].default_value = -5
    field = create('GeometryNodeFieldToGrid')
    field.data_type = 'BOOLEAN'
    field.grid_items.new(kind, 'Samples')
    link(topo.outputs['Topology'], field.inputs['Topology'])
    if tile or kind in ('INT', 'BOOLEAN'):
        field.inputs['Samples'].default_value = {
            'FLOAT': 1.25, 'VECTOR': (-2, 0.25, 3), 'INT': 16777219, 'BOOLEAN': False}[kind]
    else:
        xyz = create('GeometryNodeInputPosition').outputs[0]
        if kind == 'FLOAT':
            separate = create('ShaderNodeSeparateXYZ')
            link(xyz, separate.inputs[0])
            xyz = separate.outputs['X']
        link(xyz, field.inputs['Samples'])
    if tile:
        prune = create('GeometryNodeGridPrune')
        prune.data_type = kind
        prune.inputs['Mode'].default_value = 'Threshold'
        link(field.outputs['Samples'], prune.inputs['Grid'])
        src = prune.outputs['Grid']
    else:
        src = field.outputs['Samples']
    dst = _readback(tree, kind)
    link(src, dst)
    return src, dst


def _readback(tree, kind):
    create, link = tree.nodes.new, tree.links.new
    points = create('GeometryNodeGridToPoints')
    points.data_type = kind
    attr = create('GeometryNodeStoreNamedAttribute')
    attr.data_type = 'FLOAT_VECTOR' if kind == 'VECTOR' else kind
    attr.inputs['Name'].default_value = 'cell'
    link(points.outputs['Points'], attr.inputs['Geometry'])
    link(points.outputs['Value'], attr.inputs['Value'])
    mesh = create('GeometryNodePointsToVertices')
    link(attr.outputs['Geometry'], mesh.inputs['Points'])
    dest = next(n for n in tree.nodes if n.type == 'GROUP_OUTPUT').inputs[0]
    link(mesh.outputs[0], dest)
    return points.inputs['Grid']


def _rows(mesh, kind):
    values = mesh.attributes['cell'].data
    return sorted((tuple(v.co), tuple(x.vector) if kind == 'VECTOR' else (x.value,))
                  for v, x in zip(mesh.vertices, values))


def _named_grid(tree, kind, src):
    store = tree.nodes.new('GeometryNodeStoreNamedGrid')
    store.data_type = 'VECTOR_FLOAT' if kind == 'VECTOR' else kind
    store.inputs['Name'].default_value = 'samples'
    tree.links.new(src, store.inputs['Grid'])
    read = tree.nodes.new('GeometryNodeGetNamedGrid')
    read.data_type = kind
    read.inputs['Name'].default_value = 'samples'
    tree.links.new(store.outputs['Volume'], read.inputs['Volume'])
    return read.outputs['Grid']


def _check_creation(api, key, geometry, evaluated, bpy, kind, volume):
    ob, unused, _ = geometry()
    tree = ob.modifiers[0].node_group
    tree.nodes.remove(unused)
    effect = ('volume_' if volume else 'create_') + ('bool' if kind == 'BOOLEAN' else kind.lower())
    node = api.new(tree, key, effect)
    src = node.outputs[0]
    if volume:
        assert src.bl_idname == 'NodeSocketGeometry'
        read = tree.nodes.new('GeometryNodeGetNamedGrid')
        read.data_type = kind
        read.inputs['Name'].default_value = 'density'
        read.inputs['Remove'].default_value = False
        tree.links.new(src, read.inputs['Volume'])
        src = read.outputs['Grid']
    tree.links.new(src, _readback(tree, kind))

    def check(count):
        node.inputs[0].default_value = count
        node.inputs[1].default_value = 0
        result = evaluated(ob)
        assert api.status(key)['message'].endswith(' OK'), api.status(key)
        assert len(result.vertices) == count, (effect, count, api.status(key))
        if count:
            expected = []
            for i in range(count):
                position = (0.5 * (1 - i), 0.5 * (i % 3), -1.0)
                value = {'FLOAT': (i - 1.0,), 'VECTOR': (i - 1.0, i - 0.5, float(i)),
                         'INT': (16777219 + i,), 'BOOLEAN': (bool(i % 2),)}[kind]
                expected.append((position, value))
            assert _rows(result, kind) == sorted(expected), (effect, count)

    for count in (3, 0, 9, 2):
        check(count)
    errors = {1: 'DUPLICATE_GRID_INDEX', 2: 'INVALID_GRID_INDEX',
              3: 'INVALID_GRID_INDEX', 4: 'INVALID_GRID_INDEX', 6: 'GRID_BUDGET_EXCEEDED'}
    if kind != 'INT':
        errors[5] = 'INVALID_GRID_BOOLEAN' if kind == 'BOOLEAN' else 'NON_FINITE_GRID_VALUE'
    for fault, reason in errors.items():
        node.inputs[1].default_value = fault
        result = evaluated(ob)
        status = api.status(key)
        assert 'source_tag' in result.attributes, (effect, fault, status)
        assert reason in status['message'] and not status['pid'], (effect, fault, status)
        check(3)
    mesh = ob.data
    bpy.data.objects.remove(ob, do_unlink=True)
    bpy.data.node_groups.remove(tree)
    bpy.data.meshes.remove(mesh)
    print('PASS native sparse creation', effect, 'empty, transform, faults and recovery', flush=True)


def test(api, KEY, geometry, evaluated, bpy):
    assert 'sparse_grid_values_v1' in api.FEATURES
    for kind in ('FLOAT', 'VECTOR', 'INT', 'BOOLEAN'):
        for volume in (False, True):
            _check_creation(api, KEY, geometry, evaluated, bpy, kind, volume)
        for tile in (False, True):
            ob, unused, _ = geometry()
            tree = ob.modifiers[0].node_group
            tree.nodes.remove(unused)
            src, dst = _graph(tree, kind, tile)
            reference = _rows(evaluated(ob), kind)
            assert len(reference) == (1 if tile else 24), (kind, tile, reference[:3])
            node = api.new(tree, KEY, 'grid_' + ('bool' if kind == 'BOOLEAN' else kind.lower()))
            tree.links.new(_named_grid(tree, kind, src), node.inputs[0])
            tree.links.new(_named_grid(tree, kind, node.outputs[0]), dst)
            for gain in (2, 1, -1, 1, -2, 2, -3, 1):
                node.inputs[1].default_value = gain
                result = evaluated(ob)
                status = api.status(KEY)
                if gain < 0 and not (kind == 'INT' and gain == -1):
                    assert 'source_tag' in result.attributes, (kind, gain, status)
                    reason = 'GRID_TOPOLOGY_CHANGED'
                    if gain == -1:
                        reason = 'INVALID_GRID_BOOLEAN' if kind == 'BOOLEAN' else 'NON_FINITE_GRID_VALUE'
                    assert reason in status['message'] and not status['pid'], (kind, gain, status)
                else:
                    assert status['message'].endswith(' OK'), status
                    expected = [(pos, tuple((x != (gain == 2)) if kind == 'BOOLEAN' else gain * x
                                            for x in val)) for pos, val in reference]
                    assert _rows(result, kind) == expected, (kind, gain, status)
            empty = tree.nodes.new('GeometryNodeGridDeactivateVoxels')
            empty.data_type = kind
            tree.links.new(src, empty.inputs['Grid'])
            tree.links.new(empty.outputs['Grid'], node.inputs[0])
            assert not evaluated(ob).vertices, api.status(KEY)
            assert api.status(KEY)['message'].endswith(' OK'), api.status(KEY)
            tree.links.new(src, dst)
            assert _rows(evaluated(ob), kind) == reference
            mesh = ob.data
            bpy.data.objects.remove(ob, do_unlink=True)
            bpy.data.node_groups.remove(tree)
            bpy.data.meshes.remove(mesh)
            print('PASS native Grid', kind, 'tile' if tile else 'voxels',
                  'values, transform, empty, faults and recovery', flush=True)
