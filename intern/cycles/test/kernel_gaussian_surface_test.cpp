/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#ifdef GAUSSIAN_SURFACE_STANDALONE
#  define CCL_NAMESPACE_BEGIN namespace ccl {
#  define CCL_NAMESPACE_END }
#else
#  include "testing/testing.h"
#endif

#include "kernel/sample/gaussian_surface.h"
#include "kernel/sample/photon_spectrum.h"

#include <cmath>
#include <cstdio>
#include <initializer_list>
#include <limits>
#include <stdexcept>

CCL_NAMESPACE_BEGIN

static void check_gaussian_wavelength()
{
  const float nan = std::numeric_limits<float>::quiet_NaN();
  const float inf = std::numeric_limits<float>::infinity();
  const float lo = WAVELENGTH_CIE_MIN;
  const float hi = WAVELENGTH_CIE_MAX;
  if (!gaussian_surface_visible_wavelength(lo, 1.0f) ||
      !gaussian_surface_visible_wavelength(std::nextafter(hi, lo), 1.0f))
  {
    throw std::runtime_error("Lost visible endpoint interval");
  }
  for (const float w : {std::nextafter(lo, 0.0f), hi, std::nextafter(hi, inf), -inf, inf, nan}) {
    if (gaussian_surface_visible_wavelength(w, 1.0f)) {
      throw std::runtime_error("Out-of-table photon admitted");
    }
  }
  for (const float pdf : {-1.0f, 0.0f, inf, -inf, nan}) {
    if (gaussian_surface_visible_wavelength(0.55f, pdf)) {
      throw std::runtime_error("Invalid wavelength PDF admitted");
    }
  }
  float lambda, pdf;
  /* The real render fixture uses the inclusive legacy sampler with automatic
   * blue noise. Ensure its deterministic endpoint has not silently changed. */
  const uint seed = hash_uint(31997204u);
  const float endpoint = hash_uint2_to_float(hash_uint2(0u, seed), 0xa54ff53au);
  if (endpoint != 1.0f ||
      gaussian_surface_sample_wavelength(
          endpoint, photon_group_wavelength_random(endpoint, 0u, 1u), &lambda, &pdf))
  {
    throw std::runtime_error("The legacy endpoint fixture no longer exercises rejection");
  }
  for (const float jitter : {-0.25f, 1.0f, 1.25f, -inf, inf, nan}) {
    const float u = photon_group_wavelength_random(jitter, 4, 8);
    if (gaussian_surface_sample_wavelength(jitter, u, &lambda, &pdf) ||
        gaussian_surface_sample_wavelength(0.5f, jitter, &lambda, &pdf))
    {
      throw std::runtime_error("Invalid random draw clamped into visible range");
    }
  }
  for (const uint groups : {1u, 2u, 4u, PHOTON_WAVELENGTH_GROUPS}) {
    for (uint round = 0; round < 65536; ++round) {
      const float jitter = photon_caustics_wavelength_random(round, 31u);
      for (uint g = 0; g < groups; ++g) {
        const float u = photon_group_wavelength_random(jitter, g, groups);
        if (!gaussian_surface_sample_wavelength(jitter, u, &lambda, &pdf) ||
            photon_camera_wavelength_group(u, groups) != g ||
            !gaussian_surface_visible_wavelength(lambda, pdf))
        {
          throw std::runtime_error("Valid photon and camera groups diverged");
        }
      }
    }
  }
}

/* Compare both visitation orders to a double-precision, two-pass reference.
 * Center tangent scatter on the neighbors, but measure height from the fixed
 * photon. Offsetting the entire sample ensures those conventions differ. */
static void check_gaussian_weighted_moments()
{
  struct Observation {
    float x, y, z, w;
  };
  constexpr Observation samples[] = {
      {0.42f, -0.19f, 0.010f, 0.93f},
      {0.15f, -0.24f, 0.029f, 0.38f},
      {0.52f, 0.16f, 0.022f, 0.19f},
      {0.31f, -0.21f, -0.006f, 0.78f},
      {0.04f, -0.53f, 0.017f, 0.22f},
      {0.67f, 0.02f, 0.031f, 0.09f},
  };
  constexpr int count = int(sizeof(samples) / sizeof(samples[0]));
  double w = 0, w2 = 0, x = 0, y = 0, height2 = 0;
  for (const Observation &p : samples) {
    const double weight = p.w;
    w += weight;
    w2 += weight * weight;
    x += weight * p.x;
    y += weight * p.y;
    height2 += weight * p.z * p.z;
  }
  x /= w;
  y /= w;
  double xx = 0, xy = 0, yy = 0;
  for (const Observation &p : samples) {
    xx += p.w * (p.x - x) * (p.x - x);
    xy += p.w * (p.x - x) * (p.y - y);
    yy += p.w * (p.y - y) * (p.y - y);
  }
  const auto check = [](float actual, double expected) {
    if (!(std::abs(double(actual) - expected) <= 2e-6 * std::abs(expected))) {
      throw std::runtime_error("Incremental Gaussian fit differs from weighted moments");
    }
  };
  for (const bool reverse : {false, true}) {
    GaussianSurfaceMoments m = {};
    for (int i = 0; i < count; ++i) {
      const Observation &p = samples[reverse ? count - 1 - i : i];
      gaussian_surface_update(&m, make_float2(p.x, p.y), p.z, p.w);
    }
    check(m.weight, w);
    check(m.weight2, w2);
    check(m.centroid.x, x);
    check(m.centroid.y, y);
    check(m.scatter.x, xx);
    check(m.scatter.y, xy);
    check(m.scatter.z, yy);
    check(m.height2, height2);
    const GaussianSurfaceFit fit = gaussian_surface_fit(&m, 0.05f, 1.0f, 16.0f);
    check(fit.effective_count, 1.0 + w * w / w2);
    check(fit.confidence, (w * w / w2 - 1.0) / 15.0);
  }
}

static void check_gaussian_surface()
{
  GaussianSurfaceMoments m = {};
  const auto require = [](bool condition, const char *message) {
    if (!condition) {
      throw std::runtime_error(message);
    }
  };
  const uint3 tri = make_uint3(5, 6, 7);
  require(gaussian_surface_shared_edge(tri, make_uint3(6, 5, 9)) &&
              gaussian_surface_shared_edge(tri, make_uint3(8, 7, 6)) &&
              gaussian_surface_shared_edge(tri, make_uint3(5, 9, 7)) &&
              !gaussian_surface_shared_edge(tri, make_uint3(5, 8, 9)) &&
              !gaussian_surface_shared_edge(tri, make_uint3(8, 9, 10)),
          "Shared-edge test crossed a sheet boundary or rejected adjacent triangles");
  for (int i = 0; i < 32; ++i) {
    const auto fit = gaussian_surface_fit(&m, 1.0f, 1.0f, 16.0f);
    if (i < 2) {
      require(fit.confidence == 0 && fit.condition == 64, "Unreliable pilot has no fallback");
    }
    /* Offset, rotated, highly anisotropic band of observations. */
    const float x = (float(i) - 15.5f) * 0.02f;
    const float y = (i % 2 == 0) ? -0.012f : 0.012f;
    gaussian_surface_update(&m, make_float2(x + y + 0.3f, x - y - 0.3f), 0.0f, 1.0f);
  }
  require(fabsf(m.centroid.x - 0.3f) < 1e-6f && fabsf(m.centroid.y + 0.3f) < 1e-6f,
          "Incremental centroid lost data");
  const GaussianSurfaceFit fit = gaussian_surface_fit(&m, 1.0f, 1.0f, 16.0f);
  const float4 Q = fit.precision;
  require(fit.confidence == 1.0f && fit.effective_count == 33.0f, "Wrong confidence or count");
  require(Q.x > 0 && Q.x * Q.z > Q.y * Q.y && Q.w > 0 && fit.condition <= 1024.01f,
          "Precision is not positive definite or is ill-conditioned");
  require(gaussian_surface_anisotropy(Q) > 6.0f, "Tangent anisotropy lost");
  const auto evaluate = [&](float x, float y, float z) {
    return gaussian_surface_kernel(Q, fit.normalization, make_float3(x, y, z));
  };
  require(evaluate(0.15f, 0.15f, 0.0f) > 0.0f && evaluate(0.15f, -0.15f, 0.0f) == 0.0f,
          "Rotated covariance lost its principal direction");
  require(evaluate(0, 0, 0.04f) == 0.0f && evaluate(0, 0, 0.005f) < evaluate(0, 0, 0),
          "Normal distance does not participate in 3D support");
  const auto radial = [](float q) {
    return gaussian_surface_kernel(make_float4(q, 0.0f, 1.0f, 1.0f), 1.0f, make_float3(1, 0, 0));
  };
  const float inside = radial(std::nextafter(9.0f, 0.0f));
  require(fabsf(radial(8.0f) - expf(-4.0f)) < 1e-7f &&
              fabsf(radial(8.5f) - 0.5f * expf(-4.25f)) < 1e-7f && inside > 0.0f &&
              inside < 2e-8f && radial(9.0f) == 0.0f && radial(9.5f) == 0.0f,
          "Surface kernel has a discontinuous cutoff");
  constexpr int steps = 1024;
  constexpr float spacing = 2.0f / steps;
  double integral = 0.0;
  for (int y = 0; y < steps; ++y) {
    for (int x = 0; x < steps; ++x) {
      integral += evaluate((x + 0.5f) * spacing - 1, (y + 0.5f) * spacing - 1, 0);
    }
  }
  require(std::abs(integral * spacing * spacing - 1.0) < 0.0003,
          "Truncated surface density does not preserve flux");
  const GaussianSurfaceFit scaled = gaussian_surface_fit(&m, 0.5f, 1.0f, 16.0f);
  require(fabsf(scaled.normalization / fit.normalization - 4.0f) < 1e-5f,
          "Density is not inverse area");
  m.scatter.z = std::numeric_limits<float>::quiet_NaN();
  const GaussianSurfaceFit bad = gaussian_surface_fit(&m, 0.5f, 1.0f, 16.0f);
  require(bad.confidence == 0.0f && isfinite_safe(bad.precision) && bad.normalization > 0.0f,
          "Invalid covariance escaped regularization");
}

#ifndef GAUSSIAN_SURFACE_STANDALONE
TEST(gaussian_surface, visible_wavelength_and_pdf)
{
  EXPECT_NO_THROW(check_gaussian_wavelength());
}

TEST(gaussian_surface, weighted_incremental_moments)
{
  EXPECT_NO_THROW(check_gaussian_weighted_moments());
}

TEST(gaussian_surface, covariance_and_surface_integral)
{
  EXPECT_NO_THROW(check_gaussian_surface());
}
#endif

CCL_NAMESPACE_END

#ifdef GAUSSIAN_SURFACE_STANDALONE
int main()
{
  try {
    ccl::check_gaussian_wavelength();
    puts("PASS CIE wavelengths, invalid jitter/PDF rejection and 983040 grouped samples");
    ccl::check_gaussian_weighted_moments();
    puts("PASS weighted Gaussian moments in both visitation orders");
    ccl::check_gaussian_surface();
    puts("PASS Gaussian surface covariance, 3D support, fallback and area integral");
    return 0;
  }
  catch (const std::exception &e) {
    fprintf(stderr, "%s\n", e.what());
    return 1;
  }
}
#endif
