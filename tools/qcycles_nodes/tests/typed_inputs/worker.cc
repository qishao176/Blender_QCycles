// SPDX-License-Identifier: GPL-2.0-or-later
constexpr char package_key[] = "qx_parameters@0.1.0";
#include "example_worker.hh"

/* A one-pixel image is a sampled domain, even if its single pixel is constant.
 * Fault cases must never replace the previous render or poison the next request. */
static uint32_t canvas(const Task &t, Reply &r, Section &in, Section &out)
{
  static int fault;
  static uint64_t pending;
  if (t.header.opcode == DescribeOutput) {
    if (t.column != 3 || !in.map(FILE_MAP_READ, 0) || !out.map(FILE_MAP_WRITE, sizeof(OutputShape))) {
      return MappingFailed;
    }
    const auto *p = static_cast<const SocketPlane *>(in.data);
    const auto *data = static_cast<const char *>(in.data);
    if (p[0].type != Int32 || p[1].type != RGBA || p[2].type != ImageInfo || p[2].count != 2)
      return Unsupported;
    memcpy(&fault, data + p[0].offset, 4);
    const bool sampled = fault == 1;
    ImageDomain d[2];
    memcpy(d, data + p[2].offset, sizeof(d));
    if (d[0].width || d[0].height || d[1].width != sampled || d[1].height != sampled ||
        p[1].shape != (sampled ? ImagePlane : Single))
      return InvalidProgram;
    OutputShape shape{CanvasRGBA, 32, 32, 0, 0, 0};
    if (fault == 1) {
      shape.faces = shape.corners = uint32_t(-16);
      strcpy_s(r.diagnostic, "WARNING sampled");
    }
    if (fault == 2) shape.points = 0;
    if (fault == 3) shape.corners = 0x80000000;
    if (fault == 4) shape.points = shape.edges = 4096;
    if (fault == 5) shape.kind = NewMesh;
    if (fault == 6) shape.reserved = 1;
    r.bytes = r.stride = sizeof(shape);
    r.count = 1;
    r.access = 2;
    r.format = CanvasRGBA;
    if (fault == 7) ++r.count;
    memcpy(out.data, &shape, sizeof(shape));
    pending = t.header.request;
    return Ok;
  }
  if (t.header.opcode != FillOutput || pending != t.header.request || t.input ||
      t.count != 32 * 32 * 16 || !out.map(FILE_MAP_WRITE, t.count))
    return Unsupported;
  auto *pixels = static_cast<float *>(out.data);
  for (int i = 0; i < 32 * 32; i++) {
    pixels[4*i] = 2.5f;
    pixels[4*i+1] = -.125f;
    pixels[4*i+2] = float(fault);
    pixels[4*i+3] = .5f;
  }
  r.access = 2;
  r.format = SocketPlanes;
  r.bytes = t.count;
  r.count = t.count / 4;
  r.stride = 4;
  if (fault == 8) pixels[0] = std::numeric_limits<float>::quiet_NaN();
  if (fault == 9) r.count++;
  return Ok;
}

static uint32_t run(const Task &t, Reply &r)
{
  Section in(t.input), out(t.output);
  if (same(t.effect, "canvas")) return canvas(t, r, in, out);
  const bool image = same(t.effect, "color");
  if (t.header.opcode != SocketBatch || t.column != (image ? 5 : 6) || !in.map(FILE_MAP_READ, 0)) {
    return InvalidProgram;
  }
  auto planes = static_cast<const SocketPlane *>(in.data);
  const auto &output = planes[t.column-1];
  auto at = [&](int i) { return static_cast<const char *>(in.data) + planes[i].offset; };
  if (planes[0].type != Int32 || planes[1].type != Boolean || planes[2].type != Utf8 ||
      planes[2].stride != text_stride || planes[3].type != MenuIndex ||
      output.type != (image ? RGBA : Positions)) return Unsupported;
  int n, enabled, mode;
  memcpy(&n, at(0), 4);
  memcpy(&enabled, at(1), 4);
  memcpy(&mode, at(3), 4);
  if (n != 16777217 || enabled != 1 || strcmp(at(2), u8"海水") || (mode != 9 && mode != 27))
    return InvalidProgram;
  r.access = 2;
  r.format = SocketPlanes;
  r.bytes = output.count*output.stride;
  r.count = r.bytes/4;
  r.stride = 4;
  if (!out.map(FILE_MAP_WRITE,r.bytes)) return MappingFailed;
  auto *dst = static_cast<float *>(out.data);
  if (image) {
    dst[0]=float(mode)/32; dst[1]=2; dst[2]=-.25f; dst[3]=1;
  } else {
    memcpy(dst,at(4),r.bytes);
    dst[0]=float(mode);
  }
  return Ok;
}
