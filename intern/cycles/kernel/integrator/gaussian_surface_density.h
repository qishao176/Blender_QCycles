/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "kernel/integrator/photon_caustics.h"

CCL_NAMESPACE_BEGIN

#ifdef __PHOTON_CAUSTICS__

/* Lifetime is exactly one camera vertex. No shared per-pixel state can survive
 * a restart, a change in shutter time or another wavefront sample at this pixel. */
struct GaussianVisiblePoint {
  float3 P, Ng, N, wo;
  int object, prim, shader;
  uint lobes;
  float roughness;
  uint pixel, sample;
  int lightgroup_pass;
  LPEMask lpe_states;
  float frame;
  uint generation;
};

enum GaussianSurfaceStatus {
  GAUSSIAN_SURFACE_OK,
  GAUSSIAN_SURFACE_LOW_CONFIDENCE,
  GAUSSIAN_SURFACE_EMPTY,
  GAUSSIAN_SURFACE_BOUNDARY,
  GAUSSIAN_SURFACE_INCOMPATIBLE,
  GAUSSIAN_SURFACE_INVALID,
};

struct GaussianSurfaceResult {
  Spectrum flux;
  Spectrum density;
  Spectrum radiance;
  float confidence;
  float nearest_squared;
  float condition;
  float anisotropy;
  uint support;
  uint evaluated;
  uint rejected;
  uint boundary;
  uint incompatible;
  uint invalid;
  GaussianSurfaceStatus status;
};

ccl_device_inline GaussianVisiblePoint
gaussian_surface_visible_point(KernelGlobals kg,
                               ConstIntegratorState state,
                               const ccl_private ShaderData *sd,
                               const KernelPhotonCausticsCache cache,
                               const uint lobes)
{
  GaussianVisiblePoint p;
  p.P = sd->P;
  p.Ng = photon_caustics_geometric_normal(sd);
  p.N = sd->N;
  p.wo = sd->wi;
  p.object = sd->object;
  p.prim = sd->prim;
  p.shader = sd->shader & SHADER_MASK;
  p.lobes = lobes;
  p.roughness = surface_shader_average_roughness(sd);
  p.pixel = INTEGRATOR_STATE(state, path, render_pixel_index);
  p.sample = INTEGRATOR_STATE(state, path, sample);
  /* The complete light-group row accepts all matching source IDs. LPE replay
   * below uses the original state to preserve query-mode and per-lobe weights. */
  p.lightgroup_pass = kernel_data.film.pass_lightgroup;
  p.lpe_states = (kernel_data.film.lpe_state_count || lpe_query_enabled(kg)) ?
                     LPE_STATE_READ(state, path, lpe_states) :
                     LPEMask{};
  p.frame = kernel_data.integrator.gaussian_surface_frame;
  p.generation = cache.gaussian_generation;
  return p;
}

ccl_device_inline bool gaussian_surface_depth_allowed(KernelGlobals kg,
                                                      ConstIntegratorState state,
                                                      const ccl_global KernelGaussianSurface *g)
{
  const uint glossy = photon_reflection_depth(g->path);
  const uint transmission = photon_transmission_depth(g->path);
  const uint through = photon_passthrough_depth(g->path);
  const uint depth = INTEGRATOR_STATE(state, path, bounce) + glossy + transmission;
  return depth + 1u <= uint(kernel_data.integrator.max_bounce) &&
         depth <= kernel_data_fetch(lights, g->light).max_bounces &&
         INTEGRATOR_STATE(state, path, glossy_bounce) + glossy <
             uint(kernel_data.integrator.max_glossy_bounce) &&
         INTEGRATOR_STATE(state, path, transmission_bounce) + transmission <
             uint(kernel_data.integrator.max_transmission_bounce) &&
         (!through || INTEGRATOR_STATE(state, path, transparent_bounce) + through <
                          uint(kernel_data.integrator.transparent_max_bounce));
}

/* Photon incidence is already measured per receiver area. Native Cycles returns
 * f*cos for a specified direction. There is no sampled receiver PDF to divide by. */
ccl_device_inline BsdfEval gaussian_surface_bsdf(KernelGlobals kg,
                                                 ConstIntegratorState state,
                                                 ccl_private ShaderData *sd,
                                                 const ccl_global KernelGaussianSurface *g,
                                                 const float3 wi)
{
  BsdfEval eval;
  bsdf_eval_init(&eval, zero_spectrum());
  const bool transmit = dot(sd->Ng, wi) < 0.0f;
  for (int i = 0; i < sd->num_closure; ++i) {
    const ccl_private ShaderClosure *sc = &sd->closure[i];
    if (!CLOSURE_IS_BSDF(sc->type) || !(sc->sample_weight > 0.0f) ||
        CLOSURE_IS_BSDF_SINGULAR(sc->type) || CLOSURE_IS_BSDF_TRANSPARENT(sc->type))
    {
      continue;
    }
    const bool diffuse = CLOSURE_IS_BSDF_DIFFUSE(sc->type);
    if (!(g->receivers & GAUSSIAN_RECEIVE_MEASUREMENT) &&
        !(g->receivers & (diffuse ? GAUSSIAN_RECEIVE_DIFFUSE : GAUSSIAN_RECEIVE_GLOSSY)))
    {
      continue;
    }
    if (transmit) {
      if (INTEGRATOR_STATE(state, path, transmission_bounce) + photon_transmission_depth(g->path) +
              1u >=
          uint(kernel_data.integrator.max_transmission_bounce))
      {
        continue;
      }
    }
    else if (diffuse ? INTEGRATOR_STATE(state, path, diffuse_bounce) + 1u >=
                           uint(kernel_data.integrator.max_diffuse_bounce) :
                       INTEGRATOR_STATE(state, path, glossy_bounce) +
                               photon_reflection_depth(g->path) + 1u >=
                           uint(kernel_data.integrator.max_glossy_bounce))
    {
      continue;
    }
    const float cosine = fabsf(dot(sc->N, wi));
    if (cosine > 1e-7f) {
      float pdf;
      const Spectrum f = bsdf_eval(kg, sd, sc, wi, &pdf) * sc->weight / cosine;
      bsdf_eval_accum(&eval, sc, wi, ensure_finite(f));
    }
  }
  return eval;
}

ccl_device_inline float4 gaussian_surface_precision(const ccl_global KernelGaussianSurface *g)
{
  return make_float4(g->fit.uu, g->fit.uv, g->fit.vv, g->fit.nn);
}

ccl_device_inline float gaussian_surface_weight(KernelGlobals kg,
                                                const ccl_private GaussianVisiblePoint *point,
                                                const ccl_global KernelGaussianSurface *g,
                                                const float3 delta,
                                                const float support,
                                                ccl_private GaussianSurfaceResult *result)
{
  if (g->generation != point->generation || g->stage != GAUSSIAN_SURFACE_READY ||
      !(g->fit.normalization > 0.0f) ||
      !(g->fit.condition >= 1.0f && g->fit.condition <= 1024.01f))
  {
    ++result->invalid;
    return 0.0f;
  }
  const float3 n = gaussian_surface_unpack(g->normal);
  float height;
  if (g->object != point->object || g->shader != point->shader ||
      !gaussian_surface_same_sheet(
          kg, g->prim, point->prim, g->mean, delta, n, point->Ng, support, &height))
  {
    ++result->boundary;
    return 0.0f;
  }
  if (!(g->receivers & (point->lobes | GAUSSIAN_RECEIVE_MEASUREMENT))) {
    ++result->incompatible;
    return 0.0f;
  }
  float3 u, v;
  make_orthonormals(n, &u, &v);
  return gaussian_surface_kernel(gaussian_surface_precision(g),
                                 g->fit.normalization,
                                 make_float3(dot(delta, u), dot(delta, v), height));
}

/* A wavelength can have negative working-space RGB components even for
 * positive power. Use the same signed observer as PT for the common D65
 * component. For the remaining tint, use the photon illuminant calibration
 * (its support and integral preserve each emitter primary). The source sign
 * is separate from these color-matching functions. */
ccl_device_inline bool gaussian_surface_flux(KernelGlobals kg,
                                             const KernelPhotonCausticsCache cache,
                                             const ccl_global KernelGaussianSurface *g,
                                             const int camera_group,
                                             const PhotonCausticsCameraSpectrum camera,
                                             ccl_private Spectrum *flux)
{
  const Spectrum tau = rgb_to_spectrum(g->tau);
#  ifdef __SPECTRAL__
  const bool spectral = (g->path & PHOTON_CAUSTICS_SPECTRAL) != 0;
  if (camera_group >= 0 || spectral) {
    const float sign = reduce_min(tau) < 0.0f ? -1.0f : 1.0f;
    const Spectrum magnitude = sign * tau;
    const Spectrum neutral = make_spectrum(reduce_min(magnitude));
    const Spectrum tint = magnitude - neutral;
    if (camera_group >= 0) {
      /* Camera throughput already carries the signed observer and wavelength
       * PDF. A spectral suffix was selected with probability 1 / groups. */
      const float groups = spectral ? float(cache.wavelength_groups) : 1.0f;
      const Spectrum colored = photon_caustics_evaluate_source(kg, tint, camera.source_basis);
      *flux = (sign * groups) * (neutral + colored * camera.response_scale);
      return true;
    }
    /* Use the emission ID. GPU slot order may change between launches. */
    const uint group = photon_wavelength_group(
        g->emission, cache.iteration, cache.wavelength_groups);
    const float u = photon_group_wavelength_random(
        cache.wavelength_random, group, cache.wavelength_groups);
    float wavelength, pdf;
    if (!gaussian_surface_sample_wavelength(cache.wavelength_random, u, &wavelength, &pdf)) {
      return false;
    }
    const Spectrum response = wavelength_to_rgb_d65(kg, wavelength) / pdf;
    if (is_zero(tint)) {
      *flux = tau * response;
      return true;
    }
    const float3 basis = photon_caustics_source_basis(kg, wavelength);
    const Spectrum colored = photon_caustics_evaluate_source(kg, tint, basis);
    *flux = sign * (neutral * response + colored * max(response, zero_spectrum()) *
                                             photon_caustics_dispersion_norm(kg));
    return true;
  }
#  endif
  *flux = tau;
  return true;
}

/* The shared spatial hash is a broad phase only. This evaluator has no access to
 * the legacy footprint, photon noise, gather budget or light-end raster filter. */
ccl_device_noinline void gaussian_surface_query(KernelGlobals kg,
                                                IntegratorState state,
                                                ccl_private ShaderData *sd,
                                                const ccl_private GaussianVisiblePoint *point,
                                                const bool crossing,
                                                const bool measurement,
                                                ccl_private GaussianSurfaceResult *result,
                                                ccl_global float *render_buffer)
{
  KernelPhotonCausticsCache cache = photon_caustics_cache(kg);
  if (crossing) {
    if (!cache.detector_hash) {
      return;
    }
    cache = photon_detector_reconstruction_view(cache);
    cache.query_next = cache.detector_query_next;
    cache.query_hash = cache.query_next ? cache.hash + cache.hash_size : nullptr;
  }
  if (!cache.gaussians || !cache.hash || !cache.photons || !cache.events || !cache.path_indices) {
    ++result->invalid;
    return;
  }

  const float width = gaussian_surface_cell_size(kg);
  const int camera_group = photon_caustics_camera_group(kg, state, cache);
  PhotonCausticsCameraSpectrum response = {one_spectrum(), zero_float3()};
#  ifdef __SPECTRAL__
  /* Matched spectral suffixes use this exact stratum too. Check the camera
   * prefix once before it can contribute to any light, AOV or support count. */
  if (camera_group >= 0) {
    const float u = photon_group_wavelength_random(
        cache.wavelength_random, uint(camera_group), cache.wavelength_groups);
    float wavelength, pdf;
    if (!gaussian_surface_sample_wavelength(cache.wavelength_random, u, &wavelength, &pdf)) {
      ++result->invalid;
      return;
    }
    const Spectrum w = INTEGRATOR_STATE(state, path, throughput);
    const Spectrum mask = make_float3(w.x > 0.0f, w.y > 0.0f, w.z > 0.0f);
    response = {mask * photon_caustics_dispersion_norm(kg),
                photon_caustics_source_basis(kg, wavelength)};
  }
#  endif
  const int lpe_count = kernel_data.film.lpe_state_count;
  kernel_assert(lpe_count <= LPE_STATE_CAPACITY);
  for (int light = 0; light < kernel_data.integrator.num_lights; ++light) {
    if (!photon_caustics_light_supported(kg, light)) {
      continue;
    }
    const float support = gaussian_surface_support(
        kg, kernel_data_fetch(lights, light).photon_radius_scale);
    const int3 lower = photon_caustics_cell(point->P - make_float3(support), width);
    const int3 upper = photon_caustics_cell(point->P + make_float3(support), width);
    const uint evaluated_before = result->evaluated;
    BsdfEval total;
    bsdf_eval_init(&total, zero_spectrum());
    Spectrum lpe[LPE_STATE_CAPACITY];
    for (int i = 0; i < lpe_count; ++i) {
      lpe[i] = zero_spectrum();
    }

    for (int z = lower.z; z <= upper.z; ++z) {
      for (int y = lower.y; y <= upper.y; ++y) {
        for (int x = lower.x; x <= upper.x; ++x) {
          const int3 cell = make_int3(x, y, z);
          uint entry = photon_query_head(cache, cell, light, false);
          while (entry && entry <= cache.capacity) {
            const uint slot = entry - 1u;
            const ccl_global KernelPhotonCaustic *evidence = &cache.photons[slot];
            const ccl_global KernelGaussianSurface *g = &cache.gaussians[slot];
            entry = cache.query_next ? cache.query_next[slot] : evidence->next;
            if (!g->receivers || g->light != light ||
                !gaussian_surface_same_cell(g->mean, cell, width))
            {
              continue;
            }
            const float3 delta = point->P - float3(g->mean);
            const float distance2 = len_squared(delta);
            if (distance2 >= sqr(support)) {
              continue;
            }
            const float kernel = gaussian_surface_weight(kg, point, g, delta, support, result);
            if (!(kernel > 0.0f)) {
              ++result->rejected;
              continue;
            }
            const float3 wi = gaussian_surface_unpack(g->direction);
            if (!gaussian_surface_depth_allowed(kg, state, g) ||
                !photon_caustics_wavelength_matches(cache, evidence, g->emission, camera_group) ||
                (!(measurement && (sd->runtime_flag & SR_BSDF_HAS_TRANSMISSION)) &&
                 (dot(sd->Ng, wi) <= 0.0f || dot(point->N, wi) <= 0.0f ||
                  dot(point->Ng, wi) * dot(point->Ng, point->wo) <= 0.0f)))
            {
              ++result->incompatible;
              ++result->rejected;
              continue;
            }

            Spectrum tau;
            if (!gaussian_surface_flux(kg, cache, g, camera_group, response, &tau)) {
              ++result->invalid;
              ++result->rejected;
              continue;
            }
            if (is_zero(tau)) {
              ++result->incompatible;
              ++result->rejected;
              continue;
            }
            const Spectrum density = tau * kernel;
            if (!isfinite_safe(density)) {
              ++result->invalid;
              ++result->rejected;
              continue;
            }
            ++result->support;
            result->nearest_squared = min(result->nearest_squared, distance2);
            result->confidence += g->fit.confidence;
            result->condition = max(result->condition, g->fit.condition);
            result->anisotropy = max(result->anisotropy,
                                     gaussian_surface_anisotropy(gaussian_surface_precision(g)));
            result->flux += tau;
            result->density += density;

            BsdfEval eval = gaussian_surface_bsdf(kg, state, sd, g, wi);
            if (bsdf_eval_is_zero(&eval)) {
              ++result->incompatible;
              continue;
            }
            ++result->evaluated;
            if (!crossing) {
              photon_guide_record(kg, state, cache, slot, evidence);
            }
            bsdf_eval_mul(&eval, density);
            total.diffuse += eval.diffuse;
            total.glossy += eval.glossy;
            total.sum += eval.sum;
            if (lpe_count || lpe_query_enabled(kg)) {
              photon_caustics_lpe_accum(kg, state, sd, cache, slot, evidence, &eval, lpe);
            }
          }
          if (entry) {
            ++result->invalid;
          }
        }
      }
    }
    if (result->evaluated != evaluated_before) {
      result->radiance += ensure_finite(INTEGRATOR_STATE(state, path, throughput) *
                                        bsdf_eval_sum(&total));
      photon_surface_write_light(kg, state, sd, &total, light, lpe, render_buffer);
    }
  }
}

ccl_device_inline GaussianSurfaceStatus
gaussian_surface_status(ccl_private GaussianSurfaceResult *result)
{
  if (result->support) {
    result->confidence /= float(result->support);
    /* A well-fitted but isolated tail is still a weak query. */
    result->confidence *= min(1.0f, float(result->support) / 4.0f);
    if (!result->evaluated) {
      return GAUSSIAN_SURFACE_INCOMPATIBLE;
    }
    return result->confidence < 0.5f ? GAUSSIAN_SURFACE_LOW_CONFIDENCE : GAUSSIAN_SURFACE_OK;
  }
  if (result->invalid) {
    return GAUSSIAN_SURFACE_INVALID;
  }
  if (result->boundary) {
    return GAUSSIAN_SURFACE_BOUNDARY;
  }
  return result->incompatible ? GAUSSIAN_SURFACE_INCOMPATIBLE : GAUSSIAN_SURFACE_EMPTY;
}

ccl_device_inline void gaussian_surface_write_value(ccl_global float *buffer,
                                                    const int offset,
                                                    const float value)
{
  if (offset != PASS_UNUSED) {
    film_write_pass_float(buffer + offset, value);
  }
}

/* Use one-hot fallback masks rather than averaging categorical integer codes. A
 * zero distance means no accepted support only when the support count is zero. */
ccl_device_inline void gaussian_surface_diagnostics(KernelGlobals kg,
                                                    IntegratorState state,
                                                    const ccl_private GaussianVisiblePoint *point,
                                                    const ccl_private GaussianSurfaceResult *r,
                                                    ccl_global float *render_buffer)
{
  ccl_global float *buffer = film_pass_pixel_render_buffer(kg, state, render_buffer);
  /* Radiance is additive across transparent captures and the physical endpoint.
   * Other statistics describe exactly the first visible query, never an average
   * of unrelated sheets or a confidence greater than one. */
  if (kernel_data.film.pass_gaussian_radiance != PASS_UNUSED) {
    film_write_pass_spectrum(buffer + kernel_data.film.pass_gaussian_radiance,
                             ensure_finite(r->radiance));
  }
  if (INTEGRATOR_STATE(state, path, photon_caustics) & GAUSSIAN_DIAGNOSTICS_WRITTEN) {
    return;
  }
  INTEGRATOR_STATE_WRITE(state, path, photon_caustics) |= GAUSSIAN_DIAGNOSTICS_WRITTEN;
  if (kernel_data.film.pass_gaussian_flux != PASS_UNUSED) {
    film_write_pass_spectrum(buffer + kernel_data.film.pass_gaussian_flux, ensure_finite(r->flux));
  }
  if (kernel_data.film.pass_gaussian_density != PASS_UNUSED) {
    film_write_pass_spectrum(buffer + kernel_data.film.pass_gaussian_density,
                             ensure_finite(r->density));
  }
  gaussian_surface_write_value(buffer, kernel_data.film.pass_gaussian_query, 1.0f);
  gaussian_surface_write_value(buffer, kernel_data.film.pass_gaussian_confidence, r->confidence);
  gaussian_surface_write_value(buffer, kernel_data.film.pass_gaussian_support, float(r->support));
  gaussian_surface_write_value(buffer,
                               kernel_data.film.pass_gaussian_nearest,
                               r->support ? sqrtf(r->nearest_squared) : 0.0f);
  gaussian_surface_write_value(buffer, kernel_data.film.pass_gaussian_condition, r->condition);
  gaussian_surface_write_value(buffer, kernel_data.film.pass_gaussian_anisotropy, r->anisotropy);
  gaussian_surface_write_value(
      buffer, kernel_data.film.pass_gaussian_rejected, float(r->rejected));
  gaussian_surface_write_value(buffer, kernel_data.film.pass_gaussian_roughness, point->roughness);
  gaussian_surface_write_value(buffer,
                               kernel_data.film.pass_gaussian_low,
                               float(r->status == GAUSSIAN_SURFACE_LOW_CONFIDENCE));
  gaussian_surface_write_value(
      buffer, kernel_data.film.pass_gaussian_empty, float(r->status == GAUSSIAN_SURFACE_EMPTY));
  gaussian_surface_write_value(buffer,
                               kernel_data.film.pass_gaussian_boundary,
                               float(r->status == GAUSSIAN_SURFACE_BOUNDARY));
  gaussian_surface_write_value(
      buffer, kernel_data.film.pass_gaussian_invalid, float(r->invalid != 0));
  gaussian_surface_write_value(buffer,
                               kernel_data.film.pass_gaussian_incompatible,
                               float(r->status == GAUSSIAN_SURFACE_INCOMPATIBLE));
}

ccl_device void integrator_gaussian_surface_density(KernelGlobals kg,
                                                    IntegratorState state,
                                                    ccl_private ShaderData *sd,
                                                    ccl_private ShaderData *receiver_sd,
                                                    ccl_global float *render_buffer)
{
  if (!photon_caustics_active(kg) ||
      ((kernel_data.film.photon_segment_stride || kernel_data.film.photon_compact) &&
       !path_state_photon_only(kg, state)))
  {
    return;
  }
  const KernelPhotonCausticsCache cache = photon_caustics_cache(kg);
  const bool measurement = receiver_sd && photon_caustics_detector_surface(sd);
  if (measurement) {
    /* A separate capture response contributes light without taking the first
     * physical receiver or changing the shader used for camera transport. */
    if (!(receiver_sd->runtime_flag & SR_BSDF_HAS_EVAL)) {
      return;
    }
    sd = receiver_sd;
  }
  else if ((INTEGRATOR_STATE(state, path, photon_caustics) & GAUSSIAN_SURFACE_VISITED) ||
           !photon_caustics_receiver(sd))
  {
    return;
  }
  const uint lobes = measurement ? uint(GAUSSIAN_RECEIVE_MEASUREMENT) : gaussian_surface_lobes(sd);
  if (!lobes) {
    return;
  }
  const GaussianVisiblePoint point = gaussian_surface_visible_point(kg, state, sd, cache, lobes);
  GaussianSurfaceResult result = {};
  result.nearest_squared = FLT_MAX;
  gaussian_surface_query(kg, state, sd, &point, measurement, measurement, &result, render_buffer);
  if (!measurement && (sd->shader_flag & SD_HAS_PHOTON_CAPTURE)) {
    gaussian_surface_query(kg, state, sd, &point, true, false, &result, render_buffer);
  }
  if (!result.support && cache.count &&
      !cache.count[measurement ? PHOTON_DETECTOR_CROSSINGS : PHOTON_MAP_STORED] &&
      cache.count[PHOTON_GAUSSIAN_INVALID_WAVELENGTH])
  {
    ++result.invalid;
  }
  result.status = gaussian_surface_status(&result);
  if (kernel_data.film.pass_gaussian_query != PASS_UNUSED) {
    gaussian_surface_diagnostics(kg, state, &point, &result, render_buffer);
  }
}

#endif /* __PHOTON_CAUSTICS__ */

CCL_NAMESPACE_END
