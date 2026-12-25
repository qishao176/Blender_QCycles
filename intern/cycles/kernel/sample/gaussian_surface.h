/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "kernel/sample/wavelength.h"
#include "util/math.h"

CCL_NAMESPACE_BEGIN

/* The last CIE row is the zero-valued upper endpoint of the last interpolation
 * interval. Do not create mass there by clamping a sample into the table. */
ccl_device_inline bool gaussian_surface_visible_wavelength(const float wavelength, const float pdf)
{
  return isfinite_safe(wavelength) && wavelength >= WAVELENGTH_CIE_MIN &&
         wavelength < WAVELENGTH_CIE_MAX && isfinite_safe(pdf) && pdf > 0.0f;
}

/* Check the original jitter as well as the stratum quantile. The open upper
 * endpoint in photon_group_wavelength_random can otherwise hide invalid input. */
ccl_device_inline bool gaussian_surface_sample_wavelength(const float jitter,
                                                          const float u,
                                                          ccl_private float *wavelength,
                                                          ccl_private float *pdf)
{
  if (!isfinite_safe(jitter) || !(jitter >= 0.0f && jitter < 1.0f) || !isfinite_safe(u) ||
      !(u >= 0.0f && u < 1.0f))
  {
    return false;
  }
  *wavelength = sample_wavelength_unclamped(u, pdf);
  return gaussian_surface_visible_wavelength(*wavelength, *pdf);
}

/* A vertex contact alone cannot establish a common sheet. Compare vertex
 * indices after checking object identity. Triangles have distinct corners. */
ccl_device_inline bool gaussian_surface_shared_edge(const uint3 a, const uint3 b)
{
  const bool x = a.x == b.x || a.x == b.y || a.x == b.z;
  const bool y = a.y == b.x || a.y == b.y || a.y == b.z;
  const bool z = a.z == b.x || a.z == b.y || a.z == b.z;
  return (x && y) || (x && z) || (y && z);
}

/* Statistics live in the tangent frame of a fixed photon, in units of the pilot
 * support. The running centroid estimates shape only. It never moves the source. */
struct GaussianSurfaceMoments {
  float2 centroid;
  float3 scatter; /* uu, uv, vv */
  float height2;
  float weight;
  float weight2;
};

ccl_device_inline void gaussian_surface_update(ccl_private GaussianSurfaceMoments *m,
                                               const float2 p,
                                               const float height,
                                               const float weight)
{
  /* Weighted Welford update. Accumulating centered moments is important at a
   * one-sided caustic edge, where uncentered moments overestimate the width. */
  const float2 d = p - m->centroid;
  const float total = m->weight + weight;
  const float f = weight / total;
  m->centroid += d * f;
  m->scatter += make_float3(d.x * d.x, d.x * d.y, d.y * d.y) * (f * m->weight);
  m->height2 += weight * height * height;
  m->weight = total;
  m->weight2 += weight * weight;
}

struct GaussianSurfaceFit {
  float4 precision;
  float normalization;
  float confidence;
  float effective_count;
  float condition;
};

/* A 3D normal distribution conditioned on its center tangent plane has a 2D
 * area density. Tapering the last unit of squared distance linearly to zero
 * retains 1 - 2 * (exp(-4) - exp(-4.5)) of the mass on that plane.
 * Never use the volume determinant to scale incident flux per square meter. */
ccl_device_inline float gaussian_surface_normalization(const float major, const float minor)
{
  return (M_1_2PI_F / 0.9855867152990162f) / (major * minor);
}

ccl_device_inline GaussianSurfaceFit gaussian_surface_prior(const float support)
{
  const float sigma = support / 3.0f;
  const float inv = 1.0f / sqr(sigma);
  /* A lone evidence point still carries its full flux. It does not establish a
   * preferred tangent axis or a reliable density. Keep a thin normal dimension. */
  return {make_float4(inv, 0.0f, inv, 64.0f * inv),
          gaussian_surface_normalization(sigma, sigma),
          0.0f,
          1.0f,
          64.0f};
}

ccl_device_inline GaussianSurfaceFit
gaussian_surface_fit(const ccl_private GaussianSurfaceMoments *m,
                     const float support,
                     const float pilot_fraction,
                     const float target)
{
  if (!(m->weight > 0.0f && m->weight2 > 0.0f) || !isfinite_safe(m->scatter) ||
      !isfinite_safe(m->height2))
  {
    return gaussian_surface_prior(support);
  }
  const float effective = sqr(m->weight) / m->weight2;
  const float3 c = m->scatter / m->weight;
  const float trace = c.x + c.z;
  if (!(trace > 1e-12f && effective > 1.0f) || !isfinite_safe(effective)) {
    return gaussian_surface_prior(support);
  }

  /* Closed form eigen-decomposition of the two tangent dimensions. The third
   * axis follows the geometric normal, with its own measured height variance. */
  const float gap = sqrtf(sqr(c.x - c.z) + 4.0f * sqr(c.y));
  const float lambda_max = 0.5f * (trace + gap);
  const float lambda_min = max(0.0f, 0.5f * (trace - gap));
  const float confidence = saturatef((effective - 1.0f) / max(3.0f, target - 1.0f));
  /* The radial pilot (1-r^2)^2 has mean 1/3 in a unit disk. Use the inferred
   * spacing for the area, the eigensystem for the shape, and shrink uncertain
   * fits towards an isotropic tangent prior. This never attenuates tau. */
  const float radius = pilot_fraction * sqrtf(target / max(1.0f, 3.0f * m->weight));
  const float ratio = mix(1.0f, sqrtf(lambda_min / lambda_max), confidence);
  const float min_sigma = support / 96.0f;
  const float max_sigma = support / 3.0f;
  const float major = clamp(max_sigma * radius / sqrtf(max(0.125f, ratio)), min_sigma, max_sigma);
  const float minor = max(min_sigma, major * max(0.125f, ratio));
  const float height = support * sqrtf(m->height2 / m->weight);
  const float normal = clamp(height, max(major / 32.0f, minor / 8.0f), minor * 0.5f);
  const float condition = sqr(major / normal);
  if (!isfinite_safe(condition) || condition > 1024.01f || !(normal > 0.0f)) {
    return gaussian_surface_prior(support);
  }
  const float a = 1.0f / sqr(major);
  const float b = 1.0f / sqr(minor);
  const float middle = 0.5f * (a + b);
  const float k = gap > 1e-10f * trace ? 0.5f * (a - b) / gap : 0.0f;
  const float4 Q = make_float4(
      middle + k * (c.x - c.z), 2.0f * k * c.y, middle - k * (c.x - c.z), 1.0f / sqr(normal));
  const float scale = gaussian_surface_normalization(major, minor);
  if (!isfinite_safe(Q) || !isfinite_safe(scale) || !(Q.x > 0.0f && Q.w > 0.0f) ||
      !(Q.z > Q.y * (Q.y / Q.x)))
  {
    return gaussian_surface_prior(support);
  }
  return {Q, scale, confidence, effective + 1.0f, condition};
}

ccl_device_inline float gaussian_surface_mahalanobis_squared(const float4 Q, const float3 delta)
{
  return delta.x * (delta.x * Q.x + 2.0f * delta.y * Q.y) + sqr(delta.y) * Q.z +
         sqr(delta.z) * Q.w;
}

ccl_device_inline float gaussian_surface_kernel(const float4 Q,
                                                const float normalization,
                                                const float3 delta)
{
  const float q = gaussian_surface_mahalanobis_squared(Q, delta);
  /* A hard cutoff would turn roundoff in the fitted covariance into a finite flux jump. */
  return (q >= 0.0f && q < 9.0f) ? normalization * expf(-0.5f * q) * min(1.0f, 9.0f - q) : 0.0f;
}

/* In-plane axis ratio distinguishes fitted anisotropy from normal thickness. */
ccl_device_inline float gaussian_surface_anisotropy(const float4 Q)
{
  const float trace = Q.x + Q.z;
  const float gap = sqrtf(sqr((Q.x - Q.z) / trace) + sqr(2.0f * Q.y / trace));
  return sqrtf((1.0f + gap) / max(1e-6f, 1.0f - gap));
}

CCL_NAMESPACE_END
