# SPDX-License-Identifier: GPL-2.0-or-later
"""A local-space pen for the compositor backdrop, stored on native 2D curves."""
import bpy
from bpy.props import BoolProperty, EnumProperty
from mathutils import Vector
from mathutils.geometry import interpolate_bezier
from .shapes import active_shape, active_vector, usable
from . import keys as K

_seen = {}
_maps = []
_draw = None
_drag = {}


def binding(space):
    if not space or space.type != 'NODE_EDITOR' or space.tree_type != 'CompositorNodeTree':
        return None
    tree = space.edit_tree
    if tree and tree.is_editable and bpy.qcycles_nodes.is_trusted():
        n = active_shape(tree) or active_vector(tree)
        if n and n.select and usable(n.curve):
            return n
    return None


def shared(layer,c):
    obj = layer.objects.active
    if obj and obj.type == 'CURVE' and obj.data == c and not obj.hide_select and obj.visible_get(view_layer=layer):
        return obj
    return next((o for o in layer.objects if o.type == 'CURVE' and o.data == c
                 and not o.hide_select and o.visible_get(view_layer=layer)),None)


def focus(layer,c):
    obj = shared(layer,c)
    if (obj and obj.mode == 'OBJECT' and not obj.hide_select and obj.visible_get(view_layer=layer)
            and (not layer.objects.active or layer.objects.active.mode == 'OBJECT')):
        obj.select_set(True, view_layer=layer)
        layer.objects.active = obj
        return obj


def sync():
    # Only respond to a changed editor selection. Never force a 3D selection every tick.
    live = {}
    try:
        if bpy.app.is_job_running('RENDER'):
            return .25
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if area.type != 'NODE_EDITOR':
                    continue
                n = binding(area.spaces.active)
                if not n:
                    continue
                idx = (win.as_pointer(),area.as_pointer())
                stamp = (n.as_pointer(),n.curve.session_uid,win.view_layer.as_pointer())
                if _seen.get(idx) != stamp:
                    focus(win.view_layer,n.curve)
                    area.tag_redraw()
                live[idx] = stamp
        _seen.clear()
        _seen.update(live)
    except (ReferenceError,RuntimeError,AttributeError):
        pass
    return .16


def target(ctx):
    n = binding(ctx.space_data)
    K.check(n and not n.mute, '请选择启用中的形状或矢量曲线节点')
    c = n.curve
    K.check(ctx.mode == 'OBJECT' and c.is_editable and not c.is_editmode and not c.override_library,
            '请在物体模式编辑本地曲线')
    K.check(not c.animation_data or not (c.animation_data.action or c.animation_data.drivers or c.animation_data.nla_tracks),
            '已有曲线动画，请在原生编辑器调整')
    K.check(not ctx.screen or not ctx.screen.is_animation_playing, '请先暂停播放')
    K.check(not ctx.scene.frame_subframe and not bpy.app.is_job_running('RENDER'), '请在未渲染的整数帧编辑')
    K.validate(c)
    return n,c


def editing(n):
    return n.get('mg_pen',False) and not n.show_curve_gizmo


def basis(ctx):
    space,r = ctx.space_data,ctx.region
    n = binding(space)
    if (not n or n.mute or not editing(n) or r.type!='WINDOW' or not space.show_backdrop
            or not space.show_gizmo or not space.show_gizmo_active_node or ctx.mode != 'OBJECT'):
        return None
    z = space.backdrop_zoom
    center = Vector((r.width//2,r.height//2)) + Vector(space.backdrop_offset) - Vector((z*.5,z*.5))
    return n,center,z


def path_at(a,b,t):
    q = 1-t
    return a[1]*(q*q*q) + a[2]*(3*q*q*t) + b[0]*(3*q*t*t) + b[1]*(t*t*t)


def locate(data,closed,pos,radius):
    best = (float('inf'),0,0)
    for j in range(len(data) if closed else len(data)-1):
        a,b = data[j],data[(j+1)%len(data)]
        samples = interpolate_bezier(a[1],a[2],b[0],b[1],25)
        for i,(p,q) in enumerate(zip(samples,samples[1:])):
            v = q-p
            f = max(0,min(1,(pos-p).dot(v)/max(1e-12,v.length_squared)))
            best = min(best,((pos-p-v*f).length_squared,j,(i+f)/24))
    dist,seg,t = best
    if not closed and dist > radius**2:
        return len(data)-1,None,pos-data[-1][1]
    a,b = data[seg],data[(seg+1)%len(data)]
    lo,hi = max(.002,t-1/24),min(.998,t+1/24)
    for _ in range(16):
        l,r = (2*lo+hi)/3,(lo+2*hi)/3
        if (path_at(a,b,l)-pos).length_squared < (path_at(a,b,r)-pos).length_squared:
            hi = r
        else:
            lo = l
    t = (lo+hi)*.5
    delta = pos-path_at(a,b,t)
    if delta.length <= radius:
        delta.zero()
    else:
        t = .5
        delta = pos-path_at(a,b,t)
    return seg,t,delta


def refresh(ctx,n):
    K.publish(n.curve,n.id_data)
    ctx.area.tag_redraw()


def commit(ctx,n,obj,data):
    c = n.curve
    if c.shape_keys or ctx.scene.tool_settings.use_keyframe_insert_auto:
        K.add_key(obj,ctx.scene.frame_current,data)
    else:
        K.freeze(c)
        K.put(c.splines[0].bezier_points,data)
    refresh(ctx,n)


class NODE_OT_mg_action(bpy.types.Operator):
    bl_idname = 'node.mg_action'
    bl_label = '运动图形曲线工具'
    bl_options = {'UNDO'}
    action: EnumProperty(items=[(a,b,'') for a,b in (
        ('BEFORE','前一形态键'),('AFTER','后一形态键'),('PEN','钢笔工具'),('KEY','记录当前形状'),('DELETE','删除顶点'),
        ('SMOOTH','平滑'),('CORNER','尖角'),('CLOSE','切换闭合'),
        ('PREV','上一个点'),('NEXT','下一个点'),('FOCUS','选中曲线物体'))])

    @classmethod
    def poll(cls,ctx):
        return binding(ctx.space_data) is not None

    def invoke(self,ctx,event):
        if event.type=='K' and not basis(ctx):
            return {'PASS_THROUGH'}
        return self.execute(ctx)

    def execute(self,ctx):
        try:
            n,c = target(ctx)
            obj = focus(ctx.view_layer,c)
            op = self.action
            if op in {'BEFORE','AFTER'}:
                f = ctx.scene.frame_current
                frames = [j for j in K.frame_keys(c) if (j<f if op=='BEFORE' else j>f)]
                K.check(frames,'此方向没有其他形态键')
                ctx.scene.frame_set(max(frames) if op=='BEFORE' else min(frames))
                return {'FINISHED'}
            if op == 'PEN':
                n['mg_pen'] = not editing(n)
                n.show_curve_gizmo = not n['mg_pen'] and not c.shape_keys
                if n['mg_pen']:
                    ctx.space_data.show_backdrop = ctx.space_data.show_gizmo = ctx.space_data.show_gizmo_active_node = True
                ctx.area.tag_redraw()
                return {'FINISHED'}
            K.check(obj and obj.is_editable and not obj.override_library,'请先创建或显示可选的共享曲线物体')
            if op == 'FOCUS':
                return {'FINISHED'}
            s = c.splines[0]
            data = K.pose(c)
            i = K.selected(c)
            if op == 'KEY':
                K.add_key(obj,ctx.scene.frame_current,data)
                n['mg_pen'],n.show_curve_gizmo = True,False
            elif op == 'CLOSE':
                K.check(s.use_cyclic_u or len(data)>2,'闭合至少需要三个点')
                s.use_cyclic_u = not s.use_cyclic_u
            elif op in {'PREV','NEXT'}:
                K.mark(c, ((i+1 if op=='NEXT' else i-1) if i>=0 else 0)%len(data))
            else:
                K.check(i>=0,'请先选择顶点')
                if op=='DELETE':
                    K.resize(ctx,obj,i,lambda d:d.pop(i),True)
                else:
                    p = data[i][1]
                    d = Vector((0.,0.,0.))
                    if op=='SMOOTH':
                        a = data[i-1][1] if i or s.use_cyclic_u else p
                        b = data[(i+1)%len(data)][1] if i+1<len(data) or s.use_cyclic_u else p
                        d = (b-a)/6
                    data[i] = [p-d,p,p+d]
                    commit(ctx,n,obj,data)
            refresh(ctx,n)
            return {'FINISHED'}
        except (ValueError, RuntimeError) as e:
            self.report({'WARNING'},str(e))
            return {'CANCELLED'}


class NODE_OT_mg_pen(bpy.types.Operator):
    bl_idname = 'node.mg_pen'
    bl_label = '编辑运动图形顶点'
    bl_options = {'UNDO','BLOCKING'}
    add: BoolProperty(options={'SKIP_SAVE'})

    def invoke(self,ctx,event):
        state = basis(ctx)
        if not state or _drag:
            return {'PASS_THROUGH'}
        n,center,z = state
        try:
            n,c = target(ctx)
            data = K.pose(c)
        except (ValueError,RuntimeError):
            return {'PASS_THROUGH'}
        self.start = Vector((event.mouse_region_x,event.mouse_region_y))
        pos = ((self.start-center)/z).to_3d()
        radius = 9*ctx.preferences.system.ui_scale/z
        self.insertion = None
        if self.add:
            if any((p[1]-pos).length < radius*.55 for p in data):
                self.report({'INFO'},'请避开已有顶点')
                return {'CANCELLED'}
            self.insertion = locate(data,c.splines[0].use_cyclic_u,pos,radius)
            K.insert(data,*self.insertion)
            i,part = self.insertion[0]+1,2
        else:
            active = K.selected(c)
            distance,priority,i,part = min(((p[j]-pos).length, int(j!=1), i,j)
                    for i,p in enumerate(data) for j in ((1,0,2) if i==active else (1,)))
            if distance>radius:
                return {'PASS_THROUGH'}
        self.saved = data
        self.index,self.part = i,part
        self.stamp = (n.as_pointer(),c.session_uid,ctx.scene.frame_current,len(c.splines[0].bezier_points))
        _drag.update(area=ctx.area.as_pointer(),data=data,index=i)
        ctx.window_manager.modal_handler_add(self)
        ctx.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def cancel(self,ctx):
        _drag.clear()
        if ctx.area:
            ctx.area.tag_redraw()

    def modal(self,ctx,event):
        if event.type in {'RIGHTMOUSE','ESC','WINDOW_DEACTIVATE'}:
            self.cancel(ctx)
            return {'CANCELLED'}
        if event.type!='MOUSEMOVE' and not (event.type=='LEFTMOUSE' and event.value=='RELEASE'):
            return {'RUNNING_MODAL'}
        try:
            n,c = target(ctx)
            K.check(self.stamp==(n.as_pointer(),c.session_uid,ctx.scene.frame_current,len(c.splines[0].bezier_points)),
                    '目标或当前帧已变化')
            delta = Vector((event.mouse_region_x,event.mouse_region_y))-self.start
            moved = delta.length>2
            d = (delta/ctx.space_data.backdrop_zoom).to_3d()
            i,j = self.index,self.part
            data = list(self.saved)
            p = data[i] = [v.copy() for v in data[i]]
            if moved:
                if self.add:
                    p[0],p[2] = p[1]-d,p[1]+d
                elif j==1:
                    data[i] = [v+d for v in p]
                else:
                    p[j] += d
                    if not event.alt:
                        other = 2-j
                        p[other] = p[1]-(p[j]-p[1]).normalized()*(p[other]-p[1]).length
            if event.type=='MOUSEMOVE':
                _drag['data'] = data
                ctx.area.tag_redraw()
                return {'RUNNING_MODAL'}
            obj = focus(ctx.view_layer,c)
            K.check(obj and obj.is_editable and not obj.override_library,'请先创建或显示共享曲线物体')
            if self.add:
                K.resize(ctx,obj,self.insertion[0],lambda points:K.insert(points,*self.insertion),False)
            if moved:
                commit(ctx,n,obj,data)
            K.mark(c,i)
            refresh(ctx,n)
            self.cancel(ctx)
            return {'FINISHED'}
        except (ValueError,RuntimeError,ReferenceError) as e:
            self.report({'WARNING'},str(e))
            self.cancel(ctx)
            return {'CANCELLED'}


def draw():
    ctx = bpy.context
    state = basis(ctx)
    if not state:
        return
    n,center,z = state
    c = n.curve
    try:
        if _drag.get('area') == ctx.area.as_pointer():
            data,idx = _drag['data'],_drag['index']
        else:
            data,idx = K.pose(c),K.selected(c)
    except (ValueError,RuntimeError,ReferenceError):
        return
    import gpu
    from gpu_extras.batch import batch_for_shader
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    def plot(kind,coords,color):
        if not coords:
            return
        batch = batch_for_shader(shader,kind,{'pos':coords})
        shader.bind()
        shader.uniform_float('color',color)
        batch.draw(shader)
    def project(p):
        return (center+p.xy*z).to_3d()
    def squares(centers,width,color):
        coords = []
        for x,y,_ in centers:
            a = width*scale*.5
            coords.extend(((x-a,y-a,0),(x+a,y-a,0),(x+a,y+a,0),
                           (x-a,y-a,0),(x+a,y+a,0),(x-a,y+a,0)))
        plot('TRIS',coords,color)
    line = []
    for i in range(len(data) if c.splines[0].use_cyclic_u else len(data)-1):
        a,b = data[i],data[(i+1)%len(data)]
        line.extend(project(p) for p in interpolate_bezier(a[1],a[2],b[0],b[1],25))
    dark,ice,gold = (.01,.026,.05,1),(.11,.88,1,1),(1,.46,.05,1)
    scale = ctx.preferences.system.ui_scale
    try:
        gpu.state.line_width_set(3*scale)
        plot('LINE_STRIP',line,dark)
        gpu.state.line_width_set(1.5*scale)
        plot('LINE_STRIP',line,ice)
        if idx>=0:
            p = [project(v) for v in data[idx]]
            plot('LINE_STRIP',p,gold)
            squares([p[0],p[2]],10,dark)
            squares([p[0],p[2]],7,gold)
        points = [project(p[1]) for p in data]
        squares(points,11,dark)
        squares(points,7,(1,1,1,1))
        if idx>=0:
            squares([points[idx]],13,dark)
            squares([points[idx]],10,gold)
    finally:
        gpu.state.line_width_set(1)


def panel(layout,ctx,n):
    c = n.curve
    s = c.splines[0]
    i = K.selected(c)
    box = layout.box()
    def button(row,mode,label,icon='NONE',down=False):
        row.operator('node.mg_action',text=label,icon=icon,depress=down).action=mode
    row = box.row(align=True)
    button(row,'PEN','钢笔','GREASEPENCIL',editing(n))
    button(row,'FOCUS','选中物体','RESTRICT_SELECT_OFF')
    if editing(n):
        if not (ctx.space_data.show_backdrop and ctx.space_data.show_gizmo and ctx.space_data.show_gizmo_active_node):
            box.label(text='请打开背景图和活动节点操控器',icon='INFO')
        box.label(text='Alt + 左键加点 · 拖出切线')
        box.label(text='K 记录形状 · Esc 取消拖动')
    row = box.row(align=True)
    button(row,'PREV','','TRIA_LEFT')
    row.label(text=('顶点 %d / %d'%(i+1,len(s.bezier_points))) if i>=0 else '请选择顶点')
    button(row,'NEXT','','TRIA_RIGHT')
    row = box.row(align=True)
    row.enabled = i>=0
    button(row,'CORNER','尖角')
    button(row,'SMOOTH','平滑')
    button(row,'DELETE','删除顶点','X')
    button(box,'CLOSE','打开路径' if s.use_cyclic_u else '闭合路径','CURVE_BEZCURVE')
    box.separator()
    if not K.supported():
        box.label(text='形态键需要新版曲线求值支持',icon='INFO')
        return
    try:
        keys = K.frame_keys(c)
    except ValueError as e:
        box.label(text=str(e),icon='INFO')
        return
    f = ctx.scene.frame_current
    button(box,'KEY','第 %d 帧 · %s形态键'%(f,'更新' if f in keys else '创建'),
           'KEYFRAME_HLT' if f in keys else 'KEYFRAME')
    if keys:
        box.label(text='%d 帧已记录 · 拖动自动打帧'%len(keys))
        box.label(text='增删顶点会同步全部形态键',icon='INFO')
        row = box.row(align=True)
        button(row,'BEFORE','上一帧形状','PREV_KEYFRAME')
        button(row,'AFTER','下一帧形状','NEXT_KEYFRAME')


def register():
    global _draw
    if bpy.app.background:
        return
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name='Node Editor',space_type='NODE_EDITOR')
        item = km.keymap_items.new('node.mg_action','K','PRESS',head=True)
        item.properties.action = 'KEY'
        _maps.append((km,item))
        for alt in (True,False):
            item = km.keymap_items.new('node.mg_pen','LEFTMOUSE','PRESS',alt=alt,head=True)
            item.properties.add = alt
            _maps.append((km,item))
    _draw = bpy.types.SpaceNodeEditor.draw_handler_add(draw,(), 'WINDOW','POST_PIXEL')
    bpy.app.timers.register(sync,persistent=True)


def unregister():
    global _draw
    if bpy.app.timers.is_registered(sync):
        bpy.app.timers.unregister(sync)
    if _draw is not None:
        bpy.types.SpaceNodeEditor.draw_handler_remove(_draw,'WINDOW')
        _draw = None
    for km,item in _maps:
        km.keymap_items.remove(item)
    _maps.clear()
    _seen.clear()
    _drag.clear()
