// SPDX-License-Identifier: GPL-2.0-or-later
static constexpr char package_key[] = "qx_path2d@0.1.0";
#include "../example_worker.hh"

static uint32_t run(const Task &task, Reply &r)
{
  Section in(task.input);
  Section out(task.output);
  if (task.release_event) {
    CloseHandle(reinterpret_cast<HANDLE>(task.release_event));
    return Unsupported;
  }
  if (task.header.opcode != SocketBatch || !same(task.effect, "path") || task.count != 1 ||
      task.header.reserved != 1 || task.reserved != 1 || task.column != 5 || task.source_size ||
      task.session || task.tick || task.triangles)
  {
    return Unsupported;
  }
  SocketPlane p[5]{};
  if (!in.map(FILE_MAP_READ, sizeof(p))) {
    return MappingFailed;
  }
  std::memcpy(p, in.data, sizeof(p));
  const char *ids[] = {"progress", "position", "x", "y", "$curve"};
  const uint32_t types[] = {Scalar, Vec3, Scalar, Scalar, Vec3};
  const bool cyclic = p[4].shape == BezierCyclic;
  if ((!cyclic && p[4].shape != BezierOpen) || p[4].count < 6 || p[4].count % 3) {
    return Unsupported;
  }
  uint64_t sizes[2] = {sizeof(p), 0};
  for (int i = 0; i < 5; i++) {
    const bool output = i > 0 && i < 4;
    const uint32_t stride = 4 * types[i];
    if (!same(p[i].id, ids[i]) || p[i].type != types[i] || p[i].stride != stride ||
        (i != 4 && p[i].shape != Single))
    {
      return Unsupported;
    }
    if (output && !p[i].access && !p[i].count && !p[i].offset) {
      continue;
    }
    uint64_t &bytes = sizes[output];
    if (p[i].access != (output ? 2u : 1u) || p[i].offset != bytes ||
        (i != 4 && p[i].count != 1) || !valid_range(bytes, p[i].count, stride, SIZE_MAX))
    {
      return Unsupported;
    }
    bytes += p[i].count * stride;
  }
  if (!sizes[1] || !in.map(FILE_MAP_READ, sizes[0]) || !out.map(FILE_MAP_WRITE, sizes[1])) {
    return MappingFailed;
  }

  /* Progress is the normalized segment parameter, independent of display resolution.
   * The read-only snapshot holds three xyz vectors per point, never a Blender ID. */
  const auto read = [&](int i) { return static_cast<const float *>(in.data) + p[i].offset / 4; };
  const auto write = [&](int i) { return static_cast<float *>(out.data) + p[i].offset / 4; };
  if (!std::isfinite(*read(0))) {
    return ComputationFailed;
  }
  const uint64_t count = p[4].count / 3;
  const uint64_t segments = cyclic ? count : count - 1;
  const double u = std::clamp(double(*read(0)), 0.0, 1.0) * double(segments);
  const uint64_t i = std::min(uint64_t(u), segments - 1);
  const double t = u - double(i), s = 1.0 - t;
  const float *a = read(4) + 9 * i;
  const float *b = read(4) + 9 * ((i + 1) % count);
  for (int axis = 0; axis < 2; axis++) {
    const float value = float(s * s * s * a[3 + axis] + 3 * s * s * t * a[6 + axis] +
                              3 * s * t * t * b[axis] + t * t * t * b[3 + axis]);
    if (!std::isfinite(value)) {
      return ComputationFailed;
    }
    if (p[1].access) {
      write(1)[axis] = value;
    }
    if (p[axis + 2].access) {
      *write(axis + 2) = value;
    }
  }
  if (p[1].access) {
    write(1)[2] = 0;
  }
  r.bytes = sizes[1];
  r.count = r.bytes / 4;
  r.stride = 4;
  r.format = SocketPlanes;
  r.access = 2;
  return Ok;
}
