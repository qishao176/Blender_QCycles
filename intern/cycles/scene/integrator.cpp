/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "device/device.h"

#include "scene/background.h"
#include "scene/bake.h"
#include "scene/camera.h"
#include "scene/film.h"
#include "scene/integrator.h"
#include "scene/light.h"
#include "scene/object.h"
#include "scene/scene.h"
#include "scene/shader.h"
#include "scene/stats.h"
#include "scene/tabulated_sobol.h"
#include "scene/volume.h"

#include "kernel/sample/photon_probe.h"
#include "kernel/types.h"

#include "util/hash.h"
#include "util/log.h"
#include "util/task.h"
#include "util/time.h"

CCL_NAMESPACE_BEGIN

/* Halton sequence generator using only integer numbers.
 * See https://doi.org/10.1016/0010-4655(91)90064-R for details. */
static float halton(int &a, int &b, int base)
{
  int x = b - a;
  if (x == 1) {
    a = 1;
    b *= base;
  }
  else {
    int y = b / base;
    while (x <= y) {
      y /= base;
    }
    a = (1 + base) * y - x;
  }
  return static_cast<float>(a) / static_cast<float>(b);
}
float2 HaltonSequence::next()
{
  return make_float2(halton(a2, b2, 2) - 0.5f, halton(a3, b3, 3) - 0.5f);
}

NODE_DEFINE(Integrator)
{
  NodeType *type = NodeType::add("integrator", create);

  SOCKET_INT(min_bounce, "Min Bounce", 0);
  SOCKET_INT(max_bounce, "Max Bounce", 7);

  SOCKET_INT(max_diffuse_bounce, "Max Diffuse Bounce", 7);
  SOCKET_INT(max_glossy_bounce, "Max Glossy Bounce", 7);
  SOCKET_INT(max_transmission_bounce, "Max Transmission Bounce", 7);
  SOCKET_INT(max_volume_bounce, "Max Volume Bounce", 7);

  SOCKET_INT(transparent_min_bounce, "Transparent Min Bounce", 0);
  SOCKET_INT(transparent_max_bounce, "Transparent Max Bounce", 7);

#ifdef WITH_CYCLES_DEBUG
  static NodeEnum direct_light_sampling_type_enum;
  direct_light_sampling_type_enum.insert("multiple_importance_sampling",
                                         DIRECT_LIGHT_SAMPLING_MIS);
  direct_light_sampling_type_enum.insert("forward_path_tracing", DIRECT_LIGHT_SAMPLING_FORWARD);
  direct_light_sampling_type_enum.insert("next_event_estimation", DIRECT_LIGHT_SAMPLING_NEE);
  SOCKET_ENUM(direct_light_sampling_type,
              "Direct Light Sampling Type",
              direct_light_sampling_type_enum,
              DIRECT_LIGHT_SAMPLING_MIS);
#endif

  SOCKET_INT(ao_bounces, "AO Bounces", 0);
  SOCKET_FLOAT(ao_factor, "AO Factor", 0.0f);
  SOCKET_FLOAT(ao_distance, "AO Distance", FLT_MAX);
  SOCKET_FLOAT(ao_additive_factor, "AO Additive Factor", 0.0f);

  SOCKET_BOOLEAN(volume_ray_marching, "Biased", false);
  SOCKET_INT(volume_max_steps, "Volume Max Steps", 1024);
  SOCKET_FLOAT(volume_step_rate, "Volume Step Rate", 1.0f);

  static NodeEnum guiding_distribution_enum;
  guiding_distribution_enum.insert("PARALLAX_AWARE_VMM", GUIDING_TYPE_PARALLAX_AWARE_VMM);
  guiding_distribution_enum.insert("DIRECTIONAL_QUAD_TREE", GUIDING_TYPE_DIRECTIONAL_QUAD_TREE);
  guiding_distribution_enum.insert("VMM", GUIDING_TYPE_VMM);

  static NodeEnum guiding_directional_sampling_type_enum;
  guiding_directional_sampling_type_enum.insert("MIS",
                                                GUIDING_DIRECTIONAL_SAMPLING_TYPE_PRODUCT_MIS);
  guiding_directional_sampling_type_enum.insert("RIS", GUIDING_DIRECTIONAL_SAMPLING_TYPE_RIS);
  guiding_directional_sampling_type_enum.insert("ROUGHNESS",
                                                GUIDING_DIRECTIONAL_SAMPLING_TYPE_ROUGHNESS);

  SOCKET_BOOLEAN(use_guiding, "Guiding", false);
  SOCKET_BOOLEAN(use_gpu_guiding, "GPU Surface Path Guiding", false);
  SOCKET_INT(gpu_guiding_training_samples, "GPU Guiding Training Samples", 128);
  SOCKET_FLOAT(gpu_guiding_probability, "GPU Guiding Probability", 0.5f);
  SOCKET_BOOLEAN(deterministic_guiding, "Deterministic Guiding", true);
  SOCKET_BOOLEAN(use_surface_guiding, "Surface Guiding", true);
  SOCKET_FLOAT(surface_guiding_probability, "Surface Guiding Probability", 0.5f);
  SOCKET_BOOLEAN(use_volume_guiding, "Volume Guiding", true);
  SOCKET_FLOAT(volume_guiding_probability, "Volume Guiding Probability", 0.5f);
  SOCKET_INT(guiding_training_samples, "Training Samples", 128);
  SOCKET_BOOLEAN(use_guiding_direct_light, "Guide Direct Light", true);
  SOCKET_BOOLEAN(use_guiding_mis_weights, "Use MIS Weights", true);
  SOCKET_ENUM(guiding_distribution_type,
              "Guiding Distribution Type",
              guiding_distribution_enum,
              GUIDING_TYPE_PARALLAX_AWARE_VMM);
  SOCKET_ENUM(guiding_directional_sampling_type,
              "Guiding Directional Sampling Type",
              guiding_directional_sampling_type_enum,
              GUIDING_DIRECTIONAL_SAMPLING_TYPE_RIS);
  SOCKET_FLOAT(guiding_roughness_threshold, "Guiding Roughness Threshold", 0.05f);

  SOCKET_BOOLEAN(use_far_origin_precision, "Far Origin Precision", false);
  SOCKET_BOOLEAN(caustics_reflective, "Reflective Caustics", true);
  SOCKET_BOOLEAN(caustics_refractive, "Refractive Caustics", true);
  SOCKET_BOOLEAN(use_photon_caustics, "Use Photon Caustics", false);
  SOCKET_BOOLEAN(use_gaussian_surface_density, "3D Gaussian Surface Density", false);
  SOCKET_FLOAT(gaussian_surface_support, "Maximum Gaussian Support", 0.05f);
  SOCKET_INT(gaussian_surface_neighbors, "Gaussian Target Neighbors", 16);
  SOCKET_FLOAT(gaussian_surface_frame, "Gaussian Surface Frame", 0.0f);
  SOCKET_INT(photon_caustics_count, "Photon Caustics Count", 65536);
  SOCKET_INT(photon_caustics_gather_max, "Photon Gather Limit", 0);
  SOCKET_INT(photon_caustics_update_interval, "Photon Caustics Update Interval", 1);
  SOCKET_FLOAT(photon_caustics_scatter, "Photon Caustics Scatter", 0.0f);
  SOCKET_FLOAT(photon_caustics_differential_scatter, "Photon Ellipse Scatter Factor", 0.25f);
  SOCKET_BOOLEAN(use_photon_adaptive_radius, "Use Adaptive Photon Radius", false);
  SOCKET_BOOLEAN(use_photon_gradient_guard, "Use Photon Gradient Guard", true);
  SOCKET_INT(
      photon_reconstruction_method, "Photon Reconstruction Method", PHOTON_RECONSTRUCTION_LEGACY);
  SOCKET_BOOLEAN(use_photon_neighbor_selection, "Compatibility Neighbor Selection", false);
  SOCKET_BOOLEAN(use_photon_cell_statistics, "Cell Adaptive Neighborhood", true);
  SOCKET_BOOLEAN(use_photon_neural_bandwidth, "Local Neural Bandwidth", false);
  SOCKET_INT(photon_neighbor_samples, "Neighbor Evaluations", 16);
  SOCKET_BOOLEAN(use_photon_ser, "OptiX Photon SER", false);
  SOCKET_BOOLEAN(use_photon_query_index, "Photon Query Index", true);
  SOCKET_FLOAT(photon_reconstruction_pilot_scale, "Photon Statistical Radius Scale", 1.0f);
  SOCKET_BOOLEAN(use_photon_beam_continuity, "Use Photon Beam Continuity", false);
  SOCKET_INT(photon_reconstruction_filter,
             "Photon Reconstruction Filter",
             PHOTON_RECONSTRUCTION_FILTER_LEGACY);
  SOCKET_FLOAT(
      photon_reconstruction_normal_angle, "Photon Reconstruction Normal Angle", M_PI_F / 6.0f);
  SOCKET_INT(photon_adaptive_neighbors, "Photon Adaptive Neighbors", 16);
  SOCKET_FLOAT(photon_adaptive_max_scale, "Photon Adaptive Max Scale", 2.0f);
  SOCKET_FLOAT(photon_gradient_strength, "Photon Gradient Strength", 1.0f);
  SOCKET_BOOLEAN(use_photon_guiding, "Use Photon Guiding", false);
  SOCKET_BOOLEAN(use_photon_area_guiding, "Use Photon Area Guiding", false);
  SOCKET_FLOAT(photon_caustics_noise_strength, "Photon Noise Strength", 1.0f);
  SOCKET_FLOAT(photon_caustics_ellipse_noise_strength, "Ellipse Photon Noise Strength", 0.25f);
  SOCKET_FLOAT(photon_caustics_roughness_spread, "Rough Photon Spread", 1.0f);
  SOCKET_FLOAT(photon_caustics_radius, "Photon Caustics Radius", 0.05f);
  SOCKET_FLOAT(caustics_volume_spread, "Caustics Volume Spread", 5.0f);
  SOCKET_BOOLEAN(photon_caustics_separate_sampling, "Separate Photon Convergence", true);
  SOCKET_BOOLEAN(photon_caustics_independent_samples, "Independent Photon Budget", false);
  SOCKET_INT(photon_caustics_samples, "Photon Samples", 256);
  SOCKET_INT(photon_caustics_native_samples, "Native Samples", 0);
  SOCKET_BOOLEAN(photon_caustics_differentials, "Photon Caustics Differentials", true);
  SOCKET_BOOLEAN(use_photon_spectral_differentials, "Spectral Photon Differentials", true);
  SOCKET_FLOAT(photon_caustics_min_radius, "Photon Caustics Minimum Radius", 0.0f);
  SOCKET_FLOAT(filter_glossy, "Filter Glossy", 1.0f);

  SOCKET_BOOLEAN(use_direct_light, "Use Direct Light", true);
  SOCKET_BOOLEAN(use_indirect_light, "Use Indirect Light", true);
  SOCKET_BOOLEAN(use_diffuse, "Use Diffuse", true);
  SOCKET_BOOLEAN(use_glossy, "Use Glossy", true);
  SOCKET_BOOLEAN(use_transmission, "Use Transmission", true);
  SOCKET_BOOLEAN(use_emission, "Use Emission", true);

  SOCKET_INT(seed, "Seed", 0);

  SOCKET_FLOAT(sample_clamp_direct, "Sample Clamp Direct", 0.0f);
  SOCKET_FLOAT(sample_clamp_indirect, "Sample Clamp Indirect", 10.0f);
  SOCKET_BOOLEAN(motion_blur, "Motion Blur", false);
  SOCKET_BOOLEAN(use_relative_motion_blur, "Relative Motion Blur", false);
  SOCKET_BOOLEAN(use_photon_motion_blur_correction, "Photon Motion Blur Correction", true);

  SOCKET_INT(aa_samples, "AA Samples", 0);
  SOCKET_BOOLEAN(use_sample_subset, "Use Sample Subset", false);
  SOCKET_INT(sample_subset_offset, "Sample Subset Offset", 0);
  SOCKET_INT(sample_subset_length, "Sample Subset Length", MAX_SAMPLES);

  SOCKET_BOOLEAN(use_adaptive_sampling, "Use Adaptive Sampling", true);
  SOCKET_FLOAT(adaptive_threshold, "Adaptive Threshold", 0.01f);
  SOCKET_INT(adaptive_min_samples, "Adaptive Min Samples", 0);

  SOCKET_BOOLEAN(use_light_tree, "Use light tree to optimize many light sampling", true);
  SOCKET_FLOAT(light_sampling_threshold, "Light Sampling Threshold", 0.0f);

  static NodeEnum sampling_pattern_enum;
  sampling_pattern_enum.insert("sobol_burley", SAMPLING_PATTERN_SOBOL_BURLEY);
  sampling_pattern_enum.insert("tabulated_sobol", SAMPLING_PATTERN_TABULATED_SOBOL);
  sampling_pattern_enum.insert("blue_noise_pure", SAMPLING_PATTERN_BLUE_NOISE_PURE);
  sampling_pattern_enum.insert("blue_noise_round", SAMPLING_PATTERN_BLUE_NOISE_ROUND);
  sampling_pattern_enum.insert("blue_noise_first", SAMPLING_PATTERN_BLUE_NOISE_FIRST);
  SOCKET_ENUM(sampling_pattern,
              "Sampling Pattern",
              sampling_pattern_enum,
              SAMPLING_PATTERN_TABULATED_SOBOL);
  SOCKET_FLOAT(scrambling_distance, "Scrambling Distance", 1.0f);

  SOCKET_BOOLEAN(use_pixel_jitter, "Use Pixel Jitter", false);
  SOCKET_BOOLEAN(use_custom_pixel_jitter_sample, "Use custom pixel jitter sample value", false);
  SOCKET_FLOAT_ARRAY(
      custom_pixel_jitter_sample, "Custom pixel jitter sample overwrite value", array<float>());

  static NodeEnum denoiser_type_enum;
  denoiser_type_enum.insert("none", DENOISER_NONE);
  denoiser_type_enum.insert("optix", DENOISER_OPTIX);
  denoiser_type_enum.insert("openimagedenoise", DENOISER_OPENIMAGEDENOISE);
  denoiser_type_enum.insert("dlss", DENOISER_DLSS);

  static NodeEnum denoiser_prefilter_enum;
  denoiser_prefilter_enum.insert("none", DENOISER_PREFILTER_NONE);
  denoiser_prefilter_enum.insert("fast", DENOISER_PREFILTER_FAST);
  denoiser_prefilter_enum.insert("accurate", DENOISER_PREFILTER_ACCURATE);

  static NodeEnum denoiser_quality_enum;
  denoiser_quality_enum.insert("high", DENOISER_QUALITY_HIGH);
  denoiser_quality_enum.insert("balanced", DENOISER_QUALITY_BALANCED);
  denoiser_quality_enum.insert("fast", DENOISER_QUALITY_FAST);

  /* Default to accurate denoising with OpenImageDenoise. For interactive viewport
   * it's best use OptiX and disable the normal pass since it does not always have
   * the desired effect for that denoiser. */
  SOCKET_BOOLEAN(use_denoise, "Use Denoiser", false);
  SOCKET_ENUM(denoiser_type, "Denoiser Type", denoiser_type_enum, DENOISER_OPENIMAGEDENOISE);
  SOCKET_INT(denoise_start_sample, "Start Sample to Denoise", 0);
  SOCKET_INT(denoiser_passes, "Denoiser Passes", DENOISER_PASS_ALBEDO | DENOISER_PASS_NORMAL);
  SOCKET_ENUM(denoiser_prefilter,
              "Denoiser Prefilter",
              denoiser_prefilter_enum,
              DENOISER_PREFILTER_ACCURATE);
  SOCKET_BOOLEAN(denoise_use_gpu, "Denoise on GPU", true);
  SOCKET_ENUM(denoiser_quality, "Denoiser Quality", denoiser_quality_enum, DENOISER_QUALITY_HIGH);
  SOCKET_FLOAT(denoiser_upscale_factor, "Denoiser Upscale Factor", 1.0f);
  SOCKET_BOOLEAN(dlss_progressive, "Progressive DLSS", false);
  SOCKET_BOOLEAN(dlss_navigating, "DLSS Navigation", false);
  SOCKET_FLOAT(dlss_navigation_scale, "DLSS Navigation Scale", 1.0f);

  return type;
}

Integrator::Integrator() : Node(get_node_type()) {}

Integrator::~Integrator() = default;

void Integrator::device_update(Device *device, DeviceScene *dscene, Scene *scene)
{
  if (!is_modified()) {
    return;
  }

  const scoped_callback_timer timer([scene](double time) {
    if (scene->update_stats) {
      scene->update_stats->integrator.times.add_entry({"device_update", time});
    }
  });

  if (use_denoise && denoiser_type == DENOISER_DLSS) {
    /* Progressive Film already integrates the pixel filter over its sample sequence. */
    use_pixel_jitter = !dlss_progressive || dlss_navigating;
  }

  KernelIntegrator *kintegrator = &dscene->data.integrator;

  device_free(device, dscene);

  /* integrator parameters */

  /* Plus one so that a bounce of 0 indicates no global illumination, only direct illumination. */
  kintegrator->min_bounce = min_bounce + 1;
  kintegrator->max_bounce = max_bounce + 1;

  kintegrator->max_diffuse_bounce = max_diffuse_bounce + 1;
  kintegrator->max_glossy_bounce = max_glossy_bounce + 1;
  kintegrator->max_transmission_bounce = max_transmission_bounce + 1;
  kintegrator->max_volume_bounce = max_volume_bounce + 1;

  kintegrator->transparent_min_bounce = transparent_min_bounce + 1;

  /* Unlike other type of bounces, 0 transparent bounce means there is no transparent bounce in the
   * scene. */
  kintegrator->transparent_max_bounce = transparent_max_bounce;

  kintegrator->ao_bounces = (ao_factor != 0.0f) ? ao_bounces : 0;
  kintegrator->ao_bounces_distance = ao_distance;
  kintegrator->ao_bounces_factor = ao_factor;
  kintegrator->ao_additive_factor = ao_additive_factor;

#ifdef WITH_CYCLES_DEBUG
  kintegrator->direct_light_sampling_type = direct_light_sampling_type;
#else
  kintegrator->direct_light_sampling_type = DIRECT_LIGHT_SAMPLING_MIS;
#endif

  /* Transparent Shadows
   * We only need to enable transparent shadows, if we actually have
   * transparent shaders in the scene. Otherwise we can disable it
   * to improve performance a bit. */
  kintegrator->transparent_shadows = false;
  for (Shader *shader : scene->shaders) {
    if (shader->reference_count() == 0) {
      continue;
    }
    /* keep this in sync with SD_HAS_TRANSPARENT_SHADOW in shader.cpp */
    if ((shader->has_surface_transparent && shader->get_use_transparent_shadow()) ||
        shader->has_volume)
    {
      kintegrator->transparent_shadows = true;
      break;
    }
  }

  /* TODO(sergey): Treat Gaussian splats as semi-transparent objects. */
  /* It will allow accumulation of transparency in the intersect_shadows_all(). */

  kintegrator->volume_ray_marching = volume_ray_marching;
  kintegrator->volume_max_steps = volume_max_steps;

  kintegrator->use_far_origin_precision = use_far_origin_precision;
  kintegrator->caustics_reflective = caustics_reflective;
  kintegrator->caustics_refractive = caustics_refractive;
  /* Scene device update validates the photon method after shaders, lights and geometry are
   * current. Do not overwrite its effective use_photon_caustics flag with the user preference. */
  kintegrator->use_gaussian_surface_density = use_gaussian_surface_density;
  kintegrator->gaussian_surface_support = isfinite_safe(gaussian_surface_support) ?
                                             clamp(gaussian_surface_support, 1e-6f, 1e12f) :
                                             0.05f;
  kintegrator->gaussian_surface_neighbors = clamp(gaussian_surface_neighbors, 4, 128);
  kintegrator->gaussian_surface_frame = gaussian_surface_frame;
  kintegrator->photon_caustics_count = clamp(photon_caustics_count, 1024, int(PHOTON_MAX_EMISSIONS));
  kintegrator->photon_caustics_gather_max = clamp(photon_caustics_gather_max, 0, 1 << 20);
  kintegrator->photon_caustics_update_interval = clamp(photon_caustics_update_interval, 1, 4096);
  kintegrator->photon_caustics_scatter = isfinite_safe(photon_caustics_scatter) ?
                                             max(photon_caustics_scatter, 0.0f) :
                                             0.0f;
  kintegrator->photon_caustics_differential_scatter = isfinite_safe(
                                                          photon_caustics_differential_scatter) ?
                                                          max(photon_caustics_differential_scatter,
                                                              0.0f) :
                                                          0.25f;
  /* A zero or negative width requests the original kernel. Keep the RNA value intact. */
  kintegrator->caustics_volume_spread =
      isfinite_safe(caustics_volume_spread) && caustics_volume_spread > 0.0f ?
          caustics_volume_spread : 1.0f;
  kintegrator->photon_caustics_radius = isfinite_safe(photon_caustics_radius) ?
                                            max(photon_caustics_radius, 1e-6f) :
                                            0.05f;
  const AdaptiveSampling native_sampling = get_native_adaptive_sampling();
  kintegrator->photon_native_samples = clamp(
      photon_caustics_native_samples > 0 ? photon_caustics_native_samples : aa_samples,
      1,
      MAX_SAMPLES);
  kintegrator->photon_samples = photon_caustics_independent_samples &&
                                        photon_caustics_separate_sampling &&
                                        !scene->film->get_use_deep_output() ?
                                    clamp(photon_caustics_samples, 1, MAX_SAMPLES) :
                                    kintegrator->photon_native_samples;
  kintegrator->photon_native_adaptive = native_sampling.use;
  kintegrator->photon_native_min_samples = native_sampling.min_samples;
  kintegrator->photon_caustics_roughness_spread = isfinite_safe(photon_caustics_roughness_spread) ?
                                                      max(photon_caustics_roughness_spread, 0.0f) :
                                                      1.0f;
  kintegrator->photon_adaptive_max_scale = isfinite_safe(photon_adaptive_max_scale) ?
                                               clamp(photon_adaptive_max_scale, 1.0f, 4.0f) :
                                               2.0f;
  kintegrator->use_photon_adaptive_radius = !use_gaussian_surface_density &&
                                            use_photon_adaptive_radius &&
                                            kintegrator->photon_adaptive_max_scale > 1.0f;
  kintegrator->photon_reconstruction_method =
      kintegrator->use_photon_adaptive_radius ?
          clamp(photon_reconstruction_method,
                int(PHOTON_RECONSTRUCTION_LEGACY),
                int(PHOTON_RECONSTRUCTION_ELLIPSE_COVERAGE)) :
          PHOTON_RECONSTRUCTION_LEGACY;
  kintegrator->photon_reconstruction_pilot_scale =
      isfinite_safe(photon_reconstruction_pilot_scale) ?
          clamp(photon_reconstruction_pilot_scale, 1.0f, 4.0f) :
          1.0f;
  kintegrator->photon_neighbor_samples = use_photon_neighbor_selection &&
                                                 kintegrator->use_photon_adaptive_radius &&
                                                 kintegrator->photon_reconstruction_method ==
                                                     PHOTON_RECONSTRUCTION_ELLIPSE_COVERAGE ?
                                             clamp(photon_neighbor_samples, 1, 32) :
                                             0;
  kintegrator->use_photon_ser = use_photon_ser;
  kintegrator->use_photon_query_index = use_photon_query_index;
  kintegrator->use_photon_cell_statistics = use_photon_cell_statistics &&
                                            kintegrator->use_photon_adaptive_radius &&
                                            kintegrator->photon_reconstruction_method ==
                                                PHOTON_RECONSTRUCTION_ELLIPSE_COVERAGE &&
                                            kintegrator->photon_reconstruction_pilot_scale > 1.0f;
  kintegrator->use_photon_neural_bandwidth = use_photon_neural_bandwidth &&
                                            kintegrator->use_photon_cell_statistics;
  kintegrator->use_photon_beam_continuity = use_photon_beam_continuity &&
                                            kintegrator->use_photon_adaptive_radius &&
                                            kintegrator->photon_reconstruction_method !=
                                                PHOTON_RECONSTRUCTION_LEGACY;
  kintegrator->photon_reconstruction_filter =
      kintegrator->use_photon_adaptive_radius ?
          clamp(photon_reconstruction_filter,
                int(PHOTON_RECONSTRUCTION_FILTER_LEGACY),
                int(PHOTON_RECONSTRUCTION_FILTER_PATH_NORMAL)) :
          PHOTON_RECONSTRUCTION_FILTER_LEGACY;
  kintegrator->photon_reconstruction_normal_cos = cosf(
      isfinite_safe(photon_reconstruction_normal_angle) ?
          clamp(photon_reconstruction_normal_angle, 0.0f, M_PI_F) :
          M_PI_F / 6.0f);
  kintegrator->use_photon_gradient_guard = use_photon_gradient_guard;
  kintegrator->photon_adaptive_neighbors = clamp(photon_adaptive_neighbors, 4, 256);
  kintegrator->photon_gradient_strength = isfinite_safe(photon_gradient_strength) ?
                                              max(photon_gradient_strength, 0.0f) :
                                              1.0f;
  kintegrator->use_photon_guiding = use_photon_guiding;
  kintegrator->use_photon_area_guiding = use_photon_area_guiding;
  kintegrator->photon_caustics_noise_strength = isfinite_safe(photon_caustics_noise_strength) ?
                                                    max(photon_caustics_noise_strength, 0.0f) :
                                                    1.0f;
  kintegrator->photon_caustics_ellipse_noise_strength =
      isfinite_safe(photon_caustics_ellipse_noise_strength) ?
          max(photon_caustics_ellipse_noise_strength, 0.0f) :
          0.25f;
  kintegrator->photon_caustics_differentials = !use_gaussian_surface_density &&
                                              photon_caustics_differentials;
  kintegrator->use_photon_spectral_differentials = kintegrator->photon_caustics_differentials &&
                                                   use_photon_spectral_differentials;
  kintegrator->photon_caustics_min_radius = clamp(
      (isfinite_safe(photon_caustics_min_radius) && photon_caustics_min_radius > 0.0f) ?
          photon_caustics_min_radius :
          0.05f * kintegrator->photon_caustics_radius,
      1e-6f,
      kintegrator->photon_caustics_radius);
  kintegrator->filter_glossy = (filter_glossy == 0.0f) ? FLT_MAX : 1.0f / filter_glossy;
  kintegrator->differential_widen_scale = min(1.0f, filter_glossy);

  kintegrator->filter_closures = 0;
  if (!use_direct_light) {
    kintegrator->filter_closures |= FILTER_CLOSURE_DIRECT_LIGHT;
  }
  if (!use_indirect_light) {
    kintegrator->min_bounce = 1;
    kintegrator->max_bounce = 1;
  }
  if (!use_diffuse) {
    kintegrator->filter_closures |= FILTER_CLOSURE_DIFFUSE;
  }
  if (!use_glossy) {
    kintegrator->filter_closures |= FILTER_CLOSURE_GLOSSY;
  }
  if (!use_transmission) {
    kintegrator->filter_closures |= FILTER_CLOSURE_TRANSMISSION;
  }
  if (!use_emission) {
    kintegrator->filter_closures |= FILTER_CLOSURE_EMISSION;
  }
  if (scene->bake_manager->get_baking()) {
    /* Baking does not need to trace through transparency, we only want to bake
     * the object itself. */
    kintegrator->filter_closures |= FILTER_CLOSURE_TRANSPARENT;
  }

  const GuidingParams guiding_params = get_guiding_params(device);
  kintegrator->use_guiding = guiding_params.use;
  kintegrator->train_guiding = kintegrator->use_guiding;
  kintegrator->use_surface_guiding = guiding_params.use_surface_guiding;
  kintegrator->use_volume_guiding = guiding_params.use_volume_guiding;
  kintegrator->surface_guiding_probability = surface_guiding_probability;
  kintegrator->volume_guiding_probability = volume_guiding_probability;
  kintegrator->use_guiding_direct_light = use_guiding_direct_light;
  kintegrator->use_guiding_mis_weights = use_guiding_mis_weights;
  kintegrator->use_gpu_guiding = use_gpu_guiding;
  kintegrator->gpu_guiding_training_samples = clamp(gpu_guiding_training_samples, 1, MAX_SAMPLES);
  kintegrator->gpu_guiding_probability = clamp(gpu_guiding_probability, 0.0f, 0.9f);
  kintegrator->guiding_distribution_type = guiding_params.type;
  kintegrator->guiding_directional_sampling_type = guiding_params.sampling_type;
  kintegrator->guiding_roughness_threshold = guiding_params.roughness_threshold;

  kintegrator->sample_clamp_direct = (sample_clamp_direct == 0.0f) ? FLT_MAX :
                                                                     sample_clamp_direct * 3.0f;
  kintegrator->sample_clamp_indirect = (sample_clamp_indirect == 0.0f) ?
                                           FLT_MAX :
                                           sample_clamp_indirect * 3.0f;

  const int clamped_aa_samples = min(aa_samples, MAX_SAMPLES);

  kintegrator->sampling_pattern = sampling_pattern;
  kintegrator->scrambling_distance = scrambling_distance;
  kintegrator->sobol_index_mask = reverse_integer_bits(next_power_of_two(clamped_aa_samples - 1) -
                                                       1);
  kintegrator->blue_noise_sequence_length = clamped_aa_samples;
  if (kintegrator->sampling_pattern == SAMPLING_PATTERN_BLUE_NOISE_ROUND) {
    if (!is_power_of_two(clamped_aa_samples)) {
      kintegrator->blue_noise_sequence_length = next_power_of_two(clamped_aa_samples);
    }
    kintegrator->sampling_pattern = SAMPLING_PATTERN_BLUE_NOISE_PURE;
  }
  if (kintegrator->sampling_pattern == SAMPLING_PATTERN_BLUE_NOISE_FIRST) {
    kintegrator->blue_noise_sequence_length -= 1;
  }

  /* Randomize the seed every frame when applying pixel jitter. */
  if (use_pixel_jitter) {
    if (use_custom_pixel_jitter_sample) {
      kintegrator->seed = hash_uint2(seed, pixel_jitter_frame);
    }
    else {
      kintegrator->seed = hash_uint3(seed, pixel_jitter_state.a2, pixel_jitter_state.a3);
    }
  }
  /* The blue-noise sampler needs a randomized seed to scramble properly, providing e.g. 0 won't
   * work properly. Therefore, hash the seed in those cases. */
  else if (kintegrator->sampling_pattern == SAMPLING_PATTERN_BLUE_NOISE_FIRST ||
           kintegrator->sampling_pattern == SAMPLING_PATTERN_BLUE_NOISE_PURE)
  {
    kintegrator->seed = hash_uint(seed);
  }
  else {
    kintegrator->seed = seed;
  }

  /* NOTE: The kintegrator->use_light_tree is assigned to the efficient value in the light manager,
   * and the synchronization code is expected to tag the light manager for update when the
   * `use_light_tree` is changed. */
  if (light_sampling_threshold > 0.0f && !kintegrator->use_light_tree) {
    kintegrator->light_inv_rr_threshold = scene->film->get_exposure() / light_sampling_threshold;
  }
  else {
    kintegrator->light_inv_rr_threshold = 0.0f;
  }

  /* Build pre-tabulated Sobol samples if needed. */
  const int sequence_size = clamp(
      next_power_of_two(clamped_aa_samples - 1), MIN_TAB_SOBOL_SAMPLES, MAX_TAB_SOBOL_SAMPLES);
  const int table_size = sequence_size * NUM_TAB_SOBOL_PATTERNS * NUM_TAB_SOBOL_DIMENSIONS;
  if (kintegrator->sampling_pattern == SAMPLING_PATTERN_TABULATED_SOBOL &&
      dscene->sample_pattern_lut.size() != table_size)
  {
    kintegrator->tabulated_sobol_sequence_size = sequence_size;

    if (dscene->sample_pattern_lut.size() != 0) {
      dscene->sample_pattern_lut.free();
    }
    float4 *directions = (float4 *)dscene->sample_pattern_lut.alloc(table_size);
    TaskPool pool;
    for (int j = 0; j < NUM_TAB_SOBOL_PATTERNS; ++j) {
      float4 *sequence = directions + j * sequence_size;
      pool.push([sequence, sequence_size, j] {
        tabulated_sobol_generate_4D(sequence, sequence_size, j);
      });
    }
    pool.wait_work();

    dscene->sample_pattern_lut.copy_to_device();
  }

  scene_has_shadow_catcher_ = scene->has_shadow_catcher();
  kintegrator->has_shadow_catcher = scene_has_shadow_catcher_;

  if (use_pixel_jitter) {
    if (use_custom_pixel_jitter_sample) {
      kintegrator->pixel_jitter = make_float2(custom_pixel_jitter_sample[0],
                                              custom_pixel_jitter_sample[1]);
      ++pixel_jitter_frame;
    }
    else {
      kintegrator->pixel_jitter = pixel_jitter_state.next();
    }
  }
  else {
    kintegrator->pixel_jitter = make_float2(FLT_MAX);
    pixel_jitter_state.reset();
  }

  dscene->sample_pattern_lut.clear_modified();
  clear_modified();
}

void Integrator::device_free(Device * /*unused*/, DeviceScene *dscene, bool force_free)
{
  dscene->sample_pattern_lut.free_if_need_realloc(force_free);
}

bool Integrator::is_modified() const
{
  return Node::is_modified() || shadow_catcher_needs_recalc_;
}

void Integrator::clear_modified()
{
  Node::clear_modified();
  shadow_catcher_needs_recalc_ = false;
}

void Integrator::tag_update(Scene *scene, const uint32_t flag)
{
  if (flag == UPDATE_ALL) {
    tag_modified();
  }

  if (flag & AO_PASS_MODIFIED) {
    /* tag only the ao_bounces socket as modified so we avoid updating sample_pattern_lut
     * unnecessarily */
    tag_ao_bounces_modified();
  }

  if (flag & OBJECT_MANAGER) {
    shadow_catcher_needs_recalc_ = true;
  }

  if (motion_blur_is_modified()) {
    scene->object_manager->tag_update(scene, ObjectManager::MOTION_BLUR_MODIFIED);
    scene->camera->tag_modified();
  }

  /* Moving analytical lamps require the global light distribution in Photon mode.
   * Rebuild it when switching methods in a persistent scene. */
  if (use_photon_caustics_is_modified() || motion_blur_is_modified()) {
    scene->light_manager->tag_update(scene, LightManager::UPDATE_ALL);
  }

  if (volume_ray_marching_is_modified()) {
    scene->volume_manager->tag_update_algorithm();
    scene->geometry_manager->tag_update(scene, GeometryManager::VOLUME_MODIFIED);
  }
}

uint64_t Integrator::get_kernel_features() const
{
  uint64_t kernel_features = 0;

  if (ao_additive_factor != 0.0f) {
    kernel_features |= KERNEL_FEATURE_AO_ADDITIVE;
  }

  if (get_use_light_tree()) {
    kernel_features |= KERNEL_FEATURE_LIGHT_TREE;
  }

  return kernel_features;
}

AdaptiveSampling Integrator::get_adaptive_sampling() const
{
  /* Photon estimates always use their complete budget. Only native lighting
   * needs convergence checks and an adaptive auxiliary film. */
  return get_native_adaptive_sampling();
}

AdaptiveSampling Integrator::get_native_adaptive_sampling() const
{
  AdaptiveSampling adaptive_sampling;

  adaptive_sampling.use = use_adaptive_sampling;

  /* Disable sample count pass with upscaling. */
  if (use_denoise && (denoiser_upscale_factor != 1.0f || denoiser_type == DENOISER_DLSS)) {
    adaptive_sampling.use = false;
  }

  if (!adaptive_sampling.use) {
    return adaptive_sampling;
  }

  const int native_samples = use_photon_caustics && photon_caustics_separate_sampling &&
                                     photon_caustics_native_samples > 0 ?
                                 photon_caustics_native_samples :
                                 aa_samples;
  const int clamped_aa_samples = min(native_samples, MAX_SAMPLES);

  if (clamped_aa_samples > 0 && adaptive_threshold == 0.0f) {
    adaptive_sampling.threshold = max(0.001f, 1.0f / (float)clamped_aa_samples);
    LOG_INFO << "Adaptive sampling: automatic threshold = " << adaptive_sampling.threshold;
  }
  else {
    adaptive_sampling.threshold = adaptive_threshold;
  }

  if (use_sample_subset && clamped_aa_samples > 0) {
    const int subset_samples = max(
        min(sample_subset_offset + sample_subset_length, clamped_aa_samples) -
            sample_subset_offset,
        0);

    adaptive_sampling.threshold *= sqrtf((float)subset_samples / (float)clamped_aa_samples);
  }

  if (adaptive_sampling.threshold > 0 && adaptive_min_samples == 0) {
    /* Threshold 0.1 -> 32, 0.01 -> 64, 0.001 -> 128.
     * This is highly scene dependent, we make a guess that seemed to work well
     * in various test scenes. */
    const int min_samples = (int)ceilf(16.0f / powf(adaptive_sampling.threshold, 0.3f));
    adaptive_sampling.min_samples = max(4, min_samples);
    LOG_INFO << "Adaptive sampling: automatic min samples = " << adaptive_sampling.min_samples;
  }
  else {
    adaptive_sampling.min_samples = max(4, adaptive_min_samples);
  }

  /* Arbitrary factor that makes the threshold more similar to what is was before,
   * and gives arguably more intuitive values. */
  adaptive_sampling.threshold *= 5.0f;

  adaptive_sampling.adaptive_step = 16;

  DCHECK(is_power_of_two(adaptive_sampling.adaptive_step))
      << "Adaptive step must be a power of two for bitwise operations to work";

  return adaptive_sampling;
}

DenoiseParams Integrator::get_denoise_params() const
{
  DenoiseParams denoise_params;

  denoise_params.use = use_denoise;

  denoise_params.type = denoiser_type;

  denoise_params.use_gpu = denoise_use_gpu;

  denoise_params.start_sample = denoise_start_sample;

  denoise_params.passes = denoiser_passes;

  denoise_params.prefilter = denoiser_prefilter;
  denoise_params.quality = denoiser_quality;
  denoise_params.upscale_factor = denoiser_upscale_factor;
  if (denoiser_type == DENOISER_DLSS && dlss_progressive) {
    denoise_params.dlss_progressive = !dlss_navigating;
    if (dlss_navigating) {
      denoise_params.upscale_factor = max(denoiser_upscale_factor, dlss_navigation_scale);
    }
    const float scale = denoise_params.upscale_factor;
    denoise_params.quality = scale >= 2.0f ? DENOISER_QUALITY_FAST :
                            scale > 1.51f ? DENOISER_QUALITY_BALANCED : DENOISER_QUALITY_HIGH;
  }

  if (scene_has_shadow_catcher_) {
    /* Disable upscaling with shadow catcher, since not all passes required for shadow catcher
     * compositing can be upscaled currently. */
    denoise_params.upscale_factor = 1.0f;
  }

  return denoise_params;
}

GuidingParams Integrator::get_guiding_params(const Device *device) const
{
  const bool use = use_guiding && device->info.has_guiding;

  GuidingParams guiding_params;
  guiding_params.use_surface_guiding = use && use_surface_guiding &&
                                       surface_guiding_probability > 0.0f;
  guiding_params.use_volume_guiding = use && use_volume_guiding &&
                                      volume_guiding_probability > 0.0f;
  guiding_params.use = guiding_params.use_surface_guiding || guiding_params.use_volume_guiding;
  guiding_params.type = guiding_distribution_type;
  guiding_params.training_samples = guiding_training_samples;
  guiding_params.deterministic = deterministic_guiding;
  guiding_params.sampling_type = guiding_directional_sampling_type;
  // In Blender/Cycles the user set roughness is squared to behave more linear.
  guiding_params.roughness_threshold = guiding_roughness_threshold * guiding_roughness_threshold;
  return guiding_params;
}
CCL_NAMESPACE_END
