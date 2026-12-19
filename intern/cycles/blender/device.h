/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

namespace blender {
struct PointerRNA;
struct Scene;
struct UserDef;
}  // namespace blender

#include "device/device.h"

CCL_NAMESPACE_BEGIN

const char *blender_vcm_fallback_reason(blender::Scene &scene);
bool blender_scene_uses_vcm(blender::Scene &scene);
bool blender_caustics_events_enabled(blender::PointerRNA &cycles);

/* Get number of threads to use for rendering. */
int blender_device_threads(blender::Scene &b_scene);

/* Convert Blender settings to device specification. In addition, preferences_device contains the
 * device chosen in Cycles global preferences, which is useful for the denoiser device selection.
 */
DeviceInfo blender_device_info(blender::UserDef &b_preferences,
                               blender::Scene &b_scene,
                               bool background,
                               bool preview,
                               DeviceInfo &preferences_device);

CCL_NAMESPACE_END
