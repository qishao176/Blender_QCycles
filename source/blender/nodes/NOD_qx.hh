/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <atomic>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace qx_wire {
struct MeshSchema;
}

namespace blender {
struct bNode;
struct bNodeTree;
struct Object;
namespace nodes::qx {
enum class Compute : int { CPU, GPU, PreferGPU };
struct Effect {
  std::string id;
  bool program, compositor;
  Compute compute;
  bool stage, translate;
  int mesh_domain = 0;
  bool layers = false;
};
struct Status {
  uint64_t pid = 0, generation = 0, requests = 0, bytes = 0, compilations = 0;
  std::string message, shape, backend, fallback;
  uint32_t width = 0, height = 0;
  bool gpu_staging = false;
};
struct Package;
using Module = std::shared_ptr<Package>;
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
void host_error(const Module &module, const std::string &effect, const char *reason);
std::string binding(const bNode &node, const char *key);
Module lookup(const std::string &key,
              const std::string &effect,
              bool &program,
              bool compositor = false,
              const Effect **descriptor = nullptr);
bool has_translate_gizmo(const bNode &node);
struct Layers {
  uint32_t singles = 0;
  const float *planes[6] = {};
};
struct Batch {
  uint64_t count;
  const float *data; /* Packed xyz, RGBA or MeshBatch columns. */
  const qx_wire::MeshSchema *mesh = nullptr;
  const Layers *layers = nullptr;
  uint32_t width = 0, height = 0;
  bool single_color = false, gpu_staging = false;
  Compute compute = Compute::CPU;
  const float *values;
  const uint8_t *selection;
  float offset[3];
  std::string effect, attribute, source;
};
bool fits_mesh(const Module &module, uint64_t count, const qx_wire::MeshSchema &schema);
bool fits_image(const Module &module,
                uint64_t width,
                uint64_t height,
                const Layers *layers = nullptr);
bool fits(const Module &module, uint64_t count, bool column);
struct Candidate {
  std::unique_ptr<float[]> data;
  uint64_t epoch = 0;
};
std::string run(const Module &module, const Batch &batch, Candidate &output);
bool current(const Module &module, uint64_t epoch);
/* The modifier owns a scope keyed by call data. Render and Bake wait for the exact
 * depsgraph's parallel evaluations. Neither scope owns plugin caches. */
class Evaluation {
  const void *call_;
  Evaluation *previous_ = nullptr;

 public:
  std::atomic<bool> failed{false};
  const bool allow_solve;
  explicit Evaluation(const void *call, bool allow_solve = true);
  ~Evaluation();
  static Evaluation *get(const void *call);
  static void fail(const void *call);
};
struct Usage {
  bool external = false, stateful = false;
};
Usage usage(const bNodeTree &tree);
bool uses_extension(const Object &object);
}  // namespace nodes::qx
}  // namespace blender
