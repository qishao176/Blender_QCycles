// SPDX-License-Identifier: GPL-3.0-or-later
#include "solver.hh"
#include <cstddef>
#include <memory>
#include <utility>

constexpr char package_key[] = "qx_quad_remesh@0.1.0";
#include "example_worker.hh"

namespace {
using namespace remesh;

struct Candidate {
  Result result;
  std::vector<std::byte> snapshot;  // Local, bounded and only reused on an exact input match.
  uint64_t generation{}, request{};
  bool awaiting_fill = false;

  OutputShape shape() const
  {
    return {NewMesh, uint32_t(result.positions.size()), uint32_t(result.edges.size()),
            uint32_t(result.starts.size() - 1), uint32_t(result.corners.size()), 0};
  }

  // One shared layout for validation and writing. The host owns allocation.
  size_t pack(std::byte *destination = nullptr) const
  {
    size_t bytes = 0;
    auto add = [&](const auto &items) {
      const size_t size = items.size() * sizeof(items[0]);
      if (destination && size) std::memcpy(destination + bytes, items.data(), size);
      bytes += size;
    };
    add(result.positions);
    add(result.edges);
    add(result.starts);
    add(result.corners);
    add(result.corner_edges);
    add(result.source_index);
    add(result.valence);
    add(result.boundary);
    add(result.quality);
    return bytes;
  }
};

std::unique_ptr<Candidate> last;

uint32_t fail(Reply &r, uint32_t status, const char *message)
{
  strcpy_s(r.diagnostic, message);
  return status;
}

uint32_t fill(const Task &t, Reply &r, Section &out)
{
  auto c = std::move(last);
  if (t.input || !c || !c->awaiting_fill || c->request != t.header.request ||
      c->generation != t.header.generation || c->pack() != t.count)
    return InvalidProgram;
  if (!out.map(FILE_MAP_WRITE, t.count)) return MappingFailed;
  c->pack(static_cast<std::byte *>(out.data));
  r.count = t.count / 4;
  r.bytes = t.count;
  r.format = SocketPlanes;
  r.stride = 4;
  r.access = 2;
  c->awaiting_fill = false;
  if (!c->snapshot.empty()) last = std::move(c);
  return Ok;
}

uint32_t describe(const Task &t, Reply &r, Section &in, Section &out)
{
  auto c = std::move(last);
  constexpr size_t count = 10;
  SocketPlane p[count];
  if (t.column != count || t.count != 1 || t.source_size || t.triangles || t.session)
    return InvalidProgram;
  if (!in.map(FILE_MAP_READ, sizeof(p))) return MappingFailed;
  std::memcpy(p, in.data, sizeof(p));
  if (p[0].count > max_triangles || p[1].count > 3 * max_triangles ||
      !p[2].count || p[2].count > max_triangles + 1 || p[3].count > 3 * max_triangles ||
      p[3].count != p[4].count) {
    return fail(r, InvalidProgram, "Limit the input to one million points and one million triangles.");
  }
  constexpr const char *names[count] = {
      "source", "source", "source", "source", "source", "target", "seed", "allow_open", "sharp", "adaptive"};
  constexpr uint32_t types[count] = {
      Positions, EdgePairs, FaceStarts, VertexIndices, EdgeIndices, Int32, Int32, Boolean, Boolean, Boolean};
  constexpr uint32_t shapes[count] = {
      PointData, EdgeData, FaceData, CornerData, CornerData, Single, Single, Single, Single, Single};
  size_t bytes = sizeof(p);
  for (int i = 0; i < int(count); ++i) {
    const auto &d = p[i];
    const uint32_t stride = i == 0 ? 12 : i == 1 ? 8 : 4;
    if (!same(d.id, names[i]) || d.type != types[i] || d.shape != shapes[i] || d.stride != stride ||
        (i >= 5 && d.count != 1) || d.access != (d.count ? 1u : 0u) || d.offset != (d.count ? bytes : 0))
      return InvalidProgram;
    bytes += d.count * stride;
  }
  if (!in.map(FILE_MAP_READ, bytes) || !out.map(FILE_MAP_WRITE, sizeof(OutputShape)))
    return MappingFailed;
  const auto *data = static_cast<const std::byte *>(in.data);
  if (!c || c->awaiting_fill || c->generation != t.header.generation ||
      c->snapshot.size() != bytes || std::memcmp(c->snapshot.data(), data, bytes)) {
    c.reset();
    c = std::make_unique<Candidate>();
    auto integers = [&](int i) {
      return std::span<const int>(reinterpret_cast<const int *>(data + p[i].offset), p[i].count);
    };
    for (int i = 7; i < 10; ++i) {
      if (unsigned(integers(i)[0]) > 1) return InvalidProgram;
    }
    const Input mesh{{reinterpret_cast<const Point *>(data + p[0].offset), p[0].count},
                     {reinterpret_cast<const Edge *>(data + p[1].offset), p[1].count},
                     integers(2), integers(3), integers(4)};
    const Options options{integers(5)[0], integers(6)[0], bool(integers(7)[0]),
                          bool(integers(8)[0]), bool(integers(9)[0])};
    if (const char *message = solve(mesh, options, c->result))
      return fail(r, ComputationFailed, message);
    if (bytes + c->pack() <= 32 * 1024 * 1024) {
      try {
        c->snapshot.assign(data, data + bytes);
      }
      catch (const std::bad_alloc &) {
        // Caching is optional. Still return the solved result.
        c->snapshot.clear();
      }
    }
  }
  c->generation = t.header.generation;
  c->request = t.header.request;
  c->awaiting_fill = true;
  const auto shape = c->shape();
  std::memcpy(out.data, &shape, sizeof(shape));
  r.stride = sizeof(shape);
  r.bytes = sizeof(shape);
  r.count = 1;
  r.format = NewMesh;
  r.access = 2;
  last = std::move(c);
  return Ok;
}
}  // namespace

static uint32_t run(const Task &t, Reply &r)
{
  Section in(t.input), out(t.output);
  if (!same(t.effect, "remesh")) return Unsupported;
  if (t.header.opcode == DescribeOutput) return describe(t, r, in, out);
  if (t.header.opcode == FillOutput) return fill(t, r, out);
  return Unsupported;
}
