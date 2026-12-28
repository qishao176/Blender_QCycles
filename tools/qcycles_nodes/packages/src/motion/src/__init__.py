# SPDX-License-Identifier: GPL-2.0-or-later
import bpy
from .i18n import tr
from . import i18n, pen, motion, preview, stack, stroke
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty
from .shapes import (default_curve, KEY, KINDS, PAINT, active_shape, active_vector, create, add_style,
                     size, curve_source, usable, add_vector, object_for, link_curve)


def editable(context):
    space = context.space_data
    return (getattr(space, 'type', None) == 'NODE_EDITOR' and space.tree_type == 'CompositorNodeTree'
            and space.edit_tree is not None and space.edit_tree.is_editable
            and bpy.qcycles_nodes.is_trusted())


class NODE_OT_motion_shape(bpy.types.Operator):
    """Create a 2D Bezier curve. Adjust it with F9 or edit it in the Viewer"""
    bl_idname = "node.motion_shape"
    bl_label = 'Create Motion Shape'
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(name='Primitives', items=[(k, v, "") for k, v in KINDS.items()])
    vector: BoolProperty(name='Vector Curve', options={'HIDDEN', 'SKIP_SAVE'})
    sketch: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})
    shared: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})
    place: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})
    pos: FloatVectorProperty(size=2, options={'HIDDEN', 'SKIP_SAVE'})
    complete: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})
    w: FloatProperty(name='Width', min=.01, default=300)
    h: FloatProperty(name='Height', min=.01, default=200)
    radius: FloatProperty(name='Corner Radius', min=0, default=0)
    sides: IntProperty(name='Sides', min=3, max=4096, default=5)
    inner: FloatProperty(name='Inner Radius Ratio', min=.001, max=1, default=.48, subtype='FACTOR')
    rotation: FloatProperty(name='Rotation', subtype='ANGLE')
    x: FloatProperty(name='Center X')
    y: FloatProperty(name='Center Y')
    preview: BoolProperty(name='Create Viewer If Missing', default=True)

    @classmethod
    def poll(cls, context):
        return editable(context)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        if self.shared:
            layout.label(text='Use the selected curve without changing its points')
            layout.prop(self, "preview")
            return
        if not self.complete:
            layout.prop(self, "kind")
        for prop in ("w", "h"):
            layout.prop(self, prop)
        if self.kind in ('rounded', 'polygon', 'star'):
            layout.prop(self, "radius")
        if self.kind in ('polygon', 'star'):
            layout.prop(self, "sides", text='Points' if self.kind == 'star' else 'Sides')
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
            self.report({'WARNING'}, tr('Select the shape to initialize'))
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
                    self.report({'WARNING'}, tr('Select a 2D Bezier curve with at least two points per spline, or deselect it to create a path'))
                    return {'CANCELLED'}
                add_vector(tree, context.scene, source, location=(x, y), preview=self.preview)
            else:
                create(tree, context.scene, self.kind, (x,y), target, self.preview,
                       vector=self.vector, link_object=not self.sketch, w=self.w, h=self.h, radius=self.radius, sides=self.sides,
                       inner=self.inner, rotation=self.rotation, x=self.x, y=self.y)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        if self.sketch:
            result = bpy.ops.node.mg_action('EXEC_DEFAULT', False, action='SKETCH')
            if 'FINISHED' in result and blank:
                pen.blank_preview(tree.nodes.active)
            if 'FINISHED' not in result:
                self.report({'WARNING'}, tr('Curve created. Enlarge the editor to open the Pen Canvas'))
            return {'FINISHED'}
        if self.shared:
            self.report({'INFO'}, tr('Curve linked. Connect Vector Curve to a Viewer to preview extrusion'))
        elif not target:
            self.report({'INFO'}, tr('F9 adjusts the shape. Home frames all nodes'))
        return {'FINISHED'}


class NODE_OT_motion_paint(bpy.types.Operator):
    """Branch from the mask without replacing existing output links"""
    bl_idname = "node.motion_paint"
    bl_label = 'Add Shape Style'
    bl_options = {'UNDO'}
    effect: EnumProperty(name='Style', items=[(k, v, "") for k,v in PAINT.items()])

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
    """Link the curve to the scene for Edit Mode. Object transforms do not affect the composite"""
    bl_idname = "node.motion_shape_object"
    bl_label = 'Create Shared Curve Object'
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
        self.report({'INFO'}, tr('Curve linked. Object transforms do not affect the composite'))
        return {'FINISHED'}


class NODE_OT_motion_vector_curve(bpy.types.Operator):
    """Use the sampled tangent and the local shape of the shared curve for extrusion"""
    bl_idname = "node.motion_vector_curve"
    bl_label = 'Add Vector Curve'
    bl_options = {'UNDO'}
    stroke: BoolProperty(name='Use Stroke Outline', default=False)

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
    label = 'Vector Curve' if vector else KINDS[kind]
    op = layout.operator("node.motion_shape", text=tr(label), translate=False)
    op.kind, op.vector, op.place, op.complete = kind, vector, place, False
    return op


class NODE_MT_motion_shape_primitives(bpy.types.Menu):
    bl_idname = "NODE_MT_motion_shape_primitives"
    bl_label = 'Primitives'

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
    op = col.operator("node.motion_shape", text='New Pen Path', icon='GREASEPENCIL')
    op.kind, op.place, op.sketch = "path", True, True
    col.menu("NODE_MT_motion_shape_primitives")
    col.operator("node.mg_title", text='Text Animator', icon="FONT_DATA")
    preset(col, "path", vector=True, place=True)
    col.separator()


class NODE_PT_motion_shapes(bpy.types.Panel):
    bl_idname = 'NODE_PT_motion_shapes'
    bl_label = 'Motion Graphics · Shapes'
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = 'Motion Graphics'

    @classmethod
    def poll(cls, context):
        return context.space_data.tree_type == 'CompositorNodeTree' and bpy.qcycles_nodes.is_trusted()

    def draw(self, context):
        layout = self.layout
        if not editable(context):
            layout.label(text='Create or select an editable compositor tree', icon='INFO')
            return
        tree = context.space_data.edit_tree
        current = active_shape(tree)
        vector = active_vector(tree)
        binding = current or vector
        pen_node = binding if binding and binding.select and usable(binding.curve) else None
        drafting = pen.sketching(pen_node)
        if pen_node:
            label = 'Resume Pen Canvas' if drafting else 'Pen Canvas'
            layout.operator("node.mg_action", text=label, icon='GREASEPENCIL').action = 'CANVAS'
        else:
            op = layout.operator("node.motion_shape", text='New Pen Path', icon='GREASEPENCIL')
            op.kind, op.sketch = 'path', True
        if binding and (not binding.curve or not binding.inputs[8 if vector else 0].is_linked):
            box = layout.box()
            box.label(text='Active Node · Canvas and Curve')
            if not binding.curve:
                grid = box.grid_flow(columns=2, even_columns=True, row_major=True, align=True)
                for kind, label in KINDS.items():
                    op = grid.operator("node.motion_shape", text=tr('Bind ')+tr(label))
                    op.kind, op.complete, op.vector = kind, True, bool(vector)
            else:
                op = box.operator("node.motion_shape", text='Connect Canvas', icon='ADD')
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
                        reason = {"GPU_OOM": tr('Out of GPU memory'), "GPU_UNAVAILABLE": tr('No compatible device'),
                                  "UNSUPPORTED": tr('GPU unavailable for this request')}
                        backend += " · " + reason.get(status["fallback"], status["fallback"])
                    layout.label(text=tr('Last request · ') + backend, icon='INFO')
        if pen_node:
            pen.panel(layout, context, pen_node)
            if drafting:
                return
        layout.label(text='New Primitive', icon='CURVE_BEZCURVE')
        grid = layout.grid_flow(columns=2, even_columns=True, row_major=True, align=True)
        for key in KINDS:
            preset(grid, key)
        preset(layout, "path", vector=True)
        layout.label(text='F9 adjusts size, corners and points')
        source, curve = curve_source(tree)
        if not source:
            layout.label(text='Select a shape or sampled curve node', icon='INFO')
            return
        if vector and not vector.outputs[0].is_linked:
            layout.label(text='Connect Image to a Viewer to see extrusion', icon='INFO')
        if vector and vector.inputs[0].is_linked:
            layout.label(text='An image input overrides the curve outline', icon='INFO')
        if usable(curve) and not vector:
            layout.separator()
            layout.label(text='Vector Curve · Extrude and Bevel')
            row = layout.row(align=True)
            if any(s.use_cyclic_u for s in curve.splines):
                row.operator("node.motion_vector_curve", text='From Fill').stroke = False
            row.operator("node.motion_vector_curve", text='From Stroke').stroke = True
            if not current:
                layout.label(text='Local outline with sampled tangent')
        if current:
            layout.separator()
            layout.label(text='Style from Mask', icon='COLOR')
            grid = layout.grid_flow(columns=2, even_columns=True, row_major=True, align=True)
            for key, label in PAINT.items():
                grid.operator("node.motion_paint", text=label).effect = key
        if usable(curve):
            layout.separator()
            if len(curve.splines) == 1 and (not binding or (not pen.editing(binding) and not curve.shape_keys)):
                layout.prop(source, "show_curve_gizmo", text='Native Viewer Gizmo')
            box = layout.box()
            box.label(text='3D Curve · Shared Data', icon='OUTLINER_OB_CURVE')
            obj = object_for(context.scene, curve)
            if obj:
                box.label(text=obj.name, icon='OBJECT_DATA')
            else:
                box.operator("node.motion_shape_object")
            box.prop(curve, "extrude", text='Extrude')
            if curve.bevel_mode == 'ROUND':
                box.prop(curve, "bevel_depth", text='Bevel Depth')
                box.prop(curve, "bevel_resolution", text='Bevel Resolution')
            else:
                box.label(text='Set the bevel profile in Curve Properties')
            box.label(text='Only affects the shared 3D object')


classes = (*preview.classes, *stack.classes, *stroke.classes, motion.NODE_OT_mg_title, motion.NODE_OT_mg_effect, pen.IMAGE_PT_mg_pen, pen.NODE_OT_mg_hint, pen.NODE_OT_mg_action, pen.NODE_OT_mg_pen, pen.NODE_OT_mg_radius, pen.NODE_OT_mg_handles, pen.NODE_OT_mg_transform, NODE_OT_motion_shape, NODE_OT_motion_paint, NODE_OT_motion_object, NODE_OT_motion_vector_curve,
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
        i18n.register()
        for cls in classes:
            bpy.utils.register_class(cls)
            done.append(cls)
        pen.register()
        bpy.types.NODE_MT_qcycles.prepend(draw_package_tools)
    except Exception:
        pen.unregister()
        i18n.unregister()
        for cls in reversed(done):
            bpy.utils.unregister_class(cls)
        api.unregister_node_module(__name__)
        raise


def unregister():
    pen.unregister()
    i18n.unregister()
    bpy.types.NODE_MT_qcycles.remove(draw_package_tools)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    bpy.qcycles_nodes.unregister_node_module(__name__)
