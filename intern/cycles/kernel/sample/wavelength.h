/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "kernel/tables.h"
#include "util/math_fast.h"

CCL_NAMESPACE_BEGIN

/* Sample wavelength in um.
 * See `intern/cycles/app/cie_d65_luminance_fit.py` for the fitting. */
ccl_device_inline float sample_wavelength_unclamped(float rand, ccl_private float *prob)
{
  constexpr float a = 21.71348444564851f;
  constexpr float x0 = 0.5554867905834258f;
  constexpr float y0 = 0.021659159132699574f;
  constexpr float N = 0.9707633294863183f;

  rand = N * rand + y0;

  if (prob) {
    /* The derivative of F(x) = 1/(1+e^-(a(x-x0))) is F'(x) = a * F(x) * (1 - F(x)). */
    *prob = a * rand * (1.0f - rand);
    /* Normalization */
    *prob *= (WAVELENGTH_CIE_MAX - WAVELENGTH_CIE_MIN) / N;
  }

  return -fast_logf(1.0f / rand - 1.0f) / a + x0;
}

CCL_NAMESPACE_END
