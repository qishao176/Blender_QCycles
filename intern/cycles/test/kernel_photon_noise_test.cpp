/* SPDX-FileCopyrightText: 2026 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#ifdef PHOTON_NOISE_STANDALONE
#  define CCL_NAMESPACE_BEGIN namespace ccl {
#  define CCL_NAMESPACE_END }
#endif

#include "kernel/sample/photon_noise.h"
#include "util/math.h"
#include <cmath>
#include <cstdio>
#include <stdexcept>

#ifndef PHOTON_NOISE_STANDALONE
#  include "testing/testing.h"
#endif

CCL_NAMESPACE_BEGIN
static void test_photon_noise_energy()
{
  for (const float strength : {0.0f, 0.001f, 0.25f, 1.0f, 2.0f, 100.0f}) {
    for (const float value : {0.0f, 0.01f, 0.13f, 0.5f, 0.93f, 1.0f}) {
      double sum = 0;
      const int count = 131072;
      for (int i = 0; i < count; ++i) {
        const float w = photon_noise_quantize(value, strength, (i + 0.5f) / count);
        if (!isfinite_safe(w) || w < 0)
          throw std::runtime_error("Invalid noisy kernel weight");
        if (strength == 0 && w != value)
          throw std::runtime_error("Zero changed the kernel");
        sum += w;
      }
      /* Midpoint integration bounds the single quantization discontinuity. */
      if (std::fabs(sum / count - value) > strength / count + 1e-6)
        throw std::runtime_error("Noise changed expected photon flux");
    }
  }
}
#ifndef PHOTON_NOISE_STANDALONE
TEST(photon_noise, expected_kernel_energy)
{
  EXPECT_NO_THROW(test_photon_noise_energy());
}
#endif
CCL_NAMESPACE_END

#ifdef PHOTON_NOISE_STANDALONE
int main(int argc, char **argv)
{
  try {
    ccl::test_photon_noise_energy();
    if (argc > 1) {
      FILE *file = fopen(argv[1], "wb");
      if (!file)
        throw std::runtime_error("Cannot open noise dump");
      /* 8 independent samples of the actual production sampler, 128 x 128. */
      for (unsigned sample = 0; sample < 8; ++sample) {
        for (int y = 0; y < 128; ++y) {
          for (int x = 0; x < 128; ++x) {
            const float u = ccl::photon_noise_sample(
                ccl::photon_noise_pixel_index(x, y, 17), sample, 7, 23, 0);
            fwrite(&u, sizeof(float), 1, file);
          }
        }
      }
      fclose(file);
    }
    std::puts("PASS photon noise: nonnegative, zero bypass, expected energy across six strengths");
    return 0;
  }
  catch (const std::exception &e) {
    std::fprintf(stderr, "%s\n", e.what());
    return 1;
  }
}
#endif
