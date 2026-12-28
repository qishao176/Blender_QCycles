/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <vector>

namespace motion {
namespace relief_detail {

constexpr double radians = 0.017453292519943295;

struct Box {
  int x0, y0, x1, y1;
};

/* Intersect parallel rays with the pixel grid. Along a ray the extruded
 * mask is a sliding maximum. A decreasing queue stores only peaks that can
 * still become visible. Each interval enters and leaves at most once. */
struct Peak {
  double until;
  float alpha;
  int index;
  float lighting;
};

/* Recover the wall's XY normal at the contour that contributes the ray.
 * A small moment filter keeps the light stable on shallow image-space slopes. */
inline float wall_light(const float *mask, int width, int height, int idx,
                        double lx, double ly)
{
  const int x = idx % width, y = idx / width;
  double nx = 0, ny = 0;
  for (int v = -3; v <= 3; ++v) {
    if (y+v < 0 || y+v >= height) continue;
    for (int u = -3; u <= 3; ++u) {
      if (x+u < 0 || x+u >= width) continue;
      const double m = mask[(y+v)*width + x+u] * std::max(0, 11-u*u-v*v);
      nx -= u*m;
      ny -= v*m;
    }
  }
  const double len = std::sqrt(nx*nx + ny*ny);
  return len > 1e-5 ? float(.93 + .72 * (nx*lx + ny*ly)/len) : 1.f;
}

inline void extrude(const float *face, float *side, Box box, int width, int height,
                    double depth, double angle, double light, float *rgba)
{
  const double lx = std::cos(light), ly = std::sin(light);
  const double dx = std::cos(angle), dy = std::sin(angle);
  const int add_x = int(std::ceil(std::abs(dx) * depth));
  const int add_y = int(std::ceil(std::abs(dy) * depth));
  if (dx < 0) {
    box.x0 = std::max(0, box.x0 - add_x);
  }
  else {
    box.x1 = std::min(width, box.x1 + add_x);
  }
  if (dy < 0) {
    box.y0 = std::max(0, box.y0 - add_y);
  }
  else {
    box.y1 = std::min(height, box.y1 + add_y);
  }

  /* Reflect and swap the scan axes so that the minor slope is in [0,1]. */
  const int origin = (dy < 0 ? box.y1 - 1 : box.y0) * width + (dx < 0 ? box.x1 - 1 : box.x0);
  int du = dx < 0 ? -1 : 1, dv = dy < 0 ? -width : width;
  int w = box.x1 - box.x0, h = box.y1 - box.y0;
  if (std::abs(dy) > std::abs(dx)) {
    std::swap(du, dv);
    std::swap(w, h);
  }
  const double major = std::max(std::abs(dx), std::abs(dy));
  const double reach = depth * major;
  const double slope = std::min(std::abs(dx), std::abs(dy)) / major;
  const bool axis = slope < 1e-12;
  const double inv = axis ? 0 : 1 / slope;
  const int samples = axis ? 1 : 8;
  std::vector<Peak> peaks(w + h);
  const int first = axis ? 0 : -int(std::ceil(slope * w * samples));
  for (int ray = first; ray < h * samples; ++ray) {
    const double intercept = (ray + 0.5) / samples;
    double t = intercept < 0 ? -intercept * inv : 0;
    if (t >= w) {
      continue;
    }
    int x = int(t), y = int(std::max(0.0, intercept));
    int head = 0, tail = 0;
    while (x < w && y < h) {
      const double tx = x + 1.0, ty = axis ? w + 1.0 : (y + 1.0 - intercept) * inv;
      const double stop = std::min(tx, ty);
      const int idx = origin + x * du + y * dv;
      const float a = face[idx];
      while (head < tail && peaks[tail - 1].alpha <= a) {
        --tail;
      }
      /* Integrate only the excess over the original coverage. This keeps
       * the face intact even for subpixel depths and translucent masks. */
      double extra = 0;
      while (head < tail && t < stop) {
        Peak &p = peaks[head];
        const double to = std::min(stop, p.until);
        if (to > t) {
          const double weight = (p.alpha - a) * (to - t);
          extra += weight;
          // Use the uncommitted red channel for lighting, no extra full-size plane.
          if (rgba) {
            if (p.lighting == 0) {
              p.lighting = wall_light(face, width, height, p.index, lx, ly);
            }
            rgba[size_t(idx)*4] += float(weight*p.lighting/samples);
          }
          t = to;
        }
        if (p.until <= stop) {
          ++head;
        }
      }
      if (extra > 0) {
        side[idx] += float(extra / samples);
      }
      if (a > 0) {
        peaks[tail++] = {stop + reach, a, idx, 0};
      }
      t = stop;
      x += tx <= ty;
      y += ty <= tx;
    }
  }
  for (int y = box.y0; y < box.y1; ++y) {
    for (int i = y * width + box.x0; i < y * width + box.x1; ++i) {
      side[i] = std::min(1.0f, side[i]);
    }
  }
}

/* Two sweeps of a 5x5 chamfer mask approximate the inward distance. The
 * exterior pixel centers sit half a pixel beyond the boundary. Fractional
 * coverage refines the boundary position at antialiased edges. */
inline void illuminate(const float *face, float *distance, float *shade, Box box,
                       int width, double bevel, double light)
{
  const auto sample = [&](int x, int y) {
    return x < box.x0 || x >= box.x1 || y < box.y0 || y >= box.y1 ?
               -0.5f : distance[y * width + x];
  };
  for (int s : {1, -1}) {
    for (int v = 0; v < box.y1 - box.y0; ++v) {
      const int y = s > 0 ? box.y0 + v : box.y1 - 1 - v;
      for (int u = 0; u < box.x1 - box.x0; ++u) {
        const int x = s > 0 ? box.x0 + u : box.x1 - 1 - u;
        const int i = y * width + x;
        if (face[i] == 0) {
          distance[i] = -0.5f;
          continue;
        }
        float d = s > 0 ? float(std::min(bevel + 3, 65536.0)) : distance[i];
        d = std::min(d, 1 + std::min(sample(x - s, y), sample(x, y - s)));
        d = std::min(d, 1.41421356f + std::min(sample(x - 1, y - s), sample(x + 1, y - s)));
        d = std::min(d, 2.23606798f + std::min(
            std::min(sample(x - 2, y - s), sample(x + 2, y - s)),
            std::min(sample(x - 1, y - 2 * s), sample(x + 1, y - 2 * s))));
        if (d <= 0.5f) {
          d = std::min(d, face[i] - 0.5f);
        }
        distance[i] = d;
      }
    }
  }

  const double lx = std::cos(light), ly = std::sin(light);
  for (int y = box.y0; y < box.y1; ++y) {
    for (int x = box.x0; x < box.x1; ++x) {
      const int i = y * width + x;
      const double d = distance[i];
      if (face[i] == 0 || d >= bevel + 0.5) {
        continue;
      }
      /* Outward Sobel normal. The horizontal component of a round fillet
       * falls linearly with inward distance. Average it over the pixel. */
      const double tl = sample(x - 1, y + 1), tr = sample(x + 1, y + 1);
      const double bl = sample(x - 1, y - 1), br = sample(x + 1, y - 1);
      const double nx = tl + bl - tr - br + 2 * (sample(x - 1, y) - sample(x + 1, y));
      const double ny = bl + br - tl - tr + 2 * (sample(x, y - 1) - sample(x, y + 1));
      const double mag = std::sqrt(nx * nx + ny * ny);
      if (mag > 1e-5) {
        const double a = std::max(0.0, d - 0.5);
        const double b = std::min(bevel, d + 0.5);
        const double amount = (b - a) * (1 - 0.5 * (b + a) / bevel) / std::max(1e-6, d + 0.5 - a);
        const double dot = (lx * nx + ly * ny) / mag;
        shade[i] = float(std::clamp(1.0 + 0.7 * amount * dot, 0.3, 1.7));
      }
    }
  }
}

}  // namespace relief_detail

/* Pixel-space 2.5D relief of an image mask, with +Y up. All planes are
 * tightly packed floats. mask may reuse side, which is written only after mask has
 * been copied to face. side includes the original face. */
inline bool relief(const float *mask, int width, int height, double depth, double angle_deg,
                   double bevel, double light_deg, float *face, float *side, float *shade, float *rgba)
{
  using namespace relief_detail;
  if (!mask || !face || !side || !shade || mask == face || mask == shade ||
      face == side || face == shade || side == shade ||
      width < 1 || height < 1 || width > 32768 || height > 32768 ||
      !std::isfinite(depth) || depth < 0 || !std::isfinite(bevel) || bevel < 0 ||
      !std::isfinite(angle_deg) || !std::isfinite(light_deg)) {
    return false;
  }
  Box box{width, height, 0, 0};
  const int count = width * height;
  for (int y = 0; y < height; ++y) {
    for (int x = 0; x < width; ++x) {
      const int i = y * width + x;
      if (!std::isfinite(mask[i])) {
        return false;
      }
      if (rgba) rgba[4*size_t(i)] = 0;
      face[i] = std::clamp(mask[i], 0.0f, 1.0f);
      if (face[i] > 0) {
        box.x0 = std::min(box.x0, x);
        box.x1 = std::max(box.x1, x + 1);
        box.y0 = std::min(box.y0, y);
        box.y1 = std::max(box.y1, y + 1);
      }
    }
  }
  std::fill_n(shade, count, 1.0f);
  if (bevel > 0 && box.x0 < box.x1) {
    illuminate(face, side, shade, box, width, bevel, std::remainder(light_deg, 360.0) * radians);
  }
  std::copy_n(face, count, side);
  if (depth > 0 && box.x0 < box.x1) {
    /* A longer sweep can never reach another pixel inside this image. */
    const double reach = std::min(depth, std::hypot(double(width), double(height)));
    extrude(face, side, box, width, height, reach, std::remainder(angle_deg, 360.0) * radians,
            std::remainder(light_deg, 360.0) * radians, rgba);
  }
  return true;
}

}  // namespace motion
