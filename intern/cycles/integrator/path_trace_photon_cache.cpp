/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include <algorithm>
#include <bit>
#include <cstring>
#include <iterator>

#include "integrator/path_trace.h"
#include "integrator/render_scheduler.h"
#include "scene/integrator.h"
#include "scene/lightgroup_pass.h"
#include "scene/lpe.h"
#include "scene/scene.h"
#include "session/display_driver.h"
#include "session/full_buffer.h"
#include "session/tile.h"
#include "util/log.h"
#include "util/math.h"
#include "util/progress.h"
#include "util/scoped_defer.h"
#include "util/tbb.h"

CCL_NAMESPACE_BEGIN

void CausticFilm::store(const float *src, const size_t count, const char *label)
{
  size_ = count;
  blocks_.resize((count + 63) / 64);
  size_t kept = 0;
  for (size_t i = 0; i < blocks_.size(); ++i) {
    uint64_t mask = 0;
    const size_t length = std::min(size_t(64), count - i * 64);
    for (size_t j = 0; j < length; ++j) {
      mask |= uint64_t(std::bit_cast<uint32_t>(src[i * 64 + j]) != 0) << j;
    }
    blocks_[i] = {mask, kept};
    kept += std::popcount(mask);
  }
  if ((count - kept) * sizeof(float) <= blocks_.size() * sizeof(Block)) {
    blocks_.free_memory();
    values_.assign(src, src + count);
  }
  else {
    values_.resize(kept);
    for (size_t i = 0; i < blocks_.size(); ++i) {
      size_t out = blocks_[i].offset;
      for (uint64_t bits = blocks_[i].mask; bits; bits &= bits - 1) {
        values_[out++] = src[i * 64 + std::countr_zero(bits)];
      }
    }
  }
  LOG_INFO << label << " full-frame storage: " << count * sizeof(float) << " -> "
           << values_.size() * sizeof(float) + blocks_.size() * sizeof(Block) << " bytes";
}

void CausticFilm::read(size_t start, const size_t count, float *dst) const
{
  assert(start <= size_ && count <= size_ - start);
  if (blocks_.empty()) {
    memcpy(dst, values_.data() + start, count * sizeof(float));
    return;
  }
  memset(dst, 0, count * sizeof(float));
  const size_t end = start + count;
  while (start < end) {
    const Block &block = blocks_[start / 64];
    const size_t shift = start % 64;
    const size_t length = std::min(64 - shift, end - start);
    uint64_t bits = (block.mask >> shift) & (UINT64_MAX >> (64 - length));
    size_t src = block.offset + std::popcount(block.mask & ((uint64_t(1) << shift) - 1));
    for (; bits; bits &= bits - 1) {
      dst[std::countr_zero(bits)] = values_[src++];
    }
    dst += length;
    start += length;
  }
}

void PathTrace::set_photon_cache_native(const bool enabled, const bool defer_map)
{
  photon_cache_native_ = enabled;
  for (auto &work : path_trace_works_) {
    work->set_photon_cache_native(enabled);
    if (defer_map) {
      work->release_photon_map();
    }
  }
  if (photon_reduce_work_) {
    photon_reduce_work_->set_photon_cache_native(enabled);
  }
}

void PathTrace::select_photon_lpe_program(const bool photon)
{
  KernelFilm &film = device_scene_->data.film;
  if (!film.lpe_independent_photon)
    return;
  film.lpe_state_offset = photon ? film.lpe_native_count : 0;
  film.lpe_state_count = photon ? film.lpe_photon_count : film.lpe_native_count;
  film.lpe_initial_low = photon ? film.lpe_photon_initial_low : film.lpe_native_initial_low;
  film.lpe_initial_extra_low = photon ? film.lpe_photon_initial_extra_low :
                                        film.lpe_native_initial_extra_low;
  film.lpe_initial_extra_high = photon ? film.lpe_photon_initial_extra_high :
                                         film.lpe_native_initial_extra_high;
  film.lpe_initial_high = photon ? film.lpe_photon_initial_high : film.lpe_native_initial_high;
  film.lpe_shadow_count = photon ? 0 : film.lpe_native_shadow_count;
  device_->const_copy_to("data", &device_scene_->data, sizeof(KernelData));
}

void PathTrace::set_photon_estimator(const int estimator, const bool final_phase)
{
  select_photon_lpe_program(estimator == 1);
  photon_estimator_ = estimator;
  photon_final_phase_ = final_phase;
  for (auto &work : path_trace_works_) {
    work->set_photon_estimator(estimator);
  }
  if (photon_reduce_work_) {
    photon_reduce_work_->set_photon_estimator(estimator);
  }
}

static KernelFilm compact_photon_film(const KernelFilm &source,
                                      const vector<int> &offsets,
                                      const int stride)
{
  KernelFilm film = source;
  const auto remap = [&](const int offset) {
    return offset >= 0 && offset < int(offsets.size()) ? offsets[offset] : PASS_UNUSED;
  };
  film.pass_combined = remap(source.pass_combined);
  film.pass_depth = remap(source.pass_depth);
  film.pass_position = remap(source.pass_position);
  film.pass_normal = remap(source.pass_normal);
  film.pass_roughness = remap(source.pass_roughness);
  film.pass_motion = remap(source.pass_motion);
  film.pass_motion_weight = remap(source.pass_motion_weight);
  film.pass_uv = remap(source.pass_uv);
  film.pass_object_id = remap(source.pass_object_id);
  film.pass_material_id = remap(source.pass_material_id);
  film.pass_diffuse_color = remap(source.pass_diffuse_color);
  film.pass_subsurface_color = remap(source.pass_subsurface_color);
  film.pass_subsurface_direct = remap(source.pass_subsurface_direct);
  film.pass_subsurface_indirect = remap(source.pass_subsurface_indirect);
  film.pass_glossy_color = remap(source.pass_glossy_color);
  film.pass_transmission_color = remap(source.pass_transmission_color);
  film.pass_diffuse_indirect = remap(source.pass_diffuse_indirect);
  film.pass_glossy_indirect = remap(source.pass_glossy_indirect);
  film.pass_transmission_indirect = remap(source.pass_transmission_indirect);
  film.pass_volume_indirect = remap(source.pass_volume_indirect);
  film.pass_diffuse_direct = remap(source.pass_diffuse_direct);
  film.pass_glossy_direct = remap(source.pass_glossy_direct);
  film.pass_transmission_direct = remap(source.pass_transmission_direct);
  film.pass_volume_direct = remap(source.pass_volume_direct);
  film.pass_volume_scatter = remap(source.pass_volume_scatter);
  film.pass_volume_scatter_denoised = remap(source.pass_volume_scatter_denoised);
  film.pass_volume_transmit = remap(source.pass_volume_transmit);
  film.pass_volume_transmit_denoised = remap(source.pass_volume_transmit_denoised);
  film.pass_volume_majorant = remap(source.pass_volume_majorant);
  film.pass_volume_majorant_sample_count = remap(source.pass_volume_majorant_sample_count);
  film.pass_emission = remap(source.pass_emission);
  film.pass_background = remap(source.pass_background);
  film.pass_ao = remap(source.pass_ao);
  film.pass_shadow_catcher = remap(source.pass_shadow_catcher);
  film.pass_shadow_catcher_sample_count = remap(source.pass_shadow_catcher_sample_count);
  film.pass_shadow_catcher_matte = remap(source.pass_shadow_catcher_matte);
  film.pass_render_time = remap(source.pass_render_time);
  film.pass_cryptomatte = remap(source.pass_cryptomatte);
  film.pass_adaptive_aux_buffer = remap(source.pass_adaptive_aux_buffer);
  film.pass_sample_count = remap(source.pass_sample_count);
  film.pass_mist = remap(source.pass_mist);
  film.pass_denoising_albedo = remap(source.pass_denoising_albedo);
  film.pass_denoising_specular_albedo = remap(source.pass_denoising_specular_albedo);
  film.pass_denoising_normal = remap(source.pass_denoising_normal);
  film.pass_denoising_roughness = remap(source.pass_denoising_roughness);
  film.pass_denoising_depth = remap(source.pass_denoising_depth);
  film.pass_denoising_backward_motion = remap(source.pass_denoising_backward_motion);
  film.pass_denoising_specular_motion = remap(source.pass_denoising_specular_motion);
  film.pass_aov_color = remap(source.pass_aov_color);
  film.pass_aov_value = remap(source.pass_aov_value);
  film.pass_lightgroup = remap(source.pass_lightgroup);
  /* The compact estimator keeps only the photon component. Component fields address
   * lookup rows, whose film offsets are remapped below. */
  for (const auto &split : lightgroup_split_pass_descriptors()) {
    if (split.pass_type != PASS_CAUSTICS) {
      *lightgroup_pass_offset(film, split.pass_type) = PASS_UNUSED;
    }
  }
  film.pass_bake_primitive = remap(source.pass_bake_primitive);
  film.pass_bake_seed = remap(source.pass_bake_seed);
  film.pass_bake_differential = remap(source.pass_bake_differential);
  film.pass_guiding_color = remap(source.pass_guiding_color);
  film.pass_guiding_probability = remap(source.pass_guiding_probability);
  film.pass_guiding_avg_roughness = remap(source.pass_guiding_avg_roughness);
  film.pass_photon_sample_count = remap(source.pass_photon_sample_count);
  film.pass_caustics = remap(source.pass_caustics);
#define GAUSSIAN_SURFACE_PASS(member, label, type) film.member = remap(source.member);
#include "kernel/film/gaussian_surface_passes_template.h"
  film.pass_stride = stride;
  film.photon_segment_stride = 0;
  film.photon_compact = 1;
  return film;
}

/* Soft region memberships, frozen before the first diffusion step. The remainder
 * is ambiguous (e.g. the intersection of two bands). The tensor stores the
 * doubled-angle normal multiplied by coherence, avoiding an eigenvector sign. */
struct PhotonColorRegion {
  float2 normal;
  float band;
  float noise;
  float uniform;
};

static PhotonColorRegion photon_color_region(const vector<float4> &signal,
                                             const vector<packed_float3> &guide,
                                             const int width,
                                             const int height,
                                             const int x,
                                             const int y,
                                             const float support)
{
  const float4 center = signal[size_t(y) * width + x];
  if (!(center.w > 0.0f)) {
    return {};
  }
  float3 sum = zero_float3();
  float color_square = 0.0f, power = 0.0f, power_square = 0.0f;
  float xx = 0.0f, xy = 0.0f, yy = 0.0f;
  int count = 0;
  /* A single photon footprint may color several adjacent pixels. Sample across
   * multiple footprints so a smooth but isolated blotch is not mistaken for a band. */
  const int span = clamp(min(width, height) / 80, 2, 10);
  int sites = 0;
  for (int j = y - 2 * span; j <= y + 2 * span; j += span) {
    for (int i = x - 2 * span; i <= x + 2 * span; i += span) {
      if (i < 0 || j < 0 || i >= width || j >= height) {
        continue;
      }
      ++sites;
      const size_t p = size_t(j) * width + i;
      const float4 a = signal[p];
      if (!(a.w > 0.0f)) {
        continue;
      }
      const float3 color = make_float3(a);
      sum += color;
      color_square += len_squared(color);
      /* Normalize local powers before computing the effective occupied fraction.
       * This is image support, not a count of photons or camera samples. */
      const float energy = min(a.w, center.w) / max(a.w, center.w);
      power += energy;
      power_square += sqr(energy);
      ++count;
      if (i > 0 && j > 0 && i + 1 < width && j + 1 < height &&
          signal[p - 1].w && signal[p + 1].w && signal[p - width].w && signal[p + width].w)
      {
        const float3 dx = float3(guide[p + 1]) - float3(guide[p - 1]);
        const float3 dy = float3(guide[p + width]) - float3(guide[p - width]);
        xx += len_squared(dx);
        xy += dot(dx, dy);
        yy += len_squared(dy);
      }
    }
  }
  const float3 mean = sum / float(count);
  const float variance = max(0.0f, color_square / float(count) - len_squared(mean));
  const float occupancy = saturatef(sqr(power) / (power_square * float(sites)));
  /* First-visible-query Gaussian neighbors, or just image evidence for an
   * estimator without this statistic. Do not infer spectra from RGB. */
  const float density = support >= 0.0f ? support / (support + 4.0f) : occupancy;
  const float evidence = sqrtf(occupancy * (0.35f + 0.65f * density));
  const float2 normal = make_float2(xx - yy, 2.0f * xy) / (xx + yy + 0.0005f);
  const float coherence = saturatef((len(normal) - 0.27f) / 0.54f);
  const float chroma = reduce_max(mean) - reduce_min(mean);
  const float saturated = saturatef((chroma - 0.13f) / 0.30f);
  const float consistency = 1.0f / (1.0f + variance / (0.001f + 0.5f * sqr(chroma)));
  /* A single colorful outlier has no continuation through the center. Look for
   * a matching pair across it, including diagonals, to retain sub-kernel bands. */
  float continuation = 0.0f;
  for (int d = 0; d < 4; ++d) {
    const int dx = d == 1 ? 0 : span;
    const int dy = d == 0 ? 0 : (d == 3 ? -span : span);
    if (x - dx < 0 || x + dx >= width || y - abs(dy) < 0 || y + abs(dy) >= height) {
      continue;
    }
    const float4 a = signal[size_t(y - dy) * width + x - dx];
    const float4 b = signal[size_t(y + dy) * width + x + dx];
    if (a.w && b.w) {
      const float error = max(len_squared(make_float3(a) - make_float3(center)),
                              len_squared(make_float3(b) - make_float3(center)));
      continuation = max(continuation, 1.0f / (1.0f + error / (0.001f + 0.25f * variance)));
    }
  }
  /* Directional continuity protects thin stripes even at low occupancy. A
   * locally saturated patch needs more evidence than a continuous stripe. */
  const float edge = coherence * (0.32f + 0.68f * continuation);
  const float stripe = max(edge, saturated * continuation * (1.0f - occupancy));
  const float band = max(stripe * (0.85f + 0.15f * evidence),
                         saturated * consistency * (0.45f + 0.55f * evidence));
  const float uniform = 1.0f / (1.0f + 540.0f * variance);
  const float noise = (1.0f - band) * (1.0f - uniform) *
                      saturatef(variance * (180.0f - 100.0f * density)) *
                      (1.0f - 0.30f * coherence);
  return {normal, band, noise, uniform};
}

/* Evaluate both endpoints with the same displacement, independent of the order
 * of traversal. The projection is squared, so tangent exchange survives while
 * exchange across the band normal falls off with step length. */
static float photon_color_conductance(const PhotonColorRegion &a,
                                      const PhotonColorRegion &b,
                                      const int dx,
                                      const int dy,
                                      const int stride,
                                      const float chroma,
                                      const float color_edge)
{
  const float band = sqr(max(a.band, b.band));
  const float noise = min(a.noise, b.noise);
  const float2 angle = make_float2(float(dx * dx - dy * dy), float(2 * dx * dy)) /
                       float(dx * dx + dy * dy);
  const float across = 0.5f * (1.0f + max(dot(a.normal, angle), dot(b.normal, angle)));
  const float coarse = saturatef((stride - 1.0f) * 0.25f);
  const float mixed = max(0.0f, 1.0f - band - noise - min(a.uniform, b.uniform));
  /* Smooth small variations within a band, sharply reduce the exchange
   * when the same step straddles a chromatic transition. */
  const float transition = chroma / (chroma + 0.035f);
  const float edge = color_edge * (1.0f - 0.85f * noise) + 1.6f * mixed +
                     band * transition * (12.0f + 65.0f * across + 55.0f * coarse);
  const float reach = 1.0f / (1.0f + coarse * (1.2f * band * across + 0.45f * mixed));
  return reach / sqr(1.0f + edge * chroma);
}

static void photon_color_guide(const vector<float4> &signal,
                               vector<packed_float3> &guide,
                               const int width,
                               const int height)
{
  parallel_for(0, height, [&](const int y) {
    for (int x = 0; x < width; ++x) {
      float3 sum = zero_float3();
      int count = 0;
      for (int j = max(0, y - 1); j <= min(height - 1, y + 1); ++j) {
        for (int i = max(0, x - 1); i <= min(width - 1, x + 1); ++i) {
          const float4 b = signal[size_t(j) * width + i];
          if (b.w > 0.0f) {
            sum += make_float3(b);
            ++count;
          }
        }
      }
      guide[size_t(y) * width + x] = sum / float(max(1, count));
    }
  });
}

/* Full-frame host filter. Each round reads a frozen image. Pairwise flux transfers
 * are antisymmetric, including the edge test, component limit and gap check. */
static bool denoise_photon_rgb(vector<float4> &signal,
                               const int width,
                               const int height,
                               vector<float> &gain,
                               const int strength,
                               const vector<float> &support,
                               const auto &cancelled)
{
  constexpr int strides[] = {1, 1, 2, 4, 8, 16, 24, 32};
  const int steps = clamp(strength, 1, int(std::size(strides)));
  const float strong = saturatef((steps - 5) / 3.0f);
  const float color_edge = 10.0f - 8.0f * strong;
  const float intensity_edge = 0.42f - 0.22f * strong;
  vector<packed_float3> guide(signal.size());
  vector<float4> next(steps == 1 ? 0 : signal.size());
  vector<PhotonColorRegion> regions(next.size());

  /* Use the gain storage for the original component magnitudes until the last
   * round. This bounds amplification even for cancelling light groups. */
  if (steps > 1) {
    parallel_for(0, height, [&](const int y) {
      for (int x = 0; x < width; ++x) {
        const size_t index = size_t(y) * width + x;
        const float4 a = signal[index];
        for (int c = 0; c < 3; ++c) {
          gain[3 * index + c] = fabsf(a[c]) * a.w;
        }
      }
    });
  }

  for (int step = 0; step < steps; ++step) {
    if (cancelled()) {
      return false;
    }
    const int stride = strides[step];
    const float intensity = (0.7f + 0.25f * strong) *
                            (stride == 1 ? 1.0f : 0.5f / sqrtf(float(stride)));
    /* Recompute the guide from the last round, excluding empty pixels. */
    photon_color_guide(signal, guide, width, height);

    if (step == 0 && steps > 1) {
      parallel_for(0, height, [&](const int y) {
        for (int x = 0; x < width; ++x) {
          const size_t p = size_t(y) * width + x;
          regions[p] = photon_color_region(
              signal, guide, width, height, x, y, support.empty() ? -1.0f : support[p]);
        }
      });
      if (cancelled()) {
        return false;
      }
    }

    parallel_for(0, height, [&](const int y) {
      for (int x = 0; x < width; ++x) {
        const size_t index = size_t(y) * width + x;
        const float4 a = signal[index];
        if (steps > 1) {
          next[index] = a;
        }
        if (!(a.w > 0.0f)) {
          continue;
        }
        const float3 center = float3(guide[index]);
        const float3 original = fabs(make_float3(a)) * a.w;
        float3 change = zero_float3();
        for (int j = y - stride; j <= y + stride; j += stride) {
          if (j < 0 || j >= height) {
            continue;
          }
          for (int i = x - stride; i <= x + stride; i += stride) {
            if (i < 0 || i >= width || (i == x && j == y)) {
              continue;
            }
            const size_t other = size_t(j) * width + i;
            const float4 b = signal[other];
            if (!(b.w > 0.0f)) {
              continue;
            }
            /* Long strides must also have support between the endpoints. */
            if (stride > 1 && !(signal[size_t((y + j) / 2) * width + (x + i) / 2].w > 0.0f)) {
              continue;
            }
            const float shared = min(a.w, b.w);
            const float ratio = shared / max(a.w, b.w);
            const float chroma = len_squared(center - float3(guide[other]));
            const float spatial = (x == i || y == j) ? 0.15f : 0.075f;
            const float weight = (steps == 1) ?
                                     spatial * sqr(saturatef((ratio - 0.20f) / 0.55f)) *
                                         sqr(saturatef(1.0f - 6.0f * chroma)) :
                                     spatial * saturatef((ratio - 0.025f) / 0.35f) *
                                         photon_color_conductance(regions[index],
                                                                  regions[other],
                                                                  i - x,
                                                                  j - y,
                                                                  stride,
                                                                  chroma,
                                                                  color_edge);
            if (!(weight > 0.0f)) {
              continue;
            }
            float mix = intensity * sqr(saturatef((ratio - intensity_edge) / 0.35f));
            if (steps > 1) {
              /* With little chromatic variation the color term is almost zero.
               * Denoise magnitude directly, with a shorter reach at coarse scales. */
              const float uniform = min(regions[index].uniform, regions[other].uniform);
              const float power_mix = (stride == 1 ? 0.90f + 0.05f * strong :
                                                     0.52f / sqrtf(float(stride))) *
                                      sqr(saturatef((ratio - 0.21f + 0.035f * strong) / 0.44f));
              mix += uniform * (power_mix - mix);
            }
            for (int c = 0; c < 3; ++c) {
              const float u = original[c], v = fabsf(b[c]) * b.w;
              if (!(min(u, v) > 0.0f) || (a[c] < 0.0f) != (b[c] < 0.0f)) {
                continue;
              }
              if (steps == 1) {
                /* Original single-step RGB filter at the lowest setting. */
                change[c] += weight * ((v - u) / max(u, v)) * (v < u ? v / u : 1.0f);
                continue;
              }
              /* Exchange chromaticity at the smaller amplitude. Only exchange
               * intensity across similar powers, less so at coarser scales. */
              const float color = shared * (fabsf(b[c]) - fabsf(a[c]));
              const float transfer = (1.0f - mix) * color + mix * (v - u);
              const float room = transfer < 0.0f ? 12.0f * gain[3 * other + c] - v :
                                                   12.0f * gain[3 * index + c] - u;
              change[c] += weight * copysignf(min(fabsf(transfer), max(0.0f, room)), transfer);
            }
          }
        }
        if (steps == 1) {
          for (int c = 0; c < 3; ++c) {
            gain[3 * index + c] = 1.0f + change[c];
          }
          continue;
        }
        float3 filtered = original + change;
        for (int c = 0; c < 3; ++c) {
          filtered[c] = copysignf(filtered[c], a[c]);
        }
        const float norm = reduce_add(fabs(filtered));
        if (norm > 0.0f && isfinite_safe(norm)) {
          next[index] = make_float4(filtered / norm, norm);
        }
      }
    });
    if (steps == 1) {
      return true;
    }
    signal.swap(next);
  }

  parallel_for(0, height, [&](const int y) {
    for (int x = 0; x < width; ++x) {
      const size_t index = size_t(y) * width + x;
      const float4 a = signal[index];
      for (int c = 0; c < 3; ++c) {
        float &factor = gain[3 * index + c];
        factor = factor > 0.0f ? fabsf(a[c]) * a.w / factor : 1.0f;
      }
    }
  });
  return true;
}

static void photon_color_input(FullBufferState::PhotonCacheResult &result,
                               const KernelFilm &compact,
                               const bool measure_support,
                               vector<float4> &signal,
                               vector<float> &support)
{
  const int width = result.params.width, height = result.params.height;
  const int stride = result.params.pass_stride;
  const int offset = result.offsets[result.native_film.pass_combined];
  const int sample = result.offsets[result.native_film.pass_sample_count];
  signal.resize(size_t(width) * height);
  const bool measured = measure_support && compact.pass_gaussian_query != PASS_UNUSED &&
                        compact.pass_gaussian_support != PASS_UNUSED;
  support.resize(measured ? signal.size() : 0);
  parallel_for(0, height, [&](const int y) {
    vector<float> row(size_t(width) * stride);
    result.pixels.read(size_t(y) * row.size(), row.size(), row.data());
    for (int x = 0; x < width; ++x) {
      const float *p = row.data() + size_t(x) * stride;
      const uint count = std::bit_cast<uint>(p[sample]);
      if (measured) {
        const float queries = p[compact.pass_gaussian_query];
        const float neighbors = p[compact.pass_gaussian_support];
        support[size_t(y) * width + x] = queries > 0.0f ? neighbors / queries : -1.0f;
      }
      const float3 rgb = make_float3(p[offset], p[offset + 1], p[offset + 2]);
      const float norm = reduce_add(fabs(rgb));
      signal[size_t(y) * width + x] = (count && norm > 0.0f && isfinite_safe(norm)) ?
                                          make_float4(rgb / norm, norm / float(count)) :
                                          zero_float4();
    }
  });
}

/* Blend one model evaluation with the original photon film. At level five
 * coherent stripes keep 40% of their input, ambiguous regions keep 22%,
 * and noisy or uniform regions keep 5%. Level eight is the full model. */
static float photon_optix_weight(const PhotonColorRegion &region, const int strength)
{
  const float flat = (1.0f - region.band) * region.uniform;
  const float mixed = max(0.0f, 1.0f - region.band - region.noise - flat);
  const float target = 0.60f * region.band + 0.78f * mixed + 0.95f * (flat + region.noise);
  return strength <= 5 ? target * (float(strength) / 5.0f) :
                         target + (1.0f - target) * (float(strength - 5) / 3.0f);
}

/* Use an isolated, unit-sample film. Neither the scene denoiser nor its temporal
 * guides see the photon image. Temporary device storage dies before camera tiles. */
static bool denoise_photon_image(FullBufferState::PhotonCacheResult &result,
                                 Denoiser &denoiser,
                                 const KernelFilm &compact,
                                 const int optix_strength)
{
  const BufferParams &src = result.params;
  vector<float> weights;
  if (optix_strength > 0 && optix_strength < 8) {
    vector<float4> signal;
    vector<float> support;
    photon_color_input(result, compact, true, signal, support);
    vector<packed_float3> guide(signal.size());
    photon_color_guide(signal, guide, src.width, src.height);
    if (denoiser.is_cancelled()) {
      return false;
    }
    weights.resize(signal.size());
    parallel_for(0, src.height, [&](const int y) {
      for (int x = 0; x < src.width; ++x) {
        const size_t i = size_t(y) * src.width + x;
        const PhotonColorRegion region = photon_color_region(
            signal, guide, src.width, src.height, x, y, support.empty() ? -1.0f : support[i]);
        weights[i] = photon_optix_weight(region, optix_strength);
      }
    });
    if (denoiser.is_cancelled()) {
      return false;
    }
  }
  const int offset = result.offsets[result.native_film.pass_combined];
  const int samples = result.offsets[result.native_film.pass_sample_count];
  BufferParams params;
  params.width = params.full_width = params.window_width = src.width;
  params.height = params.full_height = params.window_height = src.height;
  params.samples = 1;
  unique_ptr_vector<Pass> passes;
  for (const PassMode mode : {PassMode::NOISY, PassMode::DENOISED}) {
    unique_ptr<Pass> pass = make_unique<Pass>();
    pass->set_type(PASS_COMBINED);
    pass->set_mode(mode);
    passes.push_back(std::move(pass));
  }
  params.update_passes(passes);
  const int input = params.get_pass_offset(PASS_COMBINED);
  const int output = params.get_pass_offset(PASS_COMBINED, PassMode::DENOISED);
  RenderBuffers buffers(denoiser.get_denoiser_device());
  buffers.reset(params);
  if (!buffers.buffer.data() || denoiser.get_denoiser_device()->have_error()) {
    return false;
  }
  result.photon_gain.resize(size_t(src.width) * src.height * 3);
  parallel_for(0, src.height, [&](const int y) {
    vector<float> row(size_t(src.width) * src.pass_stride);
    result.pixels.read(size_t(y) * row.size(), row.size(), row.data());
    for (int x = 0; x < src.width; ++x) {
      const size_t i = size_t(y) * src.width + x;
      const float *p = row.data() + size_t(x) * src.pass_stride;
      const uint count = std::bit_cast<uint>(p[samples]);
      float *pixel = buffers.buffer.data() + i * params.pass_stride;
      for (int c = 0; c < 3; ++c) {
        const float v = count ? p[offset + c] / float(count) : 0.0f;
        /* Both HDR models operate on positive radiance. Keep the signed residual
         * in the raw film and do not amplify a near-cancelling light group. */
        result.photon_gain[3 * i + c] = pixel[input + c] =
            isfinite_safe(v) ? max(v, 0.0f) : 0.0f;
      }
      pixel[input + 3] = 1.0f;
    }
  });
  if (denoiser.is_cancelled()) {
    return false;
  }
  buffers.copy_to_device();
  if (!denoiser.denoise_buffer(params, params, &buffers, 1, true) ||
      !buffers.copy_from_device() || denoiser.get_denoiser_device()->have_error())
  {
    return false;
  }
  parallel_for(0, src.height, [&](const int y) {
    for (int x = 0; x < src.width; ++x) {
      const size_t i = size_t(y) * src.width + x;
      for (int c = 0; c < 3; ++c) {
        float &gain = result.photon_gain[3 * i + c];
        const float filtered = buffers.buffer.data()[i * params.pass_stride + output + c];
        /* Identical gains on all additive passes. Empty/negative components
         * stay untouched, and use the RGB filter's existing amplification bound. */
        gain = (gain > 0.0f && isfinite_safe(filtered)) ?
                   clamp(filtered / gain, 0.0f, 12.0f) :
                   1.0f;
        if (!weights.empty()) {
          gain = 1.0f + weights[i] * (gain - 1.0f);
        }
      }
    }
  });
  return true;
}

static bool denoise_photon_film(FullBufferState::PhotonCacheResult &result,
                                const int rgb_steps,
                                const KernelFilm &compact,
                                const auto &cancelled)
{
  const int width = result.params.width, height = result.params.height;
  vector<float4> signal;
  vector<float> support;
  photon_color_input(result, compact, rgb_steps > 1, signal, support);
  result.photon_gain.resize(signal.size() * (result.rgb_gain ? 3 : 1), 1.0f);
  if (result.rgb_gain) {
    return denoise_photon_rgb(signal, width, height, result.photon_gain, rgb_steps, support, cancelled);
  }
  parallel_for(0, height, [&](const int y) {
    for (int x = 0; x < width; ++x) {
      const size_t index = size_t(y) * width + x;
      const float4 a = signal[index];
      if (!(a.w > 0.0f)) {
        continue;
      }
      float change = 0.0f;
      for (int j = max(0, y - 1); j <= min(height - 1, y + 1); ++j) {
        for (int i = max(0, x - 1); i <= min(width - 1, x + 1); ++i) {
          const float4 b = signal[size_t(j) * width + i];
          if (!(b.w > 0.0f)) {
            continue;
          }
          const float chroma = sqr(a.x - b.x) + sqr(a.y - b.y) + sqr(a.z - b.z);
          const float ratio = min(a.w, b.w) / max(a.w, b.w);
          const float similarity = saturatef(1.0f - 24.0f * chroma) *
                                   saturatef((ratio - 0.35f) / 0.45f);
          const float spatial = (x == i || y == j) ? 0.125f : 0.0625f;
          change += spatial * sqr(similarity) * (b.w - a.w);
        }
      }
      result.photon_gain[index] = 1.0f + change / a.w;
    }
  });
  return true;
}

void PathTrace::render_photon_cache(const BufferParams &params,
                                    const string &native_filename,
                                    const bool denoise,
                                    const DenoiserType photon_denoiser,
                                    const int strength,
                                    const bool denoise_passes)
{
  if (native_filename.empty() || is_cancel_requested() || device_->have_error()) {
    return;
  }
  {
    const thread_scoped_lock lock(render_cancel_.mutex);
    if (render_cancel_.is_requested) {
      return;
    }
    render_cancel_.is_rendering = true;
  }
  SCOPED_DEFER([&]() {
    const thread_scoped_lock lock(render_cancel_.mutex);
    render_cancel_.is_rendering = false;
    render_cancel_.condition.notify_one();
  }());

  const KernelFilm native_film = device_scene_->data.film;
  FullBufferState::PhotonCacheResult result;
  result.native_film = native_film;
  result.rgb_gain = strength > 0 || photon_denoiser != DENOISER_NONE;
  const int segment = result.native_film.photon_segment_stride;
  if (!segment) {
    return;
  }
  const auto valid_offset = [segment](const int offset) {
    return offset >= 0 && offset < segment;
  };
  if (segment < 0 || int64_t(segment) * 3 != native_film.pass_stride ||
      device_scene_->photon_caustics_merge.size() != size_t(segment) ||
      !valid_offset(native_film.pass_sample_count) ||
      !valid_offset(native_film.pass_photon_sample_count))
  {
    device_->set_error("Invalid full-frame photon Film layout.");
    return;
  }
  result.offsets.resize(segment, PASS_UNUSED);
  result.merge.resize(segment);
  memcpy(result.merge.data(), device_scene_->photon_caustics_merge.data(), segment * sizeof(uint));

  vector<int> zero_lpe_offsets;
  for (size_t i = 0; i < device_scene_->lpe_states.size(); ++i) {
    const KernelLPEState &state = device_scene_->lpe_states.data()[i];
    if ((state.pass_offset != PASS_UNUSED && !valid_offset(state.pass_offset)) ||
        ((state.flags & LPE_SHADOW) && state.events != PASS_UNUSED && !valid_offset(state.events)))
    {
      device_->set_error("Invalid photon cache LPE pass offset.");
      return;
    }
    if (state.flags & LPE_SHADOW) {
      zero_lpe_offsets.push_back(state.pass_offset);
      zero_lpe_offsets.push_back(state.events);
    }
  }
  BufferParams compact = params;
  compact.passes.clear();
  int stride = 0;
  for (const BufferPass &pass : params.passes) {
    /* User-requested channels remain available. Remove the two duplicate estimator
     * films and final denoised outputs, retaining volume-guiding scratch if needed. */
    if (pass.offset == PASS_UNUSED || pass.type == PASS_PHOTON_SAMPLE_COUNT ||
        pass.type == PASS_ADAPTIVE_AUX_BUFFER ||
        (pass.mode == PassMode::DENOISED && pass.type != PASS_VOLUME_SCATTER &&
         pass.type != PASS_VOLUME_TRANSMIT))
    {
      continue;
    }
    if (denoise && denoise_passes &&
        (pass.type == PASS_CAUSTICS || pass.type == PASS_LPE || !pass.lightgroup.empty()))
    {
      for (int c = 0; c < min(3, pass.get_info().num_components); ++c) {
        if (valid_offset(pass.offset + c) && result.merge[pass.offset + c] == 1) {
          result.filtered_channels.push_back({pass.offset + c, c});
        }
      }
    }
    BufferPass packed = pass;
    /* Caustics are excluded from ordinary lightgroup lobes and selected-caster
     * shadows. These channels are identically zero in the photon estimator. */
    if ((!pass.lightgroup.empty() && pass.type != PASS_COMBINED && pass.type != PASS_CAUSTICS) ||
        (pass.type == PASS_LPE &&
         std::find(zero_lpe_offsets.begin(), zero_lpe_offsets.end(), pass.offset) !=
             zero_lpe_offsets.end()))
    {
      packed.offset = PASS_UNUSED;
      compact.passes.push_back(packed);
      continue;
    }
    packed.offset = stride;
    if (pass.offset < 0 || pass.offset > segment - pass.get_info().num_components) {
      device_->set_error("Photon pass exceeds its native Film segment.");
      return;
    }
    for (int c = 0; c < pass.get_info().num_components; ++c) {
      result.offsets[pass.offset + c] = stride++;
    }
    compact.passes.push_back(packed);
  }
  /* Reuse the Gaussian query's actual support, regardless of whether the user
   * exports diagnostics. Private slots exist only on the compact photon film. */
  const bool adaptive_optix = photon_denoiser == DENOISER_OPTIX && strength > 0 && strength < 8;
  const bool measure_support = denoise &&
                               (adaptive_optix || (photon_denoiser == DENOISER_NONE && strength > 1)) &&
                               device_scene_->data.integrator.use_gaussian_surface_density;
  const auto statistic = [&](const int offset, const char *name) {
    if (!measure_support || offset != PASS_UNUSED) {
      return valid_offset(offset) ? result.offsets[offset] : PASS_UNUSED;
    }
    BufferPass pass;
    pass.name = ustring(name);
    pass.type = PASS_GAUSSIAN_SURFACE_VALUE;
    pass.offset = stride++;
    compact.passes.push_back(pass);
    return pass.offset;
  };
  const int query = statistic(native_film.pass_gaussian_query, "__photon_query");
  const int support = statistic(native_film.pass_gaussian_support, "__photon_support");
  compact.update_passes();
  if (result.offsets[native_film.pass_sample_count] == PASS_UNUSED) {
    device_->set_error("Missing sample count in compact photon Film.");
    return;
  }
  compact.window_x = compact.window_y = 0;
  compact.window_width = compact.width;
  compact.window_height = compact.height;
  compact.update_offset_stride();

  vector<KernelLPEState> lpe_states(device_scene_->lpe_states.size());
  if (!lpe_states.empty()) {
    memcpy(lpe_states.data(),
           device_scene_->lpe_states.data(),
           lpe_states.size() * sizeof(KernelLPEState));
  }
  auto &device_split_offsets = device_scene_->lightgroup_split_index;
  vector<int> native_split_offsets(native_film.pass_lightgroup_photon != PASS_UNUSED ?
                                       device_split_offsets.size() :
                                       0);
  if (!native_split_offsets.empty()) {
    std::copy_n(
        device_split_offsets.data(), device_split_offsets.size(), native_split_offsets.begin());
  }
  const BufferParams original_tile = big_tile_params_;
  const bool native_mode = photon_cache_native_;
  /* All kernel globals and automaton offsets are restored even after cancellation.
   * The compact host result owns no scene pointers and survives device_free. */
  SCOPED_DEFER([&]() {
    device_free();
    big_tile_params_ = original_tile;
    device_scene_->data.film = native_film;
    if (!native_split_offsets.empty()) {
      std::copy(
          native_split_offsets.begin(), native_split_offsets.end(), device_split_offsets.data());
      device_split_offsets.copy_to_device();
    }
    if (!lpe_states.empty()) {
      memcpy(device_scene_->lpe_states.data(),
             lpe_states.data(),
             lpe_states.size() * sizeof(KernelLPEState));
      device_scene_->lpe_states.copy_to_device();
    }
    device_->const_copy_to("data", &device_scene_->data, sizeof(KernelData));
    set_photon_cache_native(native_mode);
    photon_preview_native_passes_.clear();
  }());

  device_free();
  device_scene_->data.film = compact_photon_film(
      result.native_film, result.offsets, compact.pass_stride);
  device_scene_->data.film.pass_gaussian_query = query;
  device_scene_->data.film.pass_gaussian_support = support;
  if (!native_split_offsets.empty()) {
    for (size_t i = 0; i < native_split_offsets.size(); i++) {
      const int offset = native_split_offsets[i];
      if (offset != PASS_UNUSED && !valid_offset(offset)) {
        device_->set_error("Invalid photon cache light group pass offset.");
        return;
      }
      device_split_offsets.data()[i] = offset == PASS_UNUSED ? PASS_UNUSED : result.offsets[offset];
    }
    device_split_offsets.copy_to_device();
  }
  for (size_t i = 0; i < lpe_states.size(); ++i) {
    KernelLPEState &state = device_scene_->lpe_states.data()[i];
    if (state.pass_offset != PASS_UNUSED) {
      state.pass_offset = result.offsets[state.pass_offset];
    }
    if ((state.flags & LPE_SHADOW) && state.events != PASS_UNUSED) {
      state.events = result.offsets[state.events];
    }
  }
  if (!lpe_states.empty()) {
    device_scene_->lpe_states.copy_to_device();
  }
  device_->const_copy_to("data", &device_scene_->data, sizeof(KernelData));
  select_photon_lpe_program(true);
  set_photon_cache_native(false);
  /* A preceding filtered frame can leave the native tile phase without
   * device records. Allocate again only when starting a new photon phase. */
  for (auto &work : path_trace_works_) {
    work->restore_photon_map();
  }
  big_tile_params_ = compact;
  render_state_.need_reset_params = true;

  const int sample_offset = render_scheduler_.get_sample_offset();
  /* The native subset may be shorter than the photon budget. Preserve its requested
   * extent through params.samples, supplied by Session specifically for this phase. */
  render_scheduler_.set_sample_params(
      params.samples, true, sample_offset, params.samples - sample_offset);
  render_scheduler_.reset(compact);
  render_scheduler_.set_limit_samples_per_update(0);
  LOG_INFO << "Photon cache: " << compact.width << "x" << compact.height
           << ", compact floats/pixel " << compact.pass_stride << ", tiled floats/pixel "
           << params.pass_stride << ", replicas " << path_trace_works_.size();
  progress_->set_status("Rendering Photon Cache");

  bool initialized = false;
  while (!is_cancel_requested() && !device_->have_error()) {
    RenderWork work = render_scheduler_.get_render_work();
    if (!work) {
      break;
    }
    if (!work.path_trace.num_samples) {
      update_photon_cache_display(work, work.tile.write);
      continue;
    }
    render_scheduler_.report_work_begin(work);
    init_render_buffers(work);
    initialized = true;
    render_init_kernel_execution();
    render_scheduler_.set_limit_samples_per_update(0);
    const bool use_guiding = device_scene_->data.integrator.use_guiding;
    if (use_guiding) {
      guiding_prepare_structures();
    }
    if (device_scene_->data.integrator.use_volumes) {
      const uint samples = render_scheduler_.get_num_rendered_samples();
      render_scheduler_.set_limit_samples_per_update(next_power_of_two(samples) - samples);
    }
    {
      SCOPED_DEFER(render_deinit_kernel_execution());
      /* The existing replica barrier freezes this epoch for all devices. No tree,
       * photon map or partial training update is exchanged between replicas here. */
      path_trace(work);
      if (is_cancel_requested() || device_->have_error()) {
        break;
      }
      if (use_guiding && device_scene_->data.integrator.train_guiding) {
        guiding_update_structures();
      }
      adaptive_sample(work);
      /* The tiled independent photon estimator reads its raw segment, whose volume
       * guide scratch remains zero. Keep the same proposal here: filtering this
       * compact raw film would silently enable a different photon guide. */
    }
    completed_buffer_samples_ = render_scheduler_.get_num_rendered_samples();
    update_photon_cache_display(work, work.tile.write);
    progress_update_if_needed(work);
    progress_->set_status("Rendering Photon Cache",
                          "Sample " + to_string(render_scheduler_.get_num_rendered_samples()) +
                              "/" + to_string(render_scheduler_.get_num_samples()));
    progress_->set_update();
  }
  if (!initialized || is_cancel_requested() || device_->have_error()) {
    return;
  }
  update_photon_cache_display(RenderWork(), true);
  PathTraceWork *aggregate = photon_replicas_ ? photon_reduce_work_.get() :
                                                path_trace_works_.front().get();
  if (device_scene_->data.film.cryptomatte_passes) {
    aggregate->init_execution();
    aggregate->cryptomatte_postproces();
    aggregate->deinit_execution();
  }
  if (!aggregate->copy_render_buffers_from_device()) {
    device_->set_error("Failed to read full-frame photon cache");
    return;
  }
  result.params = compact;
  const auto &buffer = aggregate->get_render_buffers()->buffer;
  result.pixels.store(buffer.data(), buffer.size(), "Photon");
  if (denoise) {
    if (!valid_offset(native_film.pass_combined) ||
        result.offsets[native_film.pass_combined] == PASS_UNUSED)
    {
      device_->set_error("Missing photon Combined pass for separate denoising.");
      return;
    }
    /* The host copy owns all raw sums. Free the device records and compact film
     * before any filtering or subsequent camera tiles. */
    for (auto &work : path_trace_works_) {
      work->release_photon_map();
    }
    if (photon_reduce_work_) {
      photon_reduce_work_->release_photon_map();
    }
    device_free();
    progress_->set_status("Denoising Photons");
    const auto cancelled = [this]() { return is_cancel_requested(); };
    DenoiserType effective = DENOISER_NONE;
    int steps = photon_denoiser == DENOISER_NONE ? strength : 0;
    int optix_strength = 0;
    if (photon_denoiser != DENOISER_NONE) {
      DenoiseParams options;
      options.use = true;
      options.type = photon_denoiser;
      options.passes = DENOISER_PASS_NONE;
      options.use_gpu = photon_denoiser == DENOISER_OPTIX;
      /* Follow the configured devices. An unavailable OptiX backend uses
       * Cycles' CPU OIDN fallback, without changing the camera denoiser. */
      Device *target = denoise_device_;
      if (options.type == DENOISER_OPTIX) {
        device_->foreach_device([&](Device *sub) {
          if (Denoiser::is_device_supported(DENOISER_OPTIX, sub->info)) {
            target = sub;
          }
        });
      }
      unique_ptr<Denoiser> filter = Denoiser::create(
          target, cpu_device_.get(), options, GraphicsInteropDevice());
      if (filter) {
        filter->is_cancelled_cb = cancelled;
        effective = filter->get_params().type;
        optix_strength = effective == DENOISER_OPTIX ? strength : 0;
        if (!filter->load_kernels(nullptr) ||
            !denoise_photon_image(result, *filter, device_scene_->data.film, optix_strength))
        {
          if (!cancelled() && !device_->have_error()) {
            device_->set_error("Independent photon denoising failed: " +
                               filter->get_denoiser_device()->error_message());
          }
          return;
        }
      }
      else {
        steps = 3;
      }
      if (effective != photon_denoiser) {
        LOG_WARNING << "Requested photon denoiser "
                    << denoiserTypeToHumanReadable(photon_denoiser) << " unavailable, using "
                    << (filter ? denoiserTypeToHumanReadable(effective) : "RGB 3");
      }
    }
    if (effective == DENOISER_NONE &&
        !denoise_photon_film(result, steps, device_scene_->data.film, cancelled))
    {
      return;
    }
    if (cancelled()) {
      return;
    }
    LOG_INFO << "Independent photon denoise completed, method "
             << (effective != DENOISER_NONE ? denoiserTypeToHumanReadable(effective) :
                                             (result.rgb_gain ? "RGB" : "Preserve Hue"))
             << ", RGB steps " << steps << ", channels "
             << result.filtered_channels.size() << ", OptiX strength " << optix_strength
             << ", adaptive " << (optix_strength > 0 && optix_strength < 8)
             << ", Gaussian support " << measure_support;
  }
  full_buffer_state_->photons[native_filename] = std::move(result);
  if (denoise) {
    update_photon_cache_display(RenderWork(), true, true);
  }
}

void PathTrace::apply_photon_cache(const string_view filename,
                                   RenderBuffers &native,
                                   vector<packed_float3> *reconstruction_overlay)
{
  const auto found = full_buffer_state_->photons.find(string(filename));
  if (found == full_buffer_state_->photons.end()) {
    return;
  }
  const FullBufferState::PhotonCacheResult &cache = found->second;
  const BufferParams &source = cache.params;
  const KernelFilm &film = cache.native_film;
  if (source.width != native.params.width || source.height != native.params.height ||
      film.pass_stride != native.params.pass_stride ||
      cache.pixels.size() != size_t(source.width) * source.height * source.pass_stride ||
      native.buffer.size() < size_t(source.width) * source.height * film.pass_stride)
  {
    if (progress_) {
      progress_->set_error("Photon cache does not match native image dimensions or passes");
    }
    return;
  }
  const int segment = film.photon_segment_stride;
  const bool filtered = !cache.photon_gain.empty();
  const BufferPass *combined = native.params.find_pass("Combined");
  const BufferPass *noisy = native.params.find_pass("Noisy Image");
  const int beauty = combined ? combined->offset : film.pass_combined;
  const int raw = noisy ? noisy->offset : PASS_UNUSED;
  if (filtered && (beauty < 0 || beauty > segment - 4 ||
                   (raw != PASS_UNUSED && (raw < 0 || raw > segment - 4))))
  {
    device_->set_error("Invalid photon denoise output layout.");
    return;
  }
  if (filtered && reconstruction_overlay) {
    reconstruction_overlay->resize(size_t(source.width) * source.height);
  }
  parallel_for(0, source.height, [&](const int y) {
    vector<float> row(size_t(source.width) * source.pass_stride);
    cache.pixels.read(y * row.size(), row.size(), row.data());
    for (int x = 0; x < source.width; ++x) {
      const size_t pixel = size_t(y) * source.width + x;
      const float *compact = row.data() + size_t(x) * source.pass_stride;
      float *output = native.buffer.data() + pixel * native.params.pass_stride;
      float *raw_native = output + segment;
      float *raw_photon = raw_native + segment;
      for (int i = 0; i < segment; ++i) {
        if (cache.offsets[i] != PASS_UNUSED) {
          memcpy(raw_photon + i, compact + cache.offsets[i], sizeof(float));
        }
        else {
          raw_photon[i] = 0.0f;
        }
      }
      uint native_count, photon_count;
      memcpy(&native_count, raw_native + film.pass_sample_count, sizeof(uint));
      memcpy(&photon_count, raw_photon + film.pass_sample_count, sizeof(uint));
      const uint output_count = native_count ? native_count : photon_count;
      const float scale = photon_count ? float(output_count) / photon_count : 0.0f;
      const float *metadata = native_count ? raw_native : raw_photon;
      for (int i = 0; i < segment; ++i) {
        if (cache.merge[i] != 2) {
          output[i] = cache.merge[i] == 1 ? raw_native[i] + raw_photon[i] * scale : metadata[i];
        }
      }
      if (filtered) {
        const auto gain = [&](const int c) {
          return cache.photon_gain[cache.rgb_gain ? 3 * pixel + c : pixel];
        };
        const int src = film.pass_combined;
        const bool denoised = combined && combined->mode == PassMode::DENOISED &&
                              render_state_.has_denoised_result && native_count;
        if (reconstruction_overlay) {
          const float inv = photon_count ? 1.0f / float(photon_count) : 0.0f;
          (*reconstruction_overlay)[pixel] = make_float3(raw_photon[src] * gain(0),
                                                          raw_photon[src + 1] * gain(1),
                                                          raw_photon[src + 2] * gain(2)) *
                                             inv;
        }
        for (int c = 0; c < 3; ++c) {
          const float camera = raw_native[src + c];
          const float photon = raw_photon[src + c] * scale;
          output[beauty + c] = (denoised ? output[beauty + c] : camera) + photon * gain(c);
          if (raw != PASS_UNUSED && raw != beauty) {
            output[raw + c] = camera + photon;
          }
        }
        if (!denoised) {
          output[beauty + 3] = metadata[src + 3];
        }
        if (raw != PASS_UNUSED && raw != beauty) {
          output[raw + 3] = metadata[src + 3];
        }
        for (const auto &channel : cache.filtered_channels) {
          const int k = channel.offset;
          output[k] = raw_native[k] + raw_photon[k] * scale * gain(channel.component);
        }
      }
      memcpy(output + film.pass_sample_count, &output_count, sizeof(uint));
      memcpy(output + film.pass_photon_sample_count, &photon_count, sizeof(uint));
    }
  });
  full_buffer_state_->photons.erase(found);
}

CCL_NAMESPACE_END
