/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "integrator/path_trace.h"
#include "integrator/path_trace_display.h"
#include "integrator/path_trace_work.h"
#include "integrator/path_trace_work_gpu.h"
#include "integrator/render_scheduler.h"
#include "kernel/integrator/light_tracing.h"
#include "scene/camera.h"
#include "scene/lpe.h"
#include "scene/scene.h"
#include "session/full_buffer.h"
#include "session/tile.h"
#include "util/log.h"
#include "util/path.h"
#include "util/progress.h"
#include "util/scoped_defer.h"
#include "util/tbb.h"
#include "util/time.h"

#include <cstdlib>
#include <string_view>

CCL_NAMESPACE_BEGIN

namespace {

/* A read-only view of completed LT rounds. It never aliases the camera Film. */
struct ProjectionPreview : OutputDriver::Tile {
  const BufferParams &params;
  const vector<float> &rgb;
  const vector<int> &offsets;
  const float scale;

  ProjectionPreview(const BufferParams &params,
                    const vector<float> &rgb,
                    const vector<int> &offsets,
                    float scale)
      : Tile(make_int2(0, 0),
             make_int2(params.width, params.height),
             make_int2(params.width, params.height),
             params.layer,
             params.view),
        params(params),
        rgb(rgb),
        offsets(offsets),
        scale(scale * params.exposure)
  {
  }
  bool get_pass_pixels(string_view name, int channels, float *dst) const override
  {
    const BufferPass *pass = params.get_actual_display_pass(name, PassMode::NOISY);
    if (!pass || (channels != 3 && channels != 4)) {
      return false;
    }
    const size_t pixels = size_t(size.x) * size.y;
    const auto found = std::find(offsets.begin(), offsets.end(), pass->offset);
    const float *src = nullptr;
    if ((pass->type == PASS_COMBINED || pass->type == PASS_CAUSTICS) && pass->lightgroup.empty()) {
      src = rgb.data();
    }
    else if (found != offsets.end()) {
      src = rgb.data() + (1 + (found - offsets.begin())) * pixels * 3;
    }
    for (size_t p = 0; p < pixels; ++p) {
      for (int c = 0; c < 3; ++c) {
        dst[channels * p + c] = src ? src[3 * p + c] * scale : 0.0f;
      }
      if (channels == 4) {
        dst[4 * p + 3] = 1.0f;
      }
    }
    return true;
  }
  bool set_pass_pixels(string_view, int, const float *) const override
  {
    return false;
  }
};

}  // namespace

void ProjectionCache::add_to(const BufferParams &slice, float *dst, const float samples) const
{
  /* Decode only rows intersecting this PT tile, including its overscan. */
  const size_t plane = size_t(width) * height;
  const float weight = samples * scale;
  vector<float> row(3 * size_t(slice.width));
  for (size_t i = 0; i <= offsets.size(); ++i) {
    const int pass = i ? offsets[i - 1] : combined;
    for (int y = 0; y < slice.height; ++y) {
      const size_t p = size_t(slice.full_y + y) * width + slice.full_x;
      pixels.read(3 * (i * plane + p), row.size(), row.data());
      float *pixel = dst + size_t(y) * slice.stride * stride;
      for (int x = 0; x < slice.width; ++x, pixel += stride) {
        for (int c = 0; c < 3; ++c) {
          const float value = row[3 * x + c] * weight;
          pixel[pass + c] += value;
          if (!i && caustics != PASS_UNUSED) {
            pixel[caustics + c] += value;
          }
        }
      }
    }
  }
}

void PathTrace::reset_light_tracing()
{
  projection_prepass_.reset();
  projection_cache_.free_memory();
  for (const auto &work : path_trace_works_) {
    const DeviceType type = work->get_device()->info.type;
    if (type == DEVICE_OPTIX || type == DEVICE_CUDA) {
      static_cast<PathTraceWorkGPU *>(work.get())->reset_lt_guides();
    }
  }
}

bool PathTrace::render_light_tracing(const uint first, const uint rounds, const bool prepare)
{
  const KernelData &data = device_scene_->data;
  const uint interval = device_scene_->light_tracing_viewport_interval;
  const uint end = first + rounds;
  const bool tiled = !interval && tile_manager_.get_num_tiles() > 1;
  const bool timed = render_scheduler_.get_time_limit() > 0;
  /* A requested prepass always owns its complete round budget. Only an
   * after-pass needs a fallback when the final sample cannot be predicted. */
  const int requested = device_scene_->light_tracing_order;
  const int order = interval                                     ? 2 :
                    tiled && (timed || get_deep_output_driver()) ? 0 :
                    timed && requested == 1                      ? 2 :
                                                                   requested;
  const uint total = render_scheduler_.get_num_samples();
  const uint offset = render_scheduler_.get_sample_offset();
  if ((prepare && order != 0) ||
      (order == 1 && (end < offset + total || (tiled && !tile_manager_.done()))))
  {
    return true;
  }
  if (interval) {
    /* A navigation preview is a disposable, reduced raster. Wait for stable PT samples. */
    if (render_scheduler_.is_navigation_preview()) {
      return true;
    }
    render_scheduler_.set_limit_samples_per_update(interval - end % interval);
    if (end < interval) {
      return true;
    }
  }
  const uint devices = uint(path_trace_works_.size());
  if (!devices ||
      std::any_of(path_trace_works_.begin(),
                  path_trace_works_.end(),
                  [](const auto &work) {
                    const DeviceType type = work->get_device()->info.type;
                    return type != DEVICE_OPTIX && type != DEVICE_CUDA;
                  }) ||
      data.cam.type != CAMERA_PERSPECTIVE ||
      (data.cam.aperturesize > 0 && !(data.cam.focaldistance > 0)) ||
      data.cam.interocular_offset != 0 ||
      data.cam.rolling_shutter_type != Camera::ROLLING_SHUTTER_NONE ||
      data.integrator.max_bounce < 1 || data.integrator.max_bounce > 64 ||
      (data.kernel_features & KERNEL_FEATURE_OSL_SHADING))
  {
    if (interval) {
      /* Switching to orthographic view or enabling DOF must not poison the session. */
      LOG_DEBUG << "Light Tracing viewport: PT only for unsupported camera or scene";
      return true;
    }
    device_->set_error(
        "Light Tracing requires CUDA or OptiX GPUs, a perspective camera with valid focus, "
        "global shutter, 1-64 path vertices and SVM.");
    return false;
  }
  auto *gpu = static_cast<PathTraceWorkGPU *>(path_trace_works_.front().get());
  /* Precomputed and simultaneous projections must use the same camera raster as PT. */
  const BufferParams &params = tiled ? full_params_ : render_state_.effective_big_tile_params;
  const int combined = params.get_pass_offset(PASS_COMBINED);
  const int caustics = params.get_pass_offset(PASS_CAUSTICS);
  if (interval) {
    if (combined == PASS_UNUSED || combined != data.film.pass_combined ||
        caustics != data.film.pass_caustics || params.pass_stride != data.film.pass_stride ||
        params.stride != params.width || params.full_x < 0 || params.full_y < 0 ||
        params.full_x + params.width > data.cam.width ||
        params.full_y + params.height > data.cam.height)
    {
      LOG_DEBUG << "Light Tracing viewport: PT only for unsupported Film layout";
      return true;
    }
  }
  else if (combined == PASS_UNUSED || params.full_x || params.full_y ||
           params.width != data.cam.width || params.height != data.cam.height)
  {
    device_->set_error("Light Tracing requires a full frame without render borders.");
    return false;
  }
  bool enabled = false;
  for (int i = 0; i < data.integrator.num_lights; ++i) {
    const KernelLight &l = device_scene_->lights[i];
    if (l.use_caustics && l.visible_photon && l.photon_strength > 0 &&
        (l.type == LIGHT_POINT || l.type == LIGHT_SPOT || l.type == LIGHT_SUN ||
         l.type == LIGHT_AREA || (l.type == LIGHT_BACKGROUND && data.background.photon_sun.w > 0)))
    {
      enabled = true;
      if (data.integrator.use_volumes && (data.kernel_features & KERNEL_FEATURE_SHADOW_LINKING) &&
          device_scene_->objects[l.object_id].shadow_set_membership != LIGHT_LINK_MASK_ALL)
      {
        device_->set_error(
            "Light Tracing cannot combine a shadow-linked caustic light with volumes.");
        return false;
      }
      if (l.shadow_color[0] || l.shadow_color[1] || l.shadow_color[2]) {
        device_->set_error("Light Tracing does not support colored shadows on caustic lights.");
        return false;
      }
      if (data.background.volume_shader != SHADER_NONE &&
          (l.type == LIGHT_BACKGROUND || l.type == LIGHT_SUN))
      {
        device_->set_error("Light Tracing with Sun or World requires bounded fog.");
        return false;
      }
      if (!(l.shader_id & SHADER_CAST_SHADOW) ||
          (l.shader_id &
           (SHADER_EXCLUDE_DIFFUSE | SHADER_EXCLUDE_GLOSSY | SHADER_EXCLUDE_TRANSMIT)))
      {
        if (interval) {
          LOG_DEBUG << "Light Tracing viewport: PT only for unsupported lamp visibility";
          return true;
        }
        device_->set_error(
            "Light Tracing requires shadows and all surface lobes on marked lights.");
        return false;
      }
    }
  }
  if (!enabled || !(data.integrator.light_flags & LIGHT_TRACING_ACTIVE)) {
    return true;
  }
  const uint count = device_scene_->light_tracing_paths;
  if (interval && devices == 1) {
    const bool ok = gpu->render_viewport_projection(first, end, interval, count);
    const uint budget = uint(data.integrator.photon_samples);
    if (ok && min(end / interval, budget) > min(first / interval, budget)) {
      LOG_DEBUG << "Light Tracing viewport: camera samples " << end << ", rounds "
                << min(end / interval, budget) << ", paths/round " << count;
    }
    return ok;
  }
  if (get_deep_output_driver() && data.film.deep_physical) {
    device_->set_error(
        "Light Tracing cannot write physical Deep EXR samples. Use Simple Deep Color.");
    return false;
  }
  /* Map PT sample intervals to disjoint light rounds. A short subset may
   * contain no light round, including when the whole subset is a single tile. */
  const uint native = std::max(1, data.integrator.photon_native_samples);
  const uint budget = std::max(1, data.integrator.photon_samples);
  const auto light_end = [&](uint sample) -> uint {
    return interval ? min(sample / interval, budget) : uint((uint64_t(sample) * budget + native - 1) / native);
  };
  const uint base = interval ? 0 : light_end(offset);
  const uint start = order == 2 ? light_end(first) : base;
  const uint stop = light_end(end);
  if (light_end(offset + total) == base && !interval) {
    return true;
  }
  if (!prepare && order == 0) {
    if (!projection_prepass_ || projection_prepass_->width != params.width ||
        projection_prepass_->height != params.height ||
        projection_prepass_->stride != params.pass_stride)
    {
      device_->set_error("Light Tracing pass layout changed after the light prepass.");
      return false;
    }
    for (const auto &work : path_trace_works_) {
      const auto &slice = work->get_effective_buffer_params();
      if (!slice.width || !slice.height) {
        continue;
      }
      if (slice.full_x < 0 || slice.full_y < 0 || slice.full_x + slice.width > params.width ||
          slice.full_y + slice.height > params.height || slice.pass_stride != params.pass_stride ||
          !work->copy_render_buffers_from_device())
      {
        device_->set_error("Invalid Light Tracing camera slice.");
        return false;
      }
      projection_prepass_->add_to(
          slice, work->get_render_buffers()->buffer.data(), float(rounds));
      if (!work->copy_render_buffers_to_device()) {
        return false;
      }
    }
    if (end >= offset + total && tile_manager_.done()) {
      projection_prepass_.reset();
    }
    return true;
  }
  if (stop == base) {
    return true;
  }
  /* Direct projection and the FG camera prefix execute in the same LT dispatch.
   * Select the second matcher before building the pass routes. Restore the PT
   * program even on cancellation or error. Never change the source to Photon. */
  const bool split = data.film.lpe_independent_photon &&
                     (data.film.lpe_native_count || data.film.lpe_photon_count);
  if (split) {
    select_photon_lpe_program(true);
  }
  const auto restore_matcher = make_scoped_defer([&]() {
    if (split) {
      select_photon_lpe_program(false);
    }
  });
  vector<int> offsets, routes;
  if (!gpu->projection_routes(offsets, routes)) {
    return false;
  }
  const size_t pixels = size_t(data.cam.width) * data.cam.height;
  const size_t elements = 3 * pixels * (offsets.size() + 1);
  vector<float> rgb;
  {
    if (order != 2) {
      progress_set_status("Light Tracing", prepare ? "Before Sampling" : "After Sampling");
    }
    LOG_DEBUG << "Light Tracing: order " << order << ", rounds " << stop - start << ", tiles "
              << tile_manager_.get_num_tiles() << ", devices " << devices << ", light paths "
              << count << ", mirror " << device_scene_->light_tracing_reflections << ", radius "
              << data.integrator.photon_caustics_radius << ", LPE " << offsets.size();
    /* Give each GPU whole disjoint rounds. A device owns its emission guide,
     * path storage and gather table. Only unnormalized film planes leave it. */
    const char *capture = getenv("CYCLES_LT_TEST_PREVIEW_FILE");
    const bool preview = prepare && (display_ || capture);
    /* Run the native batch policy on a copy. Do not consume PT samples or
     * change its denoising, adaptive or postprocessing state. */
    RenderScheduler scheduler = render_scheduler_;
    if (preview) {
      if (display_ && tiled) {
        display_->reset(params, true);
      }
      scheduler.set_denoiser_params(DenoiseParams());
      scheduler.set_sample_params(stop, true, start, stop - start);
      scheduler.set_time_limit(0.0);
      scheduler.reset(params);
      scheduler.set_limit_samples_per_update(1);
    }
    const uint completed = stop - start;
    for (uint begin = start; begin < stop;) {
      RenderWork work;
      const double batch_start = time_dt();
      uint limit = stop;
      if (preview) {
        scheduler.set_limit_samples_per_update(stop - begin);
        work = scheduler.get_render_work();
        if (!work.path_trace.num_samples || uint(work.path_trace.start_sample) != begin) {
          device_->set_error("Inconsistent Light Tracing preview schedule.");
          return false;
        }
        scheduler.report_work_begin(work);
        limit = min(stop, begin + uint(work.path_trace.num_samples));
      }
      vector<vector<float>> films(devices);
      const auto first_round = [&](uint i) {
        return begin + (i + devices - begin % devices) % devices;
      };
      const auto trace_rounds = [&](uint i) {
        const uint local = first_round(i);
        if (local < limit) {
          auto *worker = static_cast<PathTraceWorkGPU *>(path_trace_works_[i].get());
          if (photon_test_replicas_) {
            worker->init_execution();
          }
          if (!worker->render_light_rounds(local,
                                           limit,
                                           devices,
                                           count,
                                           data.integrator.max_bounce,
                                           int(offsets.size()),
                                           routes,
                                           films[i]))
          {
            films[i].clear();
          }
        }
      };
      if (photon_test_replicas_) {
        /* The existing two-device test shares one GPU context and its constants. */
        for (uint i = 0; i < devices; ++i) {
          trace_rounds(i);
        }
      }
      else {
        parallel_for(0u, devices, trace_rounds);
      }
      if (device_->have_error() || is_cancel_requested()) {
        return false;
      }
      for (uint i = 0; i < devices; ++i) {
        if (first_round(i) >= limit) {
          continue;
        }
        if (films[i].size() != elements) {
          device_->set_error("Incomplete Light Tracing round on a GPU.");
          return false;
        }
        if (rgb.empty()) {
          rgb.swap(films[i]);
        }
        else {
          for (size_t j = 0; j < elements; ++j) {
            rgb[j] += films[i][j];
          }
        }
      }
      begin = limit;
      if (!preview) {
        continue;
      }
      scheduler.report_path_trace_time(work, time_dt() - batch_start, false);
      scheduler.set_limit_samples_per_update(0);
      if ((display_ || capture) && (work.display.update || begin == stop || begin == start + 1 ||
                                    film_->display_pass_name_changed()))
      {
        const double display_start = time_dt();
        film_->update_display_pass_name();
        string name = film_->get_display_pass_name().string();
        if (capture && getenv("CYCLES_LT_TEST_PREVIEW_PASS")) {
          name = getenv("CYCLES_LT_TEST_PREVIEW_PASS");
        }
        if (name.empty()) {
          const auto *pass = params.find_pass(film_->get_display_pass(), PassMode::NOISY);
          name = pass ? pass->name.string() : "Combined";
        }
        const ProjectionPreview tile(
            params, rgb, offsets, float(pixels) / count / (begin - start));
        const auto program = film_->get_lpe_program();
        const auto *output = program ? program->find_display_output(name) : nullptr;
        std::vector<float> values(3 * pixels, 0.0f);
        if (output && program->display_evaluate) {
          if (!program->display_evaluate(*program, output->expression, tile, values) ||
              values.size() != 3 * pixels)
          {
            values.assign(3 * pixels, 0.0f);
          }
        }
        else {
          tile.get_pass_pixels(name, 3, values.data());
        }
        if (display_) {
          vector<half4> texture(pixels);
          for (size_t p = 0; p < pixels; ++p) {
            texture[p] = {float_to_half_display(values[3 * p]),
                          float_to_half_display(values[3 * p + 1]),
                          float_to_half_display(values[3 * p + 2]),
                          float_to_half(1.0f)};
          }
          if (display_->update_begin(params.width, params.height)) {
            display_->copy_pixels_to_texture(texture.data(), 0, 0, params.width, params.height);
            display_->update_end();
          }
        }
        if (capture) {
          if (FILE *file = path_fopen(capture, "wb")) {
            fwrite(values.data(), sizeof(float), values.size(), file);
            fclose(file);
          }
        }
        LOG_DEBUG << "LT prepass display " << name << " " << begin - start << "/" << stop - start;
        scheduler.report_display_update_time(work, time_dt() - display_start);
      }
      progress_set_status("Light Tracing",
                          "Sample " + to_string(begin - start) + "/" + to_string(stop - start));
      if (progress_) {
        progress_->set_update();
      }
    }
    LOG_DEBUG << "Light Tracing completed " << completed << " rounds, order " << order;
    if (prepare || (order == 1 && tiled)) {
      auto cache = make_unique<ProjectionCache>();
      cache->width = params.width;
      cache->height = params.height;
      cache->stride = params.pass_stride;
      cache->combined = combined;
      cache->caustics = caustics;
      cache->offsets = std::move(offsets);
      cache->scale = float(pixels) / count / completed;
      cache->pixels.store(rgb.data(), rgb.size(), "Light Tracing");
      if (prepare) {
        projection_prepass_ = std::move(cache);
        if (display_ && tiled) {
          display_->reset(big_tile_params_, false);
        }
      }
      else {
        /* PT tiles already on disk. Merge once before denoise/LPE evaluation. */
        cache->scale *= total;
        full_buffer_state_->projections[tile_manager_.get_full_buffer_filename()] = std::move(
            *cache);
      }
      return true;
    }
    if (interval || (order == 2 && budget != native)) {
      /* Same history delta as the single-device GPU path, in full-raster
       * coordinates so a rebalanced PT slice can move to a different GPU. */
      if (start == base) {
        projection_cache_.assign(elements, 0.0f);
      }
      if (projection_cache_.size() != elements) {
        device_->set_error("Light Tracing history changed without a reset.");
        return false;
      }
      const float old_weight = start > base ? float(first - offset) / (start - base) : 0.0f;
      const float new_weight = float(end - offset) / (stop - base);
      rgb.resize(elements, 0.0f);
      for (size_t j = 0; j < elements; ++j) {
        const float old = projection_cache_[j];
        projection_cache_[j] += rgb[j];
        rgb[j] = old * (new_weight - old_weight) + rgb[j] * new_weight;
      }
    }
  }
  /* Projection density is per unit image area. Film divides both estimators by
   * the same camera sample count. Keep PT alpha, sample counts and AOVs intact. */
  if (rgb.size() != elements) {
    device_->set_error("Light Tracing pass layout changed after the light prepass.");
    return false;
  }
  const float scale = (float(pixels) / count) * (order == 1 ? float(total) / (stop - base) : 1.0f);
  for (const auto &work : path_trace_works_) {
    const auto &slice = work->get_effective_buffer_params();
    if (!slice.width || !slice.height) {
      continue;
    }
    if (slice.full_x < 0 || slice.full_y < 0 || slice.full_x + slice.width > data.cam.width ||
        slice.full_y + slice.height > data.cam.height || slice.pass_stride != params.pass_stride ||
        !work->copy_render_buffers_from_device())
    {
      device_->set_error("Invalid Light Tracing camera slice.");
      return false;
    }
    for (int y = 0; y < slice.height; ++y) {
      float *dst = work->get_render_buffers()->buffer.data() +
                   size_t(y) * slice.stride * slice.pass_stride;
      size_t p = size_t(slice.full_y + y) * data.cam.width + slice.full_x;
      for (int x = 0; x < slice.width; ++x, ++p, dst += slice.pass_stride) {
        for (int c = 0; c < 3; ++c) {
          const float value = rgb[3 * p + c] * scale;
          dst[combined + c] += value;
          if (caustics != PASS_UNUSED) {
            dst[caustics + c] += value;
          }
          for (size_t j = 0; j < offsets.size(); ++j) {
            dst[offsets[j] + c] += rgb[3 * ((j + 1) * pixels + p) + c] * scale;
          }
        }
      }
    }
    if (!work->copy_render_buffers_to_device()) {
      return false;
    }
  }
  if (!interval && end >= offset + total) {
    projection_cache_.free_memory();
  }
  return true;
}

CCL_NAMESPACE_END
