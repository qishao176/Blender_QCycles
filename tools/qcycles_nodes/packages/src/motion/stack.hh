/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "effects.hh"
#include "trim.hh"
#include <array>

namespace motion::stack {

/* A slot is a stable bank of native input sockets. Sorting its order number
 * never changes the data path of a link, a keyframe, or a driver. */
enum Field {
  Op, Order, Count, X, Y, Turn, ScaleX, ScaleY, PivotX, PivotY, Offset, Amount,
  Seed, Time, Start, End, Fields
};
enum Modifier {
  Empty = 0, Repeat, Transform, Round, Pucker, Twist, Zigzag, Wiggle, Trim,
  TrimSequence, Reverse, Width
};
constexpr int slots = 8;
constexpr size_t point_budget = 262145;
using Params = std::array<double, Fields>;
using Paths = std::vector<Contour>;

inline bool valid(const Paths &paths, size_t &count)
{
  count = 0;
  for (const Contour &path : paths) {
    if (path.knots.size() < 2 || path.knots.size() > point_budget - count) return false;
    count += path.knots.size();
    for (const Knot &k : path.knots) {
      if (!(k.radius >= 0 && k.radius <= 0x1p42)) return false;
      for (const Point p : {k.co, k.left, k.right}) {
        if (!(std::abs(p.x) <= 0x1p42 && std::abs(p.y) <= 0x1p42)) return false;
      }
    }
  }
  return true;
}

/* Always transform anchors and both handles from the incoming contour.
 * Never feed a resampled image, or the last copy, back into the next copy. */
inline bool affine(Paths &paths, const Params &p, int width, int height, size_t points)
{
  const bool repeat = p[Op] == Repeat;
  if (repeat && !(p[Count] >= 0 && p[Count] <= 256 && std::abs(p[Offset]) <= 1e6 &&
                  p[ScaleX] > 0 && p[ScaleY] > 0 && p[Amount] > 0)) return false;
  const int count = repeat ? int(std::round(p[Count])) : 1;
  if (size_t(count) * points > point_budget || std::abs(p[Turn]) > 1e8) return false;
  const double px = width * .5 + p[PivotX], py = height * .5 + p[PivotY];
  if (std::abs(px) > 0x1p42 || std::abs(py) > 0x1p42) return false;
  Paths result;
  result.reserve(paths.size() * count);
  for (int i = 0; i < count; ++i) {
    const double index = repeat ? i + p[Offset] : 1;
    const double sx = repeat ? std::pow(p[ScaleX], index) : p[ScaleX];
    const double sy = repeat ? std::pow(p[ScaleY], index) : p[ScaleY];
    const double rw = repeat ? std::pow(p[Amount], index) : 1;
    if (!(std::abs(sx) <= 1e8 && std::abs(sy) <= 1e8 && rw <= 1e8 &&
          (!repeat || (sx >= 1e-8 && sy >= 1e-8 && rw >= 1e-8)))) return false;
    const double a = p[Turn] * index;
    const double c = std::cos(a), s = std::sin(a);
    const double tx = px + index * p[X], ty = py + index * p[Y];
    auto apply = [&](Point v) {
      const double x = (v.x - px) * sx, y = (v.y - py) * sy;
      return Point{tx + c*x - s*y, ty + s*x + c*y};
    };
    for (const auto &path : paths) {
      auto &copy = result.emplace_back(path);
      if (index == 0) continue;
      for (Knot &k : copy.knots) {
        k.co = apply(k.co);
        k.left = apply(k.left);
        k.right = apply(k.right);
        k.radius *= rw;
      }
    }
  }
  paths.swap(result);
  return true;
}

inline bool slice(Paths &result, const Contour &path, double from, double to)
{
  if (from >= to) return true;
  if (from <= 0 && to >= 1) {
    result.push_back(path);
    return true;
  }
  Contour part;
  if (!motion::trim(path.knots, path.cyclic, from, to, part.knots)) return false;
  if (!part.knots.empty()) result.push_back(std::move(part));
  return true;
}

/* Keep the cubic control points through cuts. A wrapped, closed contour has
 * one join at the original start, while an open contour remains disconnected. */
inline bool trim_paths(Paths &paths, const Params &p)
{
  const double start = std::clamp(p[Start], 0., 1.);
  const double span = std::clamp(p[End], 0., 1.) - start;
  if (span <= 0) {
    paths.clear();
    return true;
  }
  if (span >= 1 || paths.empty()) return true;
  if (std::abs(p[Offset]) > 1e6) return false;
  const double from = start + p[Offset] - std::floor(start + p[Offset]);
  const double to = from + span;
  Paths result;
  if (p[Op] == Trim || paths.size() == 1) {
    for (const auto &path : paths) {
      const size_t old = result.size();
      if (!slice(result, path, from, std::min(1., to)) ||
          !slice(result, path, 0, to - 1)) return false;
      if (path.cyclic && result.size() == old + 2) {
        auto &first = result[old].knots;
        const auto &second = result[old+1].knots;
        first.back().right = second.front().right;
        first.insert(first.end(), second.begin()+1, second.end());
        result.pop_back();
      }
    }
  }
  else {
    /* In sequence mode all splines and copies share a single arc-length
     * domain, in the order the preceding modifiers actually produced. */
    trim_detail::Measure measure;
    std::vector<double> offsets{0};
    for (const auto &path : paths) {
      const auto &v = path.knots;
      double end = offsets.back();
      for (size_t i = 0; i < v.size() - (path.cyclic ? 0 : 1); ++i) {
        const auto &a = v[i], &b = v[(i+1)%v.size()];
        const double len = measure.length({a.co, a.right, b.left, b.co});
        if (len < 0) return false;
        end += len;
      }
      offsets.push_back(end);
    }
    for (int lap = 0; lap < 2; ++lap) {
      const double begin = (from - lap) * offsets.back();
      const double end = (to - lap) * offsets.back();
      if (end <= 0) break;
      for (size_t i = 0; i < paths.size() && offsets[i] < end; ++i) {
        const double a = offsets[i], b = offsets[i+1];
        if (b <= begin || b <= a) continue;
        if (!slice(result, paths[i], (begin-a)/(b-a), (end-a)/(b-a))) return false;
      }
    }
  }
  paths.swap(result);
  return true;
}

inline bool modify(Paths &paths, const Params &p, int w, int h, size_t points)
{
  Style style{};
  style.ridges = 1;
  switch (int(p[Op])) {
    case Repeat:
    case Transform:
      return affine(paths, p, w, h, points);
    case Round:
      if (p[Amount] < 0) return false;
      style.corner = p[Amount];
      break;
    case Pucker:
      style.pucker = p[Amount] / 100.;
      break;
    case Twist:
      style.twist = p[Turn];
      break;
    case Zigzag:
      style.zigzag = p[Amount];
      style.ridges = p[Count];
      break;
    case Wiggle:
      style.wiggle = p[Amount];
      style.time = p[Time];
      style.seed = p[Seed];
      break;
    case Trim:
    case TrimSequence:
      return trim_paths(paths, p);
    case Reverse:
      for (auto &path : paths) {
        auto &v = path.knots;
        std::reverse(v.begin() + (path.cyclic ? 1 : 0), v.end());
        for (Knot &k : v) std::swap(k.left, k.right);
      }
      return true;
    case Width:
      if (p[Start] < 0 || p[End] < 0) return false;
      for (auto &path : paths) {
        auto &v = path.knots;
        for (size_t i = 0; i < v.size(); ++i) {
          const double t = double(i)/(v.size()-1);
          v[i].radius *= (1-t) * p[Start] + t * p[End];
        }
      }
      return true;
    default:
      return false;
  }
  return motion::deform(paths, style);
}

template<class Read>
bool apply(Paths &paths, int width, int height, Read value)
{
  std::array<Params, slots> layers;
  std::array<const Params *, slots> order{};
  for (int i = 0; i < slots; ++i) {
    Params &p = layers[i];
    for (int j = 0; j < Fields; ++j) {
      p[j] = value(i * Fields + j);
      if (!std::isfinite(p[j])) return false;
    }
    if (std::abs(p[Op]) > Width || std::trunc(p[Op]) != p[Op] ||
        p[Order] < 0 || p[Order] > slots || std::trunc(p[Order]) != p[Order]) return false;
    // Detached layers retain the socket bindings but take no part in evaluation.
    if (p[Order] == 0) continue;
    const int index = int(p[Order]) - 1;
    if (!p[Op] || order[index]) return false;
    order[index] = &p;
  }
  size_t points;
  if (!valid(paths, points)) return false;
  for (const Params *layer : order) {
    if (layer && (*layer)[Op] > 0) {
      if (!modify(paths, *layer, width, height, points) || !valid(paths, points)) return false;
    }
  }
  return true;
}

}  // namespace motion::stack
