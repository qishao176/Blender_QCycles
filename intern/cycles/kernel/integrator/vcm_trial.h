/* SPDX-License-Identifier: Apache-2.0 */
#pragma once

/* Private 96x96 point-lamp validation only. The host ABI stays unchanged. */
CCL_NAMESPACE_BEGIN
namespace vcm_trial {

ccl_device_inline int mode(KernelGlobals kg)
{
  if (kernel_data.cam.width != 96 || kernel_data.cam.height != 96 ||
      kernel_data.integrator.num_lights != 1) {
    return 0;
  }
  const auto &lamp = kernel_data_fetch(lights, 0);
  if (lamp.type != LIGHT_POINT || lamp.spot.radius != 0 || lamp.use_rigid_motion) {
    return 0;
  }
  const int tag = int(object_pass_id(kg, lamp.object_id)) - 1920;
  return (tag >= 0 && tag < 4) || (tag >= 8 && tag < 12) ? tag : 0;
}

ccl_device_inline uint pixel(const VCMBatch &batch, const uint index)
{
  constexpr uint pixels = 96u * 96u;
  constexpr uint threshold = (0u - pixels) % pixels;
  uint retry = 0, h;
  do {
    h = hash_uint3(batch.seed ^ 0xda1039b5u, batch.round, retry++);
  } while (h < threshold);
  return (index + h % pixels) % pixels;
}

/* This imaginary patch is a direction proposal only. A static point lamp
 * underneath the real, slightly smaller mirror is required by the fixture. */
ccl_device_inline void propose(const VCMBatch &batch,
                               const VCMLightPath &path,
                               Ray &ray,
                               float &pdf)
{
  constexpr float x0 = -0.038f, y0 = -0.053f, w = 0.096f, h = 0.106f;
  const float dz = 2.0f - ray.P.z;
  if (!(dz > 0.0f)) {
    return;
  }
  const uint key = hash_uint3(batch.seed ^ 0x3af21d05u, batch.round, path.index);
  const bool patch = key < 0x80000000u;
  if (patch) {
    const float u = uint_to_float_excl(hash_uint4(batch.seed, batch.round, path.index, 0x718bda11u));
    const float v = uint_to_float_excl(hash_uint4(batch.seed, batch.round, path.index, 0xcac89b8fu));
    ray.D = normalize(make_float3(x0 + w*u - ray.P.x, y0 + h*v - ray.P.y, dz));
    const float g = batch.guide_light == path.light ? batch.guide_fraction : 0.0f;
    pdf = (1.0f - g) * M_1_2PI_F * 0.5f;
    if (g > 0.0f) {
      pdf += g * photon_gaussian_direction_pdf(batch.guide_target, batch.guide_sigma, ray.D);
    }
  }
  float rect_pdf = 0.0f;
  if (ray.D.z > 0.0f) {
    const float t = dz / ray.D.z;
    const float x = ray.P.x + t*ray.D.x;
    const float y = ray.P.y + t*ray.D.y;
    /* A point generated on the rectangle is inside even if the inverse
     * projection rounds just beyond its last representable coordinate. */
    if (patch || (x >= x0 && x <= x0+w && y >= y0 && y <= y0+h)) {
      rect_pdf = t*t / (w*h*ray.D.z);
    }
  }
  pdf = 0.5f * (pdf + rect_pdf);
}
}  // namespace vcm_trial
CCL_NAMESPACE_END
