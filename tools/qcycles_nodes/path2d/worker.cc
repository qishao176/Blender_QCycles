// SPDX-License-Identifier: GPL-2.0-or-later
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include "QX_wire.hh"
#include <algorithm>
#include <cmath>
#include <cstring>
#include <cwchar>
#include <new>
#include <windows.h>
using namespace qx_wire;
static_assert(sizeof(void *) == 8 && sizeof(float) == 4);

struct Section {
  HANDLE h;
  void *data;
  explicit Section(uint64_t value) : h(reinterpret_cast<HANDLE>(value)), data(nullptr) {}
  bool map(DWORD access, size_t bytes)
  {
    if (data)
      UnmapViewOfFile(data);
    data = MapViewOfFile(h, access, 0, 0, bytes);
    return data != nullptr;
  }
  Section(const Section &) = delete;
  Section &operator=(const Section &) = delete;
  ~Section()
  {
    if (data)
      UnmapViewOfFile(data);
    if (h)
      CloseHandle(h);
  }
};

template<size_t N> bool same(const char (&field)[N], const char *name)
{
  return std::strncmp(field, name, N) == 0;
}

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

int wmain(int argc, wchar_t **argv)
{
  SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
  if (argc != 5 && argc != 6)
    return 1;
  HANDLE h[4]{};
  for (int i = 0; i < 4; ++i) {
    wchar_t *end = nullptr;
    h[i] = reinterpret_cast<HANDLE>(std::wcstoull(argv[i + 1], &end, 10));
    if (!h[i] || *end || !SetHandleInformation(h[i], HANDLE_FLAG_INHERIT, 0))
      return 2;
  }
  const void *tasks = MapViewOfFile(h[0], FILE_MAP_READ, 0, 0, sizeof(Task));
  void *replies = MapViewOfFile(h[1], FILE_MAP_WRITE, 0, 0, sizeof(Reply));
  if (!tasks || !replies)
    return 3;
  uint64_t generation = 0;
  while (WaitForSingleObject(h[2], INFINITE) == WAIT_OBJECT_0) {
    Task t;
    std::memcpy(&t, tasks, sizeof(t));
    if (t.header.signature != magic || t.header.protocol != version ||
        !same(t.package, "qx_path2d@0.1.0") || !t.header.generation)
      return 4;
    Reply r{};
    r.header = t.header;
    std::memcpy(r.package, t.package, sizeof(r.package));
    if (!generation) {
      if (t.header.opcode != Hello)
        return 5;
      generation = t.header.generation;
    }
    else {
      if (t.header.generation != generation || t.header.opcode == Hello)
        return 6;
      try {
        r.status = run(t, r);
      }
      catch (const std::bad_alloc &) {
        r.status = CpuOom;
      }
      catch (...) {
        r.status = ComputationFailed;
      }
    }
    std::memcpy(replies, &r, sizeof(r));
    if (!SetEvent(h[3]))
      return 7;
  }
  return 8;
}
