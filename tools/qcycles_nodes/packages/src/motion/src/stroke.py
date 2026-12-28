# SPDX-License-Identifier: GPL-2.0-or-later
"""Advanced strokes share a Curve and expose ordinary animatable node sockets."""
import bpy
from bpy.props import EnumProperty, IntProperty

from .motion import curve_branch, target
from .shapes import active_shape, usable

_CAPS = ('平头', '圆头', '方头')
_JOINS = ('斜接', '圆角', '斜角')
_PATTERNS = (
    ('实线', (0, 0, 0, 0, 0, 0)),
    ('虚线', (4, 2, 0, 0, 0, 0)),
    ('点划线', (5, 2, .15, 2, 0, 0)),
    ('双点划线', (5, 2, .15, 2, .15, 2)),
)


def add(tree, scene=None):
    return curve_branch(tree, scene or bpy.context.scene, 'stroke_style')


class NODE_OT_mg_stroke(bpy.types.Operator):
    """共享原始曲线、画布与基本样式，创建独立描边分支，保留已有输出连线"""
    bl_idname = 'node.mg_stroke'
    bl_label = '从原始曲线添加高级描边'
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, ctx):
        tree = target(ctx)
        node = active_shape(tree) if tree else None
        return bool(node and node.select and usable(node.curve))

    def execute(self, ctx):
        try:
            add(target(ctx), ctx.scene)
            return {'FINISHED'}
        except (ValueError, RuntimeError, TypeError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}


class NODE_OT_mg_stroke_style(bpy.types.Operator):
    """将样式写入当前描边节点的输入。虚线预设根据当前线宽设置固定像素值"""
    bl_idname = 'node.mg_stroke_style'
    bl_label = '设置高级描边'
    bl_options = {'UNDO'}

    kind: EnumProperty(items=[('CAP', '端帽', ''), ('JOIN', '连接', ''), ('LINE', '线型', '')])
    index: IntProperty(min=0, max=3)

    @classmethod
    def poll(cls, ctx):
        tree = target(ctx)
        node = active_shape(tree) if tree else None
        return bool(node and node.select and node.get('qx_effect') == 'stroke_style' and len(node.inputs) == 17)

    def execute(self, ctx):
        node = active_shape(target(ctx))
        if self.kind == 'LINE':
            scale = max(1., node.inputs[3].default_value)
            values = [k * scale for k in _PATTERNS[self.index][1]]
            inputs = node.inputs[10:16]
        else:
            if self.index > 2:
                return {'CANCELLED'}
            inputs = [node.inputs[7 if self.kind == 'CAP' else 8]]
            values = [float(self.index)]
        if any(s.is_linked for s in inputs):
            self.report({'WARNING'}, '该样式由上游连线控制')
            return {'CANCELLED'}
        for socket, value in zip(inputs, values):
            socket.default_value = value
        return {'FINISHED'}


def tools(layout, tree):
    n = active_shape(tree)
    if not n or not n.select:
        return
    if n.get('qx_effect') != 'stroke_style':
        if usable(n.curve):
            layout.operator('node.mg_stroke', icon='GREASEPENCIL')
        return
    if len(n.inputs) != 17:
        return
    box = layout.box()
    box.label(text='高级描边', icon='GREASEPENCIL')
    for kind, slot, labels in (('CAP', 7, _CAPS), ('JOIN', 8, _JOINS)):
        socket = n.inputs[slot]
        if socket.is_linked:
            box.label(text=socket.name + ' · 已连接', icon='LINKED')
            continue
        row = box.row(align=True)
        active = int(max(0., min(2., socket.default_value)) + .5)
        for i, label in enumerate(labels):
            op = row.operator('node.mg_stroke_style', text=label, depress=i == active)
            op.kind, op.index = kind, i

    def slider(layout, socket):
        if socket.is_linked:
            layout.label(text=socket.name + ' · 已连接', icon='LINKED')
        else:
            layout.prop(socket, 'default_value', text=socket.name)
    if n.inputs[8].is_linked or n.inputs[8].default_value < .5:
        slider(box, n.inputs[9])
    grid = box.grid_flow(columns=2, row_major=True, even_columns=True, align=True)
    grid.enabled = not any(s.is_linked for s in n.inputs[10:16])
    for i, (label, _) in enumerate(_PATTERNS):
        op = grid.operator('node.mg_stroke_style', text=label)
        op.kind, op.index = 'LINE', i
    for i in (10, 12, 14):
        row = box.row(align=True)
        slider(row, n.inputs[i])
        slider(row, n.inputs[i + 1])
    slider(box, n.inputs[16])


classes = (NODE_OT_mg_stroke, NODE_OT_mg_stroke_style)
