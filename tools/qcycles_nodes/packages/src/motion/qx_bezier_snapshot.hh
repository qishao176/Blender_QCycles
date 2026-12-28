/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "BLI_listbase.hh"
#include "BKE_key.hh"
#include "DNA_key_types.h"
#include "DNA_object_types.h"
#include "MEM_guardedalloc.h"
#include "NOD_qx.hh"
#include <vector>

namespace blender::nodes::qx {
/* Apply native shape keys on the evaluated ID, before object modifiers. No edits,
 * original-ID traversal, scene lookup, or dependence on an object's active key. */
class BezierSnapshot {
  std::vector<BezTriple> points_;
  Nurb spline_{};

 public:
  const Nurb *read(const ID *id)
  {
    const Nurb *nu = bezier_2d(id);
    if (!nu) {
      return nullptr;
    }
    const Curve *cu = id_cast<const Curve *>(id);
    const Key *key = cu->key;
    if (!key) {
      return nu;
    }
    if (!key->refkey || key->block.is_empty() ||
        key->elemsize != sizeof(float) * KEYELEM_ELEM_SIZE_CURVE) {
      return nullptr;
    }
    const int count = BKE_keyblock_curve_element_count(&cu->nurb);
    for (const KeyBlock &block : key->block) {
      if (!block.data || block.totelem != count) {
        return nullptr;
      }
    }
    /* BKE's legacy shape evaluator takes an Object. The local view deliberately
     * has no edit buffer or shape lock. It never enters Main or the depsgraph. */
    Object view{};
    view.type = OB_CURVES_LEGACY;
    view.data = const_cast<ID *>(id);
    int evaluated = 0;
    float *coords = BKE_key_evaluate_object(&view, &evaluated);
    if (!coords) {
      return nullptr;
    }
    if (evaluated != count) {
      MEM_delete(coords);
      return nullptr;
    }
    points_.assign(nu->bezt, nu->bezt + nu->pntsu);
    for (int i = 0; i < nu->pntsu; ++i) {
      memcpy(points_[i].vec, coords + i * KEYELEM_FLOAT_LEN_BEZTRIPLE, 9 * sizeof(float));
    }
    MEM_delete(coords);
    spline_.type = nu->type;
    spline_.pntsu = nu->pntsu;
    spline_.pntsv = nu->pntsv;
    spline_.flagu = nu->flagu;
    spline_.bezt = points_.data();
    return &spline_;
  }
};
}  // namespace blender::nodes::qx
