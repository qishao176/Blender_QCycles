// SPDX-License-Identifier: GPL-3.0-or-later
#include <windows.h>
#include <cstdio>
#include <cstring>
#include <cwchar>
#include "QX_wire.hh"
#include "solver.hh"

namespace xp {
using namespace qx_wire;
constexpr char key[] = "qx_xpbd@0.1.0";
constexpr uint32_t plane_count = 36;

struct Map {
  void *data;
  Map(uint64_t handle, DWORD access, size_t length)
  {
    const auto h = HANDLE(uintptr_t(handle));
    data = h ? MapViewOfFile(h, access, 0, 0, length) : nullptr;
    if (h) CloseHandle(h);
  }
  ~Map() { if (data) UnmapViewOfFile(data); }
  Map(const Map &) = delete;
};

struct Mesh {
  uint32_t n, ne, nf, nc;
  const float *xyz;
  const int *edges, *starts, *verts, *indices;

  bool same_topology(const Mesh &other) const
  {
    return n == other.n && ne == other.ne && nf == other.nf && nc == other.nc &&
           !memcmp(edges, other.edges, ne*8) && !memcmp(starts, other.starts, (nf+1)*4) &&
           !memcmp(verts, other.verts, nc*4) && !memcmp(indices, other.indices, nc*4);
  }
};

Points points(const float *data, uint32_t n)
{
  Points result;
  result.reserve(n);
  for (uint32_t i = 0; i < n; ++i) {
    auto &p = result.emplace_back(data[3*i], data[3*i+1], data[3*i+2]);
    require(p.norm() <= 1.e6, "INVALID_COORDINATES");
  }
  return result;
}

struct Reader {
  const uint8_t *start;
  const SocketPlane *table;
  uint64_t capacity, cursor = plane_count*sizeof(SocketPlane);
  uint32_t index = 0;

  explicit Reader(const void *input)
    : start(static_cast<const uint8_t *>(input)), table(static_cast<const SocketPlane *>(input))
  {
    MEMORY_BASIC_INFORMATION info{};
    require(input && VirtualQuery(input, &info, sizeof(info)) && info.RegionSize >= cursor, "MAP_INPUT");
    capacity = info.RegionSize;
  }

  template<class T> const T *next(const char *id, uint32_t type, uint32_t domain, uint32_t width,
                                  uint32_t &count, uint32_t limit)
  {
    require(index < plane_count, "COLUMN_COUNT");
    const SocketPlane &d = table[index++];
    require(!strncmp(d.id, id, sizeof(d.id)) && d.type == type && d.shape == domain &&
            d.stride == width*sizeof(T) && d.count <= limit &&
            (d.count ? d.access == 1 && d.offset == cursor : !d.access && !d.offset) &&
            valid_range(cursor, d.count, d.stride, capacity), "COLUMN_LAYOUT");
    const T *result = reinterpret_cast<const T *>(start+cursor);
    cursor += d.count*d.stride;
    count = uint32_t(d.count);
    return result;
  }

  template<class T> const T *take(const char *id, uint32_t type, uint32_t domain,
                                  uint32_t width, uint32_t expected)
  {
    uint32_t n;
    const T *data = next<T>(id, type, domain, width, n, expected);
    require(n == expected, "COLUMN_SIZE");
    return data;
  }

  Mesh mesh(const char *id)
  {
    Mesh m{};
    m.xyz = next<float>(id, Positions, PointData, 3, m.n, 200000);
    m.edges = next<int>(id, EdgePairs, EdgeData, 2, m.ne, 600000);
    uint32_t count;
    m.starts = next<int>(id, FaceStarts, FaceData, 1, count, 400001);
    m.verts = next<int>(id, VertexIndices, CornerData, 1, m.nc, 1600000);
    m.indices = take<int>(id, EdgeIndices, CornerData, 1, m.nc);
    require(count && !m.starts[0] && m.starts[count-1] == m.nc, "FACE_OFFSETS");
    m.nf = count-1;
    for (uint32_t i = 0; i < m.ne; ++i) {
      const int a = m.edges[2*i], b = m.edges[2*i+1];
      require(uint32_t(a) < m.n && uint32_t(b) < m.n && a != b, "BAD_EDGE");
    }
    for (uint32_t i = 0; i < m.nf; ++i)
      require(m.starts[i+1] <= int(m.nc) && m.starts[i+1] >= m.starts[i]+3, "BAD_FACE");
    for (uint32_t i = 0; i < m.nc; ++i)
      require(uint32_t(m.verts[i]) < m.n && uint32_t(m.indices[i]) < m.ne, "BAD_INDEX");
    return m;
  }

  float scalar(const char *id) { return *take<float>(id, Scalar, Single, 1, 1); }
  int integer(const char *id, uint32_t type = Int32) { return *take<int>(id, type, Single, 1, 1); }
};

/* Output lives only between the paired calls. No state or timestamps are held
 * in this process across logical steps, including after cancel/retry. */
struct Candidate {
  uint64_t request = 0;
  bool changed_collider = false;
  std::vector<uint8_t> data;
  void append(const void *source, size_t bytes)
  {
    if (!bytes) return;
    const size_t offset = data.size();
    data.resize(offset + bytes);
    memcpy(data.data()+offset, source, bytes);
  }
  void vectors(const Points &xyz)
  {
    for (const V &p : xyz) {
      const float v[] = {float(p.x()), float(p.y()), float(p.z())};
      append(v, sizeof(v));
    }
  }
};

static void prepare(const Task &t, Reader &reader, Candidate &out, Reply &r, void *dst)
{
  Options o;
  o.rope = !strcmp(t.effect, "rope");
  Body body;
  const Mesh m = reader.mesh("state");
  body.x = points(m.xyz, m.n);
  body.rest = points(reader.take<float>("qxp_rest", Vec3, PointData, 3, m.n), m.n);
  body.velocity = points(reader.take<float>("velocity", Vec3, PointData, 3, m.n), m.n);
  const Mesh source = reader.mesh("controls");
  require(source.same_topology(m), "TOPOLOGY_CHANGED: reset simulation at start frame");
  body.goal = points(source.xyz, m.n);
  const int *pin = reader.take<int>("qxp_pin", Boolean, PointData, 1, m.n);
  body.pin.assign(pin, pin+m.n);
  const float *mass = reader.take<float>("qxp_mass", Scalar, PointData, 1, m.n);
  body.mass.assign(mass, mass+m.n);
  body.accel = points(reader.take<float>("qxp_accel", Vec3, PointData, 3, m.n), m.n);
  const float *gain = reader.take<float>("qxp_gain", Scalar, EdgeData, 1, m.ne);
  for (uint32_t i = 0; i < m.ne; ++i)
    body.edges.push_back({m.edges[2*i], m.edges[2*i+1], gain[i]});
  for (uint32_t i = 0; i < m.nf; ++i) {
    const int k = m.starts[i], count = m.starts[i+1]-k;
    require(count == 3 || count == 4, "TRIANGULATE_NGONS: cloth supports triangles and quads");
    const int *v = m.verts+k;
    body.triangles.push_back({v[0], v[1], v[2]});
    if (count == 4) {
      body.triangles.push_back({v[0], v[2], v[3]});
      // Both quad diagonals resist shear. Their gain is half the mean rim gain.
      double shear = 0;
      for (int j = 0; j < 4; ++j) shear += gain[m.indices[k+j]]*.125;
      body.diagonals.push_back({v[0], v[2], shear});
      body.diagonals.push_back({v[1], v[3], shear});
    }
  }
  const Mesh collider = reader.mesh("collider"), prior = reader.mesh("previous");
  o.seconds = reader.scalar("delta_time");
  o.substeps = reader.integer("substeps");
  o.iterations = reader.integer("iterations");
  o.stretch = reader.scalar("stretch");
  o.bend = reader.scalar("bend");
  o.damping = reader.scalar("damping");
  o.gap = reader.scalar("gap");
  o.friction = reader.scalar("friction");
  const int enable = reader.integer("contacts", Boolean);
  require(enable == 0 || enable == 1, "INVALID_ENABLE");
  o.contacts = enable != 0;
  SimulationSample sample;
  memcpy(&sample, reader.take<uint8_t>("$simulation", SimulationInfo, Single, sizeof(sample), 1),
         sizeof(sample));
  require(reader.index == plane_count && std::isfinite(sample.frame) && sample.fps > 0,
          "BAD_SIMULATION_SAMPLE");

  Points old, current;
  std::vector<Tri> faces;
  if (o.contacts && o.gap > 0 && collider.n) {
    require(collider.nf > 0, "COLLIDER_REQUIRES_FACES");
    current = points(collider.xyz, collider.n);
    if (collider.same_topology(prior)) old = points(prior.xyz, prior.n);
    else {
      old = current;
      out.changed_collider = o.seconds > 0;
    }
    for (uint32_t i = 0; i < collider.nf; ++i) {
      const int k = collider.starts[i];
      require(collider.starts[i+1]-k == 3, "TRIANGULATE_COLLIDER");
      const int *v = collider.verts+k;
      faces.push_back({v[0],v[1],v[2]});
    }
  }
  Collider wall(old, current, faces);
  step(body, o, wall);

  const OutputShape shape{NewMesh, m.n, m.ne, m.nf, m.nc, 0};
  const uint64_t size = m.n*28ULL + m.ne*12ULL + (m.nf+1)*4ULL + m.nc*8ULL;
  out.data.reserve(size);
  out.vectors(body.x);
  out.append(m.edges, m.ne*8);
  out.append(m.starts, (m.nf+1)*4);
  out.append(m.verts, m.nc*4);
  out.append(m.indices, m.nc*4);
  out.vectors(body.velocity);
  out.append(body.touched.data(), m.n*4);
  out.append(body.strain.data(), m.ne*4);
  require(out.data.size() == size, "OUTPUT_SIZE");
  out.request = t.header.request;
  memcpy(dst, &shape, sizeof(shape));
  r.access = 2;
  r.format = NewMesh;
  r.bytes = r.stride = sizeof(shape);
  r.count = 1;
}

static void process(const Task &t, Reply &r, Candidate &out)
{
  Map input(t.input, FILE_MAP_READ, 0);
  Map output(t.output, FILE_MAP_WRITE,
             t.header.opcode == DescribeOutput ? sizeof(OutputShape) : out.data.size());
  require(output.data && (!strcmp(t.effect, "cloth") || !strcmp(t.effect, "rope")) &&
          !t.source_size && t.column == plane_count, "UNSUPPORTED_REQUEST");
  if (t.header.opcode == DescribeOutput) {
    out = {};
    Reader reader(input.data);
    prepare(t, reader, out, r, output.data);
  }
  else {
    require(t.header.opcode == FillOutput && !t.input && out.request == t.header.request &&
            t.count == out.data.size() && t.count, "UNPAIRED_OUTPUT");
    memcpy(output.data, out.data.data(), t.count);
    r.access = 2;
    r.format = SocketPlanes;
    r.bytes = t.count;
    r.stride = 4;
    r.count = t.count/4;
    if (out.changed_collider) {
      snprintf(r.diagnostic, sizeof(r.diagnostic),
               "WARNING Collider topology changed. Treating the current surface as static for this step.");
    }
    out = {};
  }
}

static void check()
{
  const Points ground{{-2,-2,0},{2,-2,0},{0,2,0}};
  const std::vector<Tri> faces{{0,1,2}};
  for (bool rope : {false,true}) {
    Body s;
    s.x = s.goal = s.rest = {{-.1,0,.15},{.1,0,.15},{0,.1,.15}};
    s.accel.assign(3, V(0,0,-9.81));
    s.velocity.assign(3, V::Zero());
    s.mass.assign(3, .01);
    s.pin.assign(3, 0);
    s.edges = {{0,1,1},{1,2,1}};
    if (!rope) {
      s.edges.push_back({2,0,1});
      s.triangles.push_back({0,1,2});
    }
    Options opt;
    opt.rope = rope;
    opt.seconds = .3;
    opt.substeps = 30;
    Collider wall(ground, ground, faces);
    step(s, opt, wall);
    require(std::abs(s.x[0].z()-opt.gap) < .000001 && s.touched[0], "CONTACT_TEST_FAILED");
    printf("%s z=%.8f contact=%d\n", rope ? "rope" : "cloth", s.x[0].z(), s.touched[0]);
  }
}
}  // namespace xp

int wmain(int argc, wchar_t **argv)
{
  using namespace qx_wire;
  using namespace xp;
  SetErrorMode(SEM_FAILCRITICALERRORS|SEM_NOGPFAULTERRORBOX|SEM_NOOPENFILEERRORBOX);
  if (argc == 2 && !wcscmp(argv[1], L"--check")) {
    try { check(); return 0; }
    catch (const std::exception &e) { fprintf(stderr, "%s\n", e.what()); return 7; }
  }
  if (argc < 5) return 1;
  auto handle = [&](int i) { return HANDLE(uintptr_t(wcstoull(argv[i], nullptr, 10))); };
  for (int i = 1; i <= 4; ++i)
    if (!SetHandleInformation(handle(i), HANDLE_FLAG_INHERIT, 0)) return 2;
  auto *t = static_cast<const Task *>(MapViewOfFile(handle(1), FILE_MAP_READ, 0, 0, sizeof(Task)));
  auto *out = static_cast<Reply *>(MapViewOfFile(handle(2), FILE_MAP_WRITE, 0, 0, sizeof(Reply)));
  if (!t || !out) return 3;
  uint64_t generation = 0;
  Candidate candidate;
  while (WaitForSingleObject(handle(3), INFINITE) == WAIT_OBJECT_0) {
    if (t->header.signature != magic || t->header.protocol != version ||
        strncmp(t->package, key, sizeof(t->package)) || !memchr(t->effect, 0, sizeof(t->effect))) return 4;
    Reply r{};
    r.header = t->header;
    memcpy(r.package, t->package, sizeof(r.package));
    if (!generation && t->header.opcode == Hello) generation = t->header.generation;
    else if (generation && generation == t->header.generation) {
      try { process(*t, r, candidate); }
      catch (const std::bad_alloc &) { r.status = CpuOom; }
      catch (const std::exception &e) {
        r.status = ComputationFailed;
        snprintf(r.diagnostic, sizeof(r.diagnostic), "%.215s", e.what());
      }
      catch (...) { r.status = ComputationFailed; }
      if (r.status) candidate = {};
    }
    else return 5;
    *out = r;
    if (!SetEvent(handle(4))) return 6;
  }
  return 0;
}
