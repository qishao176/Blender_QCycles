/* SPDX-License-Identifier: GPL-2.0-or-later */

#include "BKE_anonymous_attribute_id.hh"
#include "BKE_attribute.hh"
#include "BKE_global.hh"
#include "BKE_mesh.hh"
#include "BLI_listbase_iterator.hh"
#include "DEG_depsgraph_query.hh"
#include "DNA_text_types.h"
#include "NOD_qx.hh"
#include "QX_wire.hh"
#include "UI_interface.hh"
#include "UI_interface_layout.hh"
#include "UI_resources.hh"
#include "node_geometry_util.hh"

namespace blender::nodes::node_geo_qx_external_cc {

static void declare(NodeDeclarationBuilder &b)
{
  b.use_custom_socket_order();
  b.allow_any_socket_order();
  b.add_input<decl::Geometry>("Geometry"_ustr);
  b.add_output<decl::Geometry>("Geometry"_ustr).propagate_all_geometry().align_with_previous();
  b.add_input<decl::Bool>("Selection"_ustr)
      .default_value(true)
      .hide_value()
      .evaluated_geometry_field();
  b.add_input<decl::Vector>("Offset"_ustr).subtype(PROP_TRANSLATION);
  b.add_input<decl::String>("Attribute"_ustr).is_attribute_name();
}

static void draw(ui::Layout &layout, bContext *C, PointerRNA *ptr)
{
  const auto &node = *static_cast<const bNode *>(ptr->data);
  bool program = false;
  if (!qx::lookup(qx::binding(node, "qx_package"), qx::binding(node, "qx_effect"), program)) {
    layout.label("Missing extension", ICON_ERROR);
  }
  if (program || node.id) {
    template_id(&layout, C, ptr, "source", "TEXT_OT_new", "TEXT_OT_open", nullptr);
  }
}

static void execute(GeoNodeExecParams params)
{
  const bNode &node = params.node();
  GeometrySet geometry = params.extract_input<GeometrySet>("Geometry"_ustr);
  auto *scope = qx::Evaluation::get(params.user_data()->call_data);
  auto fail = [&](const std::string &message) {
    if (scope) {
      scope->failed = true;
    }
    params.error_message_add(NodeWarningType::Error, message);
    params.set_output("Geometry"_ustr, std::move(geometry));
  };
  if (!scope || scope->failed || !(G.f & G_FLAG_SCRIPT_AUTOEXEC)) {
    return fail("QCycles needs a trusted file and a stateless modifier");
  }
  const Depsgraph *graph = params.user_data()->call_data->modifier_data->depsgraph;
  if (graph && DEG_get_mode(graph) == DAG_EVAL_RENDER) {
    const auto *phase = qx::Evaluation::get(graph);
    if (!phase || !phase->allow_solve) {
      return fail("Render-time resampling requires precomputed geometry");
    }
  }
  qx::Batch batch{};
  batch.effect = qx::binding(node, "qx_effect");
  bool program = false;
  auto module = qx::lookup(qx::binding(node, "qx_package"), batch.effect, program);
  if (!module) {
    return fail("Missing or incompatible QCycles node package");
  }
  const Mesh *mesh = geometry.get_mesh();
  if (!mesh || mesh->verts_num == 0) {
    params.set_output("Geometry"_ustr, std::move(geometry));
    return;
  }
  const int n = mesh->verts_num;
  batch.attribute = params.extract_input<std::string>("Attribute"_ustr);
  if (n < 0 || !qx::fits(module, n, !batch.attribute.empty())) {
    return fail("BUDGET_EXCEEDED");
  }
  if (program) {
    if (!node.id || GS(node.id->name) != ID_TXT || ID_MISSING(node.id)) {
      return fail("A Text source is required");
    }
    const Text &text = *reinterpret_cast<const Text *>(node.id);
    for (const TextLine &line : text.lines) {
      if (line.len < 0 || batch.source.size() + size_t(line.len) + 1 > qx_wire::max_program) {
        return fail("Source too large");
      }
      batch.source.append(line.line, line.len);
      batch.source.push_back('\n');
    }
  }
  const auto attrs = mesh->attributes();
  std::unique_ptr<float[]> column;
  if (!batch.attribute.empty()) {
    const auto &name = batch.attribute;
    const auto meta = attrs.lookup_meta_data(name);
    if (name.size() >= 64 || bke::attribute_name_is_anonymous(name) ||
        name.find('\0') != std::string::npos || attrs.is_builtin(name) ||
        !bke::allow_procedural_attribute_access(name) ||
        (meta &&
         (meta->domain != bke::AttrDomain::Point || meta->data_type != bke::AttrType::Float)))
    {
      return fail("Expected a named Point float attribute");
    }
    column.reset(new (std::nothrow) float[n]());
    if (!column) {
      return fail("HOST_CPU_OOM");
    }
    if (meta) {
      params.used_named_attribute(name, NamedAttributeUsage::Read);
      const auto reader = attrs.lookup<float>(name);
      if (!reader) {
        return fail("Cannot read attribute");
      }
      reader.varray.materialize(MutableSpan<float>(column.get(), n));
    }
    batch.values = column.get();
  }
  const bke::MeshFieldContext context(*mesh, bke::AttrDomain::Point);
  fn::FieldEvaluator fields(context, n);
  fields.set_selection(params.extract_input<Field<bool>>("Selection"_ustr));
  fields.evaluate();
  const IndexMask mask = fields.get_evaluated_selection_as_mask();
  std::unique_ptr<uint8_t[]> selection(new (std::nothrow) uint8_t[n]());
  if (!selection) {
    return fail("HOST_CPU_OOM");
  }
  if (mask.size() == n) {
    memset(selection.get(), 1, n);
  }
  else {
    mask.foreach_index([&](const int i) { selection[i] = 1; });
  }
  batch.count = n;
  batch.selection = selection.get();
  batch.data = reinterpret_cast<const float *>(mesh->vert_positions().data());
  const float3 offset = params.extract_input<float3>("Offset"_ustr);
  memcpy(batch.offset, &offset, sizeof(batch.offset));
  qx::Candidate result;
  const std::string error = qx::run(module, batch, result);
  if (!error.empty()) {
    return fail(error);
  }

  GeometrySet candidate = geometry;
  Mesh &dst = *candidate.get_mesh_for_write();
  if (batch.values) {
    auto writer = dst.attributes_for_write().lookup_or_add_for_write_span<float>(
        batch.attribute, bke::AttrDomain::Point);
    if (!writer) {
      return fail("Cannot write attribute");
    }
    for (int i = 0; i < n; i++) {
      writer.span[i] = selection[i] ? result.data[3 * n + i] : batch.values[i];
    }
    writer.finish();
    params.used_named_attribute(batch.attribute, NamedAttributeUsage::Write);
  }
  MutableSpan<float3> positions = dst.vert_positions_for_write();
  if (mask.size() == n) {
    memcpy(positions.data(), result.data.get(), sizeof(float3) * n);
  }
  else {
    mask.foreach_index(
        [&](const int i) { memcpy(&positions[i], result.data.get() + 3 * i, sizeof(float3)); });
  }
  dst.tag_positions_changed();
  if (!qx::current(module, result.epoch)) {
    return fail("CANCELLED");
  }
  params.set_output("Geometry"_ustr, std::move(candidate));
}

static void node_register()
{
  static bke::bNodeType type;
  geo_node_type_base(&type, "GeometryNodeQXExternal"_ustr);
  type.ui_name = "QCycles Extension";
  type.ui_description = "Run an enabled QCycles Mesh Point extension";
  type.nclass = NODE_CLASS_GEOMETRY;
  type.geometry_node_execute = execute;
  type.declare = declare;
  /* Only a registered descriptor can provide a valid package/effect pair. */
  type.gather_link_search_ops = nullptr;
  type.draw_buttons = draw;
  bke::node_register_type(type);
}
NOD_REGISTER_NODE(node_register)

}  // namespace blender::nodes::node_geo_qx_external_cc
