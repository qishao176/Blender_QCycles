/* SPDX-FileCopyrightText: 2021-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "scene/pass.h"
#include "session/output_driver.h"

CCL_NAMESPACE_BEGIN

/* PathTraceTile
 *
 * Implementation of OutputDriver::Tile interface for path tracer. */

class PathTrace;

class PathTraceTile : public OutputDriver::Tile {
 public:
  PathTraceTile(PathTrace &path_trace, bool display = false);
  uint64_t get_content_revision() const override;

  bool get_pass_pixels(const string_view pass_name,
                       const int num_channels,
                       float *pixels) const override;
  bool get_pass_pixels(const PassType pass_type, const int num_channels, float *pixels,
                       bool include_catcher_background = true) const;
  bool set_pass_pixels(const string_view pass_name,
                       const int num_channels,
                       const float *pixels) const override;

 private:
  PathTrace &path_trace_;
  mutable bool copied_from_device_;
  bool display_;
};

CCL_NAMESPACE_END
