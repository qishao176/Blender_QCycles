/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#ifdef WITH_CUDA

#  include "device/cuda/kernel.h"
#  include "device/cuda/device_impl.h"

CCL_NAMESPACE_BEGIN

void CUDADeviceKernels::load(CUDADevice *device)
{
  CUmodule cuModule = device->cuModule;

  for (int i = 0; i < (int)DEVICE_KERNEL_NUM; i++) {
    CUDADeviceKernel &kernel = kernels_[i];

    /* Photon emission and LT have CUDA entry points in addition to OptiX raygen.
     * Keep the generic GPU predicate unchanged for backends without this implementation. */
    if (!device_kernel_has_gpu_function((DeviceKernel)i) &&
        !(i == DEVICE_KERNEL_LIGHT_TRACING_EMIT && device->info.type == DEVICE_CUDA &&
          device->info.use_light_tracing) &&
        i != DEVICE_KERNEL_INTEGRATOR_PHOTON_CAUSTICS_EMIT &&
        i != DEVICE_KERNEL_INTEGRATOR_PHOTON_CAUSTICS_RECONSTRUCT &&
        i != DEVICE_KERNEL_INTEGRATOR_GAUSSIAN_SURFACE_BUILD &&
        i != DEVICE_KERNEL_INTEGRATOR_PHOTON_CAUSTICS_CELLS &&
        i != DEVICE_KERNEL_INTEGRATOR_PHOTON_AREA_GUIDE_COMMIT)
    {
      continue;
    }

    const std::string function_name = std::string("kernel_gpu_") +
                                      device_kernel_as_string((DeviceKernel)i);
    cuda_device_assert(device,
                       cuModuleGetFunction(&kernel.function, cuModule, function_name.c_str()));

    if (kernel.function) {
      cuda_device_assert(device, cuFuncSetCacheConfig(kernel.function, CU_FUNC_CACHE_PREFER_L1));

      cuda_device_assert(
          device,
          cuOccupancyMaxPotentialBlockSize(
              &kernel.min_blocks, &kernel.num_threads_per_block, kernel.function, nullptr, 0, 0));
    }
    else {
      LOG_ERROR << "Unable to load kernel " << function_name;
    }
  }

  loaded = true;
}

const CUDADeviceKernel &CUDADeviceKernels::get(DeviceKernel kernel) const
{
  return kernels_[(int)kernel];
}

bool CUDADeviceKernels::available(DeviceKernel kernel) const
{
  return kernels_[(int)kernel].function != nullptr;
}

CCL_NAMESPACE_END

#endif /* WITH_CUDA */
