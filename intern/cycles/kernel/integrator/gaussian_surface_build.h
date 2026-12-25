/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "kernel/closure/bsdf.h"
#include "kernel/integrator/photon_cells.h"
#include "kernel/sample/gaussian_surface.h"
#include "util/types_normal.h"

CCL_NAMESPACE_BEGIN

#ifdef __PHOTON_CAUSTICS__

ccl_device_inline float gaussian_surface_support(KernelGlobals kg, const float light_scale)
{
  return clamp(kernel_data.integrator.gaussian_surface_support * light_scale, 1e-6f, 1e12f);
}

ccl_device_inline float gaussian_surface_cell_size(KernelGlobals kg)
{
  /* The fine pilot then covers at most two cells per axis. */
  return 0.5f * gaussian_surface_support(
                    kg, max(1.0f, kernel_data.integrator.photon_caustics_max_radius_scale));
}

ccl_device_inline uint gaussian_surface_lobes(const ccl_private ShaderData *sd)
{
  uint result = 0;
  for (int i = 0; i < sd->num_closure; ++i) {
    const ccl_private ShaderClosure *sc = &sd->closure[i];
    if (!(sc->sample_weight > 0.0f) || !CLOSURE_IS_BSDF(sc->type) ||
        CLOSURE_IS_BSDF_TRANSPARENT(sc->type) || CLOSURE_IS_BSDF_SINGULAR(sc->type))
    {
      continue;
    }
    if (CLOSURE_IS_BSDF_DIFFUSE(sc->type)) {
      result |= GAUSSIAN_RECEIVE_DIFFUSE;
    }
    else if (!CLOSURE_IS_BSDF_MICROFACET(sc->type) ||
             bsdf_microfacet_eval_flag((const ccl_private MicrofacetBsdf *)sc))
    {
      result |= GAUSSIAN_RECEIVE_GLOSSY;
    }
  }
  return result;
}

/* Append immutable evidence during light transport. Do not publish any partially
 * constructed generation. Fit storage is initialized after the emission fence. */
ccl_device_inline void gaussian_surface_initialize(const KernelPhotonCausticsCache cache,
                                                   const ccl_private ShaderData *sd,
                                                   const ccl_global KernelPhotonCaustic *photon,
                                                   const float3 tau,
                                                   const uint slot,
                                                   const uint path_index,
                                                   const bool detector,
                                                   const bool volume)
{
  ccl_global KernelGaussianSurface *g = (detector ? cache.detector_gaussians : cache.gaussians) +
                                        slot;
  g->receivers = volume ? 0u :
                          (detector ? GAUSSIAN_RECEIVE_MEASUREMENT : gaussian_surface_lobes(sd));
  g->generation = cache.gaussian_generation;
  if (!g->receivers) {
    return;
  }
  g->mean = photon->P;
  g->tau = tau;
  g->normal = photon->normal;
  g->direction = photon->direction;
  g->object = sd->object;
  g->prim = sd->prim;
  g->shader = sd->shader & SHADER_MASK;
  g->light = photon->light;
  g->emission = path_index;
  g->stage = GAUSSIAN_SURFACE_EVIDENCE;
  g->path = photon->pad;
}

ccl_device_inline float3 gaussian_surface_unpack(const uint value)
{
  packed_normal packed;
  packed.value = value;
  return packed.decode();
}

ccl_device_inline bool gaussian_surface_same_cell(const float3 p,
                                                  const int3 cell,
                                                  const float width)
{
  const int3 actual = photon_caustics_cell(p, width);
  return actual.x == cell.x && actual.y == cell.y && actual.z == cell.z;
}

ccl_device_inline bool gaussian_surface_same_sheet(KernelGlobals kg,
                                                   const int prim,
                                                   const int other,
                                                   const float3 mean,
                                                   const float3 d,
                                                   const float3 a,
                                                   const float3 b,
                                                   const float support,
                                                   ccl_private float *height)
{
  if (dot(a, b) < 0.95f) {
    return false;
  }
  /* On one triangle at one shutter time the true offset along Ng is exactly
   * zero. World-space rounding of two independently traced hits can exceed the
   * thickness of a thin Gaussian, especially far from the origin. */
  *height = 0.0f;
  if (prim == other) {
    return true;
  }
  const float rounding = 2.0f * FLT_EPSILON * dot(fabs(mean), fabs(a));
  const float normal_delta = len(a - b);
  /* Test both tangent planes. Bound curvature, position and normal packing errors. */
  const float slope = min(0.18f, normal_delta + 3e-4f);
  const float tolerance = slope * len(d) + 4e-5f * support + min(rounding, 0.01f * support);
  *height = dot(d, a);
  const bool within = fabsf(*height) <= tolerance && fabsf(dot(d, b)) <= tolerance;
  if (normal_delta < 1e-3f && (!within || rounding > 0.01f * support)) {
    /* Independent camera and light transforms at a motion sample can exceed
     * the position error bound even near the origin. Two nearly coplanar faces
     * sharing an edge define the same local plane. Never widen the tolerance
     * for disconnected thin sheets or a mere corner contact. */
    if (gaussian_surface_shared_edge(kernel_data_fetch(tri_vindex, prim),
                                     kernel_data_fetch(tri_vindex, other)))
    {
      *height = 0.0f;
      return true;
    }
  }
  return within;
}

ccl_device_inline bool gaussian_surface_same_path(const KernelPhotonCausticsCache cache,
                                                  const ccl_global KernelGaussianSurface *a,
                                                  const ccl_global KernelGaussianSurface *b)
{
  if (a->path != b->path || !cache.events) {
    return false;
  }
  if ((a->path & PHOTON_CAUSTICS_SPECTRAL) && cache.wavelength_groups > 1 &&
      photon_wavelength_group(a->emission, cache.iteration, cache.wavelength_groups) !=
          photon_wavelength_group(b->emission, cache.iteration, cache.wavelength_groups))
  {
    return false;
  }
  const uint count = photon_event_count(a->path);
  const uint row_a = photon_event_row(cache, uint(a - cache.gaussians));
  const uint row_b = photon_event_row(cache, uint(b - cache.gaussians));
  return count <= cache.event_stride &&
         photon_path_events_equal(cache.events + size_t(row_a) * cache.event_stride,
                                  cache.events + size_t(row_b) * cache.event_stride,
                                  count,
                                  SHADER_MASK);
}

/* A single worker owns the fit of one primitive. Neighbors only contribute shape
 * observations. No flux, BSDF or path histories are pooled. A finer pilot handles
 * high-density folds without forcing a narrow isotropic kernel everywhere else. */
ccl_device void gaussian_surface_build(KernelGlobals kg,
                                       const KernelPhotonCausticsCache cache,
                                       const uint stored_index,
                                       const bool extend)
{
  if (!cache.gaussians || stored_index >= cache.count[0] || stored_index >= cache.capacity) {
    return;
  }
  const uint slot = cache.stored_indices ? cache.stored_indices[stored_index] : stored_index;
  ccl_global KernelGaussianSurface *g = &cache.gaussians[slot];
  if (!g->receivers || g->generation != cache.gaussian_generation ||
      g->stage != (extend ? GAUSSIAN_SURFACE_PILOT : GAUSSIAN_SURFACE_EVIDENCE))
  {
    return;
  }
  const float width = gaussian_surface_cell_size(kg);
  const float support = gaussian_surface_support(
      kg, kernel_data_fetch(lights, g->light).photon_radius_scale);
  const float3 mean = g->mean;
  const float3 normal = gaussian_surface_unpack(g->normal);
  const float3 wi = gaussian_surface_unpack(g->direction);
  float3 u, v;
  make_orthonormals(normal, &u, &v);
  const float3 pilot = make_float3(support * 0.25f);
  const int3 first = photon_caustics_cell(mean - pilot, width);
  const int3 last = photon_caustics_cell(mean + pilot, width);
  const int3 lower = extend ? photon_caustics_cell(mean - make_float3(support), width) : first;
  const int3 upper = extend ? photon_caustics_cell(mean + make_float3(support), width) : last;
  GaussianSurfaceMoments wide = {}, fine = {};
  const float target = float(kernel_data.integrator.gaussian_surface_neighbors);
  bool need_wide = true;
  if (extend) {
    wide.centroid = make_float2(g->pilot.x, g->pilot.y);
    wide.scatter = make_float3(g->pilot.uu, g->pilot.uv, g->pilot.vv);
    wide.height2 = g->pilot.height2;
    wide.weight = g->pilot.weight;
    wide.weight2 = g->pilot.weight2;
  }
  for (int z = lower.z; z <= upper.z; ++z) {
    for (int y = lower.y; y <= upper.y; ++y) {
      for (int x = lower.x; x <= upper.x; ++x) {
        /* The first pass also kept wide-pilot statistics of the visited cells.
         * Continue the online update with the disjoint remainder only. */
        if (extend && x >= first.x && x <= last.x && y >= first.y && y <= last.y && z >= first.z &&
            z <= last.z)
        {
          continue;
        }
        const int3 cell = make_int3(x, y, z);
        uint entry = cache.hash[photon_caustics_hash(cache, cell)];
        while (entry && entry <= cache.capacity) {
          const uint other = entry - 1u;
          entry = cache.photons[other].next;
          const ccl_global KernelGaussianSurface *b = &cache.gaussians[other];
          if (other == slot || !(g->receivers & b->receivers) || g->generation != b->generation ||
              g->light != b->light || g->object != b->object || g->shader != b->shader)
          {
            continue;
          }
          const float3 delta = float3(b->mean) - mean;
          const float r2 = len_squared(delta) / sqr(support);
          /* Nonnegative weights make the pilot decision monotone. Once the
           * fine fit is sufficient, only its own support still matters. */
          const bool near_sample = !extend && r2 < 1.0f / 16.0f;
          if ((!need_wide && !near_sample) || !(r2 < 1.0f) ||
              !gaussian_surface_same_cell(b->mean, cell, width))
          {
            continue;
          }
          float height = 0.0f;
          if ((g->prim != b->prim || g->normal != b->normal) &&
              !gaussian_surface_same_sheet(kg,
                                           g->prim,
                                           b->prim,
                                           mean,
                                           delta,
                                           normal,
                                           gaussian_surface_unpack(b->normal),
                                           support,
                                           &height))
          {
            continue;
          }
          const float cosine = dot(wi, gaussian_surface_unpack(b->direction));
          if (cosine < 0.8f || !gaussian_surface_same_path(cache, g, b)) {
            continue;
          }
          const float2 p = make_float2(dot(delta, u), dot(delta, v)) / support;
          const float h = height / support;
          if (need_wide) {
            gaussian_surface_update(&wide, p, h, sqr((1.0f - r2) * cosine));
          }
          if (near_sample) {
            gaussian_surface_update(&fine, p, h, sqr((1.0f - 16.0f * r2) * cosine));
            need_wide = fine.weight * 3.0f < target;
          }
        }
      }
    }
  }
  if (!extend && need_wide) {
    g->pilot = {wide.centroid.x,
                wide.centroid.y,
                wide.weight,
                wide.weight2,
                wide.scatter.x,
                wide.scatter.y,
                wide.scatter.z,
                wide.height2};
    g->stage = GAUSSIAN_SURFACE_PILOT;
    return;
  }
  const GaussianSurfaceFit fit = gaussian_surface_fit(
      extend ? &wide : &fine, support, extend ? 1.0f : 0.25f, target);
  g->fit = {fit.precision.x,
            fit.precision.y,
            fit.precision.z,
            fit.precision.w,
            fit.normalization,
            fit.confidence,
            fit.effective_count,
            fit.condition};
  g->stage = GAUSSIAN_SURFACE_READY;
}

#endif /* __PHOTON_CAUSTICS__ */

CCL_NAMESPACE_END
