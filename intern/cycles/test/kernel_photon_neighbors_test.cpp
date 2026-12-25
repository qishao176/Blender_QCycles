/* SPDX-FileCopyrightText: 2026 Blender Authors
 * SPDX-License-Identifier: Apache-2.0 */
#ifdef PHOTON_NEIGHBORS_STANDALONE
#  define CCL_NAMESPACE_BEGIN namespace ccl {
#  define CCL_NAMESPACE_END }
#endif
#include "kernel/sample/photon_neighbors.h"
#include "kernel/sample/photon_overlap.h"
#include "kernel/sample/photon_reconstruction.h"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <stdexcept>
#ifndef PHOTON_NEIGHBORS_STANDALONE
#  include "testing/testing.h"
#endif
CCL_NAMESPACE_BEGIN
static void test_photon_crossing_order()
{
  constexpr uint count = 128;
  uint emissions[count], ordinals[count], shuffled_emissions[count], shuffled_ordinals[count];
  const PhotonNeighborCrossings original = {emissions, ordinals};
  const PhotonNeighborCrossings shuffled = {shuffled_emissions, shuffled_ordinals};
  for (const uint crossings : {1u, 2u}) {
    for (uint i = 0; i < count; ++i) {
      const uint slot = (i * 37 + 29) % count;
      shuffled_emissions[slot] = emissions[i] = i / crossings;
      shuffled_ordinals[slot] = ordinals[i] = i % crossings;
    }
    if (crossings == 2 && original.sample_id(0) == original.sample_id(1)) {
      throw std::runtime_error("Repeated crossings share a sampling identity");
    }
    for (uint seed = 0; seed < 2048; ++seed) {
      PhotonNeighborPool physical = {}, a = {}, b = {};
      for (uint i = 0; i < count; ++i) {
        photon_neighbor_offer(&physical, i, seed);
        photon_neighbor_offer(&a, i, seed, original);
        photon_neighbor_offer(&b, count - 1 - i, seed, shuffled);
      }
      photon_neighbor_sort(&physical);
      photon_neighbor_sort(&a, original);
      photon_neighbor_sort(&b, shuffled);
      for (uint i = 0; i < a.size; ++i) {
        const uint x = a.ids[i], y = b.ids[i];
        if (emissions[x] != shuffled_emissions[y] || ordinals[x] != shuffled_ordinals[y]) {
          throw std::runtime_error("Crossing samples depend on atomic storage order");
        }
        if (crossings == 1 && (physical.ids[i] != x || original.sample_id(x) != x)) {
          throw std::runtime_error("First crossing differs from the physical photon");
        }
      }
    }
  }
}

static void test_photon_neighbors()
{
  test_photon_crossing_order();
  /* Correct compensation must survive the actual moment accumulators too. */
  const float3 shape = make_float3(.04f, 0, .01f);
  PhotonOverlapStatistics o1 = {}, o3 = {};
  photon_overlap_add(&o1, shape, shape, zero_float2(), one_float3(), 1, 2);
  photon_overlap_add(&o3, shape, shape, zero_float2(), one_float3(), 1, 2, 3);
  PhotonRadiusStatistics r1 = {}, r3 = {};
  photon_radius_add(&r1, one_float3(), one_float3());
  photon_radius_add(&r3, one_float3(), one_float3(), 3);
  const float4 footprint = make_float4(25, 0, 100, 100 / M_PI_F);
  const float3 normal = make_float3(0, 0, 1);
  const auto frame = photon_ellipse_frame(footprint, normal);
  PhotonEllipseStatistics e1 = {}, e3 = {};
  photon_ellipse_add(&e1, frame, footprint, normal, zero_float3(), 1);
  photon_ellipse_add(&e3, frame, footprint, normal, zero_float3(), 1, 3);
  if (o3.weight[0][0] != 3 * o1.weight[0][0] || o3.squared[0][0] != 3 * o1.squared[0][0] ||
      r3.weight_squared[0] != 3 * r1.weight_squared[0] ||
      e3.weight_squared != 3 * e1.weight_squared)
    throw std::runtime_error("Selection weight was squared inside pilot moments");
  double expected = 0, expected_second = 0, total = 0, second = 0;
  constexpr uint count = 128, seeds = 16000, draws = 8;
  for (uint i = 0; i < count; ++i) {
    const double value = i % 31 == 0 ? 20 : 1 + (i % 7);
    expected += value;
    expected_second += value * value;
  }
  for (uint seed = 0; seed < seeds; ++seed) {
    PhotonNeighborPool a = {}, b = {};
    for (uint i = 0; i < count; ++i)
      photon_neighbor_offer(&a, i, seed);
    for (uint i = count; i > 0; --i)
      photon_neighbor_offer(&b, i - 1, seed);
    photon_neighbor_sort(&a);
    photon_neighbor_sort(&b);
    float scores[PHOTON_NEIGHBOR_CANDIDATES];
    for (uint i = 0; i < a.size; ++i) {
      if (a.ids[i] != b.ids[i])
        throw std::runtime_error("Traversal-dependent candidates");
      scores[i] = .0625f + float(a.ids[i] % 17) / 17;
    }
    for (uint i = 0; i < draws; ++i) {
      float weight;
      const uint id = photon_neighbor_draw(
          &a, scores, draws, hash_uint2_to_float(i, seed ^ 0xb34a78du), &weight);
      const double value = id % 31 == 0 ? 20 : 1 + (id % 7);
      total += weight * value;
      second += weight * value * value;
    }
  }
  const double first_error = std::fabs(total / seeds / expected - 1);
  const double second_error = std::fabs(second / seeds / expected_second - 1);
  if (first_error > .015 || second_error > .025)
    throw std::runtime_error("Incorrect candidate/selection probability compensation");
  if (!(photon_neighbor_score(1, 1, .1f, 0, 1) > 0) ||
      photon_neighbor_score(0, 1, 1, 1, 1) != photon_neighbor_score(0, 1, 1, -1, 1))
    throw std::runtime_error("Lost exploration or unoriented ellipse symmetry");
  printf("PASS neighbor selection: first=%g second=%g; stable traversal order\n",
         first_error,
         second_error);
}
#ifndef PHOTON_NEIGHBORS_STANDALONE
TEST(photon_neighbors, compensated_moments)
{
  EXPECT_NO_THROW(test_photon_neighbors());
}
#endif
CCL_NAMESPACE_END
#ifdef PHOTON_NEIGHBORS_STANDALONE
int main()
{
  try {
    ccl::test_photon_neighbors();
    return 0;
  }
  catch (const std::exception &e) {
    fprintf(stderr, "%s\n", e.what());
    return 1;
  }
}
#endif
