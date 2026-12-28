# SPDX-License-Identifier: GPL-2.0-or-later
import bpy
from . import pen, motion, preview, stack, stroke
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty
from .shapes import (default_curve, KEY, KINDS, PAINT, active_shape, active_vector, create, add_style,
                     size, curve_source, usable, add_vector, object_for, link_curve)


def editable(context):
    space = context.space_data
    return (getattr(space, 'type', None) == 'NODE_EDITOR' and space.tree_type == 'CompositorNodeTree'
            and space.edit_tree is not None and space.edit_tree.is_editable
            and bpy.qcycles_nodes.is_trusted())


class NODE_OT_motion_shape(bpy.types.Operator):
    """创建原生二维贝塞尔曲线，按 F9 调整初始尺寸和顶点，或在查看器中编辑"""
    bl_idname = "node.motion_shape"
    bl_label = "创建运动图形"
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(name="基本体", items=[(k, v, "") for k, v in KINDS.items()])
    vector: BoolProperty(name="矢量曲线", options={'HIDDEN', 'SKIP_SAVE'})
    sketch: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})
    shared: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})
    place: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})
    pos: FloatVectorProperty(size=2, options={'HIDDEN', 'SKIP_SAVE'})
    complete: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})
    w: FloatProperty(name="宽度", min=.01, default=300)
    h: FloatProperty(name="高度", min=.01, default=200)
    radius: FloatProperty(name="圆角半径", min=0, default=0)
    sides: IntProperty(name="边数", min=3, max=4096, default=5)
    inner: FloatProperty(name="内外径比", min=.001, max=1, default=.48, subtype='FACTOR')
    rotation: FloatProperty(name="旋转", subtype='ANGLE')
    x: FloatProperty(name="中心 X")
    y: FloatProperty(name="中心 Y")
    preview: BoolProperty(name="没有查看器时创建", default=True)

    @classmethod
    def poll(cls, context):
        return editable(context)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        if self.shared:
            layout.label(text="引用所选曲线，原始控制点保持不变")
            layout.prop(self, "preview")
            return
        if not self.complete:
            layout.prop(self, "kind")
        for prop in ("w", "h"):
            layout.prop(self, prop)
        if self.kind in ('rounded', 'polygon', 'star'):
            layout.prop(self, "radius")
        if self.kind in ('polygon', 'star'):
            layout.prop(self, "sides", text="角数" if self.kind == 'star' else "边数")
        if self.kind == 'star':
            layout.prop(self, "inner")
        for prop in ("x", "y", "rotation", "preview"):
            layout.prop(self, prop)

    def invoke(self, context, event):
        if self.place:
            context.space_data.cursor_location_from_region(event.mouse_region_x, event.mouse_region_y)
            self.pos = context.space_data.cursor_location
        unit = min(size(context.scene))
        wide = self.kind in ('rectangle', 'rounded', 'path')
        self.w, self.h = unit*(.52 if wide else .38), unit*(.34 if wide else .38)
        self.radius = unit*.06 if self.kind == 'rounded' else 0
        self.sides = 5 if self.kind == "star" else 6
        return self.execute(context)

    def execute(self, context):
        space = context.space_data
        tree = space.edit_tree
        blank = self.sketch and not any(n.bl_idname == "CompositorNodeViewer" for n in tree.nodes)
        target = (active_vector(tree) if self.vector else active_shape(tree)) if self.complete else None
        if self.complete and not target:
            self.report({'WARNING'}, "请先选中待初始化的形状")
            return {'CANCELLED'}
        region = next(r for r in context.area.regions if r.type == 'WINDOW')
        cx, cy = region.view2d.region_to_view(region.width//2, region.height//2)
        scale = context.preferences.system.ui_scale
        x, y = cx/scale - 130, cy/scale + 170
        if not target:
            if self.place:
                x, y = self.pos
            # Keep the new controls in view even when the menu opens near the bottom.
            left, bottom = region.view2d.region_to_view(12, 12)
            right, top = region.view2d.region_to_view(region.width-12, region.height-38)
            xmin, xmax = left / scale + 260, right / scale - 458
            ymin, ymax = bottom / scale + (405 if self.vector else 305), top / scale
            x = min(max(x, xmin), xmax) if xmin <= xmax else cx/scale-112
            y = min(max(y, ymin), ymax)
            if self.place and self.preview and abs(x+112-cx/scale) < 255 and xmax-xmin >= 570:
                x = xmin if x+112 <= cx/scale else xmax
            source = active_shape(tree)
            if self.vector and source and source.select and usable(source.curve):
                # Align shared shapes in a column downstream of their canvas.
                x = source.location_absolute.x
                y = source.location_absolute.y
            occupied = [(n.location_absolute.x, n.location_absolute.y, n.width) for n in tree.nodes]
            def occupied_at(x, y):
                return any(a-245 < x < a+width+22 and abs(y-b) < 395 for a,b,width in occupied)
            if occupied_at(x, y):
                for dx, dy in ((0,405), (270,0), (-270,0), (270,405), (-270,405)):
                    if left/scale < x+dx < right/scale-240 and y+dy <= ymax and not occupied_at(x+dx, y+dy):
                        x,y = x+dx, y+dy
                        break
                else:
                    while occupied_at(x, y):
                        y -= 405
        try:
            source, curve = curve_source(tree)
            self.shared = bool(self.vector and not target and source and source.select
                               and curve and not active_vector(tree))
            if self.shared:
                if not usable(curve):
                    self.report({'WARNING'}, "所选曲线应为二维贝塞尔曲线，每条样条至少两点。取消选择可新建路径")
                    return {'CANCELLED'}
                add_vector(tree, context.scene, source, location=(x, y), preview=self.preview)
            else:
                create(tree, context.scene, self.kind, (x,y), target, self.preview,
                       vector=self.vector, link_object=not self.sketch, w=self.w, h=self.h, radius=self.radius, sides=self.sides,
                       inner=self.inner, rotation=self.rotation, x=self.x, y=self.y)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        if self.preview and not self.sketch and not space.show_backdrop and not space.is_property_readonly("show_backdrop"):
            space.show_backdrop = True
        if self.sketch:
            result = bpy.ops.node.mg_action('EXEC_DEFAULT', False, action='SKETCH')
            if 'FINISHED' in result and blank:
                pen.blank_preview(tree.nodes.active)
            if 'FINISHED' not in result:
                self.report({'WARNING'}, "已创建曲线，请放大编辑器后打开钢笔画布")
            return {'FINISHED'}
        if self.shared:
            self.report({'INFO'}, "已共享曲线。查看挤出效果请将矢量曲线的图像接入查看器")
        elif not target:
            self.report({'INFO'}, "按 F9 调整初始参数，按 Home 查看所有节点")
        return {'FINISHED'}


class NODE_OT_motion_paint(bpy.types.Operator):
    """从所选形状独立引出遮罩，保留原有输出连线"""
    bl_idname = "node.motion_paint"
    bl_label = "添加形状样式"
    bl_options = {'UNDO'}
    effect: EnumProperty(name="样式", items=[(k, v, "") for k,v in PAINT.items()])

    @classmethod
    def poll(cls, context):
        return editable(context) and active_shape(context.space_data.edit_tree) is not None

    def execute(self, context):
        tree = context.space_data.edit_tree
        try:
            add_style(tree, active_shape(tree), self.effect)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class NODE_OT_motion_object(bpy.types.Operator):
    """将当前数据块链接到场景中的曲线物体，允许原生编辑模式操作。物体变换不会改变合成图形"""
    bl_idname = "node.motion_shape_object"
    bl_label = "创建共享曲线物体"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        if editable(context):
            _, curve = curve_source(context.space_data.edit_tree)
            return bool(usable(curve) and context.scene.is_editable and not object_for(context.scene, curve))
        return False

    def execute(self, context):
        _, curve = curve_source(context.space_data.edit_tree)
        link_curve(context.scene, curve)
        self.report({'INFO'}, "已共享曲线数据，物体变换不传入合成器")
        return {'FINISHED'}


class NODE_OT_motion_vector_curve(bpy.types.Operator):
    """添加矢量曲线并连接轮廓。采样曲线提供切向，同一曲线数据块提供局部形状"""
    bl_idname = "node.motion_vector_curve"
    bl_label = "添加矢量曲线"
    bl_options = {'UNDO'}
    stroke: BoolProperty(name="使用描边轮廓", default=False)

    @classmethod
    def poll(cls, context):
        return (editable(context) and not active_vector(context.space_data.edit_tree)
                and usable(curve_source(context.space_data.edit_tree)[1]))

    def execute(self, context):
        tree = context.space_data.edit_tree
        source, _ = curve_source(tree)
        try:
            node = add_vector(tree, context.scene, source, self.stroke, preview=True)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'} if node else {'CANCELLED'}


def preset(layout, kind, *, vector=False, place=False):
    label = "矢量曲线" if vector else KINDS[kind]
    op = layout.operator("node.motion_shape", text=label, translate=False)
    op.kind, op.vector, op.place, op.complete = kind, vector, place, False
    return op


class NODE_MT_motion_shape_primitives(bpy.types.Menu):
    bl_idname = "NODE_MT_motion_shape_primitives"
    bl_label = "基本体"

    def draw(self, context):
        self.layout.operator_context = 'INVOKE_REGION_WIN'
        for kind in KINDS:
            preset(self.layout, kind, place=True)


def draw_package_tools(self, context):
    # The shared Blender menu supplies the exact package key only at its own root.
    if getattr(context, "qx_path", None) != KEY or not editable(context):
        return
    col = self.layout.column()
    col.operator_context = 'INVOKE_REGION_WIN'
    op = col.operator("node.motion_shape", text="新建钢笔路径", icon='GREASEPENCIL')
    op.kind, op.place, op.sketch = "path", True, True
    col.menu("NODE_MT_motion_shape_primitives")
    col.operator("node.mg_title", text="逐字动画", icon="FONT_DATA")
    preset(col, "path", vector=True, place=True)
    col.separator()


class NODE_PT_motion_shapes(bpy.types.Panel):
    bl_idname = 'NODE_PT_motion_shapes'
    bl_label = "运动图形 · 形状"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "运动图形"

    @classmethod
    def poll(cls, context):
        return context.space_data.tree_type == 'CompositorNodeTree' and bpy.qcycles_nodes.is_trusted()

    def draw(self, context):
        layout = self.layout
        if not editable(context):
            layout.label(text="请先新建或选择可编辑的合成节点树", icon='INFO')
            return
        tree = context.space_data.edit_tree
        current = active_shape(tree)
        vector = active_vector(tree)
        binding = current or vector
        pen_node = binding if binding and binding.select and usable(binding.curve) else None
        drafting = pen.sketching(pen_node)
        if pen_node:
            label = "返回钢笔画布" if drafting else "钢笔画布"
            layout.operator("node.mg_action", text=label, icon='GREASEPENCIL').action = 'CANVAS'
        else:
            op = layout.operator("node.motion_shape", text="新建钢笔路径", icon='GREASEPENCIL')
            op.kind, op.sketch = 'path', True
        if binding and (not binding.curve or not binding.inputs[8 if vector else 0].is_linked):
            box = layout.box()
            box.label(text="当前节点 · 画布与曲线")
            if not binding.curve:
                grid = box.grid_flow(columns=2, even_columns=True, row_major=True, align=True)
                for kind, label in KINDS.items():
                    op = grid.operator("node.motion_shape", text="绑定"+label)
                    op.kind, op.complete, op.vector = kind, True, bool(vector)
            else:
                op = box.operator("node.motion_shape", text="连接画布", icon='ADD')
                op.kind, op.complete, op.vector = "path", True, bool(vector)
        if not drafting:
            preview.tools(layout, tree)
            stack.tools(layout, tree)
            stroke.tools(layout, tree)
            motion.tools(layout, tree)
            if tree.nodes.active and tree.nodes.active.get("qx_package") == KEY:
                status = bpy.qcycles_nodes.status(KEY)
                if status["requests"]:
                    backend = "CUDA" if status["backend"] == "GPU" else "CPU"
                    if status["fallback"]:
                        reason = {"GPU_OOM": "显存不足", "GPU_UNAVAILABLE": "未找到可用设备",
                                  "UNSUPPORTED": "此请求不支持 GPU"}
                        backend += " · " + reason.get(status["fallback"], status["fallback"])
                    layout.label(text="本包最近请求 · " + backend, icon='INFO')
        if pen_node:
            pen.panel(layout, context, pen_node)
            if drafting:
                return
        layout.label(text="新建基本体", icon='CURVE_BEZCURVE')
        grid = layout.grid_flow(columns=2, even_columns=True, row_major=True, align=True)
        for key in KINDS:
            preset(grid, key)
        preset(layout, "path", vector=True)
        layout.label(text="F9 调整尺寸、圆角与顶点数")
        source, curve = curve_source(tree)
        if not source:
            layout.label(text="选择形状或采样曲线节点", icon='INFO')
            return
        if vector and not vector.outputs[0].is_linked:
            layout.label(text="将图像接入查看器预览挤出", icon='INFO')
        if vector and vector.inputs[0].is_linked:
            layout.label(text="外部轮廓仅在输入图像时覆盖曲线", icon='INFO')
        if usable(curve) and not vector:
            layout.separator()
            layout.label(text="矢量曲线 · 合成挤出和倒角")
            row = layout.row(align=True)
            if any(s.use_cyclic_u for s in curve.splines):
                row.operator("node.motion_vector_curve", text="从填充").stroke = False
            row.operator("node.motion_vector_curve", text="从描边").stroke = True
            if not current:
                layout.label(text="轮廓用局部坐标，切向用采样输出")
        if current:
            layout.separator()
            layout.label(text="从遮罩添加样式", icon='COLOR')
            grid = layout.grid_flow(columns=2, even_columns=True, row_major=True, align=True)
            for key, label in PAINT.items():
                grid.operator("node.motion_paint", text=label).effect = key
        if usable(curve):
            layout.separator()
            if len(curve.splines) == 1 and (not binding or (not pen.editing(binding) and not curve.shape_keys)):
                layout.prop(source, "show_curve_gizmo", text="原生查看器操控器")
            box = layout.box()
            box.label(text="原生三维曲线 · 共享数据", icon='OUTLINER_OB_CURVE')
            obj = object_for(context.scene, curve)
            if obj:
                box.label(text=obj.name, icon='OBJECT_DATA')
            else:
                box.operator("node.motion_shape_object")
            box.prop(curve, "extrude", text="挤出")
            if curve.bevel_mode == 'ROUND':
                box.prop(curve, "bevel_depth", text="倒角深度")
                box.prop(curve, "bevel_resolution", text="倒角细分")
            else:
                box.label(text="请在曲线属性中设置倒角轮廓")
            box.label(text="仅影响共享物体，不影响合成遮罩")


classes = (*preview.classes, *stack.classes, *stroke.classes, motion.NODE_OT_mg_title, motion.NODE_OT_mg_effect, pen.IMAGE_PT_mg_pen, pen.NODE_OT_mg_hint, pen.NODE_OT_mg_action, pen.NODE_OT_mg_pen, pen.NODE_OT_mg_radius, NODE_OT_motion_shape, NODE_OT_motion_paint, NODE_OT_motion_object, NODE_OT_motion_vector_curve,
           NODE_MT_motion_shape_primitives, NODE_PT_motion_shapes)


def register():
    api = getattr(bpy, "qcycles_nodes", None)
    required = {"worker_memory_v1", "initially_hidden_inputs_v1", "socket_ui_v1", "curve_splines_v1", "curve_defaults_v1", "node_trust_v1", "socket_schema_v1", "color_device_v1", "curve_2d_v1", "curve_shape_keys_v1",
                "node_description_v1", "label_translations_v1", "resource_policy_v1", "worker_warning_v1"}
    if getattr(api, "PROTOCOL", None) != 1 or not required.issubset(getattr(api, "FEATURES", ())):
        raise RuntimeError("UNSUPPORTED_HOST")
    if not api.is_trusted():
        raise RuntimeError("NODE_EXTENSIONS_DISABLED")
    api.register_node_module(__name__, __file__, curve_factories={
        "path": default_curve, "path_fx": default_curve, "vector_curve": default_curve,
        "vector_stack": default_curve, "stroke_style": default_curve})
    done = []
    try:
        for cls in classes:
            bpy.utils.register_class(cls)
            done.append(cls)
        pen.register()
        bpy.types.NODE_MT_qcycles.prepend(draw_package_tools)
    except Exception:
        pen.unregister()
        for cls in reversed(done):
            bpy.utils.unregister_class(cls)
        api.unregister_node_module(__name__)
        raise


def unregister():
    pen.unregister()
    bpy.types.NODE_MT_qcycles.remove(draw_package_tools)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    bpy.qcycles_nodes.unregister_node_module(__name__)
