// SPDX-License-Identifier: GPL-2.0-or-later
static constexpr char package_key[] = "qx_trajectory@0.1.0";
#include "../example_worker.hh"

/* Five SINGLE inputs, three independently requested outputs. No image or ID plane. */
static uint32_t run(const Task &task, Reply &r)
{
  Section in(task.input);
  Section out(task.output);
  if (task.release_event) {
    CloseHandle(reinterpret_cast<HANDLE>(task.release_event));
    return Unsupported;
  }
  if (task.header.opcode != SocketBatch || !same(task.effect, "lissajous") || task.count != 1 ||
      task.header.reserved != 1 || task.reserved != 1 || task.column != 8 || task.source_size ||
      task.session || task.tick || task.triangles)
  {
    return Unsupported;
  }
  SocketPlane p[8]{};
  if (!in.map(FILE_MAP_READ, sizeof(p))) {
    return MappingFailed;
  }
  std::memcpy(p, in.data, sizeof(p));
  const char *ids[] = {"progress", "center", "amplitude", "cycles", "phase", "position", "x", "y"};
  const uint32_t types[] = {Scalar, Vec3, Vec3, Vec3, Vec3, Vec3, Scalar, Scalar};
  uint64_t sizes[2] = {sizeof(p), 0};
  for (int i = 0; i < 8; i++) {
    const bool output = i >= 5;
    const uint32_t stride = 4 * types[i];
    if (!same(p[i].id, ids[i]) || p[i].type != types[i] || p[i].stride != stride ||
        p[i].shape != Single)
    {
      return Unsupported;
    }
    if (output && !p[i].access && !p[i].count && !p[i].offset) {
      continue;
    }
    if (p[i].access != (output ? 2u : 1u) || p[i].offset != sizes[output] || p[i].count != 1) {
      return Unsupported;
    }
    sizes[output] += stride;
  }
  if (!sizes[1] || !in.map(FILE_MAP_READ, sizes[0]) || !out.map(FILE_MAP_WRITE, sizes[1])) {
    return MappingFailed;
  }
  const auto read = [&](int i) { return static_cast<const float *>(in.data) + p[i].offset / 4; };
  const auto write = [&](int i) { return static_cast<float *>(out.data) + p[i].offset / 4; };
  const double progress = *read(0);
  constexpr double tau = 6.28318530717958647692;
  for (int axis = 0; axis < 3; axis++) {
    const bool component = axis < 2 && p[6 + axis].access;
    if (!p[5].access && !component) {
      continue;
    }
    const double turns = progress * read(3)[axis] + read(4)[axis] / 360.0;
    const double value = read(1)[axis] + read(2)[axis] * std::sin(tau * std::remainder(turns, 1.0));
    if (!std::isfinite(value) || std::abs(value) > std::numeric_limits<float>::max()) {
      strcpy_s(r.diagnostic, "Trajectory is outside the finite float range");
      return ComputationFailed;
    }
    if (p[5].access) {
      write(5)[axis] = float(value);
    }
    if (component) {
      *write(6 + axis) = float(value);
    }
  }
  r.bytes = sizes[1];
  r.count = r.bytes / 4;
  r.stride = 4;
  r.format = SocketPlanes;
  r.access = 2;
  return Ok;
}
