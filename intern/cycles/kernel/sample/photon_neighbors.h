/* SPDX-FileCopyrightText: 2026 Blender Authors
 * SPDX-License-Identifier: Apache-2.0 */
#pragma once
#include "util/hash.h"
#include "util/math.h"

CCL_NAMESPACE_BEGIN

/* Uniform bottom-k candidate pool followed by compatibility-proportional draws.
 * Inspired by CGNS (Junkins et al., HPG 2026), adapted to photon pilot moments.
 * This does not resample final radiance or implement ReSTIR path reuse.
 * Stable photon IDs make the candidate pool independent of hash insertion order. */
constexpr int PHOTON_NEIGHBOR_CANDIDATES = 32;
struct PhotonNeighborPool {
  uint ids[PHOTON_NEIGHBOR_CANDIDATES];
  uint keys[PHOTON_NEIGHBOR_CANDIDATES];
  uint count, size, worst;
};

/* The ordinary map is indexed by emission. Detector crossings occupy atomic
 * append slots, so use their transport identities for sampling and ordering
 * while keeping the pool's IDs usable as array indices. */
struct PhotonNeighborSlots {
  ccl_device_inline_method uint sample_id(const uint slot) const
  {
    return slot;
  }

  ccl_device_inline_method bool less(const uint a, const uint b) const
  {
    return a < b;
  }
};

struct PhotonNeighborCrossings {
  const ccl_global uint *emissions;
  const ccl_global uint *ordinals;

  ccl_device_inline_method uint sample_id(const uint slot) const
  {
    const uint emission = emissions[slot];
    const uint ordinal = ordinals[slot];
    return ordinal == 0 ? emission : hash_uint2(emission, ordinal);
  }

  ccl_device_inline_method bool less(const uint a, const uint b) const
  {
    return emissions[a] < emissions[b] ||
           (emissions[a] == emissions[b] && ordinals[a] < ordinals[b]);
  }
};

template<class Order = PhotonNeighborSlots>
ccl_device_inline void photon_neighbor_offer(ccl_private PhotonNeighborPool *pool,
                                             const uint id,
                                             const uint seed,
                                             const Order order = {})
{
  ++pool->count;
  const uint key = hash_uint2(order.sample_id(id), seed);
  uint slot = pool->size;
  if (slot == PHOTON_NEIGHBOR_CANDIDATES) {
    slot = pool->worst;
    if (key > pool->keys[slot] || (key == pool->keys[slot] && !order.less(id, pool->ids[slot])))
      return;
  }
  else
    ++pool->size;
  pool->ids[slot] = id;
  pool->keys[slot] = key;
  pool->worst = 0;
  for (uint i = 1; i < pool->size; ++i) {
    const uint w = pool->worst;
    if (pool->keys[w] < pool->keys[i] ||
        (pool->keys[w] == pool->keys[i] && order.less(pool->ids[w], pool->ids[i])))
      pool->worst = i;
  }
}

template<class Order = PhotonNeighborSlots>
ccl_device_inline void photon_neighbor_sort(ccl_private PhotonNeighborPool *pool,
                                            const Order order = {})
{
  for (uint i = 1; i < pool->size; ++i) {
    const uint id = pool->ids[i];
    uint j = i;
    while (j && order.less(id, pool->ids[j - 1])) {
      pool->ids[j] = pool->ids[j - 1];
      --j;
    }
    pool->ids[j] = id;
  }
}

ccl_device_inline float photon_neighbor_score(const float distance_squared,
                                              const float radius_squared,
                                              const float normal_cosine,
                                              const float axis_cosine,
                                              const float anisotropy)
{
  const float n = saturatef(normal_cosine);
  const float direction = 1.0f - .75f * saturatef(anisotropy) * (1.0f - sqr(axis_cosine));
  /* Exploration remains positive for crossing ellipses and sharp caustic peaks. */
  return max(1.0f / 16.0f,
             expf(-sqrtf(max(distance_squared / max(radius_squared, 1e-20f), 0.0f))) *
                 sqr(sqr(sqr(n))) * direction);
}

ccl_device_inline uint photon_neighbor_draw(const ccl_private PhotonNeighborPool *pool,
                                            const ccl_private float *scores,
                                            const uint draws,
                                            const float random,
                                            ccl_private float *weight)
{
  float sum = 0;
  for (uint i = 0; i < pool->size; ++i)
    sum += scores[i];
  float target = min(random, 0.99999994f) * sum;
  uint selected = pool->size - 1;
  for (uint i = 0; i < pool->size; ++i) {
    if (target < scores[i]) {
      selected = i;
      break;
    }
    target -= scores[i];
  }
  /* Inclusion probability of the uniform pool is K/N. Each conditional draw
   * has probability score/sum. Apply this coefficient to BOTH first and second
   * moment sums, never square it when estimating the original second moment. */
  *weight = float(pool->count) / float(pool->size) * sum / (float(draws) * scores[selected]);
  return pool->ids[selected];
}

CCL_NAMESPACE_END
