/* SPDX-License-Identifier: GPL-2.0-or-later */

#include "BKE_curve.hh"
#include "BKE_global.hh"
#include "BKE_idprop.hh"
#include "BKE_key.hh"
#include "BKE_node_runtime.hh"
#include "BKE_node_enum.hh"
#include "BLI_listbase_iterator.hh"
#include "BLI_memory_cache.hh"
#include "BLI_memory_counter.hh"
#include "BLI_path_utils.hh"
#include "BLI_simd.hh"
#include "BLI_string_ref.hh"
#include "BLI_string_utf8.hh"
#include "DNA_modifier_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "MEM_guardedalloc.h"
#include "NOD_qx.hh"
#include "NOD_socket_declarations.hh"
#include "NOD_socket_declarations_geometry.hh"
#include "QX_wire.hh"

#include <algorithm>
#include <charconv>
#include <chrono>
#include <cmath>
#include <cstring>
#include <limits>
#include <map>
#include <mutex>
#include <new>
#include <set>
#include <sstream>

#ifdef _WIN32
#  include <windows.h>
#  include "QX_capture.hh"
#endif

namespace blender::nodes::qx {
using namespace qx_wire;
using Clock = std::chrono::steady_clock;
static std::mutex registry_lock;
static std::atomic<uint64_t> reserved{0};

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
  bool create(uint64_t bytes)
  {
    handle.reset(CreateFileMappingW(
        INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE, DWORD(bytes >> 32), DWORD(bytes), nullptr));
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
/* This cache contains only input sections. A previously granted write handle
 * cannot be revoked by a completion event, so output sections are never cached. */
struct InputSlot {
  Region region;
  uint64_t bytes, epoch, generation, count;
  uint32_t width, height, flags;
  char effect[64];

  bool matches(const Batch &b, uint64_t size, uint64_t token, uint64_t worker) const
  {
    if (generation != worker || epoch != token || size != bytes || count != b.count ||
        width != b.width || height != b.height || b.effect != effect ||
        flags != (b.layers ? b.layers->singles : uint32_t(b.single_color)))
    {
      return false;
    }
    /* These descriptors occupy the start of the previous read-only payload.
     * No hash collisions and no extra per-element metadata or copy. */
    if (b.plan) {
      return !memcmp(
          region.data, b.plan->planes.data(), b.plan->planes.size() * sizeof(SocketPlane));
    }
    return !b.mesh || !memcmp(region.data, b.mesh, sizeof(MeshSchema));
  }
};
struct Child {
  Reservation &idle;
  explicit Child(Reservation &idle) : idle(idle) {}
  Handle job, process, ready, done;
  Region request, response;
  uint64_t generation = 0;
  uint32_t pid = 0;
  HANDLE exit_wait = nullptr;

  /* An idle worker can disappear between requests. Its helpers must not survive
   * until Blender evaluates this package again. Never touch the package lane here. */
  static void CALLBACK on_exit(void *context, BOOLEAN)
  {
    auto &child = *static_cast<Child *>(context);
    TerminateJobObject(child.job.h, 1);
    std::lock_guard lock(registry_lock);
    child.idle.release();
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
    limits.BasicLimitInformation.ActiveProcessLimit = 1u + DWORD(max_children);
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
        !RegisterWaitForSingleObject(
            &exit_wait, process.h, on_exit, this, INFINITE, WT_EXECUTEONLYONCE) ||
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
#else
struct InputSlot {};
#endif

struct SocketUI {
  PropertySubType subtype = PROP_NONE;
  float min = -FLT_MAX, max = FLT_MAX;
  int min_int = INT_MIN, max_int = INT_MAX;
};

struct Package {
  /* Indexed by effect ID and input position. Never sent to a Worker or read from a file. */
  std::map<std::string, std::map<size_t, SocketUI>> socket_ui;
  std::string key, exe, dependency;
  std::vector<Effect> effects;
  int timeout, max_children;
  size_t worker_memory;
  uint64_t budget;
  std::atomic<uint64_t> epoch{1}, live_bytes{0};
  std::atomic<bool> retired{false};
  std::timed_mutex lane;
  /* Guarded by lane. Only a validated, explicit package-wide capability miss
   * with a successful equivalent CPU retry may set this for this registration. */
  bool optional_gpu_unavailable = false;
  /* Session identity is never taken from serialized node properties. */
  Preview preview;
  int object = 0, modifier = 0;
  std::string node_name;
  uint64_t preview_generation = 0;
  std::string preview_failure;
  int node_id = 0;
  std::mutex diagnostics;
  Status info;
#ifdef _WIN32
  Reservation idle; /* Protected by registry_lock. Destroy Child before its callback target. */
  std::unique_ptr<Child> child;
#endif
};
/* One lease per producing request, even when several outputs branch. Native
 * logs may retain bundles, but only the evaluation owns the retirement event. */
struct ResourceLease {
#ifdef _WIN32
  Module owner;
  Handle event;
  uint64_t bytes = 0;
  ~ResourceLease()
  {
    if (event.h) {
      SetEvent(event.h);
    }
    if (bytes) {
      owner->live_bytes.fetch_sub(bytes);
    }
  }
#endif
};
static std::map<std::string, Module> registry;
static std::atomic<uint64_t> generations{0};

/* Evaluation can run off the main thread. Never read UserDef from those threads. */
static std::atomic<bool> trust_nodes{false};
static std::atomic<bool> capture_enabled{false};

bool debug_capture()
{
  return capture_enabled.load();
}

void set_debug_capture(const bool enabled)
{
  std::lock_guard lock(registry_lock);
  capture_enabled.store(enabled && trust_nodes.load());
}

bool trusted()
{
  return trust_nodes.load();
}

void set_trusted(const bool value)
{
  std::map<std::string, Module> retired;
  {
    std::lock_guard lock(registry_lock);
    trust_nodes.store(value);
    if (value) {
      return;
    }
    capture_enabled.store(false);
    retired.swap(registry);
    for (auto &item : retired) {
      item.second->retired = true;
      ++item.second->epoch;
    }
  }
#ifdef _WIN32
  /* Revoke every lane before waiting for any one Worker or calling Python unregister. */
  for (auto &item : retired) {
    std::lock_guard lock(item.second->lane);
    item.second->child.reset();
  }
#endif
}

static Module find_module(const std::string &key)
{
  std::lock_guard lock(registry_lock);
  const auto it = registry.find(key);
  return it == registry.end() ? nullptr : it->second;
}

/* The installed descriptor and the saved copy use the same bounded, non-recursive
 * grammar. Never load code, follow a path or trust a type name from the file. */
bool Port::copy_text(void *dst, const std::string &value)
{
  if (value.size() >= text_stride || value.find('\0') != std::string::npos ||
      BLI_str_utf8_invalid_byte(value.data(), value.size()) >= 0)
  {
    return false;
  }
  memset(dst, 0, text_stride);
  memcpy(dst, value.data(), value.size());
  return true;
}

bool Port::valid_menu(int value) const
{
  return std::ranges::any_of(menu, [&](const auto &item) { return item.first == value; });
}

static bool decode_socket_text(std::string_view hex, std::string &text, size_t limit)
{
  if (hex.size() % 2 != 0 || hex.size() / 2 >= limit)
    return false;
  for (size_t i = 0; i < hex.size(); i += 2) {
    const char *begin = hex.data() + i;
    unsigned byte;
    const auto parsed = std::from_chars(begin, begin + 2, byte, 16);
    if (parsed.ec != std::errc() || parsed.ptr != begin + 2 || !byte)
      return false;
    text.push_back(char(byte));
  }
  return BLI_str_utf8_invalid_byte(text.data(), text.size()) < 0;
}

static bool parse_schema(const std::string &code, const bool compositor, std::vector<Port> &ports)
{
  std::istringstream lines(code);
  std::string line, bypass;
  if (!std::getline(lines, line)) {
    return false;
  }
  std::string gizmo[3];
  int pending = 0;
  if (compositor && line.starts_with("1C ")) {
    std::istringstream names(line.substr(3));
    if (!(names >> gizmo[0] >> gizmo[1] >> gizmo[2]) || !names.eof()) {
      return false;
    }
    pending = 3;
  }
  else if (compositor ? (line != "1C" && line != "1I" && line != "1B") :
                        (line != "1G" && line != "1P" && line != "1T" && line != "1S" &&
                         line != "1F" && line != "1D"))
  {
    return false;
  }
  const bool surface = line == "1S";
  const bool canvas = line == "1I";
  const bool components = line == "1G" || line == "1D" || line == "1F";
  std::map<std::string, size_t> inputs;
  std::set<std::string> ids;
  bool outputs = false, mesh = false, field = false;
  while (std::getline(lines, line)) {
    std::istringstream row(line);
    row.imbue(std::locale::classic());
    std::string direction, type, shape;
    Port p;
    if (!(row >> direction >> p.id >> type >> shape >> p.source >> p.mute) ||
        (direction != "i" && direction != "o") || p.id.size() >= 40 || p.id[0] < 'a' ||
        p.id[0] > 'z' ||
        p.id.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789_") != std::string::npos ||
        !ids.insert(p.id).second)
    {
      return false;
    }
    p.output = direction == "o";
    if (!p.output && outputs) {
      return false;
    }
    outputs |= p.output;
    const bool integer = type == "NodeSocketInt" || type == "NodeSocketMenu";
    if (integer) {
      if (!(row >> p.integer)) {
        return false;
      }
      p.value[0] = float(p.integer);
    }
    for (float &v : p.value) {
      if (&v == p.value && integer) {
        continue;
      }
      if (!(row >> v) || !std::isfinite(v)) {
        return false;
      }
    }
    if (row.get() != ' ' || !std::getline(row, p.name) || p.name.empty() || p.name.size() >= 64 ||
        p.name.find('\0') != std::string::npos ||
        BLI_str_utf8_invalid_byte(p.name.data(), p.name.size()) >= 0)
    {
      return false;
    }
    if (components && (shape == "GRID" || shape.starts_with("GRID:") ||
                       shape.starts_with("VOLUME:")))
    {
      std::string grid_type = type;
      if (shape != "GRID") {
        p.grid_volume = shape.starts_with("VOLUME:");
        std::istringstream fields(shape.substr(shape.find(':') + 1));
        fields.imbue(std::locale::classic());
        if (!p.output || p.source != "-" || p.mute != "-" ||
            (p.grid_volume && (type != "NodeSocketGeometry" ||
                               !std::getline(fields, grid_type, ':'))) ||
            !std::getline(fields, p.grid_name, ':') || p.grid_name.empty() ||
            p.grid_name.size() > 40 || p.grid_name[0] < 'a' || p.grid_name[0] > 'z' ||
            p.grid_name.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789_") !=
                std::string::npos ||
            !(fields >> p.grid_voxel_size) || !fields.eof() ||
            !std::isfinite(p.grid_voxel_size) || p.grid_voxel_size < 1.5e-5f ||
            p.grid_voxel_size > 1e5f)
        {
          return false;
        }
      }
      if (grid_type != "NodeSocketFloat" && grid_type != "NodeSocketVector" &&
          grid_type != "NodeSocketInt" && grid_type != "NodeSocketBool")
      {
        return false;
      }
      p.grid = true;
      p.type = Positions;
      p.component = NewPoints;
      const uint32_t value_type = grid_type == "NodeSocketFloat" ? Scalar :
                                  grid_type == "NodeSocketInt" ? Int32 :
                                  grid_type == "NodeSocketBool" ? Boolean : Vec3;
      p.columns.push_back({"value", PointData, value_type});
      shape = "SINGLE";
    }
    else if (surface && !p.output && shape == "EDGE_FIELD" &&
        (type == "NodeSocketFloat" || type == "NodeSocketBool"))
    {
      p.type = type == "NodeSocketBool" ? EdgeBoolean : EdgeScalar;
      if (p.type == EdgeBoolean && p.value[0] != 0 && p.value[0] != 1) {
        return false;
      }
    }
    else if (!p.output && type == "NodeSocketString" && shape.starts_with("SINGLE:")) {
      if (!decode_socket_text(std::string_view(shape).substr(7), p.text, text_stride)) {
        return false;
      }
      p.type = Utf8;
      shape = "SINGLE";
    }
    else if (!p.output && type == "NodeSocketMenu" && shape.starts_with("SINGLE:")) {
      std::istringstream items(shape.substr(7));
      std::string item;
      std::set<std::string> labels;
      while (std::getline(items, item, ':')) {
        int value;
        const char *end = item.data() + item.size();
        const auto parsed = std::from_chars(item.data(), end, value);
        std::string label;
        if (parsed.ec != std::errc() || value < 0 || parsed.ptr == end || *parsed.ptr != ',' ||
            !decode_socket_text(std::string_view(parsed.ptr + 1, end), label, 64) ||
            label.empty() || !labels.insert(label).second || p.valid_menu(value) ||
            p.menu.size() >= 256)
        {
          return false;
        }
        p.menu.emplace_back(value, std::move(label));
      }
      if (!p.valid_menu(p.integer))
        return false;
      p.type = MenuIndex;
      shape = "SINGLE";
    }
    else if (!p.output && shape == "SINGLE" &&
             (type == "NodeSocketInt" || type == "NodeSocketBool"))
    {
      p.type = type == "NodeSocketInt" ? Int32 : Boolean;
      if (p.type == Boolean && p.value[0] != 0 && p.value[0] != 1) {
        return false;
      }
    }
    else if (type == "NodeSocketFloat") {
      p.type = Scalar;
    }
    else if (type == "NodeSocketVector") {
      p.type = Vec3;
    }
    else if (compositor && type == "NodeSocketColor") {
      p.type = RGBA;
    }
    else if (components && shape == "SINGLE" &&
             (type == "NodeSocketBundle" || type == "NodeSocketClosure"))
    {
      p.native_reference = type == "NodeSocketBundle" ? SOCK_BUNDLE : SOCK_CLOSURE;
      p.type = Int32;
      if (p.output && std::ranges::none_of(ports, [&](const Port &input) {
            return !input.output && input.native_reference == p.native_reference;
          }))
      {
        return false;
      }
    }
    else if (!compositor && type.starts_with("NodeSocketBundle#")) {
      p.private_type = type.substr(sizeof("NodeSocketBundle#") - 1);
      const size_t at = p.private_type.find('@');
      const std::string name = p.private_type.substr(0, at);
      if (at == std::string::npos || name.empty() || name.size() > 40 || name[0] < 'a' ||
          name[0] > 'z' ||
          name.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789_") != std::string::npos ||
          p.private_type[at + 1] == '0')
      {
        return false;
      }
      const char *end = p.private_type.data() + p.private_type.size();
      uint32_t revision = 0;
      const auto parsed = std::from_chars(p.private_type.data() + at + 1, end, revision);
      if (parsed.ec != std::errc() || parsed.ptr != end || !revision) {
        return false;
      }
      p.type = Private;
    }
    else if (!compositor && type == "NodeSocketGeometry") {
      p.type = Positions;
      if (components && shape != "SINGLE") {
        std::istringstream parts(shape);
        std::string part;
        std::getline(parts, part, ':');
        if (part != "POINTS" && part != "MESH" && part != "CURVES" && part != "INSTANCES") {
          return false;
        }
        p.component = part == "CURVES" ? NewCurves : part == "INSTANCES" ? NewInstances :
                      part == "MESH" ? NewMesh : NewPoints;
        std::set<std::string> names;
        while (std::getline(parts, part, ':')) {
          std::istringstream col(part);
          std::string name, domain, attr;
          if (!std::getline(col, name, ',') || !std::getline(col, domain, ',') ||
              !std::getline(col, attr) || !names.insert(name).second || name.empty() ||
              name.size() >= 40 || name[0] < 'a' || name[0] > 'z' ||
              name.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789_") !=
                  std::string::npos ||
              names.size() > 32 || name == "position")
          {
            return false;
          }
          uint32_t d = domain == "KNOT" ? KnotData :
                       domain == "CURVE" ? CurveData :
                       domain == "INSTANCE" ? InstanceData :
                       domain == "POINT"  ? PointData :
                       domain == "EDGE"   ? EdgeData :
                       domain == "FACE"   ? FaceData :
                       domain == "CORNER" ? CornerData :
                                            0;
          uint32_t t = attr == "FLOAT"  ? Scalar :
                       attr == "VECTOR" ? Vec3 :
                       attr == "INT"    ? Int32 :
                       attr == "BOOL"   ? Boolean :
                                          0;
          if (!d || !t || (p.component == NewPoints && d != PointData) ||
              (p.component == NewMesh && d > CornerData) ||
              (p.component == NewCurves && d != PointData && d != CurveData &&
               d != KnotData) ||
              (d == KnotData && (name != "nurbs_knots" || t != Scalar)) ||
              (p.component == NewCurves && name == "nurbs_knots" && d != KnotData) ||
              (p.component == NewInstances && (d != InstanceData || (name == "id" && t != Int32)))) {
            return false;
          }
          p.columns.push_back({name, d, t});
        }
        shape = "SINGLE";
      }
    }
    else {
      return false;
    }
    if (canvas && !p.output && p.type == RGBA && shape.starts_with("SAMPLE:")) {
      std::istringstream fields(shape.substr(7));
      fields.imbue(std::locale::classic());
      std::string value;
      if (!std::getline(fields, p.sample_from, ':') ||
          !std::getline(fields, p.offset_port, ':') || !(fields >> p.offset) || !fields.eof() ||
          !std::isfinite(p.offset) || std::abs(p.offset) > 2147483648.0 ||
          !inputs.contains(p.sample_from)) {
        return false;
      }
      const Port &base = ports[inputs.at(p.sample_from)];
      if (!base.sample_from.empty() || !base.varying || base.type != RGBA) {
        return false;
      }
      if (p.offset_port == "-") {
        p.offset_port.clear();
      }
      else {
        if (!inputs.contains(p.offset_port)) {
          return false;
        }
        const Port &control = ports[inputs.at(p.offset_port)];
        if (control.varying || (control.type != Scalar && control.type != Int32)) {
          return false;
        }
      }
      shape = "DYNAMIC";
    }
    if (canvas && p.output) {
      if (p.type != RGBA || shape != "CANVAS") {
        return false;
      }
      p.component = CanvasRGBA;
      shape = "DYNAMIC";
    }
    p.varying = shape != "SINGLE";
    if (p.varying && p.type != EdgeScalar && p.type != EdgeBoolean &&
        (p.type == Positions || p.type == Private ||
         (compositor ? shape != "DYNAMIC" : (shape != "FIELD" || p.output))))
    {
      return false;
    }
    field |= !compositor && p.varying;
    if (!p.output) {
      if (p.source != "-" || p.mute != "-") {
        return false;
      }
      for (int i = 0; i < 3; i++) {
        if (p.id != gizmo[i]) {
          continue;
        }
        if (p.gizmo || (i == 0 ? p.type != RGBA : (p.type != Scalar || p.varying))) {
          return false;
        }
        p.gizmo = i + 1;
        pending--;
      }
      inputs.emplace(p.id, ports.size());
      mesh |= p.type == Positions;
    }
    else {
      const auto compatible = [&](const std::string &id) {
        auto it = inputs.find(id);
        return it != inputs.end() && ports[it->second].type == p.type &&
               ports[it->second].native_reference == p.native_reference &&
               ports[it->second].grid == p.grid &&
               (!p.grid || ports[it->second].columns.front().type == p.columns.front().type) &&
               ports[it->second].private_type == p.private_type;
      };
      const bool needs_source = p.type == Positions && (!p.component ||
          p.component == NewInstances || (p.grid && p.grid_name.empty()));
      if (needs_source ? !compatible(p.source) : p.source != "-") {
        return false;
      }
      if (needs_source) {
        p.source_index = inputs.at(p.source);
      }
      if (p.mute != "-") {
        if (!compatible(p.mute) || !ports[inputs.at(p.mute)].sample_from.empty() || (!bypass.empty() && bypass != p.mute)) {
          return false;
        }
        bypass = p.mute;
      }
    }
    ports.push_back(std::move(p));
  }
  const bool variable = outputs && ports.back().component;
  for (const Port &p : ports) {
    if (variable ? ((p.output && &p != &ports.back()) || p.type == Private || p.native_reference ||
                    (!compositor && (p.varying || (p.type == Positions && !p.component)))) :
                   p.component != 0)
    {
      return false;
    }
  }
  return !pending && !inputs.empty() && outputs && (!field || mesh);
}

/* UI records follow the complete structural schema only during registration.
 * Strip them before comparing with a saved node, including nodes created by older hosts. */
static bool parse_registered_schema(Effect &effect, Package &package)
{
  if (effect.compositor && effect.schema.starts_with("1M\n")) {
    effect.curve_splines = true;
    effect.schema[1] = 'B';
  }
  const size_t split = effect.schema.find("\nu ");
  std::string hints;
  if (split != std::string::npos) {
    hints = effect.schema.substr(split + 1);
    effect.schema.resize(split + 1);
  }
  if (!parse_schema(effect.schema, effect.compositor, effect.ports) ||
      (effect.ports.back().component && effect.compute != Compute::CPU))
  {
    return false;
  }
  static const std::map<std::string, PropertySubType> common = {
      {"NONE", PROP_NONE}, {"FACTOR", PROP_FACTOR}, {"PERCENTAGE", PROP_PERCENTAGE},
      {"PIXEL", PROP_PIXEL}};
  static const std::map<std::string, PropertySubType> scalar = {
      {"ANGLE", PROP_ANGLE}, {"DISTANCE", PROP_DISTANCE}, {"TIME", PROP_TIME},
      {"TIME_ABSOLUTE", PROP_TIME_ABSOLUTE}, {"MASS", PROP_MASS}, {"FREQUENCY", PROP_FREQUENCY},
      {"WAVELENGTH", PROP_WAVELENGTH}, {"COLOR_TEMPERATURE", PROP_COLOR_TEMPERATURE}};
  static const std::map<std::string, PropertySubType> vector = {
      {"TRANSLATION", PROP_TRANSLATION}, {"XYZ", PROP_XYZ}, {"EULER", PROP_EULER},
      {"VELOCITY", PROP_VELOCITY}, {"ACCELERATION", PROP_ACCELERATION}};
  const auto bound = [](const std::string &token, float &value) {
    if (token == "-") {
      return true;
    }
    const char *end = token.data() + token.size();
    const auto parsed = std::from_chars(token.data(), end, value);
    return parsed.ec == std::errc() && parsed.ptr == end && std::isfinite(value);
  };
  std::istringstream lines(hints);
  std::string line;
  while (std::getline(lines, line)) {
    std::istringstream row(line);
    row.imbue(std::locale::classic());
    std::string tag, unit, lo, hi;
    size_t index;
    SocketUI ui;
    if (!(row >> tag >> index >> unit >> lo >> hi) || !row.eof() || tag != "u" ||
        index >= effect.ports.size())
    {
      return false;
    }
    const Port &port = effect.ports[index];
    if (port.native_reference) {
      return false;
    }
    if (port.type == Int32) {
      const auto parse_int = [](const std::string &s, int &value) {
        const char *end = s.data() + s.size();
        const auto parsed = std::from_chars(s.data(), end, value);
        return parsed.ec == std::errc() && parsed.ptr == end;
      };
      if (unit != "NONE" || !parse_int(lo, ui.min_int) || !parse_int(hi, ui.max_int) ||
          ui.min_int >= ui.max_int || !package.socket_ui[effect.id].emplace(index, ui).second) {
        return false;
      }
      continue;
    }
    if (!bound(lo, ui.min) || !bound(hi, ui.max) || ui.min >= ui.max) return false;
    if (port.output || (port.type != Scalar && port.type != EdgeScalar && port.type != Vec3)) {
      return false;
    }
    const auto &units = common.contains(unit) ? common : (port.type == Vec3 ? vector : scalar);
    const auto it = units.find(unit);
    if (it == units.end()) {
      return false;
    }
    ui.subtype = it->second;
    if (port.gizmo && ui.subtype != PROP_NONE && ui.subtype != PROP_PIXEL) {
      return false;
    }
    if (!package.socket_ui[effect.id].emplace(index, ui).second) {
      return false;
    }
  }
  return true;
}

bool declare_schema(NodeDeclarationBuilder &b, const bNode *node, const bool compositor)
{
  if (!node || !(node->custom2 & 1)) {
    return false;
  }
  /* Use the registered plan when possible. Files may also be opened before
   * extension registration, or with an incompatible package installed. */
  bool program;
  const Effect *effect = nullptr;
  const auto package = lookup(
      binding(*node, "qx_package"), binding(*node, "qx_effect"), program, compositor, &effect);
  const std::string saved = binding(*node, "qx_schema");
  const bool use_registered = package && !saved.empty() && effect->schema == saved;
  std::vector<Port> fallback;
  if (!use_registered && !parse_schema(saved, compositor, fallback)) {
    return true;
  }
  const auto &ports = use_registered ? effect->ports : fallback;
  std::string bypass;
  for (const Port &p : ports) {
    if (p.mute != "-") {
      bypass = p.mute;
    }
  }
  b.use_custom_socket_order();
  b.allow_any_socket_order();
  b.add_default_layout();
  const std::map<size_t, SocketUI> *hints = nullptr;
  if (use_registered) {
    const auto it = package->socket_ui.find(effect->id);
    if (it != package->socket_ui.end()) {
      hints = &it->second;
    }
  }
  for (size_t i = 0; i < ports.size(); i++) {
    const Port &p = ports[i];
    if (!p.sample_from.empty()) {
      continue;
    }
    const UString name(p.name), id(p.id);
    const auto apply_ui = [&](auto &input) {
      if (!hints) {
        return;
      }
      const auto it = hints->find(i);
      if (it == hints->end()) {
        return;
      }
      const SocketUI &ui = it->second;
      if (ui.subtype != PROP_NONE) {
        input.subtype(ui.subtype);
      }
      if (ui.min != -FLT_MAX || ui.max != FLT_MAX) {
        input.min(ui.min).max(ui.max);
      }
    };
    BaseSocketDeclarationBuilder *socket = nullptr;
    switch (p.type) {
      case Int32: {
        if (p.native_reference == SOCK_BUNDLE) {
          socket = p.output ? &b.add_output<decl::Bundle>(name, id).propagate_all() :
                              &b.add_input<decl::Bundle>(name, id);
          break;
        }
        if (p.native_reference == SOCK_CLOSURE) {
          socket = p.output ? &b.add_output<decl::Closure>(name, id).propagate_all() :
                              &b.add_input<decl::Closure>(name, id);
          break;
        }
        auto &integer = b.add_input<decl::Int>(name, id).default_value(p.integer);
        if (hints && hints->contains(i)) {
          const SocketUI &ui = hints->at(i);
          integer.min(ui.min_int).max(ui.max_int);
        }
        socket = &integer;
        break;
      }
      case Utf8:
        socket = &b.add_input<decl::String>(name, id).default_value(p.text);
        break;
      case MenuIndex: {
        socket = &b.add_input<decl::Menu>(name, id).default_value(MenuValue(p.integer));
        /* Dynamic labels must never enter the static enum pointer cache. */
        auto *items = new bke::RuntimeNodeEnumItems();
        for (const auto &[value, label] : p.menu) {
          items->items.append(bke::RuntimeNodeEnumItem{label, {}, value, 0});
        }
        static_cast<decl::Menu *>(b.declaration().inputs.last())->items =
            ImplicitSharingPtr<bke::RuntimeNodeEnumItems>(items);
        break;
      }
      case Boolean:
      case EdgeBoolean:
        socket = &b.add_input<decl::Bool>(name, id).default_value(p.value[0] != 0);
        break;
      case EdgeScalar:
      case Scalar:
        if (p.output) {
          socket = &b.add_output<decl::Float>(name, id);
        }
        else {
          auto &input = b.add_input<decl::Float>(name, id).default_value(p.value[0]);
          if (p.gizmo) {
            input.subtype(PROP_PIXEL).min(-10000.0f).max(10000.0f);
          }
          apply_ui(input);
          socket = &input;
        }
        break;
      case Vec3:
        if (p.output) {
          socket = &b.add_output<decl::Vector>(name, id);
        }
        else {
          auto &input = b.add_input<decl::Vector>(name, id).default_value(float3(p.value));
          apply_ui(input);
          socket = &input;
        }
        break;
      case RGBA:
        socket = p.output ? &b.add_output<decl::Color>(name, id) :
                            &b.add_input<decl::Color>(name, id).default_value(
                                {p.value[0], p.value[1], p.value[2], p.value[3]});
        break;
      case Private:
        socket = p.output ? &b.add_output<decl::Bundle>(name, id) :
                            &b.add_input<decl::Bundle>(name, id);
        break;
      case Positions:
        if (p.grid && !p.grid_volume) {
          if (p.columns.front().type == Int32) {
            socket = p.output ? &b.add_output<decl::Int>(name, id) :
                                &b.add_input<decl::Int>(name, id).hide_value();
          }
          else if (p.columns.front().type == Boolean) {
            socket = p.output ? &b.add_output<decl::Bool>(name, id) :
                                &b.add_input<decl::Bool>(name, id).hide_value();
          }
          else if (p.columns.front().type == Scalar) {
            socket = p.output ? &b.add_output<decl::Float>(name, id) :
                                &b.add_input<decl::Float>(name, id).hide_value();
          }
          else {
            socket = p.output ? &b.add_output<decl::Vector>(name, id) :
                                &b.add_input<decl::Vector>(name, id).hide_value();
          }
          socket->structure_type(StructureType::Grid);
          break;
        }
        socket = p.output && p.component ? &b.add_output<decl::Geometry>(name, id) :
                 p.output ? &b.add_output<decl::Geometry>(name, id).propagate_all_geometry() :
                            &b.add_input<decl::Geometry>(name, id);
        break;
      default:
        BLI_assert_unreachable();
        return true;
    }
    if (p.varying) {
      if (compositor) {
        if (ports.back().component == CanvasRGBA) {
          socket->compositor_realization_mode(CompositorInputRealizationMode::None);
        }
        socket->structure_type(StructureType::Dynamic);
      }
      else {
        socket->evaluated_geometry_field();
      }
    }
    socket->no_muted_links(p.output ? p.mute == "-" : p.id != bypass);
  }
  return true;
}

bool matches(const bNode &node, const Effect &effect)
{
  if (effect.schema.empty()) {
    return !(node.custom2 & 1);
  }
  const IDProperty *saved = IDP_GetPropertyFromGroup_null(node.prop, "qx_schema");
  if (!(node.custom2 & 1) || node.custom1 || !saved || saved->type != IDP_STRING ||
      saved->subtype != IDP_STRING_SUB_UTF8 || saved->len != effect.schema.size() + 1 ||
      memcmp(IDP_string_get(saved), effect.schema.data(), effect.schema.size()) != 0)
  {
    return false;
  }
  auto *input = node.inputs.first();
  auto *output = node.outputs.first();
  for (const auto &port : effect.ports) {
    if (!port.sample_from.empty()) {
      continue;
    }
    auto *&s = port.output ? output : input;
    const auto type = port.native_reference ? port.native_reference :
                      port.type == Private   ? SOCK_BUNDLE :
                      port.grid && !port.grid_volume ? (port.columns.front().type == Scalar ? SOCK_FLOAT :
                                   port.columns.front().type == Int32 ? SOCK_INT :
                                   port.columns.front().type == Boolean ? SOCK_BOOLEAN : SOCK_VECTOR) :
                      port.type == Positions ? SOCK_GEOMETRY :
                      port.type == Int32 ? SOCK_INT :
                      port.type == MenuIndex ? SOCK_MENU :
                      port.type == Utf8 ? SOCK_STRING :
                      (port.type == EdgeBoolean || port.type == Boolean) ? SOCK_BOOLEAN :
                      (port.type == Scalar || port.type == EdgeScalar) ? SOCK_FLOAT :
                      port.type == Vec3      ? SOCK_VECTOR :
                                               SOCK_RGBA;
    if (!s || s->type != type || s->identifier != port.id || !s->is_available()) {
      return false;
    }
    s = s->next;
  }
  return !input && !output;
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
      budget_mb < 1 || uint64_t(budget_mb) > (SIZE_MAX >> 20) || effects.empty() ||
      max_children < 0 || max_children == INT_MAX || worker_memory_mb < 1 ||
      uint64_t(worker_memory_mb) > (SIZE_MAX >> 20))
  {
    return false;
  }
  auto p = std::make_shared<Package>();
  for (Effect &effect : effects) {
    if (!effect.schema.empty() && !parse_registered_schema(effect, *p)) {
      return false;
    }
    const bool surface = effect.schema.starts_with("1S\n");
    const bool full = effect.schema.starts_with("1F\n");
    const bool step = effect.schema.starts_with("1D\n");
    if (full || step) {
      bool delta = false;
      for (const Port &port : effect.ports) {
        if (port.type == Private) {
          return false;
        }
        delta |= !port.output && !port.varying && port.id == "delta_time" && port.type == Scalar;
      }
      if (step && !delta) {
        return false;
      }
    }
    effect.triangles = surface || effect.schema.starts_with("1T\n");
    effect.preview = effect.triangles || effect.schema.starts_with("1P\n");
    if (effect.preview) {
      const Port *primary = nullptr;
      int outputs = 0;
      for (const Port &port : effect.ports) {
        if (!port.output && port.type == Positions) {
          if (!primary) {
            primary = &port;
          }
          else if (!effect.triangles) {
            return false;
          }
        }
        outputs += port.output;
        if (port.type == Private ||
            (port.output && (!primary || port.type != Positions || port.source != primary->id ||
                             (port.mute != "-" && port.mute != primary->id))))
        {
          return false;
        }
      }
      if (!primary || outputs != 1) {
        return false;
      }
    }
    effect.layout.reserve(effect.ports.size());
    for (const Port &port : effect.ports) {
      SocketPlane plane{};
      memcpy(plane.id, port.id.c_str(), port.id.size() + 1);
      plane.type = port.type;
      plane.access = port.output ? 2 : 1;
      plane.stride = port.type == Private ?
                         sizeof(Ticket) :
                         (port.type == Positions ? 3 : port.type) * sizeof(float);
      if (port.type == EdgeScalar || port.type == EdgeBoolean || port.type == Int32 || port.type == Boolean || port.type == MenuIndex) {
        plane.stride = sizeof(float);
      }
      if (port.type == Utf8) {
        plane.stride = text_stride;
      }
      effect.layout.push_back(plane);
    }
    if (effect.triangles) {
      for (const Port &port : effect.ports) {
        if (!port.output && port.type == Positions && port.id != effect.ports.back().source) {
          SocketPlane indices = {{}, TriangleIndices, AuxiliaryTriangles, 1, 12, 0, 0};
          memcpy(indices.id, port.id.c_str(), port.id.size() + 1);
          effect.layout.push_back(indices);
        }
      }
    }
    if (surface) {
      effect.layout.push_back({"$corners", CornerIndices, SurfaceCorners, 1, 12, 0, 0});
      effect.layout.push_back({"$time", Vec3, Single, 1, 12, 0, 0});
      effect.layout.push_back({"$split", EdgeBoolean, SurfaceEdges, 2, 4, 0, 0});
    }
    if (full || step) {
      effect.layout.push_back(
          {"$simulation", SimulationInfo, Single, 1, sizeof(SimulationSample), 0, 0});
    }
    effect.curve_2d = effect.schema.starts_with("1B\n");
    if (effect.curve_2d) {
      effect.layout.push_back({"$curve", Vec3, 0, 1, 12, 0, 0});
      if (effect.curve_splines) {
        effect.layout.push_back({"$splines", Scalar, SplineSizes, 1, 4, 0, 0});
        effect.layout.push_back({"$radius", Scalar, BezierRadii, 1, 4, 0, 0});
      }
    }
    if (effect.id.empty() || effect.id.size() >= 64) {
      return false;
    }
  }
  p->key = key;
  p->exe = std::move(executable);
  p->dependency = std::move(dependency);
  std::sort(effects.begin(), effects.end(), [](const Effect &a, const Effect &b) {
    return a.id < b.id;
  });
  p->effects = std::move(effects);
  p->timeout = timeout_ms;
  p->max_children = max_children;
  p->worker_memory = size_t(worker_memory_mb) << 20;
  p->budget = uint64_t(budget_mb) << 20;
  std::lock_guard lock(registry_lock);
  return trusted() && registry.emplace(key, p).second;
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
void reject_preview(const Module &module, const Preview sample, const std::string &reason)
{
  std::lock_guard guard(registry_lock);
  if (sample.session && module->preview.session == sample.session &&
      module->preview.tick == sample.tick)
  {
    module->info.preview_ready = false;
    if (module->preview_failure.empty()) {
      module->preview_failure = reason;
    }
  }
}

uint64_t preview_tick(const std::string &key,
                      const uint64_t session,
                      const int object,
                      const int modifier,
                      const std::string &name)
{
  static std::atomic<uint64_t> serial{0};
  const Module p = find_module(key);
  if (!p || !object || !modifier || name.empty()) {
    return 0;
  }
  std::lock_guard guard(registry_lock);
  if (p->retired || p->preview.session != session) {
    return 0;
  }
  if (!session) {
    p->object = object;
    p->modifier = modifier;
    p->node_name = name;
    p->preview = {++serial, 0};
    p->preview_generation = 0;
    p->preview_failure.clear();
    p->node_id = 0;
  }
  if (p->object != object || p->modifier != modifier || p->node_name != name) {
    return 0;
  }
  p->info.preview_ready = false;
  ++p->preview.tick;
  return p->preview.session;
}

Preview preview_for(const Module &p, const int object, const int modifier, const bNode &node)
{
  std::lock_guard guard(registry_lock);
  if (!p->preview.session || p->object != object || p->modifier != modifier ||
      p->node_name != node.name || (p->node_id && p->node_id != node.identifier))
  {
    return {};
  }
  p->node_id = node.identifier;
  return p->preview;
}

void cancel(const std::string &key)
{
  if (auto p = find_module(key)) {
    bool live;
    {
      std::lock_guard guard(registry_lock);
      ++p->epoch;
      live = p->preview.session != 0;
      p->preview = {};
      p->info.preview_ready = false;
#ifdef _WIN32
      p->idle.release();
#endif
    }
#ifdef _WIN32
    /* Revoke before taking the lane. Never wait for Child::on_exit under registry_lock. */
    if (live) {
      std::lock_guard lane(p->lane);
      p->child.reset();
      std::lock_guard guard(p->diagnostics);
      p->info.pid = 0;
    }
#else
    (void)live;
#endif
  }
}
Status status(const std::string &key)
{
  if (auto p = find_module(key)) {
    std::scoped_lock lock(registry_lock, p->diagnostics);
#ifdef _WIN32
    p->info.idle_bytes = p->idle.bytes;
#endif
    return p->info;
  }
  return {};
}
uint64_t budget_bytes(const Module &module)
{
  return module->budget;
}

void host_error(const Module &module, const std::string &effect, const char *reason)
{
  std::lock_guard lock(module->diagnostics);
  module->info.message = effect + " " + reason;
}

std::string binding(const bNode &node, const char *key)
{
  const IDProperty *value = IDP_GetPropertyFromGroup_null(node.prop, key);
  if (!value || value->type != IDP_STRING || value->len < 2 ||
      (value->len > 64 && strcmp(key, "qx_schema") != 0) || value->subtype != IDP_STRING_SUB_UTF8)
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
    const auto it = std::lower_bound(
        p->effects.begin(), p->effects.end(), effect, [](const Effect &e, const std::string &id) {
          return e.id < id;
        });
    if (it != p->effects.end() && it->id == effect && it->compositor == compositor) {
      if (descriptor) {
        *descriptor = &*it;
      }
      program = it->program;
      return p;
    }
  }
  return nullptr;
}
/* Called during native link validation, never during draw or Worker dispatch.
 * Only direct private edges are supported. A native bundle is not a ticket. */
bool valid_private_link(const bNodeLink &link)
{
  const auto endpoint = [](const bNode &node, const bNodeSocket &socket) {
    if (socket.type != SOCK_BUNDLE || !node.is_type("GeometryNodeQXExternal"_ustr)) {
      return false;
    }
    /* Only a matching registered public socket can opt out of the ticket check. */
    const Effect *effect = nullptr;
    bool program;
    const auto module = lookup(
        binding(node, "qx_package"), binding(node, "qx_effect"), program, false, &effect);
    if (module && matches(node, *effect)) {
      for (const Port &port : effect->ports) {
        if (port.id == socket.identifier && port.native_reference == SOCK_BUNDLE) {
          return false;
        }
      }
    }
    return true;
  };
  const bool from = endpoint(*link.fromnode, *link.fromsock);
  const bool to = endpoint(*link.tonode, *link.tosock);
  if (!from && !to) {
    return true;
  }
  if (!from || !to) {
    return false;
  }
  const auto key = binding(*link.fromnode, "qx_package");
  if (key != binding(*link.tonode, "qx_package")) {
    return false;
  }
  const auto resolve = [&](const bNode &node, const bNodeSocket &socket) -> std::string {
    const Effect *effect = nullptr;
    bool program;
    const auto module = lookup(key, binding(node, "qx_effect"), program, false, &effect);
    if (module && matches(node, *effect)) {
      for (const Port &port : effect->ports) {
        if (port.id == socket.identifier) {
          return port.private_type;
        }
      }
    }
    return {};
  };
  const auto type = resolve(*link.fromnode, *link.fromsock);
  return !type.empty() && type == resolve(*link.tonode, *link.tosock);
}

int bezier_point_count(const ID *id, const bool multiple, int &splines)
{
  splines = 0;
  if (!id || id->id_type() != ID_CU_LEGACY || ID_MISSING(id)) {
    return 0;
  }
  const Curve &cu = *id_cast<const Curve *>(id);
  if (!CU_IS_2D(&cu) || cu.editnurb || (!multiple && !cu.nurb.is_single())) {
    return 0;
  }
  constexpr int limit = std::numeric_limits<int>::max() /
                        int(KEYELEM_FLOAT_LEN_BEZTRIPLE * sizeof(float));
  int count = 0;
  for (const Nurb &nu : cu.nurb) {
    if (nu.type != CU_BEZIER || nu.pntsv != 1 || nu.pntsu < 2 || !nu.bezt ||
        nu.pntsu > limit - count || (multiple && nu.pntsu > (1 << 24)) ||
        MEM_allocN_len(nu.bezt) / sizeof(BezTriple) < size_t(nu.pntsu))
    {
      return 0;
    }
    count += nu.pntsu;
    splines++;
  }
  return count;
}

const Nurb *bezier_2d(const ID *id)
{
  int splines;
  return bezier_point_count(id, false, splines) ? id_cast<const Curve *>(id)->nurb.first() :
                                                nullptr;
}

const char *bezier_shape_keys(const ID &id,
                              const int point_count,
                              std::unique_ptr<float[]> &positions,
                              float *radii)
{
  positions.reset();
  const Curve &curve = *id_cast<const Curve *>(&id);
  const Key *key = curve.key;
  if (!key) {
    return nullptr;
  }
  /* BKE uses signed int counts and allocation sizes for legacy curves. Validate
   * all blocks before mixing, including the basis and relative references. */
  constexpr int stride = KEYELEM_FLOAT_LEN_BEZTRIPLE;
  if (!key->refkey || key->block.is_empty() ||
      key->elemsize != int(sizeof(float) * KEYELEM_ELEM_SIZE_CURVE) ||
      point_count > std::numeric_limits<int>::max() / int(stride * sizeof(float)))
  {
    return "Invalid Bezier shape key layout";
  }
  const int elements = BKE_keyblock_curve_element_count(&curve.nurb);
  /* Absolute interpolation uses float element indices. */
  if (key->type == KEY_NORMAL && elements > (1 << std::numeric_limits<float>::digits)) {
    return "Bezier shape key exceeds the absolute interpolation range";
  }
  int blocks = 0;
  bool has_basis = false;
  for (const KeyBlock &block : key->block) {
    if (!block.data || block.totelem != elements) {
      return "Bezier shape keys must match the curve topology";
    }
    if (key->type == KEY_RELATIVE && (block.relative < 0 || block.relative >= key->totkey)) {
      return "Invalid relative Bezier shape key reference";
    }
    has_basis |= &block == key->refkey;
    blocks++;
  }
  if (!has_basis || blocks != key->totkey) {
    return "Invalid Bezier shape key list";
  }

  /* The BKE API takes an Object even for local-space curves. A stack view avoids
   * looking up an owner or importing per-object edit/shape-lock state. With our
   * own output buffer and no obdata destination, BKE only reads the evaluated ID. */
  Object view{};
  view.type = OB_CURVES_LEGACY;
  view.data = const_cast<ID *>(&id);
  const size_t floats = size_t(point_count) * stride;
  positions.reset(new (std::nothrow) float[floats]);
  if (!positions) {
    return "HOST_CPU_CURVE_OOM";
  }
  int evaluated = 0;
  if (!BKE_key_evaluate_object_ex(
          &view, &evaluated, positions.get(), floats * sizeof(float), std::nullopt, nullptr) ||
      evaluated != elements)
  {
    return "Could not evaluate Bezier shape keys";
  }

  /* Discard tilt, radius and padding in place. Slots can overlap during compaction. */
  static_assert(stride >= 11);
  for (int i = 0; i < point_count; i++) {
    const float *src = positions.get() + i * stride;
    for (int j = 0; j < 9; j++) {
      if (!std::isfinite(src[j])) {
        return "Non-finite Bezier shape key coordinates";
      }
    }
    if (radii) {
      radii[i] = src[10];
    }
    std::memmove(positions.get() + i * 9, src, 9 * sizeof(float));
  }
  return nullptr;
}

bool has_curve_gizmo(const bNode &node)
{
  if ((node.custom2 & 3) != 3 || StringRef(node.idname) != "CompositorNodeQXExternal" ||
      node.is_muted() || !trusted())
  {
    return false;
  }
  const Effect *effect = nullptr;
  bool program;
  const auto module = lookup(
      binding(node, "qx_package"), binding(node, "qx_effect"), program, true, &effect);
  return module && effect->curve_2d && matches(node, *effect);
}

bool has_translate_gizmo(const bNode &node, std::string *bindings)
{
  if ((node.custom1 != 1 && !(node.custom2 & 1)) ||
      StringRef(node.idname) != "CompositorNodeQXExternal")
  {
    return false;
  }
  const Effect *descriptor = nullptr;
  bool program;
  const auto module = lookup(
      binding(node, "qx_package"), binding(node, "qx_effect"), program, true, &descriptor);
  if (!module || !matches(node, *descriptor)) {
    return false;
  }
  if (descriptor->translate) {
    if (bindings) {
      bindings[0] = "Image";
      bindings[1] = "X";
      bindings[2] = "Y";
    }
    return true;
  }
  bool found = false;
  for (const auto &port : descriptor->ports) {
    if (port.gizmo) {
      found = true;
      if (bindings) {
        bindings[port.gizmo - 1] = port.id;
      }
    }
  }
  return found;
}

bool current(const Module &module, uint64_t epoch)
{
  return trusted() && !module->retired && module->epoch == epoch;
}

#ifdef _WIN32
/* A Worker cannot supply format strings, control characters or an unbounded length. */
static std::string reply_diagnostic(const Reply &reply)
{
  size_t length = 0;
  for (const unsigned char ch : reply.diagnostic) {
    if (ch < 32 || ch > 126) {
      break;
    }
    ++length;
  }
  return std::string(reply.diagnostic, length);
}

/* A package may specify a tighter deadline. A missing package deadline must not
 * strand an unattended render. Read the host setting once, outside the polling loop. */
static int output_timeout_ms()
{
  static const int limit = []() {
    if (const char *setting = BLI_getenv("QCYCLES_NODE_OUTPUT_TIMEOUT_MS")) {
      const char *end = setting + strlen(setting);
      int value = 0;
      const auto parsed = std::from_chars(setting, end, value);
      if (parsed.ec == std::errc{} && parsed.ptr == end && value > 0) {
        return value;
      }
    }
    return 300000;
  }();
  return limit;
}

static bool canceled(const Module &p, const Batch &b, const uint64_t epoch)
{
  return !current(p, epoch) || ((G.background || b.protected_output) && G.is_break) ||
         (b.is_canceled && b.is_canceled());
}

static std::string exchange_task(const Module &p,
                                 const Batch &b,
                                 Task &task,
                                 Reply &reply,
                                 uint64_t epoch,
                                 Clock::time_point end)
{
  if (canceled(p, b, epoch)) {
    return "CANCELLED";
  }
  if (Clock::now() >= end) {
    return "TIMEOUT";
  }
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
    if (canceled(p, b, epoch)) {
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
  if (canceled(p, b, epoch)) {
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
      const std::string detail = reply_diagnostic(reply);
      if (!detail.empty()) {
        message += " " + detail;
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

Reservation::Reservation() = default;

Reservation::~Reservation()
{
  release();
}

void Reservation::release()
{
  input.reset();
  if (bytes) {
    reserved.fetch_sub(bytes);
  }
  bytes = 0;
}

#ifdef _WIN32
/* Store only numeric inputs and validated outputs. Native attributes, materials and
 * instances always come from this evaluation. The Blender memory cache owns eviction.
 * A worker generation is unique across packages. Its lane serializes access to a slot. */
struct SampleKey final : GenericKey {
  GeometrySample sample;
  uint64_t generation, epoch, count, triangles, input_size, output_size, prefix_size;
  bool sockets;

  uint64_t hash() const override
  {
    return get_default_hash(
        sample.context[0], sample.node, sample.scene, sample.time, generation, epoch);
  }

  bool equal_to(const GenericKey &other) const override
  {
    const auto *key = dynamic_cast<const SampleKey *>(&other);
    if (!key) {
      return false;
    }
    const GeometrySample &s = key->sample;
    return generation == key->generation && epoch == key->epoch && count == key->count &&
           triangles == key->triangles && sockets == key->sockets &&
           input_size == key->input_size && prefix_size == key->prefix_size &&
           output_size == key->output_size && sample.scene == s.scene && sample.time == s.time &&
           sample.node == s.node && sample.context[0] == s.context[0] &&
           sample.context[1] == s.context[1] && !sample.owner.owner_before(s.owner) &&
           !s.owner.owner_before(sample.owner);
  }

  std::unique_ptr<GenericKey> to_storable() const override
  {
    return std::make_unique<SampleKey>(*this);
  }
};

struct GeometryResult final : memory_cache::CachedValue {
  uint64_t size;
  std::unique_ptr<char[]> data;
  std::string warning;

  GeometryResult(const uint64_t size, std::unique_ptr<char[]> data)
      : size(size), data(std::move(data))
  {
  }

  void count_memory(MemoryCounter &memory) const override
  {
    memory.add(sizeof(SampleKey) + sizeof(*this) + size + sizeof(Reply::diagnostic));
  }
};
#endif

static bool admit(const Module &module, const uint64_t bytes, Reservation *lease)
{
  if (bytes > module->budget) {
    return false;
  }
  if (!lease || lease->bytes >= bytes) {
    return true;
  }
  uint64_t limit = UINT64_MAX;
#ifdef _WIN32
  MEMORYSTATUSEX status{};
  status.dwLength = sizeof(status);
  if (!GlobalMemoryStatusEx(&status)) {
    return false;
  }
  /* Keep headroom for Blender, the driver and other processes. A host policy can
   * replace the default shared pool, never the live physical and commit check. */
  limit = status.ullTotalPhys / 2;
  wchar_t setting[32]{};
  const DWORD n = GetEnvironmentVariableW(L"QCYCLES_NODE_STAGING_MB", setting, 32);
  if (n) {
    if (n >= 32 || setting[0] < L'0' || setting[0] > L'9') {
      return false;
    }
    wchar_t *end;
    const uint64_t mb = wcstoull(setting, &end, 10);
    if (*end || !mb || mb > (UINT64_MAX >> 20)) {
      return false;
    }
    limit = mb << 20;
  }
  if (bytes <= limit && bytes > std::min(status.ullAvailPhys, status.ullAvailPageFile) / 2) {
    /* Give active solves priority over old samples. Evict only our own data and do it
     * outside the registry lock, before checking available memory again. */
    memory_cache::remove_if(
        [](const GenericKey &key) { return dynamic_cast<const SampleKey *>(&key) != nullptr; });
    if (!GlobalMemoryStatusEx(&status)) {
      return false;
    }
  }
  std::lock_guard lock(registry_lock);
  /* Claim an idle allocation and its existing charge together. A queued
   * request can own a slot, but cannot lend it to another request. */
  if (!lease->bytes && module->idle.input) {
    if (module->idle.bytes <= bytes) {
      lease->input = std::move(module->idle.input);
      lease->bytes = module->idle.bytes;
      module->idle.bytes = 0;
    }
    else {
      module->idle.release();
    }
  }
  const uint64_t extra = bytes - lease->bytes;
  auto fits_pool = [&]() {
    return bytes <= limit && reserved.load() <= limit - extra &&
           bytes <= std::min(status.ullAvailPhys, status.ullAvailPageFile) / 2;
  };
  if (!fits_pool()) {
    for (auto &[key, package] : registry) {
      package->idle.release();
    }
    if (!GlobalMemoryStatusEx(&status) || !fits_pool()) {
      return false;
    }
  }
#else
  const uint64_t extra = bytes - lease->bytes;
#endif
  reserved.fetch_add(extra);
  lease->bytes = bytes;
  return true;
}

bool reserve_scratch(const Module &module, Reservation &lease, const uint64_t bytes)
{
  return bytes <= UINT64_MAX - lease.bytes && admit(module, lease.bytes + bytes, &lease);
}

Plan::Plan(const Effect &effect) : planes(effect.layout)
{
  if (!effect.ports.empty() && effect.ports.back().component) {
    variable = effect.ports.back().component;
    columns = effect.ports.back().columns;
    output_bytes = sizeof(OutputShape);
  }
  input_bytes = planes.size() * sizeof(SocketPlane);
  inputs.reserve(planes.size());
}

bool Plan::add(uint32_t shape, uint64_t count, bool needed)
{
  const size_t index = inputs.size();
  const bool optional = shape == AuxiliaryVertices || shape == AuxiliaryTriangles ||
                        (variable && shape >= PointData);
  if (index >= planes.size() || (!count && !optional) || count > max_points ||
      (shape == Single && count != 1))
  {
    return false;
  }
  inputs.push_back(nullptr);
  SocketPlane &plane = planes[index];
  plane.shape = shape;
  if (!count || (!needed && plane.access == 2)) {
    plane.access = 0;
    return true;
  }
  private_output |= plane.type == Private && plane.access == 2;
  native_output |= plane.type == Int32 && plane.access == 2;
  plane.count = count;
  uint64_t &size = plane.access == 2 ? output_bytes : input_bytes;
  plane.offset = size;
  if (count > (SIZE_MAX - size) / plane.stride) {
    return false;
  }
  size += count * plane.stride;
  return true;
}

bool Plan::reserve(const Module &module,
                   Reservation &lease,
                   bool gpu,
                   uint64_t scratch_bytes) const
{
  /* Account for private results, readback and padded GPU vectors before allocation. */
  if (planes.size() != inputs.size() || !output_bytes || input_bytes > SIZE_MAX / 4 ||
      output_bytes > SIZE_MAX / 4)
  {
    return false;
  }
  uint64_t size = 2 * (input_bytes + output_bytes);
  if (size > SIZE_MAX - guard_size) {
    return false;
  }
  size += guard_size;
  if (scratch_bytes > SIZE_MAX - size) {
    return false;
  }
  size += scratch_bytes;
  if (gpu) {
    uint64_t upload = 0;
    for (const SocketPlane &plane : planes) {
      if (plane.shape != ImagePlane || !plane.access) {
        continue;
      }
      if (plane.access == 1 && plane.type == Vec3) {
        if (plane.count > (SIZE_MAX - size) / 4) {
          return false;
        }
        size += plane.count * 4;
      }
      /* One reusable RGBA scratch, optional vector padding and half conversion. */
      if (plane.access == 2) {
        upload = std::max(upload, plane.count * (plane.type == Vec3 ? 40 : 24));
      }
    }
    if (upload > SIZE_MAX - size) {
      return false;
    }
    size += upload;
  }
  return admit(module, size, &lease);
}

bool fits_image(const Module &module,
                uint64_t width,
                uint64_t height,
                const Layers *layers,
                Reservation *lease)
{
  /* Reserve input readback + mapping, output mapping + private candidate. On GPU,
   * Float3 occupies four channels until packed. Never multiply unbounded dimensions. */
  if (width && height && width <= max_points / height) {
    const uint64_t count = width * height;
    const uint64_t floats = layers ? layers_shape(count, layers->singles).floats : count * 4;
    const uint64_t padding = layers && !(layers->singles & (1u << 4)) ? count * 4 : 0;
    if (floats && admit(module, floats * 8 + count * 32 + padding + guard_size, lease)) {
      return true;
    }
  }
  std::lock_guard guard(module->diagnostics);
  module->info.message = "BUDGET_EXCEEDED";
  return false;
}

bool fits_mesh(const Module &module, uint64_t count, const MeshSchema &schema, Reservation *lease)
{
  /* Both the host snapshot and its read-only mapping include a selection byte.
   * The reply mapping and its private copy never contain reference columns. */
  const MeshShape shape = mesh_shape(schema);
  const uint64_t element = 8 * (shape.input + shape.output) + 2 -
                           (schema.domain == MeshPoint ? 12 : 0);
  if (!shape.output || !count || count > max_points ||
      (schema.domain == MeshDetail && count != 1) ||
      !admit(module, count * element + sizeof(MeshSchema) + guard_size, lease))
  {
    host_error(module, "MeshBatch", "BUDGET_EXCEEDED");
    return false;
  }
  return true;
}

#ifdef _WIN32
/* Validate exactly the bytes being copied. Read each shared word once, even if
 * a faulty peer is still writing. An all-ones exponent covers NaN and infinity. */
static bool copy_finite(float *dst, const float *src, const size_t count)
{
  size_t i = 0;
#  if defined(_M_X64) || BLI_HAVE_SSE2
  const __m128i exponent = _mm_set1_epi32(0x7f800000);
  __m128i invalid = _mm_setzero_si128();
  for (; i + 4 <= count; i += 4) {
    const __m128i bits = _mm_loadu_si128(reinterpret_cast<const __m128i *>(src + i));
    _mm_storeu_si128(reinterpret_cast<__m128i *>(dst + i), bits);
    invalid = _mm_or_si128(invalid, _mm_cmpeq_epi32(_mm_and_si128(bits, exponent), exponent));
  }
  if (_mm_movemask_epi8(invalid)) {
    return false;
  }
#  endif
  for (; i < count; i++) {
    const float value = src[i];
    if (!std::isfinite(value)) {
      return false;
    }
    dst[i] = value;
  }
  return true;
}

enum class DeviceRetry { None, CPU, NoGPU };

/* Borrow the live request until attempt() returns. No input copy, file or hashing on
 * successful requests. A private ticket or preview session needs a prior process. */
struct FailureCapture {
  const Task *task = nullptr;
  const void *input = nullptr;
  uint64_t input_bytes = 0, output_bytes = 0;
  const void *candidate = nullptr;

  bool save(const Batch &b,
            const std::string &error,
            const OutputShape &shape,
            int timeout_ms) const
  {
    if (!task || !debug_capture() || !task->header.generation || task->release_event ||
        task->session || (b.plan && b.plan->private_epoch))
    {
      return true;
    }
    /* Avoid unbounded accumulation on repeated redraws. Never overwrite a previous dump. */
    static std::atomic<uint64_t> captured_bytes{0};
    static std::atomic<uint32_t> serial{0};
    if (input_bytes > qx_capture::limit || output_bytes > qx_capture::limit) {
      return false;
    }
    wchar_t dir[1024]{}, path[1152]{};
    DWORD len = GetEnvironmentVariableW(L"QCYCLES_NODE_CAPTURE_DIR", dir, 1024);
    if (!len) {
      len = GetTempPathW(1024, dir);
      if (!len || len >= 980 || wcscat_s(dir, L"QCycles Node Captures")) {
        return false;
      }
    }
    if (len >= 1024 || dir[1] != ':' || (dir[2] != L'\\' && dir[2] != L'/')) {
      return false;
    }
    wchar_t root[] = {dir[0], L':', L'\\', 0};
    if (GetDriveTypeW(root) != DRIVE_FIXED ||
        (!CreateDirectoryW(dir, nullptr) && GetLastError() != ERROR_ALREADY_EXISTS))
    {
      return false;
    }
    ULARGE_INTEGER free{};
    if (!GetDiskFreeSpaceExW(dir, &free, nullptr, nullptr) ||
        free.QuadPart < input_bytes + (512ull << 20))
    {
      return false;
    }
    const uint64_t bytes = input_bytes + sizeof(Task) + sizeof(qx_capture::Record);
    const uint32_t n = ++serial;
    if (n > 128 || captured_bytes.fetch_add(bytes) + bytes > (2ull << 30)) {
      return false;
    }
    FILETIME stamp;
    GetSystemTimeAsFileTime(&stamp);
    if (swprintf_s(path, L"%ls\\qx-%08x%08x-%lu-%u.qxcapture", dir,
                   unsigned(stamp.dwHighDateTime), unsigned(stamp.dwLowDateTime),
                   GetCurrentProcessId(), n) < 0)
    {
      return false;
    }
    std::unique_ptr<Task> request(new (std::nothrow) Task(*task));
    if (!request) {
      return false;
    }
    request->input = request->output = request->release_event = 0;
    if (request->header.opcode == FillOutput) {
      request->header.opcode = DescribeOutput;
      request->count = b.count;
    }
    qx_capture::Record record{};
    record.magic = qx_capture::signature;
    record.input_bytes = input_bytes;
    record.output_bytes = output_bytes;
    record.input_digest = qx_capture::fingerprint(input, input_bytes);
    record.frame = b.capture_frame;
    record.timeout_ms = uint32_t(timeout_ms);
    if (task->header.opcode == FillOutput) {
      record.shape = shape;
    }
    if (candidate) {
      record.has_candidate = 1;
      record.digest = qx_capture::fingerprint(candidate, output_bytes);
    }
    memcpy(record.error, error.data(), std::min(error.size(), sizeof(record.error) - 1));
    Handle file;
    file.reset(CreateFileW(path, GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr));
    if (file.h == INVALID_HANDLE_VALUE) {
      file.h = nullptr;
      return false;
    }
    auto write = [&](const void *src, DWORD count) {
      DWORD written;
      return WriteFile(file.h, src, count, &written, nullptr) && written == count;
    };
    if (!write(&record, sizeof(record)) || !write(request.get(), sizeof(Task)) ||
        !write(input, DWORD(input_bytes)))
    {
      file.reset();
      DeleteFileW(path);
      return false;
    }
    fprintf(stderr, "QCycles debug capture: %ls\n", path);
    return true;
  }
};

/* Caller owns the package lane. A failed attempt retires its process and both mappings
 * before the next one may start. Only an explicit error from the GPU batch is retryable. */
static std::string attempt(const Module &p,
                           const Batch &b,
                           Reservation &lease,
                           Candidate &out,
                           const uint64_t epoch,
                           const Clock::time_point end,
                           const bool gpu,
                           const std::string &fallback,
                           DeviceRetry &retry)
{
  FailureCapture capture;
  auto fail = [&](std::string reason) {
    p->child.reset();
    if (retry == DeviceRetry::None && !capture.save(b, reason, out.shape, p->timeout)) {
      fprintf(stderr, "QCycles debug capture skipped (path, storage or session limit)\n");
    }
    {
      std::lock_guard lock(registry_lock);
      if (b.preview.session && b.preview.session == p->preview.session) {
        p->preview_failure = reason;
      }
      p->idle.release();
    }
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
  const uint32_t stride = b.mesh ? shape.output * 4 : 16;
  bool valid;
  if (b.plan) {
    valid = !b.layers && !b.mesh && !b.selection && b.count && b.count <= max_points &&
            (!image || uint64_t(b.width) * b.height == b.count) && b.plan->output_bytes &&
            b.plan->planes.size() <= UINT32_MAX &&
            b.plan->inputs.size() == b.plan->planes.size() && b.plan->input_bytes <= p->budget &&
            b.plan->output_bytes <= p->budget - b.plan->input_bytes;
  }
  else if (b.mesh) {
    valid = !image && b.selection && fits_mesh(p, b.count, *b.mesh);
  }
  else if (image) {
    valid = fits_image(p, b.width, b.height, b.layers) &&
            uint64_t(b.width) * b.height == b.count && (!b.single_color || b.count == 1) &&
            !b.selection;
  }
  else {
    valid = false;
  }
  if (b.layers) {
    valid = valid && image && !b.mesh && b.single_color == (b.layers->singles == all_singles);
  }
  if (!valid || (!b.plan && !b.layers && !b.data) || b.source.size() > max_program ||
      b.effect.size() >= 64)
  {
    return reject("BUDGET_EXCEEDED");
  }
  const uint32_t variable = b.plan ? b.plan->variable : 0;
  if ((variable && gpu) || ((variable && variable != CanvasRGBA) &&
                            !b.validate_geometry))
  {
    return reject("INVALID_VARIABLE_PLAN");
  }
  uint64_t bytes = b.plan ? b.plan->output_bytes : b.count * stride;
  const LayersShape layout = b.layers ? layers_shape(b.count, b.layers->singles) : LayersShape{};
  const uint64_t payload = b.plan   ? b.plan->input_bytes :
                           b.layers ? layout.floats * sizeof(float) :
                           b.mesh   ? (sizeof(MeshSchema) + b.count * shape.input * 4) :
                                      bytes;
  const uint64_t input_bytes = payload + ((image || b.plan) ? 0 : b.count);
  if (input_bytes > lease.bytes || bytes > (lease.bytes - input_bytes) / 2) {
    return reject("BUDGET_EXCEEDED");
  }
  const auto start = Clock::now();
  if (p->child && WaitForSingleObject(p->child->process.h, 0) == WAIT_OBJECT_0) {
    p->child.reset();
  }
  if (b.preview.session) {
    std::lock_guard guard(registry_lock);
    if (p->preview.session != b.preview.session || p->preview.tick != b.preview.tick) {
      return reject("PREVIEW_CANCELLED");
    }
    p->info.preview_ready = false;
    /* A depsgraph update between timer pulses may have already reported a solver error. */
    if (!p->preview_failure.empty()) {
      return p->preview_failure;
    }
    if (p->preview_generation && (!p->child || p->preview_generation != p->child->generation)) {
      return reject("PREVIEW_WORKER_EXIT");
    }
  }
  auto slot = std::move(lease.input);
  const bool hit = slot && p->child && slot->matches(b, input_bytes, epoch, p->child->generation);
  if (!hit) {
    slot.reset(new (std::nothrow) InputSlot());
    if (!slot || !slot->region.create(input_bytes)) {
      return reject("HOST_CPU_OOM");
    }
  }
  Region &input = slot->region;
  Region output;
  out.data.reset(new (std::nothrow) float[bytes / 4]);
  if (!out.data) {
    return reject("HOST_CPU_OOM");
  }
  const auto allocated = Clock::now();
  if (b.plan) {
    const Plan &plan = *b.plan;
    if (b.triangle_count) {
      if (!b.triangles || b.triangle_count > input_bytes / 12) {
        return reject("BAD_TRIANGLES");
      }
      memcpy(static_cast<char *>(input.data) + input_bytes - b.triangle_count * 12,
             b.triangles,
             b.triangle_count * 12);
    }
    memcpy(input.data, plan.planes.data(), plan.planes.size() * sizeof(SocketPlane));
    for (size_t i = 0; i < plan.planes.size(); i++) {
      const SocketPlane &plane = plan.planes[i];
      if (plane.access != 1) {
        continue;
      }
      if (!plan.inputs[i] || !valid_range(plane.offset, plane.count, plane.stride, input_bytes)) {
        return reject("BAD_INPUT_LAYOUT");
      }
      auto *dst = static_cast<float *>(input.data) + plane.offset / 4;
      if (plane.type == Private) {
        Ticket ticket;
        memcpy(&ticket, plan.inputs[i], sizeof(ticket));
        if (!p->child || ticket.generation != p->child->generation || epoch != plan.private_epoch)
        {
          return reject("STALE_RESOURCE");
        }
        memcpy(dst, &ticket, sizeof(ticket));
      }
      else if ((plane.type >= Int32 && plane.type <= ReferenceIndices) || plane.type == TriangleIndices || plane.type == CornerIndices ||
               plane.type == SimulationInfo) {
        memcpy(dst, plan.inputs[i], plane.count * plane.stride);
      }
      else if (!copy_finite(dst, plan.inputs[i], plane.count * plane.stride / 4)) {
        return reject("NON_FINITE_INPUT");
      }
    }
  }
  else if (b.layers) {
    static_assert(sizeof(b.layers->planes) == layer_count * sizeof(const float *));
    for (uint32_t i = 0; i < layer_count; i++) {
      const uint64_t end_float = i + 1 == layer_count ? layout.floats : layout.offsets[i + 1];
      if (!b.layers->planes[i]) {
        return reject("BAD_INPUT_LAYOUT");
      }
      if (!copy_finite(static_cast<float *>(input.data) + layout.offsets[i],
                       b.layers->planes[i],
                       end_float - layout.offsets[i]))
      {
        return reject("NON_FINITE_INPUT");
      }
    }
  }
  else if (b.mesh) {
    memcpy(input.data, b.mesh, sizeof(MeshSchema));
    auto *dst = reinterpret_cast<float *>(static_cast<char *>(input.data) + sizeof(MeshSchema));
    const uint32_t prefix = b.mesh->domain == MeshPoint ? 3 : b.mesh->domain == MeshDetail ? 4 : 0;
    if (prefix) {
      memcpy(dst, b.data, b.count * prefix * sizeof(float));
    }
    if (shape.input > prefix) {
      if (!b.columns) {
        return reject("BAD_INPUT_LAYOUT");
      }
      memcpy(dst + b.count * prefix, b.columns, b.count * (shape.input - prefix) * sizeof(float));
    }
  }
  else {
    memcpy(input.data, b.data, bytes);
  }
  if (!image && !b.plan) {
    memcpy(static_cast<char *>(input.data) + payload, b.selection, b.count);
  }
  /* Called under the registry lock, including on a geometry cache hit. */
  auto recycle_input = [&]() {
    if (WaitForSingleObject(p->child->process.h, 0) == WAIT_TIMEOUT) {
      slot->bytes = input_bytes;
      slot->generation = p->child->generation;
      slot->epoch = epoch;
      slot->count = b.count;
      slot->width = b.width;
      slot->height = b.height;
      slot->flags = b.layers ? b.layers->singles : uint32_t(b.single_color);
      memcpy(slot->effect, b.effect.c_str(), b.effect.size() + 1);
      p->idle.release();
      p->idle.input = std::move(slot);
      p->idle.bytes = input_bytes;
      lease.bytes -= input_bytes;
    }
  };
  /* Time alone cannot identify a solve. Frame callbacks can change the mesh, selection,
   * fields, reference columns, output demand or code even at the same subframe. Compare
   * the complete worker input, including the extra arguments outside its input mapping.
   * Never store shared mappings, private resource tickets or transient preview state. */
  std::shared_ptr<GeometryResult> cached;
  const uint64_t prefix_size = sizeof(b.offset) + b.effect.size() + 1 + b.source.size();
  const uint64_t sample_size = prefix_size + input_bytes + bytes;
  const bool cacheable = !variable && !image && !b.preview.session && !b.sample.owner.expired() &&
                         (!b.plan || (!b.plan->private_output && !b.plan->private_epoch)) &&
                         int64_t(sample_size + sizeof(SampleKey) + sizeof(GeometryResult) +
                                 sizeof(Reply::diagnostic)) <= memory_cache::approximate_size_limit();
  auto sample_key = [&]() {
    SampleKey key;
    key.sample = b.sample;
    key.generation = p->child->generation;
    key.epoch = epoch;
    key.input_size = input_bytes;
    key.count = b.count;
    key.triangles = b.triangle_count;
    key.sockets = b.plan != nullptr;
    key.output_size = bytes;
    key.prefix_size = prefix_size;
    return key;
  };
  if (cacheable && p->child) {
    cached = std::static_pointer_cast<GeometryResult>(memory_cache::lookup(sample_key()));
    const char *data = cached ? cached->data.get() : nullptr;
    /* Explicit viewport updates still execute the worker. Their successful results can seed
     * a subsequent render, even when the renderer uses a separate dependency graph. */
    if (data && b.sample.render && !memcmp(data, b.offset, sizeof(b.offset)) &&
        !memcmp(data + sizeof(b.offset), b.effect.c_str(), b.effect.size() + 1) &&
        !memcmp(data + prefix_size - b.source.size(), b.source.data(), b.source.size()) &&
        !memcmp(data + prefix_size, input.data, input_bytes))
    {
      memcpy(out.data.get(), data + prefix_size + input_bytes, bytes);
      out.epoch = epoch;
      out.warning = cached->warning;
      if (Clock::now() >= end) {
        return "TIMEOUT";
      }
      {
        std::lock_guard lock(registry_lock);
        if (!current(p, epoch) || G.is_break) {
          return "CANCELLED";
        }
        recycle_input();
      }
      std::lock_guard guard(p->diagnostics);
      ++p->info.geometry_hits;
      p->info.message = b.effect + " " + (out.warning.empty() ? "OK" : out.warning);
      return {};
    }
  }
  if (!output.create(bytes + guard_size)) {
    return reject("HOST_CPU_OOM");
  }
  memset(static_cast<uint8_t *>(output.data) + bytes, 0xa5, guard_size);
  memset(output.data, 0xff, bytes); /* Unwritten floats fail finite validation. */
  const auto packed = Clock::now();
  Task task{};
  Reply reply{};
  task.header = {magic, version, Hello, 0, 0, 0};
  {
    std::lock_guard guard(p->diagnostics);
    task.header.request = ++p->info.requests;
    p->info.bytes = input_bytes + bytes;
    p->info.input_maps += !hit;
    p->info.input_hits += hit;
    p->info.output_maps++;
    p->info.input_bytes_total += input_bytes;
    p->info.output_bytes_total += bytes;
    static constexpr const char *domains[] = {
        "Mesh Point", "Mesh Point", "Mesh Face", "Mesh Corner", "Mesh Detail"};
    p->info.shape = variable == NewMesh ? "Mesh" :
                    variable == NewPoints ? "Point Cloud" :
                    variable == NewCurves ? "Curves" :
                    variable == NewInstances ? "Instances" :
                    image ? (b.single_color ? "Single" : "Image") :
                            domains[b.mesh ? b.mesh->domain : 0];
    p->info.width = b.width;
    p->info.height = b.height;
    p->info.gpu_staging = b.gpu_staging;
    p->info.backend = gpu ? "GPU" : "CPU";
    p->info.fallback = fallback;
    p->info.message = b.effect + " RUNNING";
  }
  if (!p->child) {
    p->child = std::make_unique<Child>(p->idle);
    if (!p->child->launch(p->exe, p->dependency, p->max_children, p->worker_memory)) {
      return fail("LAUNCH_FAILED");
    }
    p->child->generation = ++generations;
    {
      std::lock_guard guard(p->diagnostics);
      p->info.pid = p->child->pid;
      p->info.generation = p->child->generation;
    }
    const std::string err = exchange_task(p, b, task, reply, epoch, end);
    if (!err.empty() || reply.bytes || reply.count || reply.offset || reply.stride ||
        reply.format || reply.access)
    {
      return fail(err.empty() ? "BAD_HELLO" : err);
    }
  }
  task.header.opcode = variable ? DescribeOutput : b.plan   ? (gpu ? SocketBatchGPU : SocketBatch) :
                       b.layers ? (gpu ? LayersBatchGPU : LayersBatch) :
                       b.mesh   ? MeshBatch :
                                  (gpu ? ColorBatchGPU : ColorBatch);
  task.header.reserved = b.mesh ? b.mesh->domain : b.width;
  task.reserved = b.mesh ? shape.input : b.height;
  if (b.plan && b.plan->private_output) {
    auto resources = std::make_shared<ResourceLease>();
    resources->owner = p;
    resources->event.reset(CreateEventW(nullptr, TRUE, FALSE, nullptr));
    HANDLE remote = nullptr;
    if (!resources->event.h || !DuplicateHandle(GetCurrentProcess(),
                                                resources->event.h,
                                                p->child->process.h,
                                                &remote,
                                                SYNCHRONIZE,
                                                FALSE,
                                                0))
    {
      return fail("RESOURCE_EVENT_FAILED");
    }
    task.release_event = uint64_t(uintptr_t(remote));
    out.resources = std::move(resources);
  }
  task.input = p->child->grant(input, FILE_MAP_READ);
  task.output = p->child->grant(output, FILE_MAP_WRITE);
  if (!task.input || !task.output) {
    return fail("MAPPING_FAILED");
  }
  task.session = b.preview.session;
  task.tick = b.preview.tick;
  task.triangles = b.triangle_count;
  task.count = b.count;
  task.column = b.plan   ? uint32_t(b.plan->planes.size()) :
                b.layers ? b.layers->singles :
                b.mesh   ? shape.output :
                           uint32_t(b.single_color);
  task.source_size = uint32_t(b.source.size());
  memcpy(task.source, b.source.data(), b.source.size());
  memcpy(task.effect, b.effect.c_str(), b.effect.size() + 1);
  memcpy(task.offset, b.offset, sizeof(task.offset));
  if (debug_capture()) {
    capture = {&task, input.data, input_bytes, bytes};
  }
  std::string err = exchange_task(p, b, task, reply, epoch, end);
  if (err.empty() && variable) {
    if (reply.offset || reply.bytes != sizeof(OutputShape) || reply.count != 1 ||
        reply.stride != sizeof(OutputShape) || reply.format != variable || reply.access != 2 ||
        !std::all_of(static_cast<uint8_t *>(output.data) + bytes,
                     static_cast<uint8_t *>(output.data) + bytes + guard_size,
                     [](uint8_t v) { return v == 0xa5; }))
    {
      return fail("BAD_DECLARATION");
    }
    memcpy(&out.shape, output.data, sizeof(out.shape));
    const OutputShape &s = out.shape;
    const uint64_t n[] = {s.points, s.edges, s.faces, s.corners};
    if (s.kind != variable || s.reserved) {
      return fail("BAD_OUTPUT_TYPE");
    }
    if (variable == CanvasRGBA) {
      const uint32_t limit = b.gpu_staging ? 8192 : 32768;
      if (!s.points || !s.edges || s.points > limit || s.edges > limit ||
          std::abs(int64_t(int32_t(s.faces))) > 16777216 ||
          std::abs(int64_t(int32_t(s.corners))) > 16777216)
      {
        return fail("BAD_IMAGE_DOMAIN");
      }
      bytes = 16 * n[0] * n[1];
    }
    else {
      if (*std::max_element(n, n + 4) >= max_points ||
          ((variable == NewPoints || variable == NewInstances) && (n[1] || n[2] || n[3])) ||
          (variable == NewCurves &&
           (n[3] || n[1] > n[0] || (!n[1] && n[0]) ||
            (n[2] && std::none_of(b.plan->columns.begin(), b.plan->columns.end(),
                                 [](const AttributeColumn &col) { return col.domain == KnotData; })))) ||
          (variable == NewMesh && ((n[1] && n[0] < 2) ||
           (n[2] && (n[0] < 3 || n[1] < 3 || n[3] < 3 * n[2])) || (!n[2] && n[3]))))
      {
        return fail("BAD_GEOMETRY_COUNTS");
      }
      /* Each count is < INT_MAX, at most 32 columns, max stride 12. */
      bytes = n[0] * 12 + (variable == NewMesh ? 8 * (n[1] + n[3]) + 4 * (n[2] + 1) : 0);
      if (variable == NewCurves) {
        bytes += 4 * (2 * n[1] + 1);
      }
      if (variable == NewInstances) {
        bytes = 68 * n[0];
      }
      for (const AttributeColumn &col : b.plan->columns) {
        const uint32_t index = col.domain == KnotData ? 2 :
                               col.domain == CurveData ? 1 :
                               col.domain == InstanceData ? 0 : col.domain - PointData;
        bytes += n[index] * (col.type == Vec3 ? 12 : 4);
      }
    }
    if (bytes > p->budget || !admit(p, lease.bytes + 6 * bytes + guard_size, &lease)) {
      return fail("OUTPUT_BUDGET_EXCEEDED");
    }
    output.close();
    out.data.reset(new (std::nothrow) float[std::max<uint64_t>(1, bytes / 4)]);
    if (!out.data || !output.create(bytes + guard_size)) {
      return fail("HOST_CPU_OOM");
    }
    memset(output.data, 0xff, bytes);
    memset(static_cast<uint8_t *>(output.data) + bytes, 0xa5, guard_size);
    task.input = 0;
    task.output = p->child->grant(output, FILE_MAP_WRITE);
    task.header.opcode = FillOutput;
    task.count = bytes;
    if (!task.output) {
      return fail("MAPPING_FAILED");
    }
    {
      std::lock_guard guard(p->diagnostics);
      p->info.bytes += bytes;
      p->info.output_maps++;
      p->info.output_bytes_total += bytes;
      if (variable == CanvasRGBA) {
        p->info.width = s.points;
        p->info.height = s.edges;
      }
    }
    const std::string description = reply_diagnostic(reply);
    if (description.starts_with("WARNING ") && description.size() > 8) {
      out.warning = description;
    }
    reply = {};
    capture.output_bytes = bytes;
    err = exchange_task(p, b, task, reply, epoch, end);
  }
  if (!err.empty()) {
    if (gpu && (err == "GPU_OOM" || err == "UNSUPPORTED")) {
      if (reply.offset || reply.bytes || reply.count || reply.stride || reply.format ||
          reply.access)
      {
        return fail("BAD_GPU_ERROR_LAYOUT");
      }
      for (size_t i = 0; i < guard_size; i++) {
        if (static_cast<const uint8_t *>(output.data)[bytes + i] != 0xa5) {
          return fail("OUTPUT_OVERRUN");
        }
      }
      /* A plain Unsupported can be specific to one input. Never cache it,
       * a transient OOM, or any unvalidated diagnostic. */
      constexpr char unavailable[] = "GPU_UNAVAILABLE";
      retry = (reply.status == Unsupported &&
               memcmp(reply.diagnostic, unavailable, sizeof(unavailable)) == 0) ?
                  DeviceRetry::NoGPU :
                  DeviceRetry::CPU;
    }
    return fail(err);
  }
  const auto replied = Clock::now();
  const uint32_t format = b.plan   ? SocketPlanes :
                          b.layers ? LayersRGBA | (b.layers->singles << 8) :
                          b.mesh   ? MeshColumns :
                                     (b.single_color ? SingleRGBA : ImageRGBA);
  if (!valid_range(reply.offset, reply.count, reply.stride, bytes) || reply.offset ||
      reply.bytes != bytes || reply.count != (b.plan ? bytes / 4 : b.count) ||
      reply.stride != (b.plan ? 4 : stride) || reply.format != format || reply.access != 2)
  {
    return fail("BAD_OUTPUT_LAYOUT");
  }
  /* Never validate mutable worker storage and then read it again. Copy tickets
   * once into the candidate. Numeric outputs retain the SIMD finite check. */
  bool finite = true;
  if (variable && variable != CanvasRGBA) {
    /* Topology and typed attributes are validated from this immutable snapshot
     * by the native geometry operation, before creating any output. */
    memcpy(out.data.get(), output.data, bytes);
  }
  else if (out.resources || (b.plan && b.plan->native_output)) {
    uint64_t total = 0;
    for (size_t i = 0; i < b.plan->planes.size(); i++) {
      const auto &plane = b.plan->planes[i];
      if (plane.access != 2) {
        continue;
      }
      const auto *src = static_cast<const float *>(output.data) + plane.offset / 4;
      auto *dst = out.data.get() + plane.offset / 4;
      if (plane.type == Int32) {
        /* Ordinals are checked against the host's input table before publication.
         * Their bit patterns are not floating-point samples. */
        memcpy(dst, src, plane.count * plane.stride);
        continue;
      }
      if (plane.type != Private) {
        finite &= copy_finite(dst, src, plane.count * plane.stride / 4);
        continue;
      }
      Ticket ticket;
      memcpy(&ticket, src, sizeof(ticket));
      if (ticket.generation != task.header.generation || ticket.request != task.header.request ||
          ticket.plane != i || !ticket.bytes)
      {
        return fail("BAD_RESOURCE_TICKET");
      }
      if (ticket.bytes > p->worker_memory - total) {
        return fail("RESOURCE_BUDGET_EXCEEDED");
      }
      total += ticket.bytes;
      memcpy(dst, &ticket, sizeof(ticket));
    }
    /* Package lane serializes additions. Retiring evaluations only subtract. */
    if (out.resources) {
      if (p->live_bytes.load() > p->worker_memory - total) {
        return fail("RESOURCE_BUDGET_EXCEEDED");
      }
      p->live_bytes.fetch_add(total);
      out.resources->bytes = total;
    }
  }
  else {
    finite = copy_finite(out.data.get(), static_cast<const float *>(output.data), bytes / 4);
  }
  for (size_t i = 0; i < guard_size; i++) {
    if (static_cast<const uint8_t *>(output.data)[bytes + i] != 0xa5) {
      return fail("OUTPUT_OVERRUN");
    }
  }
  if (!finite) {
    return fail("NON_FINITE");
  }
  if (canceled(p, b, epoch)) {
    return fail("CANCELLED");
  }
  if (Clock::now() >= end) {
    return fail("TIMEOUT");
  }
  out.epoch = epoch;
  if (variable && variable != CanvasRGBA) {
    capture.candidate = out.data.get();
    if (const std::string reason = b.validate_geometry(out.shape, out.data.get()); !reason.empty()) {
      return fail(reason);
    }
    if (canceled(p, b, epoch)) {
      return fail("CANCELLED");
    }
    if (Clock::now() >= end) {
      return fail("TIMEOUT");
    }
  }
  const auto checked = Clock::now();
  const std::string detail = reply_diagnostic(reply);
  if (detail.starts_with("WARNING ") && detail.size() > 8) {
    if (out.warning.empty()) {
      out.warning = detail;
    }
    else if (out.warning != detail) {
      out.warning += " / " + detail.substr(8);
    }
  }
  if (cacheable) {
    /* Only admit a slot after validating the reply. An allocation failure is a cache miss. */
    if (!cached) {
      MEMORYSTATUSEX memory{};
      memory.dwLength = sizeof(memory);
      if (GlobalMemoryStatusEx(&memory) &&
          sample_size <= std::min(memory.ullAvailPhys, memory.ullAvailPageFile) / 2)
      {
        std::unique_ptr<char[]> data(new (std::nothrow) char[sample_size]);
        if (data) {
          cached = std::static_pointer_cast<GeometryResult>(
              memory_cache::get_base(sample_key(), [&]() {
                return std::make_unique<GeometryResult>(sample_size, std::move(data));
              }));
        }
      }
    }
    if (cached && cached.use_count() > 1) {
      char *data = cached->data.get();
      memcpy(data, b.offset, sizeof(b.offset));
      memcpy(data + sizeof(b.offset), b.effect.c_str(), b.effect.size() + 1);
      memcpy(data + prefix_size - b.source.size(), b.source.data(), b.source.size());
      memcpy(data + prefix_size, input.data, input_bytes);
      memcpy(data + prefix_size + input_bytes, out.data.get(), bytes);
      cached->warning = out.warning;
    }
  }
  {
    std::lock_guard lock(registry_lock);
    if (!current(p, epoch)) {
      return "CANCELLED";
    }
    if (b.preview.session) {
      if (p->preview.session != b.preview.session || p->preview.tick != b.preview.tick) {
        return "PREVIEW_CANCELLED";
      }
      p->preview_generation = p->child->generation;
      p->info.preview_ready = true;
    }
    recycle_input();
  }
  std::lock_guard guard(p->diagnostics);
  using Ns = std::chrono::nanoseconds;
  p->info.allocation_ns += std::chrono::duration_cast<Ns>(allocated - start).count();
  p->info.packing_ns += std::chrono::duration_cast<Ns>(packed - allocated).count();
  p->info.exchange_ns += std::chrono::duration_cast<Ns>(replied - packed).count();
  p->info.validation_ns += std::chrono::duration_cast<Ns>(checked - replied).count();
  p->info.compilations = reply.compilations;
  /* Attach a warning to this request, never to another instance of the same effect.
   * Only a validated successful reply may keep its output and report a warning. */
  if (!out.warning.empty()) {
    p->info.message = b.effect + " " + out.warning;
  }
  else {
    p->info.message = b.effect + " OK";
    if (b.preview.session) {
      p->info.message += detail;
    }
  }
  return {};
}
#endif

std::string run(const Module &p, const Batch &b, Reservation &lease, Candidate &out)
{
#ifndef _WIN32
  return "UNSUPPORTED_PLATFORM";
#else
  int timeout = p->timeout;
  if (G.background || b.protected_output) {
    timeout = timeout ? std::min(timeout, output_timeout_ms()) : output_timeout_ms();
  }
  const auto end = timeout ? Clock::now() + std::chrono::milliseconds(timeout) :
                             Clock::time_point::max();
  const uint64_t epoch = p->epoch;
  std::unique_lock lock(p->lane, std::defer_lock);
  while (!lock.try_lock_for(std::chrono::milliseconds(10))) {
    if (canceled(p, b, epoch)) {
      return "CANCELLED";
    }
    if (Clock::now() >= end) {
      return "QUEUE_TIMEOUT";
    }
  }
  if (canceled(p, b, epoch)) {
    return "CANCELLED";
  }
  if (Clock::now() >= end) {
    return "QUEUE_TIMEOUT";
  }
  DeviceRetry retry = DeviceRetry::None;
  if (b.compute == Compute::PreferGPU && p->optional_gpu_unavailable) {
    return attempt(p, b, lease, out, epoch, end, false, "GPU_UNAVAILABLE", retry);
  }
  const std::string error = attempt(
      p, b, lease, out, epoch, end, b.compute != Compute::CPU, {}, retry);
  if (b.compute != Compute::PreferGPU || retry == DeviceRetry::None) {
    return error;
  }
  /* Never extend the original deadline or capture a new cancellation token on retry. */
  if (canceled(p, b, epoch)) {
    return "CANCELLED";
  }
  if (Clock::now() >= end) {
    return "TIMEOUT";
  }
  out.data.reset();
  const bool unavailable = retry == DeviceRetry::NoGPU;
  const std::string result = attempt(
      p, b, lease, out, epoch, end, false, unavailable ? "GPU_UNAVAILABLE" : error, retry);
  if (result.empty() && unavailable) {
    p->optional_gpu_unavailable = true;
  }
  return result;
#endif
}

static std::mutex evaluations_lock;
static std::map<const void *, Evaluation *> evaluations;
Evaluation::Evaluation(const void *call) : call_(call)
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
      if (failed && !previous_->failed) {
        previous_->error = std::move(error);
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

void Evaluation::retain(const std::shared_ptr<ResourceLease> &resources)
{
  std::lock_guard lock(evaluations_lock);
  resources_.push_back(resources);
}

void Evaluation::fail(const void *call, std::string reason)
{
  std::lock_guard lock(evaluations_lock);
  auto it = evaluations.find(call);
  if (it != evaluations.end() && !it->second->failed) {
    it->second->error = std::move(reason);
    it->second->failed = true;
  }
}

void Evaluation::warn(const void *call, std::string message)
{
  std::lock_guard lock(evaluations_lock);
  auto it = evaluations.find(call);
  if (it != evaluations.end()) {
    it->second->warnings.push_back(std::move(message));
  }
}

struct Inspection : Usage {
  bool scene_time = false;
  bool transient = false;
};

static void inspect(const bNodeTree &tree, Inspection &flags, std::set<const bNodeTree *> &visited)
{
  tree.ensure_topology_cache();
  if (!tree.group_nodes().is_empty() && !visited.insert(&tree).second) {
    return;
  }
  const auto bridge = tree.type == NTREE_COMPOSIT ? "CompositorNodeQXExternal"_ustr :
                                                   "GeometryNodeQXExternal"_ustr;
  /* Blender routes muted nodes through their internal links without executing the worker.
   * A bypassed extension must not block native operations such as applying a modifier. */
  for (const bNode *node : tree.nodes_by_type(bridge)) {
    /* Geometry workers have no implicit side effects. An unlinked output cannot
     * feed a viewer, bake or group output. Keep linked and nested paths conservative. */
    if (tree.type == NTREE_GEOMETRY &&
        std::ranges::none_of(node->output_sockets(), [](const bNodeSocket *socket) {
          return socket->is_directly_linked();
        }))
    {
      continue;
    }
    if (!node->is_muted()) {
      flags.external = true;
      if (node->custom2 & 1) {
        const std::string schema = binding(*node, "qx_schema");
        flags.scene_time |= schema.starts_with("1F\n") || schema.starts_with("1D\n");
        flags.transient |= schema.starts_with("1P\n") || schema.starts_with("1T\n") ||
                           schema.starts_with("1S\n") ||
                           schema.find(" NodeSocketBundle#") != std::string::npos;
      }
    }
  }
  flags.stateful |= !tree.nodes_by_type("GeometryNodeSimulationOutput"_ustr).is_empty();
  for (const bNode *node : tree.group_nodes()) {
    if (node->id && !node->is_muted()) {
      inspect(*reinterpret_cast<const bNodeTree *>(node->id), flags, visited);
    }
  }
}
static Inspection inspect_tree(const bNodeTree &tree)
{
  Inspection flags;
  std::set<const bNodeTree *> visited;
  inspect(tree, flags, visited);
  return flags;
}

Usage usage(const bNodeTree &tree)
{
  return inspect_tree(tree);
}
bool uses_scene_time(const bNodeTree &tree)
{
  return inspect_tree(tree).scene_time;
}
Usage usage(const bNodeTree &tree, bool &r_transient)
{
  const Inspection flags = inspect_tree(tree);
  r_transient = flags.transient;
  return flags;
}
bool has_preview(const int object)
{
  std::lock_guard lock(registry_lock);
  for (const auto &item : registry) {
    if (item.second->preview.session && item.second->object == object) {
      return true;
    }
  }
  return false;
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
