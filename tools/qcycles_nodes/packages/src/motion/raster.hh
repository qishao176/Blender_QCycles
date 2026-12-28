/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <vector>

namespace motion {

struct Point {
  double x, y;
};

struct Knot {
  Point left, co, right;
};

namespace scan {

/* Integrate the exact horizontal coverage of each sub-row. Interior runs are
 * represented by two differences, so a wide span doesn't cost width * samples. */
constexpr int samples = 32;
constexpr double tolerance = 1.0 / 64.0;

struct Row {
  std::vector<double> delta;
  int width, first, last;

  Row(int width, bool enabled)
      : delta(enabled ? size_t(width) + 2 : 0), width(width), first(width), last(0)
  {
  }

  void add(double l, double r)
  {
    l = std::max(0.0, l);
    r = std::min(double(width), r);
    if (r <= l) {
      return;
    }
    const int a = int(l), b = int(r);
    const double f = l - a, g = r - b;
    delta[a] += 1.0 - f;
    delta[size_t(a) + 1] += f;
    delta[b] -= 1.0 - g;
    delta[size_t(b) + 1] -= g;
    first = std::min(first, a);
    last = std::max(last, b);
  }

  void finish(float *dst)
  {
    if (first >= width) {
      return;
    }
    double sum = 0.0;
    for (int x = first; x < width && x <= last; ++x) {
      sum += delta[x];
      dst[x] = float(std::clamp(sum / samples, 0.0, 1.0));
    }
    std::fill(delta.begin() + first, delta.begin() + last + 2, 0.0);
    first = width;
    last = 0;
  }
};

struct Span {
  double l, r;
};

struct Edge {
  Point a, b, normal;
  int first, limit;

  /* Horizontal section of the Minkowski sum of a segment and a disk.
   * Its extrema lie on an endpoint disk or one of the parallel sides. */
  void capsule(double y, double radius, std::vector<Span> &spans) const
  {
    if (y < a.y - radius || y >= b.y + radius) {
      return;
    }
    Span cut{std::numeric_limits<double>::max(), std::numeric_limits<double>::lowest()};
    for (const Point p : {a, b}) {
      const double dy = std::abs(y - p.y);
      if (dy <= radius) {
        const double dx = std::sqrt((radius - dy) * (radius + dy));
        cut.l = std::min(cut.l, p.x - dx);
        cut.r = std::max(cut.r, p.x + dx);
      }
    }
    if (b.y > a.y) {
      for (const double side : {-1.0, 1.0}) {
        const double t = (y - a.y - side * normal.y) / (b.y - a.y);
        if (t >= 0 && t <= 1) {
          const double x = a.x + side * normal.x + t * (b.x - a.x);
          cut.l = std::min(cut.l, x);
          cut.r = std::max(cut.r, x);
        }
      }
    }
    if (cut.l < cut.r) {
      spans.push_back(cut);
    }
  }
};

inline Point midpoint(const Point a, const Point b)
{
  return {(a.x + b.x) * 0.5, (a.y + b.y) * 0.5};
}

/* Distance to the finite chord also catches collinear overshoots. */
inline bool near_chord(const Point p, const Point a, const Point b)
{
  const double x = b.x - a.x, y = b.y - a.y;
  const double d = x * x + y * y;
  const double u = d > 0 ? std::clamp(((p.x - a.x) * x + (p.y - a.y) * y) / d, 0.0, 1.0) : 0;
  const double dx = p.x - a.x - u * x, dy = p.y - a.y - u * y;
  return dx * dx + dy * dy <= tolerance * tolerance;
}

struct Path {
  int width, height;
  double radius;
  std::vector<Edge> edges;
  /* Bound subdivision scratch memory and the number of candidate edge/row
   * pairs per request, including broad strokes. Never truncate a contour. */
  uint64_t remaining = 4000000;
  size_t subdivisions = 262144;

  bool flatten(Point a, Point b, Point c, Point d, int depth = 0)
  {
    if (!subdivisions) {
      return false;
    }
    --subdivisions;
    if (std::max({a.y, b.y, c.y, d.y}) < -radius ||
        std::min({a.y, b.y, c.y, d.y}) > height + radius)
    {
      return true;
    }
    /* Outside a vertical clip boundary only crossing parity matters. The
     * chord has the same parity as a cubic entirely on that side. */
    if (std::max({a.x, b.x, c.x, d.x}) < -radius ||
        std::min({a.x, b.x, c.x, d.x}) > width + radius ||
        (near_chord(b, a, d) && near_chord(c, a, d)))
    {
      if (d.y < a.y) {
        std::swap(a, d);
      }
      const int first = int(std::clamp(a.y - radius, 0.0, double(height)));
      const int limit = int(std::ceil(std::clamp(d.y + radius, 0.0, double(height))));
      if (first == limit) {
        return true;
      }
      if (uint64_t(limit - first) > remaining) {
        return false;
      }
      remaining -= uint64_t(limit - first);
      const double dx = d.x - a.x, dy = d.y - a.y;
      const double len = std::sqrt(dx * dx + dy * dy);
      const double scale = len > 0.0 ? radius / len : 0.0;
      edges.push_back({a, d, {-dy * scale, dx * scale}, first, limit});
      return true;
    }
    if (depth >= 32) {
      return false;
    }
    const Point ab = midpoint(a, b), bc = midpoint(b, c), cd = midpoint(c, d);
    const Point left = midpoint(ab, bc), right = midpoint(bc, cd), mid = midpoint(left, right);
    return flatten(a, ab, left, mid, depth + 1) && flatten(mid, right, cd, d, depth + 1);
  }
};

}  // namespace scan

/* Tight float masks, origin at the bottom left edge of the image. The caller
 * owns the two distinct outputs, either of which may be null. Scratch allocation
 * failures propagate to the Worker boundary. A failed request is not published. */
inline bool raster(const std::vector<Knot> &knots,
                   bool cyclic,
                   int width,
                   int height,
                   double stroke_width,
                   float *fill,
                   float *stroke)
{
  if (width <= 0 || height <= 0 || knots.size() < 2 ||
      size_t(width) > std::numeric_limits<size_t>::max() / sizeof(float) / size_t(height) ||
      !std::isfinite(stroke_width) || stroke_width < 0 || stroke_width > 0x1p42 ||
      (fill && fill == stroke))
  {
    return false;
  }
  for (const Knot &k : knots) {
    for (const Point p : {k.left, k.co, k.right}) {
      /* Keep sub-pixel precision after coordinate arithmetic. */
      if (!(std::abs(p.x) <= 0x1p42 && std::abs(p.y) <= 0x1p42)) {
        return false;
      }
    }
  }
  const size_t pixels = size_t(width) * size_t(height);
  if (fill) {
    std::fill_n(fill, pixels, 0.0f);
  }
  if (stroke) {
    std::fill_n(stroke, pixels, 0.0f);
  }
  const bool paint = fill && cyclic;
  const double radius = stroke ? stroke_width * 0.5 : 0;
  if (!paint && !radius) {
    return true;
  }
  scan::Path path{width, height, radius, {}};
  const size_t count = knots.size() - (cyclic ? 0 : 1);
  for (size_t i = 0; i < count; ++i) {
    const auto &a = knots[i], &b = knots[(i + 1) % knots.size()];
    if (!path.flatten(a.co, a.right, b.left, b.co)) {
      return false;
    }
  }

  auto &edges = path.edges;
  std::sort(edges.begin(), edges.end(), [](const scan::Edge &a, const scan::Edge &b) {
    return a.first < b.first;
  });
  std::vector<const scan::Edge *> active;
  std::vector<double> crossings;
  std::vector<scan::Span> spans;
  scan::Row inside(width, paint), outline(width, radius > 0.0);
  size_t next = 0;
  for (int row = 0; row < height; ++row) {
    active.erase(std::remove_if(active.begin(), active.end(),
                                [row](const scan::Edge *e) { return e->limit <= row; }),
                 active.end());
    if (active.empty()) {
      if (next == edges.size()) {
        break;
      }
      row = edges[next].first;
    }
    while (next < edges.size() && edges[next].first <= row) {
      active.push_back(&edges[next++]);
    }
    for (int k = 0; k < scan::samples; ++k) {
      const double y = row + (k + 0.5) / scan::samples;
      crossings.clear();
      spans.clear();
      for (const scan::Edge *e : active) {
        if (paint && y >= e->a.y && y < e->b.y) {
          const double t = (y - e->a.y) / (e->b.y - e->a.y);
          crossings.push_back(e->a.x + t * (e->b.x - e->a.x));
        }
        if (radius) {
          e->capsule(y, radius, spans);
        }
      }
      if (!crossings.empty()) {
        if (crossings.size() % 2) {
          return false;
        }
        std::sort(crossings.begin(), crossings.end());
        for (size_t i = 0; i < crossings.size(); i += 2) {
          inside.add(crossings[i], crossings[i + 1]);
        }
      }
      /* Union the intervals before integrating so joins and self-overlaps
       * cannot darken the stroke. */
      if (!spans.empty()) {
        std::sort(spans.begin(), spans.end(),
                  [](scan::Span a, scan::Span b) { return a.l < b.l; });
        scan::Span run = spans.front();
        for (size_t i = 1; i < spans.size(); ++i) {
          if (spans[i].l > run.r) {
            outline.add(run.l, run.r);
            run = spans[i];
          }
          else {
            run.r = std::max(run.r, spans[i].r);
          }
        }
        outline.add(run.l, run.r);
      }
    }
    const size_t start = size_t(width) * row;
    if (paint) {
      inside.finish(fill + start);
    }
    if (radius) {
      outline.finish(stroke + start);
    }
  }
  return true;
}

}  // namespace motion
