// Windows x64 Worker. No Blender or Python headers.
#include <windows.h>

#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <stdexcept>
#include <thread>
#include <vector>

#include "QX_wire.hh"
using namespace qx_wire;
using std::vector;
static constexpr char key[] = "qx_nedo_plus@0.4.0";
struct Data {
  std::mutex m;
  std::condition_variable cv;
  uint64_t session = 0, tick = 0, steps = 0;
  uint32_t n = 0, faces = 0, error = 0, body = 0, edges = 0, corners = 0,
           body_faces = 0;
  bool busy = false;
  int mode = 0;
  float frame = 0;
  uint32_t broken = 0;
  int cache_first = 0, cache_last = -1;
  bool pending = false, ready = false;
  vector<float> input, output;
  char diagnostic[240]{};
};
static Data job;
extern "C" __declspec(dllexport) size_t read_state(float *dst, size_t length) {
  std::unique_lock lock(job.m);
  job.cv.wait(lock, [] { return job.pending; });
  if (job.input.size() != length) return 0;
  memcpy(dst, job.input.data(), length * 4);
  job.pending = false;
  job.busy = true;
  return length;
}
extern "C" __declspec(dllexport) void solved(const float *src, size_t length,
                                             uint64_t steps, uint32_t broken,
                                             int cache_first, int cache_last) {
  std::lock_guard lock(job.m);
  if (length != job.output.size()) {
    job.error = ComputationFailed;
    job.cv.notify_all();
    return;
  }
  memcpy(job.output.data(), src, length * 4);
  job.broken = broken;
  job.steps = steps;
  job.cache_first = cache_first;
  job.cache_last = cache_last;
  job.ready = true;
  job.busy = false;
  job.cv.notify_all();
}
extern "C" __declspec(dllexport) void report(uint32_t e, const char *msg) {
  std::lock_guard lock(job.m);
  job.error = e;
  job.cv.notify_all();
  snprintf(job.diagnostic, sizeof(job.diagnostic), "%.225s", msg);
}
static void compute(unsigned n, unsigned tris, unsigned m, unsigned nf) {
  wchar_t home[980];
  const DWORD len = GetEnvironmentVariableW(L"QX_NEDO_ROOT", home, 960);
  if (len < 3 || len >= 960 || home[1] != L':' || (home[2] != L'\\' && home[2] != L'/'))
    return report(Unsupported, "QX_NEDO_ROOT: set an absolute local NeDO directory");
  wcscat_s(home, L"\\runtime");
  if (!SetDllDirectoryW(home)) return report(Unsupported, "runtime");
  wchar_t lib[1024], exe[1024], ns[32], ts[32], ms[32], fs[32];
  swprintf_s(lib, L"%s\\python311.dll", home);
  swprintf_s(exe, L"%s\\python.exe", home);
  swprintf_s(ns, L"%u", n);
  swprintf_s(ts, L"%u", tris);
  swprintf_s(ms, L"%u", m);
  swprintf_s(fs, L"%u", nf);
  const auto dll = LoadLibraryW(lib);
  auto mainPy = dll ? reinterpret_cast<int (*)(int, wchar_t **)>(
                          GetProcAddress(dll, "Py_Main"))
                    : nullptr;
  if (!mainPy) return report(ComputationFailed, "MISSING_LOCAL_PYTHON");
  wchar_t a[] = L"-I", b[] = L"-B", u[] = L"-u", script[] = L"solver_plus.py";
  wchar_t es[32], cs[32];
  swprintf_s(es, L"%u", job.edges);
  swprintf_s(cs, L"%u", job.corners);
  wchar_t *args[] = {exe, a, b, u, script, ns, ts, ms, fs, es, cs, nullptr};
  mainPy(11, args);
  std::lock_guard lock(job.m);
  if (!job.error) job.error = ComputationFailed;
  job.cv.notify_all();
}
struct Map {
  void *ptr = nullptr;
  Map(uint64_t h, DWORD access, size_t bytes) {
    ptr = MapViewOfFile((HANDLE)h, access, 0, 0, bytes);
    CloseHandle((HANDLE)h);
  }
  ~Map() {
    if (ptr) UnmapViewOfFile(ptr);
  }
};
static void process(const Task &t, Reply &r) {
  const auto n = t.count, f = t.triangles;
  constexpr uint32_t columns = 18;
  if (!t.session || !t.tick || !n || !f || n > max_points || f > max_points ||
      t.column != columns || t.source_size || t.release_event ||
      strcmp(t.effect, "cloth")) {
    r.status = Unsupported;
    return;
  }
  // Inspect only the descriptor table before mapping the full validated span.
  const auto *table = static_cast<const SocketPlane *>(MapViewOfFile(
      (HANDLE)t.input, FILE_MAP_READ, 0, 0, columns * sizeof(SocketPlane)));
  if (!table) {
    r.status = MappingFailed;
    return;
  }
  const uint64_t m = table[1].count, nf = table[14].count, e = table[11].count,
                 c = table[15].count;
  UnmapViewOfFile(table);
  if (m > max_points || nf > max_points || bool(m) != bool(nf) || !e || !c ||
      e > max_points || c > max_points) {
    r.status = Unsupported;
    return;
  }
  const uint64_t params = 7 * n + 3 * m, topo = params + 9 + 2 * e;
  const uint64_t clock = topo + 3 * (nf + c), floats = clock + 3 + 3 * f,
                 output = 3 * c + e;
  Map in(t.input, FILE_MAP_READ, columns * sizeof(SocketPlane) + 4 * floats);
  Map out(t.output, FILE_MAP_WRITE, 4 * output);
  if (!in.ptr || !out.ptr) {
    r.status = MappingFailed;
    return;
  }
  const auto *p = static_cast<const SocketPlane *>(in.ptr);
  const char *ids[] = {
      "mesh",      "collider", "pin",      "force",    "gravity", "iterations",
      "steps",     "radius",   "run",      "anchor",   "target",  "allow",
      "threshold", "result",   "collider", "$corners", "$time",   "$split"};
  const uint32_t types[] = {
      Positions,     Positions,   Scalar,     Vec3,      Scalar,
      Scalar,        Scalar,      Scalar,     Scalar,    Scalar,
      Vec3,          EdgeBoolean, EdgeScalar, Positions, TriangleIndices,
      CornerIndices, Vec3,        EdgeBoolean};
  const uint32_t shapes[] = {MeshVertices,
                             AuxiliaryVertices,
                             MeshVertices,
                             MeshVertices,
                             Single,
                             Single,
                             Single,
                             Single,
                             Single,
                             Single,
                             Single,
                             SurfaceEdges,
                             SurfaceEdges,
                             SurfaceCorners,
                             AuxiliaryTriangles,
                             SurfaceCorners,
                             Single,
                             SurfaceEdges};
  const uint64_t counts[] = {n, m, n, n, 1, 1,  1, 1, 1,
                             1, 1, e, e, c, nf, c, 1, e};
  uint64_t off = columns * sizeof(SocketPlane), dst = 0;
  for (unsigned i = 0; i < columns; ++i) {
    const bool result = i == 13 || i == 17;
    const uint64_t count = counts[i];
    const uint32_t stride =
        types[i] == Scalar || types[i] == EdgeBoolean || types[i] == EdgeScalar
            ? 4
            : 12;
    auto &cursor = result ? dst : off;
    if (strncmp(p[i].id, ids[i], 40) || p[i].type != types[i] ||
        p[i].shape != shapes[i] || p[i].stride != stride ||
        p[i].count != count ||
        p[i].access != (result  ? 2
                        : count ? 1
                                : 0) ||
        p[i].offset != (count ? cursor : 0)) {
      r.status = Unsupported;
      return;
    }
    cursor += stride * count;
  }
  const auto *src = reinterpret_cast<const float *>(p + columns);
  const auto *corners = reinterpret_cast<const uint32_t *>(src + topo + 3 * nf);
  const float frame = src[clock], play = src[params + 4];
  if (play != 0 && play != 1 && play != 2) {
    r.status = Unsupported;
    return;
  }
  std::unique_lock lock(job.m);
  if (!job.session) {
    job.input.resize(floats);
    job.output.resize(output);
    job.body = uint32_t(m);
    job.session = t.session;
    job.n = uint32_t(n);
    job.faces = uint32_t(f);
    job.edges = uint32_t(e);
    job.corners = uint32_t(c);
    job.body_faces = uint32_t(nf);
    for (uint64_t i = 0; i < c; ++i) {
      if (corners[3 * i] >= n || corners[3 * i + 1] >= e) {
        r.status = Unsupported;
        return;
      }
      memcpy(job.output.data() + 3 * i, src + 3 * corners[3 * i], 12);
    }
    std::thread(compute, job.n, job.faces, uint32_t(m), uint32_t(nf)).detach();
  }
  if (job.session != t.session || job.n != n || job.faces != f ||
      job.tick > t.tick || job.body != m || job.body_faces != nf ||
      job.corners != c || job.edges != e || job.input.size() != floats ||
      (job.tick &&
       (memcmp(job.input.data(), src, n * 12) ||
        memcmp(job.input.data() + topo, src + topo, (nf + c) * 12) ||
        memcmp(job.input.data() + clock + 3, src + clock + 3, f * 12) ||
        job.input[params + 1] != src[params + 1]))) {
    r.status = ComputationFailed;
    strcpy_s(r.diagnostic, "REST_TOPOLOGY_OR_ITERATIONS_CHANGED");
    return;
  }
  const bool init = !job.tick, timeline = play == 2;
  const bool submit =
      init || (job.ready && (timeline ? (job.mode != 2 || frame != job.frame)
                                      : (play == 1 && job.tick != t.tick)));
  job.tick = t.tick;
  if (submit && !job.error) {
    memcpy(job.input.data(), src, floats * 4);
    if (init) job.input[params + 4] = 0;
    job.pending = true;
    job.cv.notify_one();
    if (timeline && !init) {
      job.cv.wait(lock,
                  [] { return job.error || (!job.pending && !job.busy); });
    }
  } else if (job.ready && !play)
    job.pending = false;
  if (job.ready) {
    job.mode = int(play);
    job.frame = frame;
  }
  if (job.error) {
    r.status = job.error;
    memcpy(r.diagnostic, job.diagnostic, sizeof(job.diagnostic));
    return;
  }
  memcpy(out.ptr, job.output.data(), output * 4);
  r.access = 2;
  r.format = SocketPlanes;
  r.count = output;
  r.bytes = output * 4;
  r.stride = 4;
  if (!job.ready)
    strcpy_s(r.diagnostic, " WARMING_UP");
  else if (timeline && job.cache_first <= job.cache_last)
    snprintf(r.diagnostic, sizeof(r.diagnostic), " TIMELINE cache %d %d cuts %u step %llu",
             job.cache_first, job.cache_last, job.broken, job.steps);
  else
    snprintf(r.diagnostic, sizeof(r.diagnostic), " %s cuts %u step %llu",
             timeline    ? "TIMELINE"
             : play      ? "CUDA"
             : job.steps ? "PAUSED"
                         : "READY",
             job.broken, job.steps);
}
int wmain(int argc, wchar_t **argv) {
  SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX |
               SEM_NOOPENFILEERRORBOX);
  if (argc < 5) {
    return 1;
  }
  auto handle = [&](int i) {
    return HANDLE(uintptr_t(wcstoull(argv[i], nullptr, 10)));
  };
  for (int i = 1; i <= 4; ++i) {
    if (!SetHandleInformation(handle(i), HANDLE_FLAG_INHERIT, 0)) {
      return 1;
    }
  }
  const auto *task = static_cast<const Task *>(
      MapViewOfFile(handle(1), FILE_MAP_READ, 0, 0, sizeof(Task)));
  auto *reply = static_cast<Reply *>(
      MapViewOfFile(handle(2), FILE_MAP_WRITE, 0, 0, sizeof(Reply)));
  if (!task || !reply) {
    return 2;
  }
  uint64_t generation = 0;
  while (WaitForSingleObject(handle(3), INFINITE) == WAIT_OBJECT_0) {
    if (task->header.signature != magic || task->header.protocol != version ||
        strcmp(task->package, key) != 0) {
      return 3;
    }
    Reply r{};
    r.header = task->header;
    memcpy(r.package, task->package, sizeof(r.package));
    if (!generation && task->header.opcode == Hello) {
      generation = task->header.generation;
    } else if (generation && task->header.generation == generation &&
               task->header.opcode == SocketBatch) {
      try {
        process(*task, r);
      } catch (const std::bad_alloc &) {
        r.status = CpuOom;
      }
    } else {
      return 4;
    }

    *reply = r;
    if (!SetEvent(handle(4))) {
      return 5;
    }
  }
  return 6;
}
