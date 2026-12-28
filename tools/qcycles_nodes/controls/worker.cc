// SPDX-License-Identifier: GPL-2.0-or-later
static constexpr char package_key[] = "qx_controls@0.1.0";
#include "../example_worker.hh"

/* The worker only sees regular geometry and socket values. */
static uint32_t run(const Task &t, Reply &r)
{
  Section input(t.input), output(t.output);
  if (t.release_event) {
    CloseHandle(reinterpret_cast<HANDLE>(t.release_event));
    return Unsupported;
  }
  if (!same(t.effect, "scatter") || t.header.opcode != SocketBatch || t.column != 6 ||
      t.header.reserved || t.reserved || t.session || t.tick || t.source_size || t.triangles ||
      !t.count || t.count > max_points)
  {
    return Unsupported;
  }
  SocketPlane p[6];
  if (!input.map(FILE_MAP_READ, sizeof(p))) {
    return MappingFailed;
  }
  std::memcpy(p, input.data, sizeof(p));
  const char *names[] = {"points", "center", "radius", "angle", "lift", "moved"};
  const uint32_t types[] = {Positions, Vec3, Scalar, Scalar, Scalar, Positions};
  uint64_t bytes[2] = {sizeof(p), 0};
  for (int i = 0; i < 6; i++) {
    const bool mesh = types[i] == Positions;
    const bool out = i == 5;
    if (!same(p[i].id, names[i]) || p[i].type != types[i] || p[i].access != (out ? 2u : 1u) ||
        p[i].count != (mesh ? t.count : 1u) || p[i].shape != (mesh ? MeshVertices : Single) ||
        p[i].stride != (types[i] == Scalar ? 4u : 12u) || p[i].offset != bytes[out])
    {
      return Unsupported;
    }
    bytes[out] += p[i].count * p[i].stride;
  }
  if (!input.map(FILE_MAP_READ, bytes[0]) || !output.map(FILE_MAP_WRITE, bytes[1])) {
    return MappingFailed;
  }
  const auto read = [&](int i) { return static_cast<const float *>(input.data) + p[i].offset / 4; };
  const float *points = read(0), *center = read(1);
  const double radius = *read(2), angle = *read(3), lift = *read(4);
  const double dx = std::cos(angle), dy = std::sin(angle);
  float *result = static_cast<float *>(output.data);
  for (size_t i = 0; i < t.count; i++, points += 3, result += 3) {
    const double x = double(points[0]) - center[0], y = double(points[1]) - center[1];
    const double z = double(points[2]) - center[2];
    const double distance = std::sqrt(x * x + y * y + z * z);
    const double falloff = radius > 0 ? std::max(0.0, 1.0 - distance / radius) : 0;
    const double weight = 0.65 + 0.35 * (x * dx + y * dy) / std::max(distance, 1e-8);
    result[0] = points[0];
    result[1] = points[1];
    result[2] = float(points[2] + lift * falloff * weight);
  }
  r.bytes = bytes[1];
  r.count = r.bytes / 4;
  r.stride = 4;
  r.format = SocketPlanes;
  r.access = 2;
  return Ok;
}
