# SPDX-FileCopyrightText: 2011-2022 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from bl_operators.presets import AddPresetBase
from bpy.types import Operator


class AddPresetIntegrator(AddPresetBase, Operator):
    '''Add an Integrator Preset'''
    bl_idname = "render.cycles_integrator_preset_add"
    bl_label = "Add Integrator Preset"
    preset_menu = "CYCLES_PT_integrator_presets"

    preset_defines = [
        "cycles = bpy.context.scene.cycles"
    ]

    preset_values = [
        "cycles.max_bounces",
        "cycles.diffuse_bounces",
        "cycles.glossy_bounces",
        "cycles.transmission_bounces",
        "cycles.volume_bounces",
        "cycles.transparent_max_bounces",
        "cycles.use_far_origin_precision",
        "cycles.caustics_reflective",
        "cycles.caustics_refractive",
        "cycles.blur_glossy",
        "cycles.use_fast_gi",
        "cycles.ao_bounces",
        "cycles.ao_bounces_render",
    ]

    preset_subdir = "cycles/integrator"


def apply_photon_preset(cycles, preset):
    """Apply a bundled photon preset without touching camera sampling or individual lights."""
    fast = preset == 'FAST'
    fog = preset == 'FOG'
    sharp = preset == 'HIGH_PRECISION_SHARP'
    if sharp:
        cycles.caustics_method = 'PHOTON'
        cycles.caustics_reflective = True
        cycles.caustics_refractive = True
        cycles.blur_glossy = 0.0
        cycles.use_photon_ser = True
        cycles.photon_cache_order = 'BEFORE'
        cycles.use_photon_cache = True
        cycles.photon_denoising_strength = 5
        cycles.caustics_volume_spread = 5.0
        cycles.use_photon_neighbor_selection = True
        cycles.photon_neighbor_samples = 32
    cycles.photon_caustics_count = 16384 if fast else 65536
    cycles.photon_caustics_update_interval = 1
    cycles.use_photon_query_index = True
    cycles.photon_caustics_separate_sampling = True
    cycles.photon_caustics_sampling_budget = 'INDEPENDENT'
    cycles.photon_caustics_samples = 512
    cycles.photon_caustics_footprint = 'DIFFERENTIAL' if fog or sharp else 'GAUSSIAN_SURFACE_DENSITY'
    cycles.gaussian_surface_support = 0.05
    cycles.gaussian_surface_neighbors = 8 if fast else 16
    cycles.use_photon_denoising = True
    cycles.photon_denoising_method = 'OPTIX'
    cycles.use_photon_pass_denoising = True
    cycles.use_photon_spectral_differentials = True
    cycles.photon_caustics_radius = 0.2 if fog else 0.02
    cycles.photon_caustics_min_radius = 0.005
    cycles.photon_caustics_gather_max = 0
    cycles.photon_caustics_roughness_spread = 1.0
    cycles.photon_caustics_scatter = 0.0
    cycles.photon_caustics_differential_scatter = 0.0
    cycles.photon_caustics_noise_strength = 0.0
    cycles.photon_caustics_ellipse_noise_strength = 0.0
    cycles.use_photon_adaptive_radius = not fast
    cycles.photon_adaptive_neighbors = 16
    cycles.photon_adaptive_max_scale = 2.0
    cycles.photon_reconstruction_method = 'ELLIPSE_COVERAGE'
    cycles.photon_reconstruction_pilot_scale = 4.0
    cycles.use_photon_cell_statistics = True
    cycles.use_photon_neural_bandwidth = False
    cycles.photon_reconstruction_filter = 'LEGACY'
    cycles.photon_reconstruction_normal_angle = 0.5235987901687622
    cycles.use_photon_beam_continuity = True
    cycles.use_photon_gradient_guard = True
    cycles.photon_gradient_strength = 1.0
    cycles.use_photon_guiding = True
    cycles.use_photon_area_guiding = False


class AddPresetPhoton(AddPresetBase, Operator):
    '''QCycles: Add a Photon Preset'''
    bl_idname = "render.cycles_photon_preset_add"
    bl_label = "Add Photon Preset"
    preset_menu = "CYCLES_PT_photon_presets"
    preset_defines = ["cycles = bpy.context.scene.cycles"]
    preset_values = [
        "cycles.photon_caustics_count",
        "cycles.photon_caustics_update_interval",
        "cycles.photon_caustics_separate_sampling",
        "cycles.photon_caustics_sampling_budget",
        "cycles.photon_caustics_samples",
        "cycles.photon_caustics_footprint",
        "cycles.use_photon_denoising",
        "cycles.photon_denoising_method",
        "cycles.photon_denoising_strength",
        "cycles.use_photon_pass_denoising",
        "cycles.gaussian_surface_support",
        "cycles.gaussian_surface_neighbors",
        "cycles.use_photon_spectral_differentials",
        "cycles.photon_caustics_radius",
        "cycles.photon_caustics_min_radius",
        "cycles.photon_caustics_gather_max",
        "cycles.photon_caustics_roughness_spread",
        "cycles.photon_caustics_scatter",
        "cycles.photon_caustics_differential_scatter",
        "cycles.photon_caustics_noise_strength",
        "cycles.photon_caustics_ellipse_noise_strength",
        "cycles.use_photon_adaptive_radius",
        "cycles.photon_adaptive_neighbors",
        "cycles.photon_adaptive_max_scale",
        "cycles.photon_reconstruction_method",
        "cycles.photon_reconstruction_pilot_scale",
        "cycles.use_photon_cell_statistics",
        "cycles.use_photon_neural_bandwidth",
        "cycles.use_photon_neighbor_selection",
        "cycles.photon_neighbor_samples",
        "cycles.use_photon_ser",
        "cycles.use_photon_query_index",
        "cycles.photon_reconstruction_filter",
        "cycles.photon_reconstruction_normal_angle",
        "cycles.use_photon_beam_continuity",
        "cycles.use_photon_gradient_guard",
        "cycles.photon_gradient_strength",
        "cycles.use_photon_guiding",
        "cycles.use_photon_area_guiding",
    ]
    preset_subdir = "cycles/photon"


class AddPresetSampling(AddPresetBase, Operator):
    '''Add a Sampling Preset'''
    bl_idname = "render.cycles_sampling_preset_add"
    bl_label = "Add Sampling Preset"
    preset_menu = "CYCLES_PT_sampling_presets"

    preset_defines = [
        "cycles = bpy.context.scene.cycles"
    ]

    preset_values = [
        "cycles.use_adaptive_sampling",
        "cycles.samples",
        "cycles.adaptive_threshold",
        "cycles.adaptive_min_samples",
        "cycles.time_limit",
        "cycles.use_denoising",
        "cycles.denoiser",
        "cycles.denoising_input_passes",
        "cycles.denoising_prefilter",
        "cycles.denoising_quality",
    ]

    preset_subdir = "cycles/sampling"


class AddPresetViewportSampling(AddPresetBase, Operator):
    '''Add a Viewport Sampling Preset'''
    bl_idname = "render.cycles_viewport_sampling_preset_add"
    bl_label = "Add Viewport Sampling Preset"
    preset_menu = "CYCLES_PT_viewport_sampling_presets"

    preset_defines = [
        "cycles = bpy.context.scene.cycles"
    ]

    preset_values = [
        "cycles.use_preview_adaptive_sampling",
        "cycles.preview_samples",
        "cycles.preview_adaptive_threshold",
        "cycles.preview_adaptive_min_samples",
        "cycles.use_preview_denoising",
        "cycles.preview_denoiser",
        "cycles.preview_denoising_input_passes",
        "cycles.preview_denoising_prefilter",
        "cycles.preview_denoising_quality",
        "cycles.preview_denoising_start_sample",
    ]

    preset_subdir = "cycles/viewport_sampling"


class AddPresetPerformance(AddPresetBase, Operator):
    '''Add an Performance Preset'''
    bl_idname = "render.cycles_performance_preset_add"
    bl_label = "Add Performance Preset"
    preset_menu = "CYCLES_PT_performance_presets"

    preset_defines = [
        "render = bpy.context.scene.render",
        "cycles = bpy.context.scene.cycles",
    ]

    preset_values = [
        "render.threads_mode",
        "render.use_persistent_data",
        "cycles.debug_use_spatial_splits",
        "cycles.debug_use_compact_bvh",
        "cycles.debug_use_hair_bvh",
        "cycles.debug_bvh_time_steps",
        "cycles.tile_size",
        "cycles.deep_tile_budget_mb",
    ]

    preset_subdir = "cycles/performance"


classes = (
    AddPresetIntegrator,
    AddPresetPhoton,
    AddPresetSampling,
    AddPresetViewportSampling,
    AddPresetPerformance,
)


def register():
    from bpy.utils import register_class
    for cls in classes:
        register_class(cls)


def unregister():
    from bpy.utils import unregister_class
    for cls in classes:
        unregister_class(cls)


if __name__ == "__main__":
    register()
