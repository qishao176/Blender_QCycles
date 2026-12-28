# SPDX-License-Identifier: GPL-2.0-or-later
"""Declarative 3D controls. Only the host resolves and edits original RNA data."""
import math
from types import SimpleNamespace

import bpy
import numpy as np
from mathutils import Vector

from . import qcycles_nodes as api

_VECTOR = {'MOVE', 'BALL'}
_registered = False


def validate(spec):
    check = api._check
    bindings = spec['dynamic_gizmos']
    check(spec.get('tree') == 'GeometryNodeTree' and 'schema' in spec
          and isinstance(bindings, list) and bindings, "geometry gizmos require a geometry schema")
    ports = {p['id']: p['type'] for p in spec['schema']['inputs'] if p['structure'] == 'SINGLE'}
    seen = set()

    def triple(v):
        return (isinstance(v, list) and len(v) == 3
                and all(type(x) in {int, float} and abs(x) <= 1e12 for x in v))

    for h in bindings:
        check(isinstance(h, dict) and {'id', 'style'} <= h.keys()
              and h.keys() <= {'id', 'style', 'input', 'attribute', 'ids', 'mask', 'origin',
                              'axis', 'color', 'size', 'enable'}, "unknown geometry gizmo fields")
        check(api._identifier(h['id']) and h['id'] not in seen, "duplicate or invalid gizmo ID")
        seen.add(h['id'])
        kind = h['style']
        check(isinstance(kind, str) and kind in _VECTOR | {'ARROW', 'DIAL', 'SCALE'}, "gizmo style")
        check(('input' in h) != ('attribute' in h), "one gizmo target required")
        for field in ('input', 'attribute', 'ids', 'mask', 'enable'):
            check(field not in h or api._identifier(h[field]), "invalid gizmo binding")
        if 'input' in h:
            expected = 'NodeSocketVector' if kind in _VECTOR else 'NodeSocketFloat'
            check('ids' not in h and 'mask' not in h and ports.get(h['input']) == expected,
                  "wrong gizmo input type")
        else:
            check('ids' in h and (h['attribute'] != 'position' or kind in _VECTOR),
                  "point gizmos require integer IDs and a matching target")
        check('enable' not in h or ports.get(h['enable']) == 'NodeSocketFloat', "gizmo enable")
        axis = h.get('axis', [0, 0, 1])
        check(triple(axis) and math.hypot(*axis) > 1e-8
              and ('axis' not in h or kind in {'ARROW', 'SCALE'}), "invalid handle axis")
        origin = h.get('origin', [0, 0, 0])
        check(triple(origin) or (api._identifier(origin) and
              ('attribute' in h or ports.get(origin) == 'NodeSocketVector')), "gizmo origin")
        color = h.get('color', [1, 1, 1])
        size = h.get('size', 0.1)
        check(triple(color) and all(0 <= c <= 1 for c in color)
              and type(size) in {int, float} and 1e-7 <= size <= 1e7, "invalid gizmo appearance")


def _editable(data, socket=None):
    anim = data.animation_data
    if not data.is_editable or (anim and anim.nla_tracks):
        return False
    if not anim or not (anim.action or anim.drivers):
        return True
    if socket is None:
        return False
    path = socket.path_from_id('default_value')
    if any(f.data_path == path for f in anim.drivers):
        return False
    if anim.action and anim.action_slot:
        for layer in anim.action.layers:
            for strip in layer.strips:
                bag = strip.channelbag(anim.action_slot)
                if bag and any(f.data_path == path for f in bag.fcurves):
                    return False
    return True


def _column(mesh, name, kind):
    attr = mesh.attributes.get(name)
    if not attr or attr.domain != 'POINT' or attr.data_type != kind or attr.is_internal:
        return None
    vector = kind == 'FLOAT_VECTOR'
    dtype = {'INT': np.int32, 'BOOLEAN': np.bool_}.get(kind, np.float32)
    values = np.empty((len(mesh.vertices), 3) if vector else len(mesh.vertices), dtype=dtype)
    if len(values):
        attr.data.foreach_get('vector' if vector else 'value', values.ravel())
    return values


def _read(obj, node, desc, ports, key):
    vector = desc['style'] in _VECTOR
    origin = desc.get('origin', (0, 0, 0))
    if 'enable' in desc:
        switch = ports[desc['enable']]
        if switch.is_linked or not math.isfinite(switch.default_value) or not switch.default_value:
            return
    if 'attribute' in desc:
        if obj.type != 'MESH':
            return
        mesh = obj.data
        if (mesh.is_editmode or mesh.shape_keys or not _editable(mesh) or mesh.users > 1
                or not len(mesh.vertices)):
            return
        ids = _column(mesh, desc['ids'], 'INT')
        if ids is None or np.unique(ids).size != ids.size:
            return
        values = _column(mesh, desc['attribute'], 'FLOAT_VECTOR' if vector else 'FLOAT')
        if values is None:
            return
        rows = np.arange(len(ids))
        if 'mask' in desc:
            mask = _column(mesh, desc['mask'], 'BOOLEAN')
            if mask is None:
                return
            rows = rows[mask]
        if isinstance(origin, str):
            origin = _column(mesh, origin, 'FLOAT_VECTOR')
            if origin is None:
                return
            origin = origin[rows]
        values = values[rows]
        ids = ids[rows]
        key += (mesh.session_uid,)
    else:
        socket = ports[desc['input']]
        if socket.is_linked or not socket.enabled or not _editable(node.id_data, socket):
            return
        if isinstance(origin, str):
            if ports[origin].is_linked:
                return
            origin = tuple(ports[origin].default_value)
        values = np.asarray([tuple(socket.default_value) if vector else socket.default_value])
        rows = ids = np.array([0])
        key += (socket.as_pointer(),)
    if not len(rows) or not np.isfinite(values).all() or not np.isfinite(origin).all():
        return
    axis = Vector(desc.get('axis', (-1, 0, 0) if desc['style'] == 'SCALE' else (0, 0, 1))).normalized()
    centers = np.broadcast_to(origin, (len(rows), 3)).astype(np.float64, copy=True)
    if vector:
        centers += values
    elif desc['style'] == 'ARROW':
        centers += values[:, None] * np.asarray(axis)
    matrix = obj.matrix_world.copy()
    world = centers @ np.asarray(matrix.to_3x3()).T + np.asarray(matrix.translation)
    if not np.isfinite(world).all() or np.max(np.abs(world)) > 3.40282346e38:
        return
    return SimpleNamespace(key=key, desc=desc, rows=rows, ids=ids, values=values,
                           world=world, matrix=matrix, axis=axis, ports=ports, obj=obj, node=node)


def _streams(context):
    obj = context.active_object
    if not (api.is_trusted() and obj and obj.mode == 'OBJECT' and obj.is_editable
            and not bpy.app.is_job_running('RENDER')):
        return
    if not (obj.visible_get(viewport=context.space_data) and obj.select_get()
            and context.space_data.show_gizmo and context.space_data.show_gizmo_modifier):
        return
    packages = {p['key']: p for p in api._modules.values()}
    for mod in obj.modifiers:
        if mod.type != 'NODES' or not mod.node_group or not mod.show_viewport:
            continue
        tree = mod.node_group
        for node in tree.nodes:
            if (node.bl_idname != 'GeometryNodeQXExternal' or not node.qx_has_schema
                    or node.mute):
                continue
            package = node.get('qx_package')
            if not isinstance(package, str) or package not in packages:
                continue
            spec = next((s for s in packages[package]['nodes'] if s['id'] == node.get('qx_effect')
                         and 'dynamic_gizmos' in s), None)
            if not spec or node.get('qx_schema') != api._schema(spec)[1]:
                continue
            inputs = spec['schema']['inputs']
            if len(inputs) != len(node.inputs):
                continue
            ports = {p['id']: socket for p, socket in zip(inputs, node.inputs)}
            if any(ports[p['id']].identifier != p['id']
                   or not ports[p['id']].bl_idname.startswith(p['type']) for p in inputs):
                continue
            for desc in spec['dynamic_gizmos']:
                key = (obj.session_uid, mod.persistent_uid, tree.session_uid, node.as_pointer(),
                       package, spec['id'], desc['id'])
                stream = _read(obj, node, desc, ports, key)
                if stream:
                    yield stream


def _resolve(context, identity):
    if identity:
        for s in _streams(context):
            if s.key == identity[0]:
                match = np.flatnonzero(s.ids == identity[1])
                if len(match) == 1:
                    return s, int(match[0])
    return None


def _write(s, i, value):
    if not np.isfinite(value).all() or np.max(np.abs(value)) > 3.40282346e38:
        return
    if 'attribute' in s.desc:
        mesh = s.obj.data
        target = mesh.attributes[s.desc['attribute']].data[int(s.rows[i])]
        if s.desc['style'] in _VECTOR:
            target.vector = value
        else:
            target.value = float(value)
        mesh.update()
    else:
        target = s.ports[s.desc['input']]
        target.default_value = value if s.desc['style'] in _VECTOR else float(value)
    s.obj.update_tag()


class _Binding:
    """A native target holds only identity and numeric snapshots, never owners or sockets."""

    def __init__(self, identity, part):
        self.identity = identity
        self.part = part
        self.initial = None
        self.offset = None

    def get(self):
        return self.offset

    def set(self, value):
        target = _resolve(bpy.context, self.identity)
        if not target:
            return
        s, i = target
        if not np.array_equal(self.last, s.values[i]):
            return
        if self.part == 'MOVE':
            delta = Vector(value) - Vector(self.start)
            result = self.initial + np.asarray(self.inverse @ delta)
        elif self.part in {'X', 'Y', 'Z'}:
            result = self.initial.copy()
            result['XYZ'.index(self.part)] += float(value) / self.factor
        elif self.part == 'DIAL':
            result = float(value)
        else:
            result = self.initial + float(value) / self.factor
        _write(s, i, result)
        # Read back any native clamping and float32 rounding. Never keep a
        # reference to the underlying RNA collection through undo or a file load.
        self.last = np.asarray(_value(s, i)).copy()
        self.offset = tuple(value) if self.part == 'MOVE' else float(value)

    def sync(self, widget, s, i, context):
        if widget.is_modal:
            return
        center = Vector(s.world[i])
        if self.part == 'MOVE':
            start = tuple(center)
            self.inverse = s.matrix.to_3x3().inverted_safe()
        elif self.part == 'DIAL':
            start = float(s.values[i])
            basis = context.region_data.view_rotation.to_matrix().to_4x4()
            basis.translation = center
            widget.matrix_basis = basis
        else:
            start = 0.0
            if self.part in {'X', 'Y', 'Z'}:
                axis = Vector(tuple(float('XYZ'.index(self.part) == j) for j in range(3)))
            else:
                axis = s.axis
            direction = s.matrix.to_3x3() @ axis
            self.factor = max(direction.length, 1e-8)
            basis = direction.to_track_quat('Z', 'Y').to_matrix().to_4x4()
            basis.translation = center
            widget.matrix_basis = basis
        self.initial = self.last = s.values[i].copy()
        self.start = start
        if self.offset != start:
            self.offset = start
            widget.target_set_handler('offset', get=self.get, set=self.set)


def _value(s, i):
    if 'attribute' in s.desc:
        data = s.obj.data.attributes[s.desc['attribute']].data[int(s.rows[i])]
        return tuple(data.vector) if s.desc['style'] in _VECTOR else data.value
    default = s.ports[s.desc['input']].default_value
    return tuple(default) if s.desc['style'] in _VECTOR else default


def _new_widget(group, context, desc, part):
    theme = context.preferences.themes[0].user_interface
    axis_colors = {'X': theme.axis_x, 'Y': theme.axis_y, 'Z': theme.axis_z}
    size = desc.get('size', 1.0)
    if part == 'MOVE':
        widget = group.gizmos.new('GIZMO_GT_move_3d')
        widget.draw_options = {'ALIGN_VIEW', 'FILL_SELECT'}
        widget.use_snap = True
        size *= .18 if desc['style'] == 'BALL' else 1.0
    elif part == 'DIAL':
        widget = group.gizmos.new('GIZMO_GT_dial_3d')
        widget.draw_options = {'ANGLE_START_Y', 'ANGLE_VALUE'}
        widget.wrap_angle = False
        widget.use_draw_value = True
    else:
        widget = group.gizmos.new('GIZMO_GT_arrow_3d')
        widget.draw_style = 'BOX' if part == 'SCALE' else 'NORMAL'
        if part in axis_colors or part == 'SCALE':
            widget.matrix_offset.translation.z = .3
            widget.use_draw_offset_scale = True
            widget.length = .7
    widget.scale_basis = size / context.preferences.system.ui_scale
    widget.color = axis_colors.get(part, desc.get('color', (.88, .88, .88)))
    widget.color_highlight = tuple(min(1., c * 1.35 + .1) for c in widget.color)
    widget.alpha = .85
    widget.alpha_highlight = 1.0
    widget.line_width = 2
    widget.use_undo = True
    widget.use_draw_modal = True
    return widget


class QX_GGT_dynamic(bpy.types.GizmoGroup):
    bl_idname = 'QX_GGT_dynamic'
    bl_label = 'QCycles Gizmos'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'3D', 'PERSISTENT', 'SHOW_MODAL_ALL', 'SCALE'}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return bool(obj and obj.mode == 'OBJECT' and api.is_trusted() and
                    any(m.type == 'NODES' for m in obj.modifiers) and
                    any('dynamic_gizmos' in s for p in api._modules.values() for s in p['nodes']))

    def setup(self, context):
        self.widgets = {}
        self.positions = {}

    def draw_prepare(self, context):
        # Resolve point arrays once per binding. Let Blender own drawing,
        # selection, snapping, cursor changes, modal lifetime and undo.
        previous = self.widgets
        current = {}
        positions = {}
        for s in _streams(context):
            if abs(s.matrix.to_3x3().determinant()) < 1e-15:
                continue
            style = s.desc['style']
            parts = ('MOVE', 'X', 'Y', 'Z') if style == 'BALL' else (style,)
            dirty = None
            if style == 'MOVE':
                # Compare an entire point set at once. Unchanged native targets
                # need no RNA writes, even while Blender is orbiting the view.
                old = self.positions.get(s.key)
                if old and old[0] == s.matrix and np.array_equal(old[1], s.ids):
                    dirty = (s.world != old[2]).any(axis=1) | (s.values != old[3]).any(axis=1)
                positions[s.key] = s.matrix, s.ids, s.world, s.values
            for i, uid in enumerate(s.ids):
                identity = (s.key, int(uid))
                for part in parts:
                    key = identity, part
                    item = previous.pop(key, None)
                    if item and dirty is not None and not dirty[i]:
                        current[key] = item
                        continue
                    if not item:
                        item = _new_widget(self, context, s.desc, part), _Binding(identity, part)
                    widget, binding = item
                    binding.sync(widget, s, i, context)
                    if widget.is_modal:
                        positions.pop(s.key, None)
                    current[key] = item
        for key, item in previous.items():
            widget, binding = item
            if widget.is_modal:
                current[key] = item
            else:
                self.gizmos.remove(widget)
        self.widgets = current
        self.positions = positions


def ensure_registered():
    global _registered
    if _registered or bpy.app.background:
        return
    bpy.utils.register_class(QX_GGT_dynamic)
    _registered = True
