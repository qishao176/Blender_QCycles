/* SPDX-FileCopyrightText: 2026 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "kernel/device/optix/compat.h"
#include "kernel/device/optix/globals.h"

#include "kernel/device/gpu/image.h"

#include "kernel/geom/primitive.h"
#include "kernel/integrator/photon_caustics.h"

extern "C" __global__ void __raygen__kernel_optix_integrator_photon_caustics_emit()
{
  /* This prepass borrows the main-path SoA slots before camera paths are initialized.
   * The queue advances the first emission ID on the same stream between launches. */
  const uint photon_index = optixGetLaunchIndex().x;
  if (photon_index < kernel_integrator_state.photon_batch_size) {
    integrator_photon_caustics_emit(nullptr,
                                   photon_index,
                                   kernel_integrator_state.photon_batch_offset + photon_index,
                                   kernel_integrator_state.photon_caustics_iteration);
  }
}
