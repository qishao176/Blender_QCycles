/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Standalone reference peer. Build fault injection into the test package only. */
#include "QX_wire.hh"
#include <cstdlib>
#include <cstdio>
#include <cmath>
#include <cstring>
#include <string>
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
static void inject(const std::string &effect, Reply &r, const float *input)
{
  if (effect == "cpu_oom") {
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

static void process(const Task &t, Reply &r)
{
  if (t.count == 0 || t.count > max_points || t.column > 1 || t.source_size > max_program) {
    r.status = Unsupported;
    return;
  }
  const bool gpu = t.header.opcode == ColorBatchGPU;
  const bool image = gpu || t.header.opcode == ColorBatch;
  if (image && (!t.header.reserved || !t.reserved ||
                uint64_t(t.header.reserved) * t.reserved != t.count ||
                (t.column && t.count != 1) || t.source_size != 0))
  {
    r.status = Unsupported;
    return;
  }
  r.format = image ? (t.column ? SingleRGBA : ImageRGBA) : PointColumns;
  r.access = 2;
  r.count = t.count;
  r.stride = image || t.column ? 16 : 12;
  r.bytes = r.count * r.stride;
  HANDLE in = HANDLE(uintptr_t(t.input)), out = HANDLE(uintptr_t(t.output));
  const auto *src = static_cast<const float *>(
      MapViewOfFile(in, FILE_MAP_READ, 0, 0, r.bytes + (image ? 0 : t.count)));
  auto *dst = static_cast<float *>(MapViewOfFile(out, FILE_MAP_WRITE, 0, 0, r.bytes + guard_size));
#ifdef QX_FAULTS
  if (std::string(t.effect) == "map_fail") {
    /* Request a view larger than the section. The OS must reject it. */
    void *bad = MapViewOfFile(in, FILE_MAP_READ, 0, 0, r.bytes + t.count + 65536);
    if (bad) {
      UnmapViewOfFile(bad);
    }
    r.status = bad ? ComputationFailed : MappingFailed;
  }
#endif
  CloseHandle(in);
  CloseHandle(out);
  if (!src || !dst) {
    r.status = CpuOom;
  }
  else if (image) {
#if defined(QX_IMAGE)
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
#elif defined(QX_CUDA_PROBE)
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
#elif defined(QX_FAULTS)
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
#else
    r.status = Unsupported;
#endif
  }
  else {
#ifdef QX_FAULTS
    const std::string effect(t.effect);
#endif
    const auto *selected = reinterpret_cast<const uint8_t *>(src) + r.bytes;
    memcpy(dst, src, r.bytes);
#ifdef QX_WRANGLE
    wrangle::execute(t, r, src, dst, selected);
#else
    const bool filter = strcmp(t.effect, "attribute_filter") == 0;
    for (size_t i = 0; i < t.count; i++) {
      if (!selected[i]) {
        continue;
      }
      if (filter) {
        if (!t.column) {
          r.status = Unsupported;
          break;
        }
        const size_t index = 3 * t.count + i;
        dst[index] = src[index] >= t.offset[0] ? 1.0f : 0.0f;
      }
      else {
        for (int j = 0; j < 3; j++) {
          dst[3 * i + j] += t.offset[j];
        }
      }
    }
#endif
#ifdef QX_FAULTS
    const size_t payload_size = r.bytes;
    inject(effect, r, src);
    if (effect == "overrun") {
      reinterpret_cast<uint8_t *>(dst)[payload_size] = 0;
    }
    if (effect == "nan") {
      memset(dst, 0xff, sizeof(float));
    }
#endif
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

int wmain(int argc, wchar_t **argv)
{
  SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
  if (argc < 5) {
    return 1;
  }
  auto handle = [&](int i) { return HANDLE(uintptr_t(wcstoull(argv[i], nullptr, 10))); };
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
    else if (generation && task->header.generation == generation && (task->header.opcode == Execute || task->header.opcode == ColorBatch ||
              task->header.opcode == ColorBatchGPU))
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
    *reply = r;
    if (!SetEvent(handle(4))) {
      return 5;
    }
  }
  return 6;
}
