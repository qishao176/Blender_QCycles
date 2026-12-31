/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "kernel/types.h"

CCL_NAMESPACE_BEGIN

/* Keep the regular hierarchy gate separate from overrides until the actual
 * triangle material is known. No material slot grants permissions to another. */
ccl_device_inline void caustics_setup(KernelGlobals kg, ccl_private ShaderData *sd)
{
  if (!(sd->type & PRIMITIVE_TRIANGLE)) {
    return;
  }
  if (sd->shader_flag & SD_FORCE_CAUSTICS) {
    sd->object_flag &= ~(SD_OBJECT_FORCE_CAUSTICS | SD_OBJECT_CAUSTICS_CASTER);
    if (kernel_data_fetch(shaders, sd->shader & SHADER_MASK).caustics_flags) {
      sd->object_flag |= SD_OBJECT_CAUSTICS_CASTER;
    }
  }
  else if (sd->object_flag & SD_OBJECT_FORCE_CAUSTICS) {
    const uint normal = (sd->object_flag & SD_OBJECT_CAUSTICS_CASTER) ?
                            kernel_data_fetch(shaders, sd->shader & SHADER_MASK).caustics_flags :
                            0;
    const auto &object = kernel_data_fetch(objects, sd->object);
    sd->object_flag |= SD_OBJECT_CAUSTICS_CASTER;
    if (object.caustics_reflect_limit >= 0.0f || (normal & SHADER_CAUSTICS_REFLECT)) {
      sd->object_flag |= SD_OBJECT_ALLOW_REFLECT;
    }
    if (object.caustics_transmit_limit >= 0.0f || (normal & SHADER_CAUSTICS_TRANSMIT)) {
      sd->object_flag |= SD_OBJECT_ALLOW_TRANSMIT;
    }
  }
}

/* NEE and a sampled bounce must agree on the entire local reflection or
 * transmission. Reject the direction if any contributing layer is too rough. */
ccl_device_inline void caustics_filter_roughness(KernelGlobals kg,
                                                 ccl_private ShaderData *sd,
                                                 const float roughness,
                                                 const int label)
{
  if (sd->object_flag & SD_OBJECT_FORCE_CAUSTICS) {
    const auto &object = kernel_data_fetch(objects, sd->object);
    if ((label & LABEL_REFLECT) && object.caustics_reflect_limit >= 0.0f &&
        roughness > object.caustics_reflect_limit)
    {
      sd->object_flag &= ~SD_OBJECT_ALLOW_REFLECT;
    }
    if ((label & LABEL_TRANSMIT) && object.caustics_transmit_limit >= 0.0f &&
        roughness > object.caustics_transmit_limit)
    {
      sd->object_flag &= ~SD_OBJECT_ALLOW_TRANSMIT;
    }
  }
}

ccl_device_inline bool caustics_hit_is_caster(KernelGlobals kg, const ccl_private Intersection *hit)
{
  if (hit->object == OBJECT_NONE) {
    return false;
  }
  if (kernel_data_fetch(object_flag, hit->object) & (SD_OBJECT_CAUSTICS_CASTER |
                                                    SD_OBJECT_FORCE_CAUSTICS))
  {
    return true;
  }
  if (!(hit->type & PRIMITIVE_TRIANGLE)) {
    return false;
  }
  const int shader = kernel_data_fetch(tri_shader, hit->prim) & SHADER_MASK;
  return (kernel_data_fetch(shaders, shader).flags & SD_FORCE_CAUSTICS) &&
         kernel_data_fetch(shaders, shader).caustics_flags;
}

ccl_device_inline bool material_caustics_allowed(KernelGlobals kg,
                                                const ccl_private ShaderData *sd,
                                                const int label)
{
  if ((sd->object_flag & SD_OBJECT_FORCE_CAUSTICS) || (sd->shader_flag & SD_FORCE_CAUSTICS)) {
    if (((label & LABEL_TRANSMIT) && !kernel_data.integrator.caustics_refractive) ||
        ((label & LABEL_REFLECT) && !kernel_data.integrator.caustics_reflective))
    {
      return false;
    }
  }
  if (sd->object_flag & SD_OBJECT_FORCE_CAUSTICS) {
    return ((label & LABEL_REFLECT) && (sd->object_flag & SD_OBJECT_ALLOW_REFLECT)) ||
           ((label & LABEL_TRANSMIT) && (sd->object_flag & SD_OBJECT_ALLOW_TRANSMIT));
  }
  const uint flags = kernel_data_fetch(shaders, sd->shader & SHADER_MASK).caustics_flags;
  return ((label & LABEL_REFLECT) && (flags & SHADER_CAUSTICS_REFLECT)) ||
         ((label & LABEL_TRANSMIT) && (flags & SHADER_CAUSTICS_TRANSMIT));
}

CCL_NAMESPACE_END
