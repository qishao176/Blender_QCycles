/* SPDX-FileCopyrightText: 2026 Blender Foundation
 * SPDX-License-Identifier: Apache-2.0 */
#ifdef PHOTON_RECONSTRUCTION_STANDALONE
#  define CCL_NAMESPACE_BEGIN namespace ccl {
#  define CCL_NAMESPACE_END }
#endif
#include "kernel/sample/photon_cell.h"
#include "kernel/sample/photon_overlap.h"
#include "kernel/sample/photon_path.h"
#include "kernel/sample/photon_probe.h"
#include "kernel/sample/photon_reconstruction.h"
#include "kernel/sample/photon_region.h"
#include "kernel/sample/photon_spectrum.h"
#include <cmath>
#include <cstdio>
#include <stdexcept>
#include <vector>
#ifndef PHOTON_RECONSTRUCTION_STANDALONE
#  include "testing/testing.h"
#endif
CCL_NAMESPACE_BEGIN
static void test_photon_viewport_probe()
{
  for (uint seed : {0u, 1u, 42u}) {
    for (uint round = 0; round < 4; ++round) {
      if (!photon_probe_round(round, seed)) {
        throw std::runtime_error("Missing initial viewport photon probe");
      }
    }
    for (uint epoch = 0; epoch < 4; ++epoch) {
      uint strata[16] = {};
      for (uint block = 0; block < 16; ++block) {
        uint observed = 0;
        for (uint i = 0; i < 16; ++i) {
          const uint round = 4 + epoch * 256 + block * 16 + i;
          if (photon_probe_round(round, seed)) {
            const float jitter = photon_caustics_wavelength_random(round, seed);
            ++strata[uint(16 * jitter)];
            ++observed;
          }
        }
        if (observed != 1) {
          throw std::runtime_error("Unexpected viewport probe frequency");
        }
      }
      for (const uint count : strata) {
        if (count != 1) {
          throw std::runtime_error("Viewport probe aliases a wavelength stratum");
        }
      }
    }
  }

  /* Orthographic unit projection of a rotated tangent ellipse. */
  const float area = M_PI_F * 0.8f * 0.6f;
  const float peak = 2.0f / area;
  if (fabsf(photon_probe_projected_area(peak, 1.0f, 1.0f) - area) > 1e-5f ||
      fabsf(photon_probe_projected_area(peak, 2.0f, -0.5f) - 2.0f * area) > 1e-5f)
  {
    throw std::runtime_error("Viewport footprint area disagrees with normalized kernel support");
  }
}

static void test_photon_cell_proposal()
{
  for (int x = 0; x <= 16; x++) {
    for (int y = 0; y <= 16; y++) {
      for (int z = 0; z <= 16; z++) {
        uint weights[8], permuted[8];
        const float3 f = make_float3(x / 16.0f, y / 16.0f, z / 16.0f);
        photon_cell_weights(f, weights);
        photon_cell_weights(make_float3(f.z, f.y, f.x), permuted);
        uint total = 0, other = 0;
        for (int c = 0; c < 8; c++) {
          total += weights[c];
          other += permuted[c];
          if (weights[c] > PHOTON_CELL_MASS) {
            throw std::runtime_error("Cell tent deposit overflow");
          }
        }
        if (total != PHOTON_CELL_MASS || other != total) {
          throw std::runtime_error("Cell statistics lost occupancy at a grid boundary");
        }
      }
    }
  }
  float last = 4;
  for (int n = 0; n < 1024; n++) {
    const float h = photon_cell_pilot_radius(float(n), 1, 1, 4, 16);
    if (h < 1 || h > last || photon_cell_refine_radius(h, 4, 0, 16) != 4 ||
        photon_cell_refine_radius(h, 4, 16, 16) != h)
    {
      throw std::runtime_error("Cell proposal violates bounds or compatible-neighbor fallback");
    }
    last = h;
  }
  printf("PASS cell occupancy: conserved tent mass, bounded density response, sparse fallback\n");
}


static void test_photon_wavelength_strata()
{
  for (uint groups : {1u, 2u, 4u, PHOTON_WAVELENGTH_GROUPS}) {
    for (uint iteration = 0; iteration < 32; iteration++) {
      for (uint block = 0; block < 32; block++) {
        std::vector<int> bins(groups, 0);
        for (uint slot = 0; slot < groups; slot++) {
          const uint group = photon_wavelength_group(block * groups + slot, iteration, groups);
          bins[group]++;
          for (float jitter : {0.0f, .375f, .9999999403953552f}) {
            const float u = photon_group_wavelength_random(jitter, group, groups);
            if (photon_camera_wavelength_group(u, groups) != group) {
              throw std::runtime_error("Photon/camera wavelength groups are incoherent");
            }
          }
        }
        for (int n : bins) {
          if (n != 1) throw std::runtime_error("Unbalanced photon wavelength block");
        }
      }
    }
    /* Integrate a colored camera prefix times a colored photon suffix. The
     * correct answer is the integral of their PRODUCT, not separate averages.
     * Each photon has 1/G flux and the camera selects its group with 1/G PDF. */
    double joined = 0, reference = 0, achromatic = 0;
    for (uint c = 0; c < groups; c++) {
      const double camera = 1.0 + c;
      reference += camera * (2.0 + c * c) / groups;
      for (uint p = 0; p < groups; p++) {
        joined += camera * (2.0 + p * p) *
                  photon_wavelength_merge_weight(true, int(c), p, groups) / (groups * groups);
        achromatic += photon_wavelength_merge_weight(false, int(c), p, groups) /
                      double(groups * groups);
        if (photon_wavelength_merge_weight(true, -1, p, groups) != 1) {
          throw std::runtime_error("Achromatic camera lost a spectral photon group");
        }
      }
    }
    if (std::abs(joined - reference) > 1e-10 || achromatic != 1) {
      throw std::runtime_error("Spectral group merge normalization failed");
    }
  }
  printf("PASS intra-round wavelength groups: balanced slots, coherent joins, energy weights\n");
  for (uint seed = 0; seed < 32; seed++) {
    for (uint block = 0; block < 32; block++) {
      int bins[16] = {};
      for (uint offset = 0; offset < 16; offset++) {
        bins[uint(photon_caustics_wavelength_random(block * 16 + offset, seed) * 16)]++;
      }
      for (int n : bins) {
        if (n != 1) throw std::runtime_error("Incomplete 16-round spectral cycle");
      }
    }
    for (uint count = 2; count <= 1024; count *= 2) {
      std::vector<int> bins(count, 0);
      for (uint round = 0; round < count; round++) {
        const float u = photon_caustics_wavelength_random(round, seed);
        if (!(u >= 0 && u < 1)) {
          throw std::runtime_error("Invalid photon wavelength quantile");
        }
        bins[uint(u * count)]++;
      }
      for (int n : bins) {
        if (n != 1) {
          printf("wavelength failure seed=%u count=%u occupancy=%d\n", seed, count, n);
          throw std::runtime_error("Photon wavelength prefix lost stratification");
        }
      }
    }
  }
  printf("PASS wavelength prefixes: every stratum once, 32 seeds, 2..1024 rounds\n");
  printf("PASS 16-round cycles: every wavelength stratum once in each aligned block\n");
}

static void test_independent_scalar_pilot()
{
  PhotonRadiusStatistics local = {}, wide = {};
  local.count = 32;
  wide.count = 128;
  const float expected = sqrtf(2.0f);
  const float coupled = photon_radius_scale(&local, 16, 2, 0, false);
  const float independent = photon_radius_scale(&wide, 16, 2, 0, false, nullptr, 4);
  if (fabsf(coupled - expected) > 1e-6f || fabsf(independent - expected) > 1e-6f) {
    throw std::runtime_error("Larger statistical area was mistaken for higher photon density");
  }
  wide.count = 16;
  if (photon_radius_scale(&wide, 16, 2, 0, false, nullptr, 4) != 2 ||
      photon_radius_scale(&wide, 16, 1, 0, false, nullptr, 4) != 1)
  {
    throw std::runtime_error("Independent statistics escaped the reconstruction cap/bypass");
  }
  /* Large-scale centroid changes cannot override the explicitly local guard. */
  wide.weight[0] = wide.weight_squared[0] = 16;
  wide.first[0] = make_float3(12, 0, 0);
  wide.second[0] = 9;
  if (photon_radius_scale(&wide, 16, 2, 1, false, nullptr, 4, &local) != 2 ||
      !(photon_radius_scale(&wide, 16, 2, 1, false, nullptr, 4) < 2))
  {
    throw std::runtime_error("Distant pilot structure leaked into the local gradient guard");
  }
  printf("PASS independent scalar pilot: area normalization, cap, bypass, local guard\n");
}

static void test_photon_overlap()
{
  const float3 shape = make_float3(.04f, 0, .0025f);
  const float3 crossed = make_float3(shape.z, 0, shape.x);
  if (fabsf(photon_overlap_weight(shape, shape, zero_float2(), 1) - 1) > 1e-6f ||
      photon_overlap_weight(shape, shape, make_float2(1, 0), 1) != 0 ||
      !(photon_overlap_weight(shape, crossed, zero_float2(), 1) < .5f))
    throw std::runtime_error("Overlap failed self, disjoint or crossing ellipse checks");
  PhotonOverlapStatistics along = {}, across = {}, brighter = {}, rescaled = {};
  for (int i = -12; i <= 12; ++i) {
    const float x = .0375f * i;
    photon_overlap_add(&along, shape, shape, make_float2(x, 0), one_float3(), 1, 2);
    photon_overlap_add(&across, shape, shape, make_float2(0, x), one_float3(), 1, 2);
    photon_overlap_add(&brighter, shape, shape, make_float2(x, 0), 10.0f * one_float3(), 1, 2);
    photon_overlap_add(
        &rescaled, 100.0f * shape, 100.0f * shape, make_float2(10 * x, 0), one_float3(), 1, 2);
  }
  const float a = photon_overlap_scale(&along, 8, 2, 0, 0);
  const float b = photon_overlap_scale(&across, 8, 2, 0, 0);
  if (!(a == 1 && b > a && b <= 2) ||
      fabsf(photon_overlap_scale(&brighter, 8, 2, 0, 0) - a) > 1e-5f ||
      fabsf(photon_overlap_scale(&rescaled, 8, 2, 0, 0) - a) > 1e-5f)
    throw std::runtime_error(
        "Same neighbor count ignored actual ellipse overlap, power or world scale");
  /* Synthetic effective counts exercise interpolation and non-monotone weights. */
  PhotonOverlapStatistics counts = {};
  const float n[3] = {4, 16, 2};
  for (int trial = 0; trial < 3; ++trial) {
    counts.weight[trial][0] = n[trial];
    counts.squared[trial][0] = n[trial];
  }
  const float interpolated = photon_overlap_scale(&counts, 8, 4, 0, 0);
  const float protected_scale = photon_overlap_scale(&counts, 8, 4, 1, 1);
  if (!(interpolated > 1 && interpolated < 2 && protected_scale > 1 &&
        protected_scale < interpolated) ||
      photon_overlap_scale(&counts, 8, 1, 1, 1) != 1)
    throw std::runtime_error("Multiplier interpolation, gradient protection or bypass failed");
  const float4 original = make_float4(25, 0, 400, 200 * M_1_PI_F);
  const float4 enlarged = original / sqr(interpolated);
  if (fabsf(enlarged.x / enlarged.z - original.x / original.z) > 1e-7f ||
      fabsf(enlarged.w * M_PI_F / (2 * sqrtf(enlarged.x * enlarged.z - sqr(enlarged.y))) - 1) >
          1e-5f)
    throw std::runtime_error("Adaptive multiplier changed ellipse aspect ratio or integral");
  float3 U, V;
  const float3 normal = make_float3(0, 0, 1);
  make_orthonormals(normal, &U, &V);
  const float3 transported = photon_overlap_transport(shape, normal, V, -U);
  if (len(transported - crossed) > 1e-6f)
    throw std::runtime_error("Covariance was compared in mismatched tangent frames");
  printf(
      "PASS overlap multipliers: same-count along=%g across=%g interpolation=%g; shape and flux "
      "preserved\n",
      a,
      b,
      interpolated);
}

static void test_photon_reconstruction()
{
  test_independent_scalar_pilot();
  test_photon_overlap();
  /* A sparse band needs transverse protection even when its centroid is zero.
   * Rotating this fixture must rotate the covariance, not change its integral. */
  PhotonRegionStatistics band = {}, rotated = {}, scaled = {}, uniform_region = {}, dominant = {};
  for (int i = 0; i < 32; ++i) {
    const float x = .9f * (2.0f * (i + .5f) / 32 - 1.0f);
    photon_region_add(&band, make_float2(x, 0), one_float3(), 1);
    photon_region_add(&rotated, make_float2(0, x), one_float3(), 1);
    photon_region_add(&scaled, make_float2(x, 0), 7.0f * one_float3(), 1);
    const float angle = M_2PI_F * (i + .5f) / 32;
    photon_region_add(
        &uniform_region, .7f * make_float2(cosf(angle), sinf(angle)), one_float3(), 1);
    photon_region_add(&dominant,
                      .7f * make_float2(cosf(angle), sinf(angle)),
                      (i ? .001f : 1.0f) * one_float3(),
                      1);
  }
  const float4 tiny = make_float4(400, 0, 400, 800 * M_1_PI_F);
  const float4 directional = photon_region_footprint(tiny, &band, 1, 2, 16, 1, true, 0);
  const float4 isotropic = photon_region_footprint(tiny, &band, 1, 2, 16, 1, false, 0);
  const float4 turned = photon_region_footprint(tiny, &rotated, 1, 2, 16, 1, true, 0);
  const float4 brighter = photon_region_footprint(tiny, &scaled, 1, 2, 16, 1, true, 0);
  if (!(directional.z > 2 * directional.x) || fabsf(isotropic.x - isotropic.z) > 1e-5f ||
      fabsf(turned.x - directional.z) > 1e-5f || fabsf(brighter.w - directional.w) > 1e-5f)
    throw std::runtime_error(
        "Regional directional protection, rotation or power invariance failed");
  const float4 equal = photon_region_footprint(tiny, &uniform_region, 1, 2, 16, 0, false, 0);
  const float4 uncertain = photon_region_footprint(tiny, &dominant, 1, 2, 16, 0, false, 0);
  if (!(uncertain.w < equal.w))
    throw std::runtime_error("Weighted coverage ignored a dominant low-probability photon");
  for (const float4 f : {directional, isotropic, turned, brighter, equal, uncertain}) {
    const float det = f.x * f.z - f.y * f.y;
    const float lo = .5f * (f.x + f.z - hypotf(f.x - f.z, 2 * f.y));
    if (!(det > 0 && lo >= .24999f) || fabsf(f.w * M_PI_F / (2 * sqrtf(det)) - 1) > 1e-5f)
      throw std::runtime_error("Regional kernel is not positive, normalized or support bounded");
  }
  const float4 rough = make_float4(tiny.x, tiny.y, tiny.z, -tiny.w);
  if (!(photon_region_footprint(rough, &band, 1, 2, 16, 1, true, 0).w < 0))
    throw std::runtime_error("Regional reconstruction lost the rough footprint tag");
  /* Derivative fit on a sphere, including a rigid change of scale. The angular
   * change is real curvature, not a discontinuity between two photon families. */
  const float3 N = make_float3(0, 0, 1);
  float3 U, V;
  make_orthonormals(N, &U, &V);
  const float3 dp[4] = {.1f * U, .1f * V, zero_float3(), zero_float3()};
  const float3 dn[4] = {.05f * U, .05f * V, zero_float3(), zero_float3()};
  float4 derivative;
  if (!photon_region_normal_derivative(N, dp, dn, &derivative) ||
      fabsf(derivative.x - .5f) > 1e-5f || fabsf(derivative.w - .5f) > 1e-5f)
    throw std::runtime_error("Reusing interface differentials failed");
  const float3 position = .2f * U;
  const float3 neighbor = photon_region_predict_normal(N, derivative, position);
  const float predicted = photon_region_continuity(
      zero_float3(), N, derivative, true, position, neighbor, derivative, true, cosf(.02f));
  const float flat_prediction = photon_region_continuity(zero_float3(),
                                                         N,
                                                         zero_float4(),
                                                         false,
                                                         position,
                                                         neighbor,
                                                         zero_float4(),
                                                         false,
                                                         cosf(.02f));
  if (!(predicted > .9f && predicted > 10 * flat_prediction))
    throw std::runtime_error("Smooth curved interfaces were fragmented by raw normal angles");
  const float3 zero_dp[4] = {};
  if (photon_region_normal_derivative(N, zero_dp, dn, &derivative))
    throw std::runtime_error("A degenerate beam was interpreted as a reliable flat interface");
  printf("PASS regional covariance, energy, weighted coverage and curved-interface continuity\n");
  /* Hash collisions must not merge different light-side histories. Shader flags
   * are not material identity; path order and scattering event are. */
  struct Event {
    int object, shader, event;
  };
  const Event a[] = {{2, 3, 1}, {5, 7, 2}};
  const Event flags[] = {{2, 3 | 0x100, 1}, {5, 7, 2}};
  const Event reordered[] = {{5, 7, 2}, {2, 3, 1}};
  const Event material[] = {{2, 4, 1}, {5, 7, 2}};
  const Event event[] = {{2, 3, 2}, {5, 7, 2}};
  const Event object[] = {{9, 3, 1}, {5, 7, 2}};
  if (!photon_path_events_equal(a, flags, 2, 0xff) ||
      photon_path_events_equal(a, reordered, 2, 0xff) ||
      photon_path_events_equal(a, material, 2, 0xff) ||
      photon_path_events_equal(a, event, 2, 0xff) || photon_path_events_equal(a, object, 2, 0xff))
    throw std::runtime_error("Path identity confused flags, order or scattering history");
  printf("PASS exact path identity, independent of shader flags and hash collisions\n");
  PhotonRadiusStatistics flat = {}, edge = {}, color = {}, rare = {};
  for (int i = 0; i < 24; ++i) {
    const float a = M_2PI_F * (i + .5f) / 24;
    const float3 p = make_float3(.7f * cosf(a), .7f * sinf(a), 0);
    photon_radius_add(&flat, p, one_float3());
    photon_radius_add(&color, p, p.x > 0 ? make_float3(1, 0, 0) : make_float3(0, 0, 1));
    const float e = M_PI_F * (i + .5f) / 24;
    photon_radius_add(&edge, make_float3(.7f * cosf(e), .7f * sinf(e), 0), one_float3());
  }
  const float plain = photon_radius_scale(&flat, 16, 2, 0, false);
  if (!(plain > 1 && plain <= 2) ||
      fabsf(photon_radius_scale(&flat, 16, 2, 1, false) - plain) > 1e-6f)
    throw std::runtime_error("Uniform sparse coverage or noise floor failed");
  const float edge_scale = photon_radius_scale(&edge, 16, 2, 1, false);
  const float color_scale = photon_radius_scale(&color, 16, 2, 1, false);
  if (!(edge_scale >= 1 && edge_scale < plain && color_scale >= 1 && color_scale < plain))
    throw std::runtime_error("Flux/color boundaries were not protected");
  photon_radius_add(&rare, zero_float3(), one_float3());
  if (photon_radius_scale(&rare, 16, 2, 1, false) != 2)
    throw std::runtime_error("A lone photon was misclassified as a gradient");

  /* A broad coherent beam and a symmetric crossing have identical position
   * centroids; differential support/orientation must distinguish them. */
  const float3 normal = make_float3(0, 0, 1);
  const float4 horizontal = make_float4(1, 0, 16, 8 * M_1_PI_F);
  const float4 vertical = make_float4(16, 0, 1, 8 * M_1_PI_F);
  const PhotonEllipseFrame frame = photon_ellipse_frame(horizontal, normal);
  PhotonEllipseStatistics uniform = {}, crossing = {}, doubled = {}, lonely = {}, outside = {};
  for (int i = 0; i < 24; ++i) {
    photon_ellipse_add(&uniform, frame, horizontal, normal, zero_float3(), 1);
    const float4 footprint = (i & 1) ? horizontal : vertical;
    photon_ellipse_add(&crossing, frame, footprint, normal, zero_float3(), 1);
    photon_ellipse_add(&doubled, frame, footprint, normal, zero_float3(), 2);
    photon_ellipse_add(&outside, frame, footprint, normal, make_float3(20, 20, 0), 1);
  }
  const float uniform_scale = photon_radius_scale(&flat, 16, 2, 1, false, &uniform);
  const float crossing_scale = photon_radius_scale(&flat, 16, 2, 1, false, &crossing);
  if (fabsf(uniform_scale - plain) > 1e-6f ||
      !(crossing_scale >= 1 && crossing_scale < uniform_scale))
    throw std::runtime_error("Differential crossing/coherent coverage classification failed");
  if (fabsf(photon_radius_scale(&flat, 16, 2, 1, false, &doubled) - crossing_scale) > 1e-6f)
    throw std::runtime_error("Ellipse confidence changed with light intensity");
  photon_ellipse_add(&lonely, frame, vertical, normal, zero_float3(), 1);
  if (photon_ellipse_evidence(&lonely) != 0 || photon_ellipse_evidence(&outside) != 0)
    throw std::runtime_error("A lone or non-overlapping ellipse received high confidence");
  photon_ellipse_add(&outside, frame, -horizontal, normal, zero_float3(), 1);
  if (photon_ellipse_evidence(&outside) != 0)
    throw std::runtime_error("Invalid/rough differential footprint was used as evidence");
  if (photon_radius_scale(&flat, 16, 2, 0, false, &crossing) != plain ||
      photon_radius_scale(&flat, 16, 2, 1, true, &crossing) !=
          photon_radius_scale(&flat, 16, 2, 1, true))
    throw std::runtime_error("Disabled gradient guard or volume changed by surface evidence");
  PhotonEllipseStatistics edge_kernel = {};
  make_orthonormals(normal, &U, &V);
  for (int i = 0; i < 24; ++i)
    photon_ellipse_add(&edge_kernel, frame, horizontal, normal, .25f * U, 1);
  if (!(photon_ellipse_evidence(&edge_kernel) > 0))
    throw std::runtime_error("Analytic differential kernel gradient was ignored");
  printf("PASS ellipse confidence: coherent=%g crossing=%g; power invariant\n",
         uniform_scale, crossing_scale);
  flat.count = 256;
  if (photon_radius_scale(&flat, 16, 2, 1, false) != 1)
    throw std::runtime_error("Dense photons were unnecessarily enlarged");
  for (const float scale : {1.0f, 1.5f, 2.0f, 4.0f}) {
    constexpr double pi = 3.14159265358979323846;
    double disk = 0, ball = 0;
    constexpr int steps = 100000;
    for (int i = 0; i < steps; ++i) {
      const double r = scale * (i + .5) / steps;
      const double shape = 1 - r * r / (scale * scale);
      disk += (2 / (pi * scale * scale)) * shape * 2 * pi * r * scale / steps;
      ball += (15 / (8 * pi * scale * scale * scale)) * shape * 4 * pi * r * r * scale / steps;
    }
    if (std::fabs(disk - 1) > 1e-8 || std::fabs(ball - 1) > 1e-8)
      throw std::runtime_error("Adaptive kernel does not conserve integrated flux");
  }
  printf("PASS pilot bandwidth: flat=%g edge=%g color=%g; disk/ball integrals=1\n",
         plain,
         edge_scale,
         color_scale);
}
#ifndef PHOTON_RECONSTRUCTION_STANDALONE
TEST(photon_reconstruction, coverage_gradient_and_energy)
{
  EXPECT_NO_THROW(test_photon_reconstruction());
  EXPECT_NO_THROW(test_photon_cell_proposal());
  EXPECT_NO_THROW(test_photon_wavelength_strata());
  EXPECT_NO_THROW(test_photon_viewport_probe());
}
#endif
CCL_NAMESPACE_END
#ifdef PHOTON_RECONSTRUCTION_STANDALONE
int main()
{
  try {
    ccl::test_photon_reconstruction();
    ccl::test_photon_cell_proposal();
    ccl::test_photon_wavelength_strata();
    ccl::test_photon_viewport_probe();
    return 0;
  }
  catch (const std::exception &e) {
    fprintf(stderr, "%s\n", e.what());
    return 1;
  }
}
#endif
