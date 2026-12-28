# SPDX-License-Identifier: GPL-2.0-or-later
"""One explicit Viewer action. Do not force composition or change execution settings."""
import bpy
from .i18n import tr
from bpy.props import IntProperty

from .shapes import KEY


def source(tree):
    if (not bpy.qcycles_nodes.is_trusted() or not tree or tree.bl_idname != 'CompositorNodeTree'
            or not tree.is_editable or tree.is_evaluated):
        return None
    node = tree.nodes.active
    if not node or not node.select or not node.outputs:
        return None
    if node.bl_idname == 'CompositorNodeQXExternal' and node.get('qx_package') == KEY:
        return node
    if (node.bl_idname == 'CompositorNodeGroup' and node.node_tree
            and isinstance(node.get('mg_capacity'), int) and node.inputs.get('进度')
            and node.inputs.get('文字') and node.inputs['文字'].type == 'STRING'):
        return node
    return None


def location(tree, node):
    # Position in tree coordinates, even when the source is inside a frame.
    x, y = node.location_absolute
    x += node.width + 75
    scale = bpy.context.preferences.system.ui_scale
    blocked = []
    for other in tree.nodes:
        if other.type == 'FRAME':
            continue
        left, top = other.location_absolute
        if left + other.width + 35 > x and left < x + 195:
            blocked.append((top, max(105, other.dimensions.y / scale)))
    for top, height in sorted(blocked, reverse=True):
        if y - 110 < top and y > top - height - 28:
            y = top - height - 28
    return x, y


def preview(tree, output=0):
    """Activate an existing exact Viewer branch or add one to an unused input."""
    node = source(tree)
    if not node or output < 0 or output >= len(node.outputs):
        raise ValueError(tr('Select a valid Motion Graphics output'))
    socket = node.outputs[output]
    if not socket.enabled or socket.type not in {'RGBA', 'VALUE'}:
        raise ValueError(tr('This output cannot connect to the Viewer'))
    links = socket.links
    viewer = next((link.to_node for link in links
                   if link.is_valid and not link.is_muted and not link.to_node.mute
                   and link.to_node.bl_idname == 'CompositorNodeViewer'
                   and link.to_socket == link.to_node.inputs[0]), None)
    if not viewer and len(links) >= socket.link_limit:
        raise ValueError(tr('Output link limit reached'))
    nodes = tree.nodes
    selected = {n.as_pointer() for n in nodes if n.select}
    created = None
    try:
        if viewer is None:
            xy = location(tree, node)
            created = viewer = nodes.new('CompositorNodeViewer')
            viewer.location = xy
            # Never let Blender remove a pre-existing output link to make room.
            if not tree.links.new(socket, viewer.inputs[0], verify_limits=False):
                raise RuntimeError(tr('Could not connect the Viewer'))
        # Blender keeps the active output when focus returns to a normal node.
        nodes.active = viewer
        tree.update_tag()
        return viewer
    except Exception:
        if created is not None:
            nodes.remove(created)
        raise
    finally:
        nodes.active = node
        for n in nodes:
            wanted = n.as_pointer() in selected
            if n.select != wanted:
                n.select = wanted


def editor(ctx):
    space = ctx.space_data
    if (space and space.type == 'NODE_EDITOR' and space.tree_type == 'CompositorNodeTree'
            and space.node_tree_sub_type == 'SCENE' and not bpy.app.is_job_running('RENDER')):
        # A pinned tree can differ from the scene's active compositor. Do
        # not silently switch effects or override a disabled preview flag.
        effect = ctx.scene.compositor_effects.active
        if effect and effect.enable_for_preview and effect.node_group == space.node_tree:
            return space.edit_tree
    return None


class NODE_OT_mg_preview(bpy.types.Operator):
    """Connect the output to a Viewer and preserve backdrop, selection and auto-run settings"""
    bl_idname = 'node.mg_preview'
    bl_label = 'Preview Node'
    bl_options = {'UNDO'}

    output: IntProperty(default=0, min=0, options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, ctx):
        if source(editor(ctx)) is not None:
            return True
        cls.poll_message_set(tr('Select a Motion Graphics node in the active preview-enabled scene effect'))
        return False

    def execute(self, ctx):
        try:
            preview(editor(ctx), self.output)
        except (ValueError, RuntimeError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if not getattr(ctx.scene.render, 'use_auto_compositing', True):
            self.report({'INFO'}, tr('Viewer connected. Click Run in the compositor to update'))
        return {'FINISHED'}


class NODE_MT_mg_preview(bpy.types.Menu):
    bl_idname = 'NODE_MT_mg_preview'
    bl_label = 'Choose Preview Output'

    def draw(self, ctx):
        node = source(editor(ctx))
        if node:
            for i, socket in enumerate(node.outputs):
                if socket.enabled and socket.type in {'RGBA', 'VALUE'}:
                    self.layout.operator('node.mg_preview', text=socket.name).output = i


def tools(layout, tree):
    node = source(tree)
    if not node:
        return
    row = layout.row(align=True)
    row.operator('node.mg_preview', icon='HIDE_OFF').output = 0
    if len(node.outputs) > 1:
        row.menu('NODE_MT_mg_preview', text='', icon='DOWNARROW_HLT')


classes = (NODE_OT_mg_preview, NODE_MT_mg_preview)
