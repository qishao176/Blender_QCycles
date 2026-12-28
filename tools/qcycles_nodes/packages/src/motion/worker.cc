// SPDX-License-Identifier: GPL-2.0-or-later
static constexpr char package_key[] = "qx_motion_shapes@0.2.0";
#include "example_worker.hh"
#include "trim.hh"
#include "effects.hh"
#include "bevel.hh"
#include "stack.hh"
#include "stroke.hh"
#include <memory>
#ifdef MOTION_CUDA
#  include "gpu_raster.hh"
#  include "gpu_relief.hh"
#endif

namespace {
float unit(float a) { return std::clamp(a, 0.f, 1.f); }
struct Port { const char *id; uint32_t type; bool dynamic = false; };
constexpr Port shapes[] = {
    {"canvas", Scalar, true}, {"fill", RGBA}, {"stroke", RGBA}, {"width", Scalar},
    {"start", Scalar}, {"end", Scalar}, {"opacity", Scalar},
    {"image", RGBA, true}, {"inside", Scalar, true}, {"outline", Scalar, true},
    {"$curve", Vec3},
    {"$splines", Scalar}, {"$radius", Scalar}};
#define STACK_SLOT(n) \
    {#n "_op", Scalar}, {#n "_order", Scalar}, {#n "_count", Scalar}, \
    {#n "_x", Scalar}, {#n "_y", Scalar}, {#n "_turn", Scalar}, \
    {#n "_scale_x", Scalar}, {#n "_scale_y", Scalar}, {#n "_pivot_x", Scalar}, \
    {#n "_pivot_y", Scalar}, {#n "_offset", Scalar}, {#n "_amount", Scalar}, \
    {#n "_seed", Scalar}, {#n "_time", Scalar}, {#n "_start", Scalar}, \
    {#n "_end", Scalar}
constexpr Port stack_ports[] = {
    shapes[0], shapes[1], shapes[2], shapes[3], shapes[4], shapes[5], shapes[6],
    STACK_SLOT(a), STACK_SLOT(b), STACK_SLOT(c), STACK_SLOT(d),
    STACK_SLOT(e), STACK_SLOT(f), STACK_SLOT(g), STACK_SLOT(h), {"nonzero", Scalar},
    shapes[7], shapes[8], shapes[9], shapes[10], shapes[11], shapes[12]};
#undef STACK_SLOT
static_assert(std::size(stack_ports) == 7 + motion::stack::slots * motion::stack::Fields + 1 + 6);
constexpr Port styled[] = {
    shapes[0], shapes[1], shapes[2], shapes[3], shapes[4], shapes[5], shapes[6],
    {"cap", Scalar}, {"join", Scalar}, {"miter", Scalar},
    {"dash1", Scalar}, {"gap1", Scalar}, {"dash2", Scalar}, {"gap2", Scalar},
    {"dash3", Scalar}, {"gap3", Scalar}, {"phase", Scalar},
    shapes[7], shapes[8], shapes[9], shapes[10], shapes[11], shapes[12]};
constexpr Port effects[] = {
    {"canvas", Scalar, true},
    {"fill", RGBA},
    {"stroke", RGBA},
    {"width", Scalar},
    {"start", Scalar},
    {"end", Scalar},
    {"opacity", Scalar},
    {"offset", Scalar},
    {"dash", Scalar},
    {"gap", Scalar},
    {"phase", Scalar},
    {"taper_in", Scalar},
    {"taper_out", Scalar},
    {"wave", Scalar},
    {"wavelength", Scalar},
    {"corner", Scalar},
    {"pucker", Scalar},
    {"twist", Scalar},
    {"zigzag", Scalar},
    {"ridges", Scalar},
    {"wiggle", Scalar},
    {"seed", Scalar},
    {"time", Scalar},
    {"image", RGBA, true},
    {"inside", Scalar, true},
    {"outline", Scalar, true},
    {"$curve", Vec3}, {"$splines", Scalar}, {"$radius", Scalar}};
constexpr Port repeater[] = {
    {"source", RGBA, true},
    {"copies", Scalar},
    {"offset", Scalar},
    {"dx", Scalar},
    {"dy", Scalar},
    {"angle", Scalar},
    {"scale", Scalar},
    {"pivot_x", Scalar},
    {"pivot_y", Scalar},
    {"alpha_start", Scalar},
    {"alpha_end", Scalar},
    {"image", RGBA, true}};
constexpr Port radial_ports[] = {
    {"mask", Scalar, true},
    {"base", RGBA, true},
    {"tint", RGBA},
    {"opacity", Scalar},
    {"other", RGBA},
    {"cx", Scalar},
    {"radius", Scalar},
    {"cy", Scalar},
    {"image", RGBA, true}};
constexpr Port paints[] = {{"mask", Scalar, true}, {"base", RGBA, true}, {"tint", RGBA},
                           {"opacity", Scalar}, {"image", RGBA, true}};
constexpr Port gradients[] = {{"mask", Scalar, true}, {"base", RGBA, true}, {"tint", RGBA},
    {"opacity", Scalar}, {"other", RGBA}, {"angle", Scalar}, {"length", Scalar},
    {"shift", Scalar}, {"image", RGBA, true}};
constexpr Port relief_ports[] = {{"mask", Scalar, true}, {"face", RGBA, true}, {"wall", RGBA},
    {"depth", Scalar}, {"angle", Scalar}, {"bevel", Scalar}, {"light", Scalar},
    {"direction", Vec3}, {"canvas", Scalar, true}, {"curve_width", Scalar},
    {"image", RGBA, true}, {"side", Scalar, true}, {"shading", Scalar, true}, {"$curve", Vec3},
    {"$splines", Scalar}, {"$radius", Scalar}};
constexpr Port masks[] = {{"a", Scalar, true}, {"b", Scalar, true}, {"union_mask", Scalar, true},
    {"subtract", Scalar, true}, {"intersect", Scalar, true}, {"difference", Scalar, true}};

struct Batch {
  const Task &task;
  Reply &reply;
  Section input, output;
  const int w, h;
  const size_t pixels;
  SocketPlane planes[std::size(stack_ports)]{};
  bool image = false;
#ifdef MOTION_CUDA
  motion::gpu::Device *gpu = nullptr;

  CUdeviceptr upload(int i)
  {
    return gpu->upload(read(i), planes[i].count * planes[i].stride);
  }
  motion::Color color(int i)
  {
    motion::Color c;
    std::memcpy(&c, read(i), sizeof(c));
    return c;
  }
#endif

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
      const bool curve = path && i >= int(N) - 3;
      const bool out = !curve && i >= first_out;
      if (!same(p.id, expected.id) || p.type != expected.type || p.stride != p.type * 4)
        return Unsupported;
      if (curve) {
        constexpr uint32_t kinds[] = {BezierSplines, SplineSizes, BezierRadii};
        if (p.shape != kinds[i + 3 - N] || !p.count || p.count > max_points) return Unsupported;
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

  bool read_curve(int index, std::vector<motion::Contour> &paths) const
  {
    const size_t total = planes[index+2].count, count = planes[index+1].count;
    if (total > 262145 || count > total/2 || planes[index].count != total*3) return false;
    auto point = [&](const float *v) { return motion::Point{w * .5 + v[0], h * .5 + v[1]}; };
    size_t i = 0;
    for (size_t j = 0; j < count; ++j) {
      const float size = read(index+1)[j], len = std::abs(size);
      if (!(len >= 2 && len <= total-i && len == std::floor(len))) return false;
      auto &path = paths.emplace_back();
      path.cyclic = size < 0;
      path.knots.resize(size_t(len));
      for (auto &k : path.knots) {
        const float *v = read(index) + 9*i;
        const float radius = read(index+2)[i++];
        if (!std::isfinite(radius) || radius < 0) return false;
        for (int l = 0; l < 9; ++l) if (!std::isfinite(v[l])) return false;
        k = {point(v), point(v+3), point(v+6), radius};
      }
    }
    return i == total;
  }

  enum class Drawing { Path, Effects, Stack, Stroke };

  template<size_t N> uint32_t draw(const Port (&ports)[N], Drawing kind)
  {
    constexpr int out = int(N) - 6;
    const bool advanced = kind == Drawing::Stroke;
    if (const auto s = open(ports, out, true)) return s;
    if (!image) return error("Connect an image to Canvas or use Motion Shapes in the sidebar");
    const float width = *read(3), start = unit(*read(4)), end = unit(*read(5));
    if (width < 0) return error("Stroke width must be nonnegative");
    const float *fc = read(1), *sc = read(2);
    const float opacity = unit(*read(6));
    float *rgba = write(out), *fill = write(out+1), *stroke = write(out+2);
    const char *failure = "Path too complex or coordinates out of range";
    std::vector<motion::Contour> paths;
    if (!read_curve(out+3, paths)) return error(failure);
    motion::Style style{};
    const bool nonzero = kind == Drawing::Stack && *read(out-1) >= .5f;
    if (kind == Drawing::Stack &&
        !motion::stack::apply(paths, w, h, [&](int i) { return *read(i+7); }))
      return error("Invalid vector stack or contour budget exceeded");
    if (kind == Drawing::Effects) {
      for (int i = 7; i < out; ++i) if (!std::isfinite(*read(i))) return error(failure);
      style = {*read(7), *read(8), *read(9), *read(10), *read(11), *read(12), *read(13),
               *read(14), *read(15), *read(16), *read(17), *read(18), *read(19), *read(20),
               *read(21), *read(22)};
      if (!motion::deform(paths, style)) return error(failure);
    }
    const bool patterned = style.offset || style.dash || style.taper_start || style.taper_end || style.wave;
    const bool cyclic = std::any_of(paths.begin(), paths.end(), [](const auto &p) { return p.cyclic; });
    const bool need_fill = fill || (rgba && cyclic && fc[3] > 0);
    const bool need_stroke = stroke || (rgba && width > 0 && sc[3] > 0);
    const bool split = need_stroke && (advanced || start > 0 || end < 1 || patterned);
    std::vector<motion::Contour> parts;
    if (advanced && need_stroke) {
      const motion::StrokeStyle settings{*read(7), *read(8), *read(9),
          {*read(10), *read(11), *read(12), *read(13), *read(14), *read(15)}, *read(16)};
      if (!motion::expand_stroke(paths, width, start, end, settings, parts))
        return error("Invalid stroke settings or contour budget");
    }
    else if (split) {
      motion::StrokeBuilder builder;
      for (const auto &path : paths) {
        if (patterned) {
          if (width && !builder.build(path, style, start, end, parts)) return error(failure);
          continue;
        }
        motion::Contour part;
        if (width && !motion::trim(path.knots, path.cyclic, start, end, part.knots))
          return error(failure);
        if (!part.knots.empty()) parts.push_back(std::move(part));
      }
    }
    if (!cyclic && write(out+1)) strcpy_s(reply.diagnostic, "WARNING Open paths have stroke but no fill");
    // Keep intermediate masks on the GPU. Only requested planes cross the process boundary.
#ifdef MOTION_CUDA
    if (gpu) {
      auto &d = *gpu;
      const CUdeviceptr df = need_fill ? d.allocate(pixels*4) : 0;
      const CUdeviceptr ds = need_stroke ? d.allocate(pixels*4) : 0;
      if (split) {
        if (df && !motion::gpu::raster(d, paths, w, h, 0, df, 0, false, nonzero)) return error(failure);
        if (advanced) {
          if (!motion::gpu::raster(d, parts, w, h, 0, ds, 0, false, true)) return error(failure);
        }
        else if (!motion::gpu::raster(d, parts, w, h, width, 0, ds)) return error(failure);
      }
      else if ((df || ds) && !motion::gpu::raster(d, paths, w, h, width, df, ds, false, nonzero))
        return error(failure);
      if (rgba) {
        const auto dst = d.allocate(pixels*16);
        d.pixels("compose", pixels, int(pixels), df, ds, color(1), color(2), opacity, dst);
        d.get(rgba, dst, pixels*16);
      }
      d.get(fill, df, pixels*4);
      d.get(stroke, ds, pixels*4);
      return Ok;
    }
#endif
    std::unique_ptr<float[]> a, b;
    if (need_fill && !fill) { a.reset(new float[pixels]); fill = a.get(); }
    if (need_stroke && !stroke) { b.reset(new float[pixels]); stroke = b.get(); }
    if (split) {
      if (fill && !motion::raster(paths, w, h, 0, fill, nullptr, false, nonzero)) return error(failure);
      if (advanced) {
        if (!motion::raster(parts, w, h, 0, stroke, nullptr, false, true)) return error(failure);
      }
      else if (!motion::raster(parts, w, h, width, nullptr, stroke)) return error(failure);
    }
    else if ((fill || stroke) && !motion::raster(paths, w, h, width, fill, stroke, false, nonzero))
      return error(failure);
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

  uint32_t paint(bool gradient, bool radial = false)
  {
    if (const auto s = radial ? open(radial_ports, 8) : gradient ? open(gradients, 8) : open(paints, 4)) return s;
    const float *mask = read(0), *base = read(1), *a = read(2), *b = gradient ? read(4) : a;
    const float opacity = unit(*read(3));
    const double angle = gradient ? std::remainder(double(*read(5)), 360.0) * .017453292519943295 : 0;
    const double length = gradient ? *read(6) : 1, shift = gradient ? *read(7) : 0;
    if (length <= 0) return error("Gradient length must be positive");
    const double dx = std::cos(angle), dy = std::sin(angle);
    float *dst = write(gradient ? 8 : 4);
#ifdef MOTION_CUDA
    if (gpu) {
      const motion::Paint params{color(2), color(gradient ? 4 : 2), dx, dy, length, shift,
                                  radial ? double(*read(5)) : 0., opacity, radial ? 2 : int(gradient)};
      const auto image = gpu->allocate(pixels*16);
      gpu->pixels("paint", pixels, w, h, params, upload(0), upload(1), planes[0].shape == Single,
                  planes[1].shape == Single, image);
      gpu->get(dst, image, pixels*16);
      return Ok;
    }
#endif
    for (int y = 0; y < h; ++y) {
      const double offset = (y + .5 - .5*h) * dy - shift;
      for (int x = 0; x < w; ++x, dst += 4) {
        const float t = radial ? float(std::min(1., std::hypot(x+.5-.5*w-*read(5),
                                                             y+.5-.5*h-shift)/length)) :
                        gradient ? float(std::clamp(.5 + ((x+.5-.5*w)*dx+offset)/length, 0., 1.)) : 0;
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
      // This is the native single-value result of an unconnected vector node.
#ifdef MOTION_CUDA
      if (gpu) {
        const auto zero = gpu->allocate(reply.bytes);
        gpu->zero(zero, reply.bytes);
        gpu->get(output.data, zero, reply.bytes);
        return Ok;
      }
#endif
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
    const double width = override_mask ? 0 : *read(9);
    if (width < 0) return error("Stroke width must be nonnegative");
    std::vector<motion::Contour> paths;
    if (!override_mask && !read_curve(13, paths))
      return error("Path too complex or coordinates out of range");
    // Width zero fills closed contours and draws only the open ones at 6 px.
    const bool mixed = !width && std::any_of(paths.begin(), paths.end(),
                                            [](const auto &p) { return !p.cyclic; });
#ifdef MOTION_CUDA
    if (gpu) {
      auto &d = *gpu;
      const auto input = override_mask ? upload(0) : d.allocate(pixels*4);
      const auto open = mixed ? d.allocate(pixels*4) : 0;
      if (!override_mask &&
          !motion::gpu::raster(d, paths, w, h, width ? width : 6, width ? 0 : input,
                               width ? input : open, !width))
        return error("Path too complex or coordinates out of range");
      motion::gpu::relief(d, w, h, input, open, (rgba || side) ? depth : 0,
                          std::remainder(angle, 360.), (rgba || shade) ? bevel : 0,
                          std::remainder(double(*read(6)), 360.), read(1),
                          planes[1].shape == Single, color(2), rgba, side, shade);
      return Ok;
    }
#endif
    std::unique_ptr<float[]> coverage(new float[pixels]), extra, values;
    if (!side) { extra.reset(new float[pixels]); side = extra.get(); }
    if (!shade) { values.reset(new float[pixels]); shade = values.get(); }
    // Use the native curve snapshot directly, with the side plane as temporary
    // coverage. relief copies coverage to its own face plane before touching side.
    const float *mask = read(0);
    if (!override_mask) {
      if (!motion::raster(paths, w, h, width ? width : 6, width ? nullptr : side,
                          width ? side : mixed ? coverage.get() : nullptr, !width))
        return error("Path too complex or coordinates out of range");
      if (mixed) {
        for (size_t i = 0; i < pixels; ++i) side[i] = std::max(side[i], coverage[i]);
      }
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

  uint32_t repeat()
  {
    if (const auto status = open(repeater, 11)) return status;
    const char *invalid = "Invalid repeater transform or copy budget";
    for (int i = 1; i <= 10; ++i) if (!std::isfinite(*read(i))) return error(invalid);
    if (*read(1) < 0 || *read(1) > 256 || *read(6) <= 0) return error(invalid);
    const float *src = read(0);
    float *dst = write(11);

    const int count = int(std::ceil(*read(1)));
    const double px = (w-1)*.5+*read(7), py = (h-1)*.5+*read(8);
    // Restrict resampling to the transformed nonzero bounds, including a filter border.
    int x0 = w, y0 = h, x1 = -1, y1 = -1;
#ifdef MOTION_CUDA
    CUdeviceptr source = 0, result = 0;
    if (gpu) {
      source = upload(0);
      result = gpu->allocate(pixels*16);
      gpu->zero(result, pixels*16);
      int bounds[] = {x0, y0, x1, y1};
      const auto box = gpu->upload(bounds, sizeof(bounds));
      gpu->pixels("bounds", pixels, w, h, source, box);
      gpu->get(bounds, box, sizeof(bounds));
      x0 = bounds[0]; y0 = bounds[1]; x1 = bounds[2]; y1 = bounds[3];
      if (x1 < 0) gpu->get(dst, result, pixels*16);
    }
    else
#endif
    {
      std::fill_n(dst, 4*pixels, 0.f);
      for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
          const float *v = src+4*(size_t(y)*w+x);
          if (!(v[0] || v[1] || v[2] || v[3])) continue;
          x0 = std::min(x0,x); y0 = std::min(y0,y);
          x1 = std::max(x1,x); y1 = std::max(y1,y);
        }
      }
    }
    if (x1 < 0) return Ok;
    uint64_t remaining = 256ull*1024*1024;
    for (int i = 0; i < count; ++i) {
      const double index = i+double(*read(2)), angle = index * *read(5);
      const double scale = std::pow(double(*read(6)),index);
      if (!(scale >= 1e-8 && scale <= 1e8 && std::abs(index) <= 1e6)) return error(invalid);
      const double c = std::cos(angle), s = std::sin(angle);
      const double tx = px+index * *read(3), ty = py+index * *read(4);
      double xmin = w, ymin = h, xmax = 0, ymax = 0;
      for (int x : {x0-1,x1+1}) for (int y : {y0-1,y1+1}) {
        const double u = tx+scale*((x-px)*c-(y-py)*s), v = ty+scale*((x-px)*s+(y-py)*c);
        xmin = std::min(xmin,u); xmax = std::max(xmax,u);
        ymin = std::min(ymin,v); ymax = std::max(ymax,v);
      }
      const int l = int(std::max(xmin,0.)), b = int(std::max(ymin,0.));
      const int r = int(std::ceil(std::min(xmax,double(w)))), t = int(std::ceil(std::min(ymax,double(h))));
      if (r <= l || t <= b) continue;
      const uint64_t cost = uint64_t(r-l)*(t-b);
      if (remaining < cost) return error(invalid);
      remaining -= cost;
      const float f = count == 1 ? 0 : float(i)/(count-1);
      const float opacity = ((1-f)*unit(*read(9))+f*unit(*read(10))) * unit(*read(1)-i);
#ifdef MOTION_CUDA
      if (gpu) {
        const motion::Copy copy{px, py, tx, ty, c, s, scale, l, b, r-l, t-b, opacity};
        gpu->pixels("repeat_image", cost, w, h, copy, source, result);
        continue;
      }
#endif
      for (int y = b; y < t; ++y) for (int x = l; x < r; ++x) {
        const double u = px+((x-tx)*c+(y-ty)*s)/scale, v = py+((y-ty)*c-(x-tx)*s)/scale;
        if (u <= -1 || v <= -1 || u >= w || v >= h) continue;
        const int a = int(std::floor(u)), d = int(std::floor(v));
        float color[4]{};
        for (int j = d; j <= d+1; ++j) for (int k = a; k <= a+1; ++k) {
          if (j < 0 || j >= h || k < 0 || k >= w) continue;
          const float weight = opacity*float((1-std::abs(j-v))*(1-std::abs(k-u)));
          for (int ch = 0; ch < 4; ++ch) color[ch] += src[4*(size_t(j)*w+k)+ch]*weight;
        }
        float *pixel = dst + 4*(size_t(y)*w+x);
        for (int ch = 0; ch < 4; ++ch) pixel[ch] = color[ch]+pixel[ch]*(1-unit(color[3]));
      }
    }
#ifdef MOTION_CUDA
    if (gpu) gpu->get(dst, result, pixels*16);
#endif
    return Ok;
  }

  uint32_t combine()
  {
    if (const auto s = open(masks, 2)) return s;
#ifdef MOTION_CUDA
    if (gpu) {
      const auto mask = [&](int index) -> CUdeviceptr {
        return write(index) ? gpu->allocate(pixels*4) : 0;
      };
      const auto a = mask(2), b = mask(3), c = mask(4), d = mask(5);
      gpu->pixels("combine", pixels, int(pixels), upload(0), upload(1),
                  planes[0].shape == Single, planes[1].shape == Single, a, b, c, d);
      gpu->get(write(2), a, pixels*4);
      gpu->get(write(3), b, pixels*4);
      gpu->get(write(4), c, pixels*4);
      gpu->get(write(5), d, pixels*4);
      return Ok;
    }
#endif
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
    if ((task.header.opcode != SocketBatch && task.header.opcode != SocketBatchGPU) ||
        w < 1 || h < 1 || w > 32768 || h > 32768 ||
        pixels != uint64_t(w)*h || task.source_size || task.session || task.tick || task.triangles)
      return Unsupported;
    if (task.header.opcode == SocketBatchGPU) {
#ifdef MOTION_CUDA
      static motion::gpu::Device device;
      device.begin();
      gpu = &device;
#else
      return Unsupported;
#endif
    }
    if (same(task.effect,"path")) return draw(shapes, Drawing::Path);
    if (same(task.effect,"path_fx")) return draw(effects, Drawing::Effects);
    if (same(task.effect,"vector_stack")) return draw(stack_ports, Drawing::Stack);
    if (same(task.effect,"stroke_style")) return draw(styled, Drawing::Stroke);
    if (same(task.effect,"repeater")) return repeat();
    if (same(task.effect,"radial_fill") || same(task.effect,"radial_stroke")) return paint(true,true);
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
  uint32_t status;
  try {
    status = batch.dispatch();
#ifdef MOTION_CUDA
    if (batch.gpu && status == Ok) {
      batch.gpu->finish();
      r.compilations = 1; // A single worker-local PTX module.
    }
#endif
  }
#ifdef MOTION_CUDA
  catch (const motion::gpu::Failure &failure) {
    if (failure.unavailable)
      strcpy_s(r.diagnostic, "GPU_UNAVAILABLE");
    else if (failure.status == ComputationFailed)
      sprintf_s(r.diagnostic, "CUDA execution failed code=%d", failure.code);
    status = failure.status;
  }
#endif
  catch (const std::bad_alloc &) {
    status = CpuOom;
  }
  catch (...) {
    status = ComputationFailed;
  }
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
