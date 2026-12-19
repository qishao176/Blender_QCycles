/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */
#pragma once

#include "util/math.h"

CCL_NAMESPACE_BEGIN

/* Tile size is specified on the OUTPUT raster. Use one integer partition for
 * PT, highlight, disk replay and RR. Round a shared boundary only once. */
inline int dlss_boundary(const int pos, const int input, const int output)
{
  return int((int64_t(pos) * output + input / 2) / input);
}

inline int2 dlss_core(const int2 input, const int2 output, const int limit)
{
  const auto axis = [&](int n, int m) {
    if (limit <= 0 || m <= limit) {
      return n;
    }
    /* NGX needs at least 32 output pixels per axis. Integer rounding can
     * otherwise leave a final sliver smaller than the minimum, even when
     * all other tiles are valid. Coalesce it before scheduling PT and RR. */
    int count = min(n, min(max(1, m / 32), int(divide_up(m, limit))));
    int extent = int(divide_up(n, count));
    const auto valid_tail = [&](int span) {
      return count == 1 || dlss_boundary((count - 1) * span, n, m) <= m - 32;
    };
    while (!valid_tail(extent)) {
      count = min(count - 1, int(divide_up(n, extent)));
      extent = int(divide_up(n, count));
    }
    if (count == 1) {
      return n;
    }
    /* Prefer the exact partition. For a prime core, avoid pathological
     * one-pixel EXR blocks without changing the number of render tiles. */
    for (int span = extent; span <= extent + 1 && valid_tail(span); ++span) {
      for (int file = min(span, 128); file >= min(span, 32); --file) {
        if (span % file == 0) {
          return span;
        }
      }
    }
    return extent;
  };
  return make_int2(axis(input.x, output.x), axis(input.y, output.y));
}

inline int dlss_margin(const int2 input, const int2 output, const int2 core)
{
  const auto axis = [&](int n, int m, int span) {
    return n == span ? 32 : min(span / 6, int(int64_t(32) * n / m));
  };
  return input == core ? 0 : min(axis(input.x, output.x, core.x),
                                 axis(input.y, output.y, core.y));
}

CCL_NAMESPACE_END
