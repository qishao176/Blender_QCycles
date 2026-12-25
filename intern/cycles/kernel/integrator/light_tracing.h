/* SPDX-License-Identifier: Apache-2.0 */
#pragma once

#ifdef __KERNEL_GPU__
#  include "kernel/util/caustics.h"
#endif

CCL_NAMESPACE_BEGIN

/* Additional KernelIntegrator::light_flags for the projection estimator. */
constexpr int LIGHT_TRACING_ACTIVE = 1 << 2;
constexpr int LIGHT_TRACING_MIRROR = 1 << 3;
constexpr int LIGHT_TRACING_FG = 1 << 4;

#ifdef __KERNEL_GPU__
/* Use the high nibble of the existing camera path classification byte.
 * The low nibble belongs exclusively to PathRayMNEE. */
constexpr uint8_t LT_MIRROR = 1 << 4;
constexpr uint8_t LT_RECEIVER = 1 << 5;
constexpr uint8_t LT_CASTER = 1 << 6;
constexpr uint8_t LT_EXTENDED = 1 << 7;  /* Camera prefix only covered for delta lamps. */

ccl_device_inline bool light_tracing_zero_roughness(const ccl_private ShaderData *sd)
{
  return (sd->object_flag & SD_OBJECT_CAUSTICS_CASTER) &&
         ((sd->object_flag & SD_OBJECT_PHOTON_ZERO_ROUGHNESS) ||
          (sd->shader_flag & SD_PHOTON_ZERO_ROUGHNESS));
}

/* Match the photon caster's microfacet-only restriction for PT replacement.
 * A mixed diffuse lobe must keep its native direct lighting. */
ccl_device_inline bool light_tracing_forced_caster(const ccl_private ShaderData *sd,
                                                   const bool transmission)
{
  if (!light_tracing_zero_roughness(sd) || (sd->shader_flag & SD_HAS_RAYTRACE)) {
    return false;
  }
  if (transmission && (sd->runtime_flag & SR_CAUSTIC_PARTIAL_TRANSMISSION)) {
    return true;
  }
  for (int i = 0; i < sd->num_closure; ++i) {
    if (sd->closure[i].sample_weight && !CLOSURE_IS_BSDF_MICROFACET(sd->closure[i].type)) {
      return false;
    }
  }
  return true;
}

ccl_device_inline bool light_tracing_event_allowed(KernelGlobals kg,
                                                   const ccl_private ShaderData *sd,
                                                   const int label)
{
  return !(sd->object_flag & SD_OBJECT_CAUSTICS_CASTER) ||
         (material_caustics_allowed(kg, sd->shader, label) &&
          (((label & LABEL_REFLECT) && kernel_data.integrator.caustics_reflective) ||
           ((label & LABEL_TRANSMIT) && kernel_data.integrator.caustics_refractive)));
}

ccl_device_inline bool light_tracing_lamp(KernelGlobals kg,
                                         const int light,
                                         const float3 direction,
                                         const uint8_t prefix)
{
  const auto &lamp = kernel_data_fetch(lights, light);
  if (!lamp.use_caustics || !lamp.visible_photon || !(lamp.photon_strength > 0.0f)) {
    return false;
  }
  if (prefix & LT_EXTENDED) {
    return (lamp.type == LIGHT_POINT || lamp.type == LIGHT_SPOT) && lamp.spot.radius == 0.0f;
  }
  if (lamp.type == LIGHT_BACKGROUND) {
    const float4 cone = kernel_data.background.photon_sun;
    return cone.w > 0.0f && precise_angle(make_float3(cone), direction) <= cone.w;
  }
  return lamp.type == LIGHT_POINT || lamp.type == LIGHT_SPOT || lamp.type == LIGHT_AREA ||
         lamp.type == LIGHT_SUN;
}

ccl_device_inline bool light_tracing_surface(const ccl_private ShaderData *sd)
{
  if (!(sd->type & PRIMITIVE_TRIANGLE) || (sd->shader_flag & (SD_HAS_EMISSION | SD_HAS_VOLUME)) ||
      (sd->runtime_flag & (SR_BSSRDF | SR_RAY_PORTAL | SR_HOLDOUT))) {
    return false;
  }
  for (int i = 0; i < sd->num_closure; ++i) {
    if (!CLOSURE_IS_BSDF(sd->closure[i].type) || sd->closure[i].type == CLOSURE_BSDF_TRANSPARENT_ID) {
      return false;
    }
  }
  return true;
}

/* Applied on both sides of the transport partition. lt_eval_surface and
 * light_tracing_surface already exclude unsupported closures. The receiver
 * checkbox belongs to MNEE only. */
ccl_device_inline bool light_tracing_receiver(const ccl_private ShaderData *sd)
{
  return (sd->runtime_flag & SR_BSDF_HAS_EVAL) &&
         !(sd->runtime_flag & SR_BSDF_HAS_TRANSMISSION) && !(sd->shader_flag & SD_HAS_RAYTRACE);
}

ccl_device_inline void light_tracing_bounce(KernelGlobals kg,
                                            IntegratorState state,
                                            const ccl_private ShaderData *sd,
                                            const int label)
{
  const int flags = kernel_data.integrator.light_flags;
  if (!(flags & LIGHT_TRACING_ACTIVE)) {
    return;
  }
  const uint depth = INTEGRATOR_STATE(state, path, bounce);
  const uint8_t old = depth ? INTEGRATOR_STATE(state, path, mnee) : 0;
  const bool singular = (label & LABEL_SINGULAR) != 0;
  const bool reflected = label & LABEL_REFLECT;
  uint8_t next = 0;
  if (light_tracing_surface(sd) && !(label & (LABEL_TRANSPARENT | LABEL_RAY_PORTAL))) {
    if (!depth && singular && reflected && (flags & LIGHT_TRACING_MIRROR) &&
        !(sd->runtime_flag & SR_BSDF_HAS_DISPERSION)) {
      next = LT_MIRROR;
    }
    else if ((flags & LIGHT_TRACING_FG) && singular &&
             (!depth || ((old & (LT_MIRROR | LT_EXTENDED)) && !(old & LT_RECEIVER) &&
                         !light_tracing_receiver(sd)))) {
      next = LT_EXTENDED;
    }
    else if ((!depth || ((old & (LT_MIRROR | LT_EXTENDED)) && !(old & LT_RECEIVER))) &&
             !singular && reflected && light_tracing_receiver(sd)) {
      const bool extended = (old & LT_EXTENDED) ||
                            (depth && (sd->runtime_flag & SR_BSDF_HAS_DISPERSION));
      if (!extended || (flags & LIGHT_TRACING_FG)) {
        next = LT_RECEIVER | (extended ? LT_EXTENDED : 0);
      }
    }
    else if ((old & LT_RECEIVER) &&
             (singular || ((label & LABEL_GLOSSY) &&
                           light_tracing_forced_caster(sd, label & LABEL_TRANSMIT))) &&
             light_tracing_event_allowed(kg, sd, label)) {
      /* Only the suffix after a receiver is replaced. Never modify the camera BSDF. */
      next = LT_RECEIVER | (old & LT_EXTENDED) |
             ((sd->object_flag & SD_OBJECT_CAUSTICS_CASTER) ? LT_CASTER : 0);
    }
  }
  INTEGRATOR_STATE_WRITE(state, path, mnee) = next;
}

ccl_device_inline bool light_tracing_owns_hit(KernelGlobals kg,
                                               ConstIntegratorState state,
                                               const int light)
{
  if (!(kernel_data.integrator.light_flags & LIGHT_TRACING_ACTIVE) ||
      INTEGRATOR_STATE(state, path, bounce) < 2 ||
      !(INTEGRATOR_STATE(state, path, mnee) & LT_CASTER) ||
      INTEGRATOR_STATE(state, path, volume_bounce) ||
      INTEGRATOR_STATE(state, path, transparent_bounce)) {
    return false;
  }
  return light_tracing_lamp(kg, light, INTEGRATOR_STATE(state, ray, D),
                            INTEGRATOR_STATE(state, path, mnee));
}

/* A caster forced to a delta still has a continuous closure in PT. Relinquish
 * its NEE only for the same emitter and suffix as the BSDF-hit partition. */
ccl_device_inline bool light_tracing_owns_nee(KernelGlobals kg,
                                               ConstIntegratorState state,
                                               const ccl_private ShaderData *sd,
                                               const int light,
                                               const bool transmission,
                                               const float3 direction)
{
  return (kernel_data.integrator.light_flags & LIGHT_TRACING_ACTIVE) &&
         (INTEGRATOR_STATE(state, path, mnee) & LT_RECEIVER) &&
         !INTEGRATOR_STATE(state, path, volume_bounce) &&
         !INTEGRATOR_STATE(state, path, transparent_bounce) &&
         light_tracing_forced_caster(sd, transmission) && light_tracing_surface(sd) &&
         light_tracing_event_allowed(kg, sd, transmission ? LABEL_TRANSMIT : LABEL_REFLECT) &&
         light_tracing_lamp(kg, light, direction, INTEGRATOR_STATE(state, path, mnee));
}
#endif

CCL_NAMESPACE_END
