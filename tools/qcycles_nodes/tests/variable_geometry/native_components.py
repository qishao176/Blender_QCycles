# SPDX-License-Identifier: GPL-2.0-or-later
"""Check native curve/instance edits through the existing ordered POINTS protocol."""
from pathlib import Path

import bpy
from mathutils import Vector


CURVE = 'Bezier Controls'
INSTANCES = 'Sparse Instances'
KEYS = (103, -7, 16777219, 16777218, 6)
DELTAS = ((.1, .2, .3), (-.4, .5, .1), (.25, .125, -.5), (.6, -.1, .2), (.5, -.5, .9))
PICK = (1, 4)
EPS = 2e-6


def link_object(name, data):
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def mesh_object(name, pts, faces=()):
    data = bpy.data.meshes.new(name)
    data.from_pydata(pts, [], faces)
    data.update()
    return link_object(name, data)


def make_curve():
    data = bpy.data.curves.new(CURVE, 'CURVE')
    data.dimensions = '3D'
    for closed, points in (
        (False, ((-3, 1, 0), (-2, 2, .1), (-1, 1, 0), (0, 2, -.25))),
        (True, ((1, 1, 0), (2, 2, .25), (3, 1, 0))),
    ):
        sp = data.splines.new('BEZIER')
        sp.use_cyclic_u = closed
        sp.bezier_points.add(len(points) - 1)
        for i, (p, co) in enumerate(zip(sp.bezier_points, points)):
            p.handle_left_type = p.handle_right_type = 'AUTO' if closed else 'FREE'
            p.co = co
            p.radius = .25 * (1 + i)
            p.tilt = .1 * (i + 1)
            if not closed:
                p.handle_left = Vector(co) + Vector((-.2, -.3, .1))
                p.handle_right = Vector(co) + Vector((.4, .1, .2))
    return link_object(CURVE, data)


def select_rows(obj, selection):
    for i, row in enumerate(obj.data.attributes['active'].data):
        row.value = i in selection
    obj.data.update()


def make_instances():
    pts = [(i - 2, -1, .1*i) for i in range(5)]
    obj = mesh_object(INSTANCES, pts)
    attrs = obj.data.attributes
    attrs.new('ctrl_id', 'INT', 'POINT').data.foreach_set('value', KEYS)
    attrs.new('displace', 'FLOAT_VECTOR', 'POINT').data.foreach_set(
        'vector', [v for delta in DELTAS for v in delta])
    attrs.new('active', 'BOOLEAN', 'POINT')
    select_rows(obj, PICK)
    sources = []
    for name, n in (('Triangle', 3), ('Quad', 4)):
        vertices = ((-.3, -.3, 0), (.3, -.3, 0), (.3, .3, 0), (-.3, .3, 0))
        ob = mesh_object(name, vertices[:n], [list(range(n))])
        # Object Info uses ORIGINAL space. Keep originals away from the scatter.
        ob.location = (n - 3.5, -3, 0)
        sources.append(ob)
    return obj, sources


class Graph:
    """Two native modifier graphs. Only the small displacement operation is external."""
    def __init__(self, obj):
        tree = bpy.data.node_groups.new(obj.name, 'GeometryNodeTree')
        for direction in ('INPUT', 'OUTPUT'):
            tree.interface.new_socket(name='Geometry', in_out=direction, socket_type='NodeSocketGeometry')
        obj.modifiers.new(obj.name, 'NODES').node_group = tree
        self.tree = tree
        self.link = tree.links.new
        self.source = self.node('NodeGroupInput', -9, 3).outputs[0]
        self.dest = self.node('NodeGroupOutput', 6, 3).inputs[0]
        self.index = self.node('GeometryNodeInputIndex', -9, -1).outputs[0]
        self.position = self.node('GeometryNodeInputPosition', -9, 0).outputs[0]

    def node(self, kind, x, y, label='', **opts):
        node = self.tree.nodes.new(kind)
        node.location = (x * 225, y * 210)
        node.width = 175
        if label:
            node.label = label
        for k, v in opts.items():
            setattr(node, k, v)
        return node

    def named(self, name, kind, x, y):
        node = self.node('GeometryNodeInputNamedAttribute', x, y, data_type=kind)
        node.inputs['Name'].default_value = name
        return node.outputs[0]

    def sample(self, src, index, value, kind, x, y, label):
        node = self.node('GeometryNodeSampleIndex', x, y, label,
                         domain='POINT', data_type=kind, clamp=False)
        self.link(src, node.inputs['Geometry'])
        self.link(index, node.inputs['Index'])
        self.link(value, node.inputs['Value'])
        return node.outputs[0]

    def curve_offsets(self):
        cp = self.node('GeometryNodeCurveOfPoint', -9, -2)
        combine = self.node('ShaderNodeCombineXYZ', -8, -2)
        self.link(cp.outputs['Index in Curve'], combine.inputs['X'])
        combine.inputs['Y'].default_value = 1
        self.link(cp.outputs['Curve Index'], combine.inputs['Z'])
        return combine.outputs[0]

    def curve_input(self):
        # Sample actual control points across splines. Evaluated curve samples
        # would have the wrong count and lose the correspondence to handles.
        size = self.node('GeometryNodeAttributeDomainSize', -7, 2, component='CURVE')
        self.link(self.source, size.inputs[0])
        pos = self.sample(self.source, self.index, self.position, 'FLOAT_VECTOR',
                          -7, 0, 'Control positions')
        points = self.node('GeometryNodePoints', -6, 2)
        self.link(size.outputs['Point Count'], points.inputs['Count'])
        self.link(pos, points.inputs['Position'])
        delta = self.sample(self.source, self.index, self.curve_offsets(), 'FLOAT_VECTOR',
                            -6, -2, 'Spline-local offsets')
        src = points.outputs[0]
        for i, (name, kind, val) in enumerate((
            ('ctrl_id', 'INT', self.index), ('displace', 'FLOAT_VECTOR', delta),
        )):
            store = self.node('GeometryNodeStoreNamedAttribute', -5 + i, 2,
                              data_type=kind, domain='POINT')
            self.link(src, store.inputs[0])
            store.inputs['Name'].default_value = name
            self.link(val, store.inputs['Value'])
            src = store.outputs[0]
        self.original = self.source
        self.compact = src
        self.rank = self.key = self.index
        self.selection = None

    def instance_input(self, objects):
        join = self.node('GeometryNodeJoinGeometry', -8, -2)
        for i, obj in enumerate(objects):
            info = self.node('GeometryNodeObjectInfo', -9, -2 - i*2)
            info.inputs['Object'].default_value = obj
            info.inputs['As Instance'].default_value = True
            self.link(info.outputs['Geometry'], join.inputs[0])
        scatter = self.node('GeometryNodeInstanceOnPoints', -7, 3)
        self.link(self.source, scatter.inputs['Points'])
        self.link(join.outputs[0], scatter.inputs['Instance'])
        scatter.inputs['Pick Instance'].default_value = True
        self.link(self.index, scatter.inputs['Instance Index'])
        scatter.inputs['Rotation'].default_value = (.1, -.2, .45)
        scatter.inputs['Scale'].default_value = (1, 1.25, .8)
        scale = self.node('GeometryNodeScaleInstances', -6, 3, 'Include shear')
        self.link(scatter.outputs[0], scale.inputs[0])
        scale.inputs['Scale'].default_value = (1.25, .75, 1)
        scale.inputs['Local Space'].default_value = False
        self.original = scale.outputs[0]
        self.selection = self.named('active', 'BOOLEAN', -6, 0)
        select = self.node('GeometryNodeInstancesToPoints', -4, 2, 'Selected origins only')
        self.link(self.original, select.inputs[0])
        self.link(self.selection, select.inputs['Selection'])
        self.compact = select.outputs[0]
        rank = self.node('GeometryNodeAccumulateField', -4, -1, 'Compact row',
                         data_type='INT', domain='INSTANCE')
        self.link(self.selection, rank.inputs['Value'])
        self.rank = rank.outputs['Trailing']
        self.key = self.named('ctrl_id', 'INT', -4, -3)

    def finish(self, api, key):
        node = api.new(self.tree, key, 'point_move')
        node.location = (-225, 420)
        node.label = 'Ordered POINTS'
        self.link(self.compact, node.inputs[0])
        self.gain = node.inputs[1]
        self.gain.default_value = 0
        pos = self.sample(node.outputs[0], self.rank, self.position, 'FLOAT_VECTOR', 1, 2, 'New position')
        returned = self.named('ctrl_id', 'INT', 0, -2)
        ids = self.sample(node.outputs[0], self.rank, returned, 'INT', 1, 0, 'Returned ID')
        eq = self.node('FunctionNodeCompare', 2, 0, 'Same row ID', data_type='INT', operation='EQUAL')
        for name, field in (('A', self.key), ('B', ids)):
            self.link(field, next(s for s in eq.inputs if s.enabled and s.name == name))
        valid = eq.outputs[0]
        if self.selection is not None:
            both = self.node('FunctionNodeBooleanMath', 3, 0, operation='AND')
            self.link(self.selection, both.inputs[0])
            self.link(valid, both.inputs[1])
            valid = both.outputs[0]
        write = self.node('GeometryNodeSetPosition', 4, 3, 'Keep native geometry')
        self.link(self.original, write.inputs['Geometry'])
        self.link(pos, write.inputs['Position'])
        self.link(valid, write.inputs['Selection'])
        self.result = write.outputs[0]
        self.link(self.result, self.dest)


def geometry(obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    return obj.evaluated_get(depsgraph).evaluated_geometry()


def values(attrs, name):
    return tuple(row.value for row in attrs[name].data)


def curve_snapshot(obj):
    geo = geometry(obj)
    curves = geo.curves
    assert curves is not None, geo
    attrs = curves.attributes
    result = {name: values(attrs, name) for name in (
        'curve_type', 'cyclic', 'radius', 'tilt', 'handle_type_left', 'handle_type_right')}
    result['offsets'] = tuple(v.value for v in curves.curve_offset_data)
    for name in ('position', 'handle_left', 'handle_right'):
        result[name] = tuple(x.vector.copy() for x in attrs[name].data)
    return result


def instance_snapshot(obj):
    geo = geometry(obj)
    assert geo.mesh is None or not len(geo.mesh.vertices), geo
    cloud = geo.instances_pointcloud()
    assert cloud is not None, geo
    attrs = cloud.attributes
    assert values(attrs, 'ctrl_id') == KEYS
    refs = geo.instance_references()
    names = tuple(ref.original.name if isinstance(ref, bpy.types.Object) else None for ref in refs)
    handles = values(attrs, '.reference_index')
    assert {names[h] for h in handles} == {'Triangle', 'Quad'}, (names, handles)
    mats = tuple(row.value.copy() for row in attrs['instance_transform'].data)
    assert len(mats) == len(KEYS)
    return names, handles, mats


def check_instances(base, current, selected, gain):
    assert current[:2] == base[:2]
    for i, (a, b) in enumerate(zip(base[2], current[2])):
        # Non-orthogonal columns ensure this covers shear, not just TRS.
        assert abs(a.col[0].dot(a.col[1])) > .01
        assert all(a[r][c] == b[r][c] for r in range(4) for c in range(4) if c < 3 or r == 3)
        if i in selected:
            expected = a.translation + Vector(DELTAS[i])*gain
            assert (b.translation - expected).length < EPS, (i, b.translation, expected)
        else:
            assert tuple(a.translation) == tuple(b.translation)


def check_curve(base, current, gain, expected):
    assert base['offsets'] == (0, 4, 7) and base['cyclic'] == (False, True)
    for name in base:
        if name not in ('position', 'handle_left', 'handle_right'):
            assert base[name] == current[name] == expected[name], name
            continue
        for i, (src, actual, ref) in enumerate(zip(base[name], current[name], expected[name])):
            assert (actual - ref).length < EPS, (name, i, actual, ref)
            # The original Set Position recomputes AUTO handles from neighbours.
            if i < 4 or name == 'position':
                target = src + Vector((i if i < 4 else i - 4, 1, int(i >= 4)))*gain
                assert (actual - target).length < EPS, (name, i, actual, target)


def check_transfer(api, key, before, count):
    state = api.status(key)
    requests = state['requests'] - before['requests']
    received = state['input_bytes_total'] - before['input_bytes_total']
    transferred = state['output_bytes_total'] - before['output_bytes_total']
    assert state['message'].endswith(' OK'), state
    assert (requests, transferred) == (1, 24 + 16 * count), (requests, transferred, state)
    # Four 72-byte descriptors, one constant gain, and two vec3s + one int per point.
    assert received == 4 * 72 + 4 + count * 28, (received, state)
    print('PASS ordered POINTS', count, 'rows, request/reply bytes', received, transferred, flush=True)


def native_preview(obj, key):
    """Replace the temporary test Worker with the equivalent native displacement."""
    mod = obj.modifiers[0]
    tree = mod.node_group
    old = next(node for node in tree.nodes if node.get('qx_package') == key)
    source = old.inputs[0].links[0].from_socket
    gain = old.inputs[1].default_value
    targets = [link.to_socket for link in old.outputs[0].links]
    tree.nodes.remove(old)
    attr = tree.nodes.new('GeometryNodeInputNamedAttribute')
    attr.location = (-675, 110)
    attr.data_type = 'FLOAT_VECTOR'
    attr.inputs['Name'].default_value = 'displace'
    scale = tree.nodes.new('ShaderNodeVectorMath')
    scale.location = (-450, 110)
    scale.operation = 'SCALE'
    scale.label = 'Gain'
    socket = tree.interface.new_socket(name='Gain', in_out='INPUT', socket_type='NodeSocketFloat')
    socket.default_value = gain
    getattr(mod.properties.inputs, socket.identifier).value = gain
    group_in = next(n for n in tree.nodes if n.type == 'GROUP_INPUT')
    tree.links.new(group_in.outputs['Gain'], scale.inputs['Scale'])
    move = tree.nodes.new('GeometryNodeSetPosition')
    move.label = 'Native POINTS reference'
    move.location = (-225, 420)
    tree.links.new(attr.outputs[0], scale.inputs[0])
    tree.links.new(scale.outputs[0], move.inputs['Offset'])
    tree.links.new(source, move.inputs[0])
    for socket in targets:
        tree.links.new(move.outputs[0], socket)
    for node in tree.nodes:
        node.select = False
    scale.select = True
    tree.nodes.active = scale


def run(api, key, example):
    scene = bpy.context.scene
    scene.frame_set(1)
    curve = make_curve()
    graph = Graph(curve)
    graph.curve_input()
    graph.finish(api, key)
    # Direct reference skips POINTS entirely, including the Sample Index field.
    ref = link_object('Native Curve Reference', curve.data)
    direct = Graph(ref)
    scale = direct.node('ShaderNodeVectorMath', -6, 0, operation='SCALE')
    direct.link(direct.curve_offsets(), scale.inputs[0])
    native = direct.node('GeometryNodeSetPosition', -3, 3)
    direct.link(direct.source, native.inputs[0])
    direct.link(scale.outputs[0], native.inputs['Offset'])
    direct.link(native.outputs[0], direct.dest)
    scale.inputs['Scale'].default_value = 0
    base = curve_snapshot(ref)
    for gain in (.25, -.375, .125):
        before = api.status(key)
        graph.gain.default_value = scale.inputs['Scale'].default_value = gain
        expected = curve_snapshot(ref)
        check_curve(base, curve_snapshot(curve), gain, expected)
        check_transfer(api, key, before, 7)
    # Editing one original auto point must affect the current frame including
    # both neighbouring handles. Revert before writing either example.
    point = curve.data.splines[1].bezier_points[1]
    original_co = point.co.copy()
    for delta in (Vector((.5, -.25, .75)), Vector((0, 0, 0))):
        point.co = original_co + delta
        curve.data.update_tag()
        scale.inputs['Scale'].default_value = 0
        edited = curve_snapshot(ref)
        assert (edited['position'][5] - base['position'][5] - delta).length < EPS
        scale.inputs['Scale'].default_value = .125
        check_curve(edited, curve_snapshot(curve), .125, curve_snapshot(ref))
    assert tuple(curve.data.splines[0].bezier_points[1].co[:2]) == (-2, 2)
    print('PASS two Bezier splines, open FREE and cyclic AUTO, handles, radii and tilt', flush=True)
    bpy.data.objects.remove(ref, do_unlink=True)
    bpy.data.node_groups.remove(direct.tree)

    obj, sources = make_instances()
    inst = Graph(obj)
    inst.instance_input(sources)
    inst.finish(api, key)
    inst.link(inst.original, inst.dest)
    original = instance_snapshot(obj)
    inst.link(inst.result, inst.dest)
    for pick, gain in ((PICK, 1), ((0, 2, 3), -.5), ((), .25), (tuple(range(5)), .5), (PICK, 1)):
        before = api.status(key)
        select_rows(obj, pick)
        inst.gain.default_value = gain
        check_instances(original, instance_snapshot(obj), pick, gain)
        check_transfer(api, key, before, len(pick))
    print('PASS sparse edits, negative and large integer IDs, two live object references, shear, no realization',
          flush=True)

    # Repeated IDs in the *selected* set make the correspondence ambiguous.
    ids = obj.data.attributes['ctrl_id'].data
    ids[4].value = KEYS[1]
    obj.data.update()
    rejected = geometry(obj)
    assert 'DUPLICATE_CONTROL_ID' in api.status(key)['message'], api.status(key)
    assert rejected.mesh and len(rejected.mesh.vertices) == 5 and rejected.instances_pointcloud() is None
    del rejected
    ids[4].value = KEYS[4]
    obj.data.update()
    check_instances(original, instance_snapshot(obj), PICK, 1)
    print('PASS duplicate ID rejected without partial writes, next evaluation recovered', flush=True)

    directory = Path(example) if example else Path.cwd()
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    for native_only in (False, True):
        if native_only:
            for name in (CURVE, INSTANCES):
                native_preview(bpy.context.scene.objects[name], key)
        path = directory / ('Native Components.blend' if native_only else 'Worker Components.blend')
        assert bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=True) == {'FINISHED'}
        before = api.status(key)['requests']
        assert bpy.ops.wm.open_mainfile(filepath=str(path), use_scripts=False, load_ui=False) == {'FINISHED'}
        scene = bpy.context.scene
        for name in (CURVE, INSTANCES):
            tree = scene.objects[name].modifiers[0].node_group
            assert all(n.bl_idname != 'GeometryNodeRealizeInstances' for n in tree.nodes)
            assert sum(n.get('qx_package') == key for n in tree.nodes) == int(not native_only)
        for frame in (1, 3, 2, 1):
            scene.frame_set(frame)
            check_instances(original, instance_snapshot(scene.objects[INSTANCES]), PICK, 1)
            check_curve(base, curve_snapshot(scene.objects[CURVE]), .125, expected)
        requests = api.status(key)['requests'] - before
        assert (requests == 0 if native_only else requests >= 2), requests
        if native_only:
            # The native reference has a modifier control and no extension requirement.
            mod = scene.objects[INSTANCES].modifiers[0]
            control = mod.node_group.interface.items_tree['Gain']
            prop = getattr(mod.properties.inputs, control.identifier)
            assert prop.value == 1
            prop.value = -.5
            check_instances(original, instance_snapshot(scene.objects[INSTANCES]), PICK, -.5)
        print('PASS save and reopen', path.name, 'requests', requests, flush=True)

    # Keep the subsequent packed-render test independent of this scene.
    for name in (CURVE, INSTANCES, 'Triangle', 'Quad'):
        bpy.data.objects.remove(scene.objects[name], do_unlink=True)
    for name in (CURVE, INSTANCES):
        bpy.data.node_groups.remove(bpy.data.node_groups[name])
