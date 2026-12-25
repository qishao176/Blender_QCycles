/* SPDX-FileCopyrightText: 2026 Blender Foundation
 * SPDX-License-Identifier: Apache-2.0 */
#ifdef PHOTON_AREA_STANDALONE
#  define CCL_NAMESPACE_BEGIN namespace ccl {
#  define CCL_NAMESPACE_END }
#endif
#include "integrator/photon_guiding.h"
#include "kernel/sample/lcg.h"
#include "kernel/sample/photon_area.h"
#include <cmath>
#include <cstdio>
#include <stdexcept>
#ifndef PHOTON_AREA_STANDALONE
#  include "testing/testing.h"
#endif
CCL_NAMESPACE_BEGIN
static void test_photon_area()
{
  float cdf[PHOTON_AREA_GUIDE_CELLS];
  float4 stats[PHOTON_AREA_GUIDE_CELLS] = {};
  photon_area_guiding_initialize(cdf, 1);
  if (photon_area_guiding_update(cdf, stats, 1))
    throw std::runtime_error("Empty map trained a distribution");
  for (int epoch = 0; epoch < 8; ++epoch) {
    for (int i = 0; i < PHOTON_AREA_GUIDE_CELLS; ++i) {
      const float emission = i < 4 ? 100 : 1;
      stats[i] = make_float4(emission, 16, i < 16 ? emission : 0, i < 16 ? 16 : 0);
    }
    if (!photon_area_guiding_update(cdf, stats, 1))
      throw std::runtime_error("Area distribution did not train");
    for (int i = 0; i < PHOTON_AREA_GUIDE_CELLS; ++i) {
      const float mass = cdf[i] - (i ? cdf[i - 1] : 0);
      if (mass < .25f / PHOTON_AREA_GUIDE_CELLS - 1e-7f || !isfinite_safe(mass))
        throw std::runtime_error("Lost uniform exploration support");
      if (stats[i].x != 0 || stats[i].z != 0)
        throw std::runtime_error("Consumed statistics were not reset");
    }
  }
  constexpr int count = 1000000;
  uint rng = 31871;
  double integral = 0, x_integral = 0, texture_integral = 0;
  for (int i = 0; i < count; ++i) {
    const float3 random = lcg_step_float3(&rng);
    uint cell;
    float pdf;
    const float2 uv = photon_area_sample(cdf, make_float2(random), &cell, &pdf);
    if (!(uv.x >= 0 && uv.x <= 1 && uv.y >= 0 && uv.y <= 1 && pdf > 0) ||
        cell >= PHOTON_AREA_GUIDE_CELLS)
      throw std::runtime_error("Invalid area sample");
    integral += 1.0 / (pdf * count);
    x_integral += uv.x / (pdf * count);
    texture_integral += (1.0 + (uv.x < .25f && uv.y < .25f ? 4.0 : 0.0)) / (pdf * count);
  }
  if (std::fabs(integral - 1) > .006 || std::fabs(x_integral - .5) > .004 ||
      std::fabs(texture_integral - 1.25) > .008)
    throw std::runtime_error("Area sample/PDF or texture energy mismatch");
  printf("area integral %.8f, x moment %.8f, texture integral %.8f\n",
         integral,
         x_integral,
         texture_integral);
}
#ifndef PHOTON_AREA_STANDALONE
TEST(kernel_photon_area, SamplingAndTraining)
{
  test_photon_area();
}
#endif
CCL_NAMESPACE_END
#ifdef PHOTON_AREA_STANDALONE
int main()
{
  ccl::test_photon_area();
}
#endif
