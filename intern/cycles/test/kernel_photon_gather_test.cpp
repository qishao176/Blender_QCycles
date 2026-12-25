/* SPDX-FileCopyrightText: 2026 Blender Authors
 * SPDX-License-Identifier: Apache-2.0 */
#ifdef PHOTON_GATHER_STANDALONE
#  define CCL_NAMESPACE_BEGIN namespace ccl {
#  define CCL_NAMESPACE_END }
#endif
#include "kernel/sample/photon_gather.h"
#include <vector>
#include <stdexcept>
#include <cstdio>
#ifndef PHOTON_GATHER_STANDALONE
#  include "testing/testing.h"
#endif
CCL_NAMESPACE_BEGIN
static void test_photon_gather()
{
  for (uint n = 1; n <= 257; ++n) {
    for (uint budget : {0u, 1u, 3u, 16u, 256u, 1024u}) {
      const uint k = budget ? min(n, budget) : n;
      std::vector<uint> inclusion(n, 0);
      for (uint phase = 0; phase < n; ++phase) {
        PhotonGatherSelection selection = photon_gather_selection(n, budget, 0);
        selection.phase = phase;
        uint selected = 0;
        for (uint i = 0; i < n; ++i) {
          if (photon_gather_select(&selection)) {
            ++inclusion[i];
            ++selected;
          }
        }
        if (selected != k) throw std::runtime_error("Gather budget violated");
      }
      for (const uint count : inclusion) {
        if (count != k) throw std::runtime_error("Unequal inclusion probability");
      }
    }
  }
  puts("PHOTON_GATHER_EXHAUSTIVE_PASSED");
}
#ifndef PHOTON_GATHER_STANDALONE
TEST(photon_gather, bounded_equal_inclusion) { EXPECT_NO_THROW(test_photon_gather()); }
#endif
CCL_NAMESPACE_END
#ifdef PHOTON_GATHER_STANDALONE
int main() { ccl::test_photon_gather(); }
#endif
