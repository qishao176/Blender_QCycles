/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "effects.hh"

namespace motion {

/* Discrete socket values are rounded. The pattern consists of three pairs
 * of dash and gap lengths in pixels. A zero-length dash disables its pair. */
struct StrokeStyle {
  double cap, join, miter;
  double pattern[6];
  double phase;
};

namespace stroke_detail {

inline Point plus(Point p, Point d, double scale)
{
  return {p.x + d.x * scale, p.y + d.y * scale};
}

inline Point normal(Point t)
{
  return {-t.y, t.x};
}

inline Point neg(Point t)
{
  return {-t.x, -t.y};
}

struct Interval {
  double from, to;
};

/* Construct a union of consistently counterclockwise pieces. Independent
 * trapezoids do not fold over when a path doubles back, or when two dashes
 * are closer than their cap radius. Rasterize these pieces with nonzero fill.
 * Keep the original contours separate for the even-odd interior mask. */
struct Builder {
  std::vector<Contour> &out;
  const StrokeStyle &style;
  int cap, join;
  size_t remaining = 200000, cycles = 65536;
  StrokeBuilder curve;
  std::vector<Interval> runs;

  bool polygon(std::initializer_list<Point> points)
  {
    if (points.size() > remaining) return false;
    remaining -= points.size();
    Contour &c = out.emplace_back();
    c.cyclic = true;
    c.knots.reserve(points.size());
    for (Point p : points) c.knots.push_back({p, p, p});
    return true;
  }

  /* Counterclockwise wedge, using the exact two supplied seam points. */
  bool sector(Point p, double r, Point a, Point b, double angle)
  {
    const int n = std::max(1, int(std::ceil(angle * 8.0 / tau)));
    if (remaining < size_t(n + 2)) return false;
    remaining -= n + 2;
    Contour &c = out.emplace_back();
    c.cyclic = true;
    c.knots.reserve(n + 2);
    c.knots.push_back({p, p, p});
    Point q = plus(p, a, r);
    c.knots.push_back({q, q, q});
    const double step = angle / n;
    const double h = r * (4.0 / 3.0) * std::tan(step * 0.25);
    const double x = std::cos(step), y = std::sin(step);
    for (int i = 1; i <= n; ++i) {
      c.knots.back().right = plus(q, normal(a), h);
      a = i == n ? b : Point{x * a.x - y * a.y, y * a.x + x * a.y};
      q = plus(p, a, r);
      c.knots.push_back({plus(q, normal(a), -h), q, q});
    }
    return true;
  }

  bool endpoint(Point p, double r, Point outward)
  {
    if (!r || cap == 0) return true;
    const Point n = normal(outward);
    if (cap == 1) return sector(p, r, neg(n), n, tau * 0.5);
    const Point a = plus(p, n, -r), b = plus(p, n, r);
    return polygon({a, plus(a, outward, r), plus(b, outward, r), b});
  }

  bool corner(Point p, double r, Point before, Point after)
  {
    if (!r) return true;
    const double cross = before.x * after.y - before.y * after.x;
    const double dot = std::clamp(before.x * after.x + before.y * after.y, -1.0, 1.0);
    if (cross == 0 && dot >= 0) return true;
    const Point a = cross >= 0 ? neg(normal(before)) : normal(after);
    const Point b = cross >= 0 ? neg(normal(after)) : normal(before);
    const Point u = plus(p, a, r), v = plus(p, b, r);
    if (join == 1 && r * (1.0 - dot) > scan::tolerance) {
      return sector(p, r, a, b, std::atan2(std::abs(cross), dot));
    }
    // A miter is allowed only if its length, in local half-widths, is
    // within the limit. At a cusp the unbounded tip becomes a bevel.
    if (join == 0 && 1.0 + dot >= 2.0 / (style.miter * style.miter)) {
      const Point bisector{a.x + b.x, a.y + b.y};
      return polygon({p, u, plus(p, bisector, r / (1.0 + dot)), v});
    }
    return polygon({p, u, v});
  }

  bool pattern(double from, double to)
  {
    runs.clear();
    double period = 0;
    bool gap = false;
    const double *d = style.pattern;
    for (int j = 0; j < 6; j += 2) {
      if (d[j] > 0) {
        period += d[j] + d[j + 1];
        gap |= d[j + 1] > 0;
      }
    }
    if (!gap) {
      runs.push_back({from, to});
      return true;
    }
    // The phase lives in the source path's coordinate system. Changing
    // the trim range reveals the pattern without sliding existing dashes.
    double phase = std::fmod(from - std::fmod(style.phase, period), period);
    if (phase < 0) phase += period;
    double x = from - phase;
    while (x < to) {
      if (!cycles || x + period <= x) return false;
      --cycles;
      const double prev = x;
      for (int j = 0; j < 6; j += 2) {
        if (!d[j]) continue;
        const double a = std::max(from, x), b = std::min(to, x + d[j]);
        if (b > a) {
          if (!runs.empty() && a <= runs.back().to) runs.back().to = b;
          else runs.push_back({a, b});
        }
        x += d[j];
        x += d[j + 1];
      }
      if (x <= prev) return false;
    }
    return true;
  }

  bool build(const Contour &path, double width, double start, double end)
  {
    const auto &v = path.knots;
    if (v.size() < 2) return false;
    for (const Knot &k : v) {
      if (!(k.radius >= 0 && k.radius * width <= 0x1p42)) return false;
      for (const Point p : {k.co, k.left, k.right}) {
        if (!(std::abs(p.x) <= 0x1p42 && std::abs(p.y) <= 0x1p42)) return false;
      }
    }
    auto &samples = curve.samples;
    samples.clear();
    samples.push_back({v.front().co, v.front().radius * width, 0});
    for (size_t i = 0; i < v.size() - (path.cyclic ? 0 : 1); ++i) {
      const Knot &a = v[i], &b = v[(i + 1) % v.size()];
      if (!curve.flatten(a.co, a.right, b.left, b.co, a.radius * width, b.radius * width))
        return false;
    }
    const double length = samples.back().length;
    if (!length) return true;
    if (!pattern(length * start, length * end)) return false;
    if (runs.empty()) return true;
    // A visible dash can cross the seam. In that case the two pieces
    // at the seam get one join instead of two overlapping end caps.
    const bool seam = path.cyclic && runs.front().from == 0 && runs.back().to == length;
    Point first{}, prev{};
    for (const Interval &interval : runs) {
      auto it = std::upper_bound(samples.begin(), samples.end(), interval.from,
          [](double pos, const StrokeBuilder::Sample &v) { return pos < v.length; });
      for (double x = interval.from; x < interval.to; ++it) {
        if (it == samples.end() || it->length <= x) return false;
        const auto &a = *(it - 1), &b = *it;
        const double y = std::min(interval.to, b.length);
        const double f = (x - a.length) / (b.length - a.length);
        const double g = (y - a.length) / (b.length - a.length);
        const Point p = f == 0 ? a.p : mix(a.p, b.p, f);
        const Point q = g == 1 ? b.p : mix(a.p, b.p, g);
        const double r = a.r + f * (b.r - a.r), s = g == 1 ? b.r : a.r + g * (b.r - a.r);
        const double len = distance(a.p, b.p);
        if (!len) return false;
        const Point t{(b.p.x - a.p.x) / len, (b.p.y - a.p.y) / len};
        const Point n = normal(t);
        if (x == interval.from) {
          if (seam && x == 0) first = t;
          else if (!endpoint(p, r, neg(t))) return false;
        }
        else if (!corner(p, r, prev, t)) return false;
        if ((r || s) && !polygon({plus(p, n, -r), plus(q, n, -s),
                                  plus(q, n, s), plus(p, n, r)})) return false;
        if (y == interval.to) {
          if (seam && y == length) {
            if (!corner(q, s, t, first)) return false;
          }
          else if (!endpoint(q, s, t)) return false;
        }
        x = y;
        prev = t;
      }
    }
    return true;
  }
};

}  // namespace stroke_detail

inline bool expand_stroke(const std::vector<Contour> &paths,
                          double width,
                          double start,
                          double end,
                          const StrokeStyle &style,
                          std::vector<Contour> &out)
{
  if (!(std::isfinite(width) && width >= 0 && width <= 0x1p42 &&
        start >= 0 && start <= 1 && end >= 0 && end <= 1 &&
        std::isfinite(style.cap) && std::isfinite(style.join) &&
        style.miter >= 1 && style.miter <= 1024 && std::isfinite(style.phase))) return false;
  for (double d : style.pattern) {
    if (!(d >= 0 && d <= 0x1p42)) return false;
  }
  if (end <= start || !width) return true;
  const auto mode = [](double v) { return int(std::round(std::clamp(v, 0.0, 2.0))); };
  stroke_detail::Builder builder{out, style, mode(style.cap), mode(style.join)};
  for (const Contour &path : paths) {
    if (!builder.build(path, width * 0.5, start, end)) return false;
  }
  return true;
}

}  // namespace motion
