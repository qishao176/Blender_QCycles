/* SPDX-License-Identifier: GPL-2.0-or-later */

#include <algorithm>
#include <cmath>
#include <limits>

#include "MEM_guardedalloc.h"

#include "BLI_math_vector.hh"
#include "BKE_curve.hh"
#include "BKE_object_types.hh"
#include "BKE_report.hh"

#include "NOD_compositor_curve.hh"
#include "NOD_qx.hh"
#include "UI_interface.hh"
#include "UI_resources.hh"
#include "UI_interface_layout.hh"

#include "COM_node_operation.hh"

#include "node_composite_util.hh"

namespace blender::nodes::node_composite_qx_curve_position_cc {
using namespace blender::compositor;

static void node_declare(NodeDeclarationBuilder &b)
{
  b.add_input<decl::Float>("Factor"_ustr)
      .subtype(PROP_FACTOR)
      .min(0.0f)
      .max(1.0f)
      .description("Normalized knot parameter, clamped to the curve range");
  b.add_output<decl::Float>("X"_ustr);
  b.add_output<decl::Float>("Y"_ustr);
  b.add_output<decl::Float>("Z"_ustr);
}

static void draw(ui::Layout &layout, bContext *C, PointerRNA *ptr)
{
  template_id(&layout, C, ptr, "curve", nullptr, nullptr, nullptr);
  layout.op("node.new_bezier_path", IFACE_("New"), ICON_ADD);
}

/* Use the same parameter interval and wrapping as BKE_nurb_makeCurve. Evaluate only
 * one knot span, independent of the curve's display resolution. */
static bool sample_nurbs(const Nurb &nu, const float factor, float3 &position)
{
  constexpr int max_order = 64; /* RNA Spline.order_u. */
  if (nu.type != CU_NURBS || nu.pntsv != 1 || !nu.bp || !nu.knotsu || nu.orderu < 2 ||
      nu.orderu > max_order || nu.pntsu < nu.orderu ||
      nu.pntsu > std::numeric_limits<int>::max() - 2 * max_order ||
      !BKE_nurb_check_valid_u(&nu) || MEM_allocN_len(nu.bp) < size_t(nu.pntsu) * sizeof(BPoint) ||
      MEM_allocN_len(nu.knotsu) < size_t(KNOTSU(&nu)) * sizeof(float))
  {
    return false;
  }

  const bool cyclic = nu.flagu & CU_NURB_CYCLIC;
  const int degree = nu.orderu - 1;
  const int end = nu.pntsu + (cyclic ? degree : 0);
  const float *knots = nu.knotsu;
  const double start_u = knots[degree];
  const double end_u = knots[end];
  if (!std::isfinite(start_u) || !std::isfinite(end_u) || start_u >= end_u) {
    return false;
  }
  const double t = cyclic && factor == 1.0f ? 0.0 : factor;
  const double u = std::lerp(start_u, end_u, t);
  /* At the open endpoint, use the last non-empty interval to its left. */
  int span = degree;
  int high = end;
  while (high - span > 1) {
    const int mid = span + (high - span) / 2;
    if (knots[mid] < u || (knots[mid] == u && u != end_u)) {
      span = mid;
    }
    else {
      high = mid;
    }
  }

  /* Rational de Boor evaluation in homogeneous coordinates. */
  double4 points[max_order];
  for (int j = 0; j <= degree; j++) {
    const float *co = nu.bp[(span - degree + j) % nu.pntsu].vec;
    const double weight = co[3];
    if (!std::isfinite(weight) || weight < 0.0) {
      return false;
    }
    points[j] = double4(co[0] * weight, co[1] * weight, co[2] * weight, weight);
  }
  for (int level = 1; level <= degree; level++) {
    for (int j = degree; j >= level; j--) {
      const int index = span - degree + j;
      const double a = knots[index];
      const double b = knots[index + nu.orderu - level];
      if (!(a < b && a <= u && u <= b) || !std::isfinite(a) || !std::isfinite(b)) {
        return false;
      }
      const double alpha = (u - a) / (b - a);
      points[j] = (1.0 - alpha) * points[j - 1] + alpha * points[j];
    }
  }
  const double4 &p = points[degree];
  if (!(p.w > 0.0)) {
    return false;
  }
  for (int i = 0; i < 3; i++) {
    const double value = p[i] / p.w;
    if (!std::isfinite(value) || std::abs(value) > std::numeric_limits<float>::max()) {
      return false;
    }
    position[i] = float(value);
  }
  return true;
}

class CurvePositionOperation : public NodeOperation {
 public:
  using NodeOperation::NodeOperation;

  void execute() override
  {
    const char *axes[] = {"X", "Y", "Z"};
    auto fail = [&](const char *message) {
      add_warning(NodeWarningType::Error, message);
      for (const char *axis : axes) {
        Result &result = get_result(axis);
        if (result.should_compute()) {
          result.allocate_invalid();
        }
      }
      context().fail_evaluation();
      if (RenderContext *render = context().render_context()) {
        BKE_report(render->reports, RPT_ERROR, message);
      }
    };

    const ID *id = node().id;
    if (!id || id->id_type() != ID_CU_LEGACY || ID_MISSING(id)) {
      return fail("Curve Position requires a Curve data-block");
    }
    const Result &factor = get_input("Factor");
    if (!factor.is_single_value() || !std::isfinite(factor.get_single_value<float>())) {
      return fail("Curve Position requires one finite Factor");
    }

    /* Only read the evaluated ID. No object transforms, modifiers or live Edit Mode pointers. */
    const Curve &curve = *id_cast<const Curve *>(id);
    const float t = std::clamp(factor.get_single_value<float>(), 0.0f, 1.0f);
    float3 position;
    if (!curve.nurb.is_single() || !sample_nurbs(*curve.nurb.first(), t, position)) {
      return fail("Curve Position requires one valid NURBS spline with valid weights");
    }
    for (int i = 0; i < 3; i++) {
      Result &result = get_result(axes[i]);
      if (result.should_compute()) {
        result.allocate_single_value();
        result.set_single_value(position[i]);
      }
    }
  }
};

/* Native path sampling does not consult the extension registry or execute a Worker. */
static void declare_path(NodeDeclarationBuilder &b)
{
  b.add_input<decl::Float>("Factor"_ustr)
      .subtype(PROP_FACTOR)
      .min(0.0f)
      .max(1.0f)
      .no_muted_links();
  b.add_input<decl::Float>("Length"_ustr).min(0.0f).subtype(PROP_PIXEL).no_muted_links();
  b.add_output<decl::Vector>("Position"_ustr);
  b.add_output<decl::Vector>("Tangent"_ustr);
  b.add_output<decl::Vector>("Normal"_ustr);
  b.add_output<decl::Float>("X"_ustr);
  b.add_output<decl::Float>("Y"_ustr);
}

static void draw_path(ui::Layout &layout, bContext *C, PointerRNA *ptr)
{
  layout.prop(ptr, "mode", ui::ITEM_R_EXPAND, std::nullopt, ICON_NONE);
  ui::Layout &row = layout.row(true);
  template_id(&row, C, ptr, "object", nullptr, nullptr, nullptr);
  row.prop(ptr, "show_curve_gizmo", ui::ITEM_R_TOGGLE, "", ICON_GIZMO);
  layout.op("node.new_bezier_path", IFACE_("New"), ICON_ADD);
}

static void update_path(bNodeTree *tree, bNode *node)
{
  const bool factor = node->custom1 == GEO_NODE_CURVE_SAMPLE_FACTOR;
  bke::node_set_socket_availability(
      *tree, *bke::node_find_socket(*node, SOCK_IN, "Factor"_ustr), factor);
  bke::node_set_socket_availability(
      *tree, *bke::node_find_socket(*node, SOCK_IN, "Length"_ustr), !factor);
}

/* Sample by distance like Geometry Nodes, but keep the analytic Bezier independent
 * of display resolution. Integrate after projecting into image pixels. */
struct Cubic {
  double2 a, b, c, d;

  double2 derivative(const double t) const
  {
    const double s = 1.0 - t;
    return 3.0 * (s * s * (b - a) + 2.0 * s * t * (c - b) + t * t * (d - c));
  }

  /* Five-point Gauss-Legendre integration of speed on a bounded interval. */
  double quadrature(const double lo, const double hi) const
  {
    const double mid = (lo + hi) * 0.5, half = (hi - lo) * 0.5;
    auto pair = [&](const double x) {
      return math::length(derivative(mid - half * x)) + math::length(derivative(mid + half * x));
    };
    return half * (0.5688888888888889 * math::length(derivative(mid)) +
                   0.4786286704993665 * pair(0.5384693101056831) +
                   0.2369268850561891 * pair(0.9061798459386640));
  }

  double length(double lo, double hi, double estimate, int depth) const
  {
    const double mid = (lo + hi) * 0.5;
    const double left = quadrature(lo, mid), right = quadrature(mid, hi);
    const double sum = left + right;
    if (depth == 0 || std::abs(sum - estimate) <= 1e-9 * sum) {
      return sum;
    }
    return length(lo, mid, left, depth - 1) + length(mid, hi, right, depth - 1);
  }

  double length(const double lo = 0.0, const double hi = 1.0) const
  {
    return length(lo, hi, quadrature(lo, hi), 10);
  }

  double parameter(double distance, const double span) const
  {
    if (distance <= 0.0 || distance >= span) {
      return distance <= 0.0 ? 0.0 : 1.0;
    }
    double lo = 0.0, hi = 1.0;
    for (int i = 0; i < 40; i++) {
      const double mid = (lo + hi) * 0.5;
      const double left = length(lo, mid);
      if (distance < left) {
        hi = mid;
      }
      else {
        lo = mid;
        distance -= left;
      }
    }
    return (lo + hi) * 0.5;
  }
};

static bool sample_path(const Nurb &nu,
                        const float *positions,
                        const CurvePixelTransform &transform,
                        const double value,
                        const bool factor,
                        float3 &position,
                        float3 &tangent)
{
  const int segments = nu.pntsu - ((nu.flagu & CU_NURB_CYCLIC) ? 0 : 1);
  const auto point = [&](int i, int part) {
    const float *co = positions ? positions + 9 * i + 3 * part : nu.bezt[i].vec[part];
    return transform.project(co);
  };
  const auto segment = [&](int i) {
    const int next = (i + 1) % nu.pntsu;
    return Cubic{point(i, 1), point(i, 2), point(next, 0), point(next, 1)};
  };
  const auto finite = [](const double2 &p) { return std::isfinite(p.x) && std::isfinite(p.y); };
  double total = 0.0;
  int last = 0;
  for (int i = 0; i < segments; i++) {
    const Cubic curve = segment(i);
    if (!finite(curve.a) || !finite(curve.b) ||
        !finite(curve.c) || !finite(curve.d))
    {
      return false;
    }
    const double span = curve.length();
    if (span > 0.0) {
      last = i;
      total += span;
    }
  }
  double distance = std::clamp(factor ? value * total : value, 0.0, total);
  const bool end = distance == total;
  if (end && (nu.flagu & CU_NURB_CYCLIC)) {
    distance = 0.0;
  }
  for (int i = 0; i <= last; i++) {
    const Cubic curve = segment(i);
    const double span = curve.length();
    if (i != last && distance >= span) {
      distance -= span;
      continue;
    }
    const bool open_end = end && !(nu.flagu & CU_NURB_CYCLIC);
    const double t = open_end ? 1.0 : curve.parameter(distance, span);
    const double s = 1.0 - t;
    const double2 p = s * s * s * curve.a + 3 * s * s * t * curve.b +
                      3 * s * t * t * curve.c + t * t * t * curve.d;
    double2 direction = curve.derivative(t);
    if (math::length(direction) == 0.0) {
      /* A collapsed handle has zero derivative but may have a limiting tangent. */
      direction = curve.derivative(t < 0.5 ? t + 1e-7 : t - 1e-7);
    }
    const double speed = math::length(direction);
    if (speed > 0.0) {
      direction /= speed;
    }
    tangent = float3(float(direction.x), float(direction.y), 0);
    position = float3(float(p.x), float(p.y), 0);
    return std::isfinite(position.x) && std::isfinite(position.y);
  }
  return false;
}

class BezierPathOperation : public NodeOperation {
 public:
  using NodeOperation::NodeOperation;

  void execute() override
  {
    const ID *id = node().id;
    const Object *object = id && id->id_type() == ID_OB && !ID_MISSING(id) ?
                               id_cast<const Object *>(id) :
                               nullptr;
    /* data_orig in the evaluated object is the evaluated Curve before modifiers.
     * Never follow an original Main pointer or a modifier's tessellated mesh. */
    const ID *data = nullptr;
    if (object && object->type == OB_CURVES_LEGACY) {
      data = object->runtime->data_orig ? object->runtime->data_orig : object->data;
    }
    const Nurb *spline = qx::bezier_2d(data);
    const bool factor = node().custom1 == GEO_NODE_CURVE_SAMPLE_FACTOR;
    const Result &progress = get_input(factor ? "Factor" : "Length");
    float3 position, tangent;
    std::unique_ptr<float[]> positions;
    const char *error = spline ? qx::bezier_shape_keys(*data, spline->pntsu, positions) : nullptr;
    if (error || !spline || !progress.is_single_value() ||
        !std::isfinite(progress.get_single_value<float>()) ||
        !sample_path(*spline,
                     positions.get(),
                     CurvePixelTransform(*object),
                     progress.get_single_value<float>(),
                     factor,
                     position,
                     tangent))
    {
      const char *message = error;
      if (!message) {
        message = !spline ?
                      "Select a 2D curve object with one Bezier spline and at least two points" :
                      "Sample Curve requires finite coordinates and one finite input";
      }
      add_warning(NodeWarningType::Error, message);
      for (const char *name : {"Position", "Tangent", "Normal", "X", "Y"}) {
        Result &result = get_result(name);
        if (result.should_compute()) {
          result.allocate_invalid();
        }
      }
      context().fail_evaluation();
      if (RenderContext *render = context().render_context()) {
        BKE_report(render->reports, RPT_ERROR, message);
      }
      return;
    }
    auto publish = [&](const char *name, const auto value) {
      Result &result = get_result(name);
      if (result.should_compute()) {
        result.allocate_single_value();
        result.set_single_value(value);
      }
    };
    publish("Position", position);
    publish("Tangent", tangent);
    /* Same orientation as 2D curves with Z-up normals. */
    publish("Normal", float3(tangent.y, -tangent.x, 0.0f));
    publish("X", position.x);
    publish("Y", position.y);
  }
};

static void register_path()
{
  static bke::bNodeType type;
  cmp_node_type_base(&type, "CompositorNodeBezierPath"_ustr);
  type.ui_name = "Sample Curve";
  type.ui_description = "Sample a curve object in XY pixels and edit its Bezier points and handles in the Viewer";
  type.nclass = NODE_CLASS_INPUT;
  type.declare = declare_path;
  type.draw_buttons = draw_path;
  type.updatefunc = update_path;
  type.default_width = bke::NodeWidth::_220;
  type.get_compositor_operation = [](Context &context, const bNode &node) -> NodeOperation * {
    return new BezierPathOperation(context, node);
  };
  bke::node_register_type(type);
}

static void node_register()
{
  register_path();
  static bke::bNodeType type;
  cmp_node_type_base(&type, "CompositorNodeQXCurvePosition"_ustr);
  type.ui_name = "Curve Position";
  type.ui_description = "Sample local coordinates of a NURBS curve by normalized knot parameter";
  type.nclass = NODE_CLASS_INPUT;
  type.declare = node_declare;
  type.draw_buttons = draw;
  type.get_compositor_operation = [](Context &context, const bNode &node) -> NodeOperation * {
    return new CurvePositionOperation(context, node);
  };
  bke::node_register_type(type);
}
NOD_REGISTER_NODE(node_register)

}  // namespace blender::nodes::node_composite_qx_curve_position_cc
