// SPDX-FileCopyrightText: 2019 Blender Authors
// SPDX-FileCopyrightText: 2026 QCycles contributors
// SPDX-License-Identifier: GPL-3.0-or-later
//
// The field optimization and boundary constraints follow Blender's
// intern/quadriflow/quadriflow_capi.cpp (GPL-2.0-or-later). This adapter only
// uses the standalone solver and owns its input validation and output topology.
#include "solver.hh"

#include <algorithm>
#include <cmath>
#include <limits>
#include <numeric>
#include <unordered_map>

#include "optimizer.hpp"
#include "parametrizer.hpp"

namespace remesh {
namespace {
using Eigen::Vector3d;
using qflow::Optimizer;
using qflow::Parametrizer;

Vector3d position(const Point &p)
{
  return Vector3d(p[0], p[1], p[2]);
}

// The worker sees the immutable source. The Blender group triangulates faces
// without changing vertex order. Resolve equal distances by the lowest index.
class SourceIndex {
  std::span<const Point> points;
  std::vector<int> order;

  void split(int start, int end, int axis)
  {
    if (end - start <= 12) return;
    const int mid = (start + end) / 2;
    std::nth_element(order.begin() + start, order.begin() + mid, order.begin() + end,
                     [&](int a, int b) { return points[a][axis] < points[b][axis]; });
    split(start, mid, (axis + 1) % 3);
    split(mid + 1, end, (axis + 1) % 3);
  }

  void search(int start, int end, int axis, const Point &p, double &best, int &index) const
  {
    const auto consider = [&](int id) {
      const double d2 = (position(points[id]) - position(p)).squaredNorm();
      if (d2 < best || (d2 == best && id < index)) {
        best = d2;
        index = id;
      }
    };
    if (end - start <= 12) {
      for (int j = start; j < end; ++j) consider(order[j]);
      return;
    }
    const int mid = (start + end) / 2;
    consider(order[mid]);
    const double delta = double(p[axis]) - points[order[mid]][axis];
    const int next = (axis + 1) % 3;
    if (delta < 0) {
      search(start, mid, next, p, best, index);
      if (delta * delta <= best) search(mid + 1, end, next, p, best, index);
    }
    else {
      search(mid + 1, end, next, p, best, index);
      if (delta * delta <= best) search(start, mid, next, p, best, index);
    }
  }

 public:
  explicit SourceIndex(std::span<const Point> source) : points(source), order(source.size())
  {
    std::iota(order.begin(), order.end(), 0);
    split(0, int(order.size()), 0);
  }

  int nearest(const Point &p) const
  {
    double best = std::numeric_limits<double>::infinity();
    int index = -1;
    search(0, int(order.size()), 0, p, best, index);
    return index;
  }
};

struct Sets {
  std::vector<int> parent;
  explicit Sets(size_t n) : parent(n, -1) {}
  int find(int i)
  {
    while (parent[i] >= 0) {
      if (parent[parent[i]] >= 0) parent[i] = parent[parent[i]];
      i = parent[i];
    }
    return i;
  }
  void join(int a, int b)
  {
    a = find(a);
    b = find(b);
    if (a == b) return;
    if (parent[a] > parent[b]) std::swap(a, b);
    parent[a] += parent[b];
    parent[b] = a;
  }
};

struct Topology {
  int euler, components;
  bool open;
  bool operator==(const Topology &) const = default;
};

// Test oriented edge incidence and connected corner fans. A pair of surfaces
// touching at just one vertex is not a valid input even when no edge has >2 faces.
bool validate(const Input &m, int sides, Topology &topology, Result *attributes = nullptr)
{
  const int nv = int(m.positions.size()), ne = int(m.edges.size());
  const int nf = int(m.starts.size()) - 1, nc = int(m.corners.size());
  if (nv < sides || nf < 1 || nc != sides * nf || nc != int(m.corner_edges.size()) ||
      m.starts[nf] != nc) {
    return false;
  }
  for (const auto &p : m.positions) {
    for (float x : p) {
      if (!std::isfinite(x) || std::abs(x) >= 1e30f) return false;
    }
  }
  auto next = [sides](int i) { return i + 1 - ((i % sides == sides - 1) ? sides : 0); };
  std::vector<int> first(nv, -1), twin(ne, -1);
  Sets fans(nc), shells(nv);
  for (int f = 0; f < nf; ++f) {
    if (m.starts[f] != sides * f) return false;
    Vector3d p[4];
    for (int j = 0; j < sides; ++j) {
      const int k = sides * f + j;
      const int a = m.corners[k], b = m.corners[next(k)], e = m.corner_edges[k];
      if (a < 0 || a >= nv || b < 0 || b >= nv || e < 0 || e >= ne || a == b ||
          (sides == 4 && a == m.corners[next(next(k))])) {
        return false;
      }
      const auto &[u, v] = m.edges[e];
      if (!((a == u && b == v) || (a == v && b == u))) return false;
      if (first[a] < 0) first[a] = k;
      if (twin[e] == -1) {
        twin[e] = k;
        shells.join(a, b);
      }
      else {
        const int t = twin[e];
        if (t < 0 || m.corners[t] != b || m.corners[next(t)] != a) return false;
        // Two oppositely wound copies of one triangle pass oriented edge checks.
        if (sides == 3 && m.corners[next(next(k))] == m.corners[next(next(t))]) return false;
        fans.join(k, next(t));
        fans.join(next(k), t);
        twin[e] = -2;
      }
      p[j] = position(m.positions[a]);
    }
    double sum_squared = 0;
    for (int j = 0; j < sides; ++j) {
      const double edge_squared = (p[j] - p[(j + 1) % sides]).squaredNorm();
      if (!(edge_squared > 0)) return false;
      sum_squared += edge_squared;
    }
    const double area2 = sides == 3 ? (p[1] - p[0]).cross(p[2] - p[0]).norm() :
                                      (p[2] - p[0]).cross(p[3] - p[1]).norm();
    if (!(area2 > 1e-12 * sum_squared)) return false;
    if (attributes) {
      // 4 * projected area / sum of squared edge lengths. One for a square.
      attributes->quality.push_back(float(std::min(1.0, 2 * area2 / sum_squared)));
    }
  }
  for (int i = 0; i < nc; ++i) {
    if (fans.find(i) != fans.find(first[m.corners[i]])) return false;
  }
  topology = {nv - ne + nf, 0, false};
  for (int i = 0; i < nv; ++i) {
    if (first[i] < 0) return false;
    topology.components += shells.parent[i] < 0;
  }
  if (attributes) attributes->valence.assign(nv, 0);
  for (int e = 0; e < ne; ++e) {
    if (twin[e] == -1) return false;
    const bool boundary = twin[e] >= 0;
    topology.open |= boundary;
    if (attributes) {
      attributes->boundary.push_back(int(boundary));
      for (int v : m.edges[e]) ++attributes->valence[v];
    }
  }
  return true;
}

void constrain_boundary(qflow::Hierarchy &h)
{
  h.clearConstraints();
  for (int i = 0; i < 3 * h.mF.cols(); ++i) {
    if (h.mE2E[i] != -1) continue;
    const int a = h.mF(i % 3, i / 3), b = h.mF((i + 1) % 3, i / 3);
    Vector3d direction = h.mV[0].col(b) - h.mV[0].col(a);
    if (direction.squaredNorm() == 0) continue;
    direction.normalize();
    for (int v : {a, b}) {
      h.mCO[0].col(v) = h.mV[0].col(v);
      h.mCQ[0].col(v) = direction;
      h.mCQw[0][v] = h.mCOw[0][v] = 1.;
    }
  }
  h.propagateConstraints();
}

bool optimize(const Input &m, const Options &o, Parametrizer &field)
{
  // Unconstrained open boundaries are unsafe in this QuadriFlow revision.
  field.flag_preserve_boundary = 1;
  field.flag_preserve_sharp = o.sharp;
  field.flag_adaptive_scale = o.adaptive;
  field.hierarchy.rng_seed = o.seed;
  // Preserve Blender's first-corner ordering for reproducible seed behavior.
  field.V.resize(3, m.positions.size());
  field.F.resize(3, m.corners.size() / 3);
  std::vector<int> remap(m.positions.size(), -1);
  int count = 0;
  for (size_t i = 0; i < m.corners.size(); ++i) {
    const int v = m.corners[i];
    if (remap[v] < 0) {
      remap[v] = count;
      field.V.col(count++) = position(m.positions[v]);
    }
    field.F.data()[i] = remap[v];
  }
  field.NormalizeMesh();
  field.Initialize(o.target);
  constrain_boundary(field.hierarchy);
  Optimizer::optimize_orientations(field.hierarchy);
  field.ComputeOrientationSingularities();
  if (o.adaptive) field.EstimateSlope();
  Optimizer::optimize_scale(field.hierarchy, field.rho, field.flag_adaptive_scale);
  field.flag_adaptive_scale = 1;
  Optimizer::optimize_positions(field.hierarchy, field.flag_adaptive_scale);
  field.ComputePositionSingularities();
  return field.ComputeIndexMap();
}

bool assemble(const Parametrizer &field, Result &out)
{
  const size_t count = field.F_compact.size();
  if (!count || count > 4 * max_target || field.O_compact.size() > 4 * count) return false;
  out.positions.reserve(field.O_compact.size());
  for (const auto &v : field.O_compact) {
    const Vector3d world = v * field.normalize_scale + field.normalize_offset;
    out.positions.push_back({float(world.x()), float(world.y()), float(world.z())});
  }
  out.corners.reserve(4 * count);
  out.corner_edges.reserve(4 * count);
  out.starts.reserve(count + 1);
  out.edges.reserve(2 * count);
  std::unordered_map<uint64_t, int> edge_index;
  edge_index.reserve(2 * count);
  for (const auto &face : field.F_compact) {
    out.starts.push_back(int(out.corners.size()));
    for (int k = 0; k < 4; ++k) {
      const int a = face[k], b = face[(k + 1) % 4];
      if (a < 0 || b < 0 || size_t(a) >= out.positions.size() || size_t(b) >= out.positions.size())
        return false;
      const auto key = (uint64_t(std::min(a, b)) << 32) | uint32_t(std::max(a, b));
      const auto [it, inserted] = edge_index.emplace(key, int(out.edges.size()));
      if (inserted) out.edges.push_back({a, b});
      out.corners.push_back(a);
      out.corner_edges.push_back(it->second);
    }
  }
  out.starts.push_back(int(out.corners.size()));
  return true;
}
}  // namespace

const char *solve(const Input &mesh, const Options &options, Result &out)
{
  if (options.target < 16 || options.target > max_target || options.seed < 0)
    return "Use 16 to 50000 target faces and a nonnegative seed.";
  if (mesh.positions.empty() && mesh.edges.empty() && mesh.corners.empty() &&
      mesh.corner_edges.empty() && mesh.starts.size() == 1 && mesh.starts[0] == 0) {
    out.starts.push_back(0);
    return nullptr;
  }
  if (mesh.corners.size() != 3 * (mesh.starts.size() - 1))
    return "Triangulate the input or use the Quad Remesh menu group.";
  Topology before{}, after{};
  if (!validate(mesh, 3, before))
    return "Provide oriented manifold triangles without loose elements or degenerate faces.";
  if (before.open && !options.allow_open)
    return "Open surface detected. Enable Allow Open Surfaces or close the mesh.";
  {
    Parametrizer field;
    if (!optimize(mesh, options, field) || !assemble(field, out))
      return "QuadriFlow could not build a mesh. Change the seed, target or input.";
  }
  if (!validate({out.positions, out.edges, out.starts, out.corners, out.corner_edges}, 4, after, &out))
    return "QuadriFlow produced invalid quads. Change the seed, target or input.";
  if (!(before == after))
    return "The remesh changed surface topology. Raise the target or remesh separate islands.";
  const SourceIndex lookup(mesh.positions);
  out.source_index.reserve(out.positions.size());
  for (const Point &point : out.positions) out.source_index.push_back(lookup.nearest(point));
  return nullptr;
}
}  // namespace remesh
