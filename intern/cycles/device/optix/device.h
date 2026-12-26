/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "util/string.h"
#include "util/unique_ptr.h"
#include "util/vector.h"

CCL_NAMESPACE_BEGIN

class Device;
class DeviceInfo;
class Profiler;
class Stats;

bool device_optix_init(bool *r_meets_driver_requirement = nullptr);

/* The unfiltered operator also warms denoisers. Geometry profiles use the one-based
 * indices in the warm-up log, with zero selecting every profile. */
struct OptiXPrewarmOptions {
  int geometry_profile = 0;
  string method = "ALL";
  string shading = "ALL";
};

/* Empty ID selects all OptiX devices. Returns the first error, or an empty string on success. */
string device_optix_prewarm_cache(const string &device_id,
                                  const int cpu_threads,
                                  const OptiXPrewarmOptions &options);

unique_ptr<Device> device_optix_create(const DeviceInfo &info,
                                       Stats &stats,
                                       Profiler &profiler,
                                       bool headless);

/** Generate proper OptiX DeviceInfo based on an existing CUDA DeviceInfo for the same device.
 * Does not require usage of the OptiX API, only CUDA API. */
void device_optix_info(const vector<DeviceInfo> &cuda_devices, vector<DeviceInfo> &devices);

CCL_NAMESPACE_END
