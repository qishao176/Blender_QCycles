/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "raster.hh"

namespace motion {
constexpr double tau = 6.283185307179586;

struct Style {
  double offset, dash, gap, phase, taper_start, taper_end, wave, wavelength;
  double corner, pucker, twist, zigzag, ridges, wiggle, seed, time;
};

inline Point mix(Point a, Point b, double t)
{
  return {a.x + (b.x-a.x)*t, a.y + (b.y-a.y)*t};
}

inline double distance(Point a, Point b)
{
  return std::hypot(a.x-b.x, a.y-b.y);
}

// Replace only straight-sided corners. Leave edited Bezier tangents intact.
inline void round_polygon(Contour &path, double radius)
{
  if (radius <= 0) return;
  const auto &src = path.knots;
  std::vector<Knot> dst;
  const size_t n = src.size();
  for (size_t i = 0; i < n; ++i) {
    const auto &p = src[i], &left = src[(i+n-1)%n], &right = src[(i+1)%n];
    Point v = p.co, u = left.co, w = right.co;
    const double a = distance(v,u), b = distance(v,w);
    if ((!path.cyclic && (!i || i+1 == n)) || std::min(a,b) < 1e-6 ||
        !scan::near_chord(p.left,u,v) || !scan::near_chord(left.right,u,v) ||
        !scan::near_chord(p.right,v,w) || !scan::near_chord(right.left,v,w)) {
      dst.push_back(p);
      continue;
    }
    const double dot = ((u.x-v.x)*(w.x-v.x) + (u.y-v.y)*(w.y-v.y))/(a*b);
    const double angle = std::acos(std::clamp(dot,-1.,1.))*.5;
    if (angle < 1e-5 || angle > tau*.25-1e-5) {
      dst.push_back(p);
      continue;
    }
    const double d = std::min(.499*std::min(a,b), radius/std::tan(angle));
    const double h = (4./3.)*std::tan(angle)*std::tan((tau*.25-angle)*.5);
    Point l = mix(v,u,d/a), r = mix(v,w,d/b);
    dst.push_back({l,l,mix(l,v,h),p.radius});
    dst.push_back({mix(r,v,h),r,r,p.radius});
  }
  // Straight sides must not retain the old vector handles beyond a new corner.
  for (size_t i = 0; i < dst.size()-(path.cyclic ? 0 : 1); ++i) {
    auto &a = dst[i], &b = dst[(i+1)%dst.size()];
    auto aligned = [](Point p, Point u, Point v) {
      return std::abs((p.x-u.x)*(v.y-u.y)-(p.y-u.y)*(v.x-u.x)) <= 1e-5*distance(u,v);
    };
    if (aligned(a.right,a.co,b.co) && aligned(b.left,a.co,b.co)) {
      a.right = a.co;
      b.left = b.co;
    }
  }
  path.knots.swap(dst);
}

inline double noise(uint32_t n)
{
  n ^= n >> 16;
  n *= 0x7feb352du;
  n ^= n >> 15;
  n *= 0x846ca68bu;
  n ^= n >> 16;
  return double(n)/2147483648. - 1.;
}

inline bool deform(std::vector<Contour> &paths, const Style &s)
{
  if (!(s.ridges >= 1 && s.ridges <= 256 && std::abs(s.seed) <= 1e8 &&
        std::abs(s.time) <= 1e8 && std::abs(s.twist) <= 1e8 && std::abs(s.pucker) <= 100))
    return false;
  const int cuts = s.zigzag ? 2*int(std::round(s.ridges)) : 1;
  const double tick = std::floor(s.time), t = s.time-tick;
  const double ease = t*t*(3-2*t);
  const uint32_t seed = uint32_t(int64_t(s.seed)) + uint32_t(int64_t(tick))*971u;
  size_t remaining = 262145;
  for (auto &path : paths) {
    auto &v = path.knots;
    const size_t n = v.size();
    if (n*cuts > remaining) return false;
    if (cuts > 1) {
      std::vector<Knot> tmp;
      for (size_t i = 0; i < n; ++i) {
        const auto &a = v[i], &b = v[(i+1)%n];
        tmp.push_back({a.co,a.co,a.co,a.radius});
        if (i+1 == n && !path.cyclic) break;
        for (int j = 1; j < cuts; ++j) {
          const double f = double(j)/cuts;
          const Point ab = mix(a.co,a.right,f), bc = mix(a.right,b.left,f), cd = mix(b.left,b.co,f);
          const Point l = mix(ab,bc,f), r = mix(bc,cd,f);
          Point p = mix(l,r,f);
          const double length = distance(l,r);
          if (length > 1e-9) {
            const double k = (j%2 ? s.zigzag : -s.zigzag)/length;
            p.x -= (r.y-l.y)*k;
            p.y += (r.x-l.x)*k;
          }
          tmp.push_back({p,p,p,a.radius+(b.radius-a.radius)*f});
        }
      }
      v.swap(tmp);
    }
    round_polygon(path, s.corner);
    if (v.size() > remaining) return false;
    remaining -= v.size();
    if (!s.pucker && !s.twist && !s.wiggle) continue;
    Point center{};
    for (const auto &p : v) {
      center.x += p.co.x/v.size();
      center.y += p.co.y/v.size();
    }
    double extent = 1e-6;
    for (const auto &p : v) extent = std::max(extent,distance(p.co,center));
    for (size_t i = 0; i < v.size(); ++i) {
      auto &p = v[i];
      auto jitter = [&](uint32_t axis) {
        const uint32_t id = seed + uint32_t(i)*2311u + axis + uint32_t(remaining);
        return s.wiggle*((1-ease)*noise(id)+ease*noise(id+971u));
      };
      const double x = jitter(0), y = jitter(1);
      auto transform = [&](Point a, double amount) {
        const double angle = s.twist*distance(center,a)/extent;
        const double dx = (a.x-center.x)*amount, dy = (a.y-center.y)*amount;
        return Point{center.x+dx*std::cos(angle)-dy*std::sin(angle)+x,
                     center.y+dy*std::cos(angle)+dx*std::sin(angle)+y};
      };
      p.co = transform(p.co, 1-s.pucker);
      p.left = transform(p.left, 1+s.pucker);
      p.right = transform(p.right, 1+s.pucker);
    }
  }
  return true;
}

// Flatten once, then split by measured arc length. Do not remeasure a whole
// path for every dash. A single request has one shared subdivision/run budget.
struct StrokeBuilder {
  struct Sample { Point p; double r, length; };
  std::vector<Sample> samples;
  size_t visits = 524288, remaining = 262145;

  bool flatten(Point a, Point b, Point c, Point d, double ra, double rb, int depth = 0)
  {
    if (!visits || depth > 32) return false;
    --visits;
    if (scan::near_chord(b,a,d) && scan::near_chord(c,a,d) &&
        (ra == rb || distance(mix(a,d,1./3.), b)+distance(mix(a,d,2./3.), c)<.02)) {
      const double len = distance(a,d);
      if (len) samples.push_back({d,rb,samples.back().length+len});
      return true;
    }
    using scan::midpoint;
    const Point ab = midpoint(a,b), bc = midpoint(b,c), cd = midpoint(c,d);
    const Point l = midpoint(ab,bc), r = midpoint(bc,cd), mid = midpoint(l,r);
    const double rm = (ra+rb)*.5;
    return flatten(a,ab,l,mid,ra,rm,depth+1) && flatten(mid,r,cd,d,rm,rb,depth+1);
  }

  bool build(const Contour &path, const Style &s, double start, double end,
             std::vector<Contour> &out)
  {
    if (end <= start) return true;
    const auto &v = path.knots;
    samples.clear();
    samples.push_back({v.front().co,v.front().radius,0});
    for (size_t i = 0; i < v.size()-(path.cyclic ? 0 : 1); ++i) {
      const auto &a = v[i], &b = v[(i+1)%v.size()];
      if (!flatten(a.co,a.right,b.left,b.co,a.radius,b.radius)) return false;
    }
    const double length = samples.back().length;
    if (!length) return true;
    const double from = (start+s.offset-std::floor(start+s.offset))*length;
    const double span = (end-start)*length;
    const bool dashed = s.dash > 0 && s.gap > 0;
    const double period = s.dash+s.gap;
    if ((dashed && period < .01) || (s.wave && s.wavelength < .01)) return false;
    auto run = [&](double lo, double hi, double shift) {
      if (lo >= hi) return true;
      auto &line = out.emplace_back().knots;
      auto it = std::upper_bound(samples.begin(), samples.end(),lo,
          [](double a, const Sample &b) { return a < b.length; });
      for (double x = lo;;) {
        if (!remaining || it == samples.end()) return false;
        --remaining;
        const auto &a = *(it-1), &b = *it;
        const double f = (x-a.length)/(b.length-a.length);
        Point p = mix(a.p,b.p,f);
        const double u = std::clamp((x+shift-from)/span,0.,1.);
        double r = a.r+(b.r-a.r)*f;
        if (s.taper_start > 0) r *= std::min(1.,u/s.taper_start);
        if (s.taper_end > 0) r *= std::min(1.,(1-u)/s.taper_end);
        if (s.wave) r *= std::max(0.,1+s.wave*std::sin(tau*(x-s.phase)/s.wavelength));
        line.push_back({p,p,p,r});
        if (x >= hi) return true;
        double next = std::min(hi,b.length);
        if (s.wave) next = std::min(next,x+s.wavelength/32);
        for (double knot : {s.taper_start,1-s.taper_end}) {
          const double cut = from+knot*span-shift;
          if (cut > x && cut < next) next = cut;
        }
        if (next <= x) return false;
        if (next == b.length && next < hi) ++it;
        x = next;
      }
    };
    for (int lap = 0; lap < 2; ++lap) {
      const double shift = lap*length;
      const double lo = std::max(0.,from-shift), hi = std::min(length,from+span-shift);
      if (hi <= lo) continue;
      if (!dashed) {
        if (!run(lo,hi,shift)) return false;
        continue;
      }
      const double first = lo - std::fmod(std::fmod(lo-s.phase,period)+period,period);
      for (double x = first; x < hi; x += period) {
        if (!visits || x+period <= x) return false;
        --visits;
        if (!run(std::max(lo,x),std::min(hi,x+s.dash),shift)) return false;
      }
    }
    return true;
  }
};
}  // namespace motion
