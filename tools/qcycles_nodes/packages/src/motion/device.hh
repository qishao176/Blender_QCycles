/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Driver-only CUDA backend, confined to the single-threaded worker.
 * The ZIP contains our own PTX, not a toolkit or a runtime DLL. */
#include <cuda.h>
#include <array>
#include <cstdio>
#include <utility>
#include "motion_ptx.hh"

namespace motion::gpu {
struct Failure {
  uint32_t status;
  int code;
  bool unavailable = false;
};

#define MOTION_DRIVER_FUNCS(X) \
  X(cuInit) X(cuDeviceGet) X(cuDevicePrimaryCtxRetain) X(cuDevicePrimaryCtxRelease) \
  X(cuCtxSetCurrent) X(cuModuleLoadData) X(cuModuleGetFunction) X(cuModuleUnload) \
  X(cuMemAlloc) X(cuMemFree) X(cuMemsetD32) X(cuMemcpyHtoD) X(cuMemcpyDtoH) \
  X(cuLaunchKernel) X(cuCtxSynchronize)
#define MOTION_STR_(x) #x
#define MOTION_STR(x) MOTION_STR_(x)

class Device {
  HMODULE library = nullptr;
  CUdevice device = 0;
  CUcontext context = nullptr;
  CUmodule module = nullptr;
#define DECLARE(fn) decltype(&::fn) p_##fn = nullptr;
  MOTION_DRIVER_FUNCS(DECLARE)
#undef DECLARE

  struct Buffer {
    CUdeviceptr data = 0;
    size_t bytes = 0;
  };
  // Retain a bounded set of allocations only while the same worker is running.
  std::array<Buffer, 24> pool{};
  size_t live_bytes = 0;
  uint32_t used = 0;

  static void check(CUresult code, bool init = false)
  {
    if (code == CUDA_SUCCESS) return;
    // Do not persist temporary resource or input failures for this registration.
    const bool unavailable = init && (code == CUDA_ERROR_NO_DEVICE ||
        code == CUDA_ERROR_INVALID_DEVICE || code == CUDA_ERROR_SYSTEM_DRIVER_MISMATCH ||
        code == CUDA_ERROR_COMPAT_NOT_SUPPORTED_ON_DEVICE ||
        code == CUDA_ERROR_UNSUPPORTED_PTX_VERSION || code == CUDA_ERROR_NO_BINARY_FOR_GPU ||
        code == CUDA_ERROR_JIT_COMPILER_NOT_FOUND || code == CUDA_ERROR_JIT_COMPILATION_DISABLED);
    throw Failure{code == CUDA_ERROR_OUT_OF_MEMORY ? GpuOom :
                      init ? Unsupported : ComputationFailed, int(code), unavailable};
  }

  void init()
  {
    if (module) return;
    library = LoadLibraryExW(L"nvcuda.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!library) throw Failure{Unsupported, 0, true};
#define RESOLVE(fn) \
    p_##fn = reinterpret_cast<decltype(p_##fn)>(GetProcAddress(library, MOTION_STR(fn))); \
    if (!p_##fn) throw Failure{Unsupported, 0, true};
    MOTION_DRIVER_FUNCS(RESOLVE)
#undef RESOLVE
    check(p_cuInit(0), true);
    check(p_cuDeviceGet(&device, 0), true);
    check(p_cuDevicePrimaryCtxRetain(&context, device), true);
    check(p_cuCtxSetCurrent(context), true);
    const CUresult code = p_cuModuleLoadData(&module, motion_ptx);
    check(code, code == CUDA_ERROR_UNSUPPORTED_PTX_VERSION ||
                code == CUDA_ERROR_NO_BINARY_FOR_GPU ||
                code == CUDA_ERROR_JIT_COMPILER_NOT_FOUND ||
                code == CUDA_ERROR_JIT_COMPILATION_DISABLED);
  }

  void release(Buffer &buf)
  {
    if (buf.data) {
      check(p_cuMemFree(buf.data));
      live_bytes -= buf.bytes;
      buf = {};
    }
  }

 public:
  Device() = default;
  Device(const Device &) = delete;
  ~Device()
  {
    if (context) {
      for (auto &buf : pool) if (buf.data) p_cuMemFree(buf.data);
      if (module) p_cuModuleUnload(module);
      p_cuCtxSetCurrent(nullptr);
      p_cuDevicePrimaryCtxRelease(device);
    }
    if (library) FreeLibrary(library);
  }

  void begin()
  {
    init();
    used = 0;
  }

  // Best fit avoids constantly resizing when alternating between different nodes.
  CUdeviceptr allocate(size_t bytes)
  {
    if (!bytes) return 0;
    int best = -1, spare = -1;
    for (int i = 0; i < int(pool.size()); ++i) {
      if (used & (1u << i)) continue;
      if (spare < 0 || pool[i].bytes < pool[spare].bytes) spare = i;
      if (pool[i].bytes >= bytes && (best < 0 || pool[i].bytes < pool[best].bytes)) best = i;
    }
    if (best < 0) {
      if (spare < 0) throw Failure{ComputationFailed, -1};
      best = spare;
      release(pool[best]);
      CUdeviceptr p = 0;
      CUresult result = p_cuMemAlloc(&p, bytes);
      if (result == CUDA_ERROR_OUT_OF_MEMORY) {
        for (size_t i = 0; i < pool.size(); ++i) {
          if (!(used & (1u << i))) release(pool[i]);
        }
        result = p_cuMemAlloc(&p, bytes);
      }
      check(result);
      pool[best] = {p, bytes};
      live_bytes += bytes;
    }
    used |= 1u << best;
    return pool[best].data;
  }

  void recycle(CUdeviceptr p)
  {
    if (!p) return;
    for (int i = 0; i < int(pool.size()); ++i) {
      if (pool[i].data == p) {
        used &= ~(1u << i);
        return;
      }
    }
  }

  void finish()
  {
    check(p_cuCtxSynchronize());
    // Do not reserve an entire UHD working set while the user edits other nodes.
    constexpr size_t idle = size_t(256) << 20;
    while (live_bytes > idle) {
      auto it = std::max_element(pool.begin(), pool.end(),
                                 [](const Buffer &a, const Buffer &b) { return a.bytes < b.bytes; });
      release(*it);
    }
  }

  void zero(CUdeviceptr dst, size_t bytes) { check(p_cuMemsetD32(dst, 0, bytes / 4)); }
  void put(CUdeviceptr dst, const void *src, size_t bytes)
  {
    if (bytes) check(p_cuMemcpyHtoD(dst, src, bytes));
  }
  CUdeviceptr upload(const void *p, size_t bytes)
  {
    const CUdeviceptr d = allocate(bytes);
    put(d, p, bytes);
    return d;
  }
  void get(void *host, CUdeviceptr gpu, size_t bytes)
  {
    if (host && bytes) check(p_cuMemcpyDtoH(host, gpu, bytes));
  }

  template<typename... Args>
  void launch(const char *name, int blocks, int threads, Args... args)
  {
    CUfunction kernel;
    check(p_cuModuleGetFunction(&kernel, module, name));
    void *argv[] = {static_cast<void *>(&args)...};
    check(p_cuLaunchKernel(kernel, blocks, 1, 1, threads, 1, 1, 0, nullptr, argv, nullptr));
  }

  template<typename... Args> void pixels(const char *name, size_t count, Args... args)
  {
    if (count) launch(name, int((count + 255) / 256), 256, args...);
  }
};

#undef MOTION_DRIVER_FUNCS
#undef MOTION_STR
#undef MOTION_STR_
}  // namespace motion::gpu
