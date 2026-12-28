// SPDX-License-Identifier: GPL-2.0-or-later
static constexpr char package_key[] = "qx_motion_shapes@0.2.0";
#include "example_worker.hh"
#include "trim.hh"
#include "bevel.hh"
#include <memory>

namespace {
float unit(float a) { return std::clamp(a, 0.f, 1.f); }
struct Port { const char *id; uint32_t type; bool dynamic = false; };
constexpr Port shapes[] = {
    {"canvas", Scalar, true}, {"fill", RGBA}, {"stroke", RGBA}, {"width", Scalar},
    {"start", Scalar}, {"end", Scalar}, {"opacity", Scalar},
    {"image", RGBA, true}, {"inside", Scalar, true}, {"outline", Scalar, true},
    {"$curve", Vec3}};
constexpr Port paints[] = {{"mask", Scalar, true}, {"base", RGBA, true}, {"tint", RGBA},
                           {"opacity", Scalar}, {"image", RGBA, true}};
constexpr Port gradients[] = {{"mask", Scalar, true}, {"base", RGBA, true}, {"tint", RGBA},
    {"opacity", Scalar}, {"other", RGBA}, {"angle", Scalar}, {"length", Scalar},
    {"shift", Scalar}, {"image", RGBA, true}};
constexpr Port relief_ports[] = {{"mask", Scalar, true}, {"face", RGBA, true}, {"wall", RGBA},
    {"depth", Scalar}, {"angle", Scalar}, {"bevel", Scalar}, {"light", Scalar},
    {"direction", Vec3}, {"canvas", Scalar, true}, {"curve_width", Scalar},
    {"image", RGBA, true}, {"side", Scalar, true}, {"shading", Scalar, true}, {"$curve", Vec3}};
constexpr Port masks[] = {{"a", Scalar, true}, {"b", Scalar, true}, {"union_mask", Scalar, true},
    {"subtract", Scalar, true}, {"intersect", Scalar, true}, {"difference", Scalar, true}};

struct Batch {
  const Task &task;
  Reply &reply;
  Section input, output;
  const int w, h;
  const size_t pixels;
  SocketPlane planes[sizeof(relief_ports) / sizeof(Port)]{};
  bool image = false;

  Batch(const Task &t, Reply &r)
    : task(t), reply(r), input(t.input), output(t.output),
      w(int(t.header.reserved)), h(int(t.reserved)), pixels(t.count) {}

  template<size_t N> uint32_t open(const Port (&schema)[N], int first_out, bool path = false)
  {
    static_assert(N <= sizeof(planes) / sizeof(SocketPlane));
    if (task.column != N) return Unsupported;
    uint64_t sizes[2] = {N * sizeof(SocketPlane), 0};
    if (!input.map(FILE_MAP_READ, sizes[0])) return MappingFailed;
    std::memcpy(planes, input.data, sizes[0]);
    for (int i = 0; i < int(N); ++i) {
      const auto &p = planes[i];
      const auto &expected = schema[i];
      const bool curve = path && i == int(N) - 1;
      const bool out = !curve && i >= first_out;
      if (!same(p.id, expected.id) || p.type != expected.type || p.stride != p.type * 4)
        return Unsupported;
      if (curve) {
        if ((p.shape != BezierCyclic && p.shape != BezierOpen) ||
            p.count < 6 || p.count % 3 || p.count > max_points) return Unsupported;
      }
      else {
        if ((p.shape != Single && (p.shape != ImagePlane || !expected.dynamic)) ||
            (out && (p.shape == ImagePlane) != image)) return Unsupported;
        if (out && !p.access && !p.count && !p.offset) continue;
        if (p.count != (p.shape == Single ? 1 : pixels)) return Unsupported;
        if (!out && p.shape == ImagePlane) image = true;
      }
      uint64_t &size = sizes[out];
      if (p.access != (out ? 2u : 1u) || p.offset != size ||
          !valid_range(size, p.count, p.stride, SIZE_MAX)) return Unsupported;
      size += p.count * p.stride;
    }
    if ((!image && pixels != 1) || !sizes[1]) return Unsupported;
    if (!input.map(FILE_MAP_READ, sizes[0]) || !output.map(FILE_MAP_WRITE, sizes[1]))
      return MappingFailed;
    reply.bytes = sizes[1];
    return Ok;
  }
  const float *read(int i) const
  {
    return static_cast<const float *>(input.data) + planes[i].offset / 4;
  }
  float *write(int i)
  {
    return planes[i].access == 2 ? static_cast<float *>(output.data) + planes[i].offset / 4 : nullptr;
  }
  uint32_t error(const char *message)
  {
    strcpy_s(reply.diagnostic, message);
    return ComputationFailed;
  }

  bool read_curve(int index, std::vector<motion::Knot> &knots) const
  {
    if (planes[index].count / 3 > 262145) return false;
    knots.resize(planes[index].count / 3);
    auto point = [&](const float *v) { return motion::Point{w * .5 + v[0], h * .5 + v[1]}; };
    for (size_t i = 0; i < knots.size(); ++i) {
      const float *v = read(index) + 9 * i;
      knots[i] = {point(v), point(v+3), point(v+6)};
    }
    return true;
  }

  uint32_t draw()
  {
    if (const auto s = open(shapes, 7, true)) return s;
    if (!image) return error("Connect an image to Canvas or use Motion Shapes in the sidebar");
    const float width = *read(3), start = unit(*read(4)), end = unit(*read(5));
    if (width < 0) return error("Stroke width must be nonnegative");
    const float *fc = read(1), *sc = read(2);
    const float opacity = unit(*read(6));
    float *rgba = write(7), *fill = write(8), *stroke = write(9);
    const bool cyclic = planes[10].shape == BezierCyclic;
    std::unique_ptr<float[]> a, b;
    if (rgba && !fill && cyclic && fc[3] > 0) {
      a.reset(new float[pixels]); fill = a.get();
    }
    if (rgba && !stroke && width > 0 && sc[3] > 0) {
      b.reset(new float[pixels]); stroke = b.get();
    }
    const char *failure = "Path too complex or coordinates out of range";
    std::vector<motion::Knot> knots;
    if (!read_curve(10, knots)) return error(failure);
    if (stroke && (start > 0 || end < 1)) {
      std::vector<motion::Knot> part;
      if (fill && !motion::raster(knots, cyclic, w, h, 0, fill, nullptr)) return error(failure);
      if (width && !motion::trim(knots, cyclic, start, end, part)) return error(failure);
      if (part.empty()) std::fill_n(stroke, pixels, 0.f);
      else if (!motion::raster(part, false, w, h, width, nullptr, stroke)) return error(failure);
    }
    else if ((fill || stroke) && !motion::raster(knots, cyclic, w, h, width, fill, stroke))
      return error(failure);
    if (!cyclic && write(8)) strcpy_s(reply.diagnostic, "WARNING Open paths have stroke but no fill");
    if (rgba) {
      for (size_t i = 0; i < pixels; ++i) {
        const float s = stroke ? stroke[i] * unit(sc[3]) : 0;
        const float f = fill ? fill[i] * unit(fc[3]) * (1 - s) : 0;
        for (int c = 0; c < 3; ++c)
          rgba[4*i+c] = (fc[c] * f + sc[c] * s) * opacity;
        rgba[4*i+3] = (f+s) * opacity;
      }
    }
    return Ok;
  }

  uint32_t paint(bool gradient)
  {
    if (const auto s = gradient ? open(gradients, 8) : open(paints, 4)) return s;
    const float *mask = read(0), *base = read(1), *a = read(2), *b = gradient ? read(4) : a;
    const float opacity = unit(*read(3));
    const double angle = gradient ? std::remainder(double(*read(5)), 360.0) * .017453292519943295 : 0;
    const double length = gradient ? *read(6) : 1, shift = gradient ? *read(7) : 0;
    if (length <= 0) return error("Gradient length must be positive");
    const double dx = std::cos(angle), dy = std::sin(angle);
    float *dst = write(gradient ? 8 : 4);
    for (int y = 0; y < h; ++y) {
      const double offset = (y + .5 - .5*h) * dy - shift;
      for (int x = 0; x < w; ++x, dst += 4) {
        const float t = gradient ? float(std::clamp(.5 + ((x+.5-.5*w)*dx+offset)/length, 0., 1.)) : 0;
        const float weight = unit(*mask) * opacity;
        const float fa = (1-t) * unit(a[3]) * weight, fb = t * unit(b[3]) * weight;
        const float remain = std::max(0.f, 1 - (fa + fb));
        for (int c = 0; c < 3; ++c)
          dst[c] = a[c]*fa + b[c]*fb + base[c]*remain;
        dst[3] = fa + fb + base[3]*remain;
        if (planes[0].shape == ImagePlane) ++mask;
        if (planes[1].shape == ImagePlane) base += 4;
      }
    }
    return Ok;
  }
  uint32_t vector_curve()
  {
    if (const auto s = open(relief_ports, 10, true)) return s;
    float *rgba = write(10), *side = write(11), *shade = write(12);
    const bool override_mask = planes[0].shape == ImagePlane;
    if (!override_mask && planes[8].shape != ImagePlane) {
      if (rgba) std::fill_n(rgba, pixels*4, 0.f);
      if (side) std::fill_n(side, pixels, 0.f);
      if (shade) std::fill_n(shade, pixels, 0.f);
      return Ok;
    }
    const double depth = *read(3), bevel = *read(5);
    if (depth < 0 || bevel < 0) return error("Invalid depth or bevel radius");
    const float *normal = read(7);
    const double direction = (normal[0] || normal[1]) ?
        std::atan2(double(normal[1]), double(normal[0])) * 57.29577951308232 : 0;
    const double angle = direction + std::remainder(double(*read(4)), 360.);
    std::unique_ptr<float[]> coverage(new float[pixels]), extra, values;
    if (!side) { extra.reset(new float[pixels]); side = extra.get(); }
    if (!shade) { values.reset(new float[pixels]); shade = values.get(); }
    // Use the native curve snapshot directly, with the side plane as temporary
    // coverage. relief copies coverage to its own face plane before touching side.
    const float *mask = read(0);
    if (!override_mask) {
      const bool cyclic = planes[13].shape == BezierCyclic;
      const double width = *read(9);
      if (width < 0) return error("Stroke width must be nonnegative");
      const bool stroke = !cyclic || width > 0;
      std::vector<motion::Knot> knots;
      if (!read_curve(13, knots) || !motion::raster(knots, cyclic, w, h,
            !cyclic && width == 0 ? 6 : width, stroke ? nullptr : side, stroke ? side : nullptr))
        return error("Path too complex or coordinates out of range");
      mask = side;
    }
    if (!motion::relief(mask, w, h, (rgba || write(11)) ? depth : 0, angle,
                        (rgba || write(12)) ? bevel : 0, std::remainder(double(*read(6)), 360.),
                        coverage.get(), side, shade, rgba))
      return error("Cannot extrude this mask");
    const float *color = read(1), *wall = read(2);
    const bool shaded_image = planes[1].shape == ImagePlane;
    for (size_t i = 0; i < pixels; ++i) {
      const float f = unit(coverage[i]);
      side[i] = unit(side[i]-f);
      if (rgba) {
        // A linked image already carries premultiplied boundary coverage.
        const float a = shaded_image ? std::min(f, unit(color[3])) : f * unit(color[3]);
        const float factor = shaded_image ? (color[3] > 0 ? a / color[3] : 0.f) : a;
        const float b = side[i] * unit(wall[3]);
        const float intensity = std::min(1.65f*side[i],rgba[4*i]) * unit(wall[3]);
        for (int c = 0; c < 3; ++c)
          rgba[4*i+c] = color[c] * factor * shade[i] + wall[c] * intensity;
        rgba[4*i+3] = unit(a+b);
        if (shaded_image) color += 4;
      }
      if (f == 0) shade[i] = 0;
    }
    return Ok;
  }

  uint32_t combine()
  {
    if (const auto s = open(masks, 2)) return s;
    float *u = write(2), *s = write(3), *m = write(4), *d = write(5);
    for (size_t i = 0; i < pixels; ++i) {
      float x = unit(read(0)[planes[0].shape == Single ? 0 : i]);
      float y = unit(read(1)[planes[1].shape == Single ? 0 : i]);
      if (u) u[i] = std::max(x, y);
      if (s) s[i] = std::max(x-y, 0.f);
      if (m) m[i] = std::min(x, y);
      if (d) d[i] = std::abs(x-y);
    }
    return Ok;
  }
  uint32_t dispatch()
  {
    if (task.release_event) {
      CloseHandle(reinterpret_cast<HANDLE>(task.release_event));
      return Unsupported;
    }
    if (task.header.opcode != SocketBatch || w < 1 || h < 1 || w > 32768 || h > 32768 ||
        pixels != uint64_t(w)*h || task.source_size || task.session || task.tick || task.triangles)
      return Unsupported;
    if (same(task.effect,"path")) return draw();
    if (same(task.effect,"fill") || same(task.effect,"stroke")) return paint(false);
    if (same(task.effect,"gradient_fill") || same(task.effect,"gradient_stroke")) return paint(true);
    if (same(task.effect,"vector_curve")) return vector_curve();
    if (same(task.effect,"combine")) return combine();
    return Unsupported;
  }
};
} // namespace

static uint32_t run(const Task &task, Reply &r)
{
  Batch batch(task, r);
  const auto status = batch.dispatch();
  if (status != Ok) {
    r.bytes = 0;
    return status;
  }
  r.count = r.bytes / 4;
  r.stride = 4;
  r.format = SocketPlanes;
  r.access = 2;
  return Ok;
}
