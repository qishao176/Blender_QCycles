/* SPDX-FileCopyrightText: 2026 Blender Authors
 * SPDX-License-Identifier: Apache-2.0 */

#ifdef DEEP_PHYSICAL_STANDALONE
#  define CCL_NAMESPACE_BEGIN namespace ccl {
#  define CCL_NAMESPACE_END }
#endif

#include <gtest/gtest.h>
#include <vector>

#include "kernel/film/deep_physical.h"

CCL_NAMESPACE_BEGIN

TEST(deep_physical, BoundedColourAndLPEMass)
{
  constexpr int channels = 2;
  std::vector<uint64_t> bytes(deep_physical_pixel_bytes(channels) / sizeof(uint64_t));
  const auto address = uint64_t(bytes.data());
  float total = 0;
  for (int sample = 0; sample < 8; ++sample) {
    deep_physical_begin(address, 0, channels);
    /* Exercise raw pressure and mature pressure, with non-identical depth keys. */
    for (int j = 0; j < 67; ++j) {
      const float z = 1 + j * .1f + sample * .001f;
      const float value = float(sample + j + 1) / 100;
      deep_physical_append(address, 0, channels, z, z, .01f,
                           DEEP_BOUNDED_NONSURFACE, 0, 0);
      deep_physical_write(address, 0, channels, z, 2, make_float3(value, value, value));
      deep_physical_write(address, 0, channels, z, 2, make_float3(value, 0, 0), 0);
      deep_physical_write(address, 0, channels, z, 2, make_float3(0, value, 0), 1);
      total += value;
    }
    deep_physical_finish(address, 0, channels);
  }
  /* Missing samples are still part of the denominator. */
  deep_physical_begin(address, 0, channels);
  deep_physical_finish(address, 0, channels);
  auto p = deep_physical_pixel(address, 0, channels);
  ASSERT_LE(p.header->count, 32u);
  ASSERT_EQ(p.header->samples, 9u);
  ASSERT_EQ(p.header->error, 0u);
  float3 beauty = zero_float3(), red = zero_float3(), green = zero_float3();
  float opacity = 0;
  for (uint i = 0; i < p.header->count; ++i) {
    const auto &r = p.history[i];
    beauty += make_float3(r.rgb[0], r.rgb[1], r.rgb[2]);
    const float4 a = p.colours[DEEP_PHYSICAL_CAPACITY + i];
    const float4 b = p.colours[3 * DEEP_PHYSICAL_CAPACITY + i];
    red += make_float3(a.x, a.y, a.z);
    green += make_float3(b.x, b.y, b.z);
    opacity += r.alpha;
    if (i) ASSERT_LE(p.history[i - 1].z, r.z);
  }
  EXPECT_NEAR(beauty.x, total / 9, 1e-4f);
  EXPECT_NEAR(beauty.y, total / 9, 1e-4f);
  EXPECT_NEAR(red.x, total / 9, 1e-4f);
  EXPECT_FLOAT_EQ(red.y, 0);
  EXPECT_NEAR(green.y, total / 9, 1e-4f);
  EXPECT_FLOAT_EQ(green.x, 0);
  EXPECT_NEAR(opacity, (1 - powf(.99f, 67)) * 8 / 9, 1e-5f);
}

TEST(deep_physical, MissingSourceIsExplicitError)
{
  std::vector<uint64_t> bytes(deep_physical_pixel_bytes(0) / sizeof(uint64_t));
  const auto address = uint64_t(bytes.data());
  deep_physical_begin(address, 0, 0);
  deep_physical_write(address, 0, 0, -1, 0xffffffffu, one_float3());
  EXPECT_NE(deep_physical_pixel(address, 0, 0).header->error, 0u);
}

TEST(deep_physical, CatcherSplitIsNotARadianceSource)
{
  std::vector<uint64_t> bytes(deep_physical_pixel_bytes(0) / sizeof(uint64_t));
  const auto address = uint64_t(bytes.data());
  deep_physical_begin(address, 0, 0);
  const auto p = deep_physical_pixel(address, 0, 0);
  p.header->has_catcher = 1;
  deep_physical_append(address, 0, 0, 3, 3, 1, DEEP_PHYSICAL_CATCHER_OBJECT, 0, 0);
  deep_physical_write(address, 0, 0, 3, DEEP_PHYSICAL_CATCHER_PATH, one_float3());
  EXPECT_EQ(p.header->error, 0u);
  EXPECT_EQ(p.raw[0].rgb[0], 0.0f);
  /* A genuinely unbound surface contribution still fails even at the catcher's depth. */
  deep_physical_write(address, 0, 0, 3, 1, one_float3());
  EXPECT_NE(p.header->error, 0u);
}

TEST(deep_physical, LightingPointDoesNotBindToContainingOpacity)
{
  std::vector<uint64_t> bytes(deep_physical_pixel_bytes(1) / sizeof(uint64_t));
  const auto address = uint64_t(bytes.data());
  deep_physical_begin(address, 0, 1);
  deep_physical_append(address, 0, 1, 2, 9, .1f, DEEP_BOUNDED_NONSURFACE, 0, 0);
  deep_physical_append(address, 0, 1, 5, 5, 0, DEEP_BOUNDED_NONSURFACE, 0, 0);
  deep_physical_write(address, 0, 1, 5, 2, one_float3(), 0);
  const auto p = deep_physical_pixel(address, 0, 1);
  EXPECT_FLOAT_EQ(p.colours[0].x, 0);
  EXPECT_FLOAT_EQ(p.colours[1].x, 1);
}

TEST(deep_physical, CoincidentSurfaceAndVolumeHaveSeparateLighting)
{
  constexpr int channels = 1;
  std::vector<uint64_t> bytes(deep_physical_pixel_bytes(channels) / sizeof(uint64_t));
  const auto address = uint64_t(bytes.data());
  deep_physical_begin(address, 0, channels);
  deep_physical_append(address, 0, channels, 2, 2, .1f, 0, 0, 0);
  deep_physical_append(address, 0, channels, 2, 2, 0, DEEP_BOUNDED_NONSURFACE, 0, 0);
  deep_physical_write(address, 0, channels, 2, 2, one_float3(), 0);
  const auto p = deep_physical_pixel(address, 0, channels);
  EXPECT_FLOAT_EQ(p.colours[0].x, 0);
  EXPECT_FLOAT_EQ(p.colours[1].x, 1);
}

TEST(deep_physical, BoundedLightingSupportExcludesUnlitFog)
{
  constexpr int channels = 2;
  std::vector<uint64_t> bytes(deep_physical_pixel_bytes(channels) / sizeof(uint64_t));
  const auto address = uint64_t(bytes.data());
  for (int sample = 0; sample < 256; ++sample) {
    deep_physical_begin(address, 0, channels);
    const float scatter = 4 + float(sample % 31) / 31;
    const float other = 7 + float(sample % 37) / 37;
    deep_physical_append(address, 0, channels, scatter, scatter, 0,
                         DEEP_BOUNDED_NONSURFACE, 0, 0);
    deep_physical_write(address, 0, channels, scatter, 2, one_float3(), 0);
    deep_physical_append(address, 0, channels, other, other, 0,
                         DEEP_BOUNDED_NONSURFACE, 0, 0);
    deep_physical_write(address, 0, channels, other, 2, one_float3(), 1);
    deep_physical_append(address, 0, channels, 1, 10, .3f,
                         DEEP_BOUNDED_NONSURFACE, 0, 0);
    deep_physical_finish(address, 0, channels);
  }
  const auto p = deep_physical_pixel(address, 0, channels);
  ASSERT_LE(p.header->count, 32u);
  for (uint i = 0; i < p.header->count; ++i) {
    if (p.colours[DEEP_PHYSICAL_CAPACITY + i].x > 0) {
      EXPECT_GE(p.history[i].z, 4); EXPECT_LE(p.history[i].z_back, 5);
    }
    if (p.colours[3 * DEEP_PHYSICAL_CAPACITY + i].x > 0) {
      EXPECT_GE(p.history[i].z, 7); EXPECT_LE(p.history[i].z_back, 8);
    }
  }
}

CCL_NAMESPACE_END
