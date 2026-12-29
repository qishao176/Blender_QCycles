// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "contact.hh"
#include <PositionBasedDynamics/TimeIntegration.h>
#include <PositionBasedDynamics/XPBD.h>
#include <unordered_map>

namespace xp {
struct Options {
  bool rope = false, contacts = true;
  int substeps = 5, iterations = 4;
  double seconds = 0, stretch = 15000, bend = .025, damping = 1.25, gap = .015, friction = .36;
};

struct Edge {
  int a, b;
  double gain;
};

struct Body {
  Points x, velocity, rest, goal, accel;
  std::vector<double> mass;
  std::vector<int> pin, touched;
  std::vector<Edge> edges;
  std::vector<Tri> triangles;
  std::vector<Edge> diagonals;
  std::vector<float> strain;
};

struct Length {
  int a, b;
  double distance, stiffness, lambda = 0;
  void apply(Points &x, const std::vector<double> &w, double h)
  {
    V da, db;
    PBD::XPBD::solve_DistanceConstraint(x[a], w[a], x[b], w[b], distance, stiffness, h,
                                        lambda, da, db);
    x[a] += da;
    x[b] += db;
  }
};

struct Bend {
  int a, b, c, d;
  Matrix4r q;
  double lambda = 0;
  void apply(Points &x, const std::vector<double> &w, double stiffness, double h)
  {
    V da, db, dc, dd;
    // Local coordinates reduce cancellation for flat triangles far from the origin.
    if (PBD::XPBD::solve_IsometricBendingConstraint(
            x[a]-x[c], w[a], x[b]-x[c], w[b], V::Zero(), w[c], x[d]-x[c], w[d],
            q, stiffness, h, lambda, da, db, dc, dd)) {
      x[a] += da;
      x[b] += db;
      x[c] += dc;
      x[d] += dd;
    }
  }
};

inline std::vector<Bend> hinges(const Body &s)
{
  std::vector<Bend> result;
  std::unordered_map<uint64_t, int> opposite;
  opposite.reserve(s.triangles.size() * 2);
  const auto &r = s.rest;
  for (const auto &t : s.triangles) {
    const V u = r[t[1]] - r[t[0]], v = r[t[2]] - r[t[0]];
    require(u.cross(v).norm() > 1.e-8 * std::max(1.e-4, u.norm()*v.norm()),
            "DEGENERATE_FACE: clean the rest mesh");
    for (int k = 0; k < 3; ++k) {
      const int a = t[k], c = t[(k+1)%3], d = t[(k+2)%3];
      const uint64_t key = (uint64_t(std::min(c,d)) << 32) | uint32_t(std::max(c,d));
      auto [it, first] = opposite.emplace(key, a);
      if (first) continue;
      const int b = it->second;
      require(b >= 0 && b != a, "NON_MANIFOLD_CLOTH: split edges or disable bending");
      it->second = -1;
      Bend hinge{a, b, c, d};
      require(PBD::XPBD::init_IsometricBendingConstraint(r[a], r[b], r[c], r[d], hinge.q) &&
              hinge.q.allFinite(), "INVALID_BEND");
      result.push_back(hinge);
    }
  }
  return result;
}

inline void step(Body &s, const Options &o, Collider &wall)
{
  require(o.seconds >= 0 && o.seconds <= .5 && o.substeps >= 1 && o.substeps <= 64 &&
          o.iterations >= 1 && o.iterations <= 64 && o.damping >= 0 && o.damping <= 100 &&
          o.stretch >= 0 && o.stretch <= 1.e9 && o.bend >= 0 && o.bend <= 1.e9 &&
          o.friction >= 0 && o.friction <= 1 && o.gap >= 0 && o.gap <= 10, "INVALID_SETTINGS");
  const int n = int(s.x.size());
  require(n <= 200000 && s.edges.size() <= 600000 && s.triangles.size() <= 400000 &&
          (n + s.edges.size() + s.triangles.size()*4) * o.substeps * o.iterations <= 45000000,
          "SOLVER_BUDGET: reduce mesh resolution, iterations or substeps");
  if (!n) return;
  require(!s.edges.empty() && (o.rope ? s.triangles.empty() : !s.triangles.empty()),
          o.rope ? "ROPE_REQUIRES_LOOSE_EDGES" : "CLOTH_REQUIRES_FACES");
  const Points start = s.x;
  std::vector<double> w(n);
  for (int i = 0; i < n; ++i) {
    require((s.pin[i] == 0 || s.pin[i] == 1) && s.mass[i] >= 1.e-6 && s.mass[i] <= 1.e5 &&
            s.accel[i].norm() <= 1.e5 && s.velocity[i].norm() <= 1.e5, "INVALID_VERTEX_FIELD");
    w[i] = s.pin[i] ? 0. : 1./s.mass[i];
  }
  std::vector<Length> lengths;
  lengths.reserve(s.edges.size() + s.diagonals.size());
  auto constrain = [&](int a, int b, double k) {
    const double rest = (s.rest[a]-s.rest[b]).norm();
    require(rest > 1.e-6, "ZERO_REST_EDGE: merge coincident vertices");
    // The upstream zero-stiffness special case is an unyielding constraint.
    // The user-facing zero instead explicitly disables the corresponding family.
    if (k > 0 && (w[a] || w[b])) lengths.push_back({a, b, rest, k});
  };
  std::vector<std::array<int, 2>> neighbors;
  if (o.rope) neighbors.assign(n, {-1, -1});
  for (const Edge &e : s.edges) {
    require(e.gain >= 0 && e.gain <= 1000, "INVALID_EDGE_GAIN");
    constrain(e.a, e.b, o.stretch*e.gain);
    if (o.rope) {
      for (int i : {e.a, e.b}) {
        auto &row = neighbors[i];
        require(row[1] == -1, "ROPE_BRANCH: split the chain at junctions");
        row[row[0] < 0 ? 0 : 1] = e.a == i ? e.b : e.a;
      }
    }
  }
  for (const Edge &e : s.diagonals) constrain(e.a, e.b, o.stretch*e.gain);
  std::vector<Bend> bends;
  if (o.bend > 0) {
    if (o.rope) {
      // A cable uses second-neighbor distance, no orientation or twist state.
      for (auto row : neighbors) if (row[1] >= 0) constrain(row[0], row[1], o.bend);
    }
    else bends = hinges(s);
  }
  s.touched.assign(n, 0);
  const double h = o.seconds/o.substeps;
  if (h > 0) {
    require(h >= 1.e-9, "DELTA_TIME_TOO_SMALL");
    const double drag = std::exp(-o.damping*h);
    std::vector<Contact> contact(n);
    Points old(n);
    for (int k = 0; k < o.substeps; ++k) {
      const double fraction = (k+1.) / o.substeps;
      wall.substep(fraction, h);
      old = s.x;
      std::fill(contact.begin(), contact.end(), Contact{});
      for (int i = 0; i < n; ++i) {
        if (s.pin[i]) s.x[i] = start[i] + (s.goal[i]-start[i])*fraction;
        else PBD::TimeIntegration::semiImplicitEuler(h, s.mass[i], s.x[i], s.velocity[i], s.accel[i]);
      }
      for (auto &c : lengths) c.lambda = 0;
      for (auto &c : bends) c.lambda = 0;
      for (int pass = 0; pass < o.iterations; ++pass) {
        if (pass % 2 == 0) {
          for (auto &c : lengths) c.apply(s.x, w, h);
          for (auto &c : bends) c.apply(s.x, w, o.bend, h);
        }
        else {
          for (auto c = lengths.rbegin(); c != lengths.rend(); ++c) c->apply(s.x, w, h);
          for (auto c = bends.rbegin(); c != bends.rend(); ++c) c->apply(s.x, w, o.bend, h);
        }
        if (o.contacts && o.gap > 0) {
          for (int i = 0; i < n; ++i)
            if (!s.pin[i]) wall.collide(s.x[i], old[i], o.gap, contact[i]);
        }
      }
      for (int i = 0; i < n; ++i) {
        V &v = s.velocity[i];
        PBD::TimeIntegration::velocityUpdateFirstOrder(h, s.mass[i], s.x[i], old[i], v);
        const Contact &hit = contact[i];
        if (hit.depth > 0) {
          s.touched[i] = 1;
          const V rel = v - hit.surface_velocity;
          const double speed = rel.dot(hit.normal);
          const V tangent = rel - speed*hit.normal;
          const double slip = std::max(0., 1.-o.friction*hit.depth/(h*std::max(1.e-12,tangent.norm())));
          v = hit.surface_velocity + slip*tangent + std::max(0., speed)*hit.normal;
        }
        if (!s.pin[i]) v *= drag;
        require(v.norm() <= 1.e5 && s.x[i].norm() <= 1.e6, "UNSTABLE: check scale, masses or time step");
      }
    }
  }
  s.strain.reserve(s.edges.size());
  for (const auto &e : s.edges) {
    const double r = (s.rest[e.a]-s.rest[e.b]).norm();
    s.strain.push_back(float((s.x[e.a]-s.x[e.b]).norm()/r - 1.));
  }
}
}  // namespace xp
