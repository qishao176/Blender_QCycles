/* SPDX-FileCopyrightText: 2026 Blender Authors
 * SPDX-License-Identifier: Apache-2.0 */
#pragma once

#include "util/hash.h"

CCL_NAMESPACE_BEGIN

/* A nonzero 32-bit cell key stores the record ID and one of eight corners.
 * Emissions may span many launches, independently of concurrent path states. */
constexpr uint PHOTON_MAX_EMISSIONS = 0x1fffffffu;

/* Emission and probe counters share the completed-map publication fence. */
enum PhotonMapCounter {
  PHOTON_MAP_STORED,
  PHOTON_PROBE_ENABLED,
  PHOTON_PROBE_SURFACES,
  PHOTON_PROBE_ISOLATED,
  PHOTON_PROBE_WIDER_HELPED,
  PHOTON_PROBE_IN_FRAME,
  PHOTON_PROBE_SUBPIXEL,
  PHOTON_PROBE_SUBPIXEL_RADIUS_LIMITED,
  PHOTON_PROBE_PIXEL_SCALE_SUM,
  PHOTON_PROBE_VOLUME_STORED,
  PHOTON_DETECTOR_CROSSINGS,
  PHOTON_DETECTOR_OVERFLOW,
  PHOTON_GAUSSIAN_INVALID_WAVELENGTH,
  PHOTON_MAP_COUNTERS
};

/* Headroom avoids retracing every round as the number of crossings varies. */
ccl_device_inline uint photon_detector_allocation_size(const uint crossings)
{
  return crossings + min(0xffffffffu - crossings, crossings / 8u + 1u);
}

/* After the first four rounds, visit one round per block of 16. Across sixteen
 * blocks, visit every low-four-bit offset exactly once. A fixed offset aliases
 * the bit-reversed wavelength jitter of dispersive photons. All replicas probe
 * the same rounds, using their own transport seeds for the actual emission. */
ccl_device_inline bool photon_probe_round(const uint round, const uint scene_seed)
{
  if (round < 4) {
    return true;
  }
  const uint index = round - 4;
  const uint block = index / 16;
  const uint offset = (block + hash_uint2(block / 16, scene_seed)) & 15u;
  return (index & 15u) == offset;
}

/* The normalized parabolic kernel has peak 2 / (pi * a * b). */
ccl_device_inline float photon_probe_projected_area(const float peak,
                                                    const float light_scale,
                                                    const float tangent_jacobian)
{
  return fabsf(tangent_jacobian) * (2.0f / peak) * sqr(light_scale);
}

CCL_NAMESPACE_END
