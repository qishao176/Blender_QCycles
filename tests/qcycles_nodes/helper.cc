/* SPDX-License-Identifier: GPL-2.0-or-later */
/* A bounded, standalone child fixture with no host IPC. */
#include <cstdlib>
#include <cstring>
#include <windows.h>

int main(int argc, char **argv)
{
  JOBOBJECT_EXTENDED_LIMIT_INFORMATION info{};
  if (argc != 2 ||
      !QueryInformationJobObject(
          nullptr, JobObjectExtendedLimitInformation, &info, sizeof(info), nullptr) ||
      !(info.BasicLimitInformation.LimitFlags & JOB_OBJECT_LIMIT_JOB_MEMORY) ||
      !(info.BasicLimitInformation.LimitFlags & JOB_OBJECT_LIMIT_PROCESS_MEMORY) ||
      info.JobMemoryLimit != (96u << 20) || info.ProcessMemoryLimit != info.JobMemoryLimit)
  {
    return 1;
  }
  if (strcmp(argv[1], "memory") == 0) {
    /* This fits alone. With the parent's 48 MiB it exceeds the 96 MiB group limit. */
    void *block = VirtualAlloc(nullptr, 56u << 20, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    if (!block) {
      return 42;
    }
    VirtualFree(block, 0, MEM_RELEASE);
    return 0;
  }
  if (strcmp(argv[1], "sleep") == 0) {
    Sleep(15000);
    return 0;
  }
  /* Model an uncaught fatal error in a private helper. No dialog or crash reporter. */
  _set_abort_behavior(0, _WRITE_ABORT_MSG | _CALL_REPORTFAULT);
  std::abort();
}
