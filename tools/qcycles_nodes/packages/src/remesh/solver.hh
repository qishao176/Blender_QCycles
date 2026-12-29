// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <array>
#include <cstdint>
#include <span>
#include <vector>

namespace remesh {
using Point = std::array<float, 3>;
using Edge = std::array<int, 2>;
static_assert(sizeof(Point) == 12 && sizeof(Edge) == 8 && sizeof(int) == 4);

struct Input {
  std::span<const Point> positions;
  std::span<const Edge> edges;
  std::span<const int> starts, corners, corner_edges;
};

struct Options {
  int target, seed;
  bool allow_open, sharp, adaptive;
};

struct Result {
  std::vector<Point> positions;
  std::vector<Edge> edges;
  std::vector<int> starts, corners, corner_edges;
  std::vector<int> valence, boundary, source_index;
  std::vector<float> quality;
};

constexpr int max_triangles = 1000000;
constexpr int max_target = 50000;
// No partial result is published on error. A null diagnostic indicates success.
const char *solve(const Input &mesh, const Options &options, Result &out);
}  // namespace remesh
