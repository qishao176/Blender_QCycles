/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "device.hh"
#include "raster.hh"

namespace motion::gpu {

/* The host computes a compact list of active edges per row. All subpixel
 * intersections, span unions, winding and integration run on the device. */
inline bool raster(Device &d, const std::vector<Contour> &paths,
                   int w, int h, double width, CUdeviceptr fill, CUdeviceptr stroke,
                   bool open_only = false, bool nonzero = false)
{
  static_assert(scan::samples == 32 && sizeof(scan::Edge) == 96);
  scan::Path path{w, h};
  if (!flatten_contours(paths, path, width, fill != 0, stroke != 0, open_only)) return false;
  const size_t pixels = size_t(w) * h;
  auto &edges = path.edges;
  if (edges.empty()) {
    if (fill) d.zero(fill, pixels * 4);
    if (stroke) d.zero(stroke, pixels * 4);
    return true;
  }

  std::vector<int> rows(h + 1);
  for (const auto &e : edges) {
    ++rows[e.first];
    --rows[e.limit];
  }
  int active = 0, total = 0, peak = 0;
  for (int y = 0; y < h; ++y) {
    active += rows[y];
    rows[y] = total;
    total += active;
    peak = std::max(peak, active);
  }
  // One warp owns a whole row. Extreme overlap would serialize a long
  // heap sort on that warp. Retry such inputs on the CPU under the SDK budget.
  if (peak > 8192) throw Failure{Unsupported, 0};
  rows[h] = total;
  std::vector<int> index(total), cursor = rows;
  for (int i = 0; i < int(edges.size()); ++i) {
    for (int y = edges[i].first; y < edges[i].limit; ++y) index[cursor[y]++] = i;
  }
  const auto e = d.upload(edges.data(), edges.size() * sizeof(scan::Edge));
  const auto r = d.upload(rows.data(), rows.size() * sizeof(int));
  const auto indices = d.upload(index.data(), index.size() * sizeof(int));
  // Up to 32 MiB of transient span storage.
  const int capacity = std::min(total, std::max(65536, peak));
  const auto scratch = d.allocate(size_t(capacity) * scan::samples * sizeof(scan::Span));
  const size_t bytes = size_t(w + 2) * h * 8;
  const auto delta = d.allocate(bytes);
  const auto error = d.allocate(4);
  d.zero(error, 4);
  auto plane = [&](int mode, CUdeviceptr dst) {
    d.zero(delta, bytes);
    for (int start = 0, stop = 0; start < h; start = stop) {
      while (stop < h && rows[stop + 1] - rows[start] <= capacity) ++stop;
      if (rows[stop] > rows[start])
        d.pixels("coverage", size_t(stop - start) * scan::samples, w, start, stop, rows[start],
                 e, r, indices, scratch, delta, mode, error);
    }
    d.launch("integrate", h, 256, w, delta, dst);
  };
  if (fill) plane(nonzero ? 1 : 0, fill);
  if (stroke) {
    if (width) plane(2, stroke);
    else d.zero(stroke, pixels * 4);
  }
  int failed = 0;
  d.get(&failed, error, 4);
  for (const auto ptr : {e, r, indices, scratch, delta, error}) d.recycle(ptr);
  return !failed;
}
}  // namespace motion::gpu
