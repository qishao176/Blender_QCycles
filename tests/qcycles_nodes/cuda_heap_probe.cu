/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Optional, test-only executable. Exercise CUDA device malloc, never exhaust the GPU. */
#include <cuda_runtime.h>
#include <cstdlib>

namespace {
constexpr size_t mib = 1024u * 1024u;

__device__ bool small_allocation()
{
  unsigned char *ptr = static_cast<unsigned char *>(malloc(4096));
  if (!ptr) {
    return false;
  }
  volatile unsigned char *data = ptr;
  data[0] = 13;
  data[4095] = 42;
  const bool ok = data[0] == 13 && data[4095] == 42;
  free(ptr);
  return ok;
}

__global__ void probe(int *status, size_t bytes)
{
  if (!small_allocation()) {
    *status = 10;
    return;
  }
  void *too_big = malloc(bytes);
  if (too_big) {
    free(too_big);
    *status = 20;
    return;
  }
  *status = small_allocation() ? 0 : 30;
}
}  // namespace

extern "C" int qx_cuda_heap_probe()
{
  size_t available = 0, total = 0;
  if (cudaSetDevice(0) != cudaSuccess ||
      cudaMemGetInfo(&available, &total) != cudaSuccess || available < 2048 * mib)
  {
    return 1;
  }
  size_t limit = 0;
  if (cudaDeviceSetLimit(cudaLimitMallocHeapSize, 8 * mib) != cudaSuccess ||
      cudaDeviceGetLimit(&limit, cudaLimitMallocHeapSize) != cudaSuccess || limit != 8 * mib)
  {
    return 2;
  }
  int *status = nullptr;
  if (cudaMalloc(&status, sizeof(int)) != cudaSuccess) {
    return 3;
  }
  int stage = -1;
  if (cudaMemset(status, 0xff, sizeof(int)) == cudaSuccess) {
    probe<<<1, 1>>>(status, 16 * mib);
    if (cudaGetLastError() != cudaSuccess || cudaDeviceSynchronize() != cudaSuccess ||
        cudaMemcpy(&stage, status, sizeof(int), cudaMemcpyDeviceToHost) != cudaSuccess)
    {
      stage = 4;
    }
  }
  if (cudaFree(status) != cudaSuccess) {
    return 5;
  }
  /* This Worker is retired by the host immediately on failure. No device reset. */
  return stage;
}
