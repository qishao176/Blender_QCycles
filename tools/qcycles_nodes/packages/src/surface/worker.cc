// SPDX-License-Identifier: GPL-3.0-or-later
#include <vector>
constexpr char package_key[] = "qx_surface@0.1.0";
#include "example_worker.hh"

extern "C" bool surface(const float *,
                        const float *,
                        const float *,
                        size_t,
                        float,
                        float,
                        float,
                        unsigned,
                        bool (*)(const uint32_t *, size_t, const uint32_t *));
static std::vector<uint32_t> pending;
static OutputShape shape;
static uint64_t request;

static bool store(const uint32_t *words, size_t count, const uint32_t *counts)
{
  try {
    shape = {NewMesh, counts[0], counts[1], counts[2], counts[3], 0};
    pending.assign(words, words + count);
    return true;
  }
  catch (...) {
    return false;
  }
}

static uint32_t run(const Task &t, Reply &r)
{
  Section in(t.input), out(t.output);
  if (!same(t.effect, "surface"))
    return Unsupported;
  if (t.header.opcode == FillOutput) {
    if (request != t.header.request || pending.empty() || pending.size() * 4 != t.count ||
        !out.map(FILE_MAP_WRITE, t.count))
      return MappingFailed;
    memcpy(out.data, pending.data(), t.count);
    std::vector<uint32_t>().swap(pending);
    r.count = t.count / 4;
    r.stride = 4;
    r.bytes = t.count;
    r.access = 2;
    r.format = SocketPlanes;
    return Ok;
  }
  SocketPlane p[7];
  if (t.header.opcode != DescribeOutput || t.column != 7 || !in.map(FILE_MAP_READ, sizeof(p)))
    return Unsupported;
  memcpy(p, in.data, sizeof(p));
  const size_t n = p[0].count;
  if (n > 1000000)
    return InvalidProgram;
  const unsigned types[] = {Positions, Vec3, Scalar, Scalar, Scalar, Scalar, Boolean};
  const char *names[] = {
      "particles", "velocity", "density", "radius", "spacing", "threshold", "smooth"};
  size_t bytes = sizeof(p);
  for (int i = 0; i < 7; ++i) {
    const size_t count = i < 3 ? n : 1;
    const unsigned stride = i < 2 ? 12 : 4;
    if (!same(p[i].id, names[i]) || p[i].type != types[i] || p[i].stride != stride ||
        p[i].count != count || p[i].access != (count ? 1 : 0) ||
        p[i].offset != (count ? bytes : 0))
      return InvalidProgram;
    bytes += count * stride;
  }
  if (!in.map(FILE_MAP_READ, bytes) || !out.map(FILE_MAP_WRITE, sizeof(shape)))
    return MappingFailed;
  auto at = [&](int i) { return static_cast<const float *>(in.data) + p[i].offset / 4; };
  unsigned smooth;
  memcpy(&smooth, at(6), 4);
  if (!surface(at(0), at(1), at(2), n, *at(3), *at(4), *at(5), smooth, store)) {
    strcpy_s(
        r.diagnostic,
        "Surface reconstruction failed. Check radius, spacing, threshold and spatial extent.");
    return ComputationFailed;
  }
  request = t.header.request;
  memcpy(out.data, &shape, sizeof(shape));
  r.bytes = r.stride = sizeof(shape);
  r.count = 1;
  r.access = 2;
  r.format = NewMesh;
  return Ok;
}
