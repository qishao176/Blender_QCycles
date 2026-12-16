/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

namespace lt {

constexpr double pi = 3.14159265358979323846;

struct Node {
  float3 p, n;
  int object = -1, prim = -1;
};

struct Camera {
  Node endpoint;
  Transform world_to_camera;
  float2 plane_origin, plane_extent;
  float time;
  double plane_area;
};

ccl_device Camera pinhole(KernelGlobals kg,
                          const LTBatch &batch,
                          const float3 lens = zero_float3())
{
  const KernelCamera &cam = kernel_data.cam;
  Camera eye = {};
  eye.time = lt_shutter_time(kg, batch);
  Transform to_world = cam.cameratoworld;
  if (cam.num_motion_steps) {
    transform_motion_array_interpolate(&to_world,
                                       kernel_data_array(camera_motion),
                                       cam.num_motion_steps,
                                       eye.time,
                                       motion_use_linear_quaternion());
  }
  eye.world_to_camera = cam.num_motion_steps ? transform_inverse(to_world) : cam.worldtocamera;
  eye.endpoint.p = transform_point(&to_world, lens);
  eye.endpoint.n = normalize(transform_direction(&to_world, make_float3(0, 0, 1)));
  auto plane_point = [&](const float x, const float y) {
    const float3 raster = make_float3(x, y, 0);
    float3 p = transform_perspective(&cam.rastertocamera, raster);
    if (cam.have_perspective_motion) {
      const ProjectionTransform other = eye.time < 0.5f ? cam.perspective_pre :
                                                          cam.perspective_post;
      p = interp(p, transform_perspective(&other, raster), fabsf(2.0f * eye.time - 1.0f));
    }
    return p / p.z;
  };
  const float3 origin = plane_point(0, 0);
  eye.plane_origin = make_float2(origin);
  eye.plane_extent = make_float2(plane_point(float(cam.width), float(cam.height)) - origin);
  if (lens.x != 0.0f || lens.y != 0.0f) {
    /* Express the receiver relative to this lens point. The slope of the
     * focus ray is raster_slope - lens / focus_distance. Translation leaves
     * the plane area unchanged. Native aperture sampling averages over the pupil. */
    eye.world_to_camera.x.w -= lens.x;
    eye.world_to_camera.y.w -= lens.y;
    eye.plane_origin = eye.plane_origin - make_float2(lens) / cam.focaldistance;
  }
  eye.plane_area = fabsf(eye.plane_extent.x * eye.plane_extent.y);
  return eye;
}

ccl_device double camera_pdf(const double cos_camera, const double plane_area)
{
  return cos_camera > 0.0 ? 1.0 / (plane_area * cos_camera * cos_camera * cos_camera) : 0.0;
}

ccl_device float2 lt_raster(const KernelCamera &cam, const Camera &eye, const float3 local)
{
  return make_float2((local.x / local.z - eye.plane_origin.x) * cam.width / eye.plane_extent.x,
                     (local.y / local.z - eye.plane_origin.y) * cam.height / eye.plane_extent.y);
}

ccl_device Ray initial_ray(float time)
{
  Ray ray = {};
  ray.time = time;
  ray.tmax = FLT_MAX;
  ray.self.object = ray.self.light_object = OBJECT_NONE;
  ray.self.prim = ray.self.light_prim = PRIM_NONE;
  return ray;
}

/* Intersect the open segment. Use original endpoints for all PDF and geometry calculations. */
ccl_device bool visible(KernelGlobals kg, const Node &a, const Node &b, const Camera &eye)
{
  Ray ray = initial_ray(eye.time);
  const float3 p = a.prim == PRIM_NONE ? a.p : ray_offset(a.p, a.n);
  float3 q = b.prim == PRIM_NONE ? b.p : ray_offset(b.p, b.n);
  {
    const float3 local = transform_point(&eye.world_to_camera, p);
    q += (p - q) * (kernel_data.cam.nearclip / local.z);
  }
  ray.P = p;
  ray.D = safe_normalize_len(q - p, &ray.tmax);
  ray.self.object = a.object;
  ray.self.prim = a.prim;
  ray.self.light_object = b.object;
  ray.self.light_prim = b.prim;
  /* This segment ends at the lens. A shadow-only blocker is invisible here. */
  Intersection hit;
  return ray.tmax > 0 && !scene_intersect(kg, &ray, PATH_RAY_VISIBILITY_CAMERA, &hit);
}

ccl_device Spectrum lt_spectral_weight(KernelGlobals kg,
                                       const bool spectral,
                                       const float wavelength)
{
#ifdef __SPECTRAL__
  if (spectral) {
    return dispersion_throughput_weight(kg, wavelength);
  }
#endif
  return one_spectrum();
}

ccl_device bool point_record(Result &result, const size_t pixel, const Spectrum value)
{
  const float3 color = spectrum_to_rgb(value);
  if (!isfinite_safe(color)) {
    result.set_failure("non-finite point-source contribution");
    return false;
  }
  if (!is_zero(value)) {
    result.add(pixel, color);
  }
  return true;
}
ccl_device void project_surface(KernelGlobals kg,
                                IntegratorState state,
                                const LTBatch &batch,
                                const LTPath &light,
                                const LTVertex *vertices,
                                Result &result)
{
  if (light.light < 0 || !kernel_data_fetch(lights, light.light).use_caustics || light.count < 2 ||
      light.count - 1 > uint(kernel_data_fetch(lights, light.light).max_bounces))
  {
    result.set_failure(nullptr);
    return;
  }
  /* Only project a true delta prefix with at least one marked caster. */
  const bool delta_light = lt_point_source(&kernel_data_fetch(lights, light.light));
  bool caster = false;
  for (uint j = 0; j + 1 < light.count; ++j) {
    const LTVertex &v = vertices[j];
    if (!(v.label & LABEL_SINGULAR)) {
      result.set_failure(nullptr);
      return;
    }
    caster |= (delta_light || !j) &&
              (kernel_data_fetch(object_flag, v.object) & SD_OBJECT_CAUSTICS_CASTER) != 0;
  }
  if (!caster) {
    result.set_failure(nullptr);
    return;
  }
  const KernelCamera &cam = kernel_data.cam;
  const float3 lens = lt_lens_position(kg, batch, light.index);
  const Camera eye = pinhole(kg, batch, lens);
  uint rng = hash_uint3(batch.seed ^ 0x79dedea3u, batch.round, light.index);
  /* Preserve the projection RNG sequence when initializing the path. */
  (void)lcg_step_float3(&rng);
  path_state_init_integrator(kg, state, batch.round, rng, one_spectrum());
  INTEGRATOR_STATE_WRITE(state, path, render_pixel_index) = 0;

  /* Evaluate the receiver from the camera side. The stored incident
   * flux is per geometric area, while the Cycles BSDF evaluation includes its cosine. */
  for (uint k = 1; k < light.count && k + 1 <= batch.max_depth; ++k) {
    const LTVertex &v = vertices[k];
    if (!(v.label & LT_VERTEX_RECEIVER)) {
      continue;
    }
    if (k + 1 != light.count) {
      continue;
    }
    /* Keep the vertex in the FG grid: its reflected or transmitted view has
     * its own visibility mask. Only the direct splat requires a camera hit. */
    if (!(kernel_data_fetch(objects, v.object).visibility & PATH_RAY_VISIBILITY_CAMERA)) {
      continue;
    }
    Node node = {};
    node.p = v.position;
    node.n = v.normal;
    node.object = v.object;
    node.prim = v.prim;
    const float3 local = transform_point(&eye.world_to_camera, node.p);
    if (local.z <= cam.nearclip || local.z - cam.nearclip >= cam.cliplength) {
      continue;
    }
    const float2 raster = lt_raster(cam, eye, local);
    if (!(raster.x >= 0 && raster.x < cam.width && raster.y >= 0 && raster.y < cam.height)) {
      continue;
    }
    Ray incident = initial_ray(eye.time);
    float distance;
    incident.D = safe_normalize_len(node.p - eye.endpoint.p, &distance);
    incident.P = node.p;
    const double projection = ::fabs(dot(node.n, incident.D));
    const double cosine = dot(incident.D, eye.endpoint.n);
    const double incident_cos = ::fabs(dot(node.n, float3(v.incoming)));
    if (!(cosine > 0 && projection > 0 && incident_cos > 0 && distance > 0)) {
      continue;
    }
    if (dot(node.n, incident.D) > 0) {
      node.n = -node.n;
    }
    Spectrum transmission = one_spectrum();
    if (kernel_data.integrator.use_volumes) {
      Ray camera_ray = initial_ray(eye.time);
      camera_ray.P = eye.endpoint.p;
      camera_ray.D = incident.D;
      camera_ray.tmin = cam.nearclip / float(cosine);
      camera_ray.tmax = distance;
      camera_ray.self.object = node.object;
      camera_ray.self.prim = node.prim;
      Intersection obstacle = {};
      uint status = 0;
      if (lt_next_surface(kg,
                          state,
                          camera_ray,
                          PATH_RAY_VISIBILITY_CAMERA,
                          obstacle,
                          transmission,
                          status,
                          nullptr,
                          true))
      {
        continue;
      }
      if (status) {
        result.cache_miss = status == LT_PATH_CACHE_MISS;
        result.set_failure("unsupported volume on camera segment");
        return;
      }
    }
    else if (!visible(kg, node, eye.endpoint, eye)) {
      continue;
    }
    const float lambda = lt_wavelength(batch, light.index);
    const Intersection hit = {0.0f,
                              v.u,
                              v.v,
                              v.prim,
                              v.object,
                              (v.label & LT_VERTEX_MOTION_TRIANGLE) ? PRIMITIVE_MOTION_TRIANGLE :
                                                                      PRIMITIVE_TRIANGLE};
    ShaderData sd;
    sd.runtime_flag = 0;
    if (!lt_eval_surface(kg, state, &sd, &incident, &hit, lambda)) {
      result.cache_miss = lt_triangle(hit.type) && (sd.runtime_flag & SR_CACHE_MISS);
      result.set_failure("unsupported light-to-camera receiver");
      return;
    }
    const float scale = float(camera_pdf(cosine, eye.plane_area) * projection /
                              (distance * double(distance) * incident_cos));
    BsdfEval eval;
    float roughness;
    surface_shader_bsdf_eval(kg, state, &sd, v.incoming, &eval, 0, roughness);
    const Spectrum spectral_weight = lt_spectral_weight(kg, v.label & LT_VERTEX_SPECTRAL, lambda) *
                                     transmission;
    const Spectrum value = rgb_to_spectrum(float3(v.flux)) * bsdf_eval_sum(&eval) * scale *
                           spectral_weight;
    if ((result.lpe_routes || result.query) && !is_zero(value)) {
      result.write_projection_lpe(kg,
                                  size_t(raster.y) * size_t(cam.width) + size_t(raster.x),
                                  light,
                                  vertices,
                                  k,
                                  sd,
                                  eval,
                                  rgb_to_spectrum(float3(v.flux)) * scale * spectral_weight,
                                  INTEGRATOR_STATE(state, path, lpe_states));
    }
    if (!point_record(result, size_t(raster.y) * size_t(cam.width) + size_t(raster.x), value)) {
      return;
    }
  }

  result.set_failure(nullptr);
}

}  // namespace lt
