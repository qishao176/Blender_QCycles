/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "shared.hh"

using namespace motion;
using namespace motion::scan;
using U64 = unsigned long long;

__device__ float unit(float x) { return fminf(1.f, fmaxf(0.f, x)); }
__device__ int index_1d() { return int(blockIdx.x * blockDim.x + threadIdx.x); }

extern "C" __global__ void paint(int width, int height, Paint p, const float *mask,
                                 const Color *base, bool mask_single, bool base_single, Color *dst)
{
  const int i = index_1d();
  if (i >= width * height) return;
  const double x = i % width + .5 - width * .5;
  const double y = i / width + .5 - height * .5;
  float t = 0;
  if (p.kind == 1) t = unit(float(.5 + (x * p.dx + (y * p.dy - p.shift)) / p.length));
  if (p.kind == 2) {
    const double dx = x - p.cx, dy = y - p.shift;
    t = unit(float(sqrt(dx * dx + dy * dy) / p.length));
  }
  const float weight = unit(mask[mask_single ? 0 : i]) * p.opacity;
  const float a = (1 - t) * unit(p.a.v[3]) * weight, b = t * unit(p.b.v[3]) * weight;
  const float k = fmaxf(0, 1 - (a + b));
  const Color under = base[base_single ? 0 : i];
  Color out;
  for (int c = 0; c < 3; ++c) out.v[c] = p.a.v[c] * a + p.b.v[c] * b + under.v[c] * k;
  out.v[3] = a + b + under.v[3] * k;
  dst[i] = out;
}

extern "C" __global__ void combine(int count, const float *a, const float *b, bool sa, bool sb,
                                   float *unite, float *subtract, float *intersect, float *diff)
{
  const int i = index_1d();
  if (i >= count) return;
  const float x = unit(a[sa ? 0 : i]), y = unit(b[sb ? 0 : i]);
  if (unite) unite[i] = fmaxf(x, y);
  if (subtract) subtract[i] = fmaxf(x - y, 0.f);
  if (intersect) intersect[i] = fminf(x, y);
  if (diff) diff[i] = fabsf(x - y);
}

/* One bounds update per occupied warp. Transparent pixels with nonzero RGB
 * still contribute to the scene-linear premultiplied compositor. */
extern "C" __global__ void bounds(int width, int height, const Color *image, int *box)
{
  const int i = index_1d();
  Color color{};
  if (i < width * height) color = image[i];
  const bool occupied = color.v[0] || color.v[1] || color.v[2] || color.v[3];
  if (!__any_sync(0xffffffff, occupied)) return;
  int x0 = occupied ? i % width : width, x1 = occupied ? x0 : -1;
  int y0 = occupied ? i / width : height, y1 = occupied ? y0 : -1;
  for (int j = 16; j; j /= 2) {
    x0 = min(x0, __shfl_down_sync(0xffffffff, x0, j));
    y0 = min(y0, __shfl_down_sync(0xffffffff, y0, j));
    x1 = max(x1, __shfl_down_sync(0xffffffff, x1, j));
    y1 = max(y1, __shfl_down_sync(0xffffffff, y1, j));
  }
  if ((threadIdx.x & 31) == 0) {
    atomicMin(box, x0);
    atomicMin(box + 1, y0);
    atomicMax(box + 2, x1);
    atomicMax(box + 3, y1);
  }
}

/* Sequential launches on the same stream preserve copy-over-copy order. */
extern "C" __global__ void repeat_image(int w, int h, Copy p, const Color *src, Color *dst)
{
  const int i = index_1d();
  if (i >= p.width * p.height) return;
  const int x = p.x + i % p.width, y = p.y + i / p.width;
  const double u = p.px + ((x - p.tx) * p.c + (y - p.ty) * p.s) / p.scale;
  const double v = p.py + ((y - p.ty) * p.c - (x - p.tx) * p.s) / p.scale;
  if (u <= -1 || v <= -1 || u >= w || v >= h) return;
  const int a = int(floor(u)), d = int(floor(v));
  Color color{};
  for (int j = d; j <= d + 1; ++j) {
    for (int k = a; k <= a + 1; ++k) {
      if (j < 0 || j >= h || k < 0 || k >= w) continue;
      const float weight = p.opacity * float((1 - fabs(j - v)) * (1 - fabs(k - u)));
      const Color sample = src[j * w + k];
      for (int ch = 0; ch < 4; ++ch) color.v[ch] += sample.v[ch] * weight;
    }
  }
  const float remain = 1 - unit(color.v[3]);
  const Color under = dst[y * w + x];
  for (int ch = 0; ch < 4; ++ch) color.v[ch] += under.v[ch] * remain;
  dst[y * w + x] = color;
}

extern "C" __global__ void compose(int count, const float *fill, const float *stroke,
                                   Color fc, Color sc, float opacity, Color *dst)
{
  const int i = index_1d();
  if (i >= count) return;
  const float s = stroke ? stroke[i] * unit(sc.v[3]) : 0;
  const float f = fill ? fill[i] * unit(fc.v[3]) * (1 - s) : 0;
  Color out;
  for (int c = 0; c < 3; ++c) out.v[c] = (fc.v[c] * f + sc.v[c] * s) * opacity;
  out.v[3] = (f + s) * opacity;
  dst[i] = out;
}

/* Every warp handles one scanline at the same 32 vertical subpixel positions
 * as the CPU. Interleave its scratch slots to keep accesses coalesced. */
struct List {
  Span *base;
  __device__ Span &operator[](int i) { return base[32 * i]; }

  __device__ void sift(int root, int count)
  {
    const Span top = (*this)[root];
    for (int child = root * 2 + 1; child < count; child = root * 2 + 1) {
      if (child + 1 < count && (*this)[child].l < (*this)[child + 1].l) ++child;
      if (top.l >= (*this)[child].l) break;
      (*this)[root] = (*this)[child];
      root = child;
    }
    (*this)[root] = top;
  }
  __device__ void sort(int count)
  {
    if (count < 22) {
      for (int i = 1; i < count; ++i) {
        const Span s = (*this)[i];
        int j = i;
        while (j && (*this)[j - 1].l > s.l) {
          (*this)[j] = (*this)[j - 1];
          --j;
        }
        (*this)[j] = s;
      }
      return;
    }
    for (int i = count / 2 - 1; i >= 0; --i) sift(i, count);
    for (int end = count - 1; end > 0; --end) {
      const Span s = (*this)[end];
      (*this)[end] = (*this)[0];
      (*this)[0] = s;
      sift(0, end);
    }
  }
};

/* Fixed-point signed differences modulo 2^64 make overlapping endpoint
 * updates independent of execution order. The scan is always within [0,32]. */
__device__ void interval(U64 *delta, int w, double l, double r)
{
  l = fmax(0., l);
  r = fmin(double(w), r);
  if (r <= l) return;
  const int a = int(l), b = int(r);
  const U64 u = fraction(l - a), v = fraction(r - b);
  atomicAdd(delta + a, one - u);
  atomicAdd(delta + a + 1, u);
  atomicAdd(delta + b, v - one);
  atomicAdd(delta + b + 1, 0ull - v);
}

extern "C" __global__ void coverage(int w, int start, int stop, int offset, const Edge *edges,
                                    const int *rows, const int *index, Span *scratch, U64 *delta,
                                    int mode, int *error)
{
  const int row = start + index_1d() / 32;
  if (row >= stop || rows[row] == rows[row + 1]) return;
  const int lane = threadIdx.x & 31;
  const double y = row + (lane + .5) / 32;
  List spans{scratch + 32 * (rows[row] - offset) + lane};
  int n = 0;
  Span pending{};
  bool have_pending = false;
  for (int j = rows[row]; j < rows[row + 1]; ++j) {
    const Edge &e = edges[index[j]];
    if (mode == 2) {
      Span span;
      if ((e.ra || e.rb) && e.capsule(y, span)) {
        // Adjacent capsules normally overlap. Union each connected run in
        // registers before the global sort, even for reversed paths.
        if (have_pending && span.l <= pending.r && span.r >= pending.l) {
          pending.l = fmin(pending.l, span.l);
          pending.r = fmax(pending.r, span.r);
        }
        else {
          if (have_pending) spans[n++] = pending;
          pending = span;
          have_pending = true;
        }
      }
    }
    else if (e.closed && y >= e.a.y && y < e.b.y) {
      const double t = (y - e.a.y) / (e.b.y - e.a.y);
      spans[n++] = {e.a.x + t * (e.b.x - e.a.x), double(e.winding)};
    }
  }
  if (have_pending) spans[n++] = pending;
  if (!n) return;
  spans.sort(n);
  U64 *dst = delta + row * (w + 2);
  if (mode == 2) {
    Span current = spans[0];
    for (int i = 1; i < n; ++i) {
      const Span s = spans[i];
      if (s.l > current.r) {
        interval(dst, w, current.l, current.r);
        current = s;
      }
      else current.r = fmax(s.r, current.r);
    }
    interval(dst, w, current.l, current.r);
  }
  else if (mode == 1) {
    int winding = 0;
    double from = 0;
    for (int i = 0; i < n; ++i) {
      const Span s = spans[i];
      if (!winding) from = s.l;
      winding += int(s.r);
      if (!winding) interval(dst, w, from, s.l);
    }
    if (winding) atomicExch(error, 1);
  }
  else {
    if (n & 1) atomicExch(error, 1);
    for (int i = 1; i < n; i += 2) interval(dst, w, spans[i - 1].l, spans[i].l);
  }
}

__device__ U64 prefix(U64 x)
{
  for (int d = 1; d < 32; d <<= 1) {
    const U64 v = __shfl_up_sync(0xffffffff, x, d);
    if ((threadIdx.x & 31) >= d) x += v;
  }
  return x;
}

extern "C" __global__ void integrate(int w, const U64 *delta, float *mask)
{
  __shared__ U64 sums[32];
  const int t = threadIdx.x, lane = t & 31, warp = t / 32;
  const int row = blockIdx.x;
  U64 carry = 0;
  for (int x = t; x - t < w; x += blockDim.x) {
    U64 p = prefix(x < w ? delta[row * (w + 2) + x] : 0);
    if (lane == 31) sums[warp] = p;
    __syncthreads();
    if (!warp) {
      const U64 sum = prefix(lane < blockDim.x / 32 ? sums[lane] : 0);
      sums[lane] = sum;
    }
    __syncthreads();
    if (warp) p += sums[warp - 1];
    if (x < w) mask[row * w + x] = float(p + carry) * (1.f / (32.f * one));
    carry += sums[blockDim.x / 32 - 1];
    __syncthreads();
  }
}

extern "C" __global__ void face_bounds(int w, int h, const float *fill, const float *stroke,
                                       float *face, int *box)
{
  const int i = index_1d();
  const bool valid = i < w * h;
  const float a = valid ? unit(fmaxf(fill[i], stroke ? stroke[i] : 0.f)) : 0;
  if (valid) face[i] = a;
  if (!__any_sync(0xffffffff, a > 0)) return;
  int x0 = a > 0 ? i % w : w, x1 = a > 0 ? x0 + 1 : 0;
  int y0 = a > 0 ? i / w : h, y1 = a > 0 ? y0 + 1 : 0;
  for (int j = 16; j; j /= 2) {
    x0 = min(x0, __shfl_down_sync(0xffffffff, x0, j));
    y0 = min(y0, __shfl_down_sync(0xffffffff, y0, j));
    x1 = max(x1, __shfl_down_sync(0xffffffff, x1, j));
    y1 = max(y1, __shfl_down_sync(0xffffffff, y1, j));
  }
  if ((threadIdx.x & 31) == 0) {
    atomicMin(box, x0);
    atomicMin(box + 1, y0);
    atomicMax(box + 2, x1);
    atomicMax(box + 3, y1);
  }
}

__device__ float sample_distance(Relief p, const float *dist, int x, int y)
{
  return x < p.x0 || x >= p.x1 || y < p.y0 || y >= p.y1 ? -.5f : dist[y * p.width + x];
}

/* Each directional chamfer sweep is a relaxation on an acyclic graph. Each
 * edge adds at least one pixel of distance. No influence from beyond bevel+4
 * steps can lower a distance initialized to bevel+3. */
extern "C" __global__ void chamfer(Relief p, const float *face, const float *src,
                                   float *dst, int s)
{
  const int k = index_1d(), width = p.x1 - p.x0;
  if (k >= width * (p.y1 - p.y0)) return;
  const int x = p.x0 + k % width, y = p.y0 + k / width, i = y * p.width + x;
  if (!face[i]) {
    dst[i] = -.5f;
    return;
  }
  if (!src) {
    dst[i] = float(p.bevel + 3);
    return;
  }
  auto sample = [&](int u, int v) { return sample_distance(p, src, u, v); };
  float d = fminf(src[i], 1 + fminf(sample(x - s, y), sample(x, y - s)));
  d = fminf(d, 1.41421356f + fminf(sample(x - 1, y - s), sample(x + 1, y - s)));
  d = fminf(d, 2.23606798f + fminf(
      fminf(sample(x - 2, y - s), sample(x + 2, y - s)),
      fminf(sample(x - 1, y - 2*s), sample(x + 1, y - 2*s))));
  dst[i] = d <= .5f ? fminf(d, face[i] - .5f) : d;
}

__device__ float normal_light(Relief p, const float *dist, int x, int y)
{
  const double d = dist[y * p.width + x];
  if (d >= p.bevel + .5) return 1.f;
  auto sample = [&](int u, int v) { return sample_distance(p, dist, u, v); };
  const double tl = sample(x-1, y+1), tr = sample(x+1, y+1);
  const double bl = sample(x-1, y-1), br = sample(x+1, y-1);
  const double nx = tl + bl - tr - br + 2 * (sample(x-1, y) - sample(x+1, y));
  const double ny = bl + br - tl - tr + 2 * (sample(x, y-1) - sample(x, y+1));
  const double mag = sqrt(nx*nx + ny*ny);
  if (mag <= 1.e-5) return 1.f;
  const double a = fmax(0., d-.5), b = fmin(p.bevel, d+.5);
  const double amount = (b-a)*(1-.5*(b+a)/p.bevel)/fmax(1.e-6, d+.5-a);
  const double dot = (p.lx*nx + p.ly*ny)/mag;
  return float(fmin(1.7, fmax(.3, 1. + .7 * amount * dot)));
}

__device__ float side_light(Relief p, const float *face, int idx)
{
  const int x = idx % p.width, y = idx / p.width;
  double nx = 0, ny = 0;
  for (int v = -3; v <= 3; ++v) {
    if (y+v < 0 || y+v >= p.height) continue;
    for (int u = -3; u <= 3; ++u) {
      if (x+u < 0 || x+u >= p.width) continue;
      const double m = face[(y+v)*p.width + x+u] * max(0, 11-u*u-v*v);
      nx -= u*m;
      ny -= v*m;
    }
  }
  const double len = sqrt(nx*nx + ny*ny);
  return len > 1.e-5 ? float(.93 + .72 * (nx*p.lx + ny*p.ly)/len) : 1.f;
}

/* Integrate a ray backwards from the output pixel. A farther source contributes
 * only where it beats the current maximum, and only until it leaves the finite
 * extrusion interval. Equal-height peaks keep the nearest source's lighting.
 * This is the parallel counterpart of the CPU's forward monotone queue. */
extern "C" __global__ void extrusion(Relief p, const float *face, float *side, float *wall,
                                     int start, int stop)
{
  const int pos = start + index_1d();
  if (pos >= stop) return;
  const int x = pos % p.w, y = pos / p.w;
  const int idx = p.origin + x*p.du + y*p.dv;
  const float a = face[idx];
  if (a >= 1) return;
  const bool axis = p.inv == 0;
  const int samples = axis ? 1 : 8;
  const int first = axis ? y : int(floor((y - p.slope*(x+1))*samples));
  const int end = axis ? y+1 : int(ceil((y+1 - p.slope*x)*samples));
  float coverage = a, lighting = 0;
  for (int ray = first; ray < end; ++ray) {
    const double b = (ray + .5)/samples;
    const double entry = axis ? x : fmax(double(x), (y-b)*p.inv);
    const double exit = axis ? x+1. : fmin(x+1., (y+1.-b)*p.inv);
    if (exit <= entry) continue;
    int u = x, v = y;
    double high = entry;
    float peak = a;
    double brightness = 0, extra = 0;
    for (;;) {
      const double tx = u, ty = axis ? -1. : (v-b)*p.inv;
      u -= tx >= ty;
      v -= ty >= tx;
      if (u < 0 || v < 0 || high + p.reach <= entry) break;
      const int source = p.origin + u*p.du + v*p.dv;
      const float candidate = face[source];
      if (candidate > peak) {
        const double duration = fmin(exit, high + p.reach) - entry;
        extra += (candidate - peak)*duration;
        if (wall) {
          const double next = double(candidate - a)*side_light(p, face, source);
          lighting += float((next - brightness)*duration/samples);
          brightness = next;
        }
        peak = candidate;
        if (peak >= 1) break;
      }
      high = axis ? u : fmax(double(u), (v-b)*p.inv);
    }
    coverage += float(extra/samples);
  }
  side[idx] = unit(unit(coverage)-a);
  if (wall) wall[idx] = lighting;
}

extern "C" __global__ void relief_color(Relief p, const float *face, const float *dist,
                                        const float *cpu_shade, float *shading, const float *side,
                                        const float *wall, const Color *color, bool single,
                                        Color tint, Color *dst)
{
  const int i = index_1d();
  if (i >= p.width * p.height) return;
  const float f = face[i], s = side ? side[i] : 0;
  const float shade = !f ? 0 : cpu_shade ? cpu_shade[i] :
                      dist ? normal_light(p, dist, i % p.width, i / p.width) : 1;
  if (shading) shading[i] = shade;
  if (dst) {
    const Color c = color[single ? 0 : i];
    const float a = single ? f * unit(c.v[3]) : fminf(f, unit(c.v[3]));
    const float factor = single ? a : c.v[3] > 0 ? a / c.v[3] : 0.f;
    const float b = s * unit(tint.v[3]);
    const float intensity = wall ? fminf(1.65f*s, wall[i])*unit(tint.v[3]) : 0;
    Color out;
    for (int ch = 0; ch < 3; ++ch) out.v[ch] = c.v[ch]*factor*shade + tint.v[ch]*intensity;
    out.v[3] = unit(a+b);
    dst[i] = out;
  }
}
