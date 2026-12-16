/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "kernel/bvh/bvh.h"
#include "kernel/camera/camera.h"
#include "kernel/geom/shader_data.h"
#include "kernel/integrator/light_tracing.h"
#include "kernel/integrator/light_tracing_types.h"
#include "kernel/integrator/path_state.h"
#include "kernel/integrator/photon_caustics.h"
#include "kernel/integrator/photon_time.h"
#include "kernel/integrator/surface_shader.h"
#include "kernel/light/sample.h"
#include "kernel/sample/lcg.h"
#include "kernel/sample/photon_gaussian.h"
#include "kernel/sample/photon_spectrum.h"
#include "kernel/shader_photon_path.h"

CCL_NAMESPACE_BEGIN

/* A secondary ray on the shared edge of two triangles can hit the neighbour at t=0.
 * Offset the traversal origin to the outgoing side, also for transmission. The stored
 * vertex stays at the true intersection for projection and visibility. */
ccl_device_inline float3 lt_scattered_origin(const ccl_private ShaderData *sd, const float3 D)
{
  return ray_offset(sd->P, dot(sd->Ng, D) < 0.0f ? -sd->Ng : sd->Ng);
}

/* Multiple hero wavelengths in each round. Eye and light use the same jitter within
 * a stratum, including when they touch the dispersive interface at different depths. */
ccl_device_inline float lt_wavelength(const LTBatch batch, const uint index)
{
  return photon_group_wavelength_random(photon_caustics_wavelength_random(batch.round, batch.seed),
                                        index % PHOTON_WAVELENGTH_GROUPS,
                                        PHOTON_WAVELENGTH_GROUPS);
}

ccl_device_inline float lt_shutter_time(KernelGlobals kg, const LTBatch &batch)
{
  return photon_caustics_time(kg, hash_uint2(batch.seed, batch.round));
}

ccl_device_inline bool lt_triangle(int type)
{
  return type == PRIMITIVE_TRIANGLE || type == PRIMITIVE_MOTION_TRIANGLE;
}

ccl_device_inline bool lt_point_source(const ccl_global KernelLight *light)
{
  return (light->type == LIGHT_POINT || light->type == LIGHT_SPOT) && light->spot.radius == 0.0f;
}

ccl_device_inline float lt_point_intensity(KernelGlobals kg,
                                           const ccl_global KernelLight *light,
                                           const float3 direction)
{
  return light->spot.eval_fac *
         (light->type == LIGHT_SPOT ?
              spot_light_attenuation(&light->spot, spot_light_to_local(kg, light, direction)) :
              1.0f);
}

/* Advance only after the actual light-side scattering event. At the next vertex the
 * shader adds the final segment from origin, just like the photon caustics integrator. */
ccl_device_inline void lt_photon_bounce(PhotonShaderPath &path, const float3 P, const int label)
{
  photon_shader_path_advance(&path, distance(path.origin, P));
  path.origin = P;
  path.depth++;
  path.last_label = label;
  if (label & LABEL_REFLECT) {
    path.reflection_depth++;
    if (label & LABEL_DIFFUSE) {
      path.diffuse_depth++;
    }
    else {
      path.glossy_depth++;
    }
  }
  else if (label & LABEL_TRANSMIT) {
    path.transmission_depth++;
  }
}

ccl_device_inline bool lt_eval_surface(KernelGlobals kg,
                                       IntegratorState state,
                                       ccl_private ShaderData *sd,
                                       const Ray *ray,
                                       const Intersection *hit,
                                       const float wavelength,
                                       const PhotonShaderPath *photon = nullptr)
{
  if (!lt_triangle(hit->type)) {
    return false;
  }
  shader_setup_from_ray(kg, sd, ray, hit);
  sd->photon_path = photon;
  if (sd->shader_flag & (SD_HAS_EMISSION | SD_HAS_VOLUME)) {
    return false;
  }
#ifdef __SPECTRAL__
  sd->rand_wavelength = wavelength;
#endif
  bool geometry_normal = false;
  /* Only the light-side caster gets the existing photon SVM variant. The
   * receiver is re-evaluated with the original camera material at projection. */
  if (photon && (sd->object_flag & SD_OBJECT_CAUSTICS_CASTER)) {
    geometry_normal = photon_caustics_use_geometry_normal(sd);
    if (light_tracing_zero_roughness(sd)) {
      sd->runtime_flag |= SR_PHOTON_ZERO_ROUGHNESS;
    }
  }
  surface_shader_eval<KERNEL_FEATURE_NODE_MASK_SURFACE & ~KERNEL_FEATURE_NODE_AOV>(
      kg,
      state,
      sd,
      nullptr,
      photon ? PATH_RAY_VISIBILITY_NONE : INTEGRATOR_STATE(state, path, visibility),
      photon ? 0 : INTEGRATOR_STATE(state, path, flag),
      false,
      geometry_normal);
  if (sd->runtime_flag & (SR_CACHE_MISS | SR_BSSRDF | SR_RAY_PORTAL | SR_HOLDOUT)) {
    return false;
  }
  for (int i = 0; i < sd->num_closure; ++i) {
    if (!CLOSURE_IS_BSDF(sd->closure[i].type) ||
        sd->closure[i].type == CLOSURE_BSDF_TRANSPARENT_ID)
    {
      return false;
    }
  }
  return true;
}

ccl_device_inline int lt_native_bounce(KernelGlobals kg,
                                       ccl_private ShaderData *sd,
                                       float3 random,
                                       const bool importance,
                                       float3 *wo,
                                       Spectrum *beta,
                                       float4 *sampled_surface = nullptr)
{
  if (!sd->num_closure) {
    return LABEL_NONE;
  }
  const ShaderClosure *sc = surface_shader_bsdf_bssrdf_pick(sd, &random);
  float pdf, eta, roughness;
  float2 sampled_roughness;
  BsdfEval eval;
  const int label = surface_shader_bsdf_sample_closure(
      kg, sd, sc, random, &eval, wo, &pdf, &sampled_roughness, &eta, roughness);
  if (!(pdf > 0.0f)) {
    return LABEL_NONE;
  }
  if (sampled_surface) {
    *sampled_surface = make_float4(sc->N, eta);
  }
  *beta *= bsdf_eval_sum(&eval) / pdf;
  if (importance) {
    const float denom = dot(sd->Ng, sd->wi) * dot(sc->N, *wo);
    if (denom == 0.0f) {
      return LABEL_NONE;
    }
    *beta *= fabsf(dot(sc->N, sd->wi) * dot(sd->Ng, *wo) / denom);
  }
  else if (label & LABEL_TRANSMIT) {
    *beta /= sqr(eta);
  }
  return label;
}

/* The phase evaluation and the later visibility connection must use the
 * same lens point. Keep the light walk RNG independent of aperture size. */
ccl_device_inline float2 lt_lens_sample(const LTBatch &batch, const uint index)
{
  uint rng = hash_uint3(batch.seed ^ 0xa199de39u, batch.round, index);
  return make_float2(lcg_step_float3(&rng));
}

ccl_device_inline float3 lt_lens_position(KernelGlobals kg, const LTBatch &batch, const uint index)
{
  const auto &cam = kernel_data.cam;
  return cam.aperturesize > 0.0f ?
             make_float3(camera_sample_aperture(&cam, lt_lens_sample(batch, index)) *
                         cam.aperturesize) :
             zero_float3();
}

/* Only the edge adjacent to the emitter is shadow linked. A marked caster
 * is the endpoint of that edge, even in an include-only blocker collection.
 * A closest hit loop keeps the exact first triangle for finite proposals. */
ccl_device bool lt_emission_intersect(
    KernelGlobals kg, Ray ray, const int light, Intersection &hit, uint &status)
{
  const PathRayVisibility visibility = PATH_RAY_VISIBILITY_ALL &
                                       ~(PATH_RAY_VISIBILITY_SHADOW | PATH_RAY_VISIBILITY_CAMERA);
  if (!(kernel_data.kernel_features & KERNEL_FEATURE_SHADOW_LINKING)) {
    return scene_intersect(kg, &ray, visibility, &hit);
  }
  ray.self.light_object = kernel_data_fetch(lights, light).object_id;
  for (int i = 0; i < 1024; ++i) {
    if (!scene_intersect(kg, &ray, visibility, &hit)) {
      return false;
    }
    if (((kernel_data_fetch(object_flag, hit.object) & SD_OBJECT_CAUSTICS_CASTER) &&
         photon_caustics_light_linked(kg, hit.object, light)) ||
        !intersection_skip_shadow_link(kg, ray.self, hit.object))
    {
      return true;
    }
    ray.tmin = intersection_t_offset(hit.t);
  }
  status = LT_PATH_UNSUPPORTED;
  return false;
}

/* Trace to the next surface through homogeneous volume boundaries. The stack
 * is initialized at the true ray origin so a camera or light can start inside
 * the fog. A bounded shadow segment ends at tmax. */
struct LTScatter {
  LTScatterEvent *site = nullptr;
  KernelPhotonCaustic *photon = nullptr;
  int light;
  uint rng = 0, candidates = 0, depth = 0;
  bool spectral = false;
  float3 eye;
};

ccl_device bool lt_next_surface(KernelGlobals kg,
                                IntegratorState state,
                                Ray ray,
                                const PathRayVisibility visibility,
                                Intersection &hit,
                                Spectrum &power,
                                uint &status,
                                LTScatter *scatter = nullptr,
                                const bool to_receiver = false)
{
  integrator_state_write_ray(state, &ray);
  if (!integrator_volume_stack_init(kg, state, visibility)) {
    status = LT_PATH_CACHE_MISS;
    return false;
  }
  float start = ray.tmin;
  for (int boundary = 0; boundary <= VOLUME_BOUNDS_MAX; ++boundary) {
    const bool found = scene_intersect(kg, &ray, visibility, &hit);
    const float end = found ? hit.t : ray.tmax;
    const float length = end - start;
    if (length > 0 && !integrator_state_volume_stack_is_empty(kg, state)) {
      if (!volume_is_homogeneous<false>(kg, state)) {
        status = LT_PATH_UNSUPPORTED;
        return false;
      }
      ShaderData sd;
      const VolumeStack medium = integrator_state_read_volume_stack(state, 0);
      shader_setup_from_volume(&sd, &ray, medium.object);
      sd.P = ray.P + ray.D * start;
      VolumeShaderCoefficients coeff = {};
      volume_shader_sample(kg, state, &sd, &coeff);
      if (sd.runtime_flag & SR_CACHE_MISS) {
        status = LT_PATH_CACHE_MISS;
        return false;
      }
      if (scatter && scatter->site && scatter->depth && !is_zero(coeff.sigma_s)) {
        /* One uniform site per finite segment, reservoir over segments.
         * The camera link is evaluated after emission, with an independent
         * volume stack. Infinite world uses an exponential distance PDF. */
        const uint n = ++scatter->candidates;
        if (lcg_step_float(&scatter->rng) * n < 1.0f) {
          const float u = fminf(lcg_step_float(&scatter->rng), 0.99999994f);
          const float rate = max(1e-10f, average(coeff.sigma_t));
          const float t = end == FLT_MAX ? -logf(1.0f - u) / rate : u * length;
          const float inv_q = end == FLT_MAX ? 1.0f / (rate * (1.0f - u)) : length;
          LTScatterEvent &v = *scatter->site;
          const float3 position = sd.P + ray.D * t;
          v.object = medium.object;
          v.shader = medium.shader & SHADER_MASK;
          v.depth = scatter->depth;
          v.spectral = scatter->spectral;
          const float3 wo = safe_normalize(scatter->eye - position);
          Spectrum phase = zero_spectrum();
          for (int i = 0; i < sd.num_closure; ++i) {
            if (CLOSURE_IS_VOLUME_SCATTER(sd.closure[i].type)) {
              float pdf;
              phase += sd.closure[i].weight *
                       volume_phase_eval(
                           &sd, (const ShaderVolumeClosure *)&sd.closure[i], wo, &pdf);
            }
          }
          /* Evaluate the phase once toward the sampled lens. This cache is
           * consumed by projection only, never by the camera free-flight estimator. */
          photon_volume_cache_store(
              scatter->photon,
              photon_volume_key(kg, state),
              position,
              spectrum_to_rgb(power * volume_color_transmittance(coeff.sigma_t, t) * phase *
                              inv_q),
              -ray.D,
              scatter->light);
        }
        scatter->site->candidates = n;
      }
      power *= volume_color_transmittance(coeff.sigma_t, length);
    }
    if (!found) {
      return false;
    }
    ShaderDataTinyStorage storage;
    ShaderData *sd = AS_SHADER_DATA(&storage);
    shader_setup_from_ray(kg, sd, &ray, &hit);
    if (!(sd->shader_flag & SD_HAS_ONLY_VOLUME)) {
      return true;
    }
    volume_stack_enter_exit<false>(kg, state, sd);
    start = hit.t;
    ray.tmin = intersection_t_offset(hit.t);
    /* A connection from the lens excludes the receiver triangle at tmax.
     * Retain it across medium boundaries, or rounding can make it occlude
     * itself. The advanced tmin already excludes the crossed boundary. */
    if (!to_receiver) {
      ray.self.object = hit.object;
      ray.self.prim = hit.prim;
    }
  }
  status = LT_PATH_UNSUPPORTED;
  return false;
}

ccl_device void lt_trace_specular_prefix(KernelGlobals kg,
                                         IntegratorState state,
                                         const LTBatch batch,
                                         LTPath &path,
                                         LTVertex *vertices,
                                         uint *rng,
                                         Ray ray,
                                         Spectrum power,
                                         LTScatterEvent *fog = nullptr,
                                         int target_object = OBJECT_NONE,
                                         int target_prim = PRIM_NONE,
                                         KernelPhotonCaustic *volume_photon = nullptr)
{
  path_state_init_integrator(kg, state, batch.round, *rng, power);
  INTEGRATOR_STATE_WRITE(state, path, flag) = 0;
  INTEGRATOR_STATE_WRITE(state, path, render_pixel_index) = 0;
  ray.tmax = FLT_MAX;
  ray.self.object = ray.self.light_object = OBJECT_NONE;
  ray.self.prim = ray.self.light_prim = PRIM_NONE;
  PhotonShaderPath photon = {};
  photon.origin = ray.P;
  bool spectral = false;
  LTScatter scatter = {};
  if (fog && volume_photon && lt_point_source(&kernel_data_fetch(lights, path.light))) {
    scatter.site = fog;
    scatter.photon = volume_photon;
    scatter.light = path.light;
    scatter.rng = hash_uint2(*rng, 0xd50694a7u);
    Transform camera = kernel_data.cam.cameratoworld;
    if (kernel_data.cam.num_motion_steps) {
      transform_motion_array_interpolate(&camera,
                                         kernel_data_array(camera_motion),
                                         kernel_data.cam.num_motion_steps,
                                         ray.time,
                                         motion_use_linear_quaternion());
    }
    scatter.eye = transform_point(&camera, lt_lens_position(kg, batch, path.index));
  }
  for (uint k = 0; k < batch.max_depth && !is_zero(power); ++k) {
    Intersection hit = {};
    const PathRayVisibility visibility = PATH_RAY_VISIBILITY_ALL &
                                         ~(PATH_RAY_VISIBILITY_SHADOW | PATH_RAY_VISIBILITY_CAMERA);
    bool found;
    if (fog) {
      scatter.depth = k;
      scatter.spectral = spectral;
      uint status = 0;
      found = lt_next_surface(kg, state, ray, visibility, hit, power, status, &scatter);
      if (status) {
        path.status = status;
        return;
      }
    }
    else if (k == 0) {
      uint status = 0;
      found = lt_emission_intersect(kg, ray, path.light, hit, status);
      if (status) {
        path.status = status;
        return;
      }
    }
    else {
      found = scene_intersect(kg, &ray, visibility, &hit);
    }
    if (!found || (k == 0 && target_object != OBJECT_NONE &&
                   (hit.object != target_object || hit.prim != target_prim)))
    {
      path.status = LT_PATH_ESCAPE;
      return;
    }
    if (!k && !photon_caustics_light_linked(kg, hit.object, path.light)) {
      path.status = LT_PATH_ABSORBED;
      return;
    }
    ShaderData sd;
    if (!lt_eval_surface(kg, state, &sd, &ray, &hit, lt_wavelength(batch, path.index), &photon)) {
      if (lt_triangle(hit.type) && (sd.runtime_flag & SR_CACHE_MISS)) {
        path.status = LT_PATH_CACHE_MISS;
      }
      return;
    }
    spectral |= (sd.runtime_flag & SR_BSDF_HAS_DISPERSION) != 0;
    LTVertex &v = vertices[k];
    v = {};
    v.position = sd.P;
    v.normal = sd.Ng;
    v.incoming = sd.wi;

    v.flux = spectrum_to_rgb(power);
    v.object = sd.object;
    v.prim = sd.prim;
    v.shader = sd.shader & SHADER_MASK;
    v.u = hit.u;
    v.v = hit.v;
    float3 wo = zero_float3();
    const int label = lt_native_bounce(kg, &sd, lcg_step_float3(rng), true, &wo, &power);
    const bool receiver = k && light_tracing_receiver(&sd);
    v.label = (label & (LABEL_SINGULAR | LABEL_REFLECT | LABEL_TRANSMIT)) |
              (receiver ? LT_VERTEX_RECEIVER : 0) | (spectral ? LT_VERTEX_SPECTRAL : 0);
    if (hit.type == PRIMITIVE_MOTION_TRIANGLE) {
      v.label |= LT_VERTEX_MOTION_TRIANGLE;
    }

    if (v.label & LT_VERTEX_RECEIVER) {
      path.count = k + 1;
    }
    if (!(label & LABEL_SINGULAR) || !light_tracing_event_allowed(kg, &sd, label)) {
      path.status = LT_PATH_ABSORBED;
      return;
    }
    lt_photon_bounce(photon, sd.P, label);
    ray.D = wo;
    ray.P = lt_scattered_origin(&sd, wo);
    ray.self.object = sd.object;
    ray.self.prim = sd.prim;
    path_state_next(kg, state, label, sd.runtime_flag);
    INTEGRATOR_STATE_WRITE(state, path, throughput) = power;
  }
  path.status = LT_PATH_DEPTH_LIMIT;
}

ccl_device bool lt_emitted_power(KernelGlobals kg,
                                 IntegratorState state,
                                 const LTBatch batch,
                                 LTPath &path,
                                 const Ray &ray,
                                 Spectrum &power)
{
  const auto &lamp = kernel_data_fetch(lights, path.light);
  if (light_sample_shader_eval_nee_constant(kg, lamp.shader_id, path.light, true, power)) {
    return true;
  }
  path_state_init_integrator(kg, state, batch.round, batch.seed, one_spectrum());
  INTEGRATOR_STATE_WRITE(state, path, render_pixel_index) = 0;
  PhotonShaderPath photon = {};
  photon.origin = ray.P;
  photon.emission = true;
  Intersection first = {};
  uint status = 0;
  const bool hit = lt_emission_intersect(kg, ray, path.light, first, status);
  if (status) {
    path.status = status;
    return false;
  }
  if (light_sample_shader_eval_forward(kg,
                                       state,
                                       path.light,
                                       ray.P,
                                       -ray.D,
                                       0.0f,
                                       ray.time,
                                       power,
                                       &photon,
                                       hit ? first.t : FLT_MAX) == SHADER_EVAL_CACHE_MISS)
  {
    path.status = LT_PATH_CACHE_MISS;
    return false;
  }
  return true;
}

ccl_device void lt_emit_point(KernelGlobals kg,
                              IntegratorState state,
                              const LTBatch batch,
                              ccl_global LTPath &path,
                              ccl_global LTVertex *vertices,
                              const ccl_global KernelLight *light,
                              uint *rng,
                              LTScatterEvent *fog,
                              KernelPhotonCaustic *volume_photon)
{
  Ray ray = {};
  ray.tmax = FLT_MAX;
  ray.self.object = ray.self.light_object = OBJECT_NONE;
  ray.self.prim = ray.self.light_prim = PRIM_NONE;
  ray.time = lt_shutter_time(kg, batch);
  ray.P = light->co;
  const float2 uv = make_float2(lcg_step_float3(rng));
  float pdf = M_1_2PI_F * 0.5f;
  if (light->type == LIGHT_SPOT && light->spot.cos_half_larger_spread < 1.0f) {
    float cos_theta;
    ray.D = sample_uniform_cone(
        light->spot.dir, 1.0f - light->spot.cos_half_larger_spread, uv, &cos_theta, &pdf);
  }
  else {
    ray.D = sample_uniform_sphere(uv);
  }
  if (!light->use_rigid_motion && batch.guide_light == path.light && batch.guide_fraction > 0.0f) {
    const float3 center = batch.guide_target;
    if (lcg_step_float(rng) < batch.guide_fraction) {
      const float3 xi = lcg_step_float3(rng);
      const float4 random = make_float4(xi, lcg_step_float(rng));
      ray.D = safe_normalize(center + batch.guide_sigma * photon_gaussian_sample(random));
      if (light->type == LIGHT_SPOT && light->spot.cos_half_larger_spread < 1.0f &&
          dot(light->spot.dir, ray.D) < light->spot.cos_half_larger_spread)
      {
        pdf = 0.0f;
      }
    }
    pdf = (1.0f - batch.guide_fraction) * pdf +
          batch.guide_fraction * photon_gaussian_direction_pdf(center, batch.guide_sigma, ray.D);
  }
  const float intensity = lt_point_intensity(kg, light, ray.D);
  Transform world, center;
  if (light_motion_transform(kg, light, ray.time, &world, &center)) {
    ray.P = transform_point(&world, ray.P);
    ray.D = normalize(transform_direction(&world, ray.D));
  }
  path.source = ray.P;

  Spectrum power;
  if (!lt_emitted_power(kg, state, batch, path, ray, power)) {
    return;
  }
  power *= intensity / (pdf * path.light_pdf);
  power *= light->photon_strength;

  lt_trace_specular_prefix(kg,
                           state,
                           batch,
                           path,
                           vertices,
                           rng,
                           ray,
                           power,
                           fog,
                           OBJECT_NONE,
                           PRIM_NONE,
                           volume_photon);
}

ccl_device void lt_emit_extended(KernelGlobals kg,
                                 IntegratorState state,
                                 const LTBatch batch,
                                 LTPath &path,
                                 LTVertex *vertices,
                                 const KernelLight *lamp,
                                 uint *rng,
                                 LTScatterEvent *fog)
{
  Ray ray = {};
  ray.tmax = FLT_MAX;
  ray.time = lt_shutter_time(kg, batch);
  ray.self.object = ray.self.light_object = OBJECT_NONE;
  ray.self.prim = ray.self.light_prim = PRIM_NONE;
  int object = OBJECT_NONE, prim = PRIM_NONE;
  Spectrum power = one_spectrum() * (lamp->photon_strength / path.light_pdf);
  path.status = LT_PATH_ESCAPE;
  const float4 target = kernel_data.integrator.photon_caustics_target;
  const float3 center = make_float3(target);
  if (target.w <= 0) {
    return;
  }
  if (lamp->type == LIGHT_SUN || lamp->type == LIGHT_BACKGROUND) {
    const float2 u = make_float2(lcg_step_float3(rng));
    const float area = M_PI_F * sqr(target.w);
    if (lamp->type == LIGHT_SUN) {
      LightSample ls = {};
      if (!light_sample<false>(kg, path.light, ray.time, u, center, zero_float3(), 0, 0, &ls) ||
          !(ls.pdf > 0))
      {
        return;
      }
      ray.D = -ls.D;
      power *= area * ls.eval_fac / ls.pdf;
    }
    else {
      const float4 cone = kernel_data.background.photon_sun;
      if (cone.w <= 0) {
        return;
      }
      float cosine, pdf;
      ray.D = -sample_uniform_cone(make_float3(cone), one_minus_cos(cone.w), u, &cosine, &pdf);
      power *= area / pdf;
    }
    ray.P = center - ray.D * kernel_data.integrator.photon_caustics_sun_distance +
            target.w * disk_light_sample(ray.D, make_float2(lcg_step_float3(rng)));
    path_state_init_integrator(kg, state, batch.round, *rng, one_spectrum());
    INTEGRATOR_STATE_WRITE(state, path, render_pixel_index) = 0;
    Spectrum emission;
    if (lamp->type == LIGHT_BACKGROUND) {
      ShaderDataTinyStorage storage;
      ShaderData *sd = AS_SHADER_DATA(&storage);
      shader_setup_from_background(kg, sd, ray.P, -ray.D, 0.0f, ray.time);
      surface_shader_eval<KERNEL_FEATURE_NODE_MASK_SURFACE_BACKGROUND>(
          kg, state, sd, nullptr, PATH_RAY_VISIBILITY_NONE, PATH_RAY_EMISSION);
      if (sd->runtime_flag & SR_CACHE_MISS) {
        path.status = LT_PATH_CACHE_MISS;
        return;
      }
      emission = surface_shader_background(sd) *
                 rgb_to_spectrum(
                     make_float3(lamp->strength[0], lamp->strength[1], lamp->strength[2]));
    }
    else if (light_sample_shader_eval_forward(
                 kg, state, path.light, ray.P, -ray.D, FLT_MAX, ray.time, emission) ==
             SHADER_EVAL_CACHE_MISS)
    {
      path.status = LT_PATH_CACHE_MISS;
      return;
    }
    power *= emission;
  }
  else {
    float beam_area;
    if (!photon_caustics_sample_finite_light(
            kg, lamp, path.light, rng, &ray, &power, &object, &prim, &beam_area))
    {
      return;
    }
    Spectrum emission;
    if (!lt_emitted_power(kg, state, batch, path, ray, emission)) {
      return;
    }
    power *= emission;
  }
  path.source = ray.P;

  lt_trace_specular_prefix(kg, state, batch, path, vertices, rng, ray, power, fog, object, prim);
}

ccl_device void integrator_lt_emit(KernelGlobals kg,
                                   IntegratorState state,
                                   const LTBatch batch,
                                   const uint lane,
                                   ccl_global LTPath *paths,
                                   ccl_global LTVertex *vertices,
                                   LTScatterEvent *fog = nullptr,
                                   KernelPhotonCaustic *volume_photon = nullptr)
{
  ccl_global LTPath &path = paths[lane];
  path = {};
  path.index = batch.first + lane;

  path.status = LT_PATH_UNSUPPORTED;
  path.light = -1;
  uint rng = hash_uint3(batch.seed, batch.round, path.index);
  if (fog) {
    fog->candidates = 0;
  }
  const bool include_world = kernel_data.background.photon_sun.w > 0.0f;
  const int num_lights = kernel_data.integrator.num_lights -
                         (include_world ? 0 : kernel_data.integrator.num_background_lights);
  if (num_lights <= 0) {
    path.status = LT_PATH_ESCAPE;
    return;
  }
  int selected = min(int(lcg_step_float(&rng) * num_lights), num_lights - 1);
  for (int i = 0; i < kernel_data.integrator.num_lights; ++i) {
    if ((include_world || kernel_data_fetch(lights, i).type != LIGHT_BACKGROUND) &&
        selected-- == 0)
    {
      path.light = i;
      break;
    }
  }
  if (path.light < 0) {
    return; /* An inconsistent light table must fail this round before dereferencing it. */
  }
  const ccl_global KernelLight *light = &kernel_data_fetch(lights, path.light);
  path.light_pdf = 1.0f / num_lights;
  /* Non-participating lights are zero samples, never resampled. */
  if (!light->use_caustics || !light->visible_photon || !(light->photon_strength > 0.0f)) {
    path.light = -1;
    path.status = LT_PATH_ESCAPE;
    return;
  }
  if (lt_point_source(light)) {
    lt_emit_point(kg,
                  state,
                  batch,
                  path,
                  vertices + size_t(lane) * batch.max_depth,
                  light,
                  &rng,
                  fog,
                  volume_photon);
    return;
  }
  lt_emit_extended(
      kg, state, batch, path, vertices + size_t(lane) * batch.max_depth, light, &rng, fog);
}

CCL_NAMESPACE_END
