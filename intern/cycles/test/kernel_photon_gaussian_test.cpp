/* SPDX-FileCopyrightText: 2026 Blender Foundation
 * SPDX-License-Identifier: Apache-2.0 */
#ifdef PHOTON_GAUSSIAN_STANDALONE
#  define CCL_NAMESPACE_BEGIN namespace ccl {
#  define CCL_NAMESPACE_END }
#endif
#include "integrator/photon_guiding.h"
#include "kernel/sample/lcg.h"
#include "kernel/sample/photon_gaussian.h"
#include <cmath>
#include <cstdio>
#include <stdexcept>
#ifndef PHOTON_GAUSSIAN_STANDALONE
#  include "testing/testing.h"
#endif
CCL_NAMESPACE_BEGIN
static void test_photon_gaussian()
{
  KernelPhotonGuide model[2 * PHOTON_GUIDE_COMPONENTS];
  KernelPhotonGuideStatistics stats[2 * PHOTON_GUIDE_COMPONENTS] = {};
  photon_guiding_initialize(model, 2);
  stats[0].position_weight = make_float4(.3f, .4f, 0, 1);
  stats[0].second_count = make_float4(.25f, 1, 0, 0);
  if (photon_guiding_update(model, stats, 2) || stats[0].second_count.y != 1) {
    throw std::runtime_error("Sparse feedback was discarded before training");
  }
  const int other_light = PHOTON_GUIDE_COMPONENTS;
  stats[other_light] = stats[0];
  stats[0].position_weight *= 16;
  stats[0].second_count *= 16;
  if (!photon_guiding_update(model, stats, 2))
    throw std::runtime_error("Model did not train");
  float mixture_sum = 0;
  for (int i = 0; i < PHOTON_GUIDE_COMPONENTS; ++i) {
    mixture_sum += model[i].weight.x;
    if (!isfinite_safe(model[i].mean_sigma) || !(model[i].mean_sigma.w > 0) ||
        stats[i].position_weight.w != 0 || !(model[i].weight.x > 0))
    {
      throw std::runtime_error("Invalid model or stale consumed statistics");
    }
  }
  if (std::fabs(mixture_sum - 1) > 1e-6)
    throw std::runtime_error("Mixture weights do not sum to one");
  if (model[0].weight.y != 1 || model[other_light].weight.y != 0 ||
      stats[other_light].second_count.y != 1) {
    throw std::runtime_error("Training one light changed the sparse light's proposal or feedback");
  }
  stats[other_light].position_weight *= 16;
  stats[other_light].second_count *= 16;
  if (!photon_guiding_update(model, stats, 2) || model[other_light].weight.y != 1 ||
      model[0].weight.y != 1) {
    throw std::runtime_error("Per-light proposals did not activate independently");
  }
  photon_guiding_initialize(model, 2);
  if (model[0].weight.y != 0 || model[other_light].weight.y != 0) {
    throw std::runtime_error("Restarting the guide retained a trained proposal");
  }
  const int n = 200000;
  for (float d : {0.0f, .1f, 1.0f, 3.0f, 10.0f, 30.0f}) {
    double integral = 0.0, expected_cosine = 0.0;
    const float3 delta = make_float3(0, 0, d);
    for (int i = 0; i < n; ++i) {
      const float z = -1.0f + 2.0f * (i + .5f) / n;
      const float p = photon_gaussian_direction_pdf(delta, 1, make_float3(sqrtf(1 - z * z), 0, z));
      if (!isfinite_safe(p) || p < 0)
        throw std::runtime_error("Invalid directional PDF");
      integral += p * (4.0 * 3.14159265358979323846 / n);
      expected_cosine += p * z * (4.0 * 3.14159265358979323846 / n);
    }
    if (std::fabs(integral - 1.0) > .0001)
      throw std::runtime_error("Directional PDF is not normalized");
    uint rng = 73517;
    double sampled_cosine = 0.0;
    for (int i = 0; i < n; ++i) {
      const float3 r = lcg_step_float3(&rng);
      const float3 p = photon_gaussian_sample(make_float4(r, lcg_step_float(&rng))) + delta;
      sampled_cosine += normalize(p).z / n;
    }
    if (std::fabs(sampled_cosine - expected_cosine) > .008)
      throw std::runtime_error("Sample/PDF mismatch");
    printf("d=%g integral=%.9f cosine error=%.8f\n",
           d,
           integral,
           std::fabs(sampled_cosine - expected_cosine));
  }
  double plane_integral = 0.0;
  for (int i = 0; i < n; ++i) {
    const float r = 12.0f * (i + .5f) / n;
    plane_integral += photon_gaussian_plane_pdf(make_float3(r, 0, 8), 1.5f, make_float3(0, 0, 1)) *
                      2.0 * 3.14159265358979323846 * r * (12.0 / n);
  }
  if (std::fabs(plane_integral - 1.0) > 1e-5)
    throw std::runtime_error("Plane PDF is not normalized");
}
#ifndef PHOTON_GAUSSIAN_STANDALONE
TEST(photon_gaussian, sampling_matches_normalized_pdf)
{
  EXPECT_NO_THROW(test_photon_gaussian());
}
#endif
CCL_NAMESPACE_END
#ifdef PHOTON_GAUSSIAN_STANDALONE
int main()
{
  try {
    ccl::test_photon_gaussian();
    puts("PASS Gaussian directional/plane PDFs and sampling");
    return 0;
  }
  catch (const std::exception &e) {
    fprintf(stderr, "%s\n", e.what());
    return 1;
  }
}
#endif
