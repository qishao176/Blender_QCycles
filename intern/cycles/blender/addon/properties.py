# SPDX-FileCopyrightText: 2011-2022 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)
from bpy.app.translations import (
    contexts as i18n_contexts,
    pgettext_n as n_,
    pgettext_rpt as rpt_,
)

from math import pi

import warnings

# enums

from . import engine
from . import camera
from .translations import CONTEXT as photon_caustics_context

enum_devices = (
    ('CPU', "CPU", "Use CPU for rendering"),
    ('GPU', "GPU Compute",
        "Use GPU compute device for rendering, configured in the system tab in the user preferences"),
)

enum_bvh_layouts = (
    ('BVH2', "BVH2", "", 1),
    ('EMBREE', "Embree", "", 4),
)

enum_bvh_types = (
    ('DYNAMIC_BVH', "Dynamic BVH", "Objects can be individually updated, at the cost of slower render time"),
    ('STATIC_BVH', "Static BVH", "Any object modification requires a complete BVH rebuild, but renders faster"),
)

enum_filter_types = (
    ('BOX', "Box", "Box filter"),
    ('GAUSSIAN', "Gaussian", "Gaussian filter"),
    ('BLACKMAN_HARRIS', "Blackman-Harris", "Blackman-Harris filter"),
)

enum_overscan_modes = (
    ('PERCENTAGE', "Percentage", "QCycles: Use the same overscan percentage on all four sides"),
    ('PIXELS', "Pixels", "QCycles: Set overscan pixels independently for each side"),
)

enum_curve_shape = (
    ('RIBBONS',
     "Rounded Ribbons",
     "Render curves as flat ribbons with rounded normals, for fast rendering"),
    ('THICK',
     "3D Curves",
     "Render curves as circular 3D geometry, for accurate results when viewing closely"),
    ('THICK_LINEAR',
     "Linear 3D Curves",
     "Render curves as circular 3D geometry, with linear interpolation between control points, for fast rendering"),
)

enum_use_layer_samples = (
    ('USE', "Use", "Per render layer number of samples override scene samples"),
    ('BOUNDED', "Bounded", "Bound per render layer number of samples by global samples"),
    ('IGNORE', "Ignore", "Ignore per render layer number of samples"),
)


def enum_sampling_pattern(self, context):
    prefs = context.preferences
    use_debug = prefs.experimental.use_cycles_debug and prefs.view.show_developer_ui

    items = [
        ('AUTOMATIC',
         n_("Automatic"),
         n_("Use a blue-noise sampling pattern, which optimizes the frequency distribution of noise, for random sampling. For viewport rendering, optimize first sample quality for interactive preview"),
         5)]

    debug_items = [
        ('SOBOL_BURLEY',
         n_("Sobol-Burley"),
         n_("Use on-the-fly computed Owen-scrambled Sobol for random sampling"),
         0),
        ('TABULATED_SOBOL',
         n_("Tabulated Sobol"),
         n_("Use pre-computed tables of Owen-scrambled Sobol for random sampling"),
         1),
        ('BLUE_NOISE',
         n_("Blue-Noise (pure)"),
         n_("Use a blue-noise pattern, which optimizes the frequency distribution of noise, for random sampling"),
         2),
        ('BLUE_NOISE_FIRST',
         n_("Blue-Noise (first)"),
         n_("Use a blue-noise pattern for the first sample, then use Tabulated Sobol for the remaining samples, for random sampling"),
         3),
        ('BLUE_NOISE_ROUND',
         n_("Blue-Noise (round)"),
         n_("Use a blue-noise sequence with a length rounded up to the next power of 2, for random sampling"),
         4),
    ]

    non_debug_items = [
        ('TABULATED_SOBOL',
         n_("Classic"),
         n_("Use pre-computed tables of Owen-scrambled Sobol for random sampling"),
         1),
        ('BLUE_NOISE',
         n_("Blue-Noise"),
         n_("Use a blue-noise pattern, which optimizes the frequency distribution of noise, for random sampling"),
         2),
    ]

    if use_debug:
        return items + debug_items
    else:
        return items + non_debug_items


enum_emission_sampling = (
    ('NONE',
     'None',
     "Do not use this surface as a light for sampling",
     0),
    ('AUTO',
     'Auto',
     "Automatically determine if the surface should be treated as a light for sampling, based on estimated emission intensity",
     1),
    ('FRONT',
     'Front',
     "Treat only front side of the surface as a light, usually for closed meshes whose interior is not visible",
     2),
    ('BACK',
     'Back',
     "Treat only back side of the surface as a light for sampling",
     3),
    ('FRONT_BACK',
     'Front and Back',
     "Treat surface as a light for sampling, emitting from both the front and back side",
     4),
)

enum_volume_sampling = (
    ('DISTANCE',
     "Distance",
     "Use distance sampling, best for dense volumes with lights far away"),
    ('EQUIANGULAR',
     "Equiangular",
     "Use equiangular sampling, best for volumes with low density with light inside or near the volume"),
    ('MULTIPLE_IMPORTANCE',
     "Multiple Importance",
     "Combine distance and equiangular sampling for volumes where neither method is ideal"),
)

enum_volume_interpolation = (
    ('LINEAR', "Linear", "Good smoothness and speed"),
    ('CUBIC', "Cubic", "Smoothed high quality interpolation, but slower")
)

enum_world_mis = (
    ('NONE',
     "None",
     "Do not sample the background, faster but might cause noise for non-solid backgrounds"),
    ('AUTOMATIC',
     "Auto",
     "Automatically try to determine the best setting"),
    ('MANUAL',
     "Manual",
     "Manually set the resolution of the sampling map, higher values are slower and require more memory but reduce noise"))

enum_device_type = (
    ('CPU', "CPU", "CPU", 0),
    ('CUDA', "CUDA", "CUDA", 1),
    ('OPTIX', "OptiX", "OptiX", 3),
    ('HIP', "HIP", "HIP", 4),
    ('METAL', "Metal", "Metal", 5),
    ('ONEAPI', "oneAPI", "oneAPI", 6)
)

enum_texture_limit = (
    ('OFF', "No Limit", "No texture size limit", 0),
    ('128', "128", "Limit texture size to 128 pixels", 1),
    ('256', "256", "Limit texture size to 256 pixels", 2),
    ('512', "512", "Limit texture size to 512 pixels", 3),
    ('1024', "1024", "Limit texture size to 1024 pixels", 4),
    ('2048', "2048", "Limit texture size to 2048 pixels", 5),
    ('4096', "4096", "Limit texture size to 4096 pixels", 6),
    ('8192', "8192", "Limit texture size to 8192 pixels", 7),
)


enum_fast_gi_method = (
    ('REPLACE', "Replace", "Replace global illumination with ambient occlusion after a specified number of bounces"),
    ('ADD', "Add", "Add ambient occlusion to diffuse surfaces"),
)

# NOTE: Identifiers are expected to be an upper case version of identifiers from  `Pass::get_type_enum()`
enum_view3d_shading_render_pass = (
    ('', "General", ""),

    ('COMBINED', "Combined", "Show the Combined Render pass"),
    ('EMISSION', "Emission", "Show the Emission render pass"),
    ('BACKGROUND', "Background", "Show the Background render pass"),
    ('AO', "Ambient Occlusion", "Show the Ambient Occlusion render pass"),
    ('SHADOW_CATCHER', "Shadow Catcher", "Show the Shadow Catcher render pass"),
    ('CAUSTICS', "Photon", "QCycles: Show the caustics render pass; switching this native pass restarts sampling"),

    ('', "Light", ""),

    ('DIFFUSE_DIRECT', "Diffuse Direct", "Show the Diffuse Direct render pass"),
    ('DIFFUSE_INDIRECT', "Diffuse Indirect", "Show the Diffuse Indirect render pass"),
    ('DIFFUSE_COLOR', "Diffuse Color", "Show the Diffuse Color render pass"),

    ('SUBSURFACE_DIRECT', "SSS Direct", "QCycles: Show the SSS Direct render pass"),
    ('SUBSURFACE_INDIRECT', "SSS Indirect", "QCycles: Show the SSS Indirect render pass"),
    ('SUBSURFACE_COLOR', "SSS Color", "QCycles: Show the SSS Color render pass"),

    ('GLOSSY_DIRECT', "Glossy Direct", "Show the Glossy Direct render pass"),
    ('GLOSSY_INDIRECT', "Glossy Indirect", "Show the Glossy Indirect render pass"),
    ('GLOSSY_COLOR', "Glossy Color", "Show the Glossy Color render pass"),

    ('', "", ""),

    ('TRANSMISSION_DIRECT', "Transmission Direct", "Show the Transmission Direct render pass"),
    ('TRANSMISSION_INDIRECT', "Transmission Indirect", "Show the Transmission Indirect render pass"),
    ('TRANSMISSION_COLOR', "Transmission Color", "Show the Transmission Color render pass"),

    ('VOLUME_DIRECT', "Volume Direct", "Show the Volume Direct render pass"),
    ('VOLUME_INDIRECT', "Volume Indirect", "Show the Volume Indirect render pass"),

    ('', "Data", ""),

    ('POSITION', "Position", "Show the Position render pass"),
    ('NORMAL', "Normal", "Show the Normal render pass"),
    ('UV', "UV", "Show the UV render pass"),
    ('MIST', "Mist", "Show the Mist render pass"),
    ('DENOISING_ALBEDO', "Denoising Albedo", "Albedo pass used by denoiser"),
    ('DENOISING_SPECULAR_ALBEDO', "Denoising Specular Albedo", "Specular albedo pass used by denoiser"),
    ('DENOISING_NORMAL', "Denoising Normal", "Normal pass used by denoiser"),
    ('DENOISING_ROUGHNESS', "Denoising Roughness", "Roughness pass used by denoiser"),
    ('DENOISING_DEPTH', "Denoising Depth", "Depth pass used by denoiser"),
    ('DENOISING_BACKWARD_MOTION', "Denoising Backward Motion", "Backward motion pass used by denoiser"),
    ('DENOISING_SPECULAR_MOTION', "Denoising Specular Motion", "Specular motion pass used by denoiser"),
    ('SAMPLE_COUNT', "Sample Count", "Per-pixel number of samples"),
)

enum_view3d_debug_render_pass = (
    ('MOTION', "Vector", "Show motion vectors"),

    ('VOLUME_SCATTER', "Volume Scatter", "Show the contribution of scattered ray in volume"),
    ('VOLUME_TRANSMIT', "Volume Transmit", "Show the contribution of transmitted ray in volume"),
    ('VOLUME_MAJORANT', "Volume Majorant", "Show the majorant transmittance of the volume")
)

enum_guiding_distribution = (
    ('PARALLAX_AWARE_VMM', "Parallax-Aware VMM", "Use Parallax-aware von Mises-Fisher models as directional distribution", 0),
    ('DIRECTIONAL_QUAD_TREE', "Directional Quad Tree", "Use Directional Quad Trees as directional distribution", 1),
    ('VMM', "VMM", "Use von Mises-Fisher models as directional distribution", 2),
)

enum_guiding_directional_sampling_types = (
    ('MIS',
     "Diffuse Product MIS",
     "Guided diffuse BSDF component based on the incoming light distribution and the cosine product (closed form product)",
     0),
    ('RIS',
     "Re-sampled Importance Sampling",
     "Perform RIS sampling to guided based on the product of the incoming light distribution and the BSDF",
     1),
    ('ROUGHNESS',
     "Roughness-based",
     "Adjust the guiding probability based on the roughness of the material components",
     2),
)


def enum_openimagedenoise_denoiser(self, context):
    import _cycles
    if _cycles.with_openimagedenoise:
        return [('OPENIMAGEDENOISE', "OpenImageDenoise",
                 n_("Use Intel OpenImageDenoise AI denoiser"), 4)]
    return []


def enum_dlss_denoiser(self, context):
    import _cycles
    if _cycles.with_dlss and (not context or bool(
            context.preferences.addons[__package__].preferences.get_devices_for_type('CUDA'))):
        return [('DLSS', "DLSS",
                 n_("Use NVIDIA DLSS Ray Reconstruction"), 8)]
    return []


def enum_optix_denoiser(self, context):
    if not context or bool(context.preferences.addons[__package__].preferences.get_devices_for_type('OPTIX')):
        return [('OPTIX', "OptiX", n_(
            "Use the OptiX AI denoiser with GPU acceleration, only available on NVIDIA GPUs when configured in the system tab in the user preferences"), 2)]
    return []


def enum_preview_denoiser(self, context):
    optix_items = enum_optix_denoiser(self, context)
    oidn_items = enum_openimagedenoise_denoiser(self, context)
    dlss_items = enum_dlss_denoiser(self, context)

    if len(optix_items) or len(oidn_items) or len(dlss_items):
        items = [
            ('AUTO',
             "Automatic",
             n_("Use GPU accelerated denoising if supported, for the best performance. "
                "Prefer OpenImageDenoise over OptiX"),
             0)]
    else:
        items = [('AUTO', "None", n_("Blender was compiled without a viewport denoiser"), 0)]

    items += optix_items
    items += oidn_items
    items += dlss_items
    return items


def enum_denoiser(self, context):
    items = enum_optix_denoiser(self, context)
    items += enum_openimagedenoise_denoiser(self, context)
    # Upstream offers DLSS in the viewport. Only the final render option is ours.
    if enum_dlss_denoiser(self, context):
        items.append(('DLSS', "DLSS", n_("QCycles: Use NVIDIA DLSS Ray Reconstruction for final renders"), 8))
    return items


enum_denoising_input_passes = (
    ('RGB', "None", "Do not use utility passes for denoising", 1),
    ('RGB_ALBEDO', "Albedo", "Use albedo pass for denoising", 2),
    ('RGB_ALBEDO_NORMAL', "Albedo and Normal", "Use albedo and normal passes for denoising", 3),
)

enum_denoising_prefilter = (
    ('NONE',
     "None",
     "No prefiltering, use when guiding passes are noise-free",
     1),
    ('FAST',
     "Fast",
     "Denoise color and guiding passes together. Improves quality when guiding passes are noisy using least amount of extra processing time",
     2),
    ('ACCURATE',
     "Accurate",
     "Prefilter noisy guiding passes before denoising color. Improves quality when guiding passes are noisy using extra processing time",
     3),
)

enum_denoising_quality = (
    ('HIGH',
     "High",
     "High quality",
     1),
    ('BALANCED',
     "Balanced",
     "Balanced between performance and quality",
     2),
    ('FAST',
     "Fast",
     "High performance",
     3),
)
enum_denoising_upscale_quality = (
    ('NONE',
     "None",
     "Highest quality without upscaling",
     0),
    ('QUALITY',
     "Quality",
     "Offers higher image quality than balanced mode",
     1),
    ('BALANCED',
     "Balanced",
     "Offers both optimized performance and image quality",
     2),
    ('PERFORMANCE',
     "Performance",
     "Offers a higher performance boost than balanced mode",
     3),
    ('ULTRA_PERFORMANCE',
     "Ultra Performance",
     "Offers the highest performance boost",
     4),
)

enum_direct_light_sampling_type = (
    ('MULTIPLE_IMPORTANCE_SAMPLING',
     "Multiple Importance Sampling",
     "Multiple importance sampling is used to combine direct light contributions from next-event estimation and forward path tracing",
     0),
    ('FORWARD_PATH_TRACING',
     "Forward Path Tracing",
     "Direct light contributions are only sampled using forward path tracing",
     1),
    ('NEXT_EVENT_ESTIMATION',
     "Next-Event Estimation",
     "Direct light contributions are only sampled using next-event estimation",
     2),
)


def update_render_passes(self, context):
    # The edited layer may belong to a scene other than the active window's.
    # The native method refreshes all layers of its owning scene.
    scene = self.id_data if isinstance(self.id_data, bpy.types.Scene) else context.scene
    if scene.view_layers:
        scene.view_layers[0].update_render_passes()


def update_render_engine(self, context):
    scene = context.scene
    scene.update_render_engine()


def update_preview_denoising(self, _context):
    # A scripted toggle may have no UI notifier. Refresh the evaluated settings
    # of the owning scene, including when another scene is active after undo.
    self.id_data.update_tag()


def overscan_controls_enabled(self):
    if getattr(self, "overscan_mode", 'PERCENTAGE') == 'PIXELS':
        return any(
            getattr(self, prop_name) > 0
            for prop_name in ("overscan_left", "overscan_right", "overscan_bottom", "overscan_top")
        )

    return getattr(self, "overscan_size", 0.0) > 0.0


def update_overscan_controls(self, context):
    enabled = overscan_controls_enabled(self)
    if getattr(self, "use_overscan", False) != enabled:
        self.use_overscan = enabled
        return

    update_render_engine(self, context)


def update_world(self, context):
    # Force a depsgraph update, because add-on properties don't.
    # (at least not from the UI, see #138071)
    context.scene.world.update_tag()


def set_transform_preview_pause(self, value, current_value, is_set):
    warnings.warn(
        "'CyclesRenderSettings.preview_pause' has no effect anymore and will "
        "be removed in a future version, use RegionView3D.pause_render instead",
        DeprecationWarning,
        stacklevel=2,
    )
    return value

# Keep enum strings alive: Blender retains callback item pointers.
_PHOTON_RENDER_ORDERS = (
    ('BEFORE', "Before Sampling", "QCycles: Calculate caustics before native lighting", 0),
    ('AFTER', "After Sampling", "QCycles: Calculate caustics after native lighting", 1),
    ('SIMULTANEOUS', "Simultaneous", "QCycles: Alternate native lighting and caustic samples", 2),
)


def photon_render_order_items(self, context):
    sequential = self.use_auto_tile or (self.caustics_method == 'PHOTON' and self.use_photon_denoising)
    return _PHOTON_RENDER_ORDERS[:2] if sequential else _PHOTON_RENDER_ORDERS


def photon_render_order_get(self):
    value = self.get('photon_cache_order', 2 if self.caustics_method == 'LIGHT_TRACING' else 0)
    if (self.use_auto_tile or (self.caustics_method == 'PHOTON' and self.use_photon_denoising)) and value == 2:
        return 0
    return value


def photon_render_order_set(self, value):
    self['photon_cache_order'] = value


def caustics_participation_update(self, context):
    # Persistent Data must reevaluate the owner's Cycles properties before the next render.
    owner = self.id_data
    owner.update_tag(refresh={'OBJECT'} if isinstance(owner, bpy.types.Object) else set())


def caustics_method_update(self, context):
    caustics_participation_update(self, context)
    if any(layer.cycles.use_pass_gaussian_surface for layer in self.id_data.view_layers):
        update_render_passes(self, context)


def dlss_preview_density_get(settings):
    # Preserve the pixel count chosen by older .blend files until the slider is edited.
    if "dlss_preview_density" in settings:
        return settings["dlss_preview_density"]
    return {'NONE': 100.0, 'QUALITY': 100.0 * 4 / 9, 'BALANCED': 33.64,
            'PERFORMANCE': 25.0, 'ULTRA_PERFORMANCE': 100.0 / 9}.get(
                settings.preview_denoising_upscale_quality, 33.64)


def dlss_preview_density_set(settings, value):
    settings["dlss_preview_density"] = value


class CyclesRenderSettings(bpy.types.PropertyGroup):
    __slots__ = ()

    device: EnumProperty(
        name="Device",
        description="Device to use for rendering",
        items=enum_devices,
        default='CPU',
        update=update_render_passes,
    )
    shading_system: BoolProperty(
        name="Open Shading Language",
        description="Use Open Shading Language",
    )

    preview_pause: BoolProperty(
        name="Pause Preview",
        description="Deprecated, this has no effect anymore. Use RegionView3D.pause_render instead",
        set_transform=set_transform_preview_pause,
    )

    use_denoising: BoolProperty(
        name="Use Denoising",
        description="Denoise the rendered image",
        default=True,
        update=update_render_passes,
    )
    denoiser: EnumProperty(
        name="Denoiser",
        description="Denoise the image with the selected denoiser. "
        "For denoising the image after rendering",
        items=enum_denoiser,
        default=4,  # Use integer to avoid error in builds without OpenImageDenoise.
        update=update_render_passes,
    )
    denoising_prefilter: EnumProperty(
        name="Denoising Prefilter",
        description="Prefilter noisy guiding (albedo and normal) passes to improve denoising quality when using OpenImageDenoise",
        items=enum_denoising_prefilter,
        default='ACCURATE',
    )
    denoising_quality: EnumProperty(
        name="Denoising Quality",
        description="Overall denoising quality when using OpenImageDenoise",
        items=enum_denoising_quality,
        default='HIGH',
    )
    denoising_input_passes: EnumProperty(
        name="Denoising Input Passes",
        description="Passes used by the denoiser to distinguish noise from shader and geometry detail",
        items=enum_denoising_input_passes,
        default='RGB_ALBEDO_NORMAL',
    )
    denoising_use_gpu: BoolProperty(
        name="Denoise on GPU",
        description="Perform denoising on GPU devices configured in the system tab in the user preferences. This is significantly faster than on CPU, but requires additional GPU memory. When large scenes need more GPU memory, this option can be disabled",
        default=False,
    )

    use_preview_denoising: BoolProperty(
        name="Use Viewport Denoising",
        description="Denoise the image in the 3D viewport",
        default=False,
        update=update_preview_denoising,
    )
    preview_denoiser: EnumProperty(
        name="Viewport Denoiser",
        description="Denoise the image after each preview update with the selected denoiser",
        items=enum_preview_denoiser,
        default=0,
        update=update_preview_denoising,
    )
    preview_denoising_prefilter: EnumProperty(
        name="Viewport Denoising Prefilter",
        description="Prefilter noisy guiding (albedo and normal) passes to improve denoising quality when using OpenImageDenoise",
        items=enum_denoising_prefilter,
        default='FAST',
    )
    preview_denoising_quality: EnumProperty(
        name="Viewport Denoising Quality",
        description="Overall denoising quality when using OpenImageDenoise",
        items=enum_denoising_quality,
        default='BALANCED',
    )
    preview_denoising_input_passes: EnumProperty(
        name="Viewport Denoising Input Passes",
        description="Passes used by the denoiser to distinguish noise from shader and geometry detail",
        items=enum_denoising_input_passes,
        default='RGB_ALBEDO',
    )
    preview_denoising_start_sample: IntProperty(
        name="Start Denoising",
        description="Sample to start denoising the preview at",
        min=0, max=(1 << 24),
        default=1,
    )
    preview_denoising_use_gpu: BoolProperty(
        name="Denoise Preview on GPU",
        description="Perform denoising on GPU devices configured in the system tab in the user preferences. This is significantly faster than on CPU, but requires additional GPU memory. When large scenes need more GPU memory, this option can be disabled",
        default=True,
    )
    dlss_progressive: BoolProperty(
        update=caustics_participation_update,
        name="Progressive Accumulation",
        description="QCycles: Use real-time DLSS while navigating and accumulate samples when still. "
                    "With this off, Light Edit restarts viewport sampling instead of reusing samples",
        default=False,
    )
    dlss_reduce_navigation: BoolProperty(
        description="QCycles: Lower DLSS input resolution while moving the view",
        update=caustics_participation_update,
        name="Reduce Density During Navigation",
        default=False,
    )
    dlss_navigation_density: FloatProperty(
        description="QCycles: Percentage of output pixels sampled during navigation",
        update=caustics_participation_update,
        name="Navigation Density", subtype='PERCENTAGE', min=1, max=100, default=15,
    )
    dlss_preview_density: FloatProperty(
        update=caustics_participation_update,
        name="Sampling Density", subtype='PERCENTAGE', min=1, max=100, default=33.64,
        description="QCycles: Percentage of output pixels traced per sample before DLSS reconstruction",
        get=dlss_preview_density_get, set=dlss_preview_density_set,
    )
    dlss_render_density: FloatProperty(
        name="Sampling Density", subtype='PERCENTAGE', min=1, max=100, default=100,
        description="QCycles: Percentage of output pixels traced per sample. DLSS reuses history between samples even at full density",
        update=caustics_participation_update,
    )
    dlss_animation_first_samples: IntProperty(
        name="First Frame Samples",
        description="QCycles: Camera samples for stills, the first animation frame and frames without valid history",
        min=1, max=(1 << 24), default=64,
        update=caustics_participation_update,
    )
    dlss_animation_next_samples: IntProperty(
        name="Subsequent Frame Samples",
        description="QCycles: Camera samples for each consecutive frame with valid history. Increase for fast motion or newly visible detail",
        min=1, max=(1 << 24), default=8,
        update=caustics_participation_update,
    )
    dlss_denoise_passes: BoolProperty(
        name="DLSS Denoise Passes",
        description="QCycles: Share temporal reconstruction with Combined for lighting passes, light groups and LPE contributions. Deep EXR samples stay raw",
        default=False,
        update=caustics_participation_update,
    )
    preview_denoising_upscale_quality: EnumProperty(
        name="Viewport Denoising Upscale Quality",
        description="Overall upscale factor and denoising quality when using DLSS",
        items=enum_denoising_upscale_quality,
        default='BALANCED',
    )

    samples: IntProperty(
        name="Samples",
        description="Number of samples to render for each pixel",
        min=1, max=(1 << 24),
        default=4096,
    )
    preview_samples: IntProperty(
        name="Viewport Samples",
        description="Number of samples to render in the viewport, unlimited if 0",
        min=0,
        soft_min=1,
        max=(1 << 24),
        default=1024,
    )

    use_sample_subset: BoolProperty(
        name="Use Sample Subset",
        description="Render a subset of the specified max samples. Typically used for distributed rendering across multiple devices",
        default=False,
    )

    sample_offset: IntProperty(
        name="Sample Subset Offset",
        description="0-based index of sample to start rendering from",
        min=0, max=(1 << 24),
        default=0,
    )

    sample_subset_length: IntProperty(
        name="Sample Subset Length",
        description="The number of samples to render in this subset",
        min=1, max=(1 << 24),
        default=2048,
    )

    time_limit: FloatProperty(
        name="Time Limit",
        description="Limit the render time (excluding synchronization time). "
        "Zero disables the limit",
        min=0.0,
        default=0.0,
        step=100.0,
        unit='TIME_ABSOLUTE',
    )

    sampling_pattern: EnumProperty(
        name="Sampling Pattern",
        description="Random sampling pattern used by the integrator",
        items=enum_sampling_pattern,
        default=5,
    )

    scrambling_distance: FloatProperty(
        name="Scrambling Distance",
        default=1.0,
        min=0.0,
        soft_max=1.0,
        description="Reduce randomization between pixels to improve GPU rendering performance, at the cost of possible rendering artifacts if set too low",
    )
    preview_scrambling_distance: BoolProperty(
        name="Scrambling Distance viewport",
        default=False,
        description="Uses the Scrambling Distance value for the viewport. Faster but may flicker",
    )

    auto_scrambling_distance: BoolProperty(
        name="Automatic Scrambling Distance",
        default=False,
        description="Automatically reduce the randomization between pixels to improve GPU rendering performance, at the cost of possible rendering artifacts",
    )

    use_layer_samples: EnumProperty(
        name="Layer Samples",
        description="How to use per view layer sample settings",
        items=enum_use_layer_samples,
        default='USE',
    )

    light_sampling_threshold: FloatProperty(
        name="Light Sampling Threshold",
        description="Probabilistically terminate light samples when the light contribution is below this threshold (more noise but faster rendering). "
        "Zero disables the test and never ignores lights",
        min=0.0,
        max=1.0,
        default=0.01,
    )

    use_adaptive_sampling: BoolProperty(
        name="Use Adaptive Sampling",
        description="Automatically reduce the number of samples per pixel based on estimated noise level",
        default=True,
    )
    adaptive_threshold: FloatProperty(
        name="Adaptive Sampling Threshold",
        description="Noise level step to stop sampling at, lower values reduce noise at the cost of render time. Zero for automatic setting based on number of AA samples",
        min=0.0,
        max=1.0,
        soft_min=0.001,
        default=0.01,
        precision=4,
    )
    adaptive_min_samples: IntProperty(
        name="Adaptive Min Samples",
        description="Minimum AA samples for adaptive sampling, to discover noisy features before stopping sampling. Zero for automatic setting based on noise threshold",
        min=0,
        max=4096,
        default=0,
    )

    use_preview_adaptive_sampling: BoolProperty(
        name="Use Adaptive Sampling",
        description="Automatically reduce the number of samples per pixel based on estimated noise level, for viewport renders",
        default=True,
    )
    preview_adaptive_threshold: FloatProperty(
        name="Adaptive Sampling Threshold",
        description="Noise level step to stop sampling at, lower values reduce noise at the cost of render time. Zero for automatic setting based on number of AA samples, for viewport renders",
        min=0.0,
        max=1.0,
        soft_min=0.001,
        default=0.1,
        precision=4,
    )
    preview_adaptive_min_samples: IntProperty(
        name="Adaptive Min Samples",
        description="Minimum AA samples for adaptive sampling, to discover noisy features before stopping sampling. Zero for automatic setting based on noise threshold, for viewport renders",
        min=0,
        max=4096,
        default=0,
    )

    direct_light_sampling_type: EnumProperty(
        name="Direct Light Sampling",
        description="The type of strategy used for sampling direct light contributions",
        items=enum_direct_light_sampling_type,
        default='MULTIPLE_IMPORTANCE_SAMPLING',
    )

    use_light_tree: BoolProperty(
        name="Light Tree",
        description="Sample multiple lights more efficiently based on estimated contribution at every shading point",
        default=True,
    )

    min_light_bounces: IntProperty(
        name="Min Light Bounces",
        description="Minimum number of light bounces. Setting this higher reduces noise in the first bounces, "
        "but can also be less efficient for more complex geometry like curves and volumes",
        min=0, max=1024,
        default=0,
    )
    min_transparent_bounces: IntProperty(
        name="Min Transparent Bounces",
        description="Minimum number of transparent bounces. Setting this higher reduces noise in the first bounces, "
        "but can also be less efficient for more complex geometry like curves and volumes",
        min=0, max=1024,
        default=0,
    )

    caustics_reflective: BoolProperty(
        name="Reflective Caustics",
        description="Use reflective caustics, resulting in a brighter image (more noise but added realism)",
        default=True,
        update=caustics_participation_update,
    )

    caustics_refractive: BoolProperty(
        name="Refractive Caustics",
        description="Use refractive caustics, resulting in a brighter image (more noise but added realism)",
        default=True,
        update=caustics_participation_update,
    )

    use_far_origin_precision: BoolProperty(
        name="Far Origin Precision",
        translation_context=photon_caustics_context,
        description="QCycles: Reduce triangle self-intersections and photon targeting errors far from the world origin",
        default=False,
        update=caustics_participation_update,
    )

    caustics_method: EnumProperty(
        update=caustics_method_update,
        name="Shadow Caustics Method",
        translation_context=photon_caustics_context,
        description="QCycles: Method for lights and objects with Shadow Caustics enabled",
        items=(
            ('MNEE', "Manifold", "Use manifold next-event estimation for shadow caustics", 0),
            ('PHOTON', "Photon",
             "QCycles: Photon reconstruction helps fill broad, reflected and volumetric caustics. "
             "Small radii can leave gaps and large radii soften edges. Supports CPU, CUDA and OptiX", 1),
            ('LIGHT_TRACING', "Light Tracing",
             "QCycles: Light Tracing preserves fine lines and sharp edges in directly visible caustics. "
             "Mirror views and fog can be sparse. Requires CUDA or OptiX and a perspective camera", 2),
        ),
        default='MNEE',
    )

    light_tracing_paths: IntProperty(
        name="Final Light Paths per Round",
        translation_context=photon_caustics_context,
        description="QCycles: Total light paths per projection round in the final render, shared across devices",
        min=1, max=262144, default=65536,
    )

    light_tracing_reflections: BoolProperty(
        name="Mirror Caustics",
        translation_context=photon_caustics_context,
        description="QCycles: Follow ideal camera reflections to the receiver. Zero-radius point and spot lights also support refraction and multiple ideal bounces",
        default=True,
    )

    light_tracing_radius: FloatProperty(
        name="Photon Fallback Radius",
        translation_context=photon_caustics_context,
        description="QCycles: World-space radius for indirect caustics. Subpixel queries use the projected pixel footprint",
        min=1e-6, soft_max=1.0, default=0.0001, precision=6,
        subtype='DISTANCE', unit='LENGTH',
        update=caustics_participation_update,
    )

    light_tracing_preview_paths: IntProperty(
        name="Viewport Light Paths",
        translation_context=photon_caustics_context,
        description="QCycles: Light paths per projection round in the rendered viewport",
        min=1, max=262144, default=32768,
    )

    caustics_volume_spread: FloatProperty(
        name="Volume Spread",
        translation_context=photon_caustics_context,
        description="QCycles: Spread volume caustics only. Photon scales the volume radius. Light Tracing uses a pixel footprint. "
                    "5 is the default. 1 restores the original width. Nonpositive values use 1",
        default=5.0, precision=3, update=caustics_participation_update,
    )

    light_tracing_preview_interval: IntProperty(
        name="Viewport Sample Interval",
        translation_context=photon_caustics_context,
        description="QCycles: Viewport only. At 1 every camera sample gets a light round. Final renders use the chosen light budget",
        min=1, default=1,
    )

    use_photon_adaptive_radius: BoolProperty(
        name="Adaptive Photon Radius",
        translation_context=photon_caustics_context,
        description="QCycles: Expand sparse photon kernels using a local coverage estimate. Independent of emission guiding; adds one neighborhood pass per emission round",
        default=False,
    )
    use_photon_gradient_guard: BoolProperty(
        name="Gradient Protection",
        translation_context=photon_caustics_context,
        description="QCycles: Limit adaptive expansion near reliable photon-flux and color gradients; ignores a statistical noise floor",
        default=True,
    )
    photon_adaptive_neighbors: IntProperty(
        name="Target Photon Neighbors",
        translation_context=photon_caustics_context,
        description="QCycles: Desired local photon coverage; larger values favor smoother reconstruction",
        min=4, max=256, soft_max=64, default=16,
    )
    photon_adaptive_max_scale: FloatProperty(
        name="Maximum Radius Multiplier",
        translation_context=photon_caustics_context,
        description="QCycles: Local Scalar and Adaptive Ellipse Multiplier: maximum expansion of each original ellipse. Regional modes: support relative to Gather Radius. 1 disables reconstruction",
        min=1.0, max=4.0, soft_max=2.0, default=2.0,
    )
    photon_reconstruction_method: EnumProperty(
        name="Reconstruction Method",
        translation_context=photon_caustics_context,
        description="QCycles: Bandwidth estimates preserving individual photon power and path membership",
        items=(
            ('LEGACY', "Local Scalar", "QCycles: Scale the original footprint uniformly using its local neighborhood", 0),
            ('REGIONAL', "Regional Coverage", "QCycles: Use a separate statistical radius and effective weighted coverage to broaden sparse kernels", 1),
            ('ANISOTROPIC', "Regional Anisotropic", "QCycles: Also protect directional gradients and differential structure with independent axis expansion", 2),
            ('ELLIPSE_COVERAGE', "Adaptive Ellipse Multiplier", "QCycles: Choose each photon multiplier from original footprint overlap; keep its ellipse orientation and aspect ratio, using a bounded Gaussian overlap approximation for statistics", 3),
        ), default='LEGACY',
    )
    use_photon_cell_statistics: BoolProperty(
        name="Cell Adaptive Neighborhood",
        translation_context=photon_caustics_context,
        description="QCycles: Share cell occupancy to adapt the statistical search radius; preserves photon power and path identity. Requires statistical radius multiplier above 1",
        default=True,
    )

    use_photon_neural_bandwidth: BoolProperty(
        name="Local Neural Bandwidth",
        translation_context=photon_caustics_context,
        description="QCycles: Use a small pretrained network to refine surface photon width from local coverage, ellipse shape and dispersion",
        default=False,
    )

    use_photon_neighbor_selection: BoolProperty(
        name="Compatibility Neighbor Selection",
        translation_context=photon_caustics_context,
        description="QCycles: Sample ellipse reconstruction statistics from compatible neighbors with probability compensation. Adds variance; does not discard photon illumination or change LPE membership",
        default=False,
    )
    photon_neighbor_samples: IntProperty(
        name="Neighbor Evaluations",
        translation_context=photon_caustics_context,
        description="QCycles: Weighted evaluations from up to 32 pilot candidates per photon; sparse neighborhoods are evaluated exactly",
        min=1, max=32, default=16,
    )
    use_photon_ser: BoolProperty(
        name="OptiX Photon SER",
        translation_context=photon_caustics_context,
        description="QCycles: Reorder photon material shading on supported OptiX devices. Performance depends on shader diversity and live state; CPU and CUDA are unaffected",
        default=False,
    )
    use_photon_query_index: BoolProperty(
        name="Photon Query Index",
        translation_context=photon_caustics_context,
        description="QCycles: Group photon queries by light and surface or volume",
        default=True,
        update=caustics_participation_update,
    )
    photon_reconstruction_pilot_scale: FloatProperty(
        name="Statistical Radius Multiplier",
        translation_context=photon_caustics_context,
        description="QCycles: Statistical radius relative to Gather Radius. Local Scalar: 1 keeps footprint-local statistics; larger values extend coverage statistics while keeping gradient protection local. Larger neighborhoods cost more",
        min=1.0, max=4.0, soft_max=2.0, default=1.0,
    )
    use_photon_beam_continuity: BoolProperty(
        name="Previous Interface Continuity",
        translation_context=photon_caustics_context,
        description="QCycles: Weight regional neighbors by last-interface position, normal derivatives and scattering identity. Uses 48 bytes per reserved record and GPU scratch lane",
        default=False,
    )
    photon_reconstruction_filter: EnumProperty(
        name="Reconstruction Neighbors",
        translation_context=photon_caustics_context,
        description="QCycles: Pilot-neighborhood filter preserving photon power and LPE path membership",
        items=(
            ('LEGACY', "Same Light and Receiver", "QCycles: Use the original local coverage and gradient estimate", 0),
            ('NORMAL', "Last Interface Normal", "QCycles: Also compare the shading normal of the last sampled caster interface", 1),
            ('PATH', "Full Caster Path", "QCycles: Also require the same ordered object, material and scattering events", 2),
            ('PATH_NORMAL', "Caster Path and Normal", "QCycles: Require both matching caster paths and compatible last-interface normals", 3),
        ),
        default='LEGACY',
    )
    photon_reconstruction_normal_angle: FloatProperty(
        name="Interface Normal Angle",
        translation_context=photon_caustics_context,
        description="QCycles: Normal comparison tolerance; interface continuity compares normals predicted from local derivatives",
        subtype='ANGLE', min=0.0, max=pi, soft_max=pi / 2, default=pi / 6,
    )
    photon_gradient_strength: FloatProperty(
        name="Gradient Protection Strength",
        translation_context=photon_caustics_context,
        description="QCycles: How strongly reliable gradients limit radius expansion. 0 is coverage-only reconstruction; does not change photon power",
        min=0.0, soft_max=1.0, default=1.0,
    )

    use_photon_guiding: BoolProperty(
        name="3D Gaussian Emission Guiding",
        translation_context=photon_caustics_context,
        description="QCycles: Guide emission in Light Tracing for stationary zero-radius Point and Spot lights. Photon mode also supports Area and Sun lights",
        default=False,
    )

    use_photon_area_guiding: BoolProperty(
        name="Area Light Texture Importance Sampling",
        translation_context=photon_caustics_context,
        description="QCycles: Learn where to emit on Area lights from actual textured emission and visible caustics; retains uniform exploration and supports zero Spread independently of directional guiding",
        default=False,
    )

    photon_caustics_separate_sampling: BoolProperty(
        name="Separate Photon Sampling",
        update=caustics_participation_update,
        translation_context=photon_caustics_context,
        description="QCycles: Sample ordinary lighting and caustics separately, then combine their normalized estimates",
        default=True,
    )

    photon_caustics_sampling_budget: EnumProperty(
        description="QCycles: Choose whether photons use the scene sample limit or an independent limit",
        name="Photon Sampling Budget",
        update=caustics_participation_update,
        translation_context=photon_caustics_context,
        items=(
            ('SHARED', "Shared Maximum Samples", "QCycles: Use the native maximum sample count for both estimators", 0),
            ('INDEPENDENT', "Independent Maximum Samples", "QCycles: Set the caustic sample limit separately from ordinary lighting", 1),
        ),
        default='SHARED',
    )

    photon_caustics_samples: IntProperty(
        name="Maximum Photon Samples",
        update=caustics_participation_update,
        translation_context=photon_caustics_context,
        description="QCycles: Maximum camera samples for Photon or maximum light rounds for Light Tracing",
        min=1, max=16777216, soft_max=4096, default=256,
    )

    photon_caustics_count: IntProperty(
        name="Photons per Round",
        update=caustics_participation_update,
        translation_context=photon_caustics_context,
        description="QCycles: Number of light paths attempted in each emission round. "
        "More photons reduce noise at the cost of tracing and gathering time",
        min=1024, max=0x1fffffff, soft_max=262144,  # PHOTON_MAX_EMISSIONS
        default=65536,
    )

    photon_caustics_footprint: EnumProperty(
        description="QCycles: Choose how photons are reconstructed on a surface",
        update=caustics_method_update,
        name="Photon Footprint",
        translation_context=photon_caustics_context,
        items=(
            ('FIXED', "Fixed Radius", "QCycles: Reconstruct photons with a fixed circular kernel", 0),
            ('DIFFERENTIAL', "Differential Ellipse",
             "QCycles: Propagate ray differentials through specular surfaces to adapt photon size and shape", 1),
            ('GAUSSIAN_SURFACE_DENSITY', "3D Gaussian Surface Density",
             "QCycles: Estimate caustics at the first diffuse or rough reflective receiver using local 3D Gaussians fitted to photon flux", 2),
        ),
        default='DIFFERENTIAL',
    )

    use_photon_denoising: BoolProperty(
        name="Independent Photon Denoising", translation_context=photon_caustics_context,
        description="QCycles: Denoise photons separately and add them after scene denoising. When disabled, photons follow the scene denoising setting",
        default=False, update=update_render_passes,
    )
    photon_denoising_method: EnumProperty(
        name="Photon Denoiser", translation_context=photon_caustics_context,
        description="QCycles: Filter the completed photon image separately from the scene",
        items=(
            ('OPTIX', "OptiX", "QCycles: Denoise photons with NVIDIA OptiX. Fall back to OpenImageDenoise on CPU or the RGB filter if unavailable", 2),
            ('OPENIMAGEDENOISE', "OpenImageDenoise", "QCycles: Denoise the photon image with OpenImageDenoise on CPU", 3),
            ('RGB', "RGB Color Noise", "QCycles: Reduce color noise in the finished photon image using local RGB contrast", 0),
            ('PRESERVE_HUE', "Preserve Hue", "QCycles: Smooth intensity without changing the color ratios of each pixel", 1),
        ),
        default='OPTIX', update=caustics_participation_update,
    )
    photon_denoising_strength: IntProperty(
        name="Photon Denoising Strength", translation_context=photon_caustics_context,
        description="QCycles: OptiX blends more of the denoised image as strength increases. Level 5 protects color bands and 8 uses the full result. RGB uses more filter steps at higher levels",
        min=1, max=8, default=5, update=caustics_participation_update,
    )
    use_photon_pass_denoising: BoolProperty(
        name="Denoise Photon Passes", translation_context=photon_caustics_context,
        description="QCycles: Apply the same RGB gains to photon contributions in Caustics, Light Groups and LPE",
        default=False, update=caustics_participation_update,
    )
    gaussian_surface_support: FloatProperty(
        name="Maximum Gaussian Support",
        translation_context=photon_caustics_context,
        description="QCycles: Upper bound on three standard deviations in world space before light size scaling",
        subtype='DISTANCE', unit='LENGTH', min=1.0e-6, soft_max=1.0, default=0.05, precision=5,
        update=caustics_participation_update,
    )

    gaussian_surface_neighbors: IntProperty(
        name="Gaussian Target Neighbors",
        translation_context=photon_caustics_context,
        description="QCycles: Target local support for the covariance fit. Smaller values preserve finer detail",
        min=4, max=128, default=16,
        update=caustics_participation_update,
    )

    use_photon_spectral_differentials: BoolProperty(
        name="Spectral Differentials",
        translation_context=photon_caustics_context,
        description="QCycles: Smooth color bands from dispersive glass by extending each photon ellipse along the wavelength differential",
        default=True,
    )

    photon_caustics_gather_max: IntProperty(
        name="Gather Limit",
        translation_context=photon_caustics_context,
        description="QCycles: Maximum photon evaluations per surface shading point across all lights. "
        "0 evaluates all candidates; a finite limit adds sampling variance while preserving mean energy",
        min=0, max=1048576, soft_max=4096, default=0,
    )

    photon_caustics_min_radius: FloatProperty(
        name="Minimum Photon Radius",
        translation_context=photon_caustics_context,
        description="QCycles: Base ellipse semi-axis lower bound; 0 uses five percent of Photon Radius, before adaptive reconstruction",
        min=0.0, soft_max=1.0,
        default=0.0,
        subtype='DISTANCE', unit='LENGTH',
    )

    photon_caustics_radius: FloatProperty(
        name="Photon Radius",
        translation_context=photon_caustics_context,
        description="QCycles: Base world-space radius for photon density estimation before adaptive reconstruction. "
        "Smaller radii preserve detail but require more photons",
        min=1e-6, soft_max=1.0,
        default=0.05,
        subtype='DISTANCE', unit='LENGTH',
    )

    photon_caustics_scatter: FloatProperty(
        name="Photon Scatter",
        translation_context=photon_caustics_context,
        description="QCycles: Smoothly spread photon spots by jittering the lookup in the surface tangent plane. "
        "Measured in photon radii; 0 disables spreading. Use Photon Noise Strength for grains",
        min=0.0, soft_max=1.0,
        default=0.0,
    )

    photon_caustics_differential_scatter: FloatProperty(
        name="Ellipse Scatter Factor",
        translation_context=photon_caustics_context,
        description="QCycles: Independently spread differential photon footprints, including circular fallbacks. "
        "Measured in footprint radii; 0 disables spreading. Does not multiply Photon Scatter",
        min=0.0, soft_max=1.0,
        default=0.25,
    )

    photon_caustics_noise_strength: FloatProperty(
        name="Photon Noise Strength",
        translation_context=photon_caustics_context,
        description="QCycles: Blue-noise grains in fixed-radius surface photons and volume photons. "
        "0 keeps smooth kernels; 1 samples full-height grains. Preserves mean energy and converges with samples; does not enlarge photons",
        min=0.0, soft_max=1.0,
        default=1.0,
    )

    photon_caustics_ellipse_noise_strength: FloatProperty(
        name="Ellipse Photon Noise Factor",
        translation_context=photon_caustics_context,
        description="QCycles: Independent blue-noise grain strength in differential footprint mode, including circular fallbacks. Not a multiplier of Photon Noise Strength",
        min=0.0, soft_max=1.0,
        default=0.25,
    )

    photon_caustics_roughness_spread: FloatProperty(
        name="Rough Photon Spread",
        translation_context=photon_caustics_context,
        description="QCycles: Broaden local footprints around sampled BSDF directions. "
        "Preserves native blue-noise query scatter; bounded to four times Photon Radius before adaptive reconstruction. "
        "0 disables widening, not rough BSDF transport",
        min=0.0, soft_max=1.0,
        default=1.0,
    )

    photon_caustics_update_interval: IntProperty(
        name="Emission Interval",
        translation_context=photon_caustics_context,
        description="QCycles: Camera samples between photon emission rounds. "
        "1 emits a new photon map for every sample; larger values reuse each map longer "
        "to reduce emission overhead, but average fewer independent photon maps",
        min=1, max=4096, soft_max=64,
        default=1,
    )

    blur_glossy: FloatProperty(
        name="Filter Glossy",
        description="Adaptively blur glossy shaders and image textures after blurry bounces, "
        "to reduce noise and improve texture cache efficiency at the cost of accuracy. Lower "
        "this value to render caustics",
        min=0.0, max=10.0,
        default=1.0,
    )

    use_gpu_guiding: BoolProperty(
        name="GPU Surface Path Guiding",
        description="QCycles: Learn a bounded directional distribution on NVIDIA GPUs for reflective surfaces; photon emission keeps its own guiding",
        translation_context=photon_caustics_context,
        default=False,
    )
    gpu_guiding_training_samples: IntProperty(
        name="GPU Guiding Training Samples",
        description="QCycles: Initial camera samples used to update the guide, then freeze it; included in the render sample budget",
        translation_context=photon_caustics_context,
        min=1, soft_max=1024, default=128,
    )
    gpu_guiding_probability: FloatProperty(
        name="GPU Guiding Probability",
        description="QCycles: Fraction sampled from the learned guide; the remaining fraction uses the original BSDF",
        translation_context=photon_caustics_context,
        min=0.0, max=0.9, default=0.5,
    )

    use_guiding: BoolProperty(
        name="Guiding",
        description="Use path guiding for sampling paths. Path guiding incrementally "
        "learns the light distribution of the scene and guides path into directions "
        "with high direct and indirect light contributions",
        default=False,
        update=update_render_passes,
    )

    use_deterministic_guiding: BoolProperty(
        name="Deterministic",
        description="Makes path guiding deterministic which means renderings will be "
        "reproducible with the same pixel values every time. This feature slows down "
        "training",
        default=True,
    )

    guiding_distribution_type: EnumProperty(
        name="Guiding Distribution Type",
        description="Type of representation for the guiding distribution",
        items=enum_guiding_distribution,
        default='PARALLAX_AWARE_VMM',
    )

    guiding_directional_sampling_type: EnumProperty(
        name="Directional Sampling Type",
        description="Type of the directional sampling used for guiding",
        items=enum_guiding_directional_sampling_types,
        default='RIS',
    )

    use_surface_guiding: BoolProperty(
        name="Surface Guiding",
        description="Use guiding when sampling directions on a surface",
        default=True,
    )

    surface_guiding_probability: FloatProperty(
        name="Surface Guiding Probability",
        description="The probability of guiding a direction on a surface",
        min=0.0, max=1.0,
        default=0.5,
    )

    use_volume_guiding: BoolProperty(
        name="Volume Guiding",
        description="Use guiding when sampling directions inside a volume",
        default=True,
    )

    guiding_training_samples: IntProperty(
        name="Training Samples",
        description="The maximum number of samples used for training path guiding. "
        "Higher samples lead to more accurate guiding, however may also unnecessarily slow "
        "down rendering once guiding is accurate enough. "
        "A value of 0 will continue training until the last sample",
        min=0,
        soft_min=1,
        default=128,
    )

    volume_guiding_probability: FloatProperty(
        name="Volume Guiding Probability",
        description="The probability of guiding a direction inside a volume",
        min=0.0, max=1.0,
        default=0.5,
    )

    use_guiding_direct_light: BoolProperty(
        name="Guide Direct Light",
        description="Consider the contribution of directly visible light sources during guiding",
        default=True,
    )

    use_guiding_mis_weights: BoolProperty(
        name="Use MIS Weights",
        description="Use the MIS weight to weight the contribution of directly visible light sources during guiding",
        default=True,
    )

    guiding_roughness_threshold: FloatProperty(
        name="Guiding Roughness Threshold",
        description="The minimal roughness value of a material to apply guiding",
        min=0.0, max=1.0,
        default=0.05,
    )

    max_bounces: IntProperty(
        name="Max Bounces",
        description="Total maximum number of bounces",
        min=0, max=1024,
        default=12,
    )

    diffuse_bounces: IntProperty(
        name="Diffuse Bounces",
        description="Maximum number of diffuse reflection bounces, bounded by total maximum",
        min=0, max=1024,
        default=4,
    )
    glossy_bounces: IntProperty(
        name="Glossy Bounces",
        description="Maximum number of glossy reflection bounces, bounded by total maximum",
        min=0, max=1024,
        default=4,
    )
    transmission_bounces: IntProperty(
        name="Transmission Bounces",
        description="Maximum number of transmission bounces, bounded by total maximum",
        min=0, max=1024,
        default=12,
    )
    volume_bounces: IntProperty(
        name="Volume Bounces",
        description="Maximum number of volumetric scattering events",
        min=0, max=1024,
        default=0,
    )

    transparent_max_bounces: IntProperty(
        name="Transparent Max Bounces",
        description="Maximum number of transparent bounces. This is independent of maximum number of other bounces",
        min=0, max=1024,
        default=8,
    )

    volume_step_rate: FloatProperty(
        name="Step Rate",
        description="Globally adjust detail for volume rendering, on top of automatically estimated step size. "
                    "Higher values reduce render time, lower values render with more detail",
        default=1.0,
        min=0.01, max=100.0, soft_min=0.1, soft_max=10.0, precision=2
    )
    volume_preview_step_rate: FloatProperty(
        name="Step Rate",
        description="Globally adjust detail for volume rendering, on top of automatically estimated step size. "
                    "Higher values reduce render time, lower values render with more detail",
        default=1.0,
        min=0.01, max=100.0, soft_min=0.1, soft_max=10.0, precision=2
    )
    volume_max_steps: IntProperty(
        name="Max Steps",
        description="Maximum number of steps through the volume before giving up, "
        "to avoid extremely long render times with big objects or small step sizes",
        default=1024,
        min=2, max=65536
    )

    volume_biased: BoolProperty(
        name="Biased",
        description="Default volume rendering uses null scattering, which is unbiased and has less artifacts, "
        "but could be noisier. Biased option uses ray marching, with controls for steps size and max steps",
        default=False,
    )

    dicing_rate: FloatProperty(
        name="Dicing Rate",
        description="Multiplier for per object adaptive subdivision size",
        min=0.1, max=1000.0, soft_min=0.5,
        default=1.0,
    )
    preview_dicing_rate: FloatProperty(
        name="Viewport Dicing Rate",
        description="Multiplier for per object adaptive subdivision size in the viewport",
        min=0.1, max=1000.0, soft_min=0.5,
        default=8.0,
    )

    max_subdivisions: IntProperty(
        name="Max Subdivisions",
        description="Stop subdividing when this level is reached even if the dicing rate would produce finer tessellation",
        min=0,
        max=16,
        default=12,
    )

    dicing_camera: PointerProperty(
        name="Dicing Camera",
        description="Camera to use as reference point when subdividing geometry, useful to avoid crawling "
        "artifacts in animations when the scene camera is moving",
        type=bpy.types.Object,
        poll=lambda self, obj: obj.type == 'CAMERA',
    )
    offscreen_dicing_scale: FloatProperty(
        name="Offscreen Dicing Scale",
        description="Multiplier for dicing rate of geometry outside of the camera view. The dicing rate "
        "of objects is gradually increased the further they are outside the camera view. "
        "Lower values provide higher quality reflections and shadows for off screen objects, "
        "while higher values use less memory",
        min=1.0, soft_max=25.0,
        default=4.0,
    )

    film_exposure: FloatProperty(
        name="Exposure",
        description="Image brightness scale",
        min=0.0, soft_max=2**10, max=2**32,
        default=1.0,
    )
    use_overscan: BoolProperty(
        name="Overscan",
        description="QCycles: Internally render past the image border for EXR output while keeping viewport "
        "rendering on the native camera frame",
        default=False,
        update=update_render_engine,
        options={'HIDDEN'},
    )
    overscan_mode: EnumProperty(
        name="Mode",
        description="QCycles: How overscan padding is controlled",
        items=enum_overscan_modes,
        default='PERCENTAGE',
        update=update_overscan_controls,
    )
    overscan_size: FloatProperty(
        name="Overscan Size",
        description="QCycles: Percentage of render size to add as overscan to the internal render buffers, set to 0 to disable",
        min=0.0,
        soft_max=100.0,
        max=100.0,
        default=0.0,
        precision=2,
        subtype='PERCENTAGE',
        update=update_overscan_controls,
    )
    overscan_left: IntProperty(
        name="Left",
        description="QCycles: Additional overscan pixels to render on the left side, set all sides to 0 to disable",
        min=0,
        soft_max=2048,
        max=1048576,
        default=0,
        update=update_overscan_controls,
    )
    overscan_right: IntProperty(
        name="Right",
        description="QCycles: Additional overscan pixels to render on the right side",
        min=0,
        soft_max=2048,
        max=1048576,
        default=0,
        update=update_overscan_controls,
    )
    overscan_bottom: IntProperty(
        name="Bottom",
        description="QCycles: Additional overscan pixels to render on the bottom side",
        min=0,
        soft_max=2048,
        max=1048576,
        default=0,
        update=update_overscan_controls,
    )
    overscan_top: IntProperty(
        name="Top",
        description="QCycles: Additional overscan pixels to render on the top side",
        min=0,
        soft_max=2048,
        max=1048576,
        default=0,
        update=update_overscan_controls,
    )
    film_transparent_glass: BoolProperty(
        name="Transparent Glass",
        description="Render transmissive surfaces as transparent, for compositing glass over another background",
        default=False,
    )
    film_transparent_roughness: FloatProperty(
        name="Transparent Roughness Threshold",
        description="For transparent transmission, keep surfaces with roughness above the threshold opaque",
        min=0.0, max=1.0,
        default=0.1,
    )

    pixel_filter_type: EnumProperty(
        name="Filter Type",
        description="Pixel filter type",
        items=enum_filter_types,
        default='BLACKMAN_HARRIS',
    )

    filter_width: FloatProperty(
        name="Filter Width",
        description="Pixel filter width",
        min=0.01, max=10.0,
        default=1.5,
        subtype='PIXEL'
    )

    use_pixel_jitter: BoolProperty(
        name="Use Pixel Jitter",
        default=False,
    )

    seed: IntProperty(
        name="Seed",
        description="Seed value for integrator to get different noise patterns",
        min=0, max=2147483647,
        default=0,
    )

    use_animated_seed: BoolProperty(
        name="Use Animated Seed",
        description="Use different seed values (and hence noise patterns) at different frames",
        default=False,
    )

    sample_clamp_direct: FloatProperty(
        name="Clamp Direct",
        description="If non-zero, the maximum value for a direct sample, "
        "higher values will be scaled down to avoid too "
        "much noise and slow convergence at the cost of accuracy",
        min=0.0, max=1e8,
        default=0.0,
    )

    sample_clamp_indirect: FloatProperty(
        name="Clamp Indirect",
        description="If non-zero, the maximum value for an indirect sample, "
        "higher values will be scaled down to avoid too "
        "much noise and slow convergence at the cost of accuracy",
        min=0.0, max=1e8,
        default=10.0,
    )

    debug_bvh_type: EnumProperty(
        name="Viewport BVH Type",
        description="Choose between faster updates, or faster render",
        items=enum_bvh_types,
        default='DYNAMIC_BVH',
    )
    debug_use_spatial_splits: BoolProperty(
        name="Use Spatial Splits",
        description="Use BVH spatial splits: longer builder time, faster render",
        default=False,
    )
    debug_use_hair_bvh: BoolProperty(
        name="Use Curves BVH",
        description="Use special type BVH optimized for curves (uses more ram but renders faster)",
        default=True,
    )
    debug_use_compact_bvh: BoolProperty(
        name="Use Compact BVH",
        description="Use compact BVH structure (uses less ram but renders slower)",
        default=False,
    )
    debug_bvh_time_steps: IntProperty(
        name="BVH Time Steps",
        description="Split BVH primitives by this number of time steps to speed up render time in cost of memory",
        default=0,
        min=0, max=16,
    )

    bake_type: EnumProperty(
        name="Bake Type",
        default='COMBINED',
        description="Type of pass to bake",
        items=(
            ('COMBINED', "Combined", "", 0),
            ('AO', "Ambient Occlusion", "", 1),
            ('SHADOW', "Shadow", "", 2),
            ('POSITION', "Position", "", 11),
            ('NORMAL', "Normal", "", 3),
            ('UV', "UV", "", 4),
            ('ROUGHNESS', "Roughness", "", 5),
            ('EMIT', "Emission", "", 6),
            ('ENVIRONMENT', "Environment", "", 7),
            ('DIFFUSE', "Diffuse", "", 8),
            ('GLOSSY', "Glossy", "", 9),
            ('TRANSMISSION', "Transmission", "", 10),
        ),
    )

    use_camera_cull: BoolProperty(
        name="Use Camera Cull",
        description="Allow objects to be culled based on the camera frustum",
        default=False,
    )

    camera_cull_margin: FloatProperty(
        name="Camera Cull Margin",
        description="Margin for the camera space culling",
        default=0.1,
        min=0.0, max=5.0,
        subtype='FACTOR'
    )

    use_distance_cull: BoolProperty(
        name="Use Distance Cull",
        description="Allow objects to be culled based on the distance from camera",
        default=False,
    )

    distance_cull_margin: FloatProperty(
        name="Cull Distance",
        description="Cull objects which are further away from camera than this distance",
        default=50,
        min=0.0,
        unit='LENGTH'
    )

    use_relative_motion_blur: BoolProperty(
        name="Use Relative Motion Blur",
        description="QCycles: Use shutter-time light transforms, rigid mount pivots and corrected "
                    "shutter curve endpoints for regular paths",
        default=False,
    )
    use_photon_motion_blur_correction: BoolProperty(
        name="Correct Photon Motion Blur",
        description="QCycles: Use moving lights, rigid mount pivots and corrected shutter curve "
                    "endpoints for photon emission and camera gathering",
        default=True,
    )

    rolling_shutter_type: EnumProperty(
        name="Shutter Type",
        default='NONE',
        description="Type of rolling shutter effect matching CMOS-based cameras",
        items=(
            ('NONE', "None", "No rolling shutter effect used"),
            ('TOP', "Top-Bottom", "Sensor is being scanned from top to bottom")
            # TODO(seergey): Are there real cameras with different scanning direction?
        ),
    )

    rolling_shutter_duration: FloatProperty(
        name="Rolling Shutter Duration",
        description="Scanline \"exposure\" time for the rolling shutter effect",
        default=0.1,
        min=0.0, max=1.0,
        subtype='FACTOR',
    )

    texture_resolution: FloatProperty(
        name="Viewport Texture Resolution",
        default=1.0,
        description="Scale factor for texture resolution used by viewport rendering",
        min=0.00001, max=1.0,
        subtype='FACTOR',
    )

    texture_resolution_render: FloatProperty(
        name="Render Texture Resolution",
        default=1.0,
        description="Scale factor for texture resolution used by final rendering",
        min=0.00001, max=1.0,
        subtype='FACTOR',
    )

    texture_limit: EnumProperty(
        name="Viewport Texture Limit",
        default='OFF',
        description="Limit texture size used by viewport rendering",
        items=enum_texture_limit,
    )

    texture_limit_render: EnumProperty(
        name="Render Texture Limit",
        default='OFF',
        description="Limit texture size used by final rendering",
        items=enum_texture_limit,
    )

    use_fast_gi: BoolProperty(
        name="Fast GI Approximation",
        description="Approximate diffuse indirect light with background tinted ambient occlusion. "
                    "This provides fast alternative to full global illumination, for interactive viewport rendering or final renders with reduced quality",
        default=False,
    )

    fast_gi_method: EnumProperty(
        name="Fast GI Method",
        default='REPLACE',
        description="Fast GI approximation method",
        items=enum_fast_gi_method
    )

    ao_bounces: IntProperty(
        name="AO Bounces",
        default=1,
        description="After this number of light bounces, use approximate global illumination. 0 disables this feature",
        min=0, max=1024,
    )

    ao_bounces_render: IntProperty(
        name="AO Bounces Render",
        default=1,
        description="After this number of light bounces, use approximate global illumination. 0 disables this feature",
        min=0, max=1024,
    )

    # Display the effective final-render policy without overwriting the saved or viewport settings.
    ui_dlss_tiling: BoolProperty(
        name="Use Tiling", options={'HIDDEN', 'SKIP_SAVE'}, get=lambda self: False,
        description="QCycles: DLSS needs a single history for the whole frame. Turn off render DLSS to use tiling",
    )
    ui_dlss_tile_size: IntProperty(
        name="Tile Size", options={'HIDDEN', 'SKIP_SAVE'}, get=lambda self: self.tile_size,
        description="QCycles: DLSS needs a single history for the whole frame. Turn off render DLSS to use tiling",
    )
    ui_dlss_separate: BoolProperty(
        name="Separate Caustic Sampling", options={'HIDDEN', 'SKIP_SAVE'}, get=lambda self: False,
        description="QCycles: DLSS samples caustics with the scene using the camera sample limit. Turn off render DLSS to sample separately",
    )
    ui_tiled_separate: BoolProperty(
        name="Separate Caustic Sampling", options={'HIDDEN', 'SKIP_SAVE'}, get=lambda self: True,
        description="QCycles: Tiling or photon denoising requires separate sampling and a full-frame caustic cache",
    )
    ui_dlss_cache: BoolProperty(
        name="Use Photon Cache", options={'HIDDEN', 'SKIP_SAVE'}, get=lambda self: False,
        description="QCycles: DLSS samples photons with the scene and does not use a separate full-frame photon cache",
    )
    ui_dlss_order: EnumProperty(
        name="Render Calculation Order", translation_context="CyclesPhotonCaustics",
        description="QCycles: DLSS samples caustics and the scene together. Turn off render DLSS to change the order",
        items=_PHOTON_RENDER_ORDERS, options={'HIDDEN', 'SKIP_SAVE'}, get=lambda self: 2,
    )
    use_auto_tile: BoolProperty(
        update=caustics_participation_update,
        name="Use Tiling",
        translation_context="CyclesPhotonCaustics",
        description="Render large images in tiles to reduce render buffer memory",
        default=False,
    )
    use_photon_cache: BoolProperty(
        name="Use Photon Cache",
        translation_context="CyclesPhotonCaustics",
        description="QCycles: Render the photon estimator once for the full image in a compact buffer, then combine with native render tiles",
        default=True,
    )
    photon_cache_order: EnumProperty(
        description="QCycles: Choose when to calculate the photon image relative to scene sampling",
        name="Render Calculation Order",
        translation_context="CyclesPhotonCaustics",
        items=photon_render_order_items,
        update=caustics_participation_update,
        get=photon_render_order_get,
        set=photon_render_order_set,
    )
    tile_size: IntProperty(
        name="Tile Size",
        default=2048,
        description="Render high resolution images in tiles of this size, to reduce memory usage. Tiles are cached to disk while rendering to save memory",
        min=8,
        max=8192,
    )
    deep_simple_mode: BoolProperty(
        name="Simple Deep Color",
        description="QCycles: Distribute Beauty over depth samples instead of recording physical depth colors. Deep LPE requires physical colors",
        default=False,
    )

    deep_tile_budget_mb: IntProperty(
        name="Deep Tile Budget",
        description="QCycles: Limit Deep EXR tile buffer memory per device in megabytes. Set to 0 to disable the limit.",
        default=1024,
        min=0,
        max=65536,
    )

    deep_photon_samples: IntProperty(
        name="Deep Photon Depth Layers", translation_context=photon_caustics_context,
        description="QCycles: Depth resolution for volume photon lighting in Deep EXR; more layers preserve depth detail and use more memory",
        default=64, min=8, max=256, soft_max=128,
    )

    # DEPRECATED: deep_max_samples is no longer exposed in UI.
    # Kept for backward compatibility with existing blend files.
    # Internal default of 64 is used automatically.
    deep_max_samples: IntProperty(
        name="Deep Max Samples",
        description="QCycles: (Deprecated) Maximum number of deep samples to store per pixel",
        default=64,
        min=1,
        max=256,
    )

    # Various fine-tuning debug flags

    def _devices_update_callback(self, context):
        import _cycles
        scene = context.scene.as_pointer()
        return _cycles.debug_flags_update(scene)

    debug_use_cpu_avx2: BoolProperty(name="AVX2", default=True)
    debug_use_cpu_sse42: BoolProperty(name="SSE42", default=True)
    debug_bvh_layout: EnumProperty(
        name="BVH Layout",
        items=enum_bvh_layouts,
        default='EMBREE',
    )

    adaptive_compile_description = "Compile the Cycles GPU kernel with only the feature set required for the current scene"

    debug_use_cuda_adaptive_compile: BoolProperty(
        name="Adaptive Compile",
        description=adaptive_compile_description,
        default=False)

    debug_use_optix_debug: BoolProperty(
        name="OptiX Module Debug",
        description="Load OptiX module in debug mode: lower logging verbosity level, enable validations, and lower optimization level",
        default=False)

    debug_use_hip_adaptive_compile: BoolProperty(
        name="Adaptive Compile",
        description=adaptive_compile_description,
        default=False)

    debug_use_metal_adaptive_compile: BoolProperty(
        name="Adaptive Compile",
        description=adaptive_compile_description,
        default=False)

    debug_use_texture_cache_eviction: BoolProperty(
        name="Cache Eviction",
        description="Evict unused tiles from the texture cache to free up memory",
        default=True)

    debug_texture_cache_preserve_unused: IntProperty(
        name="Preserve Unused MB",
        description="Preserve unused texture cache data, up to this amount of memory",
        min=0,
        default=0)

    @classmethod
    def register(cls):
        bpy.types.Scene.cycles = PointerProperty(
            name="Cycles Render Settings",
            description="Cycles render settings",
            type=cls,
        )

    @classmethod
    def unregister(cls):
        del bpy.types.Scene.cycles


class CyclesCustomCameraSettings(bpy.types.PropertyGroup):
    __slots__ = ()

    @classmethod
    def register(cls):
        bpy.types.Camera.cycles_custom = PointerProperty(
            name="Cycles Custom Camera Settings",
            description="Parameters for custom (OSL-based) cameras",
            type=cls,
        )

    @classmethod
    def unregister(cls):
        del bpy.types.Camera.cycles_custom


class CyclesMaterialSettings(bpy.types.PropertyGroup):
    __slots__ = ()

    use_nested_dielectric_union: BoolProperty(
        name="Merge Same Material",
        description="QCycles: Treat overlapping objects sharing this material as one medium. Requires nonzero Medium Priority and Nested Dielectric on every object and instancer",
        default=False,
        update=caustics_participation_update,
    )

    nested_dielectric_priority: IntProperty(
        name="Medium Priority",
        description="QCycles: Zero disables nested dielectric handling for this material. Higher values replace lower values in overlaps. The object and every instancer must also enable Nested Dielectric",
        default=0, min=0, soft_max=10,
        update=caustics_participation_update,
    )

    caustics_reflective: BoolProperty(
        name="Reflective Caustics",
        description="QCycles: Allow this material to reflect shadow caustics on objects with Cast Shadow Caustics enabled",
        translation_context=photon_caustics_context,
        default=False,
        update=caustics_participation_update,
    )
    caustics_refractive: BoolProperty(
        name="Refractive Caustics",
        description="QCycles: Allow this material to transmit shadow caustics on objects with Cast Shadow Caustics enabled",
        translation_context=photon_caustics_context,
        default=False,
        update=caustics_participation_update,
    )

    force_caustics: BoolProperty(
        name="Force Material Caustics",
        description="QCycles: Use this material's reflection and refraction switches on every instance, ignoring object switches and roughness filters",
        translation_context=photon_caustics_context,
        default=False,
        update=caustics_participation_update,
    )

    photon_caustics_geometry_normal: BoolProperty(
        name="Ignore Material Normals for Photons",
        description="QCycles: Ignore material Normal Map and Bump for photon casting, keeping smooth and custom mesh normals and true displacement. Enable on the object for all its materials or on the material for every object using it. Disable both to use shader normals",
        translation_context=photon_caustics_context,
        default=False,
        update=caustics_participation_update,
    )

    photon_caustics_zero_roughness: BoolProperty(
        name="Force Zero Roughness for Photons",
        description="QCycles: Use zero roughness for caustic photon reflection, transmission and coat. Enable on the object for all its materials or on the material for every object using it. Disable both to use shader roughness",
        translation_context=photon_caustics_context,
        default=False,
        update=caustics_participation_update,
    )

    emission_sampling: EnumProperty(
        name="Emission Sampling",
        description="Sampling strategy for emissive surfaces",
        translation_context=i18n_contexts.id_light,
        items=enum_emission_sampling,
        default="AUTO",
    )

    use_disney_glossy_terminator: BoolProperty(
        name="Glossy Terminator Smoothing (Disney)",
        description="QCycles: Smooth bumped glossy reflections at the light terminator while preserving the flake normals",
        default=False,
        update=caustics_participation_update,
    )

    use_bump_map_correction: BoolProperty(
        name="Bump Map Correction",
        description="Apply corrections to solve shadow terminator artifacts caused by bump mapping",
        default=True,
    )
    volume_sampling: EnumProperty(
        name="Volume Sampling",
        description="Sampling method to use for volumes",
        items=enum_volume_sampling,
        default='MULTIPLE_IMPORTANCE',
    )

    volume_interpolation: EnumProperty(
        name="Volume Interpolation",
        description="Interpolation method to use for smoke/fire volumes",
        items=enum_volume_interpolation,
        default='LINEAR',
    )

    volume_step_rate: FloatProperty(
        name="Step Rate",
        description="Scale the distance between volume shader samples when rendering the volume "
                    "(lower values give more accurate and detailed results, but also increased render time)",
        default=1.0,
        min=0.001, max=1000.0, soft_min=0.1, soft_max=10.0, precision=4
    )

    @classmethod
    def register(cls):
        bpy.types.Material.cycles = PointerProperty(
            name="Cycles Material Settings",
            description="Cycles material settings",
            type=cls,
        )

    @classmethod
    def unregister(cls):
        del bpy.types.Material.cycles


class CyclesLightSettings(bpy.types.PropertyGroup):
    __slots__ = ()

    photon_strength: FloatProperty(
        name="Photon Strength", translation_context=photon_caustics_context,
        description="QCycles: Scale this light's caustics in Photon and Light Tracing. A value of 1 preserves the physical light power",
        default=1.0, min=0.0, soft_max=2.0,
        update=caustics_participation_update,
    )
    photon_radius_scale: FloatProperty(
        name="Photon Size", translation_context=photon_caustics_context,
        description="QCycles: Scale this light's final surface and volume photon kernels after reconstruction, preserving their integrated energy",
        default=1.0, min=0.001, soft_min=0.1, soft_max=2.0,
        update=caustics_participation_update,
    )


    max_bounces: IntProperty(
        name="Max Bounces",
        description="Maximum number of bounces the light will contribute to the render",
        min=0, max=1024,
        default=1024,
        update=caustics_participation_update,
    )
    use_multiple_importance_sampling: BoolProperty(
        name="Multiple Importance Sample",
        description="Use multiple importance sampling for the light, "
        "reduces noise for area lights and sharp glossy materials",
        default=True,
    )
    is_portal: BoolProperty(
        name="Is Portal",
        description="Use this area light to guide sampling of the background, "
        "note that this will make the light invisible",
        default=False,
    )
    is_caustics_light: BoolProperty(
        name="Shadow Caustics",
        description="Generate caustics using the selected Shadow Caustics Method. "
        "Mark lights and casting objects. Only MNEE requires marked receiving objects",
        default=False,
        update=caustics_participation_update,
    )

    @classmethod
    def register(cls):
        bpy.types.Light.cycles = PointerProperty(
            name="Cycles Light Settings",
            description="Cycles light settings",
            type=cls,
        )

    @classmethod
    def unregister(cls):
        del bpy.types.Light.cycles


def photon_world_overlay_update(self, context):
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


class CyclesWorldSettings(bpy.types.PropertyGroup):
    __slots__ = ()

    photon_sun_threshold: FloatProperty(
        name="Photon Source Contrast",
        description="QCycles: Minimum peak brightness relative to the World average for HDR photon emission; lower values accept weaker bright regions",
        default=32.0, min=1.0, soft_max=64.0,
        update=update_world,
    )
    photon_sun_radius_scale: FloatProperty(
        name="Photon Source Radius",
        description="QCycles: Scale the detected photon source angular radius, up to 90 degrees; emission evaluates the original World shader with its sampling PDF",
        default=1.0, min=0.01, soft_max=4.0,
        update=update_world,
    )
    show_photon_sun: BoolProperty(
        name="Show Photon Source",
        description="QCycles: Draw the actual detected World photon cone as a red viewport overlay during rendered preview",
        default=False,
        update=photon_world_overlay_update,
    )

    visible_photon: BoolProperty(
        name="Photon",
        description="QCycles: Allow the detected World sun region to emit caustic photons independently of other ray visibility",
        default=True,
        update=caustics_participation_update,
    )

    is_caustics_light: BoolProperty(
        name="Shadow Caustics",
        description="Generate caustics using the selected Shadow Caustics Method. "
        "Mark lights and casting objects. Only MNEE requires marked receiving objects",
        default=False,
        update=caustics_participation_update,
    )
    shadow_color: FloatVectorProperty(
        name="Shadow Color",
        description="QCycles: Color of shadows cast by the world background light",
        subtype='COLOR',
        size=3,
        min=0.0, max=1.0,
        default=(0.0, 0.0, 0.0),
        update=update_world,
    )
    sampling_method: EnumProperty(
        name="Sampling Method",
        description="How to sample the background light",
        items=enum_world_mis,
        default='AUTOMATIC',
    )
    sample_map_resolution: IntProperty(
        name="Map Resolution",
        description="Importance map size is resolution x resolution/2; "
        "higher values potentially produce less noise, at the cost of memory and speed",
        min=4, max=8192,
        default=1024,
    )
    max_bounces: IntProperty(
        name="Max Bounces",
        description="Maximum number of bounces the background light will contribute to the render",
        min=0, max=1024,
        default=1024,
        update=caustics_participation_update,
    )
    volume_sampling: EnumProperty(
        name="Volume Sampling",
        description="Sampling method to use for volumes",
        items=enum_volume_sampling,
        default='EQUIANGULAR',
    )
    volume_interpolation: EnumProperty(
        name="Volume Interpolation",
        description="Interpolation method to use for volumes",
        items=enum_volume_interpolation,
        default='LINEAR',
    )
    volume_step_size: FloatProperty(
        name="Step Size",
        description="Distance between volume shader samples when rendering the volume "
                    "(lower values give more accurate and detailed results, but also increased render time)",
        default=1.0,
        min=0.0000001, max=100000.0, soft_min=0.1, soft_max=100.0, precision=4
    )
    use_shadows: BoolProperty(
        name="Shadows",
        description="Enable shadow casting from the world",
        default=True,
    )

    @classmethod
    def register(cls):
        bpy.types.World.cycles = PointerProperty(
            name="Cycles World Settings",
            description="Cycles world settings",
            type=cls,
        )

    @classmethod
    def unregister(cls):
        del bpy.types.World.cycles


class CyclesVisibilitySettings(bpy.types.PropertyGroup):
    __slots__ = ()

    camera: BoolProperty(
        name="Camera",
        description="World visibility for camera rays",
        default=True,
        update=update_world,
    )
    diffuse: BoolProperty(
        name="Diffuse",
        description="World visibility for diffuse reflection rays",
        default=True,
        update=update_world,
    )
    glossy: BoolProperty(
        name="Glossy",
        description="World visibility for glossy reflection rays",
        default=True,
        update=update_world,
    )
    transmission: BoolProperty(
        name="Transmission",
        description="World visibility for transmission rays",
        default=True,
        update=update_world,
    )
    shadow: BoolProperty(
        name="Shadow",
        description="World visibility for shadow rays",
        default=True,
        update=update_world,
    )
    scatter: BoolProperty(
        name="Volume Scatter",
        description="World visibility for volume scatter rays",
        default=True,
        update=update_world,
    )

    @classmethod
    def register(cls):
        bpy.types.World.cycles_visibility = PointerProperty(
            name="Cycles Visibility Settings",
            description="Cycles visibility settings",
            type=cls,
        )

    @classmethod
    def unregister(cls):
        del bpy.types.World.cycles_visibility


class CyclesMeshSettings(bpy.types.PropertyGroup):
    __slots__ = ()

    @classmethod
    def register(cls):
        bpy.types.Mesh.cycles = PointerProperty(
            name="Cycles Mesh Settings",
            description="Cycles mesh settings",
            type=cls,
        )
        bpy.types.Curve.cycles = PointerProperty(
            name="Cycles Mesh Settings",
            description="Cycles mesh settings",
            type=cls,
        )
        bpy.types.MetaBall.cycles = PointerProperty(
            name="Cycles Mesh Settings",
            description="Cycles mesh settings",
            type=cls,
        )

    @classmethod
    def unregister(cls):
        del bpy.types.Mesh.cycles
        del bpy.types.Curve.cycles
        del bpy.types.MetaBall.cycles


class CyclesObjectSettings(bpy.types.PropertyGroup):
    __slots__ = ()

    use_motion_blur: BoolProperty(
        name="Use Motion Blur",
        description="Use motion blur for this object",
        default=True,
    )

    use_deform_motion: BoolProperty(
        name="Use Deformation Motion",
        description="Use deformation motion blur for this object",
        default=True,
    )

    motion_steps: IntProperty(
        name="Motion Steps",
        description="Control accuracy of motion blur, more steps gives more memory usage (actual number of steps is 2^(steps - 1))",
        min=1,
        max=7,
        default=1,
    )

    use_camera_cull: BoolProperty(
        name="Use Camera Cull",
        description="Allow this object and its duplicators to be culled by camera space culling",
        default=False,
    )

    use_distance_cull: BoolProperty(
        name="Use Distance Cull",
        description="Allow this object and its duplicators to be culled by distance from camera",
        default=False,
    )

    shadow_terminator_offset: FloatProperty(
        name="Shadow Terminator Shading Offset",
        description="Push the shadow terminator towards the light to hide artifacts on low poly geometry",
        min=0.0, max=1.0,
        default=0.0,
    )

    shadow_terminator_geometry_offset: FloatProperty(
        name="Shadow Terminator Geometry Offset",
        description="Offset rays from the surface to reduce shadow terminator artifact on low poly geometry. Only affects triangles at grazing angles to light",
        min=0.0,
        max=1.0,
        default=0.1,
    )

    ao_distance: FloatProperty(
        name="AO Distance",
        description="AO distance used for approximate global illumination (0 means use world setting)",
        min=0.0,
        default=0.0,
        subtype='DISTANCE',
    )

    visible_photon: BoolProperty(
        name="Photon",
        description="QCycles: Allow this light instance to emit caustic photons independently of other ray visibility",
        default=True,
        update=caustics_participation_update,
    )
    is_caustics_caster: BoolProperty(
        name="Cast Shadow Caustics",
        description="Generate shadow caustics when the object and material allow them. "
        "Every instancer in the instance hierarchy must also enable Cast Shadow Caustics. "
        "Only MNEE requires marked receiving objects",
        default=False,
        update=caustics_participation_update,
    )

    force_caustics_reflective: BoolProperty(
        name="Force Reflective Caustics",
        description="QCycles: Force reflective caustics on this object and its instances regardless of ordinary caster and material switches",
        translation_context=photon_caustics_context,
        default=False,
        update=caustics_participation_update,
    )
    caustics_reflective_roughness: FloatProperty(
        name="Roughness Filter",
        description="QCycles: Skip reflective caustics where local roughness exceeds this value, before forcing zero roughness for photons",
        translation_context=photon_caustics_context,
        min=0.0, max=1.0, default=1.0, precision=3,
        update=caustics_participation_update,
    )
    force_caustics_refractive: BoolProperty(
        name="Force Refractive Caustics",
        description="QCycles: Force refractive caustics on this object and its instances regardless of ordinary caster and material switches",
        translation_context=photon_caustics_context,
        default=False,
        update=caustics_participation_update,
    )
    caustics_refractive_roughness: FloatProperty(
        name="Roughness Filter",
        description="QCycles: Skip refractive caustics where local roughness exceeds this value, before forcing zero roughness for photons",
        translation_context=photon_caustics_context,
        min=0.0, max=1.0, default=1.0, precision=3,
        update=caustics_participation_update,
    )

    use_nested_dielectric: BoolProperty(
        name="Nested Dielectric",
        description="QCycles: Enable extra medium tracking for closed dielectrics. Requires a positive material Medium Priority and this switch on every instancer",
        default=False,
        update=caustics_participation_update,
    )

    photon_caustics_geometry_normal: BoolProperty(
        name="Force Geometry Normals",
        translation_context=photon_caustics_context,
        description="QCycles: Ignore material Normal Map and Bump for photon casting, keeping smooth and custom mesh normals and true displacement. Enable on the object for all its materials or on the material for every object using it. Disable both to use shader normals",
        default=True,
        update=caustics_participation_update,
    )

    photon_caustics_zero_roughness: BoolProperty(
        name="Force Zero Roughness for Photons",
        description="QCycles: Use zero roughness for caustic photon reflection, transmission and coat. Enable on the object for all its materials or on the material for every object using it. Disable both to use shader roughness",
        translation_context=photon_caustics_context,
        default=False,
        update=caustics_participation_update,
    )

    is_caustics_receiver: BoolProperty(
        name="Receive Shadow Caustics",
        description="Mark a receiver for Manifold caustics. Photon and Light Tracing receive automatically",
        default=False,
        update=caustics_participation_update,
    )

    @classmethod
    def register(cls):
        bpy.types.Object.cycles = PointerProperty(
            name="Cycles Object Settings",
            description="Cycles object settings",
            type=cls,
        )

    @classmethod
    def unregister(cls):
        del bpy.types.Object.cycles


class CyclesCurveRenderSettings(bpy.types.PropertyGroup):
    __slots__ = ()

    shape: EnumProperty(
        name="Shape",
        description="Form of curves",
        items=enum_curve_shape,
        default='RIBBONS',
    )
    subdivisions: IntProperty(
        name="Subdivisions",
        description="Number of subdivisions used in Cardinal curve intersection (power of 2)",
        min=0, max=24,
        default=2,
    )

    @classmethod
    def register(cls):
        bpy.types.Scene.cycles_curves = PointerProperty(
            name="Cycles Curves Rendering Settings",
            description="Cycles curves rendering settings",
            type=cls,
        )

    @classmethod
    def unregister(cls):
        del bpy.types.Scene.cycles_curves


class CyclesRenderLayerSettings(bpy.types.PropertyGroup):
    __slots__ = ()

    use_pass_gaussian_surface: BoolProperty(
        name="Gaussian Surface Diagnostics",
        translation_context=photon_caustics_context,
        description="QCycles: Write surface flux, density, radiance, confidence, support and rejection diagnostics",
        default=False,
        update=update_render_passes,
    )

    use_pass_caustics: BoolProperty(
        name="Caustics",
        translation_context=photon_caustics_context,
        description="QCycles: Separate Photon, Light Tracing or Manifold caustics with material color. Combined retains the full image",
        default=False,
        update=update_render_passes,
    )

    pass_debug_sample_count: BoolProperty(
        name="Debug Sample Count",
        description="Number of samples per pixel taken, divided by the maximum number of samples. To analyze adaptive sampling",
        default=False,
        update=update_render_passes,
    )
    pass_render_time: BoolProperty(
        name="Render Time",
        description="Reports time per pixel in milliseconds. Supported only on CPU render devices",
        default=False,
        update=update_render_passes,
    )
    use_pass_volume_direct: BoolProperty(
        name="Volume Direct",
        description="Deliver direct volumetric scattering pass",
        default=False,
        update=update_render_passes,
    )
    use_pass_volume_indirect: BoolProperty(
        name="Volume Indirect",
        description="Deliver indirect volumetric scattering pass",
        default=False,
        update=update_render_passes,
    )
    use_pass_volume_scatter: BoolProperty(
        name="Volume Scatter",
        description="Contribution of paths that scattered in the volume at the primary ray",
        default=False,
        update=update_render_passes,
    )
    use_pass_volume_transmit: BoolProperty(
        name="Volume Transmit",
        description="Contribution of paths that transmitted through the volume at the primary ray",
        default=False,
        update=update_render_passes,
    )
    use_pass_volume_majorant: BoolProperty(
        name="Volume Majorant",
        description="Majorant transmittance of the volume",
        default=False,
        update=update_render_passes,
    )
    use_pass_shadow_catcher: BoolProperty(
        name="Shadow Catcher",
        description="Pass containing shadows and light which is to be multiplied into backdrop",
        default=False,
        update=update_render_passes,
    )

    use_denoising: BoolProperty(
        name="Use Denoising",
        description="Denoise the rendered image",
        default=True,
        update=update_render_passes,
    )
    denoising_store_passes: BoolProperty(
        name="Store Denoising Passes",
        description="Store the denoising feature passes and the noisy image. The passes adapt to the denoiser selected for rendering",
        default=False,
        update=update_render_passes,
    )
    denoising_store_motion_passes: BoolProperty(
        name="Store Denoising Motion Passes",
        description="Store the denoising motion passes, for temporal denoisers",
        default=False,
        update=update_render_passes,
    )
    denoising_pass_follow_reflections: BoolProperty(
        name="Denoising Pass Reflections",
        description="Follow reflections for the denoising feature passes",
        default=True,
        update=update_render_passes,
    )
    denoising_pass_use_albedo_roughness_weighting: BoolProperty(
        name="Denoising Pass Albedo Roughness Weighting",
        description="Use roughness-based weighting of the albedo for the denoising feature passes",
        default=True,
        update=update_render_passes,
    )

    @classmethod
    def register(cls):
        bpy.types.ViewLayer.cycles = PointerProperty(
            name="Cycles ViewLayer Settings",
            description="Cycles ViewLayer Settings",
            type=cls,
        )

    @classmethod
    def unregister(cls):
        del bpy.types.ViewLayer.cycles


class CyclesDeviceSettings(bpy.types.PropertyGroup):
    # Runtime properties
    __slots__ = ("is_optimized", "meets_driver_requirement")

    # Properties saved in preferences
    id: StringProperty(name="ID", description="Unique identifier of the device")
    name: StringProperty(name="Name", description="Name of the device")
    use: BoolProperty(name="Use", description="Use device for rendering", default=True)
    type: EnumProperty(name="Type", items=enum_device_type, default='CUDA')


class CyclesPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    @staticmethod
    def default_device():
        import platform
        # Default to selecting the Metal compute device on Apple Silicon GPUs
        # (drivers are tightly integrated with macOS so pose no stability risk)
        if (platform.system() == 'Darwin') and (platform.machine() == 'arm64'):
            return 5
        return 0

    def get_device_types(self, context):
        import _cycles
        has_cuda, has_optix, has_hip, has_metal, has_oneapi, has_hiprt = _cycles.get_device_types()

        list = [('NONE', "None", n_("Do not use compute device"), 0)]
        if has_cuda:
            list.append(('CUDA', "CUDA", n_("Use CUDA for GPU acceleration"), 1))
        if has_optix:
            list.append(('OPTIX', "OptiX", n_("Use OptiX for GPU acceleration"), 3))
        if has_hip:
            list.append(('HIP', "HIP", n_("Use HIP for GPU acceleration"), 4))
        if has_metal:
            list.append(('METAL', "Metal", n_("Use Metal for GPU acceleration"), 5))
        if has_oneapi:
            list.append(('ONEAPI', "oneAPI", n_("Use oneAPI for GPU acceleration"), 6))

        return list

    compute_device_type: EnumProperty(
        name="Compute Device Type",
        description="Device to use for computation (rendering with Cycles)",
        default=CyclesPreferences.default_device(),
        items=CyclesPreferences.get_device_types,
    )

    shader_cache_directory: StringProperty(
        name="Shader Cache Directory",
        description="QCycles: Directory for Cycles kernels, CUDA and OptiX disk caches; empty uses a separate per-user QCycles cache. Restart Blender after changing. Explicit cache environment variables take precedence",
        subtype='DIR_PATH',
        default="",
    )

    devices: CollectionProperty(type=CyclesDeviceSettings)

    peer_memory: BoolProperty(
        name="Distribute memory across devices",
        description="Make more room for large scenes to fit by distributing memory across interconnected devices (e.g. via NVLink) rather than duplicating it",
        default=False,
    )

    metalrt: EnumProperty(
        name="MetalRT",
        description="MetalRT for ray tracing uses less memory for scenes which use curves extensively, and can give better "
                    "performance in specific cases",
        default='AUTO',
        items=(
            ('OFF', "Off", "Disable MetalRT (uses BVH2 layout for intersection queries)"),
            ('ON', "On", "Enable MetalRT for intersection queries"),
            ('AUTO', "Auto", "Automatically pick the fastest intersection method"),
        ),
    )

    use_hiprt: BoolProperty(
        name="HIP RT",
        description="HIP RT enables AMD hardware ray tracing on RDNA2 and above",
        default=True,
    )

    use_oneapirt: BoolProperty(
        name="Embree on GPU",
        description="Embree on GPU enables the use of hardware ray tracing on Intel GPUs, providing better overall performance",
        default=True,
    )

    kernel_optimization_level: EnumProperty(
        name="Kernel Optimization",
        description="Kernels can be optimized based on scene content. Optimized kernels are requested at the start of a render. "
                    "If optimized kernels are not available, rendering will proceed using generic kernels until the optimized set "
                    "is available in the cache. This can result in additional CPU usage for a brief time (tens of seconds)",
        default='FULL',
        items=(
            ('OFF', "Off", "Disable kernel optimization. Slowest rendering, no extra background CPU usage"),
            ('INTERSECT', "Intersection only", "Optimize only intersection kernels. Faster rendering, negligible extra background CPU usage"),
            ('FULL', "Full", "Optimize all kernels. Fastest rendering, may result in extra background CPU usage"),
        ),
    )

    # Be careful when deciding when to call this function,
    # as Blender can crash with `_cycles.available_devices()` on some drivers.
    def get_device_list(self, compute_device_type):
        import _cycles
        device_list = _cycles.available_devices(compute_device_type)
        # Make sure device entries are up to date and not referenced before
        # we know we won't add new devices. This way we guarantee to not
        # hold pointers to a resized array.
        self.update_device_entries(device_list)
        return device_list

    def find_existing_device_entry(self, device):
        for device_entry in self.devices:
            if device_entry.id == device[2] and device_entry.type == device[1]:
                return device_entry
        return None

    def update_device_entries(self, device_list):
        for device in device_list:
            if not device[1] in {'CUDA', 'OPTIX', 'CPU', 'HIP', 'METAL', 'ONEAPI'}:
                continue
            # Try to find existing Device entry
            entry = self.find_existing_device_entry(device)
            if not entry:
                # Create new entry if no existing one was found
                entry = self.devices.add()
                entry.id = device[2]
                entry.name = device[0]
                entry.type = device[1]
                entry.use = entry.type != 'CPU'
            elif entry.name != device[0]:
                # Update name in case it changed
                entry.name = device[0]

    # Gets all devices types to display in the preferences for a compute device type.
    # This includes the CPU device.
    def get_devices_for_type(self, compute_device_type, device_list=None):
        # Layout of the device tuples: (Name, Type, Persistent ID)
        if device_list is None:
            device_list = self.get_device_list(compute_device_type)

        # Sort entries into lists
        devices = []
        cpu_devices = []
        for device in device_list:
            entry = self.find_existing_device_entry(device)
            entry.is_optimized = device[7]
            entry.meets_driver_requirement = device[8]
            if entry.type == compute_device_type:
                devices.append(entry)
            elif entry.type == 'CPU':
                cpu_devices.append(entry)
        # Extend all GPU devices with CPU.
        if len(devices) and compute_device_type != 'CPU':
            devices.extend(cpu_devices)
        return devices

    # Refresh device list. This does not happen automatically on Blender
    # startup due to unstable drivers that can cause crashes.
    def refresh_devices(self):
        # Ensure `self.devices` is not re-allocated when the second call to
        # get_devices_for_type is made, freeing items from the first list.
        for device_type in ('CUDA', 'OPTIX', 'HIP', 'METAL', 'ONEAPI'):
            # Query the device list to trigger all required updates.
            # Note that even though the device list is unused,
            # the function has side-effects with internal state updates.
            _device_list = self.get_device_list(device_type)

    # Deprecated: use refresh_devices instead.
    def get_devices(self, compute_device_type=''):
        self.refresh_devices()
        return None

    def get_compute_device_type(self):
        if self.compute_device_type == '':
            return 'NONE'
        return self.compute_device_type

    def get_num_gpu_devices(self):
        compute_device_type = self.get_compute_device_type()

        num = 0
        if compute_device_type != 'NONE':
            for device in self.get_device_list(compute_device_type):
                if device[1] != compute_device_type:
                    continue

                # Skip devices that do not meet the driver requirement.
                if not device[8]:
                    continue

                for dev in self.devices:
                    if dev.use and dev.id == device[2]:
                        num += 1
        return num

    def has_multi_device(self):
        compute_device_type = self.get_compute_device_type()
        if compute_device_type != 'NONE':
            for device in self.get_device_list(compute_device_type):
                if device[1] == compute_device_type:
                    continue

                # Skip devices that do not meet the driver requirement.
                if not device[8]:
                    continue

                for dev in self.devices:
                    if dev.use and dev.id == device[2]:
                        return True

        return False

    def has_active_device(self):
        return self.get_num_gpu_devices() > 0

    def has_oidn_gpu_devices(self):
        compute_device_type = self.get_compute_device_type()

        # We need non-CPU devices, used for rendering and supporting OIDN GPU denoising
        if compute_device_type != 'NONE':
            for device in self.get_device_list(compute_device_type):
                device_type = device[1]
                if device_type == 'CPU':
                    continue

                # Skip devices that do not meet the driver requirement.
                if not device[8]:
                    continue

                has_device_oidn_support = device[5]
                if has_device_oidn_support and self.find_existing_device_entry(device).use:
                    return True

        return False

    def has_dlss_gpu_devices(self):
        compute_device_type = self.get_compute_device_type()

        # We need non-CPU devices, used for rendering and supporting DLSS
        if compute_device_type != 'NONE':
            for device in self.get_device_list(compute_device_type):
                device_type = device[1]
                if device_type == 'CPU':
                    continue

                # Skip devices that do not meet the driver requirement.
                if not device[8]:
                    continue

                has_device_dlss_support = device[9]
                if has_device_dlss_support and self.find_existing_device_entry(device).use:
                    return True

        return False

    def has_optixdenoiser_gpu_devices(self):
        compute_device_type = self.get_compute_device_type()

        if compute_device_type == 'OPTIX':
            # We need any OptiX devices, used for rendering
            for device in self.get_device_list(compute_device_type):
                device_type = device[1]
                if device_type == 'CPU':
                    continue

                # Skip devices that do not meet the driver requirement.
                if not device[8]:
                    continue

                has_device_optixdenoiser_support = device[6]
                if has_device_optixdenoiser_support and self.find_existing_device_entry(device).use:
                    return True

        return False

    @staticmethod
    def _format_device_name(name):
        import unicodedata
        return name.replace('(TM)', unicodedata.lookup('TRADE MARK SIGN')) \
                   .replace('(tm)', unicodedata.lookup('TRADE MARK SIGN')) \
                   .replace('(R)', unicodedata.lookup('REGISTERED SIGN')) \
                   .replace('(C)', unicodedata.lookup('COPYRIGHT SIGN'))

    def _draw_devices(self, layout, device_type, device_list):
        box = layout.box()

        # Get preference devices, including CPU.
        devices = self.get_devices_for_type(device_type, device_list)

        found_device = False
        for device in devices:
            if device.type == device_type:
                found_device = True
                break

        optix_minimum_driver_version = "580"
        cuda_minimum_driver_version = "580"
        hip_minimum_adrenalin_driver_version = "24.9.1"
        hip_minimum_pro_driver_version = "24.Q4"
        hip_minimum_linux_driver_version = "24.30"
        hip_rocm_minimum_version = "6.3"
        oneapi_minimum_windows_driver_version = "XX.X.101.8306"
        oneapi_minimum_linux_driver_version = "XX.XX.37435.3"

        if not found_device:
            col = box.column(align=True)
            col.label(text=rpt_("No compatible GPUs found for Cycles"), icon='STATUS_INFO', translate=False)

            if device_type == 'CUDA':
                compute_capability = "5.0"
                col.label(text=rpt_("Requires NVIDIA GPU with compute capability %s") % compute_capability,
                          icon='BLANK1', translate=False)
                col.label(text=rpt_("and NVIDIA driver version %s or newer") % cuda_minimum_driver_version,
                          icon='BLANK1', translate=False)
            elif device_type == 'OPTIX':
                compute_capability = "5.0"
                col.label(text=rpt_("Requires NVIDIA GPU with compute capability %s") % compute_capability,
                          icon='BLANK1', translate=False)
                col.label(text=rpt_("and NVIDIA driver version %s or newer") % optix_minimum_driver_version,
                          icon='BLANK1', translate=False)
            elif device_type == 'HIP':
                import sys
                if sys.platform[:3] == "win":
                    col.label(
                        text=rpt_("Requires AMD GPU with RDNA architecture"),
                        icon='BLANK1',
                        translate=False)
                    col.label(text=rpt_("and AMD Adrenalin driver %s or newer") %
                              hip_minimum_adrenalin_driver_version, icon='BLANK1', translate=False)
                    col.label(text=rpt_("or AMD Radeon Pro %s driver or newer") %
                              hip_minimum_pro_driver_version, icon='BLANK1', translate=False)
                elif sys.platform.startswith("linux"):
                    col.label(
                        text=rpt_("Requires AMD GPU with RDNA architecture"),
                        icon='BLANK1',
                        translate=False)
                    col.label(
                        text=rpt_("and ROCm HIP Runtime %s or newer") %
                        hip_rocm_minimum_version, icon='BLANK1', translate=False)
                    col.label(text=rpt_("or AMD driver version %s or newer") %
                              hip_minimum_linux_driver_version, icon='BLANK1', translate=False)
            elif device_type == 'ONEAPI':
                import sys
                if sys.platform.startswith("win"):
                    # NOTE(@sirgienko)
                    # We need NEO driver version 35716 or higher, see oneapi/device_impl.cpp for more details.
                    # The minimal version for Intel® Arc™ GPUs is driver 101.8331
                    # The minimal version for Intel® Arc™ Pro GPUs is driver 101.8306
                    # The previous driver version for Intel® Arc™ GPUs, before 101.8331, was driver 101.8250
                    # and no intermediate versions were publicly available between 8250 and 8331 for Intel® Arc™ GPUs.
                    # As a result, we can safely recommend users to use driver version 8306 or higher, without needing
                    # to distinguish between Intel® Arc™ and Intel® Arc™ Pro users.
                    col.label(
                        text=self._format_device_name(
                            rpt_("Requires Intel(R) Arc(TM) GPUs or newer Intel(R) Graphics")),
                        icon='BLANK1',
                        translate=False)
                    col.label(text=rpt_("with Windows driver version %s or newer") %
                              oneapi_minimum_windows_driver_version, icon='BLANK1', translate=False)
                elif sys.platform.startswith("linux"):
                    col.label(
                        text=self._format_device_name(
                            rpt_("Requires Intel(R) Arc(TM) GPUs or newer Intel(R) Graphics")),
                        icon='BLANK1',
                        translate=False)
                    col.label(
                        text=rpt_("  - intel-level-zero-gpu or intel-compute-runtime version"),
                        icon='BLANK1',
                        translate=False)
                    col.label(
                        text=rpt_("    %s or newer") %
                        oneapi_minimum_linux_driver_version,
                        icon='BLANK1',
                        translate=False)
                    col.label(text=rpt_("  - oneAPI Level-Zero Loader"), icon='BLANK1', translate=False)
            elif device_type == 'METAL':
                mac_version = "13.0"
                col.label(text=rpt_("Requires Apple Silicon with macOS %s or newer") % mac_version,
                          icon='BLANK1', translate=False)
            return

        has_usable_gpu_device = False
        for device in devices:
            name = self._format_device_name(device.name)
            if not device.is_optimized:
                name += rpt_(" (Unoptimized Performance)")

            col = box.column()
            row = col.row()

            if not device.meets_driver_requirement:
                import sys
                row.active = False
                name += rpt_(" (Disabled)")
                row.prop(device, "use", text=name, translate=False)

                details = ""
                if device.type == 'CUDA':
                    details = rpt_("Requires NVIDIA driver version %s or newer") % cuda_minimum_driver_version
                elif device.type == 'OPTIX':
                    details = rpt_("Requires NVIDIA driver version %s or newer") % optix_minimum_driver_version
                elif device.type == 'HIP':
                    if sys.platform[:3] == "win":
                        details = rpt_("Requires AMD Adrenalin driver %s or newer, or AMD Radeon Pro %s driver or newer") % (
                            hip_minimum_adrenalin_driver_version, hip_minimum_pro_driver_version)
                    elif sys.platform.startswith("linux"):
                        details = rpt_("Requires ROCm HIP Runtime %s or newer, or AMD driver version %s or newer") % (
                            hip_rocm_minimum_version, hip_minimum_linux_driver_version)
                elif device.type == 'ONEAPI':
                    if sys.platform.startswith("win"):
                        details = rpt_(
                            "Requires Windows driver version %s or newer") % oneapi_minimum_windows_driver_version
                    elif sys.platform.startswith("linux"):
                        details = rpt_(
                            "Requires intel-level-zero-gpu or intel-compute-runtime version %s or newer") % oneapi_minimum_linux_driver_version

                if not details:
                    details = rpt_("Driver upgrade required")

                sub = col.row()
                sub.active = False
                sub.label(icon='BLANK1', text=details, translate=False)
            else:
                if device.type != 'CPU':
                    if device.use:
                        has_usable_gpu_device = True
                else:
                    # CPU is always listed last (by convention in get_devices()),
                    # see get_devices_for_type implementation.
                    # Grey it out if no GPU device is enabled, because CPU here
                    # is meant as a supplement to GPU rendering. For CPU-only
                    # rendering, select the "None" compute device type instead.
                    if not has_usable_gpu_device:
                        row.active = False
                row.prop(device, "use", text=name, translate=False)

    def draw_impl(self, layout, context):
        row = layout.row()
        row.prop(self, "compute_device_type", expand=True)

        compute_device_type = self.get_compute_device_type()
        devices = []
        if compute_device_type != 'NONE':
            row = layout.row()
            devices = self.get_device_list(compute_device_type)
            self._draw_devices(row, compute_device_type, devices)
            if compute_device_type == 'OPTIX' and any(d[1] == 'OPTIX' and d[8] for d in devices):
                col = layout.column()
                col.operator_context = 'INVOKE_DEFAULT'
                col.operator("cycles.prewarm_optix_cache", icon='RENDER_STILL')

        layout.separator()
        layout.prop(self, "shader_cache_directory")
        if compute_device_type == 'NONE':
            return

        import _cycles
        has_peer_memory = False
        has_enabled_hardware_rt = False
        has_disabled_hardware_rt = False
        for device in devices:
            if not self.find_existing_device_entry(device).use:
                continue
            if device[1] != compute_device_type:
                continue

            # device[8] == DeviceInfo.meets_driver_requirement
            # For more details see available_devices_func function in python.cpp
            if not device[8]:
                # Devices that do not meet the driver requirement are not used;
                # skip them.
                continue

            # device[3] == DeviceInfo.has_peer_memory
            if device[3]:
                has_peer_memory = True

            # device[4] == DeviceInfo.use_hardware_raytracing
            if device[4]:
                has_enabled_hardware_rt = True
            else:
                has_disabled_hardware_rt = True

        # Any device without RT support will disable it for all.
        has_hardware_rt = has_enabled_hardware_rt and not has_disabled_hardware_rt

        if has_peer_memory:
            row = layout.row()
            row.use_property_split = True
            row.prop(self, "peer_memory")

        if compute_device_type == 'METAL':
            import platform

            # MetalRT only works on Apple Silicon.
            if (platform.machine() == 'arm64'):
                col = layout.column()
                col.use_property_split = True
                col.prop(self, "kernel_optimization_level")
                row = col.row()
                row.active = has_hardware_rt
                row.prop(self, "metalrt")

        if compute_device_type == 'HIP':
            row = layout.row()
            row.active = has_hardware_rt
            row.prop(self, "use_hiprt")

        elif compute_device_type == 'ONEAPI' and _cycles.with_embree_gpu:
            row = layout.row()
            row.active = has_hardware_rt
            row.prop(self, "use_oneapirt")

    def draw(self, context):
        self.draw_impl(self.layout, context)


from . import viewport as _viewport


class CyclesView3DShadingSettings(bpy.types.PropertyGroup):
    __slots__ = ()

    prefs = bpy.context.preferences
    use_debug = prefs.experimental.use_cycles_debug and prefs.view.show_developer_ui

    render_pass: EnumProperty(
        name="Render Pass",
        description="Render pass to show in the 3D Viewport",
        items=enum_view3d_shading_render_pass +
        enum_view3d_debug_render_pass if use_debug else enum_view3d_shading_render_pass,
        default='COMBINED',
    )
    display_pass: EnumProperty(
        name="Render Pass",
        description="Render pass to show in the 3D Viewport",
        items=_viewport.display_items,
        get=_viewport.display_get,
        set=_viewport.display_set,
        update=_viewport.display_update,
        options={'SKIP_SAVE'},
    )
    lpe_display_output: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    lpe_overlay: EnumProperty(
        description="QCycles: Preview a cached LPE contribution over the rendered viewport",
        name="LPE Preview Overlay",
        items=_viewport.overlay_items,
        get=_viewport.overlay_get,
        set=_viewport.overlay_set,
        update=_viewport.display_update,
        options={'SKIP_SAVE'},
    )
    lpe_overlay_output: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    lpe_viewer_signature: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    lpe_previous_display: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    show_active_pixels: BoolProperty(
        name="Show Active Pixels",
        description="When using adaptive sampling highlight pixels which are being sampled",
    )


def register():
    bpy.utils.register_class(CyclesRenderSettings)
    bpy.utils.register_class(CyclesCustomCameraSettings)
    bpy.utils.register_class(CyclesMaterialSettings)
    bpy.utils.register_class(CyclesLightSettings)
    bpy.utils.register_class(CyclesWorldSettings)
    bpy.utils.register_class(CyclesVisibilitySettings)
    bpy.utils.register_class(CyclesMeshSettings)
    bpy.utils.register_class(CyclesObjectSettings)
    bpy.utils.register_class(CyclesCurveRenderSettings)
    bpy.utils.register_class(CyclesDeviceSettings)
    bpy.utils.register_class(CyclesPreferences)
    bpy.utils.register_class(CyclesRenderLayerSettings)
    bpy.utils.register_class(CyclesView3DShadingSettings)

    bpy.types.View3DShading.cycles = bpy.props.PointerProperty(
        name="Cycles Settings",
        type=CyclesView3DShadingSettings,
    )


def unregister():
    bpy.utils.unregister_class(CyclesRenderSettings)
    bpy.utils.unregister_class(CyclesCustomCameraSettings)
    bpy.utils.unregister_class(CyclesMaterialSettings)
    bpy.utils.unregister_class(CyclesLightSettings)
    bpy.utils.unregister_class(CyclesWorldSettings)
    bpy.utils.unregister_class(CyclesMeshSettings)
    bpy.utils.unregister_class(CyclesObjectSettings)
    bpy.utils.unregister_class(CyclesVisibilitySettings)
    bpy.utils.unregister_class(CyclesCurveRenderSettings)
    bpy.utils.unregister_class(CyclesDeviceSettings)
    bpy.utils.unregister_class(CyclesPreferences)
    bpy.utils.unregister_class(CyclesRenderLayerSettings)
    bpy.utils.unregister_class(CyclesView3DShadingSettings)
