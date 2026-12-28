/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "raster.hh"

namespace motion {
namespace trim_detail {

struct Cubic {
  Point a, b, c, d;
};

inline Point lerp(Point a, Point b, double t)
{
  return {a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t};
}

inline void split(Cubic q, double t, Cubic &left, Cubic &right)
{
  const Point ab = lerp(q.a, q.b, t), bc = lerp(q.b, q.c, t), cd = lerp(q.c, q.d, t);
  const Point l = lerp(ab, bc, t), r = lerp(bc, cd, t), p = lerp(l, r, t);
  left = {q.a, ab, l, p};
  right = {p, r, cd, q.d};
}

inline double distance(Point a, Point b)
{
  return std::hypot(b.x - a.x, b.y - a.y);
}

struct Measure {
  size_t visits = 1048576;

  /* The chord and control polygon bound the arc from below and above. */
  double length(Cubic q, int depth = 0)
  {
    if (!visits) {
      return -1;
    }
    --visits;
    const double lower = distance(q.a, q.d);
    const double upper = distance(q.a, q.b) + distance(q.b, q.c) + distance(q.c, q.d);
    if (upper - lower <= 1e-5 + 1e-8 * upper) {
      return (lower + upper) * 0.5;
    }
    if (depth >= 32) {
      return -1;
    }
    Cubic l, r;
    split(q, 0.5, l, r);
    const double a = length(l, depth + 1);
    if (a < 0) {
      return -1;
    }
    const double b = length(r, depth + 1);
    return b < 0 ? -1 : a + b;
  }

  /* Even a straight cubic can have nonuniform speed. Invert arc length
   * only for cut points, keeping the original handles everywhere else. */
  double parameter(Cubic q, double target)
  {
    double lo = 0, hi = 1;
    for (int i = 0; i < 54; ++i) {
      Cubic l, r;
      split(q, 0.5, l, r);
      const double left = length(l);
      if (left < 0) {
        return -1;
      }
      const double mid = (lo + hi) * 0.5;
      if (std::abs(target - left) <= 1e-6) {
        return mid;
      }
      if (target < left) {
        q = l;
        hi = mid;
      }
      else {
        target -= left;
        q = r;
        lo = mid;
      }
    }
    return (lo + hi) * 0.5;
  }
};

}  // namespace trim_detail

/* Progress is measured in pixel space. A cyclic input includes its closing
 * segment. The result is always open, with no wrapping across the seam. */
inline bool trim(const std::vector<Knot> &input,
                 bool cyclic,
                 double start,
                 double end,
                 std::vector<Knot> &output)
{
  using namespace trim_detail;
  if (!std::isfinite(start) || !std::isfinite(end)) {
    return false;
  }
  start = std::clamp(start, 0.0, 1.0);
  end = std::clamp(end, 0.0, 1.0);
  if (start >= end || input.size() < 2) {
    output.clear();
    return true;
  }
  const size_t n = input.size() - (cyclic ? 0 : 1);
  if (n > 262144) {
    return false;
  }
  for (const Knot &k : input) {
    for (Point p : {k.left, k.co, k.right}) {
      if (!(std::abs(p.x) <= 0x1p42 && std::abs(p.y) <= 0x1p42)) {
        return false;
      }
    }
  }
  auto segment = [&](size_t i) {
    const Knot &a = input[i], &b = input[(i + 1) % input.size()];
    return Cubic{a.co, a.right, b.left, b.co};
  };

  Measure measure;
  std::vector<double> offsets(n + 1, 0.0);
  for (size_t i = 0; i < n; ++i) {
    const double len = measure.length(segment(i));
    if (len < 0) {
      return false;
    }
    offsets[i + 1] = offsets[i] + len;
  }
  const double from = start * offsets.back(), to = end * offsets.back();
  std::vector<Knot> result;
  for (size_t i = 0; i < n && offsets[i] < to; ++i) {
    const double a = offsets[i], b = offsets[i + 1];
    if (b <= from || b <= a) {
      continue;
    }
    Cubic q = segment(i), discarded;
    const double t0 = from <= a ? 0 : measure.parameter(q, from - a);
    const double t1 = to >= b ? 1 : measure.parameter(q, to - a);
    if (t0 < 0 || t1 < 0) {
      return false;
    }
    if (t0 >= t1) {
      continue;
    }
    if (t1 < 1) {
      split(q, t1, q, discarded);
    }
    if (t0 > 0) {
      split(q, t0 / t1, discarded, q);
    }
    const double ra = input[i].radius, rb = input[(i + 1) % input.size()].radius;
    if (result.empty()) {
      result.push_back({q.a, q.a, q.b, ra + (rb - ra) * t0});
    }
    else {
      result.back().right = q.b;
    }
    result.push_back({q.c, q.d, q.d, ra + (rb - ra) * t1});
  }
  output.swap(result);
  return true;
}

}  // namespace motion
