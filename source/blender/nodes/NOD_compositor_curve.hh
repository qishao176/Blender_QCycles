/* SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <algorithm>
#include <cmath>

#include "BLI_math_vector.hh"
#include "DNA_object_types.h"

namespace blender::nodes {

/* Orthographic XY projection of the object's local z=0 plane. The sampler and
 * both Viewer overlays must agree even with parenting or non-uniform scale. */
struct CurvePixelTransform {
  double2 x = {1, 0}, y = {0, 1}, origin = {0, 0};

  CurvePixelTransform() = default;
  explicit CurvePixelTransform(const Object &object)
  {
    const float4x4 &m = object.object_to_world();
    x = double2(m[0][0], m[0][1]);
    y = double2(m[1][0], m[1][1]);
    origin = double2(m[3][0], m[3][1]);
  }

  bool operator==(const CurvePixelTransform &) const = default;

  double2 project(const float *co) const
  {
    return origin + x * double(co[0]) + y * double(co[1]);
  }

  double determinant() const
  {
    return x.x * y.y - x.y * y.x;
  }

  bool editable() const
  {
    const double scale = std::max(math::length_squared(x), math::length_squared(y));
    return std::isfinite(scale) && std::isfinite(origin.x) && std::isfinite(origin.y) &&
           std::abs(determinant()) > scale * 1e-7;
  }

  float2 local_delta(const float2 d) const
  {
    return float2((y.y * d.x - y.x * d.y) / determinant(),
                  (x.x * d.y - x.y * d.x) / determinant());
  }
};

}  // namespace blender::nodes
