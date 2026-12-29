/* SPDX-License-Identifier: GPL-2.0-or-later */

#include <algorithm>
#include <string_view>

#include "BKE_anonymous_attribute_id.hh"
#include "BKE_attribute.hh"
#include "BKE_compute_contexts.hh"
#include "BKE_curves.hh"
#include "BKE_deform.hh"
#include "BKE_global.hh"
#include "BKE_instances.hh"
#include "BKE_mesh.hh"
#include "BKE_pointcloud.hh"
#include "DNA_pointcloud_types.h"
#include "BKE_node_runtime.hh"
#include "BLI_listbase_iterator.hh"
#include "BLI_map.hh"
#include "BLT_translation.hh"
#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_text_types.h"
#include "GEO_mesh_split_edges.hh"
#include "NOD_geometry_nodes_bundle.hh"
#include "NOD_geometry_nodes_closure.hh"
#include "NOD_qx.hh"
#include "NOD_menu_value.hh"
#include "QX_wire.hh"
#include "RNA_access.hh"
#include "UI_interface.hh"
#include "UI_interface_layout.hh"
#include "UI_resources.hh"
#include "node_geometry_util.hh"
#include "qx_grid.hh"

namespace blender::nodes::node_geo_qx_external_cc {

/* Host declarations and the saved layout agree even when the package is disabled. */
static void declare(NodeDeclarationBuilder &b)
{
  const bNode *node = b.node_or_null();
  if (qx::declare_schema(b, node, false)) {
    return;
  }
  const int domain = node ? node->custom1 : 0;
  const bool detail = domain == qx_wire::MeshDetail;
  b.use_custom_socket_order();
  b.allow_any_socket_order();
  b.add_default_layout();
  b.add_input<decl::Geometry>("Geometry"_ustr);
  b.add_output<decl::Geometry>("Geometry"_ustr).propagate_all_geometry().align_with_previous();
  b.add_input<decl::Bool>("Selection"_ustr)
      .default_value(true)
      .hide_value()
      .evaluated_geometry_field()
      .available(!detail);
  b.add_input<decl::Vector>("Offset"_ustr).subtype(PROP_TRANSLATION);
  b.add_input<decl::String>("Bindings"_ustr)
      .description("Comma-separated columns, e.g. f@weight, v@flow, rf@weight")
      .available(!detail);
  b.add_input<decl::Geometry>("Reference"_ustr)
      .no_muted_links()
      .description("Read-only mesh with the same element count on this domain")
      .available(!detail);
  if (detail) {
    b.add_output<decl::Float>("Value"_ustr).no_muted_links();
    b.add_output<decl::Vector>("Vector"_ustr).no_muted_links();
    }
}

static void draw(ui::Layout &layout, bContext *C, PointerRNA *ptr)
{
  const auto &node = *static_cast<const bNode *>(ptr->data);
  bool program = false;
  const qx::Effect *descriptor = nullptr;
  const auto module = qx::lookup(qx::binding(node, "qx_package"),
                                 qx::binding(node, "qx_effect"),
                                 program,
                                 false,
                                 &descriptor);
  if (!module || !qx::matches(node, *descriptor) || descriptor->mesh_domain != node.custom1) {
    layout.label(IFACE_("Missing extension"), ICON_ERROR);
  }
  if (program || node.id) {
    template_id(&layout, C, ptr, "source", "TEXT_OT_new", "TEXT_OT_open", nullptr);
    if (program && node.id && GS(node.id->name) == ID_TXT && !ID_MISSING(node.id)) {
      PointerRNA text_ptr = RNA_id_pointer_create(node.id);
      PropertyRNA *source = RNA_struct_find_property(&text_ptr, "qx_source");
      if (source && RNA_property_editable(&text_ptr, source)) {
        layout.textbox(C, &text_ptr, "qx_source", "", IFACE_("Enter code"), 4);
      }
      else {
        layout.label(IFACE_("Use the Text Editor"), ICON_INFO);
      }
    }
  }
}

static bool allowed_attribute(const Mesh &mesh, const StringRef name)
{
  /* Vertex groups use the same Point/Float accessors, but have separate edit semantics.
   * Custom normals are interpreted by name even where they are not listed as built-ins. */
  return name.size() < 64 && name != "custom_normal" && !bke::attribute_name_is_anonymous(name) &&
         !mesh.attributes().is_builtin(name) && bke::allow_procedural_attribute_access(name) &&
         BKE_defgroup_name_index(&mesh.vertex_group_names, name) == -1;
}

/* Parse the explicit socket contract only. Never inspect or execute the Text language here. */
static bool parse_bindings(std::string_view text, qx_wire::MeshSchema &schema, bool program)
{
  while (!text.empty()) {
    const size_t comma = text.find(',');
    auto token = text.substr(0, comma);
    while (!token.empty() && token.front() == ' ') {
      token.remove_prefix(1);
    }
    while (!token.empty() && token.back() == ' ') {
      token.remove_suffix(1);
    }
    if (schema.columns == qx_wire::max_columns) {
      return false;
    }
    auto &col = schema.bindings[schema.columns];
    if (token.starts_with("r")) {
      col.reference = 1;
      token.remove_prefix(1);
    }
    col.width = token.starts_with("f@") ? 1 : token.starts_with("v@") ? 3 : 0;
    if (!col.width) {
      return false;
    }
    const auto name = token.substr(2);
    constexpr auto chars = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789";
    if (name.empty() || name.size() >= sizeof(col.name) || name.starts_with("ref_") ||
        name.find('\0') != std::string_view::npos ||
        (program && ((name.front() >= '0' && name.front() <= '9') ||
                     name.find_first_not_of(chars) != std::string_view::npos)))
    {
      return false;
    }
    if (name == "P" && (!col.reference || schema.domain != qx_wire::MeshPoint || col.width != 3)) {
      return false;
    }
    for (const auto reserved :
         {"ptnum", "primnum", "vtxnum", "offset", "numpt", "numprim", "numvtx", "value", "vector"})
    {
      if (name == reserved) {
        return false;
      }
    }
    for (uint32_t i = 0; i < schema.columns; i++) {
      const auto &other = schema.bindings[i];
      if (other.reference == col.reference && name == other.name) {
        return false;
      }
    }
    memcpy(col.name, name.data(), name.size());
    schema.columns++;
    if (comma == std::string_view::npos) {
      break;
    }
    text.remove_prefix(comma + 1);
    if (text.empty()) {
      return false;
    }
  }
  return qx_wire::mesh_shape(schema).output != 0;
}

template<typename T>
static bool read_column(const Mesh &mesh, const StringRef name, const int count, float *dst)
{
  const auto reader = mesh.attributes().lookup<T>(name);
  if (!reader || reader.varray.size() != count) {
    return false;
  }
  if (reader.varray.is_span()) {
    memcpy(dst, reader.varray.get_internal_span().data(), sizeof(T) * count);
  }
  else {
    for (int i = 0; i < count; i++) {
      const T value = reader.varray[i];
      memcpy(dst + size_t(i) * (sizeof(T) / sizeof(float)), &value, sizeof(T));
    }
  }
  return true;
}

template<typename T>
static void copy_selected(const float *src, MutableSpan<T> dst, const IndexMask &mask)
{
  if (mask.size() == dst.size()) {
    memcpy(dst.data(), src, sizeof(T) * dst.size());
  }
  else {
    mask.foreach_index([&](const int i) {
      memcpy(&dst[i], src + size_t(i) * (sizeof(T) / sizeof(float)), sizeof(T));
    });
  }
}

template<typename T>
static bool write_column(Mesh &mesh,
                         const StringRef name,
                         const bke::AttrDomain domain,
                         const int count,
                         const float *src,
                         const IndexMask &mask)
{
  auto writer = mesh.attributes_for_write().lookup_or_add_for_write_span<T>(name, domain);
  if (!writer) {
    return false;
  }
  const bool valid = writer.domain == domain && writer.span.size() == count;
  if (valid) {
    copy_selected<T>(src, writer.span, mask);
  }
  writer.finish();
  return valid;
}

/* The bundle may survive in a viewer/log. Its weak reference cannot prolong
 * Worker storage beyond the modifier evaluation or be serialized as a handle. */
struct PrivateItem final : BundleItemInternalValueMixin {
  qx_wire::Ticket ticket{};
  std::weak_ptr<qx::ResourceLease> lease;
  std::weak_ptr<qx::Package> package;
  std::string type;
  uint64_t epoch = 0;
  StringRefNull type_name() const override
  {
    return type;
  }
  void delete_self() override
  {
    delete this;
  }
};
static const BundleKey private_key = *BundleKey::from_str("Resource");

/* Geometry is a native GeometrySet in the tree. Only the position view crosses
 * this adapter. Outputs inherit their declared source, including other components. */
static bool extract_parameter(GeoNodeExecParams &params, const qx::Port &p, void *data)
{
  const UString id(p.id);
  if (p.type == qx_wire::Utf8) {
    return qx::Port::copy_text(data, params.extract_input<std::string>(id));
  }
  const int value = p.type == qx_wire::Int32   ? params.extract_input<int>(id) :
                    p.type == qx_wire::Boolean ? int(params.extract_input<bool>(id)) :
                                                 params.extract_input<MenuValue>(id).value;
  memcpy(data, &value, 4);
  return p.type != qx_wire::MenuIndex || p.valid_menu(value);
}

static bke::AttrDomain attribute_domain(const uint32_t domain)
{
  using namespace qx_wire;
  switch (domain) {
    case PointData:
      return bke::AttrDomain::Point;
    case EdgeData:
      return bke::AttrDomain::Edge;
    case FaceData:
      return bke::AttrDomain::Face;
    case CornerData:
      return bke::AttrDomain::Corner;
    case CurveData:
      return bke::AttrDomain::Curve;
    case InstanceData:
      return bke::AttrDomain::Instance;
  }
  BLI_assert_unreachable();
  return bke::AttrDomain::Point;
}

/* Public control attributes use the regular column layout. Narrow Blender enums
 * only after checking the complete signed wire value, never by truncation. */
struct CurveControl {
  const char *name;
  uint32_t domain, type;
  int byte_max = 0;
};

static const CurveControl *curve_control(const qx::AttributeColumn &col)
{
  using namespace qx_wire;
  static constexpr CurveControl controls[] = {
      {"radius", PointData, Scalar},
      {"tilt", PointData, Scalar},
      {"handle_left", PointData, Vec3},
      {"handle_right", PointData, Vec3},
      {"handle_type_left", PointData, Int32, BEZIER_HANDLE_ALIGN},
      {"handle_type_right", PointData, Int32, BEZIER_HANDLE_ALIGN},
      {"nurbs_weight", PointData, Scalar},
      {"custom_normal", PointData, Vec3},
      {"cyclic", CurveData, Boolean},
      {"resolution", CurveData, Int32},
      {"normal_mode", CurveData, Int32, NORMAL_MODE_FREE},
      {"nurbs_order", CurveData, Int32, INT8_MAX},
      {"knots_mode", CurveData, Int32, NURBS_KNOT_MODE_CUSTOM},
  };
  for (const CurveControl &control : controls) {
    if (col.name == control.name && col.domain == control.domain && col.type == control.type) {
      return &control;
    }
  }
  return nullptr;
}

/* Knot vectors are not point attributes. Blender stores n + order values per
 * custom spline, including cyclic splines, and computes the cyclic tail itself.
 * Validate all slices and derived cache sizes before invoking native evaluation. */
template<typename Cancelled>
static std::string finish_curves(bke::CurvesGeometry &curves,
                                 const Span<float> knots,
                                 const uint64_t budget,
                                 const Cancelled &cancelled)
{
  namespace nurbs = bke::curves::nurbs;
  const auto attrs = curves.attributes();
  if ((curves.has_curve_with_type(CURVE_TYPE_BEZIER) &&
       !(attrs.contains("handle_left") && attrs.contains("handle_right") &&
         attrs.contains("handle_type_left") && attrs.contains("handle_type_right"))) ||
      (curves.has_curve_with_type(CURVE_TYPE_NURBS) &&
       !(attrs.contains("nurbs_order") && attrs.contains("knots_mode") &&
         attrs.contains("nurbs_weight"))))
  {
    return "UNSUPPORTED_CURVE_TYPE";
  }
  const auto by_curve = curves.points_by_curve();
  const auto types = curves.curve_types();
  const auto orders = curves.nurbs_orders();
  const auto modes = curves.nurbs_knots_modes();
  const auto cyclic = curves.cyclic();
  const auto resolution = curves.resolution();
  int64_t start = 0;
  uint64_t evaluated = 0, cache_bytes = 0;
  for (const int i : curves.curves_range()) {
    if (i % 16384 == 0 && cancelled()) {
      return "CANCELLED";
    }
    const int n = by_curve[i].size();
    const int res = resolution[i];
    if (res < 1) {
      return "BAD_CURVE_RESOLUTION";
    }
    /* At most one span per point, plus the open endpoint. Vector handles
     * and repeated knots may reduce this conservative upper bound. */
    const uint64_t samples = types[i] == CURVE_TYPE_POLY ? uint64_t(n) : uint64_t(n) * res + 1;
    if (samples >= qx_wire::max_points - evaluated) {
      return "CURVE_EVALUATION_BUDGET";
    }
    evaluated += samples;
    cache_bytes += samples * sizeof(float3);
    if (types[i] == CURVE_TYPE_NURBS) {
      const int8_t order = orders[i];
      const KnotsMode mode = KnotsMode(modes[i]);
      if (!nurbs::check_valid_eval_params(n, order, cyclic[i], mode, res)) {
        return "BAD_NURBS_PARAMETERS";
      }
      /* Automatic knots use unit float increments. Beyond 2^24 distinct
       * knots these may collapse and disagree with the native span count. */
      if (mode != NURBS_KNOT_MODE_CUSTOM && int64_t(n) + 2 * order > (1 << 24)) {
        return "CURVE_EVALUATION_BUDGET";
      }
      /* BasisCache indexes the weight array with signed int products. */
      if (samples * order >= qx_wire::max_points) {
        return "CURVE_EVALUATION_BUDGET";
      }
      cache_bytes += samples * (sizeof(int) + order * sizeof(float));
      if (mode == NURBS_KNOT_MODE_CUSTOM) {
        const int64_t size = int64_t(n) + order;
        if (size > knots.size() - start) {
          return "BAD_NURBS_KNOT_COUNT";
        }
        const Span<float> k = knots.slice(start, size);
        start += size;
        for (const int j : k.index_range()) {
          if (j % 16384 == 0 && cancelled()) {
            return "CANCELLED";
          }
          if (!std::isfinite(k[j]) || (j && k[j] < k[j - 1])) {
            return "BAD_NURBS_KNOTS";
          }
        }
        const float end = cyclic[i] ? k.last() : k[n];
        const float period = end - k[order - 1];
        const float last = cyclic[i] ? k[2 * order - 2] + period : k.last();
        if (!(period > 0) || !std::isfinite(last - k.first())) {
          return "BAD_NURBS_KNOTS";
        }
      }
    }
    if (cache_bytes > budget) {
      return "CURVE_EVALUATION_BUDGET";
    }
  }
  if (start != knots.size()) {
    return "BAD_NURBS_KNOT_COUNT";
  }
  curves.tag_topology_changed();
  if (!knots.is_empty()) {
    curves.nurbs_custom_knots_update_size();
    MutableSpan<float> dst = curves.nurbs_custom_knots_for_write();
    if (dst.size() != knots.size()) {
      return "BAD_NURBS_KNOT_COUNT";
    }
    dst.copy_from(knots);
  }
  return {};
}

/* Only reference table indices cross the process boundary. Copy the references
 * actually used, keeping object and collection identity and native ownership. */
template<typename Cancelled>
static std::string build_instances(const uint32_t count,
                                   const float *data,
                                   const GeometrySet &source,
                                   const bool indexed,
                                   const Cancelled &cancelled,
                                   GeometrySet &candidate)
{
  const bke::Instances *original = indexed ? source.get_instances() : nullptr;
  const int references = indexed ? (original ? original->references_num() : 0) :
                                   int(!source.is_empty());
  const int *handles = reinterpret_cast<const int *>(data + size_t(count) * 16);
  for (uint32_t i = 0; i < count; i++) {
    if (i % 16384 == 0 && cancelled()) {
      return "CANCELLED";
    }
    if (uint32_t(handles[i]) >= uint32_t(references)) {
      return "BAD_INSTANCE_REFERENCE";
    }
    const float *m = data + size_t(i) * 16;
    if (m[3] != 0 || m[7] != 0 || m[11] != 0 || m[15] != 1) {
      return "NON_AFFINE_INSTANCE_TRANSFORM";
    }
  }
  auto instances = std::make_unique<bke::Instances>(int(count));
  if (count) {
    static_assert(sizeof(float4x4) == 64);
    memcpy(instances->transforms_for_write().data(), data, size_t(count) * sizeof(float4x4));
    MutableSpan<int> dst = instances->reference_handles_for_write();
    Map<int, int> remap;
    for (uint32_t i = 0; i < count; i++) {
      if (i % 16384 == 0 && cancelled()) {
        return "CANCELLED";
      }
      dst[i] = remap.lookup_or_add_cb(handles[i], [&]() {
        bke::InstanceReference ref = indexed ? original->references()[handles[i]] :
                                               bke::InstanceReference(source);
        ref.ensure_owns_direct_data();
        return instances->add_new_reference(std::move(ref));
      });
    }
  }
  candidate = GeometrySet::from_instances(std::move(instances));
  return {};
}

static std::string execute_component(GeoNodeExecParams &params,
                                     const qx::Effect &effect,
                                     const qx::Module &package,
                                     qx::Batch &batch,
                                     const qx_wire::SimulationSample &sample)
{
  using namespace qx_wire;
  qx::Plan plan(effect);
  const auto &ports = effect.ports;
  std::vector<GeometrySet> inputs(ports.size());
  std::vector<std::unique_ptr<GridSnapshot>> grids(ports.size());
  std::vector<float3> constants(ports.size());
  std::vector<std::unique_ptr<char[]>> strings(ports.size());
  const int zero = 0;
  struct Read {
    size_t plane;
    size_t socket;
    const qx::AttributeColumn *column;
  };
  std::vector<Read> reads;
  std::vector<std::optional<bke::AttributeAccessor>> attributes(ports.size());
  plan.planes.clear();
  plan.input_bytes = 0;
  uint64_t scratch = 0;
  auto append = [&](const std::string &id,
                    uint32_t type,
                    uint32_t shape,
                    uint32_t stride,
                    uint64_t count,
                    const void *data) {
    SocketPlane d{{}, type, shape, 1, stride, 0, 0};
    memcpy(d.id, id.c_str(), id.size() + 1);
    plan.planes.push_back(d);
    if (!plan.add(shape, count, true)) {
      return false;
    }
    plan.inputs.back() = static_cast<const float *>(data);
    return true;
  };
  for (size_t i = 0; i + 1 < ports.size(); i++) {
    const qx::Port &p = ports[i];
    const UString id(p.id);
    if (p.grid) {
      grids[i] = std::make_unique<GridSnapshot>();
      const bool output_source = ports.back().grid && ports.back().source != "-" &&
                                 ports.back().source_index == i;
      if (auto error = grids[i]->prepare(params, p, output_source, plan, append, scratch);
          !error.empty())
      {
        return error;
      }
      continue;
    }
    if (!p.component) {
      void *data = &constants[i];
      if (p.type == Utf8) {
        strings[i].reset(new (std::nothrow) char[text_stride]);
        data = strings[i].get();
      }
      if (p.type == Int32 || p.type == Boolean || p.type == MenuIndex || p.type == Utf8) {
        if (!data || !extract_parameter(params, p, data))
          return "INVALID_PARAMETER";
      }
      else if (p.type == Vec3) {
        constants[i] = params.extract_input<float3>(id);
      }
      else {
        constants[i][0] = params.extract_input<float>(id);
      }
      if (!append(p.id, p.type, Single, effect.layout[i].stride, 1, data)) {
        return "BAD_PARAMETER";
      }
      continue;
    }
    GeometrySet &input = inputs[i];
    input = params.extract_input<GeometrySet>(id);
    /* Select one top-level component. POINTS also accepts mesh vertices as in
     * 1.21. Never implicitly realize or traverse nested instances. */
    const PointCloud *points = p.component == NewPoints ? input.get_pointcloud() : nullptr;
    const Mesh *mesh = p.component == NewMesh || (p.component == NewPoints && !points) ?
                           input.get_mesh() :
                           nullptr;
    const Curves *curves_id = p.component == NewCurves ? input.get_curves() : nullptr;
    const bke::Instances *instances = p.component == NewInstances ? input.get_instances() :
                                                                    nullptr;
    Span<float3> pos;
    if (mesh) {
      pos = mesh->vert_positions();
      attributes[i] = mesh->attributes();
    }
    else if (points) {
      pos = points->positions();
      attributes[i] = points->attributes();
    }
    else if (curves_id) {
      pos = curves_id->geometry.wrap().positions();
      attributes[i] = curves_id->geometry.wrap().attributes();
    }
    else if (instances) {
      attributes[i] = instances->attributes();
    }
    else if (!input.is_empty()) {
      return "MISSING_COMPONENT " + p.id;
    }
    if (p.component != NewInstances &&
        !append(p.id, Positions, PointData, 12, pos.size(), pos.data()))
    {
      return "BAD_POSITIONS";
    }
    if (p.component == NewMesh) {
      if (!append(p.id,
                  EdgePairs,
                  EdgeData,
                  8,
                  mesh ? mesh->edges_num : 0,
                  mesh ? mesh->edges().data() : nullptr) ||
          !append(p.id,
                  FaceStarts,
                  FaceData,
                  4,
                  mesh ? int64_t(mesh->faces_num) + 1 : 1,
                  mesh && mesh->faces_num ? mesh->face_offsets().data() : &zero) ||
          !append(p.id,
                  VertexIndices,
                  CornerData,
                  4,
                  mesh ? mesh->corners_num : 0,
                  mesh ? mesh->corner_verts().data() : nullptr) ||
          !append(p.id,
                  EdgeIndices,
                  CornerData,
                  4,
                  mesh ? mesh->corners_num : 0,
                  mesh ? mesh->corner_edges().data() : nullptr))
      {
        return "BAD_TOPOLOGY";
      }
    }
    else if (p.component == NewCurves) {
      const int n = curves_id ? curves_id->geometry.wrap().curves_num() : 0;
      if (!append(p.id,
                  CurveStarts,
                  CurveData,
                  4,
                  int64_t(n) + 1,
                  n ? curves_id->geometry.wrap().offsets().data() : &zero) ||
          !append(p.id, CurveTypes, CurveData, 4, n, nullptr))
      {
        return "BAD_CURVE_LAYOUT";
      }
      scratch += uint64_t(n) * 4;
      reads.push_back({plan.inputs.size() - 1, i, nullptr});
    }
    else if (p.component == NewInstances) {
      const int n = instances ? instances->instances_num() : 0;
      if (!append(p.id,
                  InstanceTransforms,
                  InstanceData,
                  64,
                  n,
                  n ? instances->transforms().data() : nullptr) ||
          !append(p.id,
                  ReferenceIndices,
                  InstanceData,
                  4,
                  n,
                  n ? instances->reference_handles().data() : nullptr))
      {
        return "BAD_INSTANCE_LAYOUT";
      }
    }
    for (const auto &col : p.columns) {
      if (col.domain == KnotData) {
        const Span<float> knots = curves_id ? curves_id->geometry.wrap().nurbs_custom_knots() :
                                              Span<float>();
        if (!append(col.name, Scalar, KnotData, 4, knots.size(), knots.data())) {
          return "BAD_CURVE_LAYOUT";
        }
        continue;
      }
      const auto domain = attribute_domain(col.domain);
      const int count = attributes[i] ? attributes[i]->domain_size(domain) : 0;
      const int stride = col.type == Vec3 ? 12 : 4;
      if (!append(col.name, col.type, col.domain, stride, count, nullptr)) {
        return "BAD_ATTRIBUTE";
      }
      scratch += uint64_t(count) * stride;
      reads.push_back({plan.inputs.size() - 1, i, &col});
    }
  }
  if (effect.layout.back().type == SimulationInfo &&
      !append("$simulation", SimulationInfo, Single, sizeof(sample), 1, &sample))
  {
    return "BAD_CONTEXT";
  }
  const size_t header = plan.planes.size() * sizeof(SocketPlane);
  plan.input_bytes += header;
  for (SocketPlane &d : plan.planes) {
    if (d.access) {
      d.offset += header;
    }
  }
  qx::Reservation lease;
  if (!plan.reserve(package, lease, false, scratch)) {
    return "BUDGET_EXCEEDED";
  }
  for (const auto &grid : grids) {
    if (grid) {
      if (auto error = grid->pack(plan); !error.empty()) {
        return error;
      }
    }
  }
  std::vector<std::unique_ptr<float[]>> packed;
  /* Check large attribute and topology passes without polling on every element. */
  constexpr size_t check_interval = 16384;
  for (const Read &read : reads) {
    const size_t i = read.plane;
    const SocketPlane &plane = plan.planes[i];
    if (!plane.count) {
      continue;
    }
    auto &data = packed.emplace_back(new (std::nothrow) float[plane.count * plane.stride / 4]);
    if (!data) {
      return "HOST_CPU_OOM";
    }
    plan.inputs[i] = data.get();
    const Curves *curves_id = inputs[read.socket].get_curves();
    if (!read.column) {
      const VArray<int8_t> types = curves_id->geometry.wrap().curve_types();
      for (int j = 0; j < int(plane.count); j++) {
        if (j % check_interval == 0 && G.is_break) {
          return "CANCELLED";
        }
        const int value = types[j];
        memcpy(data.get() + j, &value, 4);
      }
      continue;
    }
    const auto &attrs = *attributes[read.socket];
    const auto &col = *read.column;
    const auto domain = attribute_domain(col.domain);
    const auto meta = attrs.lookup_meta_data(col.name);
    const CurveControl *control = ports[read.socket].component == NewCurves ?
                                      curve_control(col) :
                                      nullptr;
    if (!meta && control) {
      /* These built-ins can be absent from storage. Their defaults are defined
       * by Blender, not by the external worker or a column name convention. */
      const bke::CurvesGeometry &curves = curves_id->geometry.wrap();
      if (col.name == "radius") {
        curves.radius().materialize({data.get(), int64_t(plane.count)});
      }
      else if (col.name == "nurbs_weight") {
        std::fill_n(data.get(), plane.count, 1.0f);
      }
      else if (col.name == "resolution" || col.name == "nurbs_order") {
        const int value = col.name == "resolution" ? curves.resolution()[0] :
                                                     curves.nurbs_orders()[0];
        for (uint64_t j = 0; j < plane.count; j++) {
          memcpy(data.get() + j, &value, 4);
        }
      }
      else {
        if ((col.name == "handle_left" || col.name == "handle_right") &&
            curves.has_curve_with_type(CURVE_TYPE_BEZIER))
        {
          return "MISSING_ATTRIBUTE " + col.name;
        }
        if (col.name == "custom_normal") {
          /* Free mode with no stored custom normals falls back to Z up. Do not
           * change that into an explicit array of zero vectors on round-trip. */
          const auto normal_mode = curves.normal_mode();
          for (const int j : curves.curves_range()) {
            if (normal_mode[j] == NORMAL_MODE_FREE) {
              return "MISSING_ATTRIBUTE " + col.name;
            }
          }
        }
        /* Unused handles and normals in a mixed layout have no control data. */
        std::fill_n(data.get(), plane.count * plane.stride / 4, 0.0f);
      }
      continue;
    }
    if (!meta || meta->domain != domain) {
      return "MISSING_ATTRIBUTE " + col.name;
    }
    const auto read_values = [&]<typename T>() {
      if (meta->data_type != bke::cpp_type_to_attribute_type(CPPType::get<T>())) {
        return false;
      }
      const auto reader = attrs.lookup<T>(col.name);
      if (!reader || reader.varray.size() != plane.count) {
        return false;
      }
      for (int j = 0; j < int(plane.count); j++) {
        if (j % check_interval == 0 && G.is_break) {
          return false;
        }
        if constexpr (std::is_same_v<T, bool> || std::is_same_v<T, int8_t>) {
          const int value = reader.varray[j];
          memcpy(data.get() + j, &value, 4);
        }
        else {
          const T value = reader.varray[j];
          memcpy(data.get() + j * (sizeof(T) / 4), &value, sizeof(T));
        }
      }
      return true;
    };
    const bool ok = control && control->byte_max ? read_values.operator()<int8_t>() :
                    col.type == Scalar ? read_values.operator()<float>() :
                    col.type == Vec3   ? read_values.operator()<float3>() :
                    col.type == Int32  ? read_values.operator()<int>() :
                                         read_values.operator()<bool>();
    if (!ok) {
      if (G.is_break) {
        return "CANCELLED";
      }
      return "ATTRIBUTE_TYPE_OR_MEMORY " + col.name;
    }
  }
  batch.plan = &plan;
  batch.count = 1;
  qx::Candidate result;
  GeometrySet candidate;
  batch.validate_geometry = [&](const OutputShape &s, const float *data) -> std::string {
    packed.clear();
    const auto cancelled = [&]() { return G.is_break || !qx::current(package, result.epoch); };
    const auto finite = [&](const float *values, const size_t size) {
      for (size_t i = 0; i < size; i += check_interval) {
        if (cancelled() ||
            !std::all_of(values + i,
                         values + std::min(size, i + check_interval),
                         [](float v) { return std::isfinite(v); }))
        {
          return false;
        }
      }
      return true;
    };
    if (ports.back().grid) {
      if (ports.back().source == "-") {
        grids.back() = std::make_unique<GridSnapshot>();
        return grids.back()->create(ports.back(), s, data, package, lease, candidate, cancelled);
      }
      const size_t index = ports.back().source_index;
      if (index >= grids.size() || !grids[index] || plan.columns.size() != 1 ||
          ports[index].columns[0].type != plan.columns[0].type)
      {
        return "BAD_GRID_SOURCE";
      }
      return grids[index]->validate(s, data, cancelled);
    }
    if (s.kind == NewInstances) {
      if (!finite(data, size_t(s.points) * 16)) {
        return cancelled() ? "CANCELLED" : "NON_FINITE_INSTANCE_TRANSFORM";
      }
      const size_t source = ports.back().source_index;
      if (source >= ports.size() - 1 || !ports[source].component) {
        return "BAD_REFERENCE_SOURCE";
      }
      const std::string error = build_instances(s.points,
                                                data,
                                                inputs[source],
                                                ports[source].component == NewInstances,
                                                cancelled,
                                                candidate);
      if (!error.empty()) {
        return error;
      }
      data += size_t(s.points) * 17;
    }
    else if (!finite(data, size_t(s.points) * 3)) {
      return cancelled() ? "CANCELLED" : "NON_FINITE_POSITION";
    }
    else if (s.kind == NewCurves) {
      const int *offsets = reinterpret_cast<const int *>(data + size_t(s.points) * 3);
      const int *types = offsets + s.edges + 1;
      if (offsets[0] || offsets[s.edges] != int(s.points)) {
        return "BAD_CURVE_OFFSETS";
      }
      for (uint32_t j = 0; j < s.edges; j++) {
        if (j % check_interval == 0 && cancelled()) {
          return "CANCELLED";
        }
        if (offsets[j + 1] <= offsets[j] || offsets[j + 1] > int(s.points)) {
          return "BAD_CURVE_OFFSETS";
        }
        if (!ELEM(types[j],
                  CURVE_TYPE_POLY,
                  CURVE_TYPE_CATMULL_ROM,
                  CURVE_TYPE_BEZIER,
                  CURVE_TYPE_NURBS))
        {
          return "UNSUPPORTED_CURVE_TYPE";
        }
      }
      Curves *id = bke::curves_new_nomain(s.points, s.edges);
      candidate = GeometrySet::from_curves(id);
      if (s.edges) {
        bke::CurvesGeometry &curves = id->geometry.wrap();
        memcpy(curves.positions_for_write().data(), data, size_t(s.points) * 12);
        memcpy(curves.offsets_for_write().data(), offsets, size_t(s.edges + 1) * 4);
        MutableSpan<int8_t> dst = curves.curve_types_for_write();
        for (uint32_t j = 0; j < s.edges; j++) {
          dst[j] = int8_t(types[j]);
        }
        curves.update_curve_types();
        curves.tag_topology_changed();
      }
      data = reinterpret_cast<const float *>(types + s.edges);
    }
    else if (s.kind == NewMesh) {
      const auto *edges = reinterpret_cast<const int *>(data + size_t(s.points) * 3);
      const int *offsets = edges + size_t(s.edges) * 2;
      const int *verts = offsets + s.faces + 1;
      const int *indices = verts + s.corners;
      if (offsets[0] || offsets[s.faces] != int(s.corners)) {
        return "BAD_FACE_OFFSETS";
      }
      for (uint32_t j = 0; j < s.edges; j++) {
        if (j % check_interval == 0 && cancelled()) {
          return "CANCELLED";
        }
        if (uint32_t(edges[2 * j]) >= s.points || uint32_t(edges[2 * j + 1]) >= s.points ||
            edges[2 * j] == edges[2 * j + 1])
        {
          return "BAD_EDGE";
        }
      }
      for (uint32_t j = 0; j < s.faces; j++) {
        int start = offsets[j], end = offsets[j + 1];
        if (end > int(s.corners) || int64_t(end) - start < 3) {
          return "BAD_FACE_OFFSETS";
        }
        for (int k = start; k < end; k++) {
          if (k % check_interval == 0 && cancelled()) {
            return "CANCELLED";
          }
          if (uint32_t(verts[k]) >= s.points || uint32_t(indices[k]) >= s.edges) {
            return "BAD_CORNER";
          }
          const int *edge = edges + 2ull * indices[k];
          const int a = verts[k], b = verts[k + 1 == end ? start : k + 1];
          if (!((edge[0] == a && edge[1] == b) || (edge[0] == b && edge[1] == a))) {
            return "BAD_EDGE_ASSOCIATION";
          }
        }
      }
      Mesh *mesh = BKE_mesh_new_nomain(s.points, s.edges, s.faces, s.corners);
      candidate = GeometrySet::from_mesh(mesh);
      if (s.points)
        memcpy(mesh->vert_positions_for_write().data(), data, size_t(s.points) * 12);
      if (s.edges)
        memcpy(mesh->edges_for_write().data(), edges, size_t(s.edges) * 8);
      if (s.faces) {
        memcpy(mesh->face_offsets_for_write().data(), offsets, size_t(s.faces + 1) * 4);
        memcpy(mesh->corner_verts_for_write().data(), verts, size_t(s.corners) * 4);
        memcpy(mesh->corner_edges_for_write().data(), indices, size_t(s.corners) * 4);
      }
      if (cancelled()) {
        return "CANCELLED";
      }
      if (!bke::mesh_is_valid(*mesh, false)) {
        return "INVALID_MESH";
      }
      data = reinterpret_cast<const float *>(indices + s.corners);
    }
    else {
      PointCloud *cloud = BKE_pointcloud_new_nomain(PointCloudType::Points, s.points);
      candidate = GeometrySet::from_pointcloud(cloud);
      if (s.points)
        memcpy(cloud->positions_for_write().data(), data, size_t(s.points) * 12);
      data += size_t(s.points) * 3;
    }
    auto attrs = [&]() {
      if (s.kind == NewInstances) {
        /* GeometrySet::get_instances_for_write() returns null for zero instances.
         * Our owned component still exists and must validate its column schema. */
        auto &component = candidate.get_component_for_write<bke::InstancesComponent>();
        return component.get_for_write()->attributes_for_write();
      }
      if (s.kind == NewCurves) {
        return candidate.get_curves_for_write()->geometry.wrap().attributes_for_write();
      }
      return s.kind == NewMesh ? candidate.get_mesh_for_write()->attributes_for_write() :
                                 candidate.get_pointcloud_for_write()->attributes_for_write();
    }();
    Span<float> knots;
    for (const auto &col : plan.columns) {
      if (cancelled()) {
        return "CANCELLED";
      }
      if (col.domain == KnotData) {
        knots = {data, int64_t(s.faces)};
        data += s.faces;
        continue;
      }
      /* A forbidden attribute is a schema error, even on an empty domain. */
      const CurveControl *control = s.kind == NewCurves ? curve_control(col) : nullptr;
      if (!bke::allow_procedural_attribute_access(col.name) ||
          (col.name == "custom_normal" && !control) ||
          (attrs.is_builtin(col.name) && col.name != "id" && col.name != "velocity" &&
           !control))
      {
        return "PROTECTED_ATTRIBUTE";
      }
      const auto domain = attribute_domain(col.domain);
      const int n = attrs.domain_size(domain);
      if (!n) {
        continue;
      }
      const auto write = [&]<typename T>() {
        auto writer = attrs.lookup_or_add_for_write_span<T>(col.name, domain);
        if (!writer)
          return false;
        bool valid = writer.domain == domain && writer.span.size() == n;
        if constexpr (std::is_same_v<T, bool> || std::is_same_v<T, int8_t>) {
          const int max_value = std::is_same_v<T, bool> ? 1 : control->byte_max;
          for (int j = 0; valid && j < n; j++) {
            if (j % check_interval == 0 && cancelled()) {
              valid = false;
              break;
            }
            int value;
            memcpy(&value, data + j, 4);
            valid = value >= 0 && value <= max_value;
            if (valid) {
              writer.span[j] = T(value);
            }
          }
        }
        else {
          if constexpr (!std::is_same_v<T, int>) {
            valid &= finite(data, n * (sizeof(T) / 4));
            if (control && (col.name == "radius" || col.name == "nurbs_weight") && valid) {
              valid = std::all_of(data, data + n, [](float value) { return value >= 0; });
            }
          }
          if (valid)
            memcpy(writer.span.data(), data, n * sizeof(T));
        }
        writer.finish();
        return valid;
      };
      const bool valid = control && control->byte_max ? write.operator()<int8_t>() :
                         col.type == Scalar ? write.operator()<float>() :
                         col.type == Vec3   ? write.operator()<float3>() :
                         col.type == Int32  ? write.operator()<int>() :
                                              write.operator()<bool>();
      if (!valid) {
        return cancelled() ? "CANCELLED" : "INVALID_ATTRIBUTE " + col.name;
      }
      data += size_t(n) * (col.type == Vec3 ? 3 : 1);
    }
    if (s.kind == NewCurves) {
      if (knots.size() != s.faces) {
        return "BAD_NURBS_KNOT_COUNT";
      }
      return finish_curves(candidate.get_curves_for_write()->geometry.wrap(),
                           knots,
                           qx::budget_bytes(package),
                           cancelled);
    }
    return {};
  };
  const std::string error = qx::run(package, batch, lease, result);
  batch.validate_geometry = {};
  if (!error.empty()) {
    return error;
  }
  if (!qx::current(package, result.epoch) || G.is_break) {
    return "CANCELLED";
  }
  if (!result.warning.empty()) {
    params.error_message_add(NodeWarningType::Warning, result.warning);
  }
  if (ports.back().grid && !ports.back().grid_volume) {
    const size_t index = ports.back().source == "-" ? grids.size() - 1 : ports.back().source_index;
    grids[index]->publish(params, UString(ports.back().id));
  }
  else {
    params.set_output(UString(ports.back().id), std::move(candidate));
  }
  return {};
}

static std::string execute_schema(GeoNodeExecParams &params,
                                  const qx::Effect &effect,
                                  const qx::Module &package,
                                  qx::Evaluation &scope,
                                  qx::Batch &batch)
{
  using namespace qx_wire;
  const auto &ports = effect.ports;
  const size_t size = ports.size();
  const bool full = effect.schema.starts_with("1F\n");
  const bool step = effect.schema.starts_with("1D\n");
  SimulationSample sample{};
  if (full || step) {
    const ComputeContext *context = params.user_data()->compute_context;
    const ComputeContextHash &hash = context->hash();
    const Scene *scene = DEG_get_input_scene(params.depsgraph());
    sample = {{hash.v1, hash.v2},
              DEG_get_ctime(params.depsgraph()),
              float(scene->r.frs_sec) / scene->r.frs_sec_base,
              params.node().identifier,
              -1,
              -1,
              uint32_t(scene->id.session_uid)};
    if (!std::isfinite(sample.frame) || !(sample.fps > 0) || !std::isfinite(sample.fps)) {
      return "INVALID_SCENE_TIME";
    }
    for (; context; context = context->parent()) {
      if (auto *zone = dynamic_cast<const bke::SimulationZoneComputeContext *>(context)) {
        if (sample.zone == -1) {
          sample.zone = zone->output_node_id();
        }
      }
      if (auto *repeat = dynamic_cast<const bke::RepeatZoneComputeContext *>(context)) {
        if (sample.iteration == -1) {
          sample.iteration = repeat->iteration();
        }
      }
    }
  }
  if (ports.back().component) {
    return execute_component(params, effect, package, batch, sample);
  }
  if (effect.preview) {
    const auto *data = params.user_data()->call_data->modifier_data;
    const auto *context = dynamic_cast<const bke::GeometryNodesModifierComputeContext *>(
        params.user_data()->compute_context);
    const bool render = DEG_get_mode(params.depsgraph()) == DAG_EVAL_RENDER;
    if (render) {
      /* Never sample or stop an interactive session on behalf of a render. */
      const std::string owner = data && data->self_object ? data->self_object->id.name + 2 : "";
      qx::Evaluation::warn(params.depsgraph(),
                           owner + "/" + params.node().name + " " +
                               qx::binding(params.node(), "qx_package") + " at " +
                               std::to_string(DEG_get_ctime(params.depsgraph())) +
                               ": PREVIEW_ONLY. Using input geometry.");
    }
    else if (context && data && data->self_object) {
      batch.preview = qx::preview_for(
          package,
          int(DEG_get_original_id(&data->self_object->id)->session_uid),
          context->modifier_uid(),
          params.node());
    }
    if (!batch.preview.session) {
      if (!render && batch.protected_output) {
        return "PREVIEW_ONLY: cannot bake an inactive preview as solver output";
      }
      for (const auto &port : ports) {
        if (port.output) {
          params.set_output(UString(port.id),
                            params.extract_input<GeometrySet>(UString(port.source)));
          break;
        }
      }
      return {};
    }
    if (!data->depsgraph || qx::Evaluation::get(data->depsgraph) ||
        !DEG_is_active(data->depsgraph) || DEG_get_mode(data->depsgraph) != DAG_EVAL_VIEWPORT)
    {
      return "STOP_PREVIEW_BEFORE_OUTPUT";
    }
  }
  std::vector<GeometrySet> geometry(size);
  const Mesh *primary = nullptr;
  std::vector<size_t> auxiliary;
  batch.count = 1;
  for (size_t i = 0; i < size; i++) {
    const auto &p = ports[i];
    if (p.output || p.type != Positions) {
      continue;
    }
    geometry[i] = params.extract_input<GeometrySet>(UString(p.id));
    const Mesh *mesh = geometry[i].get_mesh();
    if (primary && effect.triangles) {
      if (geometry[i].has_instances() || (!mesh && !geometry[i].is_empty())) {
        return "EXPECTED_REALIZED_MESH";
      }
      auxiliary.push_back(i);
      continue;
    }
    if (!mesh || mesh->verts_num <= 0) {
      return "UNSUPPORTED_EMPTY_MESH";
    }
    if (!primary) {
      primary = mesh;
      batch.count = mesh->verts_num;
    }
    else if (mesh->verts_num != primary->verts_num) {
      return "REFERENCE_MISMATCH";
    }
  }
  const bool surface = effect.schema.starts_with("1S\n");
  qx::Plan plan(effect);
  for (size_t i = 0; i < size; i++) {
    const auto &p = ports[i];
    if (effect.triangles && !p.output && p.type == Positions && p.id != ports.back().source) {
      const Mesh *mesh = geometry[i].get_mesh();
      if (!plan.add(AuxiliaryVertices, mesh ? mesh->verts_num : 0, true)) {
        return "BAD_INPUT_LAYOUT";
      }
      continue;
    }
    if (surface && (p.output || p.type == EdgeScalar || p.type == EdgeBoolean)) {
      if (!plan.add(p.output ? SurfaceCorners : SurfaceEdges,
                    p.output ? primary->corners_num : primary->edges_num,
                    true))
      {
        return "BAD_SURFACE_LAYOUT";
      }
      continue;
    }
    const bool column = p.type == Positions || p.varying;
    if (!plan.add(column ? MeshVertices : Single,
                  column ? batch.count : 1,
                  !p.output || params.output_is_required(UString(p.id))))
    {
      return "BAD_INPUT_LAYOUT";
    }
  }
  if (full || step) {
    if (!plan.add(Single, 1, true)) {
      return "BAD_TIME_LAYOUT";
    }
    plan.inputs[size] = reinterpret_cast<const float *>(&sample);
  }
  if (effect.triangles) {
    for (const size_t i : auxiliary) {
      const Mesh *mesh = geometry[i].get_mesh();
      const int64_t count = mesh ? int64_t(mesh->corners_num) - 2 * int64_t(mesh->faces_num) : 0;
      if ((mesh && mesh->verts_num && count <= 0) ||
          !plan.add(AuxiliaryTriangles, count, true))
      {
        return "BAD_TRIANGLES";
      }
    }
    if (surface && (!plan.add(SurfaceCorners, primary->corners_num, true) ||
                    !plan.add(Single, 1, true) || !plan.add(SurfaceEdges, primary->edges_num, true)))
    {
      return "BAD_SURFACE_LAYOUT";
    }
    const int64_t triangles = int64_t(primary->corners_num) - 2 * int64_t(primary->faces_num);
    if (triangles <= 0 || uint64_t(triangles) > (SIZE_MAX - plan.input_bytes) / 12) {
      return "BAD_TRIANGLES";
    }
    batch.triangle_count = triangles;
    plan.input_bytes += triangles * 12;
  }
  qx::Reservation lease;
  const uint64_t scratch = surface ? 2 * uint64_t(primary->edges_num) +
                                         uint64_t(primary->corners_num) + batch.count :
                                     0;
  if (!plan.reserve(package, lease, false, scratch)) {
    return "BUDGET_EXCEEDED";
  }
  std::vector<std::unique_ptr<float[]>> storage(size);
  for (size_t i = 0; i < size; i++) {
    const auto &p = ports[i];
    if (p.output || !plan.planes[i].access) {
      continue;
    }
    if (p.type == Positions) {
      plan.inputs[i] = reinterpret_cast<const float *>(
          geometry[i].get_mesh()->vert_positions().data());
      continue;
    }
    const auto &plane = plan.planes[i];
    storage[i].reset(new (std::nothrow) float[plane.count * (plane.stride / 4)]);
    float *dst = storage[i].get();
    if (!dst) {
      return "HOST_CPU_OOM";
    }
    plan.inputs[i] = dst;
    const UString id(p.id);
    if (p.native_reference) {
      /* Keep ownership in this native evaluation. A worker can only select a socket,
       * not dereference, persist or invoke its value. Zero represents null. */
      const bool present = p.native_reference == SOCK_BUNDLE ?
                               bool(params.get_input<BundlePtr>(id)) :
                               bool(params.get_input<ClosurePtr>(id));
      const int32_t ordinal = present ? int32_t(i + 1) : 0;
      memcpy(dst, &ordinal, sizeof(ordinal));
    }
    else if (p.type == Private) {
      const auto bundle = params.extract_input<BundlePtr>(id);
      if (!bundle || bundle->is_empty()) {
        params.set_default_remaining_outputs();
        return {};
      }
      const auto item = bundle->lookup<ImplicitSharingPtr<PrivateItem>>(private_key);
      if (!item || !*item || (*item)->type != p.private_type ||
          (*item)->package.lock() != package || (*item)->lease.expired() ||
          !qx::current(package, (*item)->epoch))
      {
        return "STALE_RESOURCE";
      }
      plan.private_epoch = (*item)->epoch;
      memcpy(dst, &(*item)->ticket, sizeof(Ticket));
    }
    else if (p.type == EdgeScalar || p.type == EdgeBoolean) {
      const bke::MeshFieldContext context(*primary, bke::AttrDomain::Edge);
      fn::FieldEvaluator evaluator(context, primary->edges_num);
      if (p.type == EdgeBoolean) {
        evaluator.add(params.extract_input<Field<bool>>(id));
        evaluator.evaluate();
        const auto values = evaluator.get_evaluated<bool>(0);
        for (const int e : IndexRange(primary->edges_num)) {
          dst[e] = float(values[e]);
        }
      }
      else {
        evaluator.add_with_destination(params.extract_input<Field<float>>(id),
                                       MutableSpan<float>(dst, primary->edges_num));
        evaluator.evaluate();
      }
    }
    else if (p.varying) {
      const bke::MeshFieldContext context(*primary, bke::AttrDomain::Point);
      fn::FieldEvaluator evaluator(context, primary->verts_num);
      if (p.type == Scalar) {
        evaluator.add_with_destination(params.extract_input<Field<float>>(id),
                                       MutableSpan<float>(dst, primary->verts_num));
      }
      else {
        evaluator.add_with_destination(
            params.extract_input<Field<float3>>(id),
            MutableSpan<float3>(reinterpret_cast<float3 *>(dst), primary->verts_num));
      }
      evaluator.evaluate();
    }
    else if (p.type == Int32 || p.type == Boolean || p.type == MenuIndex || p.type == Utf8) {
      if (!extract_parameter(params, p, dst)) return "INVALID_PARAMETER";
    }
    else if (p.type == Scalar) {
      *dst = params.extract_input<float>(id);
    }
    else {
      const float3 value = params.extract_input<float3>(id);
      memcpy(dst, &value, sizeof(value));
    }
  }
  std::unique_ptr<int3[]> corners;
  float scene_time[3]{};
  if (surface) {
    corners.reset(new (std::nothrow) int3[primary->corners_num]);
    if (!corners) {
      return "HOST_CPU_OOM";
    }
    const auto faces = primary->faces();
    const auto verts = primary->corner_verts();
    const auto edges = primary->corner_edges();
    for (const int face : IndexRange(primary->faces_num)) {
      for (const int c : faces[face]) {
        corners[c] = int3(verts[c], edges[c], face);
      }
    }
    plan.inputs[size + auxiliary.size()] = reinterpret_cast<const float *>(corners.get());
    const Scene *scene = DEG_get_input_scene(params.depsgraph());
    scene_time[0] = DEG_get_ctime(params.depsgraph());
    scene_time[1] = float(scene->r.frs_sec) / scene->r.frs_sec_base;
    plan.inputs[size + auxiliary.size() + 1] = scene_time;
  }
  std::vector<std::unique_ptr<int[]>> indices;
  if (effect.triangles) {
    auto triangulate = [&](const Mesh &mesh, const uint64_t count) -> std::string {
      const Span<int3> tris = mesh.corner_tris();
      const Span<int> verts = mesh.corner_verts();
      if (uint64_t(tris.size()) != count) {
        return "BAD_TRIANGLES";
      }
      indices.emplace_back(new (std::nothrow) int[3 * count]);
      int *dst = indices.back().get();
      if (!dst) {
        return "HOST_CPU_OOM";
      }
      for (const int3 &tri : tris) {
        for (int j = 0; j < 3; j++) {
          const int c = tri[j];
          if (c < 0 || c >= verts.size() || verts[c] < 0 || verts[c] >= mesh.verts_num) {
            return "BAD_TRIANGLES";
          }
          *dst++ = surface && indices.size() == 1 ? c : verts[c];
        }
      }
      return {};
    };
    if (auto error = triangulate(*primary, batch.triangle_count); !error.empty()) {
      return error;
    }
    batch.triangles = indices.back().get();
    for (size_t j = 0; j < auxiliary.size(); j++) {
      const uint64_t count = plan.planes[size + j].count;
      if (!count) {
        continue;
      }
      if (auto error = triangulate(*geometry[auxiliary[j]].get_mesh(), count); !error.empty()) {
        return error;
      }
      plan.inputs[size + j] = reinterpret_cast<const float *>(indices.back().get());
    }
  }
  batch.plan = &plan;
  qx::Candidate result;
  if (auto error = qx::run(package, batch, lease, result); !error.empty()) {
    return error;
  }
  if (!result.warning.empty()) {
    params.error_message_add(NodeWarningType::Warning, result.warning);
  }
  for (size_t i = 0; i < size; i++) {
    const auto &p = ports[i];
    if (plan.planes[i].access != 2 || p.type != Positions) {
      continue;
    }
    geometry[i] = geometry[p.source_index];
    const float *dst = result.data.get() + plan.planes[i].offset / 4;
    if (surface) {
      const float *mask = result.data.get() + plan.planes.back().offset / 4;
      Array<bool> cuts(primary->edges_num);
      for (const int e : IndexRange(primary->edges_num)) {
        if (mask[e] != 0.0f && mask[e] != 1.0f) {
          return "INVALID_EDGE_MASK";
        }
        cuts[e] = mask[e] != 0.0f;
      }
      Mesh *mesh = geometry[i].get_mesh_for_write();
      IndexMaskMemory memory;
      const IndexMask selected = IndexMask::from_bools(cuts.as_span(), memory);
      if (!selected.is_empty()) {
        blender::geometry::split_edges(*mesh, selected);
      }
      const auto verts = mesh->corner_verts();
      auto positions = mesh->vert_positions_for_write();
      Array<bool> written(mesh->verts_num, false);
      for (const int c : IndexRange(mesh->corners_num)) {
        const int v = verts[c];
        const float3 point(dst + 3 * c);
        if (written[v] && positions[v] != point) {
          return "INCONSISTENT_CORNER_POSITIONS";
        }
        positions[v] = point;
        written[v] = true;
      }
      mesh->tag_positions_changed();
      continue;
    }
    const size_t bytes = batch.count * sizeof(float3);
    if (memcmp(geometry[i].get_mesh()->vert_positions().data(), dst, bytes) != 0) {
      Mesh *mesh = geometry[i].get_mesh_for_write();
      memcpy(mesh->vert_positions_for_write().data(), dst, bytes);
      mesh->tag_positions_changed();
    }
  }
  /* Validate every used selection before publishing any output. The input values
   * are host snapshots, never the worker's copy of the input table. */
  for (size_t i = 0; i < size; i++) {
    const auto &p = ports[i];
    if (!p.native_reference || plan.planes[i].access != 2) {
      continue;
    }
    uint32_t ordinal;
    memcpy(&ordinal, result.data.get() + plan.planes[i].offset / 4, sizeof(ordinal));
    if (ordinal && (ordinal > size || ports[ordinal - 1].output ||
                    ports[ordinal - 1].native_reference != p.native_reference ||
                    !plan.inputs[ordinal - 1] ||
                    memcmp(plan.inputs[ordinal - 1], &ordinal, sizeof(ordinal)) != 0))
    {
      return "INVALID_NATIVE_REFERENCE";
    }
  }
  std::vector<BundlePtr> bundles;
  if (result.resources) {
    scope.retain(result.resources);
    bundles.resize(size);
    for (size_t i = 0; i < size; i++) {
      const auto &plane = plan.planes[i];
      if (plane.access != 2 || plane.type != Private) {
        continue;
      }
      auto *item = new (std::nothrow) PrivateItem();
      if (!item) {
        return "HOST_CPU_OOM";
      }
      item->type = ports[i].private_type;
      item->lease = result.resources;
      item->package = package;
      item->epoch = result.epoch;
      memcpy(&item->ticket, result.data.get() + plane.offset / 4, sizeof(Ticket));
      bundles[i] = Bundle::create();
      bundles[i].ensure_mutable_inplace().add_new(private_key,
                                                  ImplicitSharingPtr<PrivateItem>(item));
    }
  }
  if (scope.failed || !qx::current(package, result.epoch)) {
    return "CANCELLED";
  }
  for (size_t i = 0; i < size; i++) {
    const auto &p = ports[i];
    if (plan.planes[i].access != 2) {
      continue;
    }
    const UString id(p.id);
    const float *value = result.data.get() + plan.planes[i].offset / 4;
    if (p.native_reference) {
      uint32_t ordinal;
      memcpy(&ordinal, value, sizeof(ordinal));
      if (ordinal) {
        params.set_output(id,
                          params.get_input<bke::SocketValueVariant>(UString(ports[ordinal - 1].id)));
      }
      else if (p.native_reference == SOCK_BUNDLE) {
        params.set_output(id, BundlePtr{});
      }
      else {
        params.set_output(id, ClosurePtr{});
      }
    }
    else if (p.type == Private) {
      params.set_output(id, std::move(bundles[i]));
    }
    else if (p.type == Positions) {
      params.set_output(id, std::move(geometry[i]));
    }
    else if (p.type == Scalar) {
      params.set_output(id, float(value[0]));
    }
    else {
      params.set_output(id, float3(value));
    }
  }
  return {};
}

static void execute(GeoNodeExecParams params)
{
  const bNode &node = params.node();
  GeometrySet geometry;
  if (!(node.custom2 & 1)) {
    geometry = params.extract_input<GeometrySet>("Geometry"_ustr);
  }
  auto *scope = qx::Evaluation::get(params.user_data()->call_data);
  auto fail = [&](const std::string &message) {
    if (scope) {
      std::string path = node.name;
      for (const ComputeContext *ctx = params.user_data()->compute_context; ctx;
           ctx = ctx->parent())
      {
        if (const auto *group = dynamic_cast<const bke::GroupNodeComputeContext *>(ctx)) {
          path = std::to_string(group->node_id()) + "/" + path;
        }
      }
      qx::Evaluation::fail(params.user_data()->call_data,
                           qx::binding(node, "qx_package") + " " + qx::binding(node, "qx_effect") +
                               " [" + path + "] " + message);
    }
    params.error_message_add(NodeWarningType::Error, message);
    if (!(node.custom2 & 1)) {
      params.set_output("Geometry"_ustr, std::move(geometry));
    }
    params.set_default_remaining_outputs();
  };
  /* Treat incompatible connections as unconnected, even when the saved
   * consumer's package is missing. No dispatch or failure of sibling branches. */
  if (node.custom2 & 1) {
    for (const bNodeSocket *socket : node.input_sockets()) {
      if (socket->type == SOCK_BUNDLE && socket->is_directly_linked() &&
          !std::ranges::any_of(socket->directly_linked_links(), [](const bNodeLink *link) {
            return (link->flag & NODE_LINK_VALID) && link->is_used();
          }))
      {
        params.set_default_remaining_outputs();
        return;
      }
    }
  }
  if (!qx::trusted()) {
    return fail("Node extensions are disabled. Enable Trust Node Extensions in Preferences");
  }
  if (!scope) {
    return fail("This node requires a Geometry Nodes modifier");
  }
  if (scope->failed) {
    return fail("An earlier node failed in this modifier");
  }
  const Depsgraph *graph = params.user_data()->call_data->modifier_data->depsgraph;
  const bool render = graph && DEG_get_mode(graph) == DAG_EVAL_RENDER;
  if (render && !qx::Evaluation::get(graph)) {
    return fail("Render evaluation requires a guarded dependency graph");
  }
  qx::Batch batch{};
  batch.capture_frame = graph ? DEG_get_ctime(graph) : 0.0;
  batch.protected_output = render || qx::Evaluation::get(graph);
  if (graph && !scope->geometry_owner.expired()) {
    const ComputeContextHash &hash = params.user_data()->compute_context->hash();
    batch.sample.owner = scope->geometry_owner;
    batch.sample.context[0] = hash.v1;
    batch.sample.context[1] = hash.v2;
    batch.sample.node = node.identifier;
    batch.sample.scene = DEG_get_input_scene(graph)->id.session_uid;
    batch.sample.time = float(batch.capture_frame);
    batch.sample.render = render;
  }
  batch.effect = qx::binding(node, "qx_effect");
  bool program = false;
  const qx::Effect *descriptor = nullptr;
  const auto module = qx::lookup(
      qx::binding(node, "qx_package"), batch.effect, program, false, &descriptor);
  if (!module || !qx::matches(node, *descriptor) || descriptor->mesh_domain != node.custom1) {
    return fail("Missing or incompatible QCycles node package");
  }
  auto reject = [&](const char *reason) {
    qx::host_error(module, batch.effect, reason);
    fail(reason);
  };
  if (!descriptor->ports.empty()) {
    const auto error = execute_schema(params, *descriptor, module, *scope, batch);
    if (!error.empty()) {
      if (batch.preview.session) {
        qx::reject_preview(module, batch.preview, error);
      }
      reject(error.c_str());
    }
    return;
  }
  const Mesh *mesh = geometry.get_mesh();
  const bool detail = node.custom1 == qx_wire::MeshDetail;
  const auto domain = node.custom1 == qx_wire::MeshFace   ? bke::AttrDomain::Face :
                      node.custom1 == qx_wire::MeshCorner ? bke::AttrDomain::Corner :
                                                            bke::AttrDomain::Point;
  const int n = detail ? 1 : (mesh ? mesh->attributes().domain_size(domain) : 0);
  if (!n) {
    params.set_output("Geometry"_ustr, std::move(geometry));
    return;
  }
  const float3 offset = params.extract_input<float3>("Offset"_ustr);
  memcpy(batch.offset, &offset, sizeof(batch.offset));
  batch.count = n;
  if (program) {
    /* The Wrangle v1 index and count registers are f32. */
    if (n > (1 << 24)) {
      return reject("UNSUPPORTED: inexact Wrangle indices");
    }
    if (!node.id || GS(node.id->name) != ID_TXT || ID_MISSING(node.id)) {
      return reject("MISSING_TEXT: a Text source is required");
    }
    const Text &text = *reinterpret_cast<const Text *>(node.id);
    for (const TextLine &line : text.lines) {
      if (line.len < 0 || batch.source.size() + size_t(line.len) + 1 > qx_wire::max_program) {
        return reject("SOURCE_TOO_LARGE");
      }
      batch.source.append(line.line, line.len);
      batch.source.push_back('\n');
    }
  }
  qx_wire::MeshSchema schema{};
  schema.domain = node.custom1 ? node.custom1 : qx_wire::MeshPoint;
  batch.mesh = &schema;
  qx::Reservation lease;
  if (detail) {
    if (!qx::fits_mesh(module, n, schema, &lease)) {
      return reject("BUDGET_EXCEEDED");
    }
    /* Detail is one invocation with native single outputs, never a synthetic mesh domain. */
    constexpr int exact_integer_limit = 1 << 24;
    if (mesh && (mesh->verts_num > exact_integer_limit || mesh->faces_num > exact_integer_limit ||
                 mesh->corners_num > exact_integer_limit))
    {
      return reject("DETAIL_COUNT_OVERFLOW: element counts must be exact in float32");
    }
    const float counts[4] = {mesh ? float(mesh->verts_num) : 0.0f,
                             mesh ? float(mesh->faces_num) : 0.0f,
                             mesh ? float(mesh->corners_num) : 0.0f,
                             0.0f};
    const uint8_t selected = 1;
    batch.data = counts;
    batch.selection = &selected;
    qx::Candidate result;
    if (const auto error = qx::run(module, batch, lease, result); !error.empty()) {
      return fail(error);
    }
    if (!qx::current(module, result.epoch) || scope->failed) {
      return fail("CANCELLED");
    }
    if (!result.warning.empty()) {
      params.error_message_add(NodeWarningType::Warning, result.warning);
    }
    params.set_output("Value"_ustr, result.data[0]);
    params.set_output("Vector"_ustr, float3(result.data[1], result.data[2], result.data[3]));
    params.set_output("Geometry"_ustr, std::move(geometry));
    return;
  }

  if (!parse_bindings(params.extract_input<std::string>("Bindings"_ustr), schema, program)) {
    return reject("INVALID_BINDING: expected f@name, v@name, rf@name or rv@name");
  }
  if (!qx::fits_mesh(module, n, schema, &lease)) {
    return reject("BUDGET_EXCEEDED");
  }
  GeometrySet reference = params.extract_input<GeometrySet>("Reference"_ustr);
  static_assert(sizeof(float3) == 3 * sizeof(float));
  const Mesh *other = reference.get_mesh();
  const auto shape = qx_wire::mesh_shape(schema);
  const bool point = domain == bke::AttrDomain::Point;
  const size_t lanes = shape.input - (point ? 3 : 0);
  std::unique_ptr<float[]> snapshot;
  if (lanes) {
    snapshot.reset(new (std::nothrow) float[lanes * n]);
    if (!snapshot) {
      return reject("HOST_CPU_OOM");
    }
  }
  float *cursor = snapshot.get();
  /* The immutable Mesh remains alive until the worker has finished. Copy its
   * positions straight into the input section, without a second host snapshot. */
  batch.data = point ? reinterpret_cast<const float *>(mesh->vert_positions().data()) : cursor;
  batch.columns = cursor;
  for (uint32_t i = 0; i < schema.columns; i++) {
    const auto &col = schema.bindings[i];
    const Mesh *owner = col.reference ? other : mesh;
    if (!owner || owner->attributes().domain_size(domain) != n) {
      return reject("REFERENCE_MISMATCH: a mesh with the same domain size is required");
    }
    const StringRef name(col.name);
    if (col.reference && name == "P") {
      memcpy(cursor, owner->vert_positions().data(), sizeof(float3) * n);
      cursor += 3 * size_t(n);
      continue;
    }
    if (!allowed_attribute(*owner, name)) {
      return reject("INVALID_BINDING: protected attribute or vertex group");
    }
    const auto meta = owner->attributes().lookup_meta_data(name);
    const auto type = col.width == 1 ? bke::AttrType::Float : bke::AttrType::Float3;
    if (meta && (meta->domain != domain || meta->data_type != type)) {
      return reject("INVALID_BINDING: attribute domain or type mismatch");
    }
    if (!meta) {
      if (col.reference) {
        return reject("REFERENCE_MISSING: expected an existing attribute");
      }
      memset(cursor, 0, sizeof(float) * n * col.width);
    }
    else {
      params.used_named_attribute(name, NamedAttributeUsage::Read);
      const bool ok = col.width == 1 ? read_column<float>(*owner, name, n, cursor) :
                                       read_column<float3>(*owner, name, n, cursor);
      if (!ok) {
        return reject("INVALID_BINDING: cannot read attribute");
      }
    }
    cursor += col.width * size_t(n);
  }

  const bke::MeshFieldContext context(*mesh, domain);
  fn::FieldEvaluator fields(context, n);
  fields.set_selection(params.extract_input<Field<bool>>("Selection"_ustr));
  fields.evaluate();
  const IndexMask mask = fields.get_evaluated_selection_as_mask();
  std::unique_ptr<uint8_t[]> selection(new (std::nothrow) uint8_t[n]());
  if (!selection) {
    return reject("HOST_CPU_OOM");
  }
  if (mask.size() == n) {
    memset(selection.get(), 1, n);
  }
  else {
    mask.foreach_index([&](const int i) { selection[i] = 1; });
  }
  batch.selection = selection.get();
  qx::Candidate result;
  if (const auto error = qx::run(module, batch, lease, result); !error.empty()) {
    return fail(error);
  }

  if (!result.warning.empty()) {
    params.error_message_add(NodeWarningType::Warning, result.warning);
  }
  /* The output layout and mask come only from the host. All writers target a private
   * candidate so a later column failure cannot publish an earlier column or position. */
  GeometrySet candidate = geometry;
  Mesh &dst = *candidate.get_mesh_for_write();
  const float *values = result.data.get();
  if (point) {
    if (memcmp(values, batch.data, sizeof(float3) * n) != 0) {
      copy_selected<float3>(values, dst.vert_positions_for_write(), mask);
      dst.tag_positions_changed();
    }
    values += 3 * size_t(n);
  }
  for (uint32_t i = 0; i < schema.columns; i++) {
    const auto &col = schema.bindings[i];
    if (col.reference) {
      continue;
    }
    const StringRef name(col.name);
    const bool ok = col.width == 1 ? write_column<float>(dst, name, domain, n, values, mask) :
                                     write_column<float3>(dst, name, domain, n, values, mask);
    if (!ok) {
      return reject("INVALID_BINDING: cannot write attribute");
    }
    params.used_named_attribute(name, NamedAttributeUsage::Write);
    values += col.width * size_t(n);
  }
  if (!qx::current(module, result.epoch) || scope->failed) {
    return fail("CANCELLED");
  }
  params.set_output("Geometry"_ustr, std::move(candidate));
}

static void node_register()
{
  static bke::bNodeType type;
  geo_node_type_base(&type, "GeometryNodeQXExternal"_ustr);
  type.ui_name = "QCycles Extension";
  type.ui_description = "Run an enabled QCycles mesh extension";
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
