/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "kernel/globals.h"
#include "kernel/types.h"

#include "kernel/bvh/bvh.h"

#include "kernel/integrator/shadow_color.h"
#include "kernel/integrator/state.h"
#include "kernel/integrator/state_flow.h"
#include "kernel/integrator/state_util.h"
#include "kernel/film/lpe.h"

CCL_NAMESPACE_BEGIN

/* Visibility for the shadow ray. */
ccl_device_forceinline uint integrate_intersect_shadow_visibility(ConstIntegratorShadowState state)
{
  uint visibility = PATH_RAY_VISIBILITY_SHADOW;

#ifdef __SHADOW_CATCHER__
  const uint32_t path_flag = INTEGRATOR_STATE(state, shadow_path, flag);
  visibility = SHADOW_CATCHER_PATH_VISIBILITY(path_flag, visibility);
#endif

  return visibility;
}

ccl_device bool integrate_intersect_shadow_opaque(KernelGlobals kg,
                                                  IntegratorShadowState state,
                                                  const ccl_private Ray *ray,
                                                  const uint visibility)
{
  /* Mask which will pick only opaque visibility bits from the `visibility`.
   * Calculate the mask at compile time: the visibility will either be a high bits for the shadow
   * catcher objects, or lower bits for the regular objects (there is no need to check the path
   * state here again). */
  constexpr const uint opaque_mask = SHADOW_CATCHER_VISIBILITY_SHIFT(
                                         PATH_RAY_VISIBILITY_SHADOW_OPAQUE) |
                                     PATH_RAY_VISIBILITY_SHADOW_OPAQUE;

  const bool opaque_hit = scene_intersect_shadow(kg, ray, visibility & opaque_mask);

  /* Only record the number of hits if nothing was hit, so that the shadow shading kernel does not
   * consider any intersections. There is no need to write anything to the state if the hit is
   * opaque because in this case the path is terminated. */
  if (!opaque_hit) {
    INTEGRATOR_STATE_WRITE(state, shadow_path, packed_num_hits) = 0;
  }

  return opaque_hit;
}

ccl_device_forceinline int integrate_shadow_max_transparent_hits(KernelGlobals kg,
                                                                 ConstIntegratorShadowState state)
{
  const int transparent_max_bounce = kernel_data.integrator.transparent_max_bounce;
  const int transparent_bounce = INTEGRATOR_STATE(state, shadow_path, transparent_bounce);

  return max(transparent_max_bounce - transparent_bounce, 0);
}

#ifdef __TRANSPARENT_SHADOWS__
#  ifndef __KERNEL_GPU__
ccl_device int shadow_intersections_compare(const void *a, const void *b)
{
  const Intersection *isect_a = (const Intersection *)a;
  const Intersection *isect_b = (const Intersection *)b;

  if (isect_a->t < isect_b->t) {
    return -1;
  }
  if (isect_a->t > isect_b->t) {
    return 1;
  }
  return 0;
}
#  endif

ccl_device_inline void sort_shadow_intersections(IntegratorShadowState state, uint num_hits)
{
  kernel_assert(num_hits > 0);

#  ifdef __KERNEL_GPU__
  /* Use bubble sort which has more friendly memory pattern on GPU. */
  bool swapped;
  do {
    swapped = false;
    for (int j = 0; j < num_hits - 1; ++j) {
      if (INTEGRATOR_STATE_ARRAY(state, shadow_isect, j, t) >
          INTEGRATOR_STATE_ARRAY(state, shadow_isect, j + 1, t))
      {
        struct Intersection tmp_j ccl_optional_struct_init;
        struct Intersection tmp_j_1 ccl_optional_struct_init;
        integrator_state_read_shadow_isect(state, &tmp_j, j);
        integrator_state_read_shadow_isect(state, &tmp_j_1, j + 1);
        integrator_state_write_shadow_isect(state, &tmp_j_1, j);
        integrator_state_write_shadow_isect(state, &tmp_j, j + 1);
        swapped = true;
      }
    }
    --num_hits;
  } while (swapped);
#  else
  Intersection *isect_array = (Intersection *)state->shadow_isect;
  qsort(isect_array, num_hits, sizeof(Intersection), shadow_intersections_compare);
#  endif
}

ccl_device bool integrate_intersect_shadow_transparent(KernelGlobals kg,
                                                       IntegratorShadowState state,
                                                       const ccl_private Ray *ray,
                                                       const uint visibility,
                                                       const bool keep_opaque_reference)
{
  /* Limit the number hits to the max transparent bounces allowed and the size that we
   * have available in the integrator state. */
  const uint max_transparent_hits = integrate_shadow_max_transparent_hits(kg, state);
  uint num_hits = 0;
  float3 throughput = one_float3();
  scene_intersect_shadow_all(
      kg, state, ray, visibility, max_transparent_hits, &num_hits, &throughput);

  const bool opaque_hit = is_zero(throughput);

  /* Computed throughput from baked shadow transparency, where we can bypass recording
   * intersections and shader evaluation.
   * The hypothesis here is that the majority of the shadow rays do not hit anything, and the
   * kernel is memory-bound. Try to avoid unnecessary access and writes to the global memory. */
  /* The LPE reference records the incident light before an opaque caster blocks it. */
  if (!isequal(throughput, one_float3()) && !(opaque_hit && keep_opaque_reference)) {
    INTEGRATOR_STATE_WRITE(state, shadow_path, throughput) *= throughput;
  }

  if (!opaque_hit) {
    const uint num_recorded_hits = min(num_hits, (uint)INTEGRATOR_SHADOW_ISECT_SIZE);

    if (num_recorded_hits > 0) {
      sort_shadow_intersections(state, num_recorded_hits);
    }

    INTEGRATOR_STATE_WRITE(state, shadow_path, packed_num_hits) = num_hits;
  }
  else {
    INTEGRATOR_STATE_WRITE(state, shadow_path, packed_num_hits) = 0;
  }

  return opaque_hit;
}
#endif

ccl_device uint64_t lpe_cast_shadow(KernelGlobals kg,
                                IntegratorShadowState state,
                                const ccl_private Ray *ray,
                                const uint visibility)
{
  if (!kernel_data.film.lpe_shadow_count || INTEGRATOR_STATE(state, shadow_path, bounce) != 0 ||
      (INTEGRATOR_STATE(state, shadow_path, flag) & PATH_RAY_SHADOW_FOR_AO))
    return 0;
  const float reference_weight = INTEGRATOR_STATE(state, shadow_path, lpe_reference_weight);
  if (reference_weight == 0.0f) return 0;
  /* Casters must be skipped in distance order. Opaque-shadow traversal may return
   * any blocker, which would let a farther selected hit hide a nearer independent
   * blocker when tmin advances. Shadow-visible objects carry both visibility bits. */
  constexpr uint closest_shadow_mask = PATH_RAY_VISIBILITY_SHADOW_TRANSPARENT |
                                       SHADOW_CATCHER_VISIBILITY_SHIFT(PATH_RAY_VISIBILITY_SHADOW_TRANSPARENT);
  const uint probe_visibility = visibility & closest_shadow_mask;
  uint64_t accepted = 0;
  for (int i = 0; i < kernel_data.film.lpe_state_count; i++) {
    const ccl_global KernelLPEState *rule = &kernel_data_fetch(
        lpe_states, kernel_data.film.lpe_state_offset + i);
    if (!lpe_shadow_rule_matches(kg, state, rule)) {
      continue;
    }
    Ray probe = *ray;
    /* A light with Cast Shadow disabled has an empty ray interval and is unoccluded. */
    bool reference_visible = true;
    /* Ignore only the selected caster for this visibility query. All other
     * geometry and the real shadow path keep their original visibility. */
    while (probe.tmin < probe.tmax) {
      Intersection isect;
      if (!scene_intersect(kg, &probe, probe_visibility, &isect)) {
        break;
      }
      const int caster = rule->selector == 2 ?
          (intersection_get_shader(kg, &isect) & SHADER_MASK) : isect.object;
      /* Some closest-hit backends only skip the originating primitive. Match the shadow
       * traversal's exclusion of the sampled emissive triangle at the far endpoint too. */
      if (!intersection_skip_self_shadow(probe.self, isect.object, isect.prim) &&
          !lpe_selection_contains(kg, rule->selection_offset, rule->selection_count, caster))
      {
        reference_visible = false;
        break;
      }
      probe.tmin = intersection_t_offset(isect.t);
    }
    if (reference_visible) accepted |= uint64_t(1) << i;
  }
  return accepted;
}

ccl_device void integrator_intersect_shadow(KernelGlobals kg, IntegratorShadowState state)
{
  PROFILING_INIT(kg, PROFILING_INTERSECT_SHADOW);

  /* Read ray from integrator state into local memory. */
  Ray ray ccl_optional_struct_init;
  integrator_state_read_shadow_ray(state, &ray);
  integrator_state_read_shadow_ray_self(state, &ray);
  /* Compute visibility. */
  const uint visibility = integrate_intersect_shadow_visibility(state);
  const uint64_t reference = kernel_data.film.lpe_shadow_count ?
      lpe_cast_shadow(kg, state, &ray, visibility) : 0;
  if (kernel_data.film.lpe_shadow_count)
    INTEGRATOR_STATE_WRITE(state, shadow_path, lpe_reference_mask) = reference;
  const uint32_t path_flag = INTEGRATOR_STATE(state, shadow_path, flag);

#ifdef __TRANSPARENT_SHADOWS__
  /* TODO: compile different kernels depending on this? Especially for OptiX
   * conditional trace calls are bad. */
  const bool opaque_hit = (kernel_data.integrator.transparent_shadows) ?
                              integrate_intersect_shadow_transparent(kg, state, &ray, visibility,
                                                                     reference != 0) :
                              integrate_intersect_shadow_opaque(kg, state, &ray, visibility);
#else
  const bool opaque_hit = integrate_intersect_shadow_opaque(kg, state, &ray, visibility);
#endif

  if (opaque_hit) {
    if (reference) {
      INTEGRATOR_STATE_WRITE(state, shadow_path, lpe_reference_weight) *= -1.0f;
      integrator_shadow_path_next(state, DEVICE_KERNEL_INTEGRATOR_INTERSECT_SHADOW,
                                   DEVICE_KERNEL_INTEGRATOR_SHADE_SHADOW);
      return;
    }
    const Spectrum shadow_color = integrator_shadow_color(
        kg,
        state,
        path_flag,
        kernel_data.integrator.light_flags & KERNEL_INTEGRATOR_SHADOW_COLOR);
    /* If the light has a non-zero shadow color, redirect to shade_shadow even on opaque hits.
     * Set throughput to zero to signal full occlusion; shade_shadow applies tint. */
    if (!is_zero(shadow_color)) {
      INTEGRATOR_STATE_WRITE(state, shadow_path, throughput) = zero_spectrum();
      INTEGRATOR_STATE_WRITE(state, shadow_path, packed_num_hits) = 0;
      integrator_shadow_path_next(
          state, DEVICE_KERNEL_INTEGRATOR_INTERSECT_SHADOW, DEVICE_KERNEL_INTEGRATOR_SHADE_SHADOW);
      return;
    }
    /* Hit an opaque surface, shadow path ends here. */
    integrator_shadow_path_terminate(state, DEVICE_KERNEL_INTEGRATOR_INTERSECT_SHADOW);
    return;
  }

  /* Hit nothing or transparent surfaces, continue to shadow kernel
   * for shading and render buffer output.
   *
   * TODO: could also write to render buffer directly if no transparent shadows?
   * Could save a kernel execution for the common case. */
  integrator_shadow_path_next(
      state, DEVICE_KERNEL_INTEGRATOR_INTERSECT_SHADOW, DEVICE_KERNEL_INTEGRATOR_SHADE_SHADOW);
}

CCL_NAMESPACE_END
