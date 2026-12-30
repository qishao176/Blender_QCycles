# SPDX-FileCopyrightText: 2011-2022 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import bpy
from bpy.types import Operator
from bpy.props import EnumProperty, IntProperty, StringProperty

from bpy.app.translations import pgettext_tip as tip_


class CYCLES_OT_prewarm_optix_cache(Operator):
    """QCycles: Prewarm built-in Cycles OptiX render kernels and denoisers in the configured driver caches. """ \
        """Runs synchronously without rendering a scene. Excludes OSL shaders and custom OSL cameras"""
    bl_idname = "cycles.prewarm_optix_cache"
    bl_label = "Prewarm OptiX Render Kernels"

    cpu_threads: IntProperty(
        name="CPU Threads",
        description="QCycles: Compilation threads per device. Negative values reserve that many logical "
                    "CPUs, zero uses all available CPUs. Driver-managed compilation may differ",
        default=-2)

    device_id: StringProperty(
        name="Device ID",
        description="QCycles: Cycles OptiX device ID, or leave empty to warm all available OptiX devices")

    geometry_profile: IntProperty(
        name="Geometry Profile",
        description="Profile number from the OptiX warm-up log. 1 selects static triangles, 0 selects all",
        min=0, max=16, default=0)
    method: EnumProperty(
        name="Render Method",
        items=(('ALL', "All", ""), ('MNEE', "MNEE", ""), ('PHOTON', "Photon", ""),
               ('LIGHT_TRACING', "Light Tracing", ""),
               ('PT', "Path Tracing", "Prewarm the standard path tracing pipelines")),
        default='ALL')
    shading: EnumProperty(
        name="Shading",
        items=(('ALL', "All", ""), ('SVM', "Standard", ""),
               ('SUBSURFACE', "Subsurface", ""), ('RAYTRACE', "Ray Tracing Nodes", "")),
        default='ALL')

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        for prop in ("device_id", "cpu_threads", "geometry_profile", "method", "shading"):
            layout.prop(self, prop)
        if self.geometry_profile == 0 and self.method == 'ALL' and self.shading == 'ALL':
            layout.label(text="Includes OptiX denoisers", icon='INFO')
        layout.label(text="Compilation runs synchronously.")
        layout.label(text="Progress is shown in the system console.")

    def execute(self, context):
        import _cycles
        try:
            _cycles.prewarm_optix_cache(
                self.device_id, self.cpu_threads, self.geometry_profile, self.method, self.shading)
        except RuntimeError as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, "OptiX render kernel warm-up completed")
        return {'FINISHED'}


class CYCLES_OT_use_shading_nodes(Operator):
    """Enable nodes on a light"""
    bl_idname = "cycles.use_shading_nodes"
    bl_label = "Use Nodes"

    @classmethod
    def poll(cls, context):
        return getattr(context, "light", False)

    def execute(self, context):
        if context.light:
            context.light.use_nodes = True

        return {'FINISHED'}


class CYCLES_OT_denoise_animation(Operator):
    "Denoise rendered animation sequence using current scene and view " \
        "layer settings. Requires denoising data passes and output to " \
        "OpenEXR multilayer files"
    bl_idname = "cycles.denoise_animation"
    bl_label = "Denoise Animation"

    input_filepath: StringProperty(
        name='Input Filepath',
        description='File path for image to denoise. If not specified, uses the render file path and frame range from the scene',
        default='',
        subtype='FILE_PATH')

    output_filepath: StringProperty(
        name='Output Filepath',
        description='If not specified, renders will be denoised in-place',
        default='',
        subtype='FILE_PATH')

    def execute(self, context):
        import os

        preferences = context.preferences
        scene = context.scene
        view_layer = context.view_layer

        in_filepath = self.input_filepath
        out_filepath = self.output_filepath

        in_filepaths = []
        out_filepaths = []

        if in_filepath != '':
            # Denoise a single file
            if out_filepath == '':
                out_filepath = in_filepath

            in_filepaths.append(in_filepath)
            out_filepaths.append(out_filepath)
        else:
            # Denoise animation sequence with expanded frames matching
            # Blender render output file naming.
            in_filepath = scene.render.filepath
            if out_filepath == '':
                out_filepath = in_filepath

            # Backup since we will overwrite the scene path temporarily
            original_filepath = scene.render.filepath

            for frame in range(scene.frame_start, scene.frame_end + 1):
                scene.render.filepath = in_filepath
                filepath = scene.render.frame_path(frame=frame)
                in_filepaths.append(filepath)

                if not os.path.isfile(filepath):
                    scene.render.filepath = original_filepath
                    err_msg = tip_("Frame '%s' not found, animation must be complete") % filepath
                    self.report({'ERROR'}, err_msg)
                    return {'CANCELLED'}

                scene.render.filepath = out_filepath
                filepath = scene.render.frame_path(frame=frame)
                out_filepaths.append(filepath)

            scene.render.filepath = original_filepath

        # Run denoiser
        # TODO: support cancel and progress reports.
        import _cycles
        try:
            _cycles.denoise(preferences.as_pointer(),
                            scene.as_pointer(),
                            view_layer.as_pointer(),
                            input=in_filepaths,
                            output=out_filepaths)
        except Exception as e:
            self.report({'ERROR'}, str(e))
            return {'FINISHED'}

        self.report({'INFO'}, "Denoising completed")
        return {'FINISHED'}


class CYCLES_OT_merge_images(Operator):
    "Combine OpenEXR multi-layer images rendered with different sample " \
        "ranges into one image with reduced noise"
    bl_idname = "cycles.merge_images"
    bl_label = "Merge Images"

    input_filepath1: StringProperty(
        name='Input Filepath',
        description='File path for image to merge',
        default='',
        subtype='FILE_PATH')

    input_filepath2: StringProperty(
        name='Input Filepath',
        description='File path for image to merge',
        default='',
        subtype='FILE_PATH')

    output_filepath: StringProperty(
        name='Output Filepath',
        description='File path for merged image',
        default='',
        subtype='FILE_PATH')

    def execute(self, context):
        in_filepaths = [self.input_filepath1, self.input_filepath2]
        out_filepath = self.output_filepath

        import _cycles
        try:
            _cycles.merge(input=in_filepaths, output=out_filepath)
        except Exception as e:
            self.report({'ERROR'}, str(e))
            return {'FINISHED'}

        return {'FINISHED'}


classes = (
    CYCLES_OT_prewarm_optix_cache,
    CYCLES_OT_use_shading_nodes,
    CYCLES_OT_denoise_animation,
    CYCLES_OT_merge_images
)


def register():
    from bpy.utils import register_class
    for cls in classes:
        register_class(cls)


def unregister():
    from bpy.utils import unregister_class
    for cls in classes:
        unregister_class(cls)
