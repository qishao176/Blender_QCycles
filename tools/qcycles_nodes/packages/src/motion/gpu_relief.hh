/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "device.hh"
#include "bevel.hh"

namespace motion::gpu {

/* A private mask or the two rasterized masks are consumed before allocating
 * the chamfer and extrusion planes. No process-global image or scene state. */
inline void relief(Device &d, int w, int h, CUdeviceptr mask, CUdeviceptr stroke,
                   double depth, double angle, double bevel, double light,
                   const float *color, bool single, Color tint,
                   float *rgba, float *side, float *shading)
{
  using namespace relief_detail;
  const int count = w * h;
  const size_t size = size_t(count) * sizeof(float);
  const auto face = d.allocate(size);
  Box box{w, h, 0, 0};
  const auto bounds = d.upload(&box, sizeof(box));
  d.pixels("face_bounds", count, w, h, mask, stroke, face, bounds);
  d.get(&box, bounds, sizeof(box));
  for (const auto ptr : {mask, stroke, bounds}) d.recycle(ptr);
  Relief p{};
  p.width = w;
  p.height = h;
  p.x0 = box.x0;
  p.y0 = box.y0;
  p.x1 = box.x1;
  p.y1 = box.y1;
  p.lx = std::cos(light * radians);
  p.ly = std::sin(light * radians);
  p.bevel = bevel;
  CUdeviceptr dist = 0, cpu_shade = 0;
  const bool covered = box.x0 < box.x1;
  if (bevel > 0 && covered) {
    // Parallel sweeps cost O(area * radius). For exceptional wide bevels
    // use the original linear-time distance transform in this same worker.
    if (bevel > 48) {
      std::vector<float> a(count), b(count), c(count, 1.f);
      d.get(a.data(), face, size);
      illuminate(a.data(), b.data(), c.data(), box, w, bevel, light * radians);
      cpu_shade = d.upload(c.data(), size);
    }
    else {
      const int area = (p.x1-p.x0)*(p.y1-p.y0);
      dist = d.allocate(size);
      auto next = d.allocate(size);
      d.pixels("chamfer", area, p, face, CUdeviceptr(0), dist, 1);
      for (const int s : {1, -1}) {
        for (int i = 0; i < int(std::ceil(bevel)) + 4; ++i) {
          d.pixels("chamfer", area, p, face, dist, next, s);
          std::swap(dist, next);
        }
      }
      d.recycle(next);
    }
  }

  CUdeviceptr wall = 0, extra = 0;
  if (depth > 0 && covered) {
    const double dx = std::cos(angle * radians), dy = std::sin(angle * radians);
    const double reach = std::min(depth, std::hypot(double(w), double(h)));
    const int add_x = int(std::ceil(std::abs(dx) * reach));
    const int add_y = int(std::ceil(std::abs(dy) * reach));
    if (dx < 0) box.x0 = std::max(0, box.x0 - add_x);
    else box.x1 = std::min(w, box.x1 + add_x);
    if (dy < 0) box.y0 = std::max(0, box.y0 - add_y);
    else box.y1 = std::min(h, box.y1 + add_y);
    p.origin = (dy < 0 ? box.y1-1 : box.y0)*w + (dx < 0 ? box.x1-1 : box.x0);
    p.du = dx < 0 ? -1 : 1;
    p.dv = dy < 0 ? -w : w;
    p.w = box.x1 - box.x0;
    p.h = box.y1 - box.y0;
    if (std::abs(dy) > std::abs(dx)) {
      std::swap(p.du, p.dv);
      std::swap(p.w, p.h);
    }
    const double major = std::max(std::abs(dx), std::abs(dy));
    p.reach = reach * major;
    p.slope = std::min(std::abs(dx), std::abs(dy)) / major;
    p.inv = p.slope < 1.e-12 ? 0 : 1 / p.slope;
    extra = d.allocate(size);
    d.zero(extra, size);
    if (rgba) {
      wall = d.allocate(size);
      d.zero(wall, size);
    }
    // Bound the work of any one kernel even at extreme angles/depths.
    const int chunk = std::max(1024, 16000000 / int(std::ceil(p.reach + 1)));
    for (int start = 0; start < p.w*p.h; start += chunk) {
      const int end = std::min(start+chunk, p.w*p.h);
      d.pixels("extrusion", end-start, p, face, extra, wall, start, end);
    }
  }
  if (side) {
    if (extra) d.get(side, extra, size);
    else std::fill_n(side, count, 0.f);
  }
  if (rgba || shading) {
    const auto image = rgba ? d.allocate(size*4) : 0;
    const auto shade = shading ? d.allocate(size) : 0;
    const auto base = rgba ? d.upload(color, single ? 16 : size*4) : 0;
    d.pixels("relief_color", count, p, face, dist, cpu_shade, shade, extra, wall,
             base, single, tint, image);
    d.get(rgba, image, size*4);
    d.get(shading, shade, size);
  }
}

}  // namespace motion::gpu
