/* SPDX-FileCopyrightText: 2026 Blender Authors
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "node_shader_util.hh"

namespace blender {
namespace nodes::node_shader_photon_path_cc {

static void node_declare(NodeDeclarationBuilder &b)
{
  b.add_output<decl::Float>("Is Photon Ray"_ustr)
      .description("QCycles: True during light-side photon tracing");
  b.add_output<decl::Float>("Is Singular Ray"_ustr)
      .description("QCycles: True after a perfect reflection or refraction");
  b.add_output<decl::Float>("Is Diffuse Ray"_ustr)
      .description("QCycles: Last photon scatter was diffuse or rough, including rough refraction");
  b.add_output<decl::Float>("Is Glossy Ray"_ustr)
      .description("QCycles: Last photon scatter was a mirror reflection");
  b.add_output<decl::Float>("Is Transparent Ray"_ustr)
      .description("QCycles: Last photon interaction was a straight transparent crossing");
  b.add_output<decl::Float>("Is Transmission Ray"_ustr)
      .description("QCycles: Last photon interaction was a smooth or rough refraction");
  b.add_output<decl::Float>("Photon Ray Length"_ustr)
      .description("QCycles: Total photon travel distance, excluding portal jumps");
  b.add_output<decl::Float>("Photon Depth"_ustr)
      .description("QCycles: Number of completed scattering events, excluding portals");
  b.add_output<decl::Float>("Diffuse Length"_ustr)
      .description("QCycles: Total distance after diffuse or rough scattering, including rough "
                   "refraction");
  b.add_output<decl::Float>("Diffuse Depth"_ustr)
      .description("QCycles: Consecutive diffuse or rough photon scatters");
  b.add_output<decl::Float>("Glossy Length"_ustr)
      .description("QCycles: Total distance after mirror reflections");
  b.add_output<decl::Float>("Glossy Depth"_ustr)
      .description("QCycles: Consecutive mirror reflections of the photon");
  b.add_output<decl::Float>("Reflection Length"_ustr)
      .description("QCycles: Distance traveled after all types of reflection");
  b.add_output<decl::Float>("Reflection Depth"_ustr)
      .description("QCycles: Number of reflections of any type");
  b.add_output<decl::Float>("Transmission Length"_ustr)
      .description("QCycles: Distance traveled after refractions");
  b.add_output<decl::Float>("Transmission Depth"_ustr)
      .description("QCycles: Number of completed refractions");
  b.add_output<decl::Float>("Volume Length"_ustr)
      .description("QCycles: Distance inside participating media, counting overlaps once");
  b.add_output<decl::Float>("Volume Depth"_ustr)
      .description("QCycles: Number of volume scattering events");
  b.add_output<decl::Float>("Volume Layers"_ustr)
      .description("QCycles: Number of entries into media, including emission inside a medium");
  b.add_output<decl::Float>("Portal Depth"_ustr)
      .description("QCycles: Number of completed ray portal crossings");
  b.add_output<decl::Float>("Is Camera Ray"_ustr)
      .description("QCycles: True on a camera ray, independent of photon visibility");
  b.add_output<decl::Float>("Is Photon Receiver Evaluation"_ustr)
      .description("QCycles: True while evaluating a custom receiver response for Photon Capture / "
                   "Transmission. Connecting this output alone does not record photons");
}

static int node_gpu(
    GPUMaterial *mat, bNode *node, bNodeExecData *, GPUNodeStack *in, GPUNodeStack *out)
{
  return GPU_stack_link(mat, node, "node_photon_path", in, out, GPU_shading_data());
}

NODE_SHADER_MATERIALX_BEGIN
#ifdef WITH_MATERIALX
{
  return val(0.0f);
}
#endif
NODE_SHADER_MATERIALX_END
}  // namespace nodes::node_shader_photon_path_cc

void register_node_type_sh_photon_path()
{
  namespace file_ns = nodes::node_shader_photon_path_cc;
  static bke::bNodeType ntype;
  sh_node_type_base(&ntype, "ShaderNodePhotonPath"_ustr);
  ntype.ui_name = "Photon Path";
  ntype.ui_description =
      "QCycles: Read light-side photon path information, surface receiver evaluation, and camera-ray classification";
  ntype.nclass = NODE_CLASS_INPUT;
  ntype.declare = file_ns::node_declare;
  ntype.gpu_fn = file_ns::node_gpu;
  ntype.materialx_fn = file_ns::node_shader_materialx;
  bke::node_register_type(ntype);
}
}  // namespace blender
