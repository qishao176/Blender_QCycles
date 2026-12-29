/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Local Windows x64 tool. No Blender, plug-in DLLs or Python in this process. */
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <memory>
#include <stdexcept>
#include <string>
#include "QX_capture.hh"

using namespace qx_wire;
namespace fs = std::filesystem;
using qx_capture::Record;
static_assert(sizeof(void *) == 8);

static void require(bool ok, const char *message)
{
  if (!ok) throw std::runtime_error(message);
}

struct Handle {
  HANDLE value = nullptr;
  Handle() = default;
  Handle(const Handle &) = delete;
  ~Handle()
  {
    if (value && value != INVALID_HANDLE_VALUE) CloseHandle(value);
  }
};

struct Section {
  Handle file;
  void *data = nullptr;
  explicit Section(uint64_t bytes)
  {
    require(bytes && bytes <= qx_capture::limit + guard_size, "section size");
    file.value = CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE, 0, DWORD(bytes), nullptr);
    require(file.value != nullptr, "create section");
    data = MapViewOfFile(file.value, FILE_MAP_WRITE, 0, 0, SIZE_T(bytes));
    require(data != nullptr, "map section");
  }
  ~Section() { UnmapViewOfFile(data); }
};

static HANDLE grant(HANDLE from, DWORD rights, HANDLE process, BOOL inherit)
{
  HANDLE target = nullptr;
  require(DuplicateHandle(GetCurrentProcess(), from, process, &target, rights, inherit, 0) != FALSE,
          "duplicate section or event");
  return target;
}

struct Process {
  Section request{sizeof(Task)}, reply{sizeof(Reply)};
  Handle process, ready, done, job;
  ULONGLONG deadline;

  Process(const fs::path &exe, const fs::path &dependency, uint32_t timeout_ms)
  {
    require(exe.extension() == L".exe" && fs::is_regular_file(exe), "supply a trusted worker.exe");
    job.value = CreateJobObjectW(nullptr, nullptr);
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE |
                                               JOB_OBJECT_LIMIT_ACTIVE_PROCESS | JOB_OBJECT_LIMIT_JOB_MEMORY;
    limits.BasicLimitInformation.ActiveProcessLimit = 1;
    limits.JobMemoryLimit = 1024ull << 20;
    require(job.value && SetInformationJobObject(job.value, JobObjectExtendedLimitInformation,
                                                  &limits, sizeof(limits)), "create worker job");
    ready.value = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    done.value = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    Handle inherited[4];
    const HANDLE values[] = {request.file.value, reply.file.value, ready.value, done.value};
    const DWORD rights[] = {FILE_MAP_READ, FILE_MAP_WRITE, SYNCHRONIZE, EVENT_MODIFY_STATE};
    HANDLE allow[4];
    std::wstring args = L"\"" + exe.wstring() + L"\"";
    for (int i = 0; i < 4; i++) {
      allow[i] = inherited[i].value = grant(values[i], rights[i], GetCurrentProcess(), TRUE);
      args += L" " + std::to_wstring(uintptr_t(allow[i]));
    }
    if (!dependency.empty()) {
      require(fs::is_regular_file(dependency) || fs::is_directory(dependency), "missing dependency");
      args += L" \"" + dependency.wstring() + L"\"";
    }
    SIZE_T bytes = 0;
    InitializeProcThreadAttributeList(nullptr, 1, 0, &bytes);
    auto memory = std::make_unique<unsigned char[]>(bytes);
    STARTUPINFOEXW startup{};
    startup.StartupInfo.cb = sizeof(startup);
    startup.lpAttributeList = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(memory.get());
    require(InitializeProcThreadAttributeList(startup.lpAttributeList, 1, 0, &bytes) != FALSE,
            "initialize handle list");
    PROCESS_INFORMATION pi{};
    const bool created =
        UpdateProcThreadAttribute(startup.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                  allow, sizeof(allow), nullptr, nullptr) &&
        CreateProcessW(exe.c_str(), args.data(), nullptr, nullptr, TRUE,
                       CREATE_NO_WINDOW | CREATE_SUSPENDED | EXTENDED_STARTUPINFO_PRESENT, nullptr,
                       exe.parent_path().c_str(), &startup.StartupInfo, &pi);
    DeleteProcThreadAttributeList(startup.lpAttributeList);
    require(created, "launch worker");
    process.value = pi.hProcess;
    Handle thread;
    thread.value = pi.hThread;
    deadline = GetTickCount64() + std::min(timeout_ms ? timeout_ms : 30000u, 60000u);
    if (!AssignProcessToJobObject(job.value, process.value) || ResumeThread(thread.value) == DWORD(-1)) {
      TerminateProcess(process.value, 1);
      throw std::runtime_error("isolate worker");
    }
  }

  std::string call(Task &t, Section *input, Section *output, Reply &r)
  {
    t.input = input ? uintptr_t(grant(input->file.value, FILE_MAP_READ, process.value, FALSE)) : 0;
    t.output = output ? uintptr_t(grant(output->file.value, FILE_MAP_WRITE, process.value, FALSE)) : 0;
    memcpy(request.data, &t, sizeof(t));
    memset(reply.data, 0, sizeof(r));
    require(SetEvent(ready.value) != FALSE, "signal worker");
    HANDLE waits[] = {process.value, done.value};
    const ULONGLONG now = GetTickCount64();
    const DWORD state = WaitForMultipleObjects(2, waits, FALSE, now < deadline ? DWORD(deadline - now) : 0);
    if (state == WAIT_TIMEOUT) return "TIMEOUT";
    if (state == WAIT_OBJECT_0) {
      DWORD code;
      require(GetExitCodeProcess(process.value, &code) != FALSE, "worker exit");
      return "WORKER_EXIT " + std::to_string(code);
    }
    require(state == WAIT_OBJECT_0 + 1, "wait failed");
    memcpy(&r, reply.data, sizeof(r));
    if (memcmp(&r.header, &t.header, sizeof(Header)) || memcmp(r.package, t.package, sizeof(r.package))) {
      return "BAD_HEADER_OR_GENERATION";
    }
    const char *errors[] = {"", "CPU_OOM", "GPU_OOM", "INVALID_PROGRAM", "UNSUPPORTED",
                            "COMPUTATION_FAILED", "MAPPING_FAILED"};
    if (r.status > MappingFailed) return "BAD_STATUS";
    std::string result = errors[r.status];
    if (r.status == InvalidProgram || r.status == ComputationFailed) {
      for (unsigned char ch : r.diagnostic) {
        if (ch < 32 || ch > 126) break;
        if (result == errors[r.status]) result += ' ';
        result += char(ch);
      }
    }
    return result;
  }
};

static bool guarded(const Section &s, uint64_t size)
{
  const auto *guard = static_cast<const uint8_t *>(s.data) + size;
  return std::all_of(guard, guard + guard_size, [](uint8_t byte) { return byte == 0xa5; });
}

static std::string replay(Process &worker, Task &t, Section &input, const Record &record)
{
  Task hello{};
  hello.header = t.header;
  hello.header.opcode = Hello;
  hello.header.reserved = 0;
  memcpy(hello.package, t.package, sizeof(t.package));
  Reply r{};
  require(worker.call(hello, nullptr, nullptr, r).empty() && !r.bytes && !r.count && !r.access &&
          !r.stride && !r.offset && !r.format, "worker Hello failed");
  const bool variable = t.header.opcode == DescribeOutput;
  if (variable) {
    Section description(sizeof(OutputShape) + guard_size);
    memset(description.data, 0xff, sizeof(OutputShape));
    memset(static_cast<uint8_t *>(description.data) + sizeof(OutputShape), 0xa5, guard_size);
    auto error = worker.call(t, &input, &description, r);
    if (!error.empty()) return error;
    OutputShape shape;
    memcpy(&shape, description.data, sizeof(shape));
    if (r.offset || r.bytes != sizeof(shape) || r.count != 1 || r.access != 2 ||
        r.stride != sizeof(shape) || r.format != shape.kind || !guarded(description, sizeof(shape))) {
      return "BAD_DECLARATION";
    }
    if (!record.shape.kind) {
      printf("DescribeOutput kind=%u points=%u edges=%u faces=%u corners=%u\n",
             shape.kind, shape.points, shape.edges, shape.faces, shape.corners);
      return "HOST_VALIDATION_REQUIRED";
    }
    require(!memcmp(&shape, &record.shape, sizeof(shape)), "output declaration changed");
    t.header.opcode = FillOutput;
    t.count = record.output_bytes;
  }
  const uint64_t size = record.output_bytes;
  Section out(size + guard_size);
  memset(out.data, 0xff, size);
  memset(static_cast<uint8_t *>(out.data) + size, 0xa5, guard_size);
  auto error = worker.call(t, variable ? nullptr : &input, &out, r);
  if (!error.empty()) return error;
  const bool socket = variable || t.header.opcode == SocketBatch || t.header.opcode == SocketBatchGPU;
  const bool mesh = t.header.opcode == MeshBatch;
  const bool layers = t.header.opcode == LayersBatch || t.header.opcode == LayersBatchGPU;
  const uint32_t format = socket ? SocketPlanes : mesh ? MeshColumns :
                          layers ? LayersRGBA | (t.column << 8) : t.column ? SingleRGBA : ImageRGBA;
  const uint32_t stride = socket ? 4 : mesh ? 4 * t.column : 16;
  if (r.bytes != size || r.count != (socket ? size / 4 : t.count) || r.stride != stride ||
      r.offset || r.access != 2 || r.format != format) return "BAD_OUTPUT_LAYOUT";
  if (!guarded(out, size)) return "OUTPUT_OVERRUN";
  if (record.has_candidate) {
    return record.digest == qx_capture::fingerprint(out.data, size) ?
               "SAME_CANDIDATE" : "CHANGED_CANDIDATE";
  }
  return "WORKER_OK";
}

static bool printable(const char *text, size_t size)
{
  for (size_t i = 0; i < size; i++) {
    const unsigned char ch = text[i];
    if (!ch) return i != 0;
    if (ch < 32 || ch > 126) return false;
  }
  return false;
}

int wmain(int argc, wchar_t **argv)
try {
  require(argc >= 2 && argc <= 4, "Usage: qx_replay.exe file.qxcapture [worker.exe [dependency]]");
  Handle file;
  file.value = CreateFileW(argv[1], GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, 0, nullptr);
  LARGE_INTEGER length;
  require(file.value != INVALID_HANDLE_VALUE && GetFileSizeEx(file.value, &length), "open capture");
  auto read = [&](void *data, DWORD size) {
    DWORD n;
    require(ReadFile(file.value, data, size, &n, nullptr) && n == size, "truncated record");
  };
  Record record;
  Task t;
  read(&record, sizeof(record));
  read(&t, sizeof(t));
  const uint32_t op = t.header.opcode;
  require(record.magic == qx_capture::signature && record.input_bytes &&
          record.input_bytes <= qx_capture::limit && record.output_bytes <= qx_capture::limit &&
          uint64_t(length.QuadPart) == sizeof(t) + sizeof(record) + record.input_bytes &&
          std::isfinite(record.frame) && record.has_candidate <= 1 &&
          printable(record.error, sizeof(record.error)) && printable(t.package, sizeof(t.package)) &&
          printable(t.effect, sizeof(t.effect)) && !t.input && !t.output && !t.release_event &&
          !t.session && t.header.signature == magic && t.header.protocol == version &&
          t.header.generation && t.header.request && op >= ColorBatch && op <= DescribeOutput &&
          t.count && t.count <= max_points && t.source_size <= max_program, "invalid capture");
  Section input(record.input_bytes);
  read(input.data, DWORD(record.input_bytes));
  require(record.input_digest == qx_capture::fingerprint(input.data, record.input_bytes), "damaged input");
  if (op == SocketBatch || op == SocketBatchGPU || op == DescribeOutput) {
    require(t.column && t.column <= record.input_bytes / sizeof(SocketPlane), "bad plane count");
    const auto *table = static_cast<const SocketPlane *>(input.data);
    for (uint32_t i = 0; i < t.column; i++) {
      const auto &p = table[i];
      require(p.access <= 2 && p.type != Private && memchr(p.id, 0, sizeof(p.id)) &&
              (!p.access || valid_range(p.offset, p.count, p.stride,
                                        p.access == 1 ? record.input_bytes : record.output_bytes)),
              "bad socket plane");
    }
  }
  printf("package=%s effect=%s frame=%.17g opcode=%u request=%llu input=%llu output=%llu error=%s\n",
         t.package, t.effect, record.frame, op, t.header.request, record.input_bytes,
         record.output_bytes, record.error);
  if (argc == 2) return 0;
  Process worker(fs::absolute(argv[2]), argc == 4 ? fs::absolute(argv[3]) : fs::path{},
                 record.timeout_ms);
  const std::string result = replay(worker, t, input, record);
  printf("replay=%s\n", result.c_str());
  if (result == "SAME_CANDIDATE") return 3;
  return result == record.error ? 0 : 1;
}
catch (const std::exception &error) {
  fprintf(stderr, "Replay error: %s\n", error.what());
  return 2;
}
