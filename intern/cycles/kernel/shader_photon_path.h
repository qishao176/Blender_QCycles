/* SPDX-FileCopyrightText: 2026 Blender Authors
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "kernel/types.h"

CCL_NAMESPACE_BEGIN

/* Light-side state lives only in the emitter invocation, never in the camera
 * wavefront queues or the photon map. Lengths exclude portal teleportation. */
enum NodePhotonPath {
  NODE_PP_IS_PHOTON,
  NODE_PP_IS_SINGULAR,
  NODE_PP_LENGTH,
  NODE_PP_DEPTH,
  NODE_PP_DIFFUSE_LENGTH,
  NODE_PP_DIFFUSE_DEPTH,
  NODE_PP_GLOSSY_LENGTH,
  NODE_PP_GLOSSY_DEPTH,
  NODE_PP_REFLECTION_LENGTH,
  NODE_PP_REFLECTION_DEPTH,
  NODE_PP_TRANSMISSION_LENGTH,
  NODE_PP_TRANSMISSION_DEPTH,
  NODE_PP_VOLUME_LENGTH,
  NODE_PP_VOLUME_DEPTH,
  NODE_PP_VOLUME_LAYERS,
  NODE_PP_PORTAL_DEPTH,
  NODE_PP_IS_RECEIVER_EVALUATION,
  NODE_PP_IS_DIFFUSE,
  NODE_PP_IS_GLOSSY,
  NODE_PP_IS_TRANSPARENT,
  NODE_PP_IS_TRANSMISSION,
  NODE_PP_NUM_OUTPUTS,
};

/* Only the main photon surface evaluation supplies a destination. Camera, emission,
 * differential, LT and other shader invocations cannot change the transport. */
struct PhotonCapture {
  float capture;
  float transmission;
  float refraction_boost;
  bool refract;
};

struct PhotonShaderPath {
  float length, diffuse_length, glossy_length, reflection_length, transmission_length,
      volume_length;
  int depth, diffuse_depth, glossy_depth, reflection_depth, transmission_depth, volume_depth;
  int volume_layers, portal_depth;
  int last_label;
  bool in_volume, emission;
  float3 origin;
  ccl_private PhotonCapture *capture;
};

/* The incoming segment belongs to the previous scatter. Straight crossings and portals
 * advance distance without starting a new run. Direction and roughness are independent:
 * the same segment can follow both a refraction and a rough event. */
ccl_device_inline void photon_shader_path_advance(ccl_private PhotonShaderPath *p, const float d)
{
  p->length += d;
  if (p->last_label & LABEL_REFLECT) {
    p->reflection_length += d;
  }
  else if (p->last_label & LABEL_TRANSMIT) {
    p->transmission_length += d;
  }
  if (p->diffuse_depth) {
    p->diffuse_length += d;
  }
  else if (p->glossy_depth) {
    p->glossy_length += d;
  }
  if (p->in_volume) {
    p->volume_length += d;
  }
}

/* Classify the sampled lobe only for Photon Path. A tiny nonzero microfacet alpha may
 * be sampled as a delta by Cycles. Keep its rough classification here without changing
 * the BSDF, LPE events, or the integrator's cumulative bounce limits. */
ccl_device_inline void photon_shader_path_scatter(ccl_private PhotonShaderPath *p,
                                                  const float distance_traveled,
                                                  const int label,
                                                  const float2 roughness)
{
  photon_shader_path_advance(p, distance_traveled);
  const bool diffuse = (label & (LABEL_DIFFUSE | LABEL_GLOSSY)) || roughness.x > 0.0f ||
                       roughness.y > 0.0f;
  const bool mirror = (label & LABEL_REFLECT) && !diffuse;
  p->last_label = label;
  p->depth++;
  p->reflection_depth += bool(label & LABEL_REFLECT);
  p->transmission_depth += bool(label & LABEL_TRANSMIT);
  p->diffuse_depth = diffuse ? p->diffuse_depth + 1 : 0;
  p->glossy_depth = mirror ? p->glossy_depth + 1 : 0;
}

ccl_device_inline void photon_shader_path_bounce(PhotonShaderPath &path,
                                                 const float3 P,
                                                 const int label,
                                                 const float2 roughness = zero_float2())
{
  photon_shader_path_scatter(&path, distance(path.origin, P), label, roughness);
  path.origin = P;
}

ccl_device_inline float photon_shader_path_value(const ccl_private ShaderData *sd,
                                                 const int output)
{
  if (output == NODE_PP_IS_RECEIVER_EVALUATION)
    return (sd->runtime_flag & SR_PHOTON_RECEIVER_EVAL) != 0;
  const ccl_private PhotonShaderPath *p = sd->photon_path;
  if (!p)
    return 0.0f;
  const float d = p->emission ? 0.0f : distance(sd->P, p->origin);
  switch (output) {
    case NODE_PP_IS_PHOTON:
      return 1.0f;
    case NODE_PP_IS_SINGULAR:
      return (p->last_label & LABEL_SINGULAR) && !p->diffuse_depth;
    case NODE_PP_IS_DIFFUSE:
      return p->diffuse_depth > 0;
    case NODE_PP_IS_GLOSSY:
      return p->glossy_depth > 0;
    case NODE_PP_IS_TRANSPARENT:
      return (p->last_label & LABEL_TRANSPARENT) != 0;
    case NODE_PP_IS_TRANSMISSION:
      return (p->last_label & (LABEL_TRANSPARENT | LABEL_TRANSMIT)) == LABEL_TRANSMIT;
    case NODE_PP_LENGTH:
      return p->length + d;
    case NODE_PP_DEPTH:
      return float(p->depth);
    case NODE_PP_DIFFUSE_LENGTH:
      return p->diffuse_length + (p->diffuse_depth ? d : 0.0f);
    case NODE_PP_DIFFUSE_DEPTH:
      return float(p->diffuse_depth);
    case NODE_PP_GLOSSY_LENGTH:
      return p->glossy_length + (p->glossy_depth ? d : 0.0f);
    case NODE_PP_GLOSSY_DEPTH:
      return float(p->glossy_depth);
    case NODE_PP_REFLECTION_LENGTH:
      return p->reflection_length + ((p->last_label & LABEL_REFLECT) ? d : 0.0f);
    case NODE_PP_REFLECTION_DEPTH:
      return float(p->reflection_depth);
    case NODE_PP_TRANSMISSION_LENGTH:
      return p->transmission_length + ((p->last_label & LABEL_TRANSMIT) ? d : 0.0f);
    case NODE_PP_TRANSMISSION_DEPTH:
      return float(p->transmission_depth);
    case NODE_PP_VOLUME_LENGTH:
      return p->volume_length + (p->in_volume ? d : 0.0f);
    case NODE_PP_VOLUME_DEPTH:
      return float(p->volume_depth);
    case NODE_PP_VOLUME_LAYERS:
      return float(p->volume_layers);
    case NODE_PP_PORTAL_DEPTH:
      return float(p->portal_depth);
  }
  return 0.0f;
}

CCL_NAMESPACE_END
