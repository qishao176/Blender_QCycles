// SPDX-License-Identifier: GPL-2.0-or-later
constexpr char package_key[] = "qx_time@0.1.0";
#include "example_worker.hh"

/* Pass a visible source through a separate invocation on the same worker. Sampling it twice
 * at the same time must not re-run the producer or submit a recursive worker request. */
static uint32_t run(const Task &t, Reply &r)
{
  Section in(t.input), out(t.output);
  constexpr int n = 32 * 32;
  static float image[4 * n];
  static uint64_t pending;
  if (same(t.effect, "source")) {
    if (t.header.opcode != SocketBatch || t.column != 2 || !in.map(FILE_MAP_READ, 0) ||
        !out.map(FILE_MAP_WRITE, sizeof(image))) {
      return Unsupported;
    }
    const auto *p = static_cast<const SocketPlane *>(in.data);
    if (p[0].type != RGBA || p[0].shape != ImagePlane || p[0].count != n || p[1].count != n) {
      return InvalidProgram;
    }
    memcpy(out.data, static_cast<const char *>(in.data) + p[0].offset, sizeof(image));
  }
  else if (t.header.opcode == DescribeOutput) {
    if (t.column != 9 || !in.map(FILE_MAP_READ, 0) || !out.map(FILE_MAP_WRITE, sizeof(OutputShape))) {
      return MappingFailed;
    }
    const auto *p = static_cast<const SocketPlane *>(in.data);
    auto at = [&](int i) { return static_cast<const char *>(in.data) + p[i].offset; };
    if (p[8].type != ImageInfo || p[8].count != 8) {
      return Unsupported;
    }
    ImageDomain domains[8];
    memcpy(domains, at(8), sizeof(domains));
    for (int i : {0, 1, 4, 5, 6, 7}) {
      const uint32_t size = (i == 1 || i == 7) ? 16 : 32;
      if (p[i].type != RGBA || p[i].shape != ImagePlane || p[i].count != size * size ||
          domains[i].width != size || domains[i].height != size ||
          domains[i].x != (32 - size) / 2 || domains[i].y != (32 - size) / 2) {
        return InvalidProgram;
      }
    }
    if (memcmp(at(4), at(6), sizeof(image))) {
      return ComputationFailed;
    }
    auto red = [&](int i, int pixel) {
      float value;
      memcpy(&value, at(i) + pixel * 16, 4);
      return value;
    };
    for (int pixel = 0; pixel < n; ++pixel) {
      image[pixel * 4] = red(0, pixel);
      image[pixel * 4 + 1] = red(4, pixel);
      image[pixel * 4 + 2] = red(5, pixel);
      image[pixel * 4 + 3] = red(7, pixel % (16 * 16));
    }
    const OutputShape shape{CanvasRGBA, 32, 32, 0, 0, 0};
    memcpy(out.data, &shape, sizeof(shape));
    pending = t.header.request;
    r.bytes = r.stride = sizeof(shape);
    r.count = 1;
    r.access = 2;
    r.format = CanvasRGBA;
    return Ok;
  }
  else {
    if (t.header.opcode != FillOutput || pending != t.header.request || t.input ||
        t.count != sizeof(image) || !out.map(FILE_MAP_WRITE, t.count)) {
      return Unsupported;
    }
    memcpy(out.data, image, sizeof(image));
  }
  r.access = 2;
  r.format = SocketPlanes;
  r.bytes = sizeof(image);
  r.count = r.bytes / 4;
  r.stride = 4;
  return Ok;
}
