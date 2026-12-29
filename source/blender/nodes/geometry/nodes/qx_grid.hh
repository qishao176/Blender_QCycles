/* SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "BKE_global.hh"
#include "BKE_lib_id.hh"
#include "BKE_volume.hh"
#include "BKE_volume_grid.hh"
#include "NOD_qx.hh"
#include "node_geometry_util.hh"

#ifdef WITH_OPENVDB
#  include <openvdb/openvdb.h>
#endif

namespace blender::nodes::node_geo_qx_external_cc {

/* A sparse stream has one row per active voxel OR active tile. The first plane is the
 * object-space location of each voxel (tile minimum, as in Grid to Points).
 * For edits only the second (value) plane may change. Keep the VDB tree on the host:
 * background, inactive values, topology, metadata,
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

  template<typename T> static const char *decode_value(const float *data, T &value)
  {
    if constexpr (std::is_same_v<T, bool>) {
      uint32_t bits;
      memcpy(&bits, data, 4);
      if (bits > 1) {
        return "INVALID_GRID_BOOLEAN";
      }
      value = bool(bits);
    }
    else {
      if constexpr (!std::is_same_v<T, int>) {
        for (size_t j = 0; j < sizeof(T) / sizeof(float); j++) {
          if (!std::isfinite(data[j])) {
            return "NON_FINITE_GRID_VALUE";
          }
        }
      }
      memcpy(&value, data, sizeof(T));
    }
    return nullptr;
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
      if (const char *error = decode_value(values + i * width(), value)) {
        return error;
      }
      it.setValue(bke::VolumeGridTraits<T>::to_openvdb(value));
    }
    return i == count_ ? "" : "GRID_TOPOLOGY_CHANGED";
  }

  /* New grids use integer index coordinates and a host-owned uniform transform. A few
   * widely separated voxels may cost orders of magnitude more than the wire buffer.
   * Group by exact OpenVDB branches and budget every touched node before insertion. */
  template<typename T, typename Cancel>
  std::string create_values(const qx::Port &port,
                            const float *data,
                            const qx::Module &module,
                            qx::Reservation &lease,
                            const Cancel &cancelled)
  {
    using Grid = bke::OpenvdbGridType<T>;
    using Upper = typename Grid::TreeType::RootNodeType::ChildNodeType;
    using Lower = typename Upper::ChildNodeType;
    using Leaf = typename Lower::ChildNodeType;
    static_assert(Leaf::LEVEL == 0);
    struct Voxel {
      openvdb::Coord coord;
      T value;
    };
    if (!qx::reserve_scratch(module, lease, sizeof(Voxel) * count_)) {
      return "GRID_BUDGET_EXCEEDED";
    }
    auto voxels = std::make_unique<Voxel[]>(count_);
    const float *values = data + count_ * 3;
    for (size_t i = 0; i < count_; i++) {
      if (i % 16384 == 0 && cancelled()) {
        return "CANCELLED";
      }
      for (int axis = 0; axis < 3; axis++) {
        const float v = data[i * 3 + axis];
        if (!std::isfinite(v) || std::abs(v) > 16777215.0f || std::trunc(v) != v) {
          return "INVALID_GRID_INDEX";
        }
        voxels[i].coord[axis] = int(v);
      }
      if (const char *error = decode_value(values + i * width(), voxels[i].value)) {
        return error;
      }
    }
    std::sort(voxels.get(), voxels.get() + count_, [](const Voxel &a, const Voxel &b) {
      constexpr unsigned levels[] = {Upper::TOTAL, Lower::TOTAL, Leaf::TOTAL};
      for (const unsigned shift : levels) {
        const auto x = a.coord >> shift, y = b.coord >> shift;
        if (x != y) {
          return x < y;
        }
      }
      return a.coord < b.coord;
    });
    /* Root map entry and allocator overhead per branch, plus grid/transform metadata.
     * Internal tables are inline. Leaf values may require a separate allocation. */
    constexpr uint64_t per_leaf = sizeof(Leaf) + sizeof(T) * Leaf::NUM_VALUES + 128;
    constexpr uint64_t per_lower = sizeof(Lower) + 128;
    constexpr uint64_t per_upper = sizeof(Upper) + 512;
    static_assert((per_leaf + per_lower + per_upper) < (1ULL << 31));
    uint64_t bytes = 65536;
    for (size_t i = 0; i < count_; i++) {
      if (i % 16384 == 0 && cancelled()) {
        return "CANCELLED";
      }
      const auto &c = voxels[i].coord;
      if (i && c == voxels[i - 1].coord) {
        return "DUPLICATE_GRID_INDEX";
      }
      const auto changed = [&](const unsigned shift) {
        return !i || (c >> shift) != (voxels[i - 1].coord >> shift);
      };
      bytes += changed(Leaf::TOTAL) ? per_leaf : 0;
      bytes += changed(Lower::TOTAL) ? per_lower : 0;
      bytes += changed(Upper::TOTAL) ? per_upper : 0;
    }
    if (!qx::reserve_scratch(module, lease, bytes)) {
      return "GRID_BUDGET_EXCEEDED";
    }
    auto grid = Grid::create();
    grid->setName(port.grid_name);
    grid->setTransform(openvdb::math::Transform::createLinearTransform(port.grid_voxel_size));
    {
      auto accessor = grid->getUnsafeAccessor();
      for (size_t i = 0; i < count_; i++) {
        if (i % 16384 == 0 && cancelled()) {
          return "CANCELLED";
        }
        accessor.setValue(voxels[i].coord, bke::VolumeGridTraits<T>::to_openvdb(voxels[i].value));
      }
    }
    candidate_ = bke::GVolumeGrid(std::move(grid));
    return {};
  }
#endif

 public:
  template<typename Cancel>
  std::string create(const qx::Port &port,
                     const qx_wire::OutputShape &shape,
                     const float *data,
                     const qx::Module &module,
                     qx::Reservation &lease,
                     GeometrySet &geometry,
                     const Cancel &cancelled)
  {
#ifdef WITH_OPENVDB
    if (shape.kind != qx_wire::NewPoints || port.columns.size() != 1 ||
        !std::isfinite(port.grid_voxel_size) || port.grid_voxel_size <= 0.0f ||
        !BKE_volume_voxel_size_valid(float3(port.grid_voxel_size)))
    {
      return "INVALID_GRID_LAYOUT";
    }
    type_ = port.columns.front().type;
    count_ = shape.points;
    try {
      const std::string error = dispatch([&]<typename T>() {
        return this->create_values<T>(port, data, module, lease, cancelled);
      });
      if (!error.empty()) {
        return error;
      }
      if (port.grid_volume) {
        Volume *volume = BKE_id_new_nomain<Volume>("External Grid");
        geometry = GeometrySet::from_volume(volume);
        candidate_->add_user();
        BKE_volume_grid_add(volume, candidate_.get());
      }
      return {};
    }
    catch (const std::bad_alloc &) {
      return "HOST_CPU_OOM";
    }
    catch (const openvdb::Exception &) {
      return "GRID_CREATION_FAILED";
    }
#else
    return "OPENVDB_UNAVAILABLE";
#endif
  }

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
