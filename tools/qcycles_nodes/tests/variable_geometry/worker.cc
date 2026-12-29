// SPDX-License-Identifier: GPL-2.0-or-later
// A test fixture only. Never bundle this executable with production packages.
constexpr char package_key[] = "qx_variable_test@0.1.0";
#include "example_worker.hh"
#include <cstdlib>
#include <vector>

enum Fault {
#define QX_CASE(id, expected) id,
#include "faults.inc"
#undef QX_CASE
  NumFaults
};

struct MovedPoint {
  float co[3];
  int key;
};

struct Pending {
  uint64_t request;
  OutputShape shape;
  int fault;
  float x;
  std::vector<MovedPoint> moved;
  std::vector<float> native;
};

struct Input {
  const Task &task;
  const SocketPlane *table;
  size_t capacity;
  uint32_t index = 0;

  template<typename T>
  const T *get(const char *id, uint32_t type, uint32_t domain, uint32_t width, size_t count)
  {
    if (index >= task.column) throw InvalidProgram;
    const auto &p = table[index++];
    if (!same(p.id, id) || p.type != type || p.shape != domain || p.stride != width*sizeof(T) ||
        p.count != count || p.access != (count ? 1 : 0) ||
        !valid_range(p.offset, count, p.stride, capacity)) {
      throw InvalidProgram;
    }
    return reinterpret_cast<const T *>(reinterpret_cast<const char *>(table)+p.offset);
  }
};

#include "grid_worker.inc"

/* Tiny deterministic round trip. Read back the actual native result in a second node. */
static void native_describe(Input &in, Pending &saved)
{
  const Task &task = in.task;
  const size_t n = in.table[0].count;
  const bool curves = same(task.effect, "write_curves");
  const bool points = same(task.effect, "read_curves");
  const bool remap = same(task.effect, "remap_instances");
  auto &v = saved.native;
  auto integer = [&](size_t index, int value) { memcpy(&v.at(index), &value, 4); };
  if (n > 32) throw InvalidProgram;
  if (strncmp(task.effect, "create_", 7) == 0 || strncmp(task.effect, "volume_", 7) == 0 ||
      same(task.effect, "grid_int") || same(task.effect, "grid_bool") ||
      same(task.effect, "grid_float") || same(task.effect, "grid_vector")) {
    grid_describe(in, saved);
  }
  else if (same(task.effect, "mixed_controls")) {
    const float *pos = in.get<float>("source", Positions, PointData, 3, 3);
    const int fault = *in.get<int>("fault", Int32, Single, 1, 1);
    saved.shape = {NewCurves, 6, 2, 6, 0, 0};
    v.insert(v.end(), pos, pos+9);
    v.insert(v.end(), {-17,2,0, -16,4,0, -15,2,0});
    auto ints = [&](std::initializer_list<int> list) {
      for (int i : list) { v.push_back(0); integer(v.size()-1, i); }
    };
    ints({0,3,6,2,3});
    for (float delta : {-.25f, .25f}) {
      for (int i=0; i<18; i++) {
        const float value = v[i] + (i%3 ? 0 : delta);
        v.push_back(value);
      }
    }
    ints({fault == 1 ? 4 : 0,1,2,0,0,0, 0,1,2,0,0,0});
    v.insert(v.end(), {1,1,1,1,2,1, 1,1,1,1,1,1, 0,0,.25f,0,0,0});
    ints({3,fault == 2 ? 1 : 3, 0,4, 8,fault == 3 ? -1 : 12, 1,0});
    v.insert(v.end(), {0,0,0,1,1,1});
    if (fault == 4) v.back() = -1;
    if (fault == 5) { v.pop_back(); saved.shape.faces--; }
    if (fault == 6) v[23] = std::numeric_limits<float>::infinity();
  }
  else if (same(task.effect, "copy_controls")) {
    if (task.column != 15 || n != 6) throw InvalidProgram;
    saved.shape = {NewCurves, 6, 2, 6, 0, 0};
    for (; in.index < task.column; in.index++) {
      const auto &p = in.table[in.index];
      if (p.count > 8 || p.stride > 12 || !valid_range(p.offset,p.count,p.stride,in.capacity))
        throw InvalidProgram;
      const auto *ptr = reinterpret_cast<const float *>(reinterpret_cast<const char *>(in.table)+p.offset);
      if (in.index == 14 && (p.shape != KnotData || p.count != 6 || ptr[2] != 0 || ptr[3] != 1))
        throw InvalidProgram;
      v.insert(v.end(), ptr, ptr+p.count*p.stride/4);
    }
    for (int i=0; i<18; i+=3) v[i] += .25f;
  }
  else if (points) {
    if (n != 6 && n != 0) throw InvalidProgram;
    const int m = n ? 2 : 0;
    const float *pos = in.get<float>("source", Positions, PointData, 3, n);
    const int *off = in.get<int>("source", CurveStarts, CurveData, 1, m+1);
    const int *type = in.get<int>("source", CurveTypes, CurveData, 1, m);
    const float *radius = in.get<float>("radius", Scalar, PointData, 1, n);
    const int *cyclic = in.get<int>("cyclic", Boolean, CurveData, 1, m);
    if (off[0] != 0 || (n && (off[1] != 3 || off[2] != 6 || type[0] != 1 ||
        type[1] != 0 || cyclic[0] != 1 || cyclic[1] != 0))) throw InvalidProgram;
    saved.shape = {NewPoints, uint32_t(n), 0, 0, 0, 0};
    v.assign(pos, pos + n*3);
    for (size_t j = 0; j < n; j++) v[3*j+2] += radius[j];
  }
  else if (remap) {
    const float *mat = in.get<float>("source", InstanceTransforms, InstanceData, 16, n);
    const int *ref = in.get<int>("source", ReferenceIndices, InstanceData, 1, n);
    const int *id = in.get<int>("id", Int32, InstanceData, 1, n);
    saved.shape = {NewInstances, uint32_t(n), 0, 0, 0, 0};
    v.resize(n*18);
    for (size_t j = 0; j < n; j++) {
      const size_t src = n - 1 - j;
      memcpy(v.data() + j*16, mat + src*16, 64);
      v[j*16 + 14] += 4;
      integer(16*n+j, ref[src]);
      integer(17*n+j, id[src]);
    }
  }
  else {
    const float *pos = in.get<float>("source", Positions, PointData, 3, n);
    const int fault = *in.get<int>("fault", Int32, Single, 1, 1);
    if (n != 3) throw InvalidProgram;
    if (curves) {
      saved.shape = {NewCurves, 6, 2, 0, 0, 0};
      v.resize(31);
      memcpy(v.data(), pos, 36);
      memcpy(v.data()+9, pos, 36);
      for (int i = 0; i < 3; i++) v[11+i*3] += 1;
      integer(18, 0);
      integer(19, fault == 1 ? 0 : 3);
      integer(20, 6);
      integer(21, fault == 2 ? 3 : 1);
      integer(22, 0);
      for (int i = 0; i < 6; i++) v[23+i] = (i+1)/8.f;
      if (fault == 3) v[23] = -1.f;
      integer(29, fault == 4 ? 2 : 1);
      integer(30, 0);
      if (fault == 5) saved.shape.edges = 7;
      if (fault == 6) {
        saved.shape = {NewCurves, 0, 0, 0, 0, 0};
        v.assign(1, 0);
      }
    }
    else {
      saved.shape = {NewInstances, 2, 0, 0, 0, 0};
      v.resize(36);
      for (int j = 0; j < 2; j++) {
        for (int k = 0; k < 4; k++) v[j*16+k*5] = 1;
        v[j*16+4] = .25f;
        v[j*16+12] = float(j*10);
        integer(32+j, 0);
        integer(34+j, j ? 20000001 : -17);
      }
      if (fault == 1) integer(33, -1);
      if (fault == 2) integer(32, 1);
      if (fault == 3) v[7] = 1;
      if (fault == 4) v[30] = std::numeric_limits<float>::infinity();
      if (fault == 5) saved.shape.faces = 1;
      if (fault == 6) {
        saved.shape = {NewInstances, 0, 0, 0, 0, 0};
        v.clear();
      }
    }
  }
  if (in.index != task.column) throw InvalidProgram;
  saved.request = task.header.request;
}

static uint32_t describe(const Task &task, Reply &r, Pending &saved)
{
  saved = {};
  Section in(task.input), out(task.output);
  if (task.count != 1 || task.column < 2 || task.column > 18 || !in.map(FILE_MAP_READ, 0) ||
      !out.map(FILE_MAP_WRITE, sizeof(OutputShape)+guard_size)) return MappingFailed;
  MEMORY_BASIC_INFORMATION mem{};
  if (!VirtualQuery(in.data, &mem, sizeof(mem)) || task.column*sizeof(SocketPlane) > mem.RegionSize)
    return MappingFailed;
  auto *table = static_cast<const SocketPlane *>(in.data);
  Input input{task, table, mem.RegionSize};
  if (strncmp(task.effect, "create_", 7) == 0 || strncmp(task.effect, "volume_", 7) == 0 ||
      same(task.effect, "grid_int") || same(task.effect, "grid_bool") ||
      same(task.effect, "grid_float") || same(task.effect, "grid_vector") ||
      same(task.effect, "mixed_controls") || same(task.effect, "copy_controls") ||
      same(task.effect, "write_curves") || same(task.effect, "read_curves") ||
      same(task.effect, "write_instances") || same(task.effect, "remap_instances")) {
    native_describe(input, saved);
    r.stride = sizeof(OutputShape);
    r.bytes = sizeof(OutputShape);
    r.count = 1;
    r.access = 2;
    r.format = saved.shape.kind;
    memcpy(out.data, &saved.shape, sizeof(saved.shape));
    return Ok;
  }
  if (task.column < 4) return InvalidProgram;
  const bool step = same(task.effect, "step");
  const bool mesh_input = !same(task.effect, "point_read");
  const bool mesh_output = !same(task.effect, "points") && !same(task.effect, "point_read");
  const bool reader = same(task.effect, "read") || same(task.effect, "point_read");
  const size_t n = table[0].count;
  const float *pos = input.get<float>("source", Positions, PointData, 3, n);
  if (same(task.effect, "point_move")) {
    // This ordinary POINTS operation knows nothing about curves, instances,
    // selections or Blender references. Input order and integer keys survive.
    if (task.column != 4 || n > 100000) return InvalidProgram;
    const int *key = input.get<int>("ctrl_id", Int32, PointData, 1, n);
    const float *delta = input.get<float>("displace", Vec3, PointData, 3, n);
    const float gain = *input.get<float>("gain", Scalar, Single, 1, 1);
    std::vector<int> keys;
    keys.reserve(n);
    saved.moved.resize(n);
    for (size_t i = 0; i < n; ++i) {
      keys.push_back(key[i]);
      saved.moved[i].key = key[i];
      for (int j = 0; j < 3; ++j) {
        saved.moved[i].co[j] = pos[i*3+j] + delta[i*3+j]*gain;
      }
    }
    std::sort(keys.begin(), keys.end());
    if (std::adjacent_find(keys.begin(), keys.end()) != keys.end()) {
      strcpy_s(r.diagnostic, "DUPLICATE_CONTROL_ID");
      return ComputationFailed;
    }
    saved.request = task.header.request;
    saved.shape = {NewPoints, uint32_t(n), 0, 0, 0, 0};
    r.stride = sizeof(OutputShape);
    r.bytes = sizeof(OutputShape);
    r.count = 1;
    r.access = 2;
    r.format = NewPoints;
    memcpy(out.data, &saved.shape, sizeof(saved.shape));
    return Ok;
  }
  if (mesh_input) {
    input.get<int>("source", EdgePairs, EdgeData, 2, table[1].count);
    input.get<int>("source", FaceStarts, FaceData, 1, table[2].count);
    input.get<int>("source", VertexIndices, CornerData, 1, table[3].count);
    input.get<int>("source", EdgeIndices, CornerData, 1, table[4].count);
  }
  if (reader) {
    const int *ids = input.get<int>("id", Int32, PointData, 1, n);
    const float *v = input.get<float>("velocity", Vec3, PointData, 3, n);
    for (size_t i = 0; i < n; ++i) {
      if (pos[3*i] != pos[0]+float(i) || pos[3*i+1] != float(i == 2) || pos[3*i+2] != 0 ||
          ids[i] != -int(i)-1 || v[3*i] != .125f || v[3*i+1] != float(i) || v[3*i+2] != -3)
        return InvalidProgram;
    }
    if (mesh_input) {
      const int *b = input.get<int>("marked", Boolean, EdgeData, 1, table[1].count);
      const float *f = input.get<float>("ratio", Scalar, FaceData, 1, table[2].count-1);
      const float *c = input.get<float>("uvtest", Vec3, CornerData, 3, table[3].count);
      for (size_t i = 0; i < table[1].count; ++i) if (b[i] != int(i%2)) return InvalidProgram;
      if (table[2].count > 1 && f[0] != .625f) return InvalidProgram;
      for (size_t i = 0; i < table[3].count; ++i)
        if (c[3*i] != float(i) || c[3*i+1] != .5f || c[3*i+2] != 2) return InvalidProgram;
    }
  }
  const int count = *input.get<int>("count", Int32, Single, 1, 1);
  const int fault = *input.get<int>("fault", Int32, Single, 1, 1);
  const int enabled = *input.get<int>("enabled", Boolean, Single, 1, 1);
  float amount = *input.get<float>(step ? "delta_time" : "offset", Scalar, Single, 1, 1);
  if (step) {
    SimulationSample sample;
    memcpy(&sample, input.get<uint8_t>("$simulation", SimulationInfo, Single, sizeof(sample), 1),
           sizeof(sample));
    if (sample.zone < 0 || !(sample.fps > 0) || !std::isfinite(sample.frame)) return Unsupported;
    amount *= sample.fps;
  }
  if (count < 0 || count > 1000000 || fault < Good || fault >= NumFaults ||
      (enabled != 0 && enabled != 1) || input.index != task.column) return InvalidProgram;
  saved.x = (n ? pos[0] : 0) + (enabled ? amount : 0);
  saved.request = task.header.request;
  saved.fault = fault;
  auto &s = saved.shape;
  s.kind = mesh_output ? NewMesh : NewPoints;
  s.points = count;
  if (mesh_output && count >= 3) {
    s.edges = 3;
    s.faces = 1;
    s.corners = 3;
  }
  r.stride = sizeof(OutputShape);
  r.bytes = sizeof(OutputShape);
  r.count = 1;
  r.access = 2;
  r.format = s.kind;
  switch (fault) {
    case TooManyPoints: s.points = UINT32_MAX; break;
    case TooManyCorners: s.corners = max_points; break;
    case EdgesWithoutPoints: s.points = 0; s.edges = 1; break;
    case ShortFace: s.corners = 2; break;
    case CornersWithoutFaces: s.faces = 0; break;
    case WrongKind: s.kind = mesh_output ? NewPoints : NewMesh; break;
    case Reserved: s.reserved = 1; break;
    case OverBudget: s.points = 4000000; break;  // Declaration only. Never allocated by the fixture.
    case DescribeCount: r.count = 2; break;
    case DescribeOffset: r.offset = 4; break;
    case DescribeBytes: ++r.bytes; break;
    case DescribeAccess: r.access = 1; break;
    case DescribeStride: r.stride = 4; break;
    case DescribeFormat: r.format = SocketPlanes; break;
    // Only the known test sentinel inside the explicitly mapped trailer is changed.
    case DescribeGuard: static_cast<uint8_t *>(out.data)[sizeof(OutputShape)] = 0; break;
    case DescribeOom: return CpuOom;
    case DescribeExit: ExitProcess(83);
    case DuplicateEdge: s.edges = 2; s.faces = s.corners = 0; break;
  }
  memcpy(out.data, &s, sizeof(s));
  return Ok;
}

static uint32_t fill(const Task &task, Reply &r, const Pending &saved)
{
  const auto &s = saved.shape;
  if (strncmp(task.effect, "create_", 7) == 0 || strncmp(task.effect, "volume_", 7) == 0 ||
      same(task.effect, "grid_int") || same(task.effect, "grid_bool") ||
      same(task.effect, "grid_float") || same(task.effect, "grid_vector") ||
      same(task.effect, "mixed_controls") || same(task.effect, "copy_controls") ||
      same(task.effect, "write_curves") || same(task.effect, "read_curves") ||
      same(task.effect, "write_instances") || same(task.effect, "remap_instances")) {
    const size_t size = saved.native.size()*4;
    Section out(task.output);
    if (task.input || task.header.request != saved.request || task.count != size ||
        !out.map(FILE_MAP_WRITE, size+guard_size)) return MappingFailed;
    if (size) memcpy(out.data, saved.native.data(), size);
    r.bytes = size;
    r.count = size/4;
    r.stride = 4;
    r.access = 2;
    r.format = SocketPlanes;
    return Ok;
  }
  if (same(task.effect, "point_move")) {
    const size_t size = 16ull*s.points;
    Section out(task.output);
    if (task.input || task.header.request != saved.request || task.count != size ||
        s.kind != NewPoints || saved.moved.size() != s.points ||
        !out.map(FILE_MAP_WRITE, size+guard_size)) return MappingFailed;
    float *co = static_cast<float *>(out.data);
    int *key = reinterpret_cast<int *>(co + 3*s.points);
    for (size_t i = 0; i < s.points; ++i) {
      memcpy(co + 3*i, saved.moved[i].co, 12);
      key[i] = saved.moved[i].key;
    }
    r.bytes = size;
    r.count = size/4;
    r.stride = 4;
    r.access = 2;
    r.format = SocketPlanes;
    return Ok;
  }
  const auto fault = saved.fault;
  const bool mesh = s.kind == NewMesh;
  const size_t size = 28ull*s.points + (mesh ? 12ull*s.edges + 8ull*s.faces + 4 + 20ull*s.corners : 0);
  Section dst(task.output);
  if (task.input || task.header.request != saved.request || task.count != size ||
      s.points > 1000000 || (s.kind != NewMesh && s.kind != NewPoints) ||
      !dst.map(FILE_MAP_WRITE, size+guard_size)) return MappingFailed;
  if (fault == FillOom) return CpuOom;
  if (fault == FillGpuOom) return GpuOom;
  if (fault == FillExit) ExitProcess(91);
  if (fault == FillAbort) {
    // Exercise an abrupt CRT failure in this disposable worker without a
    // Windows Error Reporting dialog or a machine-wide settings change.
    _set_abort_behavior(0, _WRITE_ABORT_MSG | _CALL_REPORTFAULT);
    std::abort();
  }
  if (fault == FillTimeout || fault == FillCancel) Sleep(6000);

  auto *p = static_cast<float *>(dst.data);
  auto *e = reinterpret_cast<int *>(p+3*s.points);
  auto *offsets = e+2*s.edges;
  auto *vertices = offsets + (mesh ? s.faces+1 : 0);
  auto *indices = vertices+s.corners;
  auto *id = indices+s.corners;
  auto *v = reinterpret_cast<float *>(id+s.points);
  auto *marked = reinterpret_cast<int *>(v+3*s.points);
  auto *ratio = reinterpret_cast<float *>(marked+s.edges);
  auto *cc = ratio+s.faces;
  if (reinterpret_cast<uint8_t *>(cc+3*s.corners) != static_cast<uint8_t *>(dst.data)+size)
    return InvalidProgram;
  if (mesh) {
    offsets[0] = 0;
    if (s.faces) {
      offsets[1] = 3;
      ratio[0] = .625f;
    }
    for (uint32_t i = 0; i < s.edges; ++i) {
      e[2*i] = i;
      e[2*i+1] = (i+1)%s.edges;
      marked[i] = i%2;
    }
    for (uint32_t i = 0; i < s.corners; ++i) {
      vertices[i] = indices[i] = i;
      cc[3*i] = float(i);
      cc[3*i+1] = .5f;
      cc[3*i+2] = 2;
    }
  }
  for (uint32_t i = 0; i < s.points; ++i) {
    p[3*i] = saved.x + float(i);
    p[3*i+1] = float(i == 2);
    p[3*i+2] = 0;
    id[i] = -int(i)-1;  // Includes 0xffffffff, a perfectly valid signed integer.
    v[3*i] = .125f;
    v[3*i+1] = float(i);
    v[3*i+2] = -3.f;
  }

  r.bytes = size;
  r.count = size/4;
  r.stride = 4;
  r.access = 2;
  r.format = SocketPlanes;
  // The failure fixtures below all use a three-vertex output.
  if (fault != Good && s.points != 3) return InvalidProgram;
  if (!mesh && fault != Good && fault != NanPosition && fault != InfiniteVelocity &&
      fault != WarningOutput)
    return InvalidProgram;
  switch (fault) {
    case FillBytes: r.bytes += 4; break;
    case FillCount: ++r.count; break;
    case FillFormat: r.format = MeshColumns; break;
    case FillStride: r.stride = 8; break;
    case FillAccess: r.access = 1; break;
    case FillOffset: r.offset = 4; break;
    case WarningOutput: strcpy_s(r.diagnostic, "WARNING Valid sample"); break;
    case FillGuard: static_cast<uint8_t *>(dst.data)[size+guard_size-1] = 0; break;
    case EdgeOutside: e[0] = 3; break;
    case SelfEdge: e[1] = e[0]; break;
    case FaceStart: offsets[0] = 1; break;
    case FaceEnd: offsets[1] = 2; break;
    case CornerVertex: vertices[0] = -1; break;
    case CornerEdge: indices[1] = 3; break;
    case EdgeAssociation: indices[1] = 2; break;
    case NanPosition: p[2] = std::numeric_limits<float>::quiet_NaN(); break;
    case InfiniteVelocity: v[8] = -std::numeric_limits<float>::infinity(); break;
    case NotBool: marked[2] = 2; break;
    case NanFace: ratio[0] = std::numeric_limits<float>::quiet_NaN(); break;
    case InfiniteCorner: cc[8] = std::numeric_limits<float>::infinity(); break;
  }
  return Ok;
}

static uint32_t route_references(const Task &task, Reply &r)
{
  Section in(task.input), out(task.output);
  const char *ids[] = {"a", "b", "fn", "pick", "chosen", "call"};
  SocketPlane p[6];
  if (task.column != 6 || task.count != 1 || !in.map(FILE_MAP_READ, sizeof(p) + 16)) {
    return InvalidProgram;
  }
  memcpy(p, in.data, sizeof(p));
  uint64_t used = 0;
  for (int i = 0; i < 6; i++) {
    if (!same(p[i].id, ids[i]) || p[i].type != Int32 || p[i].stride != 4 || p[i].shape != Single) {
      return InvalidProgram;
    }
    if (i < 4) {
      if (p[i].access != 1 || p[i].count != 1 || p[i].offset != sizeof(p) + i * 4) {
        return InvalidProgram;
      }
    }
    else if (p[i].access) {
      if (p[i].access != 2 || p[i].count != 1 || p[i].offset != used) return InvalidProgram;
      used += 4;
    }
  }
  if (!used || !out.map(FILE_MAP_WRITE, used)) return MappingFailed;
  int32_t values[4];
  memcpy(values, static_cast<const char *>(in.data) + sizeof(p), sizeof(values));
  for (int i = 0; i < 3; i++) {
    if (values[i] != 0 && values[i] != i + 1) return InvalidProgram;
  }
  const int32_t pick = values[3];
  /* Faults include a closure returned to a bundle socket and a forged output ordinal. */
  const int32_t chosen = pick == 0 ? values[0] : pick == 1 ? values[1] : pick;
  for (int i = 4; i < 6; i++) {
    if (!p[i].access) continue;
    const int32_t result = i == 4 ? chosen : values[2];
    memcpy(static_cast<char *>(out.data) + p[i].offset, &result, 4);
  }
  r.bytes = used;
  r.count = used / 4;
  r.stride = 4;
  r.format = SocketPlanes;
  r.access = 2;
  return Ok;
}

static uint32_t run(const Task &task, Reply &r)
{
  if (task.header.opcode == SocketBatch && same(task.effect, "route_refs")) {
    return route_references(task, r);
  }
  static Pending saved{};
  if (task.header.opcode == DescribeOutput) return describe(task, r, saved);
  if (task.header.opcode != FillOutput) return InvalidProgram;
  const Pending snapshot = std::move(saved);
  saved = {};
  return fill(task, r, snapshot);
}
