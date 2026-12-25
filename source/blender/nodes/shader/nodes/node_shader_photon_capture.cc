/* SPDX-FileCopyrightText: 2026 Blender Authors
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "node_shader_util.hh"

namespace blender {
namespace nodes::node_shader_photon_capture_cc {

static void node_declare(NodeDeclarationBuilder &b)
{
  b.add_input<decl::Float>("Capture Gain"_ustr)
      .default_value(1.0f)
      .min(0.0f)
      .max(1.0f)
      .description("QCycles: Scale photon energy recorded at this surface independently of transmission");
  b.add_input<decl::Float>("Transmission Gain"_ustr)
      .default_value(0.0f)
      .min(0.0f)
      .max(1.0f)
      .subtype(PROP_UNSIGNED)
      .short_label("Photon Transmittance"_ustr)
      .description("QCycles: Straight-through gain when not refracting. Zero blocks, one passes all energy, "
                   "and values above one amplify it");
  b.add_input<decl::Bool>("Refract Photons"_ustr)
      .default_value(false)
      .description("QCycles: On glass caustic casters, record incoming caustics and follow the material's "
                   "reflection and refraction instead of straight-through transmission");
  b.add_input<decl::Float>("Refraction Boost"_ustr)
      .default_value(0.0f)
      .min(0.0f)
      .max(1.0f)
      .subtype(PROP_UNSIGNED)
      .description("QCycles: Extra transmitted photon energy per refractive interface. Zero preserves the "
                   "material response, one doubles it");
  b.add_output<decl::Shader>("Shader"_ustr);
}

static int node_gpu(
    GPUMaterial *mat, bNode *node, bNodeExecData *, GPUNodeStack *in, GPUNodeStack *out)
{
  return GPU_stack_link(mat, node, "node_photon_capture", in, out);
}

}  // namespace nodes::node_shader_photon_capture_cc

void register_node_type_sh_photon_capture()
{
  namespace file_ns = nodes::node_shader_photon_capture_cc;
  static bke::bNodeType ntype;
  sh_node_type_base(&ntype, "ShaderNodePhotonCapture"_ustr);
  ntype.ui_name = "Photon Capture / Transmission";
  ntype.ui_description =
      "QCycles: Add to a surface shader to control photon capture, straight transmission and refraction "
      "independently, without changing ordinary shading";
  ntype.nclass = NODE_CLASS_SHADER;
  ntype.add_ui_poll = object_shader_nodes_poll;
  ntype.declare = file_ns::node_declare;
  ntype.gpu_fn = file_ns::node_gpu;
  bke::node_register_type(ntype);
}
}  // namespace blender
