/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Standalone reference peer. Build fault injection into the test package only. */
#include "QX_wire.hh"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <windows.h>

#ifdef QX_IMAGE
#  include "gpu_gain.hh"
#endif

#ifdef QX_WRANGLE
#  include "../../tools/qcycles_nodes/wrangle.hh"
#endif

#ifdef QX_CUDA_PROBE
extern "C" int qx_cuda_heap_probe();
#endif

using namespace qx_wire;

#ifdef QX_FAULTS
static HANDLE start_fixture(const wchar_t *mode)
{
  STARTUPINFOW si{};
  si.cb = sizeof(si);
  PROCESS_INFORMATION pi{};
  std::wstring command = std::wstring(L"helper.exe ") + mode;
  if (!CreateProcessW(
          L".\\helper.exe", command.data(), nullptr, nullptr, FALSE, 0, nullptr, nullptr, &si, &pi))
  {
    return nullptr;
  }
  CloseHandle(pi.hThread);
  return pi.hProcess;
}

static void inject(const std::string &effect, Reply &r, const float *input)
{
  if (effect == "helper" || effect == "helper_idle" || effect == "no_child") {
    if (effect != "no_child") {
      HANDLE child = start_fixture(L"sleep");
      if (!child) {
        r.status = Unsupported;
        return;
      }
      if (WaitForSingleObject(child, 30) != WAIT_TIMEOUT) {
        CloseHandle(child);
        r.status = Unsupported;
        return;
      }
      /* Test-only counter lets Blender open a synchronization handle before a fault. */
      r.compilations = GetProcessId(child);
      CloseHandle(child);
    }
    if (HANDLE extra = start_fixture(L"fail")) {
      CloseHandle(extra);
      r.status = Unsupported;
    }
  }
  else if (effect == "long_task") {
    /* Bounded test for legitimate work longer than the former five-second cap. */
    Sleep(5400);
  }
  else if (effect == "large_commit") {
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    MEMORYSTATUSEX memory{};
    memory.dwLength = sizeof(memory);
    if (!QueryInformationJobObject(
            nullptr, JobObjectExtendedLimitInformation, &limits, sizeof(limits), nullptr) ||
        limits.JobMemoryLimit != (8192ull << 20) ||
        limits.ProcessMemoryLimit != limits.JobMemoryLimit || !GlobalMemoryStatusEx(&memory) ||
        memory.ullAvailPageFile < (2ull << 30))
    {
      r.status = Unsupported;
      return;
    }
    /* Exercise a commit above the legacy limit, without touching the pages. */
    void *block = VirtualAlloc(nullptr, 513u << 20, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    if (block) {
      VirtualFree(block, 0, MEM_RELEASE);
    }
    else {
      r.status = CpuOom;
    }
  }
  else if (effect == "child_memory" || effect == "group_oom") {
    void *held = nullptr;
    if (effect == "group_oom") {
      held = VirtualAlloc(nullptr, 48u << 20, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
      if (!held) {
        r.status = Unsupported;
        return;
      }
    }
    HANDLE child = start_fixture(L"memory");
    r.status = Unsupported;
    if (child) {
      DWORD code = 0;
      if (WaitForSingleObject(child, 900) == WAIT_OBJECT_0 && GetExitCodeProcess(child, &code)) {
        r.status = code == 0 ? Ok : code == 42 ? CpuOom : Unsupported;
      }
      CloseHandle(child);
    }
    if (held) {
      VirtualFree(held, 0, MEM_RELEASE);
    }
  }
  else if (effect == "helper_crash") {
    HANDLE child = start_fixture(L"fail");
    DWORD code = 0;
    r.status = Unsupported;
    if (child) {
      if (WaitForSingleObject(child, 900) == WAIT_OBJECT_0 &&
          GetExitCodeProcess(child, &code) && code == 3)
      {
        r.status = ComputationFailed;
        std::snprintf(r.diagnostic, sizeof(r.diagnostic), "HELPER_ABORT");
      }
      CloseHandle(child);
    }
  }
  else if (effect == "cpu_oom") {
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    if (!QueryInformationJobObject(
            nullptr, JobObjectExtendedLimitInformation, &limits, sizeof(limits), nullptr) ||
        !(limits.BasicLimitInformation.LimitFlags & JOB_OBJECT_LIMIT_PROCESS_MEMORY) ||
        limits.ProcessMemoryLimit != (512u << 20))
    {
      r.status = Unsupported;
      return;
    }
    /* Kernel refuses the commit against the private job cap. Never touch these pages. */
    void *ptr = VirtualAlloc(nullptr, 513u << 20, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    if (ptr) {
      VirtualFree(ptr, 0, MEM_RELEASE);
    }
    r.status = ptr ? ComputationFailed : CpuOom;
  }
  else if (effect == "gpu_oom") {
    r.status = GpuOom; /* Simulated backend allocation failure. */
  }
  else if (effect == "readonly") {
    *const_cast<volatile float *>(input) = 1;
  }
  else if (effect == "bad_read" || effect == "bad_write") {
    auto *guard = static_cast<volatile int *>(
        VirtualAlloc(nullptr, 4096, MEM_RESERVE | MEM_COMMIT, PAGE_NOACCESS));
    if (!guard) {
      r.status = CpuOom;
      return;
    }
    if (effect == "bad_read") {
      r.status = *guard;
    }
    else {
      *guard = 7;
    }
  }
  else if (effect == "hang") {
    Sleep(INFINITE);
  }
  else if (effect == "crash") {
    ExitProcess(91);
  }
  else if (effect == "late") {
    --r.header.generation;
  }
  else if (effect == "replay") {
    --r.header.request;
  }
  else if (effect == "offset") {
    r.offset = 4;
  }
  else if (effect == "size") {
    --r.bytes;
  }
  else if (effect == "count") {
    ++r.count;
  }
  else if (effect == "stride") {
    r.stride = 0;
  }
  else if (effect == "overflow") {
    r.count = UINT64_MAX / 4 + 1;
    r.stride = 16;
  }
  else if (effect == "access") {
    r.access = 1;
  }
  else if (effect == "format") {
    r.format = 0;
  }
  else if (effect == "wrong_version") {
    ++r.header.protocol;
  }
  else if (effect == "truncated") {
    r = {};
  }
  else if (effect == "oversize") {
    r.bytes = UINT64_MAX;
  }
  else if (effect == "malformed") {
    r.header.signature = 0;
  }
  else if (effect == "status") {
    r.status = UINT32_MAX;
  }
}
#endif

#if defined(QX_LAYERS) || defined(QX_LAYERS_FAULT)
static bool accepts_task(uint32_t opcode)
{
  return opcode == LayersBatch || opcode == LayersBatchGPU;
}

#  ifdef QX_LAYERS
static void depth_mix(
    const Task &t, Reply &r, const LayersShape &shape, const float *src, float *dst)
{
  if (strcmp(t.effect, "depth_mix") != 0) {
    r.status = Unsupported;
    return;
  }
  for (uint64_t i = 0; i < shape.floats; i++) {
    if (!std::isfinite(src[i])) {
      r.status = ComputationFailed;
      std::snprintf(r.diagnostic,
                    sizeof(r.diagnostic),
                    "Non-finite input at float %llu",
                    static_cast<unsigned long long>(i));
      return;
    }
  }
  const auto at = [&](unsigned plane, size_t pixel) {
    return src + shape.offsets[plane] +
           ((t.column & (1u << plane)) ? 0 : pixel * layer_channels[plane]);
  };
  const uint32_t width = t.header.reserved, height = t.reserved;
  const float black[4]{};
  for (size_t i = 0; i < t.count; i++) {
    const float *image = at(0, i);
    const double mask = *at(2, i);
    const float value = *at(3, i);
    const float depth = *at(5, i);
    const double w = depth <= value ? std::clamp(mask * t.offset[0], 0.0, 1.0) : 0.0;
    const float *overlay = at(1, 0);
    if (w > 0.0 && !(t.column & (1u << 1))) {
      /* Backward sample at destination + displacement. Half ties go toward +infinity.
       * Check bounds in double before converting even very large offsets to indices. */
      const float *vector = at(4, i);
      const double x = std::floor(double(i % width) + vector[0] + 0.5);
      const double y = std::floor(double(i / width) + vector[1] + 0.5);
      overlay = x >= 0 && x < width && y >= 0 && y < height ?
                    at(1, size_t(y) * width + size_t(x)) :
                    black;
    }
    /* Interpolate all four premultiplied channels in double without a float B-A overflow. */
    for (size_t c = 0; c < 4; c++) {
      dst[4 * i + c] = float((1.0 - w) * image[c] + w * overlay[c]);
    }
  }
}
#  else
static void layers_fault(const Task &t, Reply &r, const float *src, float *dst)
{
  /* Establish a well-defined identity result first, including Single Image broadcasts. */
  if (t.column & 1u) {
    for (size_t i = 0; i < t.count; i++) {
      memcpy(dst + 4 * i, src, 4 * sizeof(float));
    }
  }
  else {
    memcpy(dst, src, r.bytes);
  }
  if (strcmp(t.effect, "layers_shape") == 0) {
    r.format ^= 1u << 8; /* Lie about Image's Single bit, even for a 1x1 texture. */
  }
  else if (strcmp(t.effect, "layers_stride") == 0) {
    r.stride = 0;
  }
  else if (strcmp(t.effect, "layers_overflow") == 0) {
    r.count = UINT64_MAX / 4 + 1;
  }
  else if (strcmp(t.effect, "layers_nan") == 0) {
    memset(dst + 4 * t.count - 1, 0xff, sizeof(float));
  }
  else if (strcmp(t.effect, "layers_overrun") == 0) {
    reinterpret_cast<uint8_t *>(dst)[r.bytes] = 0; /* First byte in the mapped guard. */
  }
  else if (strcmp(t.effect, "layers_crash") == 0) {
    ExitProcess(93);
  }
  else if (strcmp(t.effect, "layers_recover") != 0 && strcmp(t.effect, "layers_prefer") != 0) {
    r.status = Unsupported;
  }
}
#  endif

static void process(const Task &t, Reply &r)
{
  const HANDLE in = HANDLE(uintptr_t(t.input)), out = HANDLE(uintptr_t(t.output));
  const LayersShape shape = layers_shape(t.count, t.column);
  if (t.header.opcode != LayersBatch || !shape.floats ||
      uint64_t(t.header.reserved) * t.reserved != t.count || t.source_size ||
      !std::isfinite(t.offset[0]) || !std::memchr(t.effect, 0, sizeof(t.effect)))
  {
    /* Both packages use CPU compute. GPU compositing is staged by the host. */
    CloseHandle(in);
    CloseHandle(out);
    r.status = Unsupported;
    return;
  }

  r.count = t.count;
  r.stride = 4 * sizeof(float);
  r.bytes = t.count * r.stride;
  r.format = LayersRGBA | (t.column << 8);
  r.access = 2;
  const auto *src = static_cast<const float *>(
      MapViewOfFile(in, FILE_MAP_READ, 0, 0, shape.floats * sizeof(float)));
  auto *dst = static_cast<float *>(MapViewOfFile(out, FILE_MAP_WRITE, 0, 0, r.bytes + guard_size));
  CloseHandle(in);
  CloseHandle(out);
  if (!src || !dst) {
    r.status = MappingFailed;
  }
  else {
#  ifdef QX_LAYERS
    depth_mix(t, r, shape, src, dst);
#  else
    layers_fault(t, r, src, dst);
#  endif
  }
  if (src) {
    UnmapViewOfFile(src);
  }
  if (dst) {
    UnmapViewOfFile(dst);
  }
}
#else
#  ifdef QX_SCHEMA
#    ifdef QX_PRIVATE
/* Only this worker knows the sample representation. Readers never mutate it.
 * Reap retired storage before any further allocation, including after fan-out. */
static uint32_t samples(const Task &t, const float *input, float *output)
{
  struct Block {
    Ticket ticket;
    HANDLE retired;
    std::vector<float> values;
  };
  static std::vector<Block> blocks;
  for (auto it = blocks.begin(); it != blocks.end();) {
    if (WaitForSingleObject(it->retired, 0) == WAIT_OBJECT_0) {
      CloseHandle(it->retired);
      it = blocks.erase(it);
    }
    else {
      ++it;
    }
  }
  constexpr size_t count = 16384;
  if (t.release_event) {
    const HANDLE retired = HANDLE(uintptr_t(t.release_event));
    if (WaitForSingleObject(retired, 0) != WAIT_TIMEOUT) {
      return ComputationFailed;
    }
    Ticket ticket{t.header.generation, t.header.request, 1, count * sizeof(float)};
    blocks.push_back({ticket, retired, std::vector<float>(count, *input)});
#      ifdef QX_PRIVATE_FAULT
    if (!strcmp(t.effect, "bad_ticket")) {
      ticket.request--;
    }
    if (!strcmp(t.effect, "oversized_ticket")) {
      ticket.bytes = UINT64_MAX;
    }
#      endif
    memcpy(output, &ticket, sizeof(ticket));
    return Ok;
  }
  Ticket ticket;
  memcpy(&ticket, input, sizeof(ticket));
  for (const Block &block : blocks) {
    if (!memcmp(&ticket, &block.ticket, sizeof(ticket))) {
#      ifdef QX_PRIVATE_FAULT
      if (!strcmp(t.effect, "crash_read")) {
        ExitProcess(91);
      }
      if (!strcmp(t.effect, "hang_read")) {
        Sleep(INFINITE);
      }
#      endif
      *output = block.values.back();
      return Ok;
    }
  }
  return ComputationFailed;
}
#    endif

#    ifdef QX_PREVIEW
/* A quad made of two triangles. Test the full host layout without a GPU. */
static void preview_surface(const Task &t, Reply &r, HANDLE input, HANDLE output)
{
  constexpr size_t header = 7 * sizeof(SocketPlane);
  constexpr size_t bytes = header + 48 + 20 + 20 + 72 + 12 + 24;
  const auto *src = static_cast<const uint8_t *>(MapViewOfFile(input, FILE_MAP_READ, 0, 0, bytes));
  auto *dst = static_cast<float *>(MapViewOfFile(output, FILE_MAP_WRITE, 0, 0, 92));
  CloseHandle(input);
  CloseHandle(output);
  const uint32_t types[] = {Positions, EdgeScalar, EdgeBoolean, Positions, CornerIndices, Vec3, EdgeBoolean};
  const uint32_t shapes[] = {MeshVertices, SurfaceEdges, SurfaceEdges, SurfaceCorners,
                             SurfaceCorners, Single, SurfaceEdges};
  const uint64_t offsets[] = {header, header+48, header+68, 0, header+88, header+160, 72};
  const uint64_t counts[] = {4, 5, 5, 6, 6, 1, 5};
  const auto *table = reinterpret_cast<const SocketPlane *>(src);
  bool valid = src && dst && t.count == 4 && t.column == 7 && t.triangles == 2 && t.session;
  for (int i = 0; valid && i < 7; i++) {
    const auto &p = table[i];
    valid = p.type == types[i] && p.shape == shapes[i] && p.offset == offsets[i] &&
            p.count == counts[i] && p.access == (i == 3 || i == 6 ? 2u : 1u) &&
            p.stride == (p.shape == SurfaceEdges ? 4u : 12u);
  }
  if (valid) {
    const auto *vertices = reinterpret_cast<const float *>(src + header);
    const auto *amount = vertices + 12;
    const auto *selection = amount + 5;
    const auto *corners = reinterpret_cast<const uint32_t *>(src + offsets[4]);
    const auto *time = reinterpret_cast<const float *>(src + offsets[5]);
    const auto *tris = reinterpret_cast<const uint32_t *>(src + bytes - 24);
    for (int i = 0; i < 5; i++) {
      dst[18 + i] = amount[i] < 0 ? 0.5f : selection[i];
    }
    for (int i = 0; i < 6; i++) {
      const uint32_t v = corners[3 * i], e = corners[3 * i + 1], f = corners[3 * i + 2];
      if (v >= 4 || e >= 5 || f >= 2 || tris[i] >= 6 || time[1] <= 0) {
        valid = false;
        break;
      }
      dst[3 * i] = vertices[3 * v];
      dst[3 * i + 1] = time[0];
      dst[3 * i + 2] = f * amount[e] * selection[e];
    }
    if (valid) {
      r.status = Ok;
      r.access = 2;
      r.format = SocketPlanes;
      r.count = 23;
      r.bytes = 92;
      r.stride = 4;
    }
  }
  if (src) {
    UnmapViewOfFile(src);
  }
  if (dst) {
    UnmapViewOfFile(dst);
  }
}
#    endif

/* A fixture for independent layouts on one transport. All destination
 * ranges are fixed by the host, never returned as pointers or inferred from pixels. */
static void process_sockets(const Task &t, Reply &r)
{
  HANDLE in = HANDLE(uintptr_t(t.input)), out = HANDLE(uintptr_t(t.output));
  r.status = Unsupported;
  if (!t.column || !t.count || t.count > max_points || t.source_size ||
      !memchr(t.effect, 0, sizeof(t.effect)))
  {
    CloseHandle(in);
    CloseHandle(out);
    return;
  }
#    ifdef QX_PREVIEW
  if (!strcmp(t.effect, "preview_surface")) {
    return preview_surface(t, r, in, out);
  }
#    endif
  const size_t header = size_t(t.column) * sizeof(SocketPlane);
  const auto *table = static_cast<const SocketPlane *>(
      MapViewOfFile(in, FILE_MAP_READ, 0, 0, header));
  if (!table) {
    CloseHandle(in);
    CloseHandle(out);
    r.status = MappingFailed;
    return;
  }
  uint64_t bytes[2] = {header, 0};
  struct Binding {
    const float *in;
    float *out;
    size_t step;
  } b[10]{};
#    ifdef QX_PRIVATE
  constexpr bool comp = false;
  const char *types = t.release_event ? "fR" : "rF";
#    else
  const bool points = !strcmp(t.effect, "blend_points");
#      ifdef QX_FAULTS
  const bool planes = !strncmp(t.effect, "planes_", 7);
#      else
  const bool planes = !strcmp(t.effect, "blend_planes");
#      endif
  const bool combine = !strcmp(t.effect, "combine_planes");
#      ifdef QX_PREVIEW
  const bool reference = !strcmp(t.effect, "preview_reference");
  const bool offset = reference || !strcmp(t.effect, "preview_offset");
#      else
  const bool offset = !strcmp(t.effect, "offset");
#      endif
  const bool full = !strcmp(t.effect, "sim_full");
  const bool simulation = full || !strcmp(t.effect, "sim_step");
  const bool number = !strcmp(t.effect, "double");
  const bool comp = planes || combine;
  /* The fixture knows its own expected types. Lower-case letters are inputs,
   * upper-case letters are outputs. No unchecked indexing into a mapped view. */
  const char *types = points  ? "fppsvFP" :
                      planes  ? "fcscvffSCV" :
                      combine ? "csvC" :
                      offset  ? "pvP" :
                      simulation ? "pfffPi" :
                      number  ? "fF" :
                                "";
#    endif
#    ifdef QX_PREVIEW
  if (reference) {
    types = "pvaPi";
  }
#    endif
  bool valid = t.column == strlen(types) &&
               (comp ? uint64_t(t.header.reserved) * t.reserved == t.count :
                       !t.header.reserved && !t.reserved);
  for (uint32_t i = 0; valid && i < t.column; i++) {
    const SocketPlane &p = table[i];
#    ifdef QX_PREVIEW
    if (reference && (i == 2 || i == 4)) {
      const bool present = table[2].access == 1;
      valid = !strncmp(p.id, "ref", sizeof(p.id)) && p.stride == 12 &&
              p.shape == (i == 2 ? AuxiliaryVertices : AuxiliaryTriangles) &&
              p.type == (i == 2 ? Positions : TriangleIndices) &&
              p.count == (present ? (i == 2 ? 8 : 12) : 0) &&
              p.access == uint32_t(present) && p.offset == (present ? bytes[0] : 0);
      bytes[0] += p.count * 12;
      continue;
    }
#    endif
    if (types[i] == 'i') {
      valid = !strncmp(p.id, "$simulation", sizeof(p.id)) && p.type == SimulationInfo &&
              p.shape == Single && p.stride == sizeof(SimulationSample) && p.count == 1 &&
              p.access == 1 && p.offset == bytes[0];
      bytes[0] += sizeof(SimulationSample);
      continue;
    }
    const char code = types[i] | 32;
    const bool output = types[i] != code;
    const uint32_t type = code == 'r' ? Private :
                          code == 'p' ? Positions :
                          code == 'v' ? Vec3 :
                          code == 'c' ? RGBA :
                                        Scalar;
    const uint32_t width = type == Private ? sizeof(Ticket) / 4 : type == Positions ? 3 : type;
    const bool single = code == 'r' || code == 'f' || (!comp && type == Vec3);
    if (p.type != type || p.stride != 4 * width || !memchr(p.id, 0, sizeof(p.id)) ||
        (single ? p.shape != Single :
         comp   ? (p.shape != Single && p.shape != ImagePlane) :
                  p.shape != MeshVertices))
    {
      valid = false;
      break;
    }
    if (output && !p.access) {
      valid = !p.offset && !p.count;
      continue;
    }
    if (p.access != (output ? 2u : 1u) || p.count != (p.shape == Single ? 1 : t.count) ||
        (output && p.shape == Single && !single && t.count != 1) ||
        p.offset != bytes[p.access - 1] ||
        !valid_range(p.offset, p.count, p.stride, SIZE_MAX - guard_size))
    {
      valid = false;
      break;
    }
    bytes[p.access - 1] += p.stride * p.count;
  }
  UnmapViewOfFile(table);
#    ifdef QX_PREVIEW
  const uint64_t topology = bytes[0];
  valid &= offset && t.session && t.tick && t.triangles &&
           t.triangles <= (SIZE_MAX - topology) / 12;
  if (valid) {
    bytes[0] += t.triangles * 12;
  }
#    else
  valid &= !t.session && !t.tick && !t.triangles;
#    endif
  if (!valid || !bytes[1]) {
    CloseHandle(in);
    CloseHandle(out);
    return;
  }
  const auto *src = static_cast<const uint8_t *>(MapViewOfFile(in, FILE_MAP_READ, 0, 0, bytes[0]));
  auto *dst = static_cast<uint8_t *>(
      MapViewOfFile(out, FILE_MAP_WRITE, 0, 0, bytes[1] + guard_size));
  CloseHandle(in);
  CloseHandle(out);
  if (!src || !dst) {
    r.status = MappingFailed;
  }
  else {
    table = reinterpret_cast<const SocketPlane *>(src);
    for (uint32_t i = 0; i < t.column; i++) {
      const SocketPlane &p = table[i];
      if (p.access == 1) {
        b[i].in = reinterpret_cast<const float *>(src + p.offset);
      }
      if (p.access == 2) {
        b[i].out = reinterpret_cast<float *>(dst + p.offset);
      }
      b[i].step = p.shape == Single ? 0 : p.stride / 4;
    }
#    ifdef QX_PRIVATE
    r.status = samples(t, b[0].in, b[1].out);
#    else
    if (points) {
      if (b[5].out) {
        *b[5].out = *b[0].in;
      }
      if (b[6].out) {
        for (size_t i = 0; i < t.count; i++) {
          for (size_t c = 0; c < 3; c++) {
            const size_t j = 3 * i + c;
            const float a = b[1].in[j];
            b[6].out[j] = a + *b[0].in * b[3].in[i] * (b[2].in[j] - a) + b[4].in[c];
          }
        }
      }
    }
    else if (planes) {
      for (size_t i = 0; i < t.count; i++) {
        const float f = *b[0].in * b[2].in[i * b[2].step];
        if (b[7].out) {
          b[7].out[i] = f;
        }
        if (b[8].out) {
          for (size_t c = 0; c < 4; c++) {
            b[8].out[4 * i + c] = (1 - f) * b[1].in[i * b[1].step + c] +
                                  f * b[3].in[i * b[3].step + c];
          }
        }
        if (b[9].out) {
          for (size_t c = 0; c < 3; c++) {
            b[9].out[3 * i + c] = b[4].in[i * b[4].step + c] + (c == 2 ? 0 : *b[5 + c].in);
          }
        }
      }
    }
    else if (combine) {
      for (size_t i = 0; i < t.count; i++) {
        b[3].out[4 * i] = b[0].in[i * b[0].step];
        b[3].out[4 * i + 1] = b[1].in[i * b[1].step];
        b[3].out[4 * i + 2] = b[2].in[i * b[2].step];
        b[3].out[4 * i + 3] = b[0].in[i * b[0].step + 3];
      }
    }
    else if (offset) {
#      ifdef QX_PREVIEW
      if (reference) {
        b[2].out = b[3].out;
      }
#      endif
      for (size_t i = 0; i < t.count; i++) {
        for (size_t j = 0; j < 3; j++) {
          b[2].out[3 * i + j] = b[0].in[3 * i + j] + b[1].in[j] * float(t.tick ? t.tick : 1);
        }
      }
    }
    else if (simulation) {
      SimulationSample sample;
      memcpy(&sample, b[5].in, sizeof(sample));
      /* Constant velocity has an exact replay from frame 1. Within a zone
       * both examples take the graph's explicit delta and previous state.
       * The Y and Z increments make iteration identity observable. */
      const bool feedback = sample.zone >= 0 || sample.iteration >= 0;
      const float dt = full && !feedback ? (sample.frame - 1) / sample.fps : *b[2].in;
      for (size_t i = 0; i < t.count; i++) {
        b[4].out[i * 3] = b[0].in[i * 3] + dt * *b[1].in;
        b[4].out[i * 3 + 1] = b[0].in[i * 3 + 1] + (sample.iteration + 1) * dt;
        b[4].out[i * 3 + 2] = b[0].in[i * 3 + 2] + (sample.zone >= 0 ? dt : 0);
      }
    }
    else {
      *b[1].out = *b[0].in * 2;
    }
    r.status = Ok;
    if (simulation) {
      const float fault = *b[3].in;
      if (fault == 1) {
        *b[4].out = NAN;
      }
      if (fault == 2) {
        r.status = CpuOom;
      }
      if (fault == 3) {
        r.status = GpuOom;
      }
      if (fault == 4) {
        ExitProcess(42);
      }
      if (fault == 5) {
        Sleep(4000);
        r.status = ComputationFailed;
      }
    }
#    endif
#    ifdef QX_PREVIEW
    const auto *vertices = reinterpret_cast<const uint32_t *>(src + topology);
    for (uint64_t i = 0; i < 3 * t.triangles; i++) {
      if (vertices[i] >= t.count) {
        r.status = Unsupported;
      }
    }
    if (reference && b[2].in) {
      const auto *indices = reinterpret_cast<const uint32_t *>(b[4].in);
      for (int i = 0; i < 36; ++i) {
        if (indices[i] >= 8) {
          r.status = Unsupported;
        }
      }
      *b[2].out += std::abs(*b[2].in);
    }
    /* Controlled preview fault injection, only in this test package. */
    const float fault = b[1].in[1];
    if (fault == 1) {
      ExitProcess(42);
    }
    if (fault == 2) {
      r.status = CpuOom;
    }
    if (fault == 3) {
      r.status = GpuOom;
    }
    if (fault == 4) {
      *b[2].out = NAN;
    }
    if (fault == 5) {
      std::snprintf(r.diagnostic, sizeof(r.diagnostic), "WARNING Preview sample");
    }
#    endif
    r.format = SocketPlanes;
    r.stride = 4;
    r.count = bytes[1] / 4;
    r.bytes = bytes[1];
    r.access = 2;
#    ifdef QX_FAULTS
    const std::string effect(t.effect + 7);
    inject(effect, r, reinterpret_cast<const float *>(src));
    if (effect == "warn" || effect == "nan") {
      std::snprintf(r.diagnostic, sizeof(r.diagnostic), "WARNING Constant input\nignored");
    }
    if (effect == "overrun") {
      dst[bytes[1]] = 0;
    }
    if (effect == "nan") {
      memset(dst + bytes[1] - 4, 0xff, 4);
    }
#    endif
  }
  if (src) {
    UnmapViewOfFile(src);
  }
  if (dst) {
    UnmapViewOfFile(dst);
  }
}
#  endif

static bool accepts_task(uint32_t opcode)
{
#  ifdef QX_SCHEMA
  return opcode == SocketBatch;
#  else
  return opcode == ColorBatch || opcode == ColorBatchGPU || opcode == MeshBatch;
#  endif
}

static void process_mesh(const Task &t, Reply &r)
{
  /* Bound both products before mapping. Recompute the exact shape from a private
   * schema copy before interpreting floats, including the reference-only planes. */
  const uint32_t limit = 3 + 3 * max_columns;
  if (!t.count || t.count > max_points || !t.column || t.column > t.reserved ||
      t.reserved > limit || t.source_size > max_program || !memchr(t.effect, 0, sizeof(t.effect)))
  {
    r.status = Unsupported;
    return;
  }
  const size_t input_bytes = sizeof(MeshSchema) + t.count * (t.reserved * 4 + 1);
  r.count = t.count;
  r.stride = t.column * 4;
  r.bytes = t.count * r.stride;
  r.format = MeshColumns;
  r.access = 2;
  const HANDLE in = HANDLE(uintptr_t(t.input)), out = HANDLE(uintptr_t(t.output));
  const auto *base = static_cast<const uint8_t *>(
      MapViewOfFile(in, FILE_MAP_READ, 0, 0, input_bytes));
  auto *dst = static_cast<float *>(MapViewOfFile(out, FILE_MAP_WRITE, 0, 0, r.bytes + guard_size));
#  ifdef QX_FAULTS
  if (!strcmp(t.effect, "map_fail")) {
    void *bad = MapViewOfFile(in, FILE_MAP_READ, 0, 0, input_bytes + 65536);
    if (bad) {
      UnmapViewOfFile(bad);
    }
    r.status = bad ? ComputationFailed : MappingFailed;
  }
#  endif
  CloseHandle(in);
  CloseHandle(out);
  if (!base || !dst) {
    r.status = MappingFailed;
  }
  else {
    MeshSchema schema{};
    memcpy(&schema, base, sizeof(schema));
    const MeshShape shape = mesh_shape(schema);
    if (schema.domain != t.header.reserved || shape.input != t.reserved ||
        shape.output != t.column || (schema.domain == MeshDetail && t.count != 1))
    {
      r.status = Unsupported;
    }
    else {
      const auto *src = reinterpret_cast<const float *>(base + sizeof(schema));
      [[maybe_unused]] const auto *selection = base + input_bytes - t.count;
      if (schema.domain != MeshDetail) {
        size_t read = schema.domain == MeshPoint ? 3 * t.count : 0;
        size_t write = read;
        memcpy(dst, src, read * sizeof(float));
        for (uint32_t i = 0; i < schema.columns; i++) {
          const MeshColumn &col = schema.bindings[i];
          const size_t size = col.width * t.count;
          if (!col.reference) {
            memcpy(dst + write, src + read, size * sizeof(float));
            write += size;
          }
          read += size;
        }
      }
#  ifdef QX_WRANGLE
      wrangle::execute(t, r, src, dst, selection, schema);
#  else
      const bool filter = !strcmp(t.effect, "attribute_filter");
      if (schema.domain != MeshPoint ||
          (filter &&
           (schema.columns != 1 || schema.bindings[0].width != 1 || schema.bindings[0].reference)))
      {
        r.status = Unsupported;
      }
      else {
        for (size_t i = 0; i < t.count; i++) {
          if (!selection[i]) {
            continue;
          }
          if (filter) {
            const size_t index = 3 * t.count + i;
            dst[index] = src[index] >= t.offset[0] ? 1.0f : 0.0f;
          }
          else {
            for (int j = 0; j < 3; j++) {
              dst[3 * i + j] += t.offset[j];
            }
          }
        }
      }
#    ifdef QX_FAULTS
      std::string effect(t.effect);
      if (effect.compare(0, 5, "mesh_") == 0) {
        effect.erase(0, 5);
        /* Overwrite unselected rows as well to exercise the host mask. */
        std::fill_n(dst, r.bytes / sizeof(float), 7.0f);
      }
      if (effect == "domain") {
        ++r.header.reserved;
      }
      else if (effect == "overrun") {
        reinterpret_cast<uint8_t *>(dst)[r.bytes] = 0;
      }
      else if (effect == "nan") {
        memset(dst + r.bytes / sizeof(float) - 1, 0xff, sizeof(float));
      }
      else {
        inject(effect, r, src);
      }
#    endif
#  endif
    }
  }
#  ifdef QX_FAULTS
  /* Simulate a worker retaining a writable alias after signalling completion. */
  static float *previous = nullptr;
  if (previous) {
    previous[0] = -12345.0f;
    UnmapViewOfFile(previous);
    previous = nullptr;
  }
  if (!strcmp(t.effect, "hold_output")) {
    previous = dst;
    dst = nullptr;
  }
#  endif
  if (base) {
    UnmapViewOfFile(base);
  }
  if (dst) {
    UnmapViewOfFile(dst);
  }
}

static void process(const Task &t, Reply &r)
{
#  ifdef QX_SCHEMA
  if (t.header.opcode == SocketBatch) {
    return process_sockets(t, r);
  }
#  endif
  if (t.header.opcode == MeshBatch) {
    return process_mesh(t, r);
  }
  if (t.count == 0 || t.count > max_points || t.column > 1 || t.source_size > max_program) {
    r.status = Unsupported;
    return;
  }
  const bool gpu = t.header.opcode == ColorBatchGPU;
  if (!t.header.reserved || !t.reserved || uint64_t(t.header.reserved) * t.reserved != t.count ||
      (t.column && t.count != 1) || t.source_size != 0)
  {
    r.status = Unsupported;
    return;
  }
  r.format = t.column ? SingleRGBA : ImageRGBA;
  r.access = 2;
  r.count = t.count;
  r.stride = 16;
  r.bytes = r.count * r.stride;
  HANDLE in = HANDLE(uintptr_t(t.input)), out = HANDLE(uintptr_t(t.output));
  const auto *src = static_cast<const float *>(MapViewOfFile(in, FILE_MAP_READ, 0, 0, r.bytes));
  auto *dst = static_cast<float *>(MapViewOfFile(out, FILE_MAP_WRITE, 0, 0, r.bytes + guard_size));
  CloseHandle(in);
  CloseHandle(out);
  if (!src || !dst) {
    r.status = CpuOom;
  }
  else {
#  if defined(QX_IMAGE)
    const bool invert = strcmp(t.effect, "invert_rgb") == 0;
    const bool hardware = strcmp(t.effect, "gpu_gain") == 0;
    if (gpu) {
      static gain::Device device;
      r.status = hardware ? device.execute(t, src, dst) : Unsupported;
    }
    else if (strcmp(t.effect, "marker") == 0) {
      /* A one-pixel marker at an offset from image center, in local pixel coordinates. */
      const auto width = t.header.reserved;
      const auto height = t.reserved;
      memcpy(dst, src, r.bytes);
      const double x = std::floor(t.offset[1] + double(width / 2) + 0.5);
      const double y = std::floor(t.offset[2] + double(height / 2) + 0.5);
      if (x >= 0 && x < width && y >= 0 && y < height) {
        dst[(size_t(y) * width + size_t(x)) * 4] += t.offset[0];
      }
    }
    else if (!invert && !hardware && strcmp(t.effect, "gain") != 0) {
      r.status = Unsupported;
    }
    else {
      for (size_t i = 0; i < t.count * 4; i += 4) {
        const float alpha = src[i + 3];
        for (int c = 0; c < 3; c++) {
          const float x = src[i + c];
          dst[i + c] = invert ? x + t.offset[0] * (alpha - 2 * x) : x * t.offset[0];
        }
        dst[i + 3] = alpha;
      }
    }
#  elif defined(QX_CUDA_PROBE)
    if (gpu && strcmp(t.effect, "heap_oom") == 0) {
      const int stage = qx_cuda_heap_probe();
      if (stage == 0) {
        r.status = GpuOom;
      }
      else {
        std::snprintf(r.diagnostic, sizeof(r.diagnostic), "CUDA heap probe stage %d", stage);
        r.status = ComputationFailed;
      }
    }
    else if (!gpu && strcmp(t.effect, "heap_recover") == 0) {
      memcpy(dst, src, r.bytes);
    }
    else {
      r.status = Unsupported;
    }
#  elif defined(QX_FAULTS)
    memcpy(dst, src, r.bytes);
    const std::string id(t.effect);
    const std::string effect = id.substr(6);
    if (gpu) {
      /* Poisoned bytes must not survive a CPU fallback. */
      memset(dst, 0xff, r.bytes);
      if (id == "gpu_timeout") {
        Sleep(INFINITE);
      }
      if (id == "gpu_crash") {
        ExitProcess(92);
      }
      if (id == "gpu_late") {
        --r.header.generation;
      }
      if (id == "gpu_overrun") {
        reinterpret_cast<uint8_t *>(dst)[r.bytes] = 0;
      }
      r.status = id == "fallback_unsupported" ? Unsupported : GpuOom;
      if (id == "fallback_no_device" || id == "fallback_failed" || id == "fallback_partial") {
        r.status = Unsupported;
        strcpy_s(r.diagnostic, id == "fallback_partial" ? "GPU_UNAVAILABLE!" : "GPU_UNAVAILABLE");
      }
    }
    else if (id == "fallback_failed") {
      r.status = ComputationFailed;
    }
    else if (effect == "shape") {
      r.format = t.column ? ImageRGBA : SingleRGBA;
    }
    else if (effect == "width") {
      ++r.header.reserved;
    }
    else if (effect == "overrun") {
      reinterpret_cast<uint8_t *>(dst)[r.bytes] = 0;
    }
    else if (effect == "nan") {
      memset(dst, 0xff, sizeof(float));
    }
    else {
      inject(effect, r, src);
    }
#  else
    r.status = Unsupported;
#  endif
  }
  if (gpu && (r.status == Unsupported || r.status == GpuOom) &&
      strcmp(t.effect, "bad_gpu_layout") != 0)
  {
    r.bytes = r.count = r.stride = r.access = r.format = 0;
  }
  if (src) {
    UnmapViewOfFile(src);
  }
  if (dst) {
    UnmapViewOfFile(dst);
  }
}
#endif

int wmain(int argc, wchar_t **argv)
{
  SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
  if (argc < 5) {
    return 1;
  }
  auto handle = [&](int i) { return HANDLE(uintptr_t(wcstoull(argv[i], nullptr, 10))); };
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
        strcmp(task->package, QX_PACKAGE) != 0)
    {
      return 3;
    }
    Reply r{};
    r.header = task->header;
    memcpy(r.package, task->package, sizeof(r.package));
    if (!generation && task->header.opcode == Hello) {
      generation = task->header.generation;
    }
    else if (generation && task->header.generation == generation &&
             accepts_task(task->header.opcode))
    {
      try {
        process(*task, r);
      }
      catch (const std::bad_alloc &) {
        r.status = CpuOom;
      }
    }
    else {
      return 4;
    }
#ifdef QX_FAULTS
    const bool retire = strcmp(task->effect, "helper_idle") == 0;
#endif
    *reply = r;
    if (!SetEvent(handle(4))) {
      return 5;
    }
#ifdef QX_FAULTS
    if (retire) {
      Sleep(400);
      return 91;
    }
#endif
  }
  return 6;
}
