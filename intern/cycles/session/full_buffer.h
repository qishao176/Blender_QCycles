/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include <memory>

#include "kernel/types.h"
#include "session/buffers.h"
#include "util/map.h"
#include "util/vector.h"

CCL_NAMESPACE_BEGIN

struct LPEProgram;

/* Lossless, random-access host storage for a completed full-frame estimator.
 * Counts and other packed Film data must survive even when their float
 * representation is subnormal. Only all-zero bit patterns may be omitted. */
class CausticFilm {
 public:
  void store(const float *src, size_t count, const char *label);
  void read(size_t start, size_t count, float *dst) const;
  size_t size() const { return size_; }

 private:
  struct Block {
    uint64_t mask;
    size_t offset;
  };
  size_t size_ = 0;
  vector<Block> blocks_;
  vector<float> values_;
};

struct ProjectionCache {
  CausticFilm pixels;
  vector<int> offsets;
  int width, height, stride;
  int combined, caustics;
  float scale;

  void add_to(const BufferParams &slice, float *dst, float samples) const;
};

/* Host-owned deferred results: no Device or Scene pointer survives in this state.
 * The host retains it across Cycles Session recreation between view layers. */
struct FullBufferState {
  struct PhotonCacheResult {
    BufferParams params;
    CausticFilm pixels;
    vector<int> offsets;
    vector<uint> merge;
    KernelFilm native_film;
    /* Single scalar for Preserve Hue or three channel factors for RGB. */
    vector<float> photon_gain;
    bool rgb_gain = false;
    struct FilteredChannel {
      int offset;
      int component;
    };
    vector<FilteredChannel> filtered_channels;
  };
  map<string, PhotonCacheResult> photons;
  map<string, ProjectionCache> projections;
  struct JointHistory {
    /* Normalized RGB estimates at sampling density. Keyed by original Film
     * offset so independent, overlapping LPEs use exactly the same weights. */
    map<int, int> offsets;
    vector<float> pixels;
  };
  struct DLSSOutput {
    int2 size;
    int tile_size;
    vector<float4> temporal;
    bool denoise_passes = false;
    JointHistory joint;
  };
  map<string, DLSSOutput> dlss_outputs;
  map<string, std::shared_ptr<const LPEProgram>> lpe_programs;

  void clear()
  {
    photons.clear();
    projections.clear();
    dlss_outputs.clear();
    lpe_programs.clear();
  }
};

CCL_NAMESPACE_END
