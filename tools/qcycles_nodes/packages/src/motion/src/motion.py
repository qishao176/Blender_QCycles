# SPDX-License-Identifier: GPL-2.0-or-later
"""Animation tools. Build native compositor graphs, never run per-frame Python callbacks."""
import bpy
from .i18n import tr
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty
from .shapes import KEY, active_shape, create, select, size, usable, curve_source, object_for


def target(ctx):
    space = ctx.space_data
    if (space and space.type == 'NODE_EDITOR' and space.tree_type == 'CompositorNodeTree'
            and space.edit_tree and space.edit_tree.is_editable and bpy.qcycles_nodes.is_trusted()):
        return space.edit_tree


def place(tree, source, node):
    x, y = source.location_absolute
    x += source.width+72
    occupied = [n.location_absolute for n in tree.nodes if n != node]
    while any(abs(x-p.x) < 260 and abs(y-p.y) < 530 for p in occupied):
        y -= 560
    node.location = x,y
    node.width = 224


def curve_branch(tree, scene, effect):
    """Share the original curve, including its shape keys, never the rendered pixels."""
    source = active_shape(tree)
    if not source or not source.select or not usable(source.curve):
        raise ValueError(tr('Select a Bezier shape first'))
    if effect not in {'path_fx', 'vector_stack', 'stroke_style'}:
        raise ValueError(tr('Unknown curve effect'))
    selected = [n for n in tree.nodes if n.select]
    node = bpy.qcycles_nodes.new(tree, KEY, effect, initialize_curve=False)
    try:
        place(tree, source, node)
        node.curve = source.curve
        node['motion_preset'] = source.get('motion_preset', 'path')
        if effect == 'vector_stack':
            # Preserve the default even/odd holes of compound shapes.
            node.inputs[-1].default_value = float(sum(s.use_cyclic_u for s in source.curve.splines) < 2)
        # Only the first seven inputs have the same meaning on every path generator.
        count = len(node.inputs) if source.get('qx_effect') == effect == 'path_fx' else 7
        for old, new in zip(source.inputs[:count], node.inputs):
            if old.is_linked:
                tree.links.new(old.links[0].from_socket, new)
            else:
                new.default_value = old.default_value
        select(tree, node)
        # Shift-A source nodes can have a curve but no image domain yet.
        # Supply a canvas on the new branch only. Keep the original graph intact.
        return create(tree, scene, 'path', target=node, preview=False)
    except Exception:
        tree.nodes.remove(node)
        for other in tree.nodes:
            other.select = other in selected
        tree.nodes.active = source
        raise


def add_effect(tree, effect, scene=None):
    if effect == 'path_fx':
        return curve_branch(tree, scene or bpy.context.scene, effect)
    source = tree.nodes.active
    if (effect != 'repeater' or not source or not source.select or not source.outputs
            or source.outputs[0].type != 'RGBA'):
        raise ValueError(tr('Select a node with an image output'))
    node = bpy.qcycles_nodes.new(tree, KEY, effect, initialize_curve=False)
    try:
        place(tree, source, node)
        tree.links.new(source.outputs[0], node.inputs[0])
        select(tree, node)
        return node
    except Exception:
        tree.nodes.remove(node)
        select(tree, source)
        raise


class NODE_OT_mg_effect(bpy.types.Operator):
    """Create a separate effect branch and keep existing output links"""
    bl_idname = 'node.mg_effect'
    bl_label = 'Add Motion Effect'
    bl_options = {'UNDO'}
    effect: EnumProperty(items=[('path_fx','Path Effects','Share the curve and connected inputs'),
                                ('repeater','Repeater','Duplicate the image with incremental transforms')])

    @classmethod
    def poll(cls,ctx):
        return bool(target(ctx))

    def execute(self,ctx):
        try:
            add_effect(target(ctx), self.effect, ctx.scene)
            return {'FINISHED'}
        except (ValueError,RuntimeError) as e:
            self.report({'WARNING'},str(e))
            return {'CANCELLED'}


def _port(group, name, kind='Float', value=None, *, panel=None, limits=None, angle=False, tip=''):
    socket = group.interface.new_socket(name=name, in_out='INPUT', socket_type='NodeSocket' + kind,
                                        parent=panel, description=tip)
    if limits:
        if limits == (0, 1) and kind == 'Float':
            socket.subtype = 'FACTOR'
        socket.min_value, socket.max_value = limits
    if angle:
        socket.subtype = 'ANGLE'
    if value is not None:
        socket.default_value = value
    return socket


def _controls(group, text, capacity, path, unit, selectors, columns, seed):
    """Editable outer controls grouped by task. Glyphs share their native values."""
    def port(name, value=0., kind='Float', **kwargs):
        return _port(group, name, kind, value, panel=section, **kwargs)

    def factor(name, value=1., **kwargs):
        return port(name, value, limits=(0, 1), **kwargs)

    def panel(label):
        return group.interface.new_panel(tr(label), default_closed=True)

    section = None
    port('文字', text, 'String')
    port('字体', None, 'Font')
    port('字号', unit*.14, limits=(1., 4096.))
    port('文字颜色', (1., 1., 1., 1.), 'Color')
    factor('进度', tip='Sets the visible range together with Start')
    section = panel('排版')
    if path:
        port('路径中心', .5)
        port('路径字距', .8/max(1, len(text)-1))
        factor('跟随切线')
    else:
        port('字距', unit*.105)
        port('每行字数', columns, 'Int', limits=(0, capacity), tip='Zero for a single line. Line breaks count character slots')
        port('行距', unit*.18)
        port('行对齐', 0., limits=(-1., 1.), tip='Short last line alignment from -1 (left) to 1 (right)')
    port('位置 X')
    port('位置 Y')
    section = panel('入场与顺序')
    factor('起点', 0.)
    port('过渡字数', 1., limits=(.01, 64.))
    port('反向', False, 'Bool')
    port('随机种子', seed, 'Int', limits=(0, 65535), tip='Zero keeps character order. Positive values shuffle without repeats')
    port('入场水平')
    port('入场高度', -unit*.09)
    port('入场旋转', -.28, angle=True)
    port('入场缩放', .6, limits=(0., 32.))
    for tag in selectors:
        section = panel(tr('Selector ') + tag)
        prefix = tag + ' '
        factor(prefix+'起点', 0.)
        factor(prefix+'终点')
        port(prefix+'偏移', limits=(-1., 1.), tip='Shift the range as a fraction of total length and clip the excess')
        port(prefix+'过渡字数', 1., limits=(.01, 64.))
        port(prefix+'跟随入场', False, 'Bool', tip='Use the order set by Reverse and Random Seed')
        port(prefix+'反选', False, 'Bool')
        factor(prefix+'强度')
        port(prefix+'位移 X')
        port(prefix+'位移 Y')
        port(prefix+'旋转', angle=True)
        port(prefix+'缩放', 1., limits=(0., 32.))
        factor(prefix+'不透明度')
        factor(prefix+'着色', 0., tip='Mix the target RGB independently of opacity')
        port(prefix+'颜色', (1., .32, .04, 1.), 'Color')


_GLYPH_EDITS = ('单字 X', '单字 Y', '单字旋转', '单字缩放', '单字不透明度', '单字着色', '单字颜色')


class _TextGraph:
    """A compact native graph. Place each operation after its rightmost input."""
    def __init__(self, group):
        self.group = group
        self.next_y = {}

    def make(self, kind, *values, label='', compact=True):
        node = self.group.nodes.new(kind)
        x = max((s.node.location.x + 235 for s in values if isinstance(s, bpy.types.NodeSocket)),
                default=0.)
        node.location = (x, self.next_y.get(x, 0.))
        self.next_y[x] = node.location.y - (65 if compact else 430)
        node.hide = compact
        if label:
            node.label = label
        return node

    def bind(self, socket, value):
        if isinstance(value, bpy.types.NodeSocket):
            self.group.links.new(value, socket)
        else:
            socket.default_value = value

    def calc(self, op, a, b=0., *, clamp=False):
        node = self.make('ShaderNodeMath', a, b)
        node.operation = op
        node.use_clamp = clamp
        self.bind(node.inputs[0], a)
        self.bind(node.inputs[1], b)
        return node.outputs[0]

    def mix(self, factor, a, b, *, color=False):
        node = self.make('ShaderNodeMix', factor, a, b)
        if color:
            node.data_type = 'RGBA'
        inputs = [s for s in node.inputs if s.enabled]
        for socket, value in zip(inputs, (factor, a, b)):
            self.bind(socket, value)
        return next(s for s in node.outputs if s.enabled)

    def random_order(self, index, count, seed):
        # A pivot pairs every index i with (pivot-i) mod count. Both ends use
        # the same coin flip, so every round preserves a permutation even when
        # the user edits the length to an odd number between frames.
        calc = self.calc
        last = calc('SUBTRACT', count, 1.)
        rank = index
        for step in range(6):
            pivot = self.make('FunctionNodeRandomValue', last, seed, label='Random Pairing')
            pivot.data_type = 'INT'
            self.bind(pivot.inputs['ID'], 128*step+64)
            self.bind(pivot.inputs['Seed'], seed)
            self.bind(pivot.inputs['Max'], last)
            diff = calc('SUBTRACT', pivot.outputs[0], rank)
            partner = calc('FLOORED_MODULO', diff, count)
            key = calc('ADD', calc('MINIMUM', rank, partner), 128*step)
            swap = self.make('FunctionNodeRandomValue', key, seed, label='Pair Swap')
            swap.data_type = 'BOOLEAN'
            self.bind(swap.inputs['ID'], key)
            self.bind(swap.inputs['Seed'], seed)
            rank = self.mix(swap.outputs[0], rank, partner)
        return self.mix(calc('GREATER_THAN', seed, 0.), index, rank)

    def range(self, rank, last, begin, end, fade):
        calc = self.calc
        feather = calc('MAXIMUM', fade, .01)
        extent = calc('ADD', last, feather)

        def edge(value):
            distance = calc('SUBTRACT', calc('MULTIPLY', value, extent), rank)
            return calc('DIVIDE', distance, feather, clamp=True)
        return calc('SUBTRACT', edge(end), edge(begin), clamp=True)

    def layout(self, c, index, last, path):
        calc = self.calc
        if path:
            pos = calc('SUBTRACT', index, calc('MULTIPLY', last, .5))
            factor = calc('ADD', c['路径中心'], calc('MULTIPLY', pos, c['路径字距']))
            if path.data.splines[0].use_cyclic_u:
                factor = calc('FRACT', factor)
            sample = self.make('CompositorNodeBezierPath', factor, compact=False)
            sample.object = path
            self.bind(sample.inputs['Factor'], factor)
            tangent = self.make('ShaderNodeSeparateXYZ', sample.outputs['Tangent'])
            self.bind(tangent.inputs[0], sample.outputs['Tangent'])
            heading = calc('ARCTAN2', tangent.outputs[1], tangent.outputs[0])
            return sample.outputs['X'], sample.outputs['Y'], calc('MULTIPLY', heading, c['跟随切线'])

        columns = self.mix(calc('GREATER_THAN', c['每行字数'], 0.), 64., c['每行字数'])
        max_col = calc('MINIMUM', last, calc('SUBTRACT', columns, 1.))
        row = calc('FLOOR', calc('DIVIDE', index, columns))
        last_row = calc('FLOOR', calc('DIVIDE', last, columns))
        line_start = calc('MULTIPLY', row, columns)
        row_end = calc('MINIMUM', max_col, calc('SUBTRACT', last, line_start))
        col = calc('SUBTRACT', index, line_start)
        align = calc('MULTIPLY', c['行对齐'], calc('SUBTRACT', max_col, row_end))
        offset = calc('MULTIPLY', .5, calc('SUBTRACT', align, row_end))
        x = calc('MULTIPLY', calc('ADD', col, offset), c['字距'])
        y = calc('MULTIPLY', calc('SUBTRACT', calc('MULTIPLY', last_row, .5), row), c['行距'])
        return x, y, 0.

    def glyph(self, path, selectors, ports):
        group = self.group
        _port(group, '排版与选择器', 'Bundle')
        _port(group, '字符位置', 'Int', 0)
        _port(group, '字符数', 'Int', 1)
        panel = group.interface.new_panel('Glyph Adjustments', default_closed=True)
        for name in _GLYPH_EDITS:
            if name.endswith('颜色'):
                _port(group, name, 'Color', (1., .32, .04, 1.), panel=panel)
            elif name.endswith(('不透明度', '着色')):
                _port(group, name, value=1. if name.endswith('不透明度') else 0., panel=panel, limits=(0, 1))
            elif name.endswith('缩放'):
                _port(group, name, value=1., panel=panel, limits=(0., 32.))
            else:
                _port(group, name, value=0., panel=panel, angle=name.endswith('旋转'))
        for name, kind in (('图像','Color'), ('可见度','Float')):
            group.interface.new_socket(name=name, in_out='OUTPUT', socket_type='NodeSocket'+kind)
        inputs = self.make('NodeGroupInput', compact=False).outputs
        data = self.make('NodeSeparateBundle', inputs['排版与选择器'], label='Layout and Selectors')
        self.bind(data.inputs[0], inputs['排版与选择器'])
        for kind, name in ports:
            data.bundle_items.new(kind, name)
        c = {s.name: s for s in (*inputs, *data.outputs)}
        index = c['字符位置']
        calc, bind = self.calc, self.bind
        count = calc('MAXIMUM', c['字符数'], 1.)
        last = calc('SUBTRACT', count, 1.)
        rank = self.random_order(index, count, c['随机种子'])
        order = self.mix(c['反向'], rank, calc('SUBTRACT', last, rank))
        amount = self.range(order, last, c['起点'], c['进度'], c['过渡字数'])
        rest = calc('SUBTRACT', 1., amount)
        x, y, angle = self.layout(c, index, last, path)

        def adjust(value, delta, weight):
            return calc('ADD', value, calc('MULTIPLY', delta, weight))

        x = adjust(x, c['入场水平'], rest)
        y = adjust(y, c['入场高度'], rest)
        angle = adjust(angle, c['入场旋转'], rest)
        scale = self.mix(rest, 1., c['入场缩放'])
        visible = calc('MULTIPLY', amount, calc('GREATER_THAN', c['字符数'], index))
        color = c['文字颜色']
        for tag in selectors:
            prefix = tag + ' '
            position = self.mix(c[prefix+'跟随入场'], index, order)
            begin = calc('ADD', c[prefix+'起点'], c[prefix+'偏移'])
            end = calc('ADD', c[prefix+'终点'], c[prefix+'偏移'])
            band = self.range(position, last, begin, end, c[prefix+'过渡字数'])
            band = self.mix(c[prefix+'反选'], band, calc('SUBTRACT', 1., band))
            weight = calc('MULTIPLY', band, c[prefix+'强度'], clamp=True)
            x = adjust(x, c[prefix+'位移 X'], weight)
            y = adjust(y, c[prefix+'位移 Y'], weight)
            angle = adjust(angle, c[prefix+'旋转'], weight)
            scale = calc('MULTIPLY', scale, self.mix(weight, 1., c[prefix+'缩放']))
            visible = calc('MULTIPLY', visible, self.mix(weight, 1., c[prefix+'不透明度']))
            tint = calc('MULTIPLY', weight, c[prefix+'着色'])
            color = self.mix(tint, color, c[prefix+'颜色'], color=True)

        x = calc('ADD', calc('ADD', x, c['单字 X']), c['位置 X'])
        y = calc('ADD', calc('ADD', y, c['单字 Y']), c['位置 Y'])
        angle = calc('ADD', angle, c['单字旋转'])
        scale = calc('MULTIPLY', scale, c['单字缩放'])
        visible = calc('MULTIPLY', visible, c['单字不透明度'], clamp=True)
        visible = calc('MULTIPLY', visible, calc('GREATER_THAN', scale, 0.))
        color = self.mix(c['单字着色'], color, c['单字颜色'], color=True)
        premul = self.make('CompositorNodePremulKey', color)
        bind(premul.inputs[0], color)
        char = self.make('FunctionNodeSliceString', index, compact=False)
        bind(char.inputs[0], c['文字'])
        bind(char.inputs[1], index)
        bind(char.inputs[2], 1)
        mask = self.make('CompositorNodeStringToImage', char.outputs[0], compact=False)
        bind(mask.inputs[0], char.outputs[0])
        bind(mask.inputs['Font'], c['字体'])
        bind(mask.inputs['Size'], c['字号'])
        bind(mask.inputs['Wrap'], False)
        ink = self.make('CompositorNodeSetAlpha', premul.outputs[0], mask.outputs[0])
        bind(ink.inputs[0], premul.outputs[0])
        bind(ink.inputs[1], mask.outputs[0])
        values = (ink.outputs[0], x, y, angle, calc('MAXIMUM', scale, .0001))
        transform = self.make('CompositorNodeTransform', *values, compact=False)
        for socket, value in zip(transform.inputs, values):
            bind(socket, value)
        output = self.make('NodeGroupOutput', transform.outputs[0], visible, compact=False)
        bind(output.inputs['图像'], transform.outputs[0])
        bind(output.inputs['可见度'], visible)
        return mask.inputs['Font'].default_value


def title(tree, scene, text, capacity, location, path=None, *, animator_count=2, columns=0, seed=0):
    """Create native groups once. No Python evaluation, handlers or drivers at render time."""
    if not 1 <= len(text) <= capacity <= 64:
        raise ValueError(tr('Use 1 to 64 characters within the slot limit'))
    if path and (not usable(path.data) or len(path.data.splines) != 1):
        raise ValueError(tr('Text on a path requires one 2D Bezier spline'))
    if not 0 <= animator_count <= 3:
        raise ValueError(tr('Use zero to three additional selectors'))
    if path and columns:
        raise ValueError(tr('Text on a path supports a single line'))
    selectors = 'ABC'[:animator_count]
    group = bpy.data.node_groups.new(tr('Text Animator · %d slots') % capacity, 'CompositorNodeTree')
    glyph = wrapper = None
    try:
        glyph = bpy.data.node_groups.new(tr('Glyph · Animation and Style'), 'CompositorNodeTree')
        group.interface.new_socket(name='图像', in_out='OUTPUT', socket_type='NodeSocketColor')
        _controls(group, text, capacity, path, min(size(scene)), selectors, min(capacity, columns), seed)

        def make(kind, x, y):
            node = group.nodes.new(kind)
            node.location = x, y
            return node

        link = group.links.new
        controls = make('NodeGroupInput', -950, 400).outputs
        # One bundle per strip instead of O(slots * controls) links. The bundle
        # contains ordinary native socket values, never Python or scene pointers.
        data = make('NodeCombineBundle', -635, 0)
        data.label = tr('Layout and Selectors')
        ports = [('FLOAT' if s.type == 'VALUE' else s.type, s.name)
                 for s in controls if s.type != 'CUSTOM']
        for kind, name in ports:
            data.bundle_items.new(kind, name)
        for _, name in ports:
            link(controls[name], data.inputs[name])
        font = _TextGraph(glyph).glyph(path, selectors, ports)
        length = make('FunctionNodeStringLength', -560, 400)
        link(controls['文字'], length.inputs[0])
        count = make('FunctionNodeIntegerMath', -340, 400)
        count.operation = 'MINIMUM'
        link(length.outputs[0], count.inputs[0])
        count.inputs[1].default_value = capacity
        base = make('CompositorNodeBlankImage', 100, 400)
        base.inputs['Color'].default_value = (0, 0, 0, 0)
        base.inputs['Size'].default_value = size(scene)
        prev = base.outputs[0]
        for i in range(capacity):
            y = -i * 350
            char = make('CompositorNodeGroup', -240, y)
            char.node_tree = glyph
            char.width = 220
            char.name = char.label = tr('Glyph %02d') % (i+1)
            char['mg_index'] = i+1
            char.hide = True
            char.inputs['字符位置'].default_value = i
            link(count.outputs[0], char.inputs['字符数'])
            link(data.outputs[0], char.inputs['排版与选择器'])
            over = make('CompositorNodeAlphaOver', 100, y)
            link(prev, over.inputs[0])
            link(char.outputs['图像'], over.inputs[1])
            link(char.outputs['可见度'], over.inputs[2])
            prev = over.outputs[0]
        output = make('NodeGroupOutput', 380, 350-capacity*350)
        link(prev, output.inputs[0])
        wrapper = tree.nodes.new('CompositorNodeGroup')
        wrapper.node_tree = group
        wrapper['mg_capacity'] = capacity
        wrapper['mg_slot'] = 1
        wrapper.id_properties_ui('mg_slot').update(min=1, max=capacity, default=1,
                                                    description='Select a character in the original text order')
        wrapper.inputs['字体'].default_value = font
        wrapper.location = location
        wrapper.width = 255
        wrapper.label = group.name
        select(tree, wrapper)
        return wrapper
    except Exception:
        if wrapper:
            tree.nodes.remove(wrapper)
        bpy.data.node_groups.remove(group)
        if glyph:
            bpy.data.node_groups.remove(glyph)
        raise


class NODE_OT_mg_title(bpy.types.Operator):
    """Native compositor group with multiline layout, range selectors and per-character edits"""
    bl_idname = 'node.mg_title'
    bl_label = 'Text Animator'
    bl_options = {'UNDO'}
    follow: BoolProperty(name='Use Selected Curve',default=False,options={'SKIP_SAVE'})
    text: StringProperty(name='Text',default='MOTION',maxlen=64)
    capacity: IntProperty(name='Minimum Slots',min=1,max=64,default=8)
    columns: IntProperty(name='Characters per Line', min=0, max=64, default=0, description='Zero for a single line')
    animators: IntProperty(name='Additional Selectors', min=0, max=3, default=2,
                           description='Each range independently controls position, rotation, scale, opacity and tint')
    seed: IntProperty(name='Random Seed', min=0, max=65535, default=0, description='Zero for sequential entrance')
    animate: BoolProperty(name='Key from Current Frame',default=True)
    duration: IntProperty(name='Entrance Frames',default=36,min=1,max=100000)

    @classmethod
    def poll(cls,ctx):
        return bool(target(ctx))

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        for field in ('text', 'capacity', 'follow'):
            layout.prop(self, field)
        if not self.follow:
            layout.prop(self, 'columns')
        for field in ('animators', 'seed', 'animate'):
            layout.prop(self, field)
        if self.animate:
            layout.prop(self, 'duration')

    def invoke(self,ctx,event):
        return ctx.window_manager.invoke_props_dialog(self,width=340)

    def execute(self,ctx):
        try:
            tree = target(ctx)
            region = next(r for r in ctx.area.regions if r.type == 'WINDOW')
            x,y = region.view2d.region_to_view(region.width//2,region.height//2)
            scale = ctx.preferences.system.ui_scale
            path = None
            if self.follow:
                source, curve = curve_source(tree)
                if not source or not source.select or not usable(curve):
                    raise ValueError(tr('Select a curve node'))
                path = source.object if source.bl_idname == 'CompositorNodeBezierPath' else object_for(ctx.scene,curve)
                if not path:
                    raise ValueError(tr('Create a shared curve object in Motion Graphics'))
            node = title(tree,ctx.scene,self.text,max(len(self.text),self.capacity),
                         (x/scale-125,y/scale+150),path, animator_count=self.animators,
                         columns=0 if path else self.columns, seed=self.seed)
            if path:
                place(tree,source,node)
                node.width = 255
            if self.animate:
                socket = node.inputs['进度']
                for dt,v in ((self.duration,1.),(0,0.)):
                    socket.default_value = v
                    socket.keyframe_insert(data_path='default_value',frame=ctx.scene.frame_current+dt)
            return {'FINISHED'}
        except (ValueError,RuntimeError,TypeError) as e:
            self.report({'WARNING'},str(e))
            return {'CANCELLED'}


def _draw_title(layout, node):
    if not node.node_tree or not isinstance(node.get('mg_slot'), int):
        return

    def field(box, socket, label):
        label = tr(label)
        if socket.is_linked:
            box.label(text=label+tr(' · Linked'), icon='LINKED')
        else:
            row = box.row(align=True)
            row.prop(socket, 'default_value', text=label)
            row.prop_decorator(socket, 'default_value')

    header, body = layout.panel('mg_glyph', default_closed=False)
    header.label(text='Glyph Adjustments', icon='FONT_DATA')
    if body:
        slot = node['mg_slot']
        text = node.inputs['文字']
        row = body.row(align=True)
        row.prop(node, '["mg_slot"]', text='Character Number')
        if not text.is_linked:
            value = text.default_value
            if 1 <= slot <= len(value):
                row.label(text=value[slot-1].strip() or 'Space', translate=False)
            else:
                row.label(text='Empty Slot')
            grid = body.grid_flow(columns=8, row_major=True, even_columns=True, align=True)
            for i, letter in enumerate(value[:min(node['mg_capacity'], 64)], 1):
                button = grid.operator('wm.context_set_int', text=letter.strip() or '·',
                                       translate=False, depress=i == slot)
                button.data_path = 'space_data.edit_tree.nodes.active["mg_slot"]'
                button.value = i
        char = next((item for item in node.node_tree.nodes if item.get('mg_index') == slot), None)
        if char and all(char.inputs.get(k) for k in _GLYPH_EDITS):
            for name in _GLYPH_EDITS:
                field(body, char.inputs[name], name)
            if node.node_tree.users > 1:
                body.label(text='Group instances share glyph adjustments', icon='INFO')
        else:
            body.label(text='Glyph node missing', icon='INFO')
    for tag in 'ABC':
        prefix = tag+' '
        if not node.inputs.get(prefix+'起点'):
            break
        header, body = layout.panel('mg_selector_'+tag, default_closed=True)
        header.label(text=tr('Selector ')+tag)
        if body:
            for socket in node.inputs:
                if socket.name.startswith(prefix):
                    field(body, socket, socket.name[len(prefix):])


def tools(layout,tree):
    box = layout.box()
    box.label(text='Animation and Effects',icon='ANIM')
    row = box.row(align=True)
    row.operator_context = 'INVOKE_DEFAULT'
    row.operator('node.mg_title',icon='FONT_DATA')
    n = tree.nodes.active
    if not n or not n.select:
        return
    if (n.type == 'GROUP' and isinstance(n.get('mg_capacity'), int) and
            n.inputs.get('文字') and n.inputs['文字'].type == 'STRING'):
        limit = min(n['mg_capacity'], 64)
        if not n.inputs['文字'].is_linked and len(n.inputs['文字'].default_value) > limit:
            box.label(text=tr('Text past %d slots will be truncated') % limit, icon='ERROR')
        box.label(text='Start and Progress define the visible text',icon='INFO')
        _draw_title(layout, n)
    if n.outputs and n.outputs[0].type == 'RGBA':
        row.operator('node.mg_effect',text='Repeater').effect = 'repeater'
    _, curve = curve_source(tree)
    if usable(curve) and len(curve.splines) == 1:
        box.operator_context = 'INVOKE_DEFAULT'
        box.operator('node.mg_title',text='Text on Path',icon='CURVE_BEZCURVE').follow = True
    if active_shape(tree) and usable(n.curve):
        if n.get('qx_effect') == 'path':
            box.operator('node.mg_effect',text='Add Path Effects',icon='MODIFIER').effect = 'path_fx'
        elif n.get('qx_effect') == 'path_fx' and len(n.inputs) == 23:
            box.label(text='The pen edits the original path', icon='INFO')
            for label, indices in [('Trim and Dashes',range(4,11)),('Taper and Wave',range(11,15)),
                                   ('Path Deformation',range(15,20)),('Wiggle',range(20,23))]:
                header, body = layout.panel('mg_'+str(indices.start),default_closed=True)
                header.label(text=label)
                if body:
                    for j in indices:
                        socket = n.inputs[j]
                        if socket.is_linked:
                            body.label(text=tr(socket.name)+tr(' · Linked'),icon='LINKED')
                        else:
                            body.prop(socket,'default_value',text=tr(socket.name))
