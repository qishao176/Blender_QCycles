// SPDX-License-Identifier: GPL-3.0-or-later
// Boot the explicitly configured CPython runtime in the supervised worker only.
#define WIN32_LEAN_AND_MEAN
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>
#include <windows.h>

namespace fs = std::filesystem;
int wmain(int argc, wchar_t **argv)
{
  SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
  if (argc != 6)
    return 1;
  const auto root = fs::path(argv[5]) / L"pyuipc" / L"1.0.1";
  std::ifstream input(root / L"home.txt");
  std::string line;
  if (!std::getline(input, line))
    return 2;
  const auto home = fs::u8path(line);
  if (!home.is_absolute())
    return 3;
  auto dll = LoadLibraryExW((home / L"python310.dll").c_str(),
                            nullptr,
                            LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
  if (!dll)
    return 4;
  auto set_home = reinterpret_cast<void (*)(const wchar_t *)>(
      GetProcAddress(dll, "Py_SetPythonHome"));
  if (!set_home)
    return 7;
  set_home(home.c_str());
  auto entry = reinterpret_cast<int (*)(int, wchar_t **)>(GetProcAddress(dll, "Py_Main"));
  if (!entry)
    return 5;
  const auto script = fs::path(argv[0]).parent_path() / L"dispatch.py";
  std::vector<std::wstring> args{(home / L"python.exe").wstring(),
                                 L"-I",
                                 L"-B",
                                 L"-S",
                                 script.wstring(),
                                 (root / L"site").wstring()};
  for (int i = 1; i <= 4; i++) {
    if (!SetHandleInformation(
            HANDLE(uintptr_t(wcstoull(argv[i], nullptr, 10))), HANDLE_FLAG_INHERIT, 0))
      return 6;
    args.emplace_back(argv[i]);
  }
  std::vector<wchar_t *> values;
  for (auto &a : args)
    values.push_back(a.data());
  return entry(int(values.size()), values.data());
}
