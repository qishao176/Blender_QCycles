// SPDX-License-Identifier: GPL-2.0-or-later
// QCycles example_worker.hh, NOMINMAX is provided by the build.
#define WIN32_LEAN_AND_MEAN

#include "QX_wire.hh"
#include <algorithm>
#include <cmath>
#include <cstring>
#include <cwchar>
#include <limits>
#include <new>
#include <windows.h>
using namespace qx_wire;
static_assert(sizeof(void *) == 8 && sizeof(float) == 4);

struct Section {
  HANDLE h;
  void *data;
  explicit Section(uint64_t value) : h(reinterpret_cast<HANDLE>(value)), data(nullptr) {}
  bool map(DWORD access, size_t bytes)
  {
    if (data)
      UnmapViewOfFile(data);
    data = MapViewOfFile(h, access, 0, 0, bytes);
    return data != nullptr;
  }
  Section(const Section &) = delete;
  Section &operator=(const Section &) = delete;
  ~Section()
  {
    if (data)
      UnmapViewOfFile(data);
    if (h)
      CloseHandle(h);
  }
};

template<size_t N> bool same(const char (&field)[N], const char *name)
{
  return std::strncmp(field, name, N) == 0;
}

static uint32_t run(const Task &task, Reply &r);

int wmain(int argc, wchar_t **argv)
{
  SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
  if (argc != 5 && argc != 6)
    return 1;
  HANDLE h[4]{};
  for (int i = 0; i < 4; ++i) {
    wchar_t *end = nullptr;
    h[i] = reinterpret_cast<HANDLE>(std::wcstoull(argv[i + 1], &end, 10));
    if (!h[i] || *end || !SetHandleInformation(h[i], HANDLE_FLAG_INHERIT, 0))
      return 2;
  }
  const void *tasks = MapViewOfFile(h[0], FILE_MAP_READ, 0, 0, sizeof(Task));
  void *replies = MapViewOfFile(h[1], FILE_MAP_WRITE, 0, 0, sizeof(Reply));
  if (!tasks || !replies)
    return 3;
  uint64_t generation = 0;
  while (WaitForSingleObject(h[2], INFINITE) == WAIT_OBJECT_0) {
    Task t;
    std::memcpy(&t, tasks, sizeof(t));
    if (t.header.signature != magic || t.header.protocol != version ||
        !same(t.package, package_key) || !t.header.generation)
      return 4;
    Reply r{};
    r.header = t.header;
    std::memcpy(r.package, t.package, sizeof(r.package));
    if (!generation) {
      if (t.header.opcode != Hello)
        return 5;
      generation = t.header.generation;
    }
    else {
      if (t.header.generation != generation || t.header.opcode == Hello)
        return 6;
      try {
        r.status = run(t, r);
      }
      catch (const std::bad_alloc &) {
        r.status = CpuOom;
      }
      catch (...) {
        r.status = ComputationFailed;
      }
    }
    std::memcpy(replies, &r, sizeof(r));
    if (!SetEvent(h[3]))
      return 7;
  }
  return 8;
}
