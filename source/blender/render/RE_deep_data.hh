/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup render
 */

#pragma once

#include <vector>
#include <map>
#include <string>

#include "IMB_deep_sample.hh"

namespace blender {

struct Render;

/** The engine finished writing the current frame's direct Deep output. */
void RE_mark_deep_output_written(Render *render);

/**
 * Owned deep EXR sample storage for RenderResult and compositor access.
 */
struct RenderDeepData {
  std::vector<std::vector<DeepSample>> pixels;
  std::map<std::string, std::vector<std::vector<DeepSample>>> passes;
  double ppm[2] = {0, 0};
  bool has_display_window = false;
  int display_size[2] = {0, 0};
  int display_offset[2] = {0, 0};
  int data_offset[2] = {0, 0};
};

}  // namespace blender
