/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#ifdef QCYCLES_SPARSE_VC_GUIDE
#  include "kernel/sample/photon_gaussian.h"
#endif

/* Only compiled into the isolated OptiX test module. See tests/python/cycles_sparse_vc/render.py for the
 * other half of the contract: opaque, flat, single-lobe surfaces, *all* diffuse
 * continuations in the ray-trace shader, one constant lamp and one diagnostic AOV.
 * No general-purpose scene dispatch or new path state. */
CCL_NAMESPACE_BEGIN

namespace sparse_vc {

constexpr int count = 4;
constexpr float gate = 0.25f;
constexpr float uniform = 0.125f;
constexpr float emission_pdf = 0.5f * M_1_2PI_F;
constexpr int lamp_id = 1901;
constexpr int target_id = 1902;

#ifdef QCYCLES_SPARSE_VC_GUIDE
constexpr int guide_id = 1903;
constexpr int pilot_id = 1904;
#ifdef QCYCLES_SPARSE_VC_SCHEDULE
constexpr int every_id = 1905;
constexpr int fixed_id = 1906;
constexpr int random_id = 1907;

/* A round is one absolute camera sample, even when multiple samples are batched.
 * Only the decision is shared across the image. Candidate RNG stays per pixel. */
ccl_device_inline int round_count(const float id, const uint sample, const uint seed)
{
  if (id == every_id) {
    return 1;
  }
  const bool active = id == fixed_id ? (sample % count == count - 1) :
                                       hash_uint3(seed, sample, 0x6e7b13d9u) < 0x40000000u;
  return active ? count : 0;
}
#endif

/* Frozen, single-component spatial guide. Scaling the offset and sigma by the
 * same factor preserves the directional marginal, so store only offset / sigma.
 * The test fixture supplies these three numbers via the object display color.
 * The point light has a separate, constant emission shader. */
ccl_device_inline float4 emission_guide(KernelGlobals kg)
{
  const int object = kernel_data_fetch(lights, 0).object_id;
#ifndef QCYCLES_SPARSE_VC_SCHEDULE
  if (object_pass_id(kg, object) != guide_id) {
    return make_float4(0.0f, 0.0f, 0.0f, 0.0f);
  }
#endif
  const float3 delta = (object_color(kg, object) - make_float3(0.5f)) * 64.0f;
  const float alpha = object_alpha(kg, object);
  if (!(alpha > 0.0f && alpha <= 0.875f && len_squared(delta) <= sqr(30.01f))) {
    return make_float4(0.0f, 0.0f, 0.0f, 0.0f);
  }
  return make_float4(delta, alpha);
}

ccl_device_inline float direction_pdf(const float4 guide, const float3 direction)
{
  if (guide.w == 0.0f) {
    return emission_pdf;
  }
  return (1.0f - guide.w) * emission_pdf +
         guide.w * photon_gaussian_direction_pdf(make_float3(guide), 1.0f, direction);
}
#endif

ccl_device_inline bool enabled(KernelGlobals kg)
{
  const auto &integrator = kernel_data.integrator;
  if (integrator.num_lights != 1 || integrator.use_photon_caustics ||
      integrator.use_gpu_guiding || integrator.use_volumes || !integrator.use_direct_light ||
      integrator.sample_clamp_indirect != FLT_MAX || !integrator.caustics_reflective ||
      integrator.max_diffuse_bounce < 2 || integrator.min_bounce < integrator.max_bounce - 1 ||
      kernel_data.film.use_deep_output ||
      !kernel_data.film.lpe_state_count || lpe_query_enabled(kg))
  {
    return false;
  }
  const auto &lamp = kernel_data_fetch(lights, 0);
  if (lamp.type != LIGHT_POINT || lamp.spot.radius != 0.0f || lamp.use_rigid_motion) {
    return false;
  }
  const float id = object_pass_id(kg, lamp.object_id);
#ifdef QCYCLES_SPARSE_VC_SCHEDULE
  /* IPR may allocate LPE passes without the offline diagnostic AOV. */
  return id == every_id || id == fixed_id || id == random_id;
#else
  if (kernel_data.film.pass_aov_color == PASS_UNUSED) {
    return false;
  }
#ifdef QCYCLES_SPARSE_VC_GUIDE
  if (id == guide_id || (id == pilot_id && kernel_data.film.pass_aov_value != PASS_UNUSED)) {
    return true;
  }
#endif
  return id == lamp_id;
#endif
}

ccl_device_inline int event(const ShaderData &sd)
{
  if (sd.num_closure != 1 || !(sd.runtime_flag & SR_BSDF_HAS_EVAL)) {
    return 0;
  }
  const int type = sd.closure[0].type;
  return type == CLOSURE_BSDF_DIFFUSE_ID ? LPE_DIFFUSE :
         type == CLOSURE_BSDF_MICROFACET_GGX_ID ? LPE_GLOSSY : 0;
}

/* Both strategies reconstruct this partition in area measure. The PMF conditional
 * on the other candidates appears only in the resampling correction below. */
ccl_device_inline float weight(const float camera_pdf, const float light_pdf)
{
  const float a = gate * count * light_pdf;
  return a > 0.0f ? power_heuristic(a, camera_pdf) : 0.0f;
}

ccl_device_inline float nee(KernelGlobals kg,
                            ConstIntegratorState state,
                            const ShaderData &y,
                            const LightSample &ls)
{
  if (INTEGRATOR_STATE(state, path, bounce) != kernel_data.integrator.max_bounce - 1 ||
      INTEGRATOR_STATE(state, path, diffuse_bounce) != 1 ||
      !(INTEGRATOR_STATE(state, path, visibility) & PATH_RAY_VISIBILITY_DIFFUSE) ||
      !enabled(kg) || ls.prim != 0 || object_pass_id(kg, y.object) != target_id || !event(y))
  {
    return 1.0f;
  }
  const float p = INTEGRATOR_STATE(state, path, mis_ray_pdf) * dot(y.Ng, y.wi) / sqr(y.ray_length);
#ifdef QCYCLES_SPARSE_VC_GUIDE
  const float pdf = direction_pdf(emission_guide(kg), -ls.D);
#else
  const float pdf = emission_pdf;
#endif
  const float q = pdf * dot(y.Ng, ls.D) / sqr(ls.t);
  return 1.0f - weight(p, q);
}

struct Candidate {
  float3 position, normal;
  Spectrum value;
  int object, prim, shader, lobe;
  float score;
};

ccl_device_inline Ray ray_from(const float3 origin, const float time)
{
  Ray ray = {};
  ray.P = origin;
  ray.time = time;
  ray.tmax = FLT_MAX;
  ray.self.object = ray.self.light_object = OBJECT_NONE;
  ray.self.prim = ray.self.light_prim = PRIM_NONE;
  return ray;
}

ccl_device_noinline void generate(KernelGlobals kg,
                                  IntegratorState state,
                                  ShaderData &x,
                                  const uint seed,
                                  const int i,
                                  const Spectrum intensity,
                                  Candidate &c)
{
  c.score = 0.0f;
  Ray ray = ray_from(kernel_data_fetch(lights, 0).co, x.time);
  const float2 random = make_float2(uint_to_float_excl(hash_uint2(seed, 2 * i + 1)),
                                    uint_to_float_excl(hash_uint2(seed, 2 * i + 2)));
#ifdef QCYCLES_SPARSE_VC_GUIDE
  const float4 guide = emission_guide(kg);
  /* Branch and extra Box-Muller variates must not reuse gate, choice or UV dimensions. */
  const int dim = 2 * count + 2 + 3 * i;
  if (guide.w > 0.0f && uint_to_float_excl(hash_uint2(seed, dim)) < guide.w) {
    const float4 xi = make_float4(random.x,
                                  random.y,
                                  uint_to_float_excl(hash_uint2(seed, dim + 1)),
                                  uint_to_float_excl(hash_uint2(seed, dim + 2)));
    ray.D = safe_normalize(make_float3(guide) + photon_gaussian_sample(xi));
    if (is_zero(ray.D)) {
      return;
    }
  }
  else {
    ray.D = sample_uniform_sphere(random);
  }
#else
  ray.D = sample_uniform_sphere(random);
#endif
  Intersection hit;
  /* An opaque shadow query can terminate at an arbitrary blocker. We need the nearest hit. */
  if (!scene_intersect(kg, &ray, PATH_RAY_VISIBILITY_DIFFUSE, &hit) ||
      hit.type != PRIMITIVE_TRIANGLE || object_pass_id(kg, hit.object) != target_id)
  {
    return;
  }

  ShaderData y;
  shader_setup_from_ray(kg, &y, &ray, &hit);
  float d;
  const float3 dir = safe_normalize_len(y.P - x.P, &d);
  const float cy = dot(y.Ng, -dir);
  const float ca = dot(y.Ng, y.wi);
  if (!(d > 0 && dot(x.Ng, dir) > 0 && cy > 0 && ca > 0)) {
    return;
  }
  /* Constant SVM material with zero bevel. No output nodes or ray-dependent inputs. */
  surface_shader_eval<KERNEL_FEATURE_NODE_MASK_SURFACE & ~KERNEL_FEATURE_NODE_AOV>(
      kg, state, &y, nullptr, PATH_RAY_VISIBILITY_DIFFUSE, PATH_RAY_REFLECT);
  c.lobe = event(y);
  if (!c.lobe) {
    return;
  }
  float px, py;
  const ShaderClosure &sx = x.closure[0], &sy = y.closure[0];
  const Spectrum fx = sx.weight * bsdf_eval(kg, &x, &sx, dir, &px);
  const Spectrum fy = sy.weight * bsdf_eval(kg, &y, &sy, -dir, &py);
  const float p = px * cy / sqr(d);
#ifdef QCYCLES_SPARSE_VC_GUIDE
  const float pdf = direction_pdf(guide, ray.D);
#else
  const float pdf = emission_pdf;
#endif
  const float q = pdf * ca / sqr(hit.t);
  /* Both evaluations include their outgoing cosine. For these reciprocal reflectors
   * ca/r^2 cancels against the first-hit density, including for rough GGX. */
  c.value = intensity * fx * fy * (weight(p, q) / (pdf * sqr(d)));
  c.score = average(c.value);
  c.position = y.P;
  c.normal = y.Ng;
  c.object = y.object;
  c.prim = y.prim;
  c.shader = y.shader;
}

ccl_device_noinline void connect(KernelGlobals kg,
                                 IntegratorState state,
                                 ShaderData &x,
                                 ccl_global float *render_buffer)
{
  if (INTEGRATOR_STATE(state, path, bounce) != kernel_data.integrator.max_bounce - 2 ||
      INTEGRATOR_STATE(state, path, diffuse_bounce) != 0 || event(x) != LPE_DIFFUSE ||
      !enabled(kg))
  {
    return;
  }
  const uint seed = hash_uint4(INTEGRATOR_STATE(state, path, rng_pixel),
                               INTEGRATOR_STATE(state, path, sample),
                               kernel_data.integrator.seed,
                               0x71f0ae57u);
  const auto &lamp = kernel_data_fetch(lights, 0);
#ifdef QCYCLES_SPARSE_VC_SCHEDULE
  const int n = round_count(object_pass_id(kg, lamp.object_id),
                            INTEGRATOR_STATE(state, path, sample),
                            kernel_data.integrator.seed);
  if (n == 0) {
    return;
  }
#else
  constexpr int n = count;
  if (uint_to_float_excl(hash_uint2(seed, 0)) >= gate) {
    return;
  }
#endif
  Spectrum power;
  if (!light_sample_shader_eval_nee_constant(kg, lamp.shader_id, 0, true, power)) {
    return;
  }
  ccl_global float *buffer = film_pass_pixel_render_buffer(kg, state, render_buffer);
  ccl_global float *stats = kernel_data.film.pass_aov_color == PASS_UNUSED ?
                                nullptr :
                                buffer + kernel_data.film.pass_aov_color;
#if defined(QCYCLES_SPARSE_VC_GUIDE) && !defined(QCYCLES_SPARSE_VC_SCHEDULE)
  const bool pilot = object_pass_id(kg, lamp.object_id) == pilot_id;
#else
  constexpr bool pilot = false;
#endif
  if (!pilot && stats) {
    film_write_pass_float(stats, float(n));
  }
  Candidate candidates[count];
  float sum = 0.0f;
  for (int i = 0; i < n; ++i) {
    generate(kg, state, x, seed, i, power * lamp.spot.eval_fac, candidates[i]);
    sum += candidates[i].score;
  }
  if (!(sum > 0)) {
    return;
  }
  float u = uint_to_float_excl(hash_uint2(seed, 2 * count + 1));
  for (int i = 0; i < n; ++i) {
    const Candidate &c = candidates[i];
    const float pmf = n == 1 ? 1.0f : uniform / n + (1.0f - uniform) * (c.score / sum);
    if (i + 1 < n && u >= pmf) {
      u -= pmf;
      continue;
    }
    if (!(c.score > 0)) {
      return;
    }
    Ray ray = ray_from(ray_offset(x.P, x.Ng), x.time);
    ray.D = safe_normalize_len(ray_offset(c.position, c.normal) - ray.P, &ray.tmax);
    ray.self.object = x.object;
    ray.self.prim = x.prim;
    ray.self.light_object = c.object;
    ray.self.light_prim = c.prim;
    if (!pilot && stats) {
      film_write_pass_float(stats + 1, 1.0f);
    }
    if (scene_intersect_shadow(kg, &ray, PATH_RAY_VISIBILITY_SHADOW)) {
      return;
    }
    /* The expected emission budget g*K is one in all three schedules. */
    const Spectrum value = INTEGRATOR_STATE(state, path, throughput) * c.value /
                           (gate * count * pmf);
    if (pilot) {
      /* Pilot is exactly 1 spp with at most one visible connection per pixel. */
      film_write_pass_float3(stats, c.position - lamp.co);
      film_write_pass_float(buffer + kernel_data.film.pass_aov_value, average(value));
    }
    else if (stats) {
      film_write_pass_float(stats + 2, 1.0f);
    }
    film_write_combined_pass(kg,
                             INTEGRATOR_STATE(state, path, visibility),
                             INTEGRATOR_STATE(state, path, flag),
                             INTEGRATOR_STATE(state, path, sample),
                             value, buffer, x.ray_length,
                             INTEGRATOR_STATE(state, path, render_pixel_index));
    /* Replay the actual two nonzero reflection lobes from the camera prefix. */
    uint64_t active = lpe_transition(
        kg, INTEGRATOR_STATE(state, path, lpe_states), x.object, x.shader, LPE_DIFFUSE);
    active = lpe_transition(kg, active, c.object, c.shader, c.lobe);
    film_write_lpe(kg, active, INTEGRATOR_STATE(state, path, lpe_weight),
                   lamp.object_id, value, buffer, lamp.shader_id);
    return;
  }
}

}  // namespace sparse_vc

CCL_NAMESPACE_END
