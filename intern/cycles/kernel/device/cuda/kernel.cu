/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

/* CUDA kernel entry points */

#ifdef __CUDA_ARCH__

#  include "kernel/device/cuda/compat.h"
#  include "kernel/device/cuda/config.h"
#  include "kernel/device/cuda/globals.h"

#  include "kernel/device/gpu/image.h"
#  include "kernel/device/gpu/kernel.h"
#  include "kernel/device/gpu/light_tracing_dispatch.h"

/* CUDA rounds up the grid to whole blocks, including for the last light batch,
 * the full-frame accumulation and cropped viewport updates. */
ccl_gpu_kernel_threads(128) ccl_gpu_kernel_signature(light_tracing_emit, const LTLaunch *launch, const int count)
{
  const uint lane = ccl_gpu_global_id_x();
  if (lane < uint(count)) {
    kernel_light_tracing_dispatch(*launch, lane);
  }
}
ccl_gpu_kernel_postfix

#endif
