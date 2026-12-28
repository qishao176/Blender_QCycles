# SPDX-License-Identifier: GPL-2.0-or-later
"""A native-socket vector modifier stack. All evaluation is in the Worker."""
from math import radians

import bpy
from bpy.props import EnumProperty, IntProperty

from . import motion
from .shapes import active_shape, size, usable

# Slot identities never change. They correspond to A..H in the saved socket
# schema, not the 1..8 display positions that change on reorder.
SLOTS = 'ABCDEFGH'
FIELDS = ('op', 'order', 'count', 'x', 'y', 'turn', 'scale_x', 'scale_y', 'pivot_x',
          'pivot_y', 'offset', 'amount', 'seed', 'time', 'start', 'end')
AFFINE = (('x', '位移 X'), ('y', '位移 Y'), ('turn', '旋转'), ('scale_x', '缩放 X'),
          ('scale_y', '缩放 Y'), ('pivot_x', '轴心 X'), ('pivot_y', '轴心 Y'))
LIMITS = (('start', '起点'), ('end', '终点'), ('offset', '偏移（圈）'))
# Position + 1 is the wire code. Defaults are set once on Add, never on draw.
MODIFIERS = {
    'REPEAT': ('矢量重复器', '对控制点和手柄逐份变换。数量取最近整数，含原件',
               (('count', '复制数'), ('offset', '副本偏移'), *AFFINE, ('amount', '线宽倍数')),
               {'count': 3, 'amount': 1}),
    'TRANSFORM': ('变换', '先在轴心处缩放并旋转，再平移。可用负缩放镜像',
                  AFFINE, {'turn': radians(15)}),
    'ROUND': ('圆角', '为直线段相接的顶点建立贝塞尔圆角', (('amount', '半径（像素）'),), {'amount': 12}),
    'PUCKER': ('收缩与膨胀', '向样条中心收缩顶点并向外扩展手柄，负值反向',
               (('amount', '收缩（%）'),), {'amount': 20}),
    'TWIST': ('扭转', '按各控制点距样条中心的距离逐渐旋转', (('turn', '扭转角度'),), {'turn': radians(60)}),
    'ZIGZAG': ('锯齿', '沿每段贝塞尔曲线生成起伏的折线',
               (('amount', '高度（像素）'), ('count', '每段峰数')), {'amount': 8, 'count': 3}),
    'WIGGLE': ('抖动', '按顶点和种子产生稳定抖动。可连接场景时间的秒输出',
               (('amount', '幅度（像素）'), ('seed', '种子'), ('time', '时间')), {'amount': 10}),
    'TRIM': ('逐条裁切', '每条样条按自己的弧长同时裁切，部分保留的轮廓为开放路径',
             LIMITS, {'end': .75}),
    'SEQUENCE': ('依次裁切', '按当前样条与副本的顺序串联计长，依次绘出',
                 LIMITS, {'end': .75}),
    'REVERSE': ('反转方向', '交换路径方向与左右手柄，闭合路径保留起点', (), {}),
    'WIDTH': ('顶点宽度', '按顶点顺序插值两端倍数，乘到已有半径上',
              (('start', '首点宽度倍数'), ('end', '末点宽度倍数')), {'start': 1, 'end': .1}),
}
KINDS = tuple(MODIFIERS)
ACTIONS = {
    'NEW': ('从曲线创建矢量栈', '共享原始曲线与前七项输入的连线，独立绘制。原有连线保留'),
    'ADD': ('添加修改器', '追加一个矢量操作'),
    'UP': ('上移', '在上一层之前执行。保留动画和连线'),
    'DOWN': ('下移', '在下一层之后执行。保留动画和连线'),
    'TOGGLE': ('启用或停用', '不影响本层动画和连线'),
    'REMOVE': ('移除', '移出当前执行顺序。带有动画或连线的槽会保留，可稍后恢复'),
    'RESTORE': ('恢复', '把保留的层追加到末尾，沿用其动画和连线'),
    'FREE': ('释放', '清理已不含动画和连线的保留槽'),
    'FILL': ('切换填充规则', '非零环绕会合并同向重叠轮廓。奇偶填充将重叠区域镂空'),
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
            raise ValueError('修饰器类型或顺序无效，请检查隐藏的控制插槽')
        if kind:
            item = (i, KINDS[abs(int(kind))-1], kind > 0)
            if order:
                active_slots.append((int(order), item))
            else:
                saved.append(item)
    active_slots.sort()
    if any(rank != i+1 for i, (rank, _) in enumerate(active_slots)):
        raise ValueError('矢量栈顺序不连续，请检查隐藏的控制插槽')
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
        raise ValueError('请选择可编辑的矢量操作栈')
    if active(node.id_data) != node:
        raise ValueError('请选中矢量操作栈')
    tracks = _tracks(node.id_data)
    if action == 'FILL':
        fill = node.inputs[-1]
        if _bound(fill, tracks):
            raise ValueError('填充规则已有连线或动画，请先解除绑定')
        fill.default_value = float(fill.default_value < .5)
        return
    items, detached = layers(node)
    if any(_bound(socket(node, i, f), tracks) for i in range(len(SLOTS)) for f in ('op', 'order')):
        raise ValueError('请先移除控制插槽上的连线或动画，修改器参数可单独打帧')

    def in_use(i):
        return any(_bound(socket(node, i, f), tracks) for f in FIELDS[2:])

    order = [i for i, _, _ in items]
    reserved = [i for i, _, _ in detached]
    if action == 'ADD':
        slot = next((i for i in range(len(SLOTS)) if i not in order and i not in reserved and not in_use(i)), None)
        if slot is None:
            raise ValueError('8 个槽都已使用或有绑定，请先移除或释放一层')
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
            raise ValueError('这个槽已不在保留列表中')
        if action == 'RESTORE':
            order.append(slot)
        else:
            if in_use(slot):
                raise ValueError('仍有连线或动画，请先恢复此层并清除绑定')
            socket(node, slot, 'op').default_value = 0
            for field in FIELDS[2:]:
                socket(node, slot, field).hide = True
    else:
        if slot not in order:
            raise ValueError('这个修改器已被移除')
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
                raise ValueError('已到达矢量栈的边界')
            order[index], order[other] = order[other], order[index]
        else:
            raise ValueError('未知的矢量栈操作')
    for rank, i in enumerate(order, 1):
        socket(node, i, 'order').default_value = rank
    node.id_data.update_tag()
    return slot


class NODE_OT_mg_stack(bpy.types.Operator):
    """管理矢量修改器，按面板从上到下的顺序处理原始曲线"""
    bl_idname = 'node.mg_stack'
    bl_label = '编辑矢量栈'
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
                self.report({'INFO'}, '共享原始曲线，选中矢量栈可在 N 面板添加修改器')
            else:
                n = active(tree)
                edit(n, self.action, self.slot, self.kind, max(4., round(min(size(ctx.scene))*.15)))
                if self.action == 'REMOVE' and socket(n, self.slot, 'op').default_value:
                    self.report({'INFO'}, '已移出矢量栈，动画与连线仍保留，可在下方恢复')
            return {'FINISHED'}
        except (ValueError, RuntimeError, TypeError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}


class NODE_MT_mg_stack_add(bpy.types.Menu):
    bl_idname = 'NODE_MT_mg_stack_add'
    bl_label = '添加矢量修改器'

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
            button(layout, 'NEW', text='从原始曲线创建矢量栈', icon='MODIFIER')
        return
    try:
        items, detached = layers(n)
    except ValueError as exc:
        layout.label(text=str(exc), icon='ERROR')
        return
    row = layout.row(align=True)
    row.label(text='矢量栈  %d / %d' % (len(items), len(SLOTS)), icon='MODIFIER')
    row.menu('NODE_MT_mg_stack_add', text='添加', icon='ADD')
    nz = n.inputs[-1].default_value >= .5
    button(layout, 'FILL', text='填充 · 非零环绕' if nz else '填充 · 奇偶', icon='SHADING_SOLID')
    if not items:
        layout.label(text='添加修改器后从上到下依次生效', icon='INFO')
    for rank, (i, kind, enabled) in enumerate(items):
        title, _, fields, _ = MODIFIERS[kind]
        header, body = layout.panel('mg_stack_slot_' + SLOTS[i], default_closed=False)
        row = header.row(align=True)
        row.label(text=SLOTS[i]+' · '+title)
        button(row, 'TOGGLE', i, icon='HIDE_OFF' if enabled else 'HIDE_ON')
        button(row, 'UP', i, icon='TRIA_UP', enabled=rank > 0)
        button(row, 'DOWN', i, icon='TRIA_DOWN', enabled=rank+1 < len(items))
        button(row, 'REMOVE', i, icon='X')
        if not body:
            continue
        if kind in {'TRIM', 'SEQUENCE'}:
            body.label(text='部分裁切后仅保留开放描边')
        elif kind == 'REPEAT':
            body.label(text='含原件，缩放与线宽倍数须为正')
        elif kind == 'REVERSE':
            body.label(text='闭合路径保留首点')
        elif kind == 'WIGGLE':
            body.label(text='时间可接场景秒数')
        col = body.column(align=True)
        col.active = enabled
        for field, name in fields:
            s = socket(n, i, field)
            row = col.row(align=True)
            if s.is_linked:
                row.label(text=name+' · 已连接', icon='LINKED')
            else:
                row.prop(s, 'default_value', text=name)
                row.prop(s, 'hide', text='', toggle=True, invert_checkbox=True, icon='NODE')
    if detached:
        box = layout.box()
        box.label(text='已保留动画或连线，仍占用槽位', icon='INFO')
        for i, kind, _ in detached:
            row = box.row(align=True)
            row.label(text=SLOTS[i]+' · '+MODIFIERS[kind][0])
            button(row, 'RESTORE', i, text='恢复')
            button(row, 'FREE', i, text='释放')


classes = NODE_OT_mg_stack, NODE_MT_mg_stack_add
