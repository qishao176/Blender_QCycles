/* SPDX-License-Identifier: GPL-2.0-or-later */

#include <algorithm>
#include <cmath>
#include <limits>

#include "MEM_guardedalloc.h"

#include "BKE_curve.hh"
#include "BKE_report.hh"

#include "UI_interface.hh"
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

static void node_register()
{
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
