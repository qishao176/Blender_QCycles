# SPDX-License-Identifier: GPL-3.0-or-later
import bpy
from bpy_extras import view3d_utils as view

KEY = "qx_nedo_plus@0.4.0"
api = bpy.qcycles_nodes
_session = None
_grab = None


def socket(node, key):
    return next(s for s in node.inputs if s.identifier == key)


def selected(ctx):
    space = ctx.space_data
    if not space or space.type != 'NODE_EDITOR' or space.tree_type != 'GeometryNodeTree':
        return None
    tree = space.edit_tree
    node = tree.nodes.active if tree else None
    return node if node and node.select and node.get("qx_package") == KEY else None


def target(ctx):
    node = selected(ctx)
    obj = ctx.active_object
    if not node or node.mute or not obj or obj.type != 'MESH' or ctx.mode != 'OBJECT':
        return None
    mods = [m for m in obj.modifiers if m.type == 'NODES' and m.show_viewport and m.node_group == node.id_data]
    if len(mods) == 1:
        return obj, mods[0], node


def phase():
    if not api.preview_active(KEY):
        return 'IDLE'
    info = api.status(KEY)
    if not info['preview_ready']:
        return 'WARMING_UP'
    msg = info['message'].split()
    return msg[2] if len(msg) >= 3 and msg[:2] == ['cloth', 'OK'] else 'WARMING_UP'


def live(ctx):
    item = target(ctx)
    return item and api.preview_matches(*item) and not bpy.app.is_job_running("RENDER")


_draw_handles = []


def cache_range():
    if not _session or not api.preview_active(KEY):
        return None
    status = api.status(KEY)
    parts = status['message'].split()
    if not status['preview_ready'] or parts[:4] != ['cloth', 'OK', 'TIMELINE', 'cache']:
        return None
    if len(parts) == 10 and parts[6] == 'cuts' and parts[8] == 'step':
        try:
            first, last = int(parts[4]), int(parts[5])
            if 0 <= last - first < 250:
                return first, last
        except ValueError:
            pass
    return None


def cache_pixels(ctx):
    span = cache_range()
    if not span:
        return None
    ob, modifier, node = _session
    if (ctx.active_object != ob or not ob.select_get() or not modifier.show_viewport or
            not api.preview_matches(ob, modifier, node) or node.mute):
        return None
    start, end = span
    region, space = ctx.region, ctx.space_data
    point = region.view2d.view_to_region
    scale = ctx.preferences.system.ui_scale
    if space.type == 'DOPESHEET_EDITOR':
        if space.mode != 'TIMELINE' or not space.show_cache:
            return None
        x0 = point(start - .5, 0, clip=False)[0]
        x1 = point(end + .5, 0, clip=False)[0]
        return (x0, x1, 13 * scale, None)
    if (space.type != 'NODE_EDITOR' or space.tree_type != 'GeometryNodeTree'
            or space.edit_tree != node.id_data or node.hide or not node.select):
        return None
    loc = node.location_absolute
    x, y = point(loc.x * scale, loc.y * scale, clip=False)
    right = point((loc.x + node.width) * scale, loc.y * scale, clip=False)[0]
    scene = ctx.scene
    a, b = ((scene.frame_preview_start, scene.frame_preview_end) if scene.use_preview_range
            else (scene.frame_start, scene.frame_end))
    if start > b or end < a or b < a or right <= x:
        return None
    step = (right - x) / (b - a + 1)
    return (x + (max(a, start) - a) * step, x + (min(b, end) + 1 - a) * step,
            y + 5 * scale, (x, right))


def draw_cache():
    # UI context only. The solver retains all tensors and checkpoints.
    ctx = bpy.context
    try:
        pixels = cache_pixels(ctx)
    except (ReferenceError, AttributeError, RuntimeError):
        return
    if not pixels:
        return
    x0, x1, y, track = pixels
    if y < 0 or y >= ctx.region.height or x1 < 0 or x0 >= ctx.region.width:
        return
    import gpu
    from gpu_extras.batch import batch_for_shader
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    height = max(2, round(3 * ctx.preferences.system.ui_scale))

    def strip(left, right, color):
        right = max(right, left + 1)
        vertices = ((left, y), (right, y), (left, y + height), (right, y + height))
        batch = batch_for_shader(shader, 'TRI_STRIP', {"pos": vertices})
        shader.bind()
        shader.uniform_float("color", color)
        batch.draw(shader)

    if track:
        strip(*track, (.11, .16, .18, 1))
    strip(x0, x1, (.08, .79, .68, 1))


def remove_bars():
    while _draw_handles:
        space, handle = _draw_handles.pop()
        space.draw_handler_remove(handle, 'WINDOW')


def install_bars():
    remove_bars()
    try:
        for space in (bpy.types.SpaceNodeEditor, bpy.types.SpaceDopeSheetEditor):
            handle = space.draw_handler_add(draw_cache, (), 'WINDOW', 'POST_PIXEL')
            _draw_handles.append((space, handle))
    except Exception:
        remove_bars()
        raise


def redraw():
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == 'NODE_EDITOR' or area.ui_type == 'TIMELINE':
                area.tag_redraw()


def disarm():
    global _grab
    current, _grab = _grab, None
    if current is not None:
        try:
            current.drop()
        except (ReferenceError, RuntimeError, StopIteration):
            pass


def reset(node):
    socket(node, 'run').default_value = 0
    socket(node, 'anchor').default_value = -1
    socket(node, 'target').default_value = (0, 0, 0)


@bpy.app.handlers.persistent
def stop(*args):
    global _session
    disarm()
    remove_bars()
    item, _session = _session, None
    if api.preview_active(KEY):
        api.stop_preview(KEY)
    if item:
        try:
            reset(item[2])
        except (ReferenceError, RuntimeError, StopIteration):
            pass


def watch():
    if not _session:
        return None
    try:
        if not api.preview_active(KEY) or not api.preview_matches(*_session):
            stop()
        elif any(socket(_session[2], k).is_linked for k in ('run','anchor','target')):
            stop()
    except (ReferenceError, RuntimeError, StopIteration):
        stop()
    redraw()
    return .2 if _session else None


class QXPLUS_OT_preheat(bpy.types.Operator):
    bl_idname = 'node.qx_nedo_preheat'
    bl_label = '预热'
    bl_description = '准备神经网络、拓扑和 CUDA 计算图。完成后停在初始形态'

    @classmethod
    def poll(cls, ctx):
        return bool(target(ctx) and not api.preview_active(KEY) and not bpy.app.is_job_running("RENDER"))

    def execute(self, ctx):
        global _session
        item = target(ctx)
        node = item[2]
        if not node.id_data.is_editable or any(socket(node,k).is_linked for k in ('run','anchor','target')):
            self.report({'ERROR'}, '需要可编辑节点组，请断开内部预览控制的连线')
            return {'CANCELLED'}
        try:
            reset(node)
            api.start_preview(*item, hz=45)
        except (ValueError, RuntimeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        _session = item
        if not bpy.app.timers.is_registered(watch):
            bpy.app.timers.register(watch, first_interval=.1)
        return {'FINISHED'}


class QXPLUS_OT_play(bpy.types.Operator):
    bl_idname = 'node.qx_nedo_play'
    bl_label = '启动'
    bl_description = '从已预热或暂停的状态开始解算'

    @classmethod
    def poll(cls, ctx):
        return bool(live(ctx) and phase() in {'READY', 'PAUSED'})

    def execute(self, ctx):
        socket(selected(ctx), 'run').default_value = 1
        return {'FINISHED'}


@bpy.app.handlers.persistent
def on_frame(scene, *args):
    if not _session or bpy.app.is_job_running('RENDER'):
        return
    try:
        if api.preview_matches(*_session) and socket(_session[2], 'run').default_value == 2:
            _session[0].update_tag()
    except (RuntimeError, ReferenceError, StopIteration):
        pass


class QXPLUS_OT_timeline(bpy.types.Operator):
    bl_idname = 'node.qx_nedo_timeline'
    bl_label = '时间线解算'
    bl_description = '当前帧作为起点。按空格播放或暂停，请逐帧播放，避免跳帧'

    @classmethod
    def poll(cls, ctx):
        return bool(live(ctx) and phase() == 'READY')

    def execute(self, ctx):
        install_bars()
        socket(selected(ctx), 'run').default_value = 2
        ctx.view_layer.update()
        return {'FINISHED'}


class QXPLUS_OT_pause(bpy.types.Operator):
    bl_idname = 'node.qx_nedo_pause'
    bl_label = '暂停'

    @classmethod
    def poll(cls, ctx):
        return bool(live(ctx) and phase() == 'CUDA')

    def execute(self, ctx):
        disarm()
        socket(selected(ctx), 'run').default_value = 0
        return {'FINISHED'}


class QXPLUS_OT_stop(bpy.types.Operator):
    bl_idname = 'node.qx_nedo_stop'
    bl_label = '停止并复位'

    @classmethod
    def poll(cls, ctx):
        return api.preview_active(KEY) and not bpy.app.is_job_running("RENDER")

    def execute(self, ctx):
        stop()
        redraw()
        return {'FINISHED'}



class QXPLUS_OT_snapshot(bpy.types.Operator):
    bl_idname = 'object.qx_nedo_plus_snapshot'
    bl_label = '另存当前形态'
    bl_description = '将当前物体的可见网格复制到旁边，不替换原物体或保存解算器状态'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls,ctx):
        api = bpy.qcycles_nodes
        item = target(ctx)
        state = api.status(KEY)
        return bool(item and ctx.mode=='OBJECT' and api.preview_matches(*item) and state['preview_ready']
                    and state['message'].startswith(('cloth OK CUDA cuts ', 'cloth OK PAUSED cuts ', 'cloth OK TIMELINE ')) and not bpy.app.is_job_running("RENDER"))

    def execute(self,ctx):
        src = target(ctx)[0]
        graph = ctx.evaluated_depsgraph_get()
        ev = src.evaluated_get(graph)
        if not self.poll(ctx) or not len(ev.data.vertices):
            return {'CANCELLED'}
        mesh = bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=True, depsgraph=graph)
        copy = bpy.data.objects.new("NeDO+ · 形态", mesh)
        try:
            copy.matrix_world = ev.matrix_world.copy()
            copy.location.x += max(ev.dimensions.x,ev.dimensions.y,.1)*1.2
            ctx.scene.collection.objects.link(copy)
        except Exception:
            bpy.data.objects.remove(copy,do_unlink=True)
            if not mesh.users:bpy.data.meshes.remove(mesh)
            raise
        self.report({'INFO'},'已在旁边创建独立网格')
        return {'FINISHED'}




class QXPLUS_OT_grab(bpy.types.Operator):
    bl_idname = 'node.qx_nedo_grab'
    bl_label = '抓手'
    bl_description = '启用后在三维视口按住左键抓扯。松开释放，Esc 退出'
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, ctx):
        return bool(live(ctx) and phase() in {'CUDA','TIMELINE'})

    def invoke(self, ctx, event):
        global _grab
        if _grab:
            disarm()
            return {'FINISHED'}
        ob, md, node = target(ctx)
        # Ray hits must correspond to this solver's vertex indices.
        if (any(m.show_viewport for m in list(ob.modifiers)[list(ob.modifiers).index(md)+1:])
                or not any(l.to_node.type=='GROUP_OUTPUT' and l.to_node.is_active_output
                           for l in node.outputs[0].links)):
            self.report({'WARNING'}, '抓取需要解算结果直连组输出，且后面没有启用的修改器')
            return {'CANCELLED'}
        if not any(a.type=='VIEW_3D' for a in ctx.screen.areas):
            self.report({'WARNING'}, '请在同一窗口打开三维视口')
            return {'CANCELLED'}
        self.node = node
        self.held = False
        self.editor = ctx.area
        _grab = self
        ctx.window_manager.modal_handler_add(self)
        redraw()
        return {'RUNNING_MODAL'}

    def drop(self):
        if self.held:
            self.held = False
            socket(self.node,'anchor').default_value = -1
            socket(self.node,'target').default_value = (0,0,0)

    def cancel(self, ctx):
        if _grab is self:
            disarm()

    def pick(self, ctx, event):
        for area in ctx.screen.areas:
            if area.type != 'VIEW_3D' or area.spaces.active.region_quadviews:
                continue
            for region in area.regions:
                x, y = event.mouse_x - region.x, event.mouse_y - region.y
                if region.type != 'WINDOW' or not (0 <= x < region.width and 0 <= y < region.height):
                    continue
                if any(r.type in {'UI','TOOLS'} and r.width > 2 and r.x<=event.mouse_x<r.x+r.width
                       and r.y<=event.mouse_y<r.y+r.height for r in area.regions):
                    return False
                rv = area.spaces.active.region_3d
                ray = view.region_2d_to_vector_3d(region, rv, (x,y))
                origin = view.region_2d_to_origin_3d(region, rv, (x,y))
                graph = ctx.evaluated_depsgraph_get()
                ok, hit, _, face, ob, _ = ctx.scene.ray_cast(graph, origin, ray)
                if not ok or ob != _session[0] or face < 0:
                    return False
                ev = ob.evaluated_get(graph)
                data = ev.data
                if face >= len(data.polygons):
                    return False
                self.inv = ev.matrix_world.inverted_safe()
                local = self.inv @ hit
                i = min(data.polygons[face].vertices, key=lambda j:(data.vertices[j].co-local).length_squared)
                self.region, self.rv = region, rv
                self.hit, self.start = hit.copy(), data.vertices[i].co.copy()
                self.held = True
                socket(self.node,'target').default_value = self.start
                loop = next(k for k in data.polygons[face].loop_indices if data.loops[k].vertex_index == i)
                socket(self.node,'anchor').default_value = loop
                return True
        return False

    def modal(self, ctx, event):
        if _grab is not self:
            return {'CANCELLED'}
        try:
            if (event.type in {'ESC','RIGHTMOUSE','WINDOW_DEACTIVATE'} or
                    ctx.mode != 'OBJECT' or not _session or ctx.active_object != _session[0] or
                    self.editor.type != 'NODE_EDITOR' or self.editor.spaces.active.edit_tree != self.node.id_data or
                    self.node.id_data.nodes.active != self.node or not self.node.select or
                    phase() not in {'CUDA','TIMELINE'} or bpy.app.is_job_running('RENDER')):
                self.cancel(ctx)
                return {'CANCELLED'}
            if event.type in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'} and event.value == 'PRESS':
                for area in ctx.screen.areas:
                    if area.type != 'VIEW_3D':
                        continue
                    hits = [r for r in area.regions if r.width > 2 and r.height > 2
                            and r.x <= event.mouse_x < r.x+r.width and r.y <= event.mouse_y < r.y+r.height]
                    if any(r.type == 'WINDOW' for r in hits) and not any(r.type in {'UI','TOOLS'} for r in hits):
                        radius = socket(self.node,'radius')
                        if not radius.is_linked:
                            value = radius.default_value
                            if event.type == 'WHEELUPMOUSE':
                                value = max(.001, value*1.15)
                            else:
                                value = value/1.15 if value > .00101 else 0.
                            radius.default_value = value
                            redraw()
                        return {'RUNNING_MODAL'}
            if event.type == 'LEFTMOUSE':
                if self.held and event.value == 'RELEASE':
                    self.drop()
                    return {'RUNNING_MODAL'}
                if event.value == 'PRESS' and not self.held and self.pick(ctx,event):
                    return {'RUNNING_MODAL'}
            if self.held and event.type == 'MOUSEMOVE':
                xy = event.mouse_x-self.region.x, event.mouse_y-self.region.y
                p = view.region_2d_to_location_3d(self.region, self.rv, xy, self.hit)
                delta = self.inv.to_3x3() @ (p-self.hit)
                socket(self.node,'target').default_value = self.start + delta.normalized()*min(.35,delta.length)
                return {'RUNNING_MODAL'}
            return {'PASS_THROUGH'}
        except (ReferenceError, RuntimeError, AttributeError, StopIteration):
            self.cancel(ctx)
            return {'CANCELLED'}



class QXPLUS_OT_viewer(bpy.types.Operator):
    bl_idname = 'node.qx_nedo_viewer'
    bl_label = '查看解算结果'
    bl_description = '连接并激活原生查看器，保留现有组输出和下游连线'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, ctx):
        item = target(ctx)
        return bool(item and ctx.space_data.id == item[0] and item[2].id_data.is_editable
                    and not bpy.app.is_job_running('RENDER'))

    def execute(self, ctx):
        ob, modifier, node = target(ctx)
        tree = node.id_data
        viewer = next((l.to_node for l in node.outputs[0].links if l.is_valid and not l.is_muted
                       and l.to_node.bl_idname == 'GeometryNodeViewer' and not l.to_node.mute), None)
        created = viewer is None
        try:
            if created:
                viewer = tree.nodes.new('GeometryNodeViewer')
                viewer.location = (node.location_absolute.x + node.width + 60, node.location_absolute.y + 215)
                link = tree.links.new(node.outputs[0], viewer.inputs[0], handle_dynamic_sockets=True)
                if not link or not link.is_valid:
                    raise RuntimeError('无法连接查看器')
                viewer.select = False
            with ctx.temp_override(node=viewer):
                if bpy.ops.node.activate_viewer() != {'FINISHED'}:
                    raise RuntimeError('无法激活查看器')
            tree.nodes.active = node
            node.select = True
            return {'FINISHED'}
        except (RuntimeError, ValueError) as exc:
            if created and viewer:
                tree.nodes.remove(viewer)
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}


class QXPLUS_PT_cloth(bpy.types.Panel):
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = 'NeDO+'
    bl_label = 'NeDO+ · 布料解算'

    @classmethod
    def poll(cls, ctx):
        return bool(selected(ctx))

    def draw(self, ctx):
        l = self.layout
        node = selected(ctx)
        mode = phase()
        if mode != 'IDLE' and not live(ctx):
            l.label(text='其他实例正在预览')
            l.operator('node.qx_nedo_stop', icon='CANCEL')
            return
        item = target(ctx)
        if not item:
            l.label(text='请选择使用此节点组的网格物体')
        elif ctx.space_data.id != item[0]:
            l.label(text='查看器需要物体上下文，请取消固定节点树', icon='INFO')
        else:
            l.operator('node.qx_nedo_viewer', icon='HIDE_OFF')
        if mode == 'IDLE':
            l.operator('node.qx_nedo_preheat', icon='TIME')
            msg = api.status(KEY)['message']
            if msg and not msg.startswith('cloth OK'):
                reasons = {
                    'USE_PLAY_EVERY_FRAME':'跳帧中断，请逐帧播放并重新预热',
                    'RESET_AFTER_FPS_CHANGE':'帧率已更改，请重新预热',
                    'REWIND_TO_FIRST_FRAME':'超出回看缓存，请回起始帧预热',
                    'NEGATIVE_STRAIN_LIMIT':'允许撕裂的边阈值必须非负',
                    'REST_TOPOLOGY_OR_ITERATIONS_CHANGED':'初始网格、拓扑或迭代数已变，请重新预热',
                    'EXPECTED_REALIZED_MESH':'碰撞输入需要真实网格，请先实现实例',
                    'DEGENERATE_COLLIDER':'碰撞网格有退化面',
                    'MISSING_LOCAL_PYTHON':'缺少本地 NeDO 运行环境',
                    'NON_MANIFOLD_OR_LOOSE_EDGES':'请移除非流形边或松散边',
                }
                l.label(text=next((v for k,v in reasons.items() if k in msg),msg[:64]),icon='ERROR')
        else:
            if mode == 'WARMING_UP':
                l.label(text='正在预热 CUDA…', icon='TIME')
            elif mode == 'READY':
                l.label(text='已就绪 · 第 0 步', icon='CHECKMARK')
                l.operator('node.qx_nedo_play', text='启动实时解算', icon='PLAY')
                l.operator('node.qx_nedo_timeline', icon='TIME')
            else:
                count = api.status(KEY)['message'].split()[-1]
                label = {'PAUSED':'暂停','CUDA':'实时','TIMELINE':'时间线'}.get(mode,mode)
                l.label(text=label+' · 第 '+count+' 步')
                l.label(text='撕裂边数 · '+api.status(KEY)['message'].split()[-3])
                if mode == 'CUDA':
                    l.operator('node.qx_nedo_pause', icon='PAUSE')
                elif mode == 'PAUSED':
                    l.operator('node.qx_nedo_play', text='继续', icon='PLAY')
                else:
                    l.operator('screen.animation_play', text='暂停播放' if ctx.screen.is_animation_playing else '播放动画',
                               icon='PAUSE' if ctx.screen.is_animation_playing else 'PLAY').sync = False
                    span = cache_range()
                    l.label(text=('预览缓存 · %d – %d 帧' % span if span else '无连续整帧缓存'), icon='TIME')
                    l.label(text='空格播放或暂停 · 请逐帧播放')
                l.operator('object.qx_nedo_plus_snapshot', icon='DUPLICATE')
            l.operator('node.qx_nedo_stop', icon='CANCEL')
        box = l.box()
        box.label(text='抓取')
        box.operator('node.qx_nedo_grab', text='退出抓手' if _grab else '启用抓手', icon='HAND', depress=bool(_grab))
        if _grab:
            box.label(text='在视口按住左键拖动，Esc 退出')
        radius = socket(node, 'radius')
        if _grab:
            box.label(text='滚轮放大或缩小抓取范围')
        if not radius.is_linked:
            box.prop(radius,'default_value',text='抓取半径')
        col = l.column(align=True)
        for key in ('pin','force','gravity','iterations','steps','allow','threshold'):
            s = socket(node,key)
            row = col.row()
            if s.is_linked:
                row.label(text=s.name+' · 已连接',icon='LINKED')
            else:
                row.enabled = (key!='iterations' or mode=='IDLE') and (key!='steps' or mode!='TIMELINE')
                row.prop(s,'default_value',text=s.name)
        l.label(text='边域阈值 0.2 表示伸长 20%')
        l.label(text='碰撞网格 · ' + ('已连接' if socket(node,'collider').is_linked else '未连接'))
        l.label(text='常力场按局部加速度计算 (m/s²)')
        l.label(text='视口解算 · 输入拓扑固定')
        l.label(text='更改迭代或输入拓扑前请复位')


def register():
    required = {'mesh_preview_v1','socket_ui_v1','preview_mesh_inputs_v1','initially_hidden_inputs_v1','surface_preview_v1'}
    if not required <= api.FEATURES:
        raise RuntimeError('需要支持辅助网格和隐藏输入的 QCycles 节点 SDK')
    api.register_node_module(__package__,__file__)
    done = []
    try:
        for c in classes:
            bpy.utils.register_class(c)
            done.append(c)
        bpy.app.handlers.frame_change_pre.append(on_frame)
        for h in handlers():
            h.append(stop)
    except Exception:
        for c in reversed(done):
            bpy.utils.unregister_class(c)
        api.unregister_node_module(__package__)
        raise


def handlers():
    h = bpy.app.handlers
    return h.save_pre, h.load_pre, h.undo_pre, h.redo_pre


def unregister():
    stop()
    if on_frame in bpy.app.handlers.frame_change_pre:
        bpy.app.handlers.frame_change_pre.remove(on_frame)
    if bpy.app.timers.is_registered(watch):
        bpy.app.timers.unregister(watch)
    for h in handlers():
        if stop in h:
            h.remove(stop)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
    api.unregister_node_module(__package__)


classes = (QXPLUS_OT_viewer, QXPLUS_OT_preheat, QXPLUS_OT_play, QXPLUS_OT_timeline, QXPLUS_OT_pause, QXPLUS_OT_stop,
           QXPLUS_OT_snapshot, QXPLUS_OT_grab, QXPLUS_PT_cloth)
