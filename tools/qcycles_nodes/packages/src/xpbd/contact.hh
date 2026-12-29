// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <PositionBasedDynamics/PositionBasedDynamics.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <numeric>
#include <stdexcept>
#include <vector>

namespace xp {
using V = Vector3r;
using Tri = std::array<int, 3>;
using Points = std::vector<V>;

inline void require(bool ok, const char *what)
{
  if (!ok) throw std::runtime_error(what);
}

struct Contact {
  V normal = V::Zero(), surface_velocity = V::Zero();
  double depth = 0;
};

/* A swept AABB for each moving triangle plus a binary median split. Bounds
 * stay valid through all linear substeps. Child order and tie-breaks are fixed. */
class Collider {
  struct Box {
    V lo, hi;
    void extend(const Box &r)
    {
      lo = lo.cwiseMin(r.lo);
      hi = hi.cwiseMax(r.hi);
    }
    void add(const V &v) { extend({v, v}); }
    bool touches(const Box &r) const
    {
      return (lo.array() <= r.hi.array()).all() && (hi.array() >= r.lo.array()).all();
    }
  };
  struct Branch {
    Box box;
    int begin, end, left = -1, right = -1;
  };
  const Points &from_, &to_;
  const std::vector<Tri> &tri_;
  std::vector<Box> boxes_;
  std::vector<Branch> tree_;
  std::vector<int> order_;
  Points old_, now_;
  double h_ = 0;
  int64_t remaining_ = 20000000;

  int split(int begin, int end)
  {
    const int id = int(tree_.size());
    Box box = boxes_[order_[begin]];
    for (int i = begin + 1; i < end; ++i) box.extend(boxes_[order_[i]]);
    tree_.push_back({box, begin, end});
    if (end - begin > 6) {
      int axis;
      (box.hi - box.lo).maxCoeff(&axis);
      const int mid = begin + (end - begin) / 2;
      std::nth_element(order_.begin() + begin, order_.begin() + mid, order_.begin() + end,
                       [&](int a, int b) {
                         const double ca = boxes_[a].lo[axis] + boxes_[a].hi[axis];
                         const double cb = boxes_[b].lo[axis] + boxes_[b].hi[axis];
                         return ca == cb ? a < b : ca < cb;
                       });
      const int left = split(begin, mid);
      const int right = split(mid, end);
      tree_[id].left = left;
      tree_[id].right = right;
    }
    return id;
  }

  static bool inside(const V &a, const V &b, const V &c, const V &n, const V &p)
  {
    return (b-a).cross(p-a).dot(n) >= -1e-12 &&
           (c-b).cross(p-b).dot(n) >= -1e-12 &&
           (a-c).cross(p-c).dot(n) >= -1e-12;
  }

  void project(const Tri &face, V &p, const V &prev, double gap, Contact &hit) const
  {
    const auto [i, j, k] = face;
    const V &a = now_[i], &b = now_[j], &c = now_[k];
    const V &u = old_[i], &v = old_[j], &w = old_[k];
    const V area = (b - a).cross(c - a);
    const double twice_area = area.norm();
    if (twice_area < 1e-12) return;
    const V n = area / twice_area;
    const V old_area = (v-u).cross(w-u);
    const double after = (p-a).dot(n);
    const double before = old_area.norm() < 1.e-12 ? after : (prev-u).dot(old_area.normalized());
    const bool crossed = before * after < 0;
    if (!crossed && std::abs(after) >= gap) return;

    // PBD's unsigned point-triangle projection cannot recover the original
    // side after a through-plane step. Test the swept face before projecting.
    V correction = V::Zero();
    if (crossed || std::abs(after) < 1e-10) {
      const double f = crossed ? before / (before-after) : 1.;
      const V x = u + (a-u)*f, y = v + (b-v)*f, z = w + (c-w)*f;
      const V swept = (y-x).cross(z-x);
      if (swept.norm() >= 1.e-12 && inside(x, y, z, swept.normalized(), prev+(p-prev)*f)) {
        const double side = before < 0 ? -1 : 1;
        correction = n * (side * gap - after);
      }
      else if (std::abs(after) >= gap) return;
    }
    if (correction.squaredNorm() < 1e-24) {
      V ca, cb, cc;
      if (!PBD::PositionBasedDynamics::solve_TrianglePointDistanceConstraint(
              p, 1, a, 0, b, 0, c, 0, gap, 1, 0, correction, ca, cb, cc)) return;
    }
    const double depth = correction.norm();
    if (depth < 1e-12) return;
    p += correction;
    // Friction follows the local barycentric surface velocity, not world zero.
    if (depth > hit.depth) {
      const double wb = std::clamp((c-p).cross(a-p).dot(n) / twice_area, 0., 1.);
      const double wc = std::clamp((a-p).cross(b-p).dot(n) / twice_area, 0., 1.-wb);
      hit.surface_velocity = ((1-wb-wc)*(a-u) + wb*(b-v) + wc*(c-w)) / h_;
      hit.normal = correction / depth;
      hit.depth = depth;
    }
  }

  void visit(int index, const Box &box, V &p, const V &prev, double gap, Contact &hit)
  {
    const Branch &branch = tree_[index];
    if (!branch.box.touches(box)) return;
    if (branch.left >= 0) {
      visit(branch.left, box, p, prev, gap, hit);
      visit(branch.right, box, p, prev, gap, hit);
      return;
    }
    remaining_ -= branch.end - branch.begin;
    require(remaining_ >= 0, "COLLISION_BUDGET: simplify collider or reduce substeps");
    for (int k = branch.begin; k < branch.end; ++k) {
      const int f = order_[k];
      if (boxes_[f].touches(box)) project(tri_[f], p, prev, gap, hit);
    }
  }

 public:
  Collider(const Points &previous, const Points &current, const std::vector<Tri> &faces)
      : from_(previous), to_(current), tri_(faces)
  {
    if (faces.empty()) return;
    require(from_.size() == to_.size(), "COLLIDER_MISMATCH");
    old_ = now_ = previous;
    order_.resize(faces.size());
    std::iota(order_.begin(), order_.end(), 0);
    boxes_.reserve(faces.size());
    for (const Tri &t : faces) {
      Box box{from_[t[0]], to_[t[0]]};
      for (int i : t) {
        box.add(from_[i]);
        box.add(to_[i]);
      }
      boxes_.push_back(box);
    }
    split(0, int(faces.size()));
  }

  void substep(double fraction, double h)
  {
    h_ = h;
    old_.swap(now_);
    for (size_t i = 0; i < now_.size(); ++i) now_[i] = from_[i] + (to_[i] - from_[i])*fraction;
  }

  void collide(V &p, const V &prev, double gap, Contact &hit)
  {
    if (tree_.empty()) return;
    Box box{p.cwiseMin(prev), p.cwiseMax(prev)};
    box.lo.array() -= gap;
    box.hi.array() += gap;
    visit(0, box, p, prev, gap, hit);
  }
};
}  // namespace xp
