/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

/* Shared light tracing for CUDA BVH traversal and OptiX ray generation. */
// clang-format off
#include "kernel/geom/primitive.h"
#include "kernel/integrator/light_tracing_emit.h"

#include "kernel/camera/camera.h"
#include "kernel/integrator/state_util.h"
#include "kernel/film/lpe.h"
// clang-format on

namespace lt {

struct Result {
  float *film;
  size_t pixels;
  const int *lpe_routes = nullptr;
  const LTQuery *query = nullptr;
  bool failure = true;
  ccl_device_inline_method void set_failure(const char *message)
  {
    failure = message != nullptr;
  }
  bool cache_miss = false;
  ccl_device_inline_method void add(size_t pixel, const float3 rgb)
  {
    if (query) {
      return; /* Query Combined is reconstructed from the accepted lobe records. */
    }
    for (int c = 0; c < 3; ++c) {
      /* The film is global device storage. Qualify the reduction explicitly in PTX. */
      const auto dst = __cvta_generic_to_global(film + pixel * 3 + c);
      const float value = c == 0 ? rgb.x : c == 1 ? rgb.y : rgb.z;
      asm volatile("red.global.add.f32 [%0], %1;" :: "l"(dst), "f"(value) : "memory");
    }
  }

  /* Replay camera -> actual receiver lobe -> reversed singular prefix -> emitter.
   * Reuse Film's terminal, Union, counter and light/material matching. A projected
   * caustic is not a Photon-only measurement. */
  ccl_device_inline_method void write_projection_lpe(KernelGlobals kg,
                                                     const size_t pixel,
                                                     const LTPath &path,
                                                     const LTVertex *vertices,
                                                     const uint depth,
                                                     const ShaderData &sd,
                                                     const BsdfEval &eval,
                                                     const Spectrum factor,
                                                     const uint64_t camera,
                                                     const bool volume = false)
  {
    const auto &lamp = kernel_data_fetch(lights, path.light);
    int local_pixel = -1;
    if (query) {
      const int width = int(kernel_data.cam.width);
      const int x = int(pixel % width) - query->x, y = int(pixel / width) - query->y;
      if (x < 0 || y < 0 || x >= query->width || y >= query->height) {
        return;
      }
      local_pixel = y * query->width + x;
    }
    Spectrum records[64];
    for (int i = 0; i < kernel_data.film.lpe_state_count; ++i) {
      records[i] = zero_spectrum();
    }
    for (int lobe = 0; lobe < (volume ? 1 : 3); ++lobe) {
      const Spectrum weight = volume    ? one_spectrum() :
                              lobe == 0 ? eval.diffuse :
                              lobe == 1 ? eval.glossy :
                                          bsdf_eval_sum(&eval) - eval.diffuse - eval.glossy;
      if (is_zero(weight)) {
        continue;
      }
      const int event = volume    ? LPE_VOLUME :
                        lobe == 0 ? LPE_DIFFUSE :
                        lobe == 1 ? LPE_GLOSSY :
                                    LPE_TRANSMISSION;
      if (query) {
        /* Query parents are one-based record IDs, never LPE state masks. Only
         * the light-side prefix has the exact-caustic-caster event bit. */
        uint parent = query_gpu_append(
            uint(camera), sd.object, sd.shader, event, -1, zero_spectrum());
        for (uint j = depth; j; --j) {
          const LTVertex &v = vertices[j - 1];
          const int scatter = v.label & LABEL_TRANSMIT ? LPE_TRANSMISSION : LPE_GLOSSY;
          parent = query_gpu_append(parent, v.object, v.shader, 256 | scatter, -1, zero_spectrum());
        }
        query_gpu_append(parent, lamp.object_id, lamp.shader_id, 0, local_pixel,
                         weight * factor * query->scale);
        continue;
      }
      uint64_t active = lpe_transition(kg, camera, sd.object, sd.shader, event, true);
      for (uint j = depth; j && active; --j) {
        const LTVertex &v = vertices[j - 1];
        const int scatter = v.label & LABEL_TRANSMIT ? LPE_TRANSMISSION : LPE_GLOSSY;
        active = lpe_transition(kg, active, v.object, v.shader, scatter, false, true);
      }
      if (active) {
        film_write_lpe<true, false>(kg,
                                    active,
                                    one_spectrum(),
                                    lamp.object_id,
                                    weight * factor,
                                    nullptr,
                                    lamp.shader_id,
                                    records,
                                    0,
                                    -1.0f,
                                    0,
                                    true);
      }
    }
    for (int i = 0; i < kernel_data.film.lpe_state_count; ++i) {
      if (lpe_routes[i] > 0 && !is_zero(records[i])) {
        const float3 c = spectrum_to_rgb(records[i]);
        add(pixel + size_t(lpe_routes[i]) * pixels, c);
      }
    }
  }
};

ccl_device bool grid_cell(const float3 p, const double radius, int3 &c)
{
  const double x = floor(double(p.x) / radius), y = floor(double(p.y) / radius),
               z = floor(double(p.z) / radius);
  if (!(fabs(x) < 2147483646.0 && fabs(y) < 2147483646.0 && fabs(z) < 2147483646.0)) {
    return false;
  }
  c = make_int3(int(x), int(y), int(z));
  return true;
}

/* OptiX PTX may target a virtual architecture older than SM 6.0. */
ccl_device void add_moment(double *p, double value)
{
#if __CUDA_ARCH__ >= 600
  atomicAdd(p, value);
#else
  auto *bits = reinterpret_cast<unsigned long long *>(p);
  unsigned long long previous = atomicCAS(bits, 0ull, 0ull), expected;
  do {
    expected = previous;
    previous = atomicCAS(
        bits, expected, __double_as_longlong(__longlong_as_double(expected) + value));
  } while (previous != expected);
#endif
}

ccl_device uint bucket(const int3 cell, const uint mask)
{
  return hash_uint3(uint(cell.x), uint(cell.y), uint(cell.z)) & mask;
}

struct ReceiverGrid {
  LTVertex *vertices;
  const LTLaunch &launch;
  ccl_device_inline_method const LTVertex *prefix(uint index) const
  {
    return vertices + size_t(index) * launch.batch.max_depth;
  }
  template<typename Visitor>
  ccl_device_inline_method bool visit(const float3 p, const float3 n, const Visitor &visitor) const
  {
    int3 center;
    if (!grid_cell(p, launch.radius, center)) {
      return false;
    }
    for (int z = -1; z <= 1; ++z) {
      for (int y = -1; y <= 1; ++y) {
        for (int x = -1; x <= 1; ++x) {
          const int3 cell = center + make_int3(x, y, z);
          uint link = launch.heads[bucket(cell, launch.bucket_mask)];
          while (link) {
            const uint slot = link - 1;
            link = launch.links[slot];
            const LTVertex &v = vertices[slot];
            const double dx = double(v.position.x) - p.x, dy = double(v.position.y) - p.y,
                         dz = double(v.position.z) - p.z;
            if (dx * dx + dy * dy + dz * dz > launch.radius * launch.radius ||
                dot(n, float3(v.incoming)) <= 0)
            {
              continue;
            }
            /* Hash collisions, including within the 27 queried buckets, must not
             * count the same photon twice. */
            int3 actual;
            if (!grid_cell(v.position, launch.radius, actual) || actual != cell) {
              continue;
            }
            const uint path = slot / launch.batch.max_depth;
            const uint depth = slot % launch.batch.max_depth;
            if (!visitor((uint64_t(path) << 32) | depth, v.flux)) {
              return false;
            }
          }
        }
      }
    }
    return true;
  }
};

}  // namespace lt

#include "kernel/integrator/light_tracing_project.h"

namespace lt {

/* Differential of a raster pixel through locally planar specular interfaces.
 * Keep this separate from shader differentials and the sampled path RNG. */
struct PixelAxis {
  float3 p, d;
  ccl_device_inline_method void advance(const Ray &ray, float t, const float3 ng)
  {
    p += t * d;
    p -= ray.D * (dot(p, ng) / dot(ray.D, ng));
  }
  ccl_device_inline_method void scatter(const float4 surface, const float3 wo, const bool transmit)
  {
    const float3 n = make_float3(surface);
    if (transmit) {
      d = (d - n * (dot(d, wo) / dot(n, wo))) / surface.w;
    }
    else {
      d -= 2.0f * dot(n, d) * n;
    }
  }
};

/* A camera prefix must end on a real receiver. Never gather on E S+ L. */
ccl_device void light_tracing_reflection(KernelGlobals kg,
                                         IntegratorState state,
                                         const uint pixel,
                                         const LTLaunch &launch)
{
  const LTBatch &batch = launch.batch;
  const uint width = uint(kernel_data.cam.width);
  const size_t pixels = size_t(width) * uint(kernel_data.cam.height);
  uint rng = hash_uint3(batch.seed ^ 0x98b47261u, batch.round, pixel);
  const float3 jitter = lcg_step_float3(&rng);
  const float2 raster = make_float2(float(pixel % width) + jitter.x,
                                    float(pixel / width) + jitter.y);
  path_state_init_integrator(kg, state, batch.round, rng, one_spectrum());
  INTEGRATOR_STATE_WRITE(state, path, render_pixel_index) = pixel;
  Ray ray = initial_ray(lt_shutter_time(kg, batch));
  const float2 lens = kernel_data.cam.aperturesize > 0 ?
                          lt_lens_sample(batch, pixel ^ 0x5b3ab16eu) :
                          zero_float2();
  camera_sample_perspective(kg, raster, lens, &ray);
  auto axis = [&](float2 delta) {
    Ray other = initial_ray(ray.time);
    camera_sample_perspective(kg, raster + delta, lens, &other);
    const float3 d = other.D - ray.D;
    return PixelAxis{other.P - ray.P, d - ray.D * dot(ray.D, d)};
  };
  PixelAxis dx = axis(make_float2(1, 0)), dy = axis(make_float2(0, 1));
  Spectrum beta = one_spectrum();
  uint64_t active = uint64_t(kernel_data.film.lpe_initial_low) |
                    (uint64_t(kernel_data.film.lpe_initial_high) << 32);
  const uint group = hash_uint3(batch.seed ^ 0x91c0a873u, batch.round, pixel) %
                     PHOTON_WAVELENGTH_GROUPS;
  const float wavelength = lt_wavelength(batch, group);
  bool eye_spectral = false, transmitted = false;
  uint selection_rng = hash_uint3(batch.seed ^ 0x3549b245u, batch.round, pixel);
  for (uint bounce = 0; bounce < (launch.fg_mode ? batch.max_depth : 2u); ++bounce) {
    Intersection hit = {};
    if (launch.fog) {
      uint status = 0;
      if (!lt_next_surface(kg, state, ray, path_state_ray_visibility(state), hit, beta, status)) {
        if (status) {
          atomicOr(launch.status, status == LT_PATH_CACHE_MISS ? 1u : 2u);
        }
        return;
      }
    }
    else if (!scene_intersect(kg, &ray, path_state_ray_visibility(state), &hit)) {
      return;
    }
    ShaderData sd;
    sd.runtime_flag = 0;
    if (!lt_eval_surface(kg, state, &sd, &ray, &hit, wavelength)) {
      if (sd.runtime_flag & SR_CACHE_MISS) {
        atomicOr(launch.status, 1u);
      }
      return;
    }
    eye_spectral |= (sd.runtime_flag & SR_BSDF_HAS_DISPERSION) != 0;
    if (!launch.fg_mode && eye_spectral) {
      return;
    }
    dx.advance(ray, hit.t, sd.Ng);
    dy.advance(ray, hit.t, sd.Ng);
    if (!bounce || !light_tracing_receiver(&sd)) {
      float3 wo;
      float4 surface;
      const int label = lt_native_bounce(
          kg, &sd, lcg_step_float3(&rng), false, &wo, &beta, &surface);
      if (!(label & LABEL_SINGULAR) || !(label & (LABEL_REFLECT | LABEL_TRANSMIT)) ||
          (!launch.fg_mode && !(label & LABEL_REFLECT)) || is_zero(beta))
      {
        return;
      }
      transmitted |= (label & LABEL_TRANSMIT) != 0;
      dx.scatter(surface, wo, label & LABEL_TRANSMIT);
      dy.scatter(surface, wo, label & LABEL_TRANSMIT);
      if (launch.query.width) {
        active = query_gpu_append(uint(active), sd.object, sd.shader,
                                  label & LABEL_TRANSMIT ? LPE_TRANSMISSION : LPE_GLOSSY,
                                  -1, zero_spectrum());
      }
      else if (launch.lpe_routes) {
        active = lpe_transition(kg,
                                active,
                                sd.object,
                                sd.shader,
                                label & LABEL_TRANSMIT ? LPE_TRANSMISSION : LPE_GLOSSY);
      }
      ray.P = lt_scattered_origin(&sd, wo);
      ray.D = wo;
      ray.tmin = 0;
      ray.tmax = FLT_MAX;
      ray.self.object = hit.object;
      ray.self.prim = hit.prim;
      path_state_next(kg, state, label, sd.runtime_flag);
      INTEGRATOR_STATE_WRITE(state, path, throughput) = beta;
      continue;
    }
    const ReceiverGrid grid = {launch.vertices, launch};
    Result result = {launch.film, pixels, launch.lpe_routes,
                     launch.query.width ? &launch.query : nullptr};
    /* The common Film scale is pixels / emitted. A reflected camera ray
     * samples one pixel; cancel that Jacobian before the disk estimate. */
    /* For a subpixel disk integrate the actual raster box on the tangent plane.
     * Recenter the jittered hit, keeping the sampled BSDF and visibility. Bound
     * the entire box by one hash cell so the 27-cell lookup stays complete. */
    const float radius = kernel_data.integrator.photon_caustics_radius;
    const float det = dot(cross(dx.p, dy.p), sd.Ng);
    const float extent = 0.5f * max(len(dx.p + dy.p), len(dx.p - dy.p));
    const float shrink = min(1.0f, 0.99f * float(launch.radius) / max(extent, 1e-12f));
    const float area = fabsf(det) * shrink * shrink;
    const double disk = pi * double(radius) * radius;
    const bool box = launch.fg_mode && isfinite_safe(area) && area > disk;
    const float3 center = box ? sd.P + shrink *
                                           ((0.5f - jitter.x) * dx.p + (0.5f - jitter.y) * dy.p) :
                                sd.P;
    const float density = float(1.0 / (double(pixels) * (box ? double(area) : disk)));
    double sum = 0, selected_score = 0;
    uint64_t selected = 0;
    auto evaluate = [&](uint64_t id, float inv_probability) {
      const uint index = uint(id >> 32), depth = uint(id);
      const LTPath &path = launch.paths[index];
      const LTVertex *prefix = grid.prefix(index);
      const LTVertex &v = prefix[depth];
      const bool light_spectral = (v.label & LT_VERTEX_SPECTRAL) != 0;
      const float spectral_mass = eye_spectral && light_spectral ? PHOTON_WAVELENGTH_GROUPS : 1;
      BsdfEval eval;
      float roughness;
      surface_shader_bsdf_eval(kg, state, &sd, v.incoming, &eval, 0, roughness);
      const Spectrum factor = beta * rgb_to_spectrum(float3(v.flux)) *
                              (density * spectral_mass * inv_probability /
                               dot(sd.Ng, float3(v.incoming))) *
                              lt_spectral_weight(kg,
                                                 eye_spectral || light_spectral,
                                                 eye_spectral ? wavelength :
                                                                lt_wavelength(batch, index));
      const Spectrum value = bsdf_eval_sum(&eval) * factor;
      if (!is_zero(value)) {
        result.add(pixel, spectrum_to_rgb(value));
        if (result.query || (result.lpe_routes && active)) {
          result.write_projection_lpe(kg, pixel, path, prefix, depth, sd, eval, factor, active);
        }
      }
    };
    const bool ok = grid.visit(center, sd.Ng, [&](uint64_t id, const packed_float3 &flux) {
      const uint index = uint(id >> 32), depth = uint(id);
      const LTPath &path = launch.paths[index];
      const LTVertex *prefix = grid.prefix(index);
      const LTVertex &v = prefix[depth];
      if (depth + 1 + bounce > batch.max_depth ||
          depth + bounce > uint(kernel_data_fetch(lights, path.light).max_bounces) ||
          v.object != sd.object || v.shader != (sd.shader & SHADER_MASK) ||
          dot(sd.Ng, float3(v.normal)) < 0.9f ||
          fabsf(dot(sd.Ng, float3(v.position) - sd.P)) > 0.1f * radius)
      {
        return true;
      }
      const float3 offset = float3(v.position) - center;
      if (box) {
        const float u = dot(cross(offset, dy.p), sd.Ng) / det;
        const float v_coord = dot(cross(dx.p, offset), sd.Ng) / det;
        if (u < -0.5f * shrink || u >= 0.5f * shrink || v_coord < -0.5f * shrink ||
            v_coord >= 0.5f * shrink)
        {
          return true;
        }
      }
      else if (len_squared(offset) > radius * radius) {
        return true;
      }
      const bool delta_light = lt_point_source(&kernel_data_fetch(lights, path.light));
      /* Only the original one-mirror path has a finite-light PT partition. */
      if ((!delta_light && (bounce != 1 || transmitted || eye_spectral)) ||
          (eye_spectral && (v.label & LT_VERTEX_SPECTRAL) &&
           index % PHOTON_WAVELENGTH_GROUPS != group))
      {
        return true;
      }
      bool caster = false;
      for (uint j = 0; j < depth; ++j) {
        if (!(prefix[j].label & LABEL_SINGULAR)) {
          return true;
        }
        caster |= (delta_light || !j) && (kernel_data_fetch(object_flag, prefix[j].object) &
                                          SD_OBJECT_CAUSTICS_CASTER) != 0;
      }
      if (!caster) {
        return true;
      }
      if (launch.fg_mode == 2) {
        /* Conditional RIS for a finite SUM, no division by the candidate count.
         * Keep support for signed colors and all LPEs. BSDF is evaluated once. */
        const double score = double(reduce_max(fabs(float3(flux)))) *
                             (eye_spectral && (v.label & LT_VERTEX_SPECTRAL) ?
                                  PHOTON_WAVELENGTH_GROUPS :
                                  1);
        if (score > 0) {
          sum += score;
          if (!selected_score || lcg_step_float(&selection_rng) * sum < score) {
            selected = id;
            selected_score = score;
          }
        }
      }
      else {
        evaluate(id, 1.0f);
      }
      return true;
    });
    if (!ok) {
      atomicOr(launch.status, 4u);
    }
    else if (selected_score > 0) {
      evaluate(selected, float(sum / selected_score));
    }
    return;
  }
}

ccl_device void lt_project_scatter(KernelGlobals kg,
                                   IntegratorState state,
                                   const LTLaunch &launch,
                                   const LTPath &path,
                                   const LTVertex *prefix,
                                   const LTScatterEvent &v,
                                   Result &result)
{
  if (!v.candidates || v.depth > kernel_data_fetch(lights, path.light).max_bounces) {
    return;
  }
  bool caster = false;
  for (uint j = 0; j < v.depth; ++j) {
    caster |= (kernel_data_fetch(object_flag, prefix[j].object) & SD_OBJECT_CAUSTICS_CASTER) != 0;
  }
  if (!caster) {
    return;
  }
  const Camera eye = pinhole(kg, launch.batch, lt_lens_position(kg, launch.batch, path.index));
  const auto &cam = kernel_data.cam;
  const KernelPhotonCaustic *site = launch.volume_cache + path.index;
  const float3 local = transform_point(&eye.world_to_camera, float3(site->P));
  if (local.z <= cam.nearclip || local.z - cam.nearclip >= cam.cliplength) {
    return;
  }
  const float2 raster = lt_raster(cam, eye, local);
  /* A one-pixel footprint at unity. A width of five spans five pixels per
   * axis. Normalize over the complete discrete tent before clipping at the
   * film or rejecting occluded taps. Do not redistribute their energy. */
  const float width = max(1.0f, kernel_data.integrator.caustics_volume_spread);
  const float h = 0.5f * width + 0.5f;
  const float n = ceilf(h) - 1.0f;
  const float cx = floorf(raster.x), cy = floorf(raster.y);
  if (!(cx >= -n && cx < cam.width + n && cy >= -n && cy < cam.height + n)) {
    return;
  }
  const double norm = 1.0 + double(n) * (2.0 - (double(n) + 1.0) / h);
  const int left = int(max(0.0f, cx - n)), right = int(min(float(cam.width - 1), cx + n));
  const int bottom = int(max(0.0f, cy - n)), top = int(min(float(cam.height - 1), cy + n));
  Ray center = initial_ray(eye.time);
  center.P = eye.endpoint.p;
  center.D = safe_normalize_len(float3(site->P) - center.P, &center.tmax);
  const float cosine = dot(center.D, eye.endpoint.n);
  if (!(cosine > 0 && center.tmax > 0)) {
    return;
  }
  const Spectrum power =
      rgb_to_spectrum(float3(site->power)) *
      float(v.candidates * camera_pdf(cosine, eye.plane_area) / sqr(center.tmax)) *
      lt_spectral_weight(kg, v.spectral, lt_wavelength(launch.batch, path.index));
  if (!isfinite_safe(power)) {
    atomicOr(launch.status, 2u);
    return;
  }
  for (int y = bottom; y <= top; ++y) {
    for (int x = left; x <= right; ++x) {
      const float dx = x - cx, dy = y - cy;
      const float weight = float((1.0f - fabsf(dx) / h) * (1.0f - fabsf(dy) / h) / (norm * norm));
      if (!(weight > 0.0f)) {
        continue;
      }
      /* Shift the footprint on a plane through the sample, keeping the
       * lens point, shutter time and subpixel offset. Test every camera
       * segment independently, including the medium at its endpoint. */
      Ray ray = center;
      if (dx != 0.0f || dy != 0.0f) {
        const float3 shift = make_float3(
            dx * eye.plane_extent.x / cam.width, dy * eye.plane_extent.y / cam.height, 0.0f);
        ray.D = safe_normalize_len(
            float3(site->P) - ray.P +
                transform_direction_transposed(&eye.world_to_camera, shift * local.z),
            &ray.tmax);
      }
      ray.tmin = cam.nearclip / dot(ray.D, eye.endpoint.n);
      const size_t pixel = size_t(y) * size_t(cam.width) + size_t(x);
      path_state_init_integrator(kg, state, launch.batch.round, path.index, one_spectrum());
      INTEGRATOR_STATE_WRITE(state, path, render_pixel_index) = pixel;
      Spectrum transmission = one_spectrum();
      Intersection hit = {};
      uint status = 0;
      if (lt_next_surface(kg, state, ray, PATH_RAY_VISIBILITY_CAMERA, hit, transmission, status)) {
        continue;
      }
      if (status) {
        atomicOr(launch.status, status == LT_PATH_CACHE_MISS ? 1u : 2u);
        return;
      }
      if (integrator_state_volume_stack_is_empty(kg, state) ||
          !photon_volume_cache_matches(site, photon_volume_key(kg, state)))
      {
        continue;
      }
      const Spectrum value = power * transmission * weight;
      result.add(pixel, spectrum_to_rgb(value));
      if (result.lpe_routes || result.query) {
        ShaderData sd;
        sd.object = v.object;
        sd.shader = v.shader;
        BsdfEval eval = {};
        result.write_projection_lpe(kg,
                                    pixel,
                                    path,
                                    prefix,
                                    v.depth,
                                    sd,
                                    eval,
                                    value,
                                    INTEGRATOR_STATE(state, path, lpe_states),
                                    true);
      }
    }
  }
}

}  // namespace lt

ccl_device_forceinline void kernel_light_tracing_dispatch(const LTLaunch &launch, const uint lane)
{
  if (launch.viewport.output) {
    const LTViewport &view = launch.viewport;
    const size_t pixel = size_t(view.y + lane / view.width) * int(kernel_data.cam.width) + view.x +
                         lane % view.width;
    float *dst = view.output + size_t(lane) * kernel_data.film.pass_stride;
    const size_t raster = size_t(kernel_data.cam.width) * size_t(kernel_data.cam.height);
    for (int plane = 0; plane <= view.planes; ++plane) {
      const int offset = plane ? view.pass_offsets[plane - 1] : kernel_data.film.pass_combined;
      for (int c = 0; c < 3; ++c) {
        float &sum = view.history[(size_t(plane) * view.width * view.height + lane) * 3 + c];
        const float batch = launch.film ? launch.film[(plane * raster + pixel) * 3 + c] : 0.0f;
        /* Film divides by PT spp. Apply only the change in the scaled LT sum. */
        const float delta = sum * (view.new_scale - view.old_scale) + batch * view.new_scale;
        sum += batch;
        dst[offset + c] += delta;
        if (!plane && kernel_data.film.pass_caustics != PASS_UNUSED) {
          dst[kernel_data.film.pass_caustics + c] += delta;
        }
      }
    }
    return;
  }
  if (launch.accumulate) {
    const size_t i = size_t(3) * lane;
    for (int c = 0; c < 3; ++c) {
      const float value = launch.film[i + c];
      launch.accumulate[i + c] += value;
      if (launch.adaptive_sum &&
          lane < size_t(kernel_data.cam.width) * size_t(kernel_data.cam.height))
      {
        launch.adaptive_sum[i + c] += 2.0f * value;
      }
    }
    return;
  }
  const uint index = launch.batch.first + lane;
  if (launch.reflected_view) {
    const LTQuery &q = launch.query;
    const uint pixel = q.width ? (q.y + index / q.width) * uint(kernel_data.cam.width) +
                                     q.x + index % q.width :
                                 index;
    lt::light_tracing_reflection(nullptr, lane, pixel, launch);
    return;
  }
  const uint first_slot = index * launch.batch.max_depth;
  LTVertex *vertices = launch.vertices + first_slot;
  LTPath &path = launch.paths[index];
  if (launch.project) {
    lt::Result result = {launch.film,
                         size_t(kernel_data.cam.width) * size_t(kernel_data.cam.height),
                         launch.lpe_routes,
                         launch.query.width ? &launch.query : nullptr};
    if (launch.fog) {
      lt::lt_project_scatter(nullptr, lane, launch, path, vertices, launch.fog[index], result);
    }
    lt::project_surface(nullptr, lane, launch.batch, path, vertices, result);
    if (result.failure) {
      atomicOr(launch.status, result.cache_miss ? 1u : 2u);
    }
    return;
  }
  integrator_lt_emit(nullptr,
                     lane,
                     launch.batch,
                     lane,
                     launch.paths + launch.batch.first,
                     launch.vertices + size_t(launch.batch.first) * launch.batch.max_depth,
                     launch.fog ? launch.fog + index : nullptr,
                     launch.volume_cache ? launch.volume_cache + index : nullptr);
  if (path.status < LT_PATH_ESCAPE || path.status > LT_PATH_ABSORBED) {
    atomicOr(launch.status, path.status == LT_PATH_CACHE_MISS ? 1u : 2u);
    return;
  }
  bool trained = false;
  for (uint k = 1; k < path.count; ++k) {
    const LTVertex &v = vertices[k];
    if (!(v.label & (LABEL_DIFFUSE | LT_VERTEX_RECEIVER))) {
      continue;
    }
    if (launch.heads && (k + 1 == path.count)) {
      int3 cell;
      if (!lt::grid_cell(v.position, launch.radius, cell)) {
        atomicOr(launch.status, 4u);
        return;
      }
      const uint slot = first_slot + k;
      launch.links[slot] = atomicExch(&launch.heads[lt::bucket(cell, launch.bucket_mask)],
                                      slot + 1);
    }
    if (launch.moments && !trained && (v.label & LT_VERTEX_RECEIVER) &&
        lt_point_source(&kernel_data_fetch(lights, path.light)) &&
        !kernel_data_fetch(lights, path.light).use_rigid_motion)
    {
      const double w = average(float3(v.flux));
      const float3 p = float3(vertices[0].position) - float3(path.source);
      LTGuideMoments &m = launch.moments[path.light];
      lt::add_moment(&m.weight, w);
      lt::add_moment(&m.squared_weight, w * w);
      lt::add_moment(&m.second, w * (double(p.x) * p.x + double(p.y) * p.y + double(p.z) * p.z));
      lt::add_moment(&m.first[0], w * p.x);
      lt::add_moment(&m.first[1], w * p.y);
      lt::add_moment(&m.first[2], w * p.z);
      trained = true;
    }
  }
}
