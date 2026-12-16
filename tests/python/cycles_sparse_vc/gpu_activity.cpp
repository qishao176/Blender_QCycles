/* SPDX-License-Identifier: Apache-2.0 */
/* Process-local CUDA activity, measured on a single device. Overlapping work
 * only counts once. No serialization of concurrent OptiX launches. */
#include <cupti.h>

#include <algorithm>
#include <cstdlib>
#include <cstdio>
#include <mutex>
#include <vector>
#ifdef GLASS_STAGES
#  include <string>
#endif

namespace {
struct Span {
  uint64_t start, end;
  bool kernel;
#ifdef GLASS_STAGES
  std::string name;
  int grid = 0;
#endif
};
std::vector<Span> spans;
std::mutex guard;
size_t lost = 0;
uint64_t begin_time;
constexpr CUpti_ActivityKind kinds[] = {CUPTI_ACTIVITY_KIND_CONCURRENT_KERNEL,
                                        CUPTI_ACTIVITY_KIND_MEMCPY,
                                        CUPTI_ACTIVITY_KIND_MEMSET};

void CUPTIAPI request(uint8_t **buffer, size_t *size, size_t *limit)
{
  *size = 4 * 1024 * 1024;
  *limit = 0;
  *buffer = static_cast<uint8_t *>(malloc(*size));
}

template<class T> void record(CUpti_Activity *activity, bool kernel = false)
{
  const auto *a = reinterpret_cast<const T *>(activity);
  if (a->deviceId != 0 || !a->start || a->end < a->start) {
    if (!lost) fprintf(stderr, "CUPTI invalid activity %d device %u start %llu end %llu\n",
                       activity->kind, a->deviceId, a->start, a->end);
    ++lost;
    return;
  }
  spans.push_back({a->start, a->end, kernel});
#ifdef GLASS_STAGES
  if (kernel) {
    const auto *launch = reinterpret_cast<const CUpti_ActivityKernel9 *>(a);
    spans.back().name = launch->name ? launch->name : "?";
    spans.back().grid = launch->gridX;
  }
#endif
}

void CUPTIAPI complete(CUcontext context, uint32_t stream, uint8_t *buf, size_t, size_t valid)
{
  size_t dropped = 0;
  const auto result = cuptiActivityGetNumDroppedRecords(context, stream, &dropped);
  std::lock_guard<std::mutex> lock(guard);
  lost += dropped + (result != CUPTI_SUCCESS);
  CUpti_Activity *a = nullptr;
  while (valid) {
    const auto status = cuptiActivityGetNextRecord(buf, valid, &a);
    if (status == CUPTI_ERROR_MAX_LIMIT_REACHED) {
      break;
    }
    if (status != CUPTI_SUCCESS) {
      fprintf(stderr, "CUPTI record status %d\n", status);
      ++lost;
      break;
    }
    switch (a->kind) {
      case CUPTI_ACTIVITY_KIND_CONCURRENT_KERNEL:
        record<CUpti_ActivityKernel9>(a, true);
        break;
      case CUPTI_ACTIVITY_KIND_MEMCPY:
        record<CUpti_ActivityMemcpy6>(a);
        break;
      case CUPTI_ACTIVITY_KIND_MEMSET:
        record<CUpti_ActivityMemset4>(a);
        break;
      default:
        break;
    }
  }
  free(buf);
}
}  // namespace

#define API extern "C" __declspec(dllexport) int
#define CHECK(call) if (const auto rc = (call); rc != CUPTI_SUCCESS) return int(rc)

API gpu_open()
{
  CHECK(cuptiActivityRegisterCallbacks(request, complete));
  for (auto k : kinds) {
    CHECK(cuptiActivityEnable(k));
  }
  return 0;
}

API gpu_begin()
{
  CHECK(cuptiActivityFlushAll(0));
  std::lock_guard<std::mutex> lock(guard);
  lost = 0;
  spans.clear();
  CHECK(cuptiGetTimestamp(&begin_time));
  return 0;
}

API gpu_end(uint64_t *stats)
{
  uint64_t stop;
  CHECK(cuptiGetTimestamp(&stop));
  CHECK(cuptiActivityFlushAll(0));
  std::lock_guard<std::mutex> lock(guard);
  std::sort(spans.begin(), spans.end(), [](Span a, Span b) { return a.start < b.start; });
  uint64_t end = begin_time, kernel_end = end;
  for (const auto &s : spans) {
    if (s.end <= begin_time || s.start >= stop) {
      continue;
    }
    const auto finish = std::min(stop, s.end);
    stats[0] += finish - std::min(finish, std::max(end, s.start));
    end = std::max(end, finish);
    if (s.kernel) {
      stats[1] += finish - std::min(finish, std::max(kernel_end, s.start));
      kernel_end = std::max(kernel_end, finish);
      ++stats[2];
    }
    ++stats[3];
  }
  stats[4] = lost;
  stats[5] = stop - begin_time;
  return 0;
}

#ifdef GLASS_STAGES
API gpu_stages(const char *file)
{
  std::lock_guard<std::mutex> lock(guard);
  FILE *out = nullptr;
  if (fopen_s(&out, file, "wb")) {
    return 1;
  }
  for (const auto &s : spans) {
    if (s.kernel && s.start >= begin_time) {
      fprintf(out, "%llu\t%llu\t%d\t%s\n", s.start - begin_time, s.end - s.start,
              s.grid, s.name.c_str());
    }
  }
  return fclose(out);
}
#endif

API gpu_close()
{
  for (auto k : kinds) {
    CHECK(cuptiActivityDisable(k));
  }
  CHECK(cuptiActivityFlushAll(0));
  return 0;
}
