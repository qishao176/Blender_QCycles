/* SPDX-License-Identifier: GPL-2.0-or-later */

#include "BKE_idprop.hh"
#include "BKE_node_runtime.hh"
#include "BLI_listbase_iterator.hh"
#include "BLI_string_ref.hh"
#include "DNA_modifier_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "NOD_qx.hh"
#include "QX_wire.hh"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstring>
#include <map>
#include <mutex>
#include <new>
#include <set>

#ifdef _WIN32
#  include <windows.h>
#endif

namespace blender::nodes::qx {
using namespace qx_wire;
using Clock = std::chrono::steady_clock;

#ifdef _WIN32
struct Handle {
  HANDLE h = nullptr;
  Handle() = default;
  Handle(const Handle &) = delete;
  void reset(HANDLE value = nullptr)
  {
    if (h) {
      CloseHandle(h);
    }
    h = value;
  }
  ~Handle()
  {
    reset();
  }
};

struct Region {
  Handle handle;
  void *data = nullptr;
  void close()
  {
    if (data) {
      UnmapViewOfFile(data);
      data = nullptr;
    }
    handle.reset();
  }
  bool create(DWORD bytes)
  {
    handle.reset(
        CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE, 0, bytes, nullptr));
    return handle.h && (data = MapViewOfFile(handle.h, FILE_MAP_WRITE, 0, 0, bytes));
  }
  ~Region()
  {
    close();
  }
};

static std::wstring wide(const std::string &value)
{
  const int size = MultiByteToWideChar(
      CP_UTF8, MB_ERR_INVALID_CHARS, value.c_str(), -1, nullptr, 0);
  if (!size) {
    return {};
  }
  std::wstring result(size, 0);
  MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, value.c_str(), -1, result.data(), size);
  result.pop_back();
  return result;
}
struct Child {
  Handle job, process, ready, done;
  Region request, response;
  uint64_t generation = 0;
  uint32_t pid = 0;
  HANDLE exit_wait = nullptr;

  /* An idle worker can disappear between requests. Its helpers must not survive
   * until Blender evaluates this package again. Never touch the package lane here. */
  static void CALLBACK on_exit(void *job_handle, BOOLEAN)
  {
    TerminateJobObject(job_handle, 1);
  }

  ~Child()
  {
    if (exit_wait) {
      UnregisterWaitEx(exit_wait, INVALID_HANDLE_VALUE);
    }
    job.reset();
    if (process.h) {
      WaitForSingleObject(process.h, 250);
    }
  }
  bool launch(const std::string &path,
              const std::string &dependency,
              int max_children,
              size_t worker_memory)
  {
    job.reset(CreateJobObjectW(nullptr, nullptr));
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE |
                                              JOB_OBJECT_LIMIT_PROCESS_MEMORY |
                                              JOB_OBJECT_LIMIT_JOB_MEMORY |
                                              JOB_OBJECT_LIMIT_ACTIVE_PROCESS;
    limits.BasicLimitInformation.ActiveProcessLimit = 1 + max_children;
    /* One shared commit limit, independent of the per-batch staging budget. */
    limits.JobMemoryLimit = worker_memory;
    limits.ProcessMemoryLimit = worker_memory;
    ready.reset(CreateEventW(nullptr, FALSE, FALSE, nullptr));
    done.reset(CreateEventW(nullptr, FALSE, FALSE, nullptr));
    if (!job.h ||
        !SetInformationJobObject(
            job.h, JobObjectExtendedLimitInformation, &limits, sizeof(limits)) ||
        !request.create(sizeof(Task)) || !response.create(sizeof(Reply)) || !ready.h || !done.h)
    {
      return false;
    }
    const std::wstring exe = wide(path);
    std::wstring command = L"\"" + exe + L"\"";
    Handle inherited[4];
    HANDLE source[] = {request.handle.h, response.handle.h, ready.h, done.h};
    DWORD rights[] = {FILE_MAP_READ, FILE_MAP_WRITE, SYNCHRONIZE, EVENT_MODIFY_STATE};
    HANDLE list[4];
    for (int i = 0; i < 4; i++) {
      if (!DuplicateHandle(GetCurrentProcess(),
                           source[i],
                           GetCurrentProcess(),
                           &inherited[i].h,
                           rights[i],
                           TRUE,
                           0))
      {
        return false;
      }
      list[i] = inherited[i].h;
      command += L" " + std::to_wstring(uintptr_t(list[i]));
    }
    if (!dependency.empty()) {
      command += L" \"" + wide(dependency) + L"\"";
    }
    SIZE_T size = 0;
    InitializeProcThreadAttributeList(nullptr, 1, 0, &size);
    std::unique_ptr<unsigned char[]> storage(new (std::nothrow) unsigned char[size]);
    STARTUPINFOEXW info{};
    info.StartupInfo.cb = sizeof(info);
    info.lpAttributeList = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(storage.get());
    if (!storage || !InitializeProcThreadAttributeList(info.lpAttributeList, 1, 0, &size)) {
      return false;
    }
    PROCESS_INFORMATION pi{};
    const bool spawned = UpdateProcThreadAttribute(info.lpAttributeList,
                                                   0,
                                                   PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                                   list,
                                                   sizeof(list),
                                                   nullptr,
                                                   nullptr) &&
                         CreateProcessW(exe.c_str(),
                                        command.data(),
                                        nullptr,
                                        nullptr,
                                        TRUE,
                                        EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED |
                                            CREATE_NO_WINDOW,
                                        nullptr,
                                        exe.substr(0, exe.find_last_of(L"\\/")).c_str(),
                                        &info.StartupInfo,
                                        &pi);
    DeleteProcThreadAttributeList(info.lpAttributeList);
    if (!spawned) {
      return false;
    }
    process.reset(pi.hProcess);
    Handle thread;
    thread.reset(pi.hThread);
    if (!AssignProcessToJobObject(job.h, process.h) ||
        (max_children && !RegisterWaitForSingleObject(&exit_wait,
                                                       process.h,
                                                       on_exit,
                                                       job.h,
                                                       INFINITE,
                                                       WT_EXECUTEONLYONCE)) ||
        ResumeThread(thread.h) == DWORD(-1))
    {
      TerminateProcess(process.h, 1);
      return false;
    }
    pid = pi.dwProcessId;
    return true;
  }
  uint64_t grant(const Region &region, DWORD rights)
  {
    HANDLE handle = nullptr;
    return DuplicateHandle(
               GetCurrentProcess(), region.handle.h, process.h, &handle, rights, FALSE, 0) ?
               uint64_t(uintptr_t(handle)) :
               0;
  }
};
#endif

struct Package {
  std::string key, exe, dependency;
  std::vector<Effect> effects;
  int timeout, max_children;
  size_t worker_memory;
  uint64_t budget;
  std::atomic<uint64_t> epoch{1};
  std::atomic<bool> retired{false};
  std::timed_mutex lane;
  std::mutex diagnostics;
  Status info;
#ifdef _WIN32
  std::unique_ptr<Child> child;
#endif
};
static std::mutex registry_lock;
static std::map<std::string, Module> registry;
static std::atomic<uint64_t> generations{0};

static Module find_module(const std::string &key)
{
  std::lock_guard lock(registry_lock);
  const auto it = registry.find(key);
  return it == registry.end() ? nullptr : it->second;
}

bool install(std::string key,
             std::string executable,
             std::string dependency,
             std::vector<Effect> effects,
             int timeout_ms,
             int budget_mb,
             int max_children,
             int worker_memory_mb)
{
#ifndef _WIN32
  return false;
#else
  if (key.empty() || key.size() >= 64 || wide(executable).empty() || timeout_ms < 0 ||
      budget_mb < 1 || budget_mb > 512 || effects.empty() || effects.size() > 64 ||
      max_children < 0 || max_children > 8 || worker_memory_mb < 1 ||
      uint64_t(worker_memory_mb) > (SIZE_MAX >> 20))
  {
    return false;
  }
  for (const Effect &effect : effects) {
    if (effect.id.empty() || effect.id.size() >= 64) {
      return false;
    }
  }
  auto p = std::make_shared<Package>();
  p->key = key;
  p->exe = std::move(executable);
  p->dependency = std::move(dependency);
  p->effects = std::move(effects);
  p->timeout = timeout_ms;
  p->max_children = max_children;
  p->worker_memory = size_t(worker_memory_mb) << 20;
  p->budget = uint64_t(budget_mb) << 20;
  std::lock_guard lock(registry_lock);
  return registry.emplace(key, p).second;
#endif
}

void remove(const std::string &key)
{
  Module p;
  {
    std::lock_guard lock(registry_lock);
    auto it = registry.find(key);
    if (it == registry.end()) {
      return;
    }
    p = it->second;
    p->retired = true;
    ++p->epoch;
    registry.erase(it);
  }
#ifdef _WIN32
  std::lock_guard lock(p->lane);
  p->child.reset();
#endif
}
void cancel(const std::string &key)
{
  if (auto p = find_module(key)) {
    ++p->epoch;
  }
}
Status status(const std::string &key)
{
  if (auto p = find_module(key)) {
    std::lock_guard lock(p->diagnostics);
    return p->info;
  }
  return {};
}
void host_error(const Module &module, const std::string &effect, const char *reason)
{
  std::lock_guard lock(module->diagnostics);
  module->info.message = effect + " " + reason;
}

std::string binding(const bNode &node, const char *key)
{
  const IDProperty *value = IDP_GetPropertyFromGroup_null(node.prop, key);
  if (!value || value->type != IDP_STRING || value->len < 2 || value->len > 64 ||
      value->subtype != IDP_STRING_SUB_UTF8)
  {
    return {};
  }
  return std::string(IDP_string_get(value), value->len - 1);
}

Module lookup(const std::string &key,
              const std::string &effect,
              bool &program,
              bool compositor,
              const Effect **descriptor)
{
  if (auto p = find_module(key)) {
    for (const Effect &e : p->effects) {
      if (e.id == effect && e.compositor == compositor) {
        if (descriptor) {
          *descriptor = &e;
        }
        program = e.program;
        return p;
      }
    }
  }
  return nullptr;
}
bool has_translate_gizmo(const bNode &node)
{
  if (node.custom1 != 1 || StringRef(node.idname) != "CompositorNodeQXExternal") {
    return false;
  }
  const Effect *descriptor = nullptr;
  bool program;
  const auto module = lookup(
      binding(node, "qx_package"), binding(node, "qx_effect"), program, true, &descriptor);
  return module && descriptor->translate;
}

bool current(const Module &module, uint64_t epoch)
{
  return !module->retired && module->epoch == epoch;
}

#ifdef _WIN32
static std::string exchange_task(
    const Module &p, Task &task, Reply &reply, uint64_t epoch, Clock::time_point end)
{
  Child &c = *p->child;
  task.header.generation = c.generation;
  memcpy(task.package, p->key.c_str(), p->key.size() + 1);
  memcpy(c.request.data, &task, sizeof(task));
  memset(c.response.data, 0, sizeof(reply));
  if (!SetEvent(c.ready.h)) {
    return "SIGNAL_FAILED";
  }
  HANDLE waits[] = {c.process.h, c.done.h};
  while (true) {
    if (!current(p, epoch)) {
      return "CANCELLED";
    }
    if (Clock::now() >= end) {
      return "TIMEOUT";
    }
    const DWORD state = WaitForMultipleObjects(2, waits, FALSE, 10);
    if (state == WAIT_TIMEOUT) {
      continue;
    }
    if (state != WAIT_OBJECT_0 + 1) {
      DWORD code = 0;
      GetExitCodeProcess(c.process.h, &code);
      return "WORKER_EXIT " + std::to_string(code);
    }
    break;
  }
  memcpy(&reply, c.response.data, sizeof(reply));
  if (!current(p, epoch)) {
    return "CANCELLED";
  }
  if (Clock::now() >= end) {
    return "TIMEOUT";
  }
  if (memcmp(&task.header, &reply.header, sizeof(Header)) ||
      memcmp(task.package, reply.package, sizeof(task.package)))
  {
    return "BAD_HEADER_OR_GENERATION";
  }
  switch (reply.status) {
    case Ok:
      return {};
    case CpuOom:
      return "CPU_OOM";
    case GpuOom:
      return "GPU_OOM";
    case InvalidProgram:
    case ComputationFailed: {
      std::string message = reply.status == InvalidProgram ? "INVALID_PROGRAM" :
                                                             "COMPUTATION_FAILED";
      /* Diagnostics are optional and untrusted. Never read past the reply or send control
       * characters into Blender's UI and batch logs. */
      size_t length = 0;
      for (const unsigned char ch : reply.diagnostic) {
        if (ch < 32 || ch > 126) {
          break;
        }
        ++length;
      }
      if (length) {
        message += " ";
        message.append(reply.diagnostic, length);
      }
      return message;
    }
    case Unsupported:
      return "UNSUPPORTED";
    case MappingFailed:
      return "MAPPING_FAILED";
    default:
      return "BAD_STATUS";
  }
}
#endif

bool fits_image(const Module &module, uint64_t width, uint64_t height, const Layers *layers)
{
  /* Reserve input readback + mapping, output mapping + private candidate. On GPU,
   * Float3 occupies four channels until packed. Never multiply unbounded dimensions. */
  if (width && height && width <= max_points / height) {
    const uint64_t count = width * height;
    const uint64_t floats = layers ? layers_shape(count, layers->singles).floats : count * 4;
    const uint64_t padding = layers && !(layers->singles & (1u << 4)) ? count * 4 : 0;
    if (floats && floats * 8 + count * 32 + padding + guard_size <= module->budget) {
      return true;
    }
  }
  std::lock_guard guard(module->diagnostics);
  module->info.message = "BUDGET_EXCEEDED";
  return false;
}

bool fits_mesh(const Module &module, uint64_t count, const MeshSchema &schema)
{
  /* Both the host snapshot and its read-only mapping include a selection byte.
   * The reply mapping and its private copy never contain reference columns. */
  const MeshShape shape = mesh_shape(schema);
  const uint64_t element = 8 * (shape.input + shape.output) + 2;
  if (!shape.output || !count || count > max_points ||
      (schema.domain == MeshDetail && count != 1) ||
      count > (module->budget - sizeof(MeshSchema) - guard_size) / element)
  {
    host_error(module, "MeshBatch", "BUDGET_EXCEEDED");
    return false;
  }
  return true;
}

bool fits(const Module &module, uint64_t count, bool column)
{
  /* Input, output, private copy, selection and optional materialized float column. */
  const uint64_t per_point = column ? 54 : 38;
  if (!count || count > max_points || count > (module->budget - guard_size) / per_point) {
    std::lock_guard guard(module->diagnostics);
    module->info.message = "BUDGET_EXCEEDED";
    return false;
  }
  return true;
}

#ifdef _WIN32
/* Caller owns the package lane. A failed attempt retires its process and both mappings
 * before the next one may start. Only an explicit error from the GPU batch is retryable. */
static std::string attempt(const Module &p,
                           const Batch &b,
                           Candidate &out,
                           const uint64_t epoch,
                           const Clock::time_point end,
                           const bool gpu,
                           const std::string &fallback,
                           bool &retryable)
{
  auto fail = [&](std::string reason) {
    p->child.reset();
    std::lock_guard guard(p->diagnostics);
    p->info.pid = 0;
    p->info.message = b.effect + " " + reason;
    return reason;
  };
  /* A host-side rejection before handoff leaves the package and its caches intact. */
  auto reject = [&](const char *reason) {
    host_error(p, b.effect, reason);
    return std::string(reason);
  };
  const bool image = b.width != 0;
  const MeshShape shape = b.mesh ? mesh_shape(*b.mesh) : MeshShape{};
  const uint32_t stride = b.mesh ? shape.output * 4 : (image || b.values ? 16 : 12);
  bool valid;
  if (b.mesh) {
    valid = !image && !b.values && b.selection && fits_mesh(p, b.count, *b.mesh);
  }
  else if (image) {
    valid = fits_image(p, b.width, b.height, b.layers) &&
            uint64_t(b.width) * b.height == b.count && (!b.single_color || b.count == 1) &&
            !b.values && !b.selection;
  }
  else {
    valid = fits(p, b.count, b.values != nullptr) && b.selection;
  }
  if (b.layers) {
    valid = valid && image && !b.mesh && b.single_color == (b.layers->singles == all_singles);
  }
  if (!valid || (!b.layers && !b.data) || b.source.size() > max_program || b.effect.size() >= 64 ||
      b.attribute.size() >= 64)
  {
    return reject("BUDGET_EXCEEDED");
  }
  const DWORD bytes = DWORD(b.count * stride);
  const LayersShape layout = b.layers ? layers_shape(b.count, b.layers->singles) : LayersShape{};
  const DWORD payload = b.layers ? DWORD(layout.floats * sizeof(float)) :
                        b.mesh   ? DWORD(sizeof(MeshSchema) + b.count * shape.input * 4) :
                                   bytes;
  const DWORD input_bytes = payload + (image ? 0 : DWORD(b.count));
  Region input, output;
  out.data.reset(new (std::nothrow) float[bytes / 4]);
  if (!out.data || !input.create(input_bytes) || !output.create(bytes + guard_size)) {
    return reject("HOST_CPU_OOM");
  }
  if (b.layers) {
    static_assert(sizeof(b.layers->planes) == layer_count * sizeof(const float *));
    for (uint32_t i = 0; i < layer_count; i++) {
      const uint64_t end_float = i + 1 == layer_count ? layout.floats : layout.offsets[i + 1];
      if (!b.layers->planes[i]) {
        return reject("BAD_INPUT_LAYOUT");
      }
      memcpy(static_cast<float *>(input.data) + layout.offsets[i],
             b.layers->planes[i],
             (end_float - layout.offsets[i]) * sizeof(float));
    }
    for (uint64_t i = 0; i < layout.floats; i++) {
      if (!std::isfinite(static_cast<const float *>(input.data)[i])) {
        return reject("NON_FINITE_INPUT");
      }
    }
  }
  else if (b.mesh) {
    memcpy(input.data, b.mesh, sizeof(MeshSchema));
    memcpy(
        static_cast<char *>(input.data) + sizeof(MeshSchema), b.data, b.count * shape.input * 4);
  }
  else {
    memcpy(input.data, b.data, image ? bytes : b.count * 12);
  }
  if (b.values) {
    memcpy(static_cast<char *>(input.data) + b.count * 12, b.values, b.count * 4);
  }
  if (!image) {
    memcpy(static_cast<char *>(input.data) + payload, b.selection, b.count);
  }
  memset(static_cast<uint8_t *>(output.data) + bytes, 0xa5, guard_size);
  memset(output.data, 0xff, bytes); /* Unwritten floats fail finite validation. */
  Task task{};
  Reply reply{};
  task.header = {magic, version, Hello, 0, 0, 0};
  {
    std::lock_guard guard(p->diagnostics);
    task.header.request = ++p->info.requests;
    p->info.bytes = input_bytes + bytes;
    static constexpr const char *domains[] = {
        "Mesh Point", "Mesh Point", "Mesh Face", "Mesh Corner", "Mesh Detail"};
    p->info.shape = image ? (b.single_color ? "Single" : "Image") :
                            domains[b.mesh ? b.mesh->domain : 0];
    p->info.width = b.width;
    p->info.height = b.height;
    p->info.gpu_staging = b.gpu_staging;
    p->info.backend = gpu ? "GPU" : "CPU";
    p->info.fallback = fallback;
    p->info.message = b.effect + " RUNNING";
  }
  /* The worker may have exited between batches. Its job is never reused. */
  if (p->child && WaitForSingleObject(p->child->process.h, 0) == WAIT_OBJECT_0) {
    p->child.reset();
  }
  if (!p->child) {
    p->child = std::make_unique<Child>();
    if (!p->child->launch(p->exe, p->dependency, p->max_children, p->worker_memory)) {
      return fail("LAUNCH_FAILED");
    }
    p->child->generation = ++generations;
    {
      std::lock_guard guard(p->diagnostics);
      p->info.pid = p->child->pid;
      p->info.generation = p->child->generation;
    }
    const std::string err = exchange_task(p, task, reply, epoch, end);
    if (!err.empty() || reply.bytes || reply.count || reply.offset || reply.stride ||
        reply.format || reply.access)
    {
      return fail(err.empty() ? "BAD_HELLO" : err);
    }
  }
  task.header.opcode = b.layers ? (gpu ? LayersBatchGPU : LayersBatch) :
                       b.mesh   ? MeshBatch :
                       image    ? (gpu ? ColorBatchGPU : ColorBatch) :
                                  Execute;
  task.header.reserved = b.mesh ? b.mesh->domain : b.width;
  task.reserved = b.mesh ? shape.input : b.height;
  task.input = p->child->grant(input, FILE_MAP_READ);
  task.output = p->child->grant(output, FILE_MAP_WRITE);
  if (!task.input || !task.output) {
    return fail("MAPPING_FAILED");
  }
  task.count = b.count;
  task.column = b.layers ? b.layers->singles :
                b.mesh   ? shape.output :
                           uint32_t(image ? b.single_color : b.values != nullptr);
  task.source_size = uint32_t(b.source.size());
  memcpy(task.source, b.source.data(), b.source.size());
  memcpy(task.effect, b.effect.c_str(), b.effect.size() + 1);
  memcpy(task.attribute, b.attribute.c_str(), b.attribute.size() + 1);
  memcpy(task.offset, b.offset, sizeof(task.offset));
  const std::string err = exchange_task(p, task, reply, epoch, end);
  if (!err.empty()) {
    if (gpu && (err == "GPU_OOM" || err == "UNSUPPORTED")) {
      if (reply.offset || reply.bytes || reply.count || reply.stride || reply.format || reply.access)
      {
        return fail("BAD_GPU_ERROR_LAYOUT");
      }
      for (size_t i = 0; i < guard_size; i++) {
        if (static_cast<const uint8_t *>(output.data)[bytes + i] != 0xa5) {
          return fail("OUTPUT_OVERRUN");
        }
      }
      retryable = true;
    }
    return fail(err);
  }
  const uint32_t format = b.layers ? LayersRGBA | (b.layers->singles << 8) :
                          b.mesh   ? MeshColumns :
                          image    ? (b.single_color ? SingleRGBA : ImageRGBA) :
                                     PointColumns;
  if (!valid_range(reply.offset, reply.count, reply.stride, bytes) || reply.offset ||
      reply.bytes != bytes || reply.count != b.count || reply.stride != stride ||
      reply.format != format || reply.access != 2)
  {
    return fail("BAD_OUTPUT_LAYOUT");
  }
  memcpy(out.data.get(), output.data, bytes);
  for (size_t i = 0; i < guard_size; i++) {
    if (static_cast<const uint8_t *>(output.data)[bytes + i] != 0xa5) {
      return fail("OUTPUT_OVERRUN");
    }
  }
  for (size_t i = 0; i < bytes / 4; i++) {
    if (!std::isfinite(out.data[i])) {
      return fail("NON_FINITE");
    }
  }
  if (!current(p, epoch)) {
    return fail("CANCELLED");
  }
  out.epoch = epoch;
  std::lock_guard guard(p->diagnostics);
  p->info.compilations = reply.compilations;
  p->info.message = b.effect + " OK";
  return {};
}
#endif

std::string run(const Module &p, const Batch &b, Candidate &out)
{
#ifndef _WIN32
  return "UNSUPPORTED_PLATFORM";
#else
  /* A package may opt into one deadline for queueing, startup, execution and fallback.
   * Without one, keep polling for cancellation and process exit just as before. */
  const auto end = p->timeout ? Clock::now() + std::chrono::milliseconds(p->timeout) :
                                Clock::time_point::max();
  const uint64_t epoch = p->epoch;
  std::unique_lock lock(p->lane, std::defer_lock);
  while (!lock.try_lock_for(std::chrono::milliseconds(10))) {
    if (!current(p, epoch)) {
      return "CANCELLED";
    }
    if (Clock::now() >= end) {
      return "QUEUE_TIMEOUT";
    }
  }
  if (!current(p, epoch)) {
    return "CANCELLED";
  }
  bool retryable = false;
  const std::string error = attempt(
      p, b, out, epoch, end, b.compute != Compute::CPU, {}, retryable);
  if (b.compute != Compute::PreferGPU || !retryable) {
    return error;
  }
  /* Never extend the original deadline or capture a new cancellation token on retry. */
  if (!current(p, epoch)) {
    return "CANCELLED";
  }
  if (Clock::now() >= end) {
    return "TIMEOUT";
  }
  out.data.reset();
  return attempt(p, b, out, epoch, end, false, error, retryable);
#endif
}

static std::mutex evaluations_lock;
static std::map<const void *, Evaluation *> evaluations;
Evaluation::Evaluation(const void *call, bool allow) : call_(call), allow_solve(allow)
{
  if (call_) {
    std::lock_guard lock(evaluations_lock);
    auto &slot = evaluations[call_];
    previous_ = slot;
    slot = this;
  }
}
Evaluation::~Evaluation()
{
  if (call_) {
    std::lock_guard lock(evaluations_lock);
    if (previous_) {
      evaluations[call_] = previous_;
      if (failed) {
        previous_->failed = true;
      }
    }
    else {
      evaluations.erase(call_);
    }
  }
}
Evaluation *Evaluation::get(const void *call)
{
  std::lock_guard lock(evaluations_lock);
  auto it = evaluations.find(call);
  return it == evaluations.end() ? nullptr : it->second;
}

void Evaluation::fail(const void *call)
{
  std::lock_guard lock(evaluations_lock);
  auto it = evaluations.find(call);
  if (it != evaluations.end()) {
    it->second->failed = true;
  }
}

static void inspect(const bNodeTree &tree, Usage &flags, std::set<const bNodeTree *> &visited)
{
  if (!visited.insert(&tree).second) {
    return;
  }
  tree.ensure_topology_cache();
  const auto bridge = tree.type == NTREE_COMPOSIT ? "CompositorNodeQXExternal"_ustr :
                                                   "GeometryNodeQXExternal"_ustr;
  /* Blender routes muted nodes through their internal links without executing the worker.
   * A bypassed extension must not block native operations such as applying a modifier. */
  for (const bNode *node : tree.nodes_by_type(bridge)) {
    if (!node->is_muted()) {
      flags.external = true;
      break;
    }
  }
  flags.stateful |= !tree.nodes_by_type("GeometryNodeSimulationOutput"_ustr).is_empty();
  for (const bNode *node : tree.group_nodes()) {
    if (node->id && !node->is_muted()) {
      inspect(*reinterpret_cast<const bNodeTree *>(node->id), flags, visited);
    }
  }
}
Usage usage(const bNodeTree &tree)
{
  Usage flags;
  std::set<const bNodeTree *> visited;
  inspect(tree, flags, visited);
  return flags;
}

bool uses_extension(const Object &object)
{
  for (const ModifierData &md : object.modifiers) {
    if (md.type == eModifierType_Nodes) {
      const auto *tree = reinterpret_cast<const NodesModifierData &>(md).node_group;
      if (tree && usage(*tree).external) {
        return true;
      }
    }
  }
  return false;
}

}  // namespace blender::nodes::qx
