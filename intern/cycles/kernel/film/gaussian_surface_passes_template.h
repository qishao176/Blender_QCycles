/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

/* Intentionally included multiple times. Keep the EXR names in sync with engine.py.
 * Every statistic has a separate offset. Film sorting, user AOVs and packed photon
 * films may all change the offset or omit a pass. */
GAUSSIAN_SURFACE_PASS(pass_gaussian_flux, "Gaussian Flux", PASS_GAUSSIAN_SURFACE_RGB)
GAUSSIAN_SURFACE_PASS(pass_gaussian_density, "Gaussian Surface Density", PASS_GAUSSIAN_SURFACE_RGB)
GAUSSIAN_SURFACE_PASS(pass_gaussian_radiance, "Gaussian Radiance", PASS_GAUSSIAN_SURFACE_RADIANCE)
GAUSSIAN_SURFACE_PASS(pass_gaussian_confidence, "Gaussian Confidence", PASS_GAUSSIAN_SURFACE_VALUE)
GAUSSIAN_SURFACE_PASS(pass_gaussian_support, "Gaussian Support Count", PASS_GAUSSIAN_SURFACE_VALUE)
GAUSSIAN_SURFACE_PASS(pass_gaussian_nearest,
                      "Gaussian Nearest Distance",
                      PASS_GAUSSIAN_SURFACE_VALUE)
GAUSSIAN_SURFACE_PASS(pass_gaussian_condition, "Gaussian Condition", PASS_GAUSSIAN_SURFACE_VALUE)
GAUSSIAN_SURFACE_PASS(pass_gaussian_anisotropy, "Gaussian Anisotropy", PASS_GAUSSIAN_SURFACE_VALUE)
GAUSSIAN_SURFACE_PASS(pass_gaussian_rejected,
                      "Gaussian Rejected Count",
                      PASS_GAUSSIAN_SURFACE_VALUE)
GAUSSIAN_SURFACE_PASS(pass_gaussian_roughness, "Gaussian Roughness", PASS_GAUSSIAN_SURFACE_VALUE)
GAUSSIAN_SURFACE_PASS(pass_gaussian_query, "Gaussian Query", PASS_GAUSSIAN_SURFACE_VALUE)
GAUSSIAN_SURFACE_PASS(pass_gaussian_low, "Gaussian Low Confidence", PASS_GAUSSIAN_SURFACE_VALUE)
GAUSSIAN_SURFACE_PASS(pass_gaussian_empty, "Gaussian No Support", PASS_GAUSSIAN_SURFACE_VALUE)
GAUSSIAN_SURFACE_PASS(pass_gaussian_boundary,
                      "Gaussian Geometry Rejected",
                      PASS_GAUSSIAN_SURFACE_VALUE)
GAUSSIAN_SURFACE_PASS(pass_gaussian_invalid, "Gaussian Invalid Cache", PASS_GAUSSIAN_SURFACE_VALUE)
GAUSSIAN_SURFACE_PASS(pass_gaussian_incompatible,
                      "Gaussian Incompatible",
                      PASS_GAUSSIAN_SURFACE_VALUE)
#undef GAUSSIAN_SURFACE_PASS
