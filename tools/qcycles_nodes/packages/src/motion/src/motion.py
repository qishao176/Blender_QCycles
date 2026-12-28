# SPDX-License-Identifier: GPL-2.0-or-later
"""Animation tools. Build native compositor graphs, never run per-frame Python callbacks."""
import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty
from .shapes import KEY, active_shape, select, size, usable, curve_source, object_for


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


def add_effect(tree, effect):
    source = tree.nodes.active
    if not source or not source.select:
        raise ValueError('请先选择形状或图像节点')
    if effect == "path_fx":
        if not active_shape(tree) or not usable(source.curve):
            raise ValueError('请先选择贝塞尔形状')
    elif not source.outputs or source.outputs[0].type != 'RGBA':
        raise ValueError('请先选择具有图像输出的节点')
    node = bpy.qcycles_nodes.new(tree, KEY, effect, initialize_curve=False)
    try:
        place(tree, source, node)
        if effect == "path_fx":
            node.curve = source.curve
            node['motion_preset'] = source.get('motion_preset','path')
            node['mg_pen'] = True
            node.show_curve_gizmo = False
            for old,new in zip(source.inputs,node.inputs):
                if old.is_linked:
                    tree.links.new(old.links[0].from_socket, new)
                else:
                    new.default_value = old.default_value
        else:
            tree.links.new(source.outputs[0], node.inputs[0])
        select(tree,node)
        return node
    except Exception:
        tree.nodes.remove(node)
        select(tree,source)
        raise


class NODE_OT_mg_effect(bpy.types.Operator):
    """创建独立效果分支，保留原来的输出连线"""
    bl_idname = 'node.mg_effect'
    bl_label = '添加运动效果'
    bl_options = {'UNDO'}
    effect: EnumProperty(items=[('path_fx','路径效果','共享曲线和已连接的输入'),
                                ('repeater','重复器','复制图像并逐次变换')])

    @classmethod
    def poll(cls,ctx):
        return bool(target(ctx))

    def execute(self,ctx):
        try:
            add_effect(target(ctx), self.effect)
            return {'FINISHED'}
        except (ValueError,RuntimeError) as e:
            self.report({'WARNING'},str(e))
            return {'CANCELLED'}


def title(tree, scene, text, capacity, location, path=None):
    """Build one editable text strip. Each character has a native, clamped range selector."""
    if not 1 <= len(text) <= capacity <= 64:
        raise ValueError('文字长度应在 1 到 64 之间，不能超过字符槽数量')
    if path and (not usable(path.data) or len(path.data.splines) != 1):
        raise ValueError('沿路径文字需要一条独立的二维贝塞尔样条')
    group = bpy.data.node_groups.new('逐字动画 · %d 字符槽' % capacity,'CompositorNodeTree')
    wrapper = None
    try:
        unit = min(size(scene))
        def port(name, kind='Float', value=None, subtype=None):
            socket = group.interface.new_socket(name=name,in_out='INPUT',socket_type='NodeSocket'+kind)
            if subtype:
                socket.subtype = subtype
            if value is not None:
                socket.default_value = value
            return socket
        group.interface.new_socket(name='图像',in_out='OUTPUT',socket_type='NodeSocketColor')
        port('文字','String',text)
        port('字体','Font')
        port('字号',value=unit*.14)
        if path:
            port('路径中心',value=.5)
            port('路径字距',value=.8/max(1,len(text)-1))
            port('跟随切线',value=1,subtype='FACTOR')
        else:
            port('字距',value=unit*.105)
        progress = port('进度',value=1,subtype='FACTOR')
        progress.min_value, progress.max_value = 0,1
        start = port('起点',value=0,subtype='FACTOR')
        start.min_value, start.max_value = 0,1
        fade = port('过渡字数',value=1)
        fade.min_value, fade.max_value = .01,64
        port('反向','Bool',False)
        port('入场高度',value=-unit*.09)
        port('入场旋转',value=-.28,subtype='ANGLE')
        port('入场缩放',value=.6)
        port('文字颜色','Color',(1.,1.,1.,1.))
        port('位置 X',value=0)
        port('位置 Y',value=0)
        link = group.links.new
        def make(kind,x,y):
            node = group.nodes.new(kind)
            node.location = x,y
            return node
        def bind(socket,value):
            if isinstance(value,bpy.types.NodeSocket):
                link(value,socket)
            else:
                socket.default_value = value
        def calc(op,a,b,x,y,clamp=False):
            node = make('ShaderNodeMath',x,y)
            node.operation = op
            node.use_clamp = clamp
            bind(node.inputs[0],a)
            bind(node.inputs[1],b)
            node.hide = True
            return node.outputs[0]
        controls = make('NodeGroupInput',-1300,420).outputs
        length = make('FunctionNodeStringLength',-1050,400)
        link(controls['文字'],length.inputs[0])
        count = calc('MINIMUM',length.outputs[0],capacity,-830,400)
        last = calc('SUBTRACT',count,1,-600,320)
        center = calc('MULTIPLY',last,.5,-380,320)
        fade = calc('MAXIMUM',controls['过渡字数'],.01,-600,560)
        extent = calc('ADD',last,fade,-380,560)
        cursor = calc('MULTIPLY',controls['进度'],extent,-150,560)
        start = calc('MULTIPLY',controls['起点'],extent,-150,460)
        direction = calc('SUBTRACT',1,calc('MULTIPLY',controls['反向'],2,-600,700),-380,700)
        base = make('CompositorNodeBlankImage',650,400)
        base.inputs['Color'].default_value = (0,0,0,0)
        base.inputs['Size'].default_value = size(scene)
        prev = base.outputs[0]
        stride = 950 if path else 550
        for i in range(capacity):
            y = -i*stride
            char = make('FunctionNodeSliceString',-1050,y)
            link(controls['文字'],char.inputs[0])
            char.inputs[1].default_value = i
            char.inputs[2].default_value = 1
            mask = make('CompositorNodeStringToImage',-830,y)
            link(char.outputs[0],mask.inputs[0])
            link(controls['字体'],mask.inputs['Font'])
            link(controls['字号'],mask.inputs['Size'])
            mask.inputs['Wrap'].default_value = False
            ink = make('CompositorNodeSetAlpha',-580,y)
            link(controls['文字颜色'],ink.inputs[0])
            link(mask.outputs[0],ink.inputs[1])
            pos = calc('SUBTRACT',i,center,-1050,y-240)
            relative = calc('MULTIPLY',pos,direction,-830,y-240)
            order = calc('ADD',relative,center,-580,y-240)
            def boundary(value,row):
                delta = calc('SUBTRACT',value,order,-1050,row)
                return calc('DIVIDE',delta,fade,-830,row,True)
            end_weight = boundary(cursor,y-340)
            start_weight = boundary(start,y-440)
            band = calc('SUBTRACT',end_weight,start_weight,-580,y-340,True)
            valid = calc('GREATER_THAN',count,i,-580,y-440)
            amount = calc('MULTIPLY',band,valid,-360,y-340)
            rest = calc('SUBTRACT',1,amount,-360,y-220)
            rise = calc('MULTIPLY',rest,controls['入场高度'],-130,y-220)
            angle = calc('MULTIPLY',rest,controls['入场旋转'],-130,y-340)
            zoom = calc('MULTIPLY',rest,controls['入场缩放'],-130,y-450)
            if path:
                step = calc('MULTIPLY',pos,controls['路径字距'],-830,y-550)
                factor = calc('ADD',controls['路径中心'],step,-600,y-550)
                if path.data.splines[0].use_cyclic_u:
                    factor = calc('FRACT',factor,0,-600,y-650)
                sample = make('CompositorNodeBezierPath',-340,y-550)
                sample.object = path
                link(factor,sample.inputs['Factor'])
                tangent = make('ShaderNodeSeparateXYZ',-100,y-550)
                link(sample.outputs['Tangent'],tangent.inputs[0])
                heading = calc('ARCTAN2',tangent.outputs[1],tangent.outputs[0],100,y-550)
                turn = calc('MULTIPLY',heading,controls['跟随切线'],100,y-650)
                angle = calc('ADD',angle,turn,110,y-340)
                x = sample.outputs['X']
                rise = calc('ADD',rise,sample.outputs['Y'],-125,y-100)
            else:
                x = calc('MULTIPLY',pos,controls['字距'],-130,y-100)
            tr = make('CompositorNodeTransform',390,y)
            link(ink.outputs[0],tr.inputs[0])
            link(calc('ADD',x,controls['位置 X'],110,y-100),tr.inputs[1])
            link(calc('ADD',rise,controls['位置 Y'],110,y-220),tr.inputs[2])
            link(angle,tr.inputs[3])
            link(calc('ADD',amount,zoom,110,y-450),tr.inputs[4])
            over = make('CompositorNodeAlphaOver',690,y)
            link(prev,over.inputs[0])
            link(tr.outputs[0],over.inputs[1])
            link(amount,over.inputs[2])
            prev = over.outputs[0]
        output = make('NodeGroupOutput',950,250-capacity*stride)
        link(prev,output.inputs[0])
        wrapper = tree.nodes.new('CompositorNodeGroup')
        wrapper.node_tree = group
        wrapper['mg_capacity'] = capacity
        wrapper.inputs['字体'].default_value = mask.inputs['Font'].default_value
        wrapper.location = location
        wrapper.width = 255
        wrapper.label = group.name
        select(tree,wrapper)
        return wrapper
    except Exception:
        if wrapper:
            tree.nodes.remove(wrapper)
        bpy.data.node_groups.remove(group)
        raise


class NODE_OT_mg_title(bpy.types.Operator):
    """以原生合成节点逐字入场，单行等距布局。预留字符槽后可直接改文字"""
    bl_idname = 'node.mg_title'
    bl_label = '逐字动画'
    bl_options = {'UNDO'}
    follow: BoolProperty(name='沿选中曲线排字',default=False,options={'SKIP_SAVE'})
    text: StringProperty(name='文字',default='MOTION',maxlen=64)
    capacity: IntProperty(name='最少字符槽',min=1,max=64,default=8)
    animate: BoolProperty(name='从当前帧开始打帧',default=True)
    duration: IntProperty(name='入场帧数',default=36,min=1,max=100000)

    @classmethod
    def poll(cls,ctx):
        return bool(target(ctx))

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
                    raise ValueError('请先选中曲线节点')
                path = source.object if source.bl_idname == 'CompositorNodeBezierPath' else object_for(ctx.scene,curve)
                if not path:
                    raise ValueError('请在运动图形面板创建共享曲线物体')
            node = title(tree,ctx.scene,self.text,max(len(self.text),self.capacity),
                         (x/scale-125,y/scale+150),path)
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


def tools(layout,tree):
    box = layout.box()
    box.label(text='动画与效果',icon='ANIM')
    row = box.row(align=True)
    row.operator_context = 'INVOKE_DEFAULT'
    row.operator('node.mg_title',icon='FONT_DATA')
    n = tree.nodes.active
    if not n or not n.select:
        return
    if n.type == 'GROUP' and n.get('mg_capacity') and n.inputs.get('文字'):
        limit = n['mg_capacity']
        if not n.inputs['文字'].is_linked and len(n.inputs['文字'].default_value) > limit:
            box.label(text='超出 %d 个字符槽，末尾会被截断' % limit, icon='ERROR')
        box.label(text='起点到进度之间的字可见',icon='INFO')
    if n.outputs and n.outputs[0].type == 'RGBA':
        row.operator('node.mg_effect',text='重复器').effect = 'repeater'
    _, curve = curve_source(tree)
    if usable(curve) and len(curve.splines) == 1:
        box.operator_context = 'INVOKE_DEFAULT'
        box.operator('node.mg_title',text='沿曲线排字',icon='CURVE_BEZCURVE').follow = True
    if active_shape(tree) and usable(n.curve):
        if n.get('qx_effect') == 'path':
            box.operator('node.mg_effect',text='从曲线添加路径效果',icon='MODIFIER').effect = 'path_fx'
        else:
            box.label(text='钢笔编辑变形前的原始路径', icon='INFO')
            for label, indices in [('修剪与虚线',range(4,11)),('渐细与波形',range(11,15)),
                                   ('路径变形',range(15,20)),('随机抖动',range(20,23))]:
                header, body = layout.panel('mg_'+str(indices.start),default_closed=True)
                header.label(text=label)
                if body:
                    for j in indices:
                        socket = n.inputs[j]
                        if socket.is_linked:
                            body.label(text=socket.name+' · 已连接',icon='LINKED')
                        else:
                            body.prop(socket,'default_value',text=socket.name)
