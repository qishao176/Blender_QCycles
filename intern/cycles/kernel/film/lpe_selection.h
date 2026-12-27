/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "kernel/globals.h"

CCL_NAMESPACE_BEGIN

ccl_device_inline bool lpe_selection_contains(KernelGlobals kg,
                                              const int offset,
                                              const int count,
                                              const int value)
{
  if (count < 0) {
    return true;
  }
  for (int i = 0; i < count; i++) {
    if (kernel_data_fetch(lpe_selections, offset + i) == value) {
      return true;
    }
  }
  return false;
}

CCL_NAMESPACE_END
