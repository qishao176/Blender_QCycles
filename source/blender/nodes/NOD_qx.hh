/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <atomic>
#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <utility>
#include <vector>

#include "QX_wire.hh"

namespace blender {
struct bNode;
struct bNodeLink;
struct bNodeTree;
struct Object;
struct ID;
struct Nurb;
namespace nodes {
class NodeDeclarationBuilder;
}

namespace nodes::qx {
struct AttributeColumn {
  std::string name;
  uint32_t domain, type;
};
struct Port {
  std::vector<AttributeColumn> columns;
  uint32_t component = 0;
  bool grid = false, grid_volume = false;
  float grid_voxel_size = 0;
  std::string grid_name;
  int integer = 0;
  std::string text;
  std::vector<std::pair<int, std::string>> menu;
  bool valid_menu(int value) const;
  static bool copy_text(void *dst, const std::string &value);

  std::string id, name, source, mute, private_type;
  /* Public references stay in Blender. Only an input ordinal reaches the worker. */
  int native_reference = 0;
  uint32_t type = 0;
  std::string sample_from, offset_port;
  double offset = 0;
  size_t source_index = 0;
  int gizmo = 0; /* Image, horizontal and vertical inputs use 1, 2, 3. */
  bool output = false, varying = false;
  float value[4]{};
};
bool declare_schema(NodeDeclarationBuilder &builder, const bNode *node, bool compositor);
enum class Compute : int { CPU, GPU, PreferGPU };
struct Effect {
  std::string id;
  bool program, compositor;
  Compute compute;
  bool stage, translate;
  int mesh_domain = 0;
  bool layers = false;
  std::string schema, description;
  std::vector<Port> ports;
  std::vector<qx_wire::SocketPlane> layout;
  bool preview = false, triangles = false, curve_2d = false, curve_splines = false;
};
struct Status {
  uint64_t pid = 0, generation = 0, requests = 0, bytes = 0, compilations = 0;
  uint64_t geometry_hits = 0;
  bool preview_ready = false;
  uint64_t input_maps = 0, input_hits = 0, output_maps = 0, idle_bytes = 0;
  uint64_t input_bytes_total = 0, output_bytes_total = 0;
  uint64_t allocation_ns = 0, packing_ns = 0, exchange_ns = 0, validation_ns = 0;
  std::string message, shape, backend, fallback;
  uint32_t width = 0, height = 0;
  bool gpu_staging = false;
};
struct Package;
using Module = std::shared_ptr<Package>;
bool trusted();
void set_trusted(bool value);
/* Only for this process, opt-in after enabling trust. Never serialized. */
bool debug_capture();
void set_debug_capture(bool enabled);
bool install(std::string key,
             std::string executable,
             std::string dependency,
             std::vector<Effect> effects,
             int timeout_ms,
             int budget_mb,
             int max_children = 0,
             int worker_memory_mb = 512);
void remove(const std::string &key);
void cancel(const std::string &key);
Status status(const std::string &key);
uint64_t budget_bytes(const Module &module);
void host_error(const Module &module, const std::string &effect, const char *reason);
std::string binding(const bNode &node, const char *key);
Module lookup(const std::string &key,
              const std::string &effect,
              bool &program,
              bool compositor = false,
              const Effect **descriptor = nullptr);
bool valid_private_link(const bNodeLink &link);
bool matches(const bNode &node, const Effect &effect);
const Nurb *bezier_2d(const ID *id);
int bezier_point_count(const ID *id, bool multiple, int &splines);
/* Read the evaluated Curve before modifiers. Without shape keys, positions stays null
 * and the original BezTriple coordinates can be used directly. */
const char *bezier_shape_keys(const ID &id,
                              const int point_count,
                              std::unique_ptr<float[]> &positions,
                              float *radii = nullptr);
bool has_curve_gizmo(const bNode &node);
bool has_translate_gizmo(const bNode &node, std::string *bindings = nullptr);
struct Layers {
  uint32_t singles = 0;
  const float *planes[6] = {};
};
/* Reserve staging before materializing fields or reading textures. Keep the lease
 * until the candidate has been validated and consumed. No pages are committed here. */
struct InputSlot;
struct Reservation {
  uint64_t bytes = 0;
  std::unique_ptr<InputSlot> input;
  Reservation();
  Reservation(const Reservation &) = delete;
  Reservation &operator=(const Reservation &) = delete;
  void release();
  ~Reservation();
};
bool reserve_scratch(const Module &module, Reservation &lease, uint64_t bytes);
struct Plan {
  std::vector<qx_wire::SocketPlane> planes;
  std::vector<const float *> inputs;
  uint64_t input_bytes = 0, output_bytes = 0;
  uint64_t private_epoch = 0;
  bool private_output = false;
  bool native_output = false;
  uint32_t variable = 0;
  std::vector<AttributeColumn> columns;
  explicit Plan(const Effect &effect);
  bool add(uint32_t shape, uint64_t count, bool needed);
  bool reserve(const Module &module,
               Reservation &reservation,
               bool gpu = false,
               uint64_t scratch_bytes = 0) const;
};
struct Preview {
  uint64_t session = 0, tick = 0;
};
void reject_preview(const Module &module, Preview sample, const std::string &reason);
uint64_t preview_tick(
    const std::string &key, uint64_t session, int object, int modifier, const std::string &name);
Preview preview_for(const Module &module, int object, int modifier, const bNode &node);
/* Only ordinary modifier evaluations can supply a native geometry cache identity.
 * Evaluated copies share the original modifier's cache lifetime, never its geometry pointers. */
struct GeometrySample {
  std::weak_ptr<void> owner;
  uint64_t context[2]{};
  uint32_t scene = 0;
  int node = 0;
  float time = 0;
  bool render = false;
};
struct Batch {
  /* Host-only, valid until the synchronous request returns. */
  double capture_frame = 0.0;
  bool protected_output = false;
  std::function<bool()> is_canceled;
  /* Synchronous host validation on the private snapshot, before releasing the package lane.
   * Build only an unpublished candidate. Never evaluate another node from here. */
  std::function<std::string(const qx_wire::OutputShape &, const float *)> validate_geometry;
  Preview preview;
  GeometrySample sample;
  const int *triangles = nullptr;
  uint64_t triangle_count = 0;
  const Plan *plan = nullptr;
  uint64_t count;
  const float *data; /* Packed xyz, RGBA or MeshBatch columns. */
  const qx_wire::MeshSchema *mesh = nullptr;
  const Layers *layers = nullptr;
  uint32_t width = 0, height = 0;
  bool single_color = false, gpu_staging = false;
  Compute compute = Compute::CPU;
  const float *columns = nullptr;
  const uint8_t *selection;
  float offset[3];
  std::string effect, source;
};
bool fits_mesh(const Module &module,
               uint64_t count,
               const qx_wire::MeshSchema &schema,
               Reservation *lease = nullptr);
bool fits_image(const Module &module,
                uint64_t width,
                uint64_t height,
                const Layers *layers = nullptr,
                Reservation *lease = nullptr);
struct ResourceLease;
struct Candidate {
  qx_wire::OutputShape shape{};
  std::shared_ptr<ResourceLease> resources;
  std::unique_ptr<float[]> data;
  std::string warning;
  uint64_t epoch = 0;
};
std::string run(const Module &module, const Batch &batch, Reservation &lease, Candidate &output);
bool current(const Module &module, uint64_t epoch);
/* The modifier owns a scope keyed by call data. Render and Bake wait for the exact
 * depsgraph's parallel evaluations. Neither scope owns plugin caches. */
class Evaluation {
  const void *call_;
  Evaluation *previous_ = nullptr;
  std::vector<std::shared_ptr<ResourceLease>> resources_;

 public:
  std::atomic<bool> failed{false};
  /* Written under evaluations_lock. Read only after joining the evaluation. */
  std::string error;
  std::vector<std::string> warnings;
  std::weak_ptr<void> geometry_owner;
  explicit Evaluation(const void *call);
  ~Evaluation();
  void retain(const std::shared_ptr<ResourceLease> &resources);
  static Evaluation *get(const void *call);
  static void fail(const void *call, std::string reason);
  static void warn(const void *call, std::string message);
};
struct Usage {
  bool external = false, stateful = false;
};
Usage usage(const bNodeTree &tree);
bool uses_scene_time(const bNodeTree &tree);
Usage usage(const bNodeTree &tree, bool &r_transient);
bool has_preview(int object);
bool uses_extension(const Object &object);
}  // namespace nodes::qx
}  // namespace blender
