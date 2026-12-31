/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "util/types.h"

CCL_NAMESPACE_BEGIN

/* Private vertex flags kept separate from the Cycles event label bits. */
enum LTVertexFlag {
  LT_VERTEX_CASTER = 1 << 25,
  LT_VERTEX_MOTION_TRIANGLE = 1 << 26,
  LT_VERTEX_RECEIVER = 1 << 27,
  LT_VERTEX_SPECTRAL = 1 << 28,
};

struct LTVertex {
  packed_float3 position, normal, incoming, flux;
  float u, v;
  int object, prim, shader, label;
};

enum LTPathStatus {
  LT_PATH_ESCAPE = 1,
  LT_PATH_DEPTH_LIMIT,
  LT_PATH_ABSORBED,
  LT_PATH_UNSUPPORTED,
  LT_PATH_CACHE_MISS,
};

struct LTPath {
  uint index, count, status;
  int light;
  packed_float3 source;
  float light_pdf;
};

struct LTBatch {
  uint first, round, seed, max_depth;
  int guide_light = -1;
  float guide_fraction = 0.0f;
  packed_float3 guide_target = {};
  float guide_sigma = 0.0f;
};

struct LTGuideMoments {
  double weight, squared_weight, second, first[3];
};

/* A viewport can display a cropped region of the full projection raster.
 * History stores unscaled splats, independently of the PT sample counter. */
struct LTViewport {
  float *output = nullptr, *history = nullptr;
  int x = 0, y = 0, width = 0, height = 0;
  float old_scale = 0, new_scale = 0;
  int planes = 0;
  const int *pass_offsets = nullptr;
};

/* Projection-only metadata. The volume sample itself is in the device's
 * photon buffer. Its slot is the light path index, including failed paths. */
struct LTScatterEvent {
  int object, shader;
  uint depth, candidates;
  bool spectral;
};

/* Query coordinates refer to the full projection even when the PT film is cropped. */
struct LTQuery {
  int x = 0, y = 0, width = 0, height = 0;
  float scale = 0;
};

struct LTLaunch {
  LTQuery query;
  LTBatch batch;
  LTPath *paths;
  LTVertex *vertices;
  /* At most one reservoir-selected, single-scattering site per light path. */
  LTScatterEvent *fog = nullptr;
  struct KernelPhotonCaustic *volume_cache = nullptr;
  uint *heads = nullptr, *links = nullptr;
  uint bucket_mask = 0;
  double radius = 0;
  float *film = nullptr, *accumulate = nullptr, *adaptive_sum = nullptr;
  uint *status = nullptr;
  LTGuideMoments *moments = nullptr;
  const int *lpe_routes = nullptr;
  bool project = false;
  bool reflected_view = false;
  /* Private final-render diagnostic. 0 mirror, 1 extended gather, 2 local RIS. */
  uint8_t fg_mode = 0;
  LTViewport viewport;
};

static_assert(sizeof(LTVertex) == 72);
static_assert(sizeof(LTPath) == 32);
static_assert(sizeof(LTBatch) == 40);

CCL_NAMESPACE_END
