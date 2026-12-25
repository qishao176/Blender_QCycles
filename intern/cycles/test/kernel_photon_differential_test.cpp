/* SPDX-FileCopyrightText: 2026 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#ifdef PHOTON_DIFFERENTIAL_STANDALONE
#  define CCL_NAMESPACE_BEGIN namespace ccl {
#  define CCL_NAMESPACE_END }
#endif

#include "kernel/integrator/photon_differential.h"

#include <cstdio>
#include <stdexcept>

#ifndef PHOTON_DIFFERENTIAL_STANDALONE
#  include "testing/testing.h"
#endif

CCL_NAMESPACE_BEGIN

static void require_photon(const bool condition, const char *message)
{
  if (!condition) {
    throw std::runtime_error(message);
  }
}

/* Independent finite ray perturbations through an analytic unit sphere, followed by
 * intersection with a receiver plane. No differential helper is used for this reference. */
static float3 sphere_receiver(const float3 origin,
                              const float3 direction,
                              const bool transmit,
                              const float eta)
{
  const float b = dot(origin, direction);
  const float t = -b - sqrtf(b * b - dot(origin, origin) + 1.0f);
  const float3 P = origin + t * direction;
  const float3 N = normalize(P);
  const float c = -dot(N, direction);
  const float r = 1.0f / eta;
  const float3 outgoing = transmit ?
                              r * direction + (r * c - sqrtf(1.0f - r * r * (1 - c * c))) * N :
                              direction + 2.0f * c * N;
  const float z = transmit ? -2.0f : 4.0f;
  return P + ((z - P.z) / outgoing.z) * outgoing;
}

static void test_photon_derivatives()
{
  const float3 origin = make_float3(0.2f, 0.15f, 3.0f);
  const float3 D = normalize(make_float3(0.04f, -0.02f, -1.0f));
  for (const bool parallel : {false, true}) {
    for (const bool transmit : {false, true}) {
      const float eta = 1.5f;
      PhotonDifferential beam = photon_differential_init(D, 0.001f, parallel);
      const PhotonDifferential initial = beam;
      const float b = dot(origin, D);
      const float t = -b - sqrtf(b * b - dot(origin, origin) + 1.0f);
      const float3 P = origin + t * D, N = normalize(P);
      photon_differential_transfer(&beam, D, N, t);
      float3 dN[4];
      for (int i = 0; i < 4; ++i) {
        dN[i] = beam.dP[i] - N * dot(N, beam.dP[i]);
      }
      const float c = -dot(N, D), r = 1.0f / eta;
      const float3 outgoing = transmit ? r * D + (r * c - sqrtf(1 - r * r * (1 - c * c))) * N :
                                         D + 2 * c * N;
      photon_differential_scatter(&beam, D, N, dN, outgoing, transmit, eta);
      const float z = transmit ? -2.0f : 4.0f;
      photon_differential_transfer(&beam, outgoing, make_float3(0, 0, 1), (z - P.z) / outgoing.z);
      require_photon(beam.valid, "smooth sphere differential must be valid");
      for (int i = 0; i < 4; ++i) {
        const float h = 0.01f;
        const float3 a = sphere_receiver(
            origin + h * initial.dP[i], normalize(D + h * initial.dD[i]), transmit, eta);
        const float3 b = sphere_receiver(
            origin - h * initial.dP[i], normalize(D - h * initial.dD[i]), transmit, eta);
        require_photon(len((a - b) / (2 * h) - beam.dP[i]) < 0.0002f,
                       "differential disagrees with independently traced neighboring rays");
      }
    }
  }
}

static void test_photon_kernel()
{
  const float3 N = make_float3(0, 0, 1);
  float3 U, V;
  make_orthonormals(N, &U, &V);
  for (int mode = 0; mode < 4; ++mode) {
    PhotonDifferential beam = photon_differential_init(N, 1.0f, true);
    beam.dP[0] = (mode == 0 ? 0.6f : 4.0f) * U + 0.2f * V;
    beam.dP[1] = mode == 2 ? zero_float3() : 0.15f * V;
    beam.valid = mode != 3;
    const float4 Q = photon_differential_footprint(beam, N, 0.08f, 1.0f);
    double integral = 0;
    constexpr int side = 1000;
    for (int y = 0; y < side; ++y) {
      for (int x = 0; x < side; ++x) {
        const float u = 2.0f * (x + 0.5f) / side - 1.0f;
        const float v = 2.0f * (y + 0.5f) / side - 1.0f;
        const float q = Q.x * u * u + 2 * Q.y * u * v + Q.z * v * v;
        integral += Q.w * max(1 - q, 0.0f) * (4.0 / (side * side));
      }
    }
    require_photon(std::fabs(integral - 1.0) < 0.002,
                   "ellipse kernel must conserve flux after clamping or fallback");
  }
  PhotonDifferential grazing = photon_differential_init(make_float3(1, 0, 0), 1, false);
  photon_differential_transfer(&grazing, make_float3(1, 0, 0), N, 1);
  require_photon(!grazing.valid, "grazing singularities must invalidate the derivative");
}

/* Independent covariance of six perturbations transported along a flat ray:
 * this checks that recompression keeps position/direction correlation and that
 * a later rough event does not erase the spread of an earlier glass interface. */
static void test_rough_spread()
{
  const float3 D = make_float3(0, 0, 1), X = make_float3(1, 0, 0), Y = make_float3(0, 1, 0);
  PhotonDifferential beam = photon_differential_init(D, 0.01f, true);
  beam.dP[0] = 0.1f * X;
  beam.dP[1] = 0.2f * Y;
  beam.dD[0] = 0.03f * X;
  beam.dD[1] = -0.02f * Y;
  const float3 first[2] = {0.04f * X, 0.06f * Y};
  photon_differential_add_spread(&beam, D, D, first);
  photon_differential_transfer(&beam, D, D, 3);
  const float3 second[2] = {0.05f * X, 0.02f * Y};
  photon_differential_add_spread(&beam, D, D, second);
  photon_differential_transfer(&beam, D, D, 2);
  float xx = 0, yy = 0, xy = 0;
  for (int i = 0; i < 4; ++i) {
    xx += sqr(beam.dP[i].x);
    yy += sqr(beam.dP[i].y);
    xy += beam.dP[i].x * beam.dP[i].y;
  }
  require_photon(beam.valid && beam.rough, "rough beam lost its validity");
  require_photon(fabsf(xx - 0.1125f) < 1e-6f && fabsf(yy - 0.1016f) < 1e-6f && fabsf(xy) < 1e-6f,
                 "rough covariance lost flux geometry or cross correlation");
  const float4 Q = photon_differential_footprint(beam, D, .01f, 1);
  require_photon(fabsf(Q.w - 2 * M_1_PI_F / sqrtf(xx * yy)) < 1e-5f,
                 "rough footprint normalization does not use total area");
}

#ifndef PHOTON_DIFFERENTIAL_STANDALONE
TEST(photon_differential, rough_covariance_transport)
{
  EXPECT_NO_THROW(test_rough_spread());
}
TEST(photon_differential, curved_reflection_and_refraction)
{
  EXPECT_NO_THROW(test_photon_derivatives());
}
TEST(photon_differential, normalized_bounded_ellipses)
{
  EXPECT_NO_THROW(test_photon_kernel());
}
#endif

CCL_NAMESPACE_END

#ifdef PHOTON_DIFFERENTIAL_STANDALONE
int main()
{
  try {
    ccl::test_photon_derivatives();
    ccl::test_photon_kernel();
    ccl::test_rough_spread();
    std::puts("PASS photon differentials: finite ray references, kernel flux, bounds, grazing");
    return 0;
  }
  catch (const std::exception &e) {
    std::fprintf(stderr, "%s\n", e.what());
    return 1;
  }
}
#endif
