/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <atomic>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace blender {
struct bNodeTree;
namespace nodes::qx {
struct Effect {
  std::string id;
  bool program;
};
struct Status {
  uint64_t pid = 0, generation = 0, requests = 0, bytes = 0, compilations = 0;
  std::string message;
};
struct Package;
using Module = std::shared_ptr<Package>;
bool install(std::string key,
             std::string executable,
             std::string dependency,
             std::vector<Effect> effects,
             int timeout_ms,
             int budget_mb);
void remove(const std::string &key);
void cancel(const std::string &key);
Status status(const std::string &key);
Module lookup(const std::string &key, const std::string &effect, bool &program);
struct Batch {
  uint64_t count;
  const float *positions;
  const float *values;
  const uint8_t *selection;
  float offset[3];
  std::string effect, attribute, source;
};
struct Candidate {
  std::unique_ptr<float[]> data;
  uint64_t epoch = 0;
};
std::string run(const Module &module, const Batch &batch, Candidate &output);
bool current(const Module &module, uint64_t epoch);
/* A modifier owns its rollback scope. Other evaluation paths cannot start workers. */
class Evaluation {
  const void *call_;

 public:
  std::atomic<bool> failed{false};
  explicit Evaluation(const void *call);
  ~Evaluation();
  static Evaluation *get(const void *call);
};
struct Usage {
  bool external = false, stateful = false;
};
Usage usage(const bNodeTree &tree);
}  // namespace nodes::qx
}  // namespace blender
