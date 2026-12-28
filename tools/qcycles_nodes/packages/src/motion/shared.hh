/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <cmath>

namespace motion {
struct Point {
  double x, y;
};

namespace scan {
/* Keep the subpixel interval endpoints identical on both devices. Signed
 * differences wrap modulo 2^64 and sum to exactly zero outside the shape.
 * Downstream shading treats even a tiny positive mask as covered. */
constexpr unsigned long long one = 1ull << 44;
#if defined(__CUDACC__)
__host__ __device__
#endif
inline unsigned long long fraction(double x)
{
  return static_cast<unsigned long long>(x * one + .5);
}

#if defined(__CUDACC__)
__host__ __device__
#endif
inline double smaller(double a, double b) { return a < b ? a : b; }
#if defined(__CUDACC__)
__host__ __device__
#endif
inline double larger(double a, double b) { return a > b ? a : b; }

struct Span {
  double l, r;
};

struct Edge {
  Point a, b;
  double ra, rb;
  int first, limit;
  bool closed;
  int winding;
  Point normals[2]{};

  /* A linear radius sweep is the convex hull of two disks. Its straight
   * boundaries are their two external tangents, unless one contains the other. */
  void tangents()
  {
    const double dx = b.x - a.x, dy = b.y - a.y;
    const double len = std::hypot(dx, dy);
    if (len <= std::abs(ra - rb)) {
      return;
    }
    const double u = (ra - rb) / len;
    const double v = std::sqrt(larger(0.0, 1.0 - u * u));
    normals[0] = {(dx * u - dy * v) / len, (dy * u + dx * v) / len};
    normals[1] = {(dx * u + dy * v) / len, (dy * u - dx * v) / len};
  }

#if defined(__CUDACC__)
  __device__ __host__
#endif
  bool capsule(double y, Span &cut) const
  {
    cut = {1.e100, -1.e100};
    auto disk = [&](Point p, double radius) {
      const double dy = std::abs(y - p.y);
      if (dy <= radius) {
        const double dx = std::sqrt((radius - dy) * (radius + dy));
        cut.l = smaller(cut.l, p.x - dx);
        cut.r = larger(cut.r, p.x + dx);
      }
    };
    disk(a, ra);
    disk(b, rb);
    for (const Point n : normals) {
      const double y0 = a.y + ra * n.y, y1 = b.y + rb * n.y;
      if (y0 != y1 && y >= smaller(y0, y1) && y <= larger(y0, y1)) {
        const double t = (y - y0) / (y1 - y0);
        const double x = a.x + t * (b.x - a.x) + n.x * (ra + t * (rb - ra));
        cut.l = smaller(cut.l, x);
        cut.r = larger(cut.r, x);
      }
    }
    return cut.l < cut.r;
  }
};

}  // namespace scan

struct Copy {
  double px, py, tx, ty, c, s, scale;
  int x, y, width, height;
  float opacity;
};

struct Color {
  float v[4];
};
struct Paint {
  Color a, b;
  double dx, dy, length, shift, cx;
  float opacity;
  int kind;
};

}  // namespace motion

namespace motion {
struct Relief {
  int width, height;
  int x0, y0, x1, y1;
  int origin, du, dv, w, h;
  double reach, slope, inv, lx, ly, bevel;
};
}
