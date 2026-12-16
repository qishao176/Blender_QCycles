/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

// clang-format off
#include "kernel/device/optix/compat.h"
#include "kernel/device/optix/globals.h"
#include "kernel/device/gpu/image.h"
#include "kernel/device/gpu/light_tracing_dispatch.h"
// clang-format on

extern "C" __global__ void __raygen__kernel_optix_light_tracing_emit()
{
  const auto *launch = reinterpret_cast<const LTLaunch *>(kernel_params.path_index_array);
  kernel_light_tracing_dispatch(*launch, optixGetLaunchIndex().x);
}
