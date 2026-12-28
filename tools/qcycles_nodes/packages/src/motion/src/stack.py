# SPDX-License-Identifier: GPL-2.0-or-later
"""A native-socket vector modifier stack. All evaluation is in the Worker."""
from math import radians

import bpy
from .i18n import tr
from bpy.props import EnumProperty, IntProperty

from . import motion
from .shapes import active_shape, size, usable

# Slot identities never change. They correspond to A..H in the saved socket
# schema, not the 1..8 display positions that change on reorder.
SLOTS = 'ABCDEFGH'
FIELDS = ('op', 'order', 'count', 'x', 'y', 'turn', 'scale_x', 'scale_y', 'pivot_x',
          'pivot_y', 'offset', 'amount', 'seed', 'time', 'start', 'end')
AFFINE = (('x', 'Offset X'), ('y', 'Offset Y'), ('turn', 'Rotation'), ('scale_x', 'Scale X'),
          ('scale_y', 'Scale Y'), ('pivot_x', 'Pivot X'), ('pivot_y', 'Pivot Y'))
LIMITS = (('start', 'Start'), ('end', 'End'), ('offset', 'Offset (Turns)'))
# Position + 1 is the wire code. Defaults are set once on Add, never on draw.
MODIFIERS = {
    'REPEAT': ('Vector Repeater', 'Transform knots and handles for each copy. Count rounds to the nearest integer and includes the original',
               (('count', 'Copies'), ('offset', 'Copy Offset'), *AFFINE, ('amount', 'Width Factor')),
               {'count': 3, 'amount': 1}),
    'TRANSFORM': ('Transform', 'Scale and rotate around the pivot before translating. Negative scale mirrors the shape',
                  AFFINE, {'turn': radians(15)}),
    'ROUND': ('Round', 'Round corners between straight segments with Bezier arcs', (('amount', 'Radius (px)'),), {'amount': 12}),
    'PUCKER': ('Pucker and Bloat', 'Pull points inward and expand handles. Negative values reverse the effect',
               (('amount', 'Pucker (%)'),), {'amount': 20}),
    'TWIST': ('Twist', 'Rotate points by distance from the spline center', (('turn', 'Twist Angle'),), {'turn': radians(60)}),
    'ZIGZAG': ('Zig Zag', 'Generate ridges along each Bezier segment',
               (('amount', 'Height (px)'), ('count', 'Ridges per Segment')), {'amount': 8, 'count': 3}),
    'WIGGLE': ('Wiggle', 'Stable per-point noise. Connect Scene Time in seconds for animation',
               (('amount', 'Amount (px)'), ('seed', 'Seed'), ('time', 'Time')), {'amount': 10}),
    'TRIM': ('Trim Together', 'Trim each spline by its own length. Partial paths stay open',
             LIMITS, {'end': .75}),
    'SEQUENCE': ('Trim in Sequence', 'Trim over the combined length of splines and copies in order',
                 LIMITS, {'end': .75}),
    'REVERSE': ('Reverse Direction', 'Swap the path direction and handles while preserving the first point of closed paths', (), {}),
    'WIDTH': ('Point Width', 'Interpolate the two factors along the points and multiply their existing radii',
              (('start', 'Start Width Factor'), ('end', 'End Width Factor')), {'start': 1, 'end': .1}),
}
KINDS = tuple(MODIFIERS)
ACTIONS = {
    'NEW': ('Vector Stack from Curve', 'Share the curve and first seven inputs on a new branch. Keep existing links'),
    'ADD': ('Add Modifier', 'Append a vector operation'),
    'UP': ('Move Up', 'Run before the previous layer and keep animation and links'),
    'DOWN': ('Move Down', 'Run after the next layer and keep animation and links'),
    'TOGGLE': ('Toggle Modifier', 'Preserve layer animation and links'),
    'REMOVE': ('Remove', 'Remove from the stack. Slots with animation or links can be restored'),
    'RESTORE': ('Restore', 'Append this layer with its animation and links'),
    'FREE': ('Release', 'Free an unused slot without animation or links'),
    'FILL': ('Toggle Fill Rule', 'Nonzero merges overlapping contours of the same winding. Even-odd cuts holes in overlaps'),
}


def active(tree):
    n = active_shape(tree)
    if n and n.select and n.get('qx_effect') == 'vector_stack' and len(n.inputs) == 8 + len(SLOTS)*len(FIELDS):
        return n


def socket(node, slot, field):
    return node.inputs[7 + slot * len(FIELDS) + FIELDS.index(field)]


def layers(node):
    """Return (ordered active slots, reserved slots). Never mutate RNA on draw."""
    active_slots, saved = [], []
    for i in range(len(SLOTS)):
        kind = socket(node, i, 'op').default_value
        order = socket(node, i, 'order').default_value
        if (not kind.is_integer() or abs(kind) > len(KINDS) or not order.is_integer()
                or not 0 <= order <= len(SLOTS) or (order and not kind)):
            raise ValueError(tr('Invalid modifier type or order. Check hidden control sockets'))
        if kind:
            item = (i, KINDS[abs(int(kind))-1], kind > 0)
            if order:
                active_slots.append((int(order), item))
            else:
                saved.append(item)
    active_slots.sort()
    if any(rank != i+1 for i, (rank, _) in enumerate(active_slots)):
        raise ValueError(tr('Stack order has gaps. Check hidden control sockets'))
    return [item for _, item in active_slots], saved


def _tracks(tree):
    """Collect bound curves for the current action slot and NLA strip slots."""
    ad = tree.animation_data
    if not ad:
        return set()
    paths = {fc.data_path for fc in ad.drivers}

    def collect(owner):
        if not owner.action or not owner.action_slot:
            return
        for layer in owner.action.layers:
            for strip in layer.strips:
                bag = strip.channelbag(owner.action_slot)
                if bag:
                    paths.update(fc.data_path for fc in bag.fcurves)

    def walk(strips):
        for strip in strips:
            if strip.type == 'META':
                walk(strip.strips)
            elif strip.type == 'CLIP':
                collect(strip)

    collect(ad)
    for track in ad.nla_tracks:
        walk(track.strips)
    return paths


def _bound(s, tracks):
    return s.is_linked or s.path_from_id('default_value') in tracks


def new_stack(tree, scene):
    return motion.curve_branch(tree, scene, 'vector_stack')


def edit(node, action, slot=0, kind='REPEAT', step=60.):
    """Edit order separately from socket identity. Never delete animation data."""
    if not bpy.qcycles_nodes.is_trusted() or not node or not node.id_data.is_editable:
        raise ValueError(tr('Select an editable Vector Stack'))
    if active(node.id_data) != node:
        raise ValueError(tr('Select a Vector Stack'))
    tracks = _tracks(node.id_data)
    if action == 'FILL':
        fill = node.inputs[-1]
        if _bound(fill, tracks):
            raise ValueError(tr('Remove links or animation from Fill Rule first'))
        fill.default_value = float(fill.default_value < .5)
        return
    items, detached = layers(node)
    if any(_bound(socket(node, i, f), tracks) for i in range(len(SLOTS)) for f in ('op', 'order')):
        raise ValueError(tr('Disconnect or unkey control sockets first. Modifier settings can be keyed separately'))

    def in_use(i):
        return any(_bound(socket(node, i, f), tracks) for f in FIELDS[2:])

    order = [i for i, _, _ in items]
    reserved = [i for i, _, _ in detached]
    if action == 'ADD':
        slot = next((i for i in range(len(SLOTS)) if i not in order and i not in reserved and not in_use(i)), None)
        if slot is None:
            raise ValueError(tr('All eight slots are occupied. Remove or release a layer'))
        initial = dict(MODIFIERS[kind][3])
        if kind == 'REPEAT':
            initial['x'] = step
        for field in FIELDS[2:]:
            s = socket(node, slot, field)
            s.default_value = initial.get(field, 1. if field in {'scale_x', 'scale_y', 'end'} else 0.)
            s.hide = True
        socket(node, slot, 'op').default_value = KINDS.index(kind) + 1
        order.append(slot)
    elif action in {'FREE', 'RESTORE'}:
        if slot not in reserved:
            raise ValueError(tr('This slot is no longer reserved'))
        if action == 'RESTORE':
            order.append(slot)
        else:
            if in_use(slot):
                raise ValueError(tr('Restore the layer and remove animation or links first'))
            socket(node, slot, 'op').default_value = 0
            for field in FIELDS[2:]:
                socket(node, slot, field).hide = True
    else:
        if slot not in order:
            raise ValueError(tr('This modifier was removed'))
        index = order.index(slot)
        op = socket(node, slot, 'op')
        if action == 'TOGGLE':
            op.default_value *= -1
        elif action == 'REMOVE':
            order.pop(index)
            socket(node, slot, 'order').default_value = 0
            if not in_use(slot):
                op.default_value = 0
                for field in FIELDS[2:]:
                    socket(node, slot, field).hide = True
        elif action in {'UP', 'DOWN'}:
            other = index + (-1 if action == 'UP' else 1)
            if not 0 <= other < len(order):
                raise ValueError(tr('Cannot move past the end of the stack'))
            order[index], order[other] = order[other], order[index]
        else:
            raise ValueError(tr('Unknown vector stack operation'))
    for rank, i in enumerate(order, 1):
        socket(node, i, 'order').default_value = rank
    node.id_data.update_tag()
    return slot


class NODE_OT_mg_stack(bpy.types.Operator):
    """Apply vector modifiers to the original curve from top to bottom"""
    bl_idname = 'node.mg_stack'
    bl_label = 'Edit Vector Stack'
    bl_options = {'UNDO'}

    action: EnumProperty(items=[(k, *v) for k, v in ACTIONS.items()], options={'SKIP_SAVE'})
    kind: EnumProperty(items=[(k, *v[:2]) for k, v in MODIFIERS.items()], options={'SKIP_SAVE'})
    slot: IntProperty(default=0, min=0, max=len(SLOTS)-1, options={'SKIP_SAVE'})

    @classmethod
    def description(cls, ctx, props):
        if props.action == 'ADD':
            return MODIFIERS[props.kind][1]
        return ACTIONS[props.action][1]

    @classmethod
    def poll(cls, ctx):
        tree = motion.target(ctx)
        return bool(tree and active_shape(tree) and tree.nodes.active.select)

    def execute(self, ctx):
        tree = motion.target(ctx)
        try:
            if self.action == 'NEW':
                new_stack(tree, ctx.scene)
                self.report({'INFO'}, tr('Curve linked. Select the stack and press N to add modifiers'))
            else:
                n = active(tree)
                edit(n, self.action, self.slot, self.kind, max(4., round(min(size(ctx.scene))*.15)))
                if self.action == 'REMOVE' and socket(n, self.slot, 'op').default_value:
                    self.report({'INFO'}, tr('Layer removed. Its links and animation are available to restore below'))
            return {'FINISHED'}
        except (ValueError, RuntimeError, TypeError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}


class NODE_MT_mg_stack_add(bpy.types.Menu):
    bl_idname = 'NODE_MT_mg_stack_add'
    bl_label = 'Add Vector Modifier'

    def draw(self, ctx):
        for kind, (label, *_) in MODIFIERS.items():
            if kind in {'ROUND', 'TRIM'}:
                self.layout.separator()
            op = self.layout.operator('node.mg_stack', text=label)
            op.action, op.kind = 'ADD', kind


def button(layout, action, slot=0, *, text='', icon='NONE', enabled=True):
    row = layout.row(align=True)
    row.enabled = enabled
    op = row.operator('node.mg_stack', text=text, icon=icon)
    op.action, op.slot = action, slot


def tools(layout, tree):
    n = active_shape(tree)
    if not n or not n.select:
        return
    if not active(tree):
        if usable(n.curve):
            button(layout, 'NEW', text='Vector Stack from Original Curve', icon='MODIFIER')
        return
    try:
        items, detached = layers(n)
    except ValueError as exc:
        layout.label(text=str(exc), icon='ERROR')
        return
    row = layout.row(align=True)
    row.label(text=tr('Vector Stack  %d / %d') % (len(items), len(SLOTS)), icon='MODIFIER')
    row.menu('NODE_MT_mg_stack_add', text='Add', icon='ADD')
    nz = n.inputs[-1].default_value >= .5
    button(layout, 'FILL', text='Fill · Nonzero' if nz else 'Fill · Even-Odd', icon='SHADING_SOLID')
    if not items:
        layout.label(text='Modifiers run from top to bottom', icon='INFO')
    for rank, (i, kind, enabled) in enumerate(items):
        title, _, fields, _ = MODIFIERS[kind]
        header, body = layout.panel('mg_stack_slot_' + SLOTS[i], default_closed=False)
        row = header.row(align=True)
        row.label(text=SLOTS[i]+' · '+tr(title))
        button(row, 'TOGGLE', i, icon='HIDE_OFF' if enabled else 'HIDE_ON')
        button(row, 'UP', i, icon='TRIA_UP', enabled=rank > 0)
        button(row, 'DOWN', i, icon='TRIA_DOWN', enabled=rank+1 < len(items))
        button(row, 'REMOVE', i, icon='X')
        if not body:
            continue
        if kind in {'TRIM', 'SEQUENCE'}:
            body.label(text='Partial trims produce open strokes')
        elif kind == 'REPEAT':
            body.label(text='Includes original. Scale and width must be positive')
        elif kind == 'REVERSE':
            body.label(text='Closed paths keep the first point')
        elif kind == 'WIGGLE':
            body.label(text='Connect scene seconds to Time')
        col = body.column(align=True)
        col.active = enabled
        for field, name in fields:
            s = socket(n, i, field)
            row = col.row(align=True)
            if s.is_linked:
                row.label(text=tr(name)+tr(' · Linked'), icon='LINKED')
            else:
                row.prop(s, 'default_value', text=name)
                row.prop(s, 'hide', text='', toggle=True, invert_checkbox=True, icon='NODE')
    if detached:
        box = layout.box()
        box.label(text='Reserved slots with links or animation', icon='INFO')
        for i, kind, _ in detached:
            row = box.row(align=True)
            row.label(text=SLOTS[i]+' · '+tr(MODIFIERS[kind][0]))
            button(row, 'RESTORE', i, text='Restore')
            button(row, 'FREE', i, text='Release')


classes = NODE_OT_mg_stack, NODE_MT_mg_stack_add
