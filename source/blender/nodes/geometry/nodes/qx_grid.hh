/* SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "BKE_global.hh"
#include "BKE_volume_grid.hh"
#include "NOD_qx.hh"
#include "node_geometry_util.hh"

#ifdef WITH_OPENVDB
#  include <openvdb/openvdb.h>
#endif

namespace blender::nodes::node_geo_qx_external_cc {

/* A sparse stream has one row per active voxel OR active tile. The first plane is the
 * object-space location of each voxel (tile minimum, as in Grid to Points).
 * For grid outputs only the second (value) plane may
 * change. Keep the VDB tree on the host: background, inactive values, topology, metadata,
 * transform and tile sizes survive without expanding a single tile. */
class GridSnapshot {
#ifdef WITH_OPENVDB
  bke::GVolumeGrid source_, candidate_;
  bke::VolumeTreeAccessToken token_;
  std::unique_ptr<float[]> data_;
  size_t count_ = 0, plane_ = 0;
  uint32_t type_ = 0;

  template<typename Fn> std::string dispatch(Fn &&fn)
  {
    switch (type_) {
      case qx_wire::Scalar:
        return fn.template operator()<float>();
      case qx_wire::Vec3:
        return fn.template operator()<float3>();
      case qx_wire::Int32:
        return fn.template operator()<int>();
      case qx_wire::Boolean:
        return fn.template operator()<bool>();
    }
    return "UNSUPPORTED_GRID_TYPE";
  }

  size_t width() const
  {
    return type_ == qx_wire::Vec3 ? 3 : 1;
  }

  template<typename T> std::string pack_values()
  {
    const auto &grid = source_.typed<T>().grid(token_);
    float *positions = data_.get(), *values = positions + count_ * 3;
    size_t i = 0;
    for (auto it = grid.cbeginValueOn(); it; ++it, ++i) {
      if (i >= count_) {
        return "GRID_TOPOLOGY_CHANGED";
      }
      if (i % 16384 == 0 && G.is_break) {
        return "CANCELLED";
      }
      const auto xyz = grid.indexToWorld(it.getCoord().asVec3d());
      for (int axis = 0; axis < 3; axis++) {
        const float value = float(xyz[axis]);
        if (!std::isfinite(value)) {
          return "NON_FINITE_GRID_POSITION";
        }
        positions[3 * i + axis] = value;
      }
      const T value = bke::VolumeGridTraits<T>::to_blender(it.getValue());
      if constexpr (std::is_same_v<T, bool> || std::is_same_v<T, int>) {
        const int bits = int(value);
        memcpy(values + i, &bits, 4);
      }
      else {
        memcpy(values + i * width(), &value, sizeof(T));
        for (size_t j = 0; j < width(); j++) {
          if (!std::isfinite(values[i * width() + j])) {
            return "NON_FINITE_GRID_VALUE";
          }
        }
      }
    }
    return i == count_ ? "" : "GRID_TOPOLOGY_CHANGED";
  }

  template<typename T, typename Cancel>
  std::string write_values(const float *values, const Cancel &cancelled)
  {
    bke::VolumeTreeAccessToken write_token;
    auto &grid = candidate_.typed<T>().grid_for_write(write_token);
    size_t i = 0;
    for (auto it = grid.beginValueOn(); it; ++it, ++i) {
      if (i >= count_) {
        return "GRID_TOPOLOGY_CHANGED";
      }
      if (i % 16384 == 0 && cancelled()) {
        return "CANCELLED";
      }
      T value;
      if constexpr (std::is_same_v<T, bool>) {
        uint32_t bits;
        memcpy(&bits, values + i, 4);
        if (bits > 1) {
          return "INVALID_GRID_BOOLEAN";
        }
        value = bool(bits);
      }
      else {
        if constexpr (!std::is_same_v<T, int>) {
          for (size_t j = 0; j < width(); j++) {
            if (!std::isfinite(values[i * width() + j])) {
              return "NON_FINITE_GRID_VALUE";
            }
          }
        }
        memcpy(&value, values + i * width(), sizeof(T));
      }
      it.setValue(bke::VolumeGridTraits<T>::to_openvdb(value));
    }
    return i == count_ ? "" : "GRID_TOPOLOGY_CHANGED";
  }
#endif

 public:
  template<typename Append>
  std::string prepare(GeoNodeExecParams &params,
                      const qx::Port &port,
                      const bool output_source,
                      qx::Plan &plan,
                      Append &append,
                      uint64_t &scratch)
  {
#ifdef WITH_OPENVDB
    using namespace qx_wire;
    if (port.columns.size() != 1 || port.component != NewPoints) {
      return "INVALID_GRID_LAYOUT";
    }
    source_ = params.extract_input<bke::GVolumeGrid>(UString(port.id));
    if (!source_) {
      return "MISSING_GRID";
    }
    type_ = port.columns[0].type;
    const auto &grid = source_->grid(token_);
    if (!source_->error_message().empty()) {
      return "GRID_LOAD_FAILED";
    }
    /* A mask encodes topology only. It cannot represent an active false value and has
     * no corresponding socket in bke::grid_type_to_socket_type. */
    if (grid.isType<openvdb::MaskGrid>()) {
      return "UNSUPPORTED_MASK_GRID";
    }
    const auto check = [&]<typename T>() -> std::string {
      return grid.isType<bke::OpenvdbGridType<T>>() ? "" : "GRID_TYPE_MISMATCH";
    };
    if (const std::string error = dispatch(check); !error.empty()) {
      return error;
    }
    const uint64_t voxels = source_->active_leaf_voxels();
    const uint64_t tiles = source_->active_tiles();
    if (tiles > max_points || voxels > max_points - tiles) {
      return "GRID_COUNT_OVERFLOW";
    }
    count_ = size_t(tiles + voxels);
    plane_ = plan.inputs.size();
    if (!append(port.id, Positions, PointData, 12, count_, nullptr) ||
        !append(port.columns[0].name, type_, PointData, uint32_t(4 * width()), count_, nullptr))
    {
      return "INVALID_GRID_LAYOUT";
    }
    /* Charge both staging and the possible copy-on-write before allocating either. */
    const uint64_t bytes = count_ * (3 + width()) * 4;
    const uint64_t tree = output_source ? uint64_t(source_->size_in_bytes()) : 0;
    if (bytes > SIZE_MAX - scratch || tree > SIZE_MAX - scratch - bytes) {
      return "GRID_SIZE_OVERFLOW";
    }
    scratch += bytes + tree;
    return {};
#else
    return "OPENVDB_UNAVAILABLE";
#endif
  }

  std::string pack(qx::Plan &plan)
  {
#ifdef WITH_OPENVDB
    if (!count_) {
      return {};
    }
    data_.reset(new (std::nothrow) float[count_ * (3 + width())]);
    if (!data_) {
      return "HOST_CPU_OOM";
    }
    plan.inputs[plane_] = data_.get();
    plan.inputs[plane_ + 1] = data_.get() + count_ * 3;
    return dispatch([&]<typename T>() { return this->pack_values<T>(); });
#else
    return "OPENVDB_UNAVAILABLE";
#endif
  }

  template<typename Cancel>
  std::string validate(const qx_wire::OutputShape &shape, const float *data, const Cancel &cancelled)
  {
#ifdef WITH_OPENVDB
    if (shape.kind != qx_wire::NewPoints || shape.points != count_ || !source_) {
      return "GRID_TOPOLOGY_CHANGED";
    }
    for (size_t i = 0; i < count_ * 3; i += 16384) {
      if (cancelled()) {
        return "CANCELLED";
      }
      const size_t n = std::min<size_t>(count_ * 3 - i, 16384);
      if (memcmp(data + i, data_.get() + i, n * sizeof(float))) {
        return "GRID_TOPOLOGY_CHANGED";
      }
    }
    candidate_ = source_;
    if (!count_) {
      return {};
    }
    return dispatch([&]<typename T>() {
      return this->write_values<T>(data + 3 * count_, cancelled);
    });
#else
    return "OPENVDB_UNAVAILABLE";
#endif
  }

  void publish(GeoNodeExecParams &params, const UString id)
  {
#ifdef WITH_OPENVDB
    params.set_output(id, std::move(candidate_));
#endif
  }
};

}  // namespace blender::nodes::node_geo_qx_external_cc
