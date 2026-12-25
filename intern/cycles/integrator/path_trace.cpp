/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "integrator/path_trace.h"
#include "integrator/path_trace_work_gpu.h"
#include "util/lpe_query.h"
#include "device/photon.h"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "device/cpu/device.h"
#include "device/device.h"

#include "integrator/pass_accessor.h"
#include "integrator/pass_accessor_cpu.h"
#include "integrator/denoiser_dlss.h"
#include "integrator/path_trace_display.h"
#include "integrator/path_trace_tile.h"
#include "integrator/render_scheduler.h"

#include "scene/integrator.h"
#include "scene/lpe.h"
#include "scene/pass.h"
#include "scene/scene.h"

#include "session/display_driver.h"
#include "session/dlss_tile.h"
#include "session/full_buffer.h"
#include "session/tile.h"


#include "util/log.h"
#include "util/path.h"
#include "util/progress.h"
#include "util/scoped_defer.h"
#include "util/task.h"
#include "util/tbb.h"
#include "util/time.h"

CCL_NAMESPACE_BEGIN

namespace {

uint32_t pass_float_as_uint(const float value)
{
  uint32_t result;
  memcpy(&result, &value, sizeof(result));
  return result;
}

float combined_transparency_to_alpha(const float transparency)
{
  return min(max(1.0f - transparency, 0.0f), 1.0f);
}

}  // namespace

/* Static F12 experiment. Keep the cumulative Film authoritative for all raw
 * passes. Each RR evaluation receives only the new camera paths and guides. */
struct PathTrace::SampleHistory {
  HaltonSequence sequence;
  float2 jitter = make_float2(0.0f);
  vector<float> previous;
  int batch = 1;
  int consumed = 0;
  bool reset_each = false;
  bool cumulative_control = false;
};

PathTrace::PathTrace(Device *device,
                     Device *denoise_device,
                     Film *film,
                     DeviceScene *device_scene,
                     RenderScheduler &render_scheduler,
                     TileManager &tile_manager)
    : device_(device),
      denoise_device_(denoise_device),
      film_(film),
      device_scene_(device_scene),
      render_scheduler_(render_scheduler),
      tile_manager_(tile_manager)
{
  DCHECK_NE(device_, nullptr);

  {
    vector<DeviceInfo> cpu_devices;
    device_cpu_info(cpu_devices);

    cpu_device_ = device_cpu_create(
        cpu_devices[0], device->stats, device->profiler, device_->headless);
  }

  /* Create path tracing work in advance, so that it can be reused by incremental sampling as much
   * as possible. */
  device_->foreach_device([&](Device *path_trace_device) {
    unique_ptr<PathTraceWork> work = PathTraceWork::create(
        path_trace_device, film, device_scene, &render_cancel_.is_requested);
    if (work) {
      path_trace_works_.emplace_back(std::move(work));
    }
  });

  if (const char *directory = getenv("CYCLES_VCM_CAPTURE")) {
    vcm_capture_directory_ = directory;
  }
  photon_test_replicas_ = photon_test_two_devices(device_->info);
  if (photon_test_replicas_) {
    path_trace_works_.emplace_back(PathTraceWork::create(path_trace_works_.front()->get_device(),
                                                         film,
                                                         device_scene,
                                                         &render_cancel_.is_requested));
  }
  for (size_t i = 0; i < path_trace_works_.size(); ++i) {
    path_trace_works_[i]->viewport_photon_probe = !render_scheduler_.is_background();
    if (path_trace_works_.size() > 1) {
      path_trace_works_[i]->set_photon_replica(uint(i));
    }
  }
  /* Isolated reference for the second simulated replica, used by the energy regression. */
  const char *test_replica = getenv("CYCLES_PHOTON_TEST_REPLICA");
  if (path_trace_works_.size() == 1 &&
      (device_->info.type == DEVICE_OPTIX || device_->info.type == DEVICE_CUDA ||
       device_->info.type == DEVICE_CPU) && test_replica &&
      strcmp(test_replica, "1") == 0)
  {
    path_trace_works_.front()->set_photon_replica(1);
  }

  work_balance_infos_.resize(path_trace_works_.size());
  work_balance_do_initial(work_balance_infos_);

  render_scheduler.set_need_schedule_rebalance(path_trace_works_.size() > 1);
  full_buffer_state_ = std::make_shared<FullBufferState>();
}

PathTrace::~PathTrace()
{
  clear_photon_preview_tiles();
  destroy_gpu_resources();
}

bool PathTrace::supports_gpu_query() const
{
  for (const auto &work : path_trace_works_) {
    if (work->get_device()->info.type == DEVICE_OPTIX || work->get_device()->info.type == DEVICE_CUDA) {
      return static_cast<const PathTraceWorkGPU *>(work.get())->supports_gpu_query();
    }
  }
  return false;
}

void PathTrace::release_query_workspace(const uint64_t stream)
{
  for (const auto &work : path_trace_works_) {
    if (work->get_device()->info.type == DEVICE_OPTIX || work->get_device()->info.type == DEVICE_CUDA) {
      static_cast<PathTraceWorkGPU *>(work.get())->release_query_workspace(stream);
    }
  }
}

void PathTrace::query_slice(const QuerySlice &slice, QuerySliceResult &result)
{
  for (const auto &work : path_trace_works_) {
    if (work->get_device()->info.type == DEVICE_OPTIX || work->get_device()->info.type == DEVICE_CUDA) {
      static_cast<PathTraceWorkGPU *>(work.get())->query_slice(slice, result);
      return;
    }
  }
  result.error = "No compatible NVIDIA viewport";
}

void PathTrace::load_kernels()
{
  if (denoiser_) {
    /* Activate graphics interop while denoiser device is created, so that it can choose a device
     * that supports interop for faster display updates. */
    if (display_ && path_trace_works_.size() > 1) {
      display_->graphics_interop_activate();
    }

    denoiser_->load_kernels(progress_);

    if (display_ && path_trace_works_.size() > 1) {
      display_->graphics_interop_deactivate();
    }
  }
}

void PathTrace::alloc_work_memory()
{
  for (auto &path_trace_work : path_trace_works_) {
    path_trace_work->alloc_work_memory();
    if (path_trace_work->photon_memory_blocked) {
      block_photon_preview();
      return;
    }
  }
}

bool PathTrace::has_blocked_photon_work() const
{
  return !render_scheduler_.is_background() &&
         std::any_of(path_trace_works_.begin(), path_trace_works_.end(),
                     [](const auto &work) { return work->photon_memory_blocked; });
}

void PathTrace::block_photon_preview()
{
  /* The failed batch has no image. Never publish a partial replica reduction,
   * a queued denoise, or probe results from the previous map. */
  DCHECK(!render_scheduler_.is_background());
  lpe_denoise_pending_ = false;
  completed_buffer_samples_ = 0;
  lpe_batch_preview_.reset();
  {
    const thread_scoped_lock lock(photon_probe_mutex_);
    published_photon_probe_ = {};
  }
  zero_display();
  photon_memory_blocked_ = true;
}

bool PathTrace::ready_to_reset()
{
  /* The logic here is optimized for the best feedback in the viewport, which implies having a GPU
   * display. Of there is no such display, the logic here will break. */
  DCHECK(display_);

  /* The logic here tries to provide behavior which feels the most interactive feel to artists.
   * General idea is to be able to reset as quickly as possible, while still providing interactive
   * feel.
   *
   * If the render result was ever drawn after previous reset, consider that reset is now possible.
   * This way camera navigation gives the quickest feedback of rendered pixels, regardless of
   * whether CPU or GPU drawing pipeline is used.
   *
   * Consider reset happening after redraw "slow" enough to not clog anything. This is a bit
   * arbitrary, but seems to work very well with viewport navigation in Blender. */

  if (photon_memory_blocked() || did_draw_after_reset_) {
    return true;
  }

  return false;
}

void PathTrace::reset(const BufferParams &full_params,
                      const BufferParams &big_tile_params,
                      const bool reset_rendering)
{
  if (reset_rendering && !render_scheduler_.is_background()) {
    const thread_scoped_lock lock(photon_probe_mutex_);
    photon_memory_blocked_ = false;
    published_photon_probe_ = {};
    for (auto &work : path_trace_works_) {
      work->photon_probe = {};
      work->photon_memory_blocked = false;
    }
  }
  if (big_tile_params_.modified(big_tile_params)) {
    big_tile_params_ = big_tile_params;
    render_state_.need_reset_params = true;
  }

  ++lpe_buffer_revision_;
  lpe_batch_preview_.reset();
  completed_buffer_samples_ = 0;
  tag_lpe_interaction();
  lpe_denoised_plan_.reset();
  lpe_denoise_pending_ = false;
  full_params_ = full_params;

  /* NOTE: GPU display checks for buffer modification and avoids unnecessary re-allocation.
   * It is requires to inform about reset whenever it happens, so that the redraw state tracking is
   * properly updated. */
  if (display_) {
    if (!photon_cache_native_) {
      display_->reset(big_tile_params, reset_rendering);
    }
    else if (reset_rendering) {
      display_->reset(full_params, true);
    }
  }

  render_state_.has_denoised_result = false;
  render_state_.tile_written = false;
  temporal_probe_.reset();
  if (reset_rendering) {
    temporal_tiles_ = 0;
    temporal_frame_.free_memory();
    joint_frame_ = {};
  }

  did_draw_after_reset_ = false;
}

void PathTrace::device_free()
{
  release_query_workspace();
  /* Free render buffers used by the path trace work to reduce memory peak. */
  BufferParams empty_params;
  empty_params.pass_stride = 0;
  empty_params.update_offset_stride();
  for (auto &&path_trace_work : path_trace_works_) {
    path_trace_work->get_render_buffers()->reset(empty_params);
  }
  if (photon_reduce_work_) {
    photon_reduce_work_->get_render_buffers()->reset(empty_params);
  }
  render_state_.need_reset_params = true;
}

PhotonViewportProbe PathTrace::get_photon_viewport_probe() const
{
  const thread_scoped_lock lock(photon_probe_mutex_);
  return published_photon_probe_;
}

void PathTrace::set_progress(Progress *progress)
{
  progress_ = progress;
}

void PathTrace::render(const RenderWork &render_work)
{
  /* Indicate that rendering has started and that it can be requested to cancel. */
  {
    const thread_scoped_lock lock(render_cancel_.mutex);
    if (render_cancel_.is_requested) {
      return;
    }
    render_cancel_.is_rendering = true;
  }

  render_pipeline(render_work);

  /* Indicate that rendering has finished, making it so thread which requested `cancel()` can carry
   * on. */
  {
    const thread_scoped_lock lock(render_cancel_.mutex);
    render_cancel_.is_rendering = false;
    render_cancel_.condition.notify_one();
  }
}

void PathTrace::render_pipeline(RenderWork render_work)
{
  /* NOTE: Only check for "instant" cancel here. The user-requested cancel via progress is
   * checked in Session and the work in the event of cancel is to be finished here. */

  render_scheduler_.set_need_schedule_cryptomatte(device_scene_->data.film.cryptomatte_passes !=
                                                  0);

  render_scheduler_.report_work_begin(render_work);

  init_render_buffers(render_work);

  if (!vcm_paths_) {
    rebalance(render_work);
  }
  sync_deep_output_buffers();

  /* Initialize kernel execution after deep buffer sync so that CPU thread-local kernel globals
   * have the updated deep buffer pointers. This is critical for mixed CPU/GPU rendering where
   * rebalance can change slice layouts and deep buffer allocations. Keep the matching deinit
   * scoped so early returns unwind cleanly. */
  render_init_kernel_execution();
  SCOPED_DEFER(render_deinit_kernel_execution());

  if (!vcm_paths_ && !vcm_capture_directory_.empty() && !vcm_capture_complete_ &&
      render_work.path_trace.num_samples > 0) {
    if (!render_vcm()) {
      return;
    }
    vcm_capture_complete_ = true;
  }

  /* Reset sample limit. */
  render_scheduler_.set_limit_samples_per_update(0);

  /* Prepare all per-thread guiding structures before we start with the next rendering
   * iteration/progression. */
  const bool use_guiding = device_scene_->data.integrator.use_guiding;
  if (use_guiding) {
    guiding_prepare_structures();
  }

  const bool has_volume = device_scene_->data.integrator.use_volumes;
  if (has_volume) {
    const uint num_rendered_samples = render_scheduler_.get_num_rendered_samples();
    const uint limit = next_power_of_two(num_rendered_samples) - num_rendered_samples;
    render_scheduler_.set_limit_samples_per_update(limit);
  }

  if (lpe_query_active() && device_scene_->light_tracing_paths) {
    /* Private background query only. The GPU slice already includes PT and LT.
     * Do not run either production estimator a second time on the cropped film. */
    const auto &pt = render_work.path_trace;
    if (pt.num_samples) {
      const double start = time_dt();
      const auto &p = render_state_.effective_big_tile_params;
      const auto &cam = device_scene_->data.cam;
      const auto collect = [&](auto &self, QuerySlice s) -> bool {
        lpe_query_wait_if_paused();
        if (is_cancel_requested()) {
          return false;
        }
        QuerySliceResult result;
        query_slice(s, result);
        if (result.error == "GPU query event buffer full" && (s.count > 1 || s.w > 1 || s.h > 1)) {
          QuerySlice next = s;
          if (s.count > 1) {
            s.count /= 2;
            next.sample += s.count;
            next.count -= s.count;
          }
          else if (s.w >= s.h) {
            s.w /= 2;
            next.x += s.w;
            next.w -= s.w;
          }
          else {
            s.h /= 2;
            next.y += s.h;
            next.h -= s.h;
          }
          return self(self, s) && self(self, next);
        }
        if (!result.error.empty()) {
          device_->set_error(result.error);
          return false;
        }
        lpe_query_publish(result.data);
        return true;
      };
      for (int i = 0; i < pt.num_samples; i += 4) {
        QuerySlice s{int(cam.width), int(cam.height), p.full_x, p.full_y, p.width, p.height,
                     int(pt.start_sample) + i, std::min(4, int(pt.num_samples) - i),
                     lpe_query_total_light()};
        if (!collect(collect, s)) {
          return;
        }
      }
      render_scheduler_.report_path_trace_time(render_work, time_dt() - start, false);
    }
  }
  else if (vcm_paths_) {
    if (render_work.path_trace.num_samples) {
      const double start = time_dt();
      const uint first = render_work.path_trace.start_sample;
      const uint count = render_work.path_trace.num_samples;
      render_scheduler_.set_limit_samples_per_update(render_scheduler_.is_background() ? 16 : 1);
      if (!render_vcm(first, count) ||
          !write_vcm_tile(first + count - render_work.path_trace.sample_offset)) {
        return;
      }
      render_scheduler_.report_path_trace_time(render_work, time_dt() - start, false);
    }
  }
  else {
    if (device_scene_->light_tracing_paths && !device_scene_->light_tracing_viewport_interval &&
        !projection_prepass_ &&
        render_work.path_trace.num_samples &&
        render_work.path_trace.start_sample == render_work.path_trace.sample_offset &&
        !render_light_tracing(render_work.path_trace.start_sample,
                              render_scheduler_.get_num_samples(), true))
    {
      return;
    }
    const bool live_tile = display_ && projection_prepass_ && tile_manager_.get_num_tiles() > 1;
    const double live_start = live_tile ? time_dt() : 0.0;
    if ((temporal_probe_ && temporal_probe_->history) ||
        (dlss_output_size_.x && render_work.path_trace.start_sample == 0 &&
         std::getenv("CYCLES_DLSS_TEST_HISTORY_SPP")))
    {
      trace_history_test(render_work);
    }
    else {
      trace_with_lpe_preview(render_work);
    }
    if (has_blocked_photon_work()) {
      /* The LPE worker has joined. It is now safe to drop its display snapshot. */
      block_photon_preview();
      return;
    }
    if (device_scene_->light_tracing_paths && render_work.path_trace.num_samples &&
        (is_cancel_requested() || device_->have_error() ||
         !render_light_tracing(render_work.path_trace.start_sample,
                               render_work.path_trace.num_samples)))
    {
      return;
    }
    if (live_tile && render_work.path_trace.num_samples) {
      /* Limit the next interactive PT batch using its measured cost, excluding
       * the full-frame prepass. Leave headless throughput and IPR unchanged. */
      const double seconds = std::max(1.0e-5, time_dt() - live_start);
      const double samples = render_work.path_trace.num_samples * 0.25 / seconds;
      render_scheduler_.set_limit_samples_per_update(int(std::clamp(samples, 1.0, 65536.0)));
    }
  }
  /* Publish a replica batch only when all devices completed their snapshots. */
  if (render_cancel_.is_requested ||
      (photon_replicas_ && (is_cancel_requested() || device_->have_error())))
  {
    return;
  }
  completed_buffer_samples_ = render_scheduler_.get_num_rendered_samples();
  if (!render_scheduler_.is_background() && device_scene_->data.integrator.use_photon_caustics) {
    PhotonViewportProbe result;
    for (const auto &work : path_trace_works_) {
      const PhotonViewportProbe &p = work->photon_probe;
      result.all_emitted += p.all_emitted;
      result.all_stored += p.all_stored;
      result.completed = max(result.completed, p.completed);
      if (!p.maps) {
        continue;
      }
      result.maps = max(result.maps, p.maps);
      result.device_maps += p.maps;
      result.volume_stored += p.volume_stored;
      result.requested = p.requested;
      result.capacity = result.capacity ? min(result.capacity, p.capacity) : p.capacity;
      result.max_emission = result.max_emission ? min(result.max_emission, p.max_emission) :
                                                  p.max_emission;
      result.interval = p.interval;
      result.sample_limit = p.sample_limit;
      result.has_volumes |= p.has_volumes;
      result.deposit_cv = std::max(result.deposit_cv, p.deposit_cv);
      result.emitted += p.emitted;
      result.stored += p.stored;
      result.sampled += p.sampled;
      result.isolated += p.isolated;
      result.wider_helped += p.wider_helped;
      result.in_frame += p.in_frame;
      result.subpixel += p.subpixel;
      result.radius_limited += p.radius_limited;
      result.pixel_scale_sum += p.pixel_scale_sum;
      result.radius = p.radius;
      result.max_scale = p.max_scale;
    }
    const thread_scoped_lock lock(photon_probe_mutex_);
    published_photon_probe_ = result;
  }

  /* Update the guiding field using the training data/samples collected during the rendering
   * iteration/progression. */
  const bool train_guiding = device_scene_->data.integrator.train_guiding;
  if (use_guiding && train_guiding) {
    guiding_update_structures();
  }

  /* Pairs of independent global rounds estimate the noise. For sparse emission budgets
   * wait for camera coverage before treating repeated black observations as convergence. */
  const bool sufficient_vcm_coverage =
      !vcm_paths_ || double(completed_buffer_samples_) * vcm_paths_ >=
                         4.0 * device_scene_->data.cam.width * device_scene_->data.cam.height;
  if (sufficient_vcm_coverage) {
    adaptive_sample(render_work);
  }
  if (render_cancel_.is_requested) {
    return;
  }

  if (!photon_final_phase_) {
    /* Preserve both raw estimators across the per-tile phase boundary. Only
     * the second phase may finalize, denoise or publish the tile file. */
    render_work.tile.write = false;
    render_work.full.write = false;
    render_work.tile.denoise = false;
    render_work.tile.lpe_denoise = false;
    render_work.cryptomatte.postprocess = false;
    render_work.display.use_denoised_result = false;
  }

  cryptomatte_postprocess(render_work);
  if (render_cancel_.is_requested) {
    return;
  }

  /* A rejected scene update can schedule a final display-only work item before
   * film constants and buffers are uploaded. Never launch a merge against that
   * incomplete layout, or an already failed device context. */
  if (completed_buffer_samples_ != 0 && !(progress_ && progress_->get_error()) &&
      !device_->have_error())
  {
    if (photon_replicas_) {
      photon_reduce_work_->merge_photon_estimates();
    }
    else {
      parallel_for_each(path_trace_works_,
                        [&](unique_ptr<PathTraceWork> &work) { work->merge_photon_estimates(); });
    }
  }

  denoise(render_work);
  if (render_cancel_.is_requested) {
    return;
  }

  denoise_volume_guiding_buffers(render_work, has_volume);
  if (render_cancel_.is_requested) {
    return;
  }

  write_tile_buffer(render_work);
  ++lpe_buffer_revision_;
  const bool viewport_batch = display_ && !render_scheduler_.is_background() &&
                              render_work.path_trace.num_samples && completed_buffer_samples_;
  if (viewport_batch && device_scene_->data.integrator.use_photon_caustics &&
      film_->get_lpe_preview()->evaluate) {
    /* Give the nonlinear photon Viewer an opportunity to refresh after each completed batch. */
    render_work.display.update = true;
  }
  const bool capture_preview = viewport_batch &&
                               (render_work.display.update || !lpe_batch_preview_ ||
                                film_->display_pass_name_changed() ||
                                lpe_display_revision_.load(std::memory_order_acquire) !=
                                    lpe_displayed_revision_);
  update_display(render_work);
  if (capture_preview) {
    /* The sampling batch has joined before its display snapshot is replaced here. */
    capture_lpe_batch_preview();
  }

  progress_update_if_needed(render_work);

  finalize_full_buffer_on_disk(render_work);
}

void PathTrace::render_init_kernel_execution()
{
  for (auto &&path_trace_work : path_trace_works_) {
    path_trace_work->init_execution();
  }
}

void PathTrace::render_deinit_kernel_execution()
{
  for (auto &&path_trace_work : path_trace_works_) {
    path_trace_work->deinit_execution();
  }
}

/* Scale down an Y coordinate for slicing the buffer. */
static int scale_window_y(const int window_y,
                          const int window_height,
                          const int scaled_window_height,
                          const float resolution_divider)
{
  if (window_y >= window_height) {
    return scaled_window_height;
  }

  return min(int(window_y / resolution_divider), scaled_window_height);
}

/*
 * Get the parameters of the horizontal slice of the buffer, for a given work index and
 * balancing weights. Note the result can be empty with many devices and small height.
 *
 * The split is computed at the full resolution, and then scaled down. This keeps the slices
 * filling the window exactly at every resolution and keeps a slice that is empty at full
 * resolution empty at the downscaled resolution. Slicing at different resolutions with
 * float weights can lead to mismatches.
 */
static BufferParams slice_buffer_params(const BufferParams &buffer_params,
                                        const float resolution_divider,
                                        const int full_res_window_height,
                                        const vector<WorkBalanceInfo> &work_balance_infos,
                                        const int index,
                                        const int overscan)
{
  const int num_works = work_balance_infos.size();

  /* Find the Y coordinates at which the slice starts and ends, at the full resolution. */
  int full_res_window_y = 0;
  int full_res_window_end_y = 0;

  for (int i = 0; i <= index; i++) {
    full_res_window_y = full_res_window_end_y;

    const double weight = work_balance_infos[i].weight;
    const int slice_window_height = max(lround(full_res_window_height * weight), 1);

    const int remaining_window_height = max(0, full_res_window_height - full_res_window_y);
    full_res_window_end_y = full_res_window_y +
                            ((i < num_works - 1) ?
                                 min(slice_window_height, remaining_window_height) :
                                 remaining_window_height);
  }

  /* Scale the Y coordinates down to the resolution of the buffer. */
  const int window_y = scale_window_y(
      full_res_window_y, full_res_window_height, buffer_params.window_height, resolution_divider);
  const int window_end_y = scale_window_y(full_res_window_end_y,
                                          full_res_window_height,
                                          buffer_params.window_height,
                                          resolution_divider);

  const int slice_window_full_y = buffer_params.full_y + buffer_params.window_y + window_y;

  BufferParams slice_params = buffer_params;

  slice_params.full_y = max(slice_window_full_y - overscan, buffer_params.full_y);
  slice_params.window_y = slice_window_full_y - slice_params.full_y;
  slice_params.window_height = window_end_y - window_y;

  slice_params.height = slice_params.window_y + slice_params.window_height + overscan;
  slice_params.height = min(slice_params.height,
                            buffer_params.height + buffer_params.full_y - slice_params.full_y);

  slice_params.update_offset_stride();

  return slice_params;
}

void PathTrace::update_allocated_work_buffer_params()
{
  if (photon_replicas_) {
    for (auto &work : path_trace_works_) {
      work->get_render_buffers()->reset(big_tile_params_);
    }
    photon_reduce_work_->get_render_buffers()->reset(big_tile_params_);
    return;
  }
  const int overscan = tile_manager_.get_tile_overscan();

  const int num_works = path_trace_works_.size();
  for (int i = 0; i < num_works; ++i) {
    const BufferParams slice_params = slice_buffer_params(
        big_tile_params_, 1.0f, big_tile_params_.window_height, work_balance_infos_, i, overscan);

    RenderBuffers *buffers = path_trace_works_[i]->get_render_buffers();
    buffers->reset(slice_params);
  }
}

static BufferParams scale_buffer_params(const BufferParams &params, const float resolution_divider)
{
  BufferParams scaled_params = params;

  scaled_params.window_x = int(params.window_x / resolution_divider);
  scaled_params.window_y = int(params.window_y / resolution_divider);
  scaled_params.window_width = max(1, int(params.window_width / resolution_divider));
  scaled_params.window_height = max(1, int(params.window_height / resolution_divider));

  /* Scaled down buffer size, but not smaller than the window that we need to write into. */
  scaled_params.width = max(int(params.width / resolution_divider),
                            scaled_params.window_x + scaled_params.window_width);
  scaled_params.height = max(int(params.height / resolution_divider),
                             scaled_params.window_y + scaled_params.window_height);

  scaled_params.full_x = int(params.full_x / resolution_divider);
  scaled_params.full_y = int(params.full_y / resolution_divider);
  scaled_params.full_width = max(1, int(params.full_width / resolution_divider));
  scaled_params.full_height = max(1, int(params.full_height / resolution_divider));

  scaled_params.update_offset_stride();

  return scaled_params;
}

void PathTrace::update_effective_work_buffer_params(const RenderWork &render_work)
{
  const float denoised_resolution_divider = render_work.denoised_resolution_divider;
  const float resolution_divider = render_work.resolution_divider / denoised_resolution_divider;

  const BufferParams denoised_big_tile_params = scale_buffer_params(big_tile_params_,
                                                                    denoised_resolution_divider);
  const BufferParams scaled_big_tile_params = scale_buffer_params(denoised_big_tile_params,
                                                                  resolution_divider);

  const int overscan = tile_manager_.get_tile_overscan();
  const int scaled_overscan = int(overscan / resolution_divider);
  const int full_res_window_height = big_tile_params_.window_height;

  const int num_works = path_trace_works_.size();
  for (int i = 0; i < num_works; ++i) {
    const BufferParams denoised_slice_params = slice_buffer_params(denoised_big_tile_params,
                                                                   denoised_resolution_divider,
                                                                   full_res_window_height,
                                                                   work_balance_infos_,
                                                                   i,
                                                                   overscan);

    const BufferParams slice_params = slice_buffer_params(scaled_big_tile_params,
                                                          render_work.resolution_divider,
                                                          full_res_window_height,
                                                          work_balance_infos_,
                                                          i,
                                                          scaled_overscan);

    path_trace_works_[i]->set_effective_buffer_params(
        scaled_big_tile_params, slice_params, denoised_big_tile_params, denoised_slice_params);
  }

  if (photon_replicas_) {
    for (auto &work : path_trace_works_) {
      work->set_effective_buffer_params(scaled_big_tile_params, scaled_big_tile_params,
                                        denoised_big_tile_params, denoised_big_tile_params);
    }
    photon_reduce_work_->set_effective_buffer_params(scaled_big_tile_params, scaled_big_tile_params,
                                                     denoised_big_tile_params, denoised_big_tile_params);
  }

  render_state_.effective_big_tile_params = scaled_big_tile_params;
  render_state_.effective_denoised_big_tile_params = denoised_big_tile_params;
}

void PathTrace::update_work_buffer_params_if_needed(const RenderWork &render_work)
{
  if (render_state_.need_reset_params) {
    update_allocated_work_buffer_params();
  }

  if (render_state_.need_reset_params ||
      render_state_.resolution_divider != render_work.resolution_divider)
  {
    update_effective_work_buffer_params(render_work);
  }

  render_state_.resolution_divider = render_work.resolution_divider;
  render_state_.need_reset_params = false;
}

void PathTrace::init_render_buffers(const RenderWork &render_work)
{
  configure_photon_replicas();
  update_work_buffer_params_if_needed(render_work);

  /* Handle initialization scheduled by the render scheduler. */
  if (render_work.init_render_buffers) {
    completed_buffer_samples_ = 0;
    parallel_for_each(path_trace_works_, [&](unique_ptr<PathTraceWork> &path_trace_work) {
      path_trace_work->zero_render_buffers();
    });

    if (photon_replicas_) {
      photon_reduce_work_->zero_render_buffers();
    }
    tile_buffer_read();
  }
}

void PathTrace::path_trace(RenderWork &render_work)
{
  if (!render_work.path_trace.num_samples) {
    return;
  }

  LOG_DEBUG << "Will path trace " << render_work.path_trace.num_samples
            << " samples at the resolution divider " << render_work.resolution_divider;

  const double start_time = time_dt();

  const int num_works = path_trace_works_.size();

  thread_capture_fp_settings();

  const SamplingEpoch epoch{
      device_scene_->data.film.photon_compact          ? SamplingDomain::PHOTON_FULL_FRAME :
      (photon_cache_native_ || photon_estimator_ == 0) ? SamplingDomain::NATIVE_TILE :
      photon_estimator_ == 1                           ? SamplingDomain::PHOTON_TILE :
                                                         SamplingDomain::COUPLED_TILE,
      render_work.path_trace.start_sample,
      render_work.path_trace.num_samples,
      num_works,
      make_int4(big_tile_params_.full_x,
                big_tile_params_.full_y,
                big_tile_params_.width,
                big_tile_params_.height),
      device_scene_->photon_caustics_revision};
  if (sampling_epoch_begin_cb) {
    sampling_epoch_begin_cb(epoch);
  }

  if (photon_replicas_) {
    auto &buffer = photon_reduce_work_->get_render_buffers()->buffer;
    std::fill_n(buffer.data(), buffer.size(), 0.0f);
  }
  const auto trace_work = [&](int i) {
    const double work_start_time = time_dt();
    const int num_samples = render_work.path_trace.num_samples;

    PathTraceWork *path_trace_work = path_trace_works_[i].get();
    if (path_trace_work->get_device()->have_error()) {
      return;
    }

    if (photon_test_replicas_) {
      path_trace_work->init_execution();
    }
    PathTraceWork::RenderStatistics statistics;
    if (device_scene_->data.integrator.use_photon_caustics) {
      /* A photon map is immutable while camera paths query it. Split only photon rendering at
       * absolute sample boundaries, independently of scheduler batching, tiles and sample subsets.
       * Each new round replaces the map; the film averages its estimates through camera samples.
       * There must be no camera paths in flight while the photon prepass borrows their SoA slots.
       */
      const int interval = max(device_scene_->data.integrator.photon_caustics_update_interval, 1);
      float occupancy_sum = 0.0f;
      int rendered_samples = 0;
      while (rendered_samples < num_samples && !is_cancel_requested() &&
             !path_trace_work->get_device()->have_error())
      {
        /* start_sample already includes sample_offset. */
        const int sample = render_work.path_trace.start_sample + rendered_samples;
        const int chunk_samples = min(interval - sample % interval,
                                      num_samples - rendered_samples);
        PathTraceWork::RenderStatistics chunk_statistics;
        path_trace_work->render_estimator_samples(
            chunk_statistics, sample, chunk_samples, render_work.path_trace.sample_offset);
        if (path_trace_work->photon_memory_blocked) {
          return;
        }
        occupancy_sum += chunk_statistics.occupancy * chunk_samples;
        rendered_samples += chunk_samples;
      }
      statistics.occupancy = rendered_samples ? occupancy_sum / rendered_samples : 0.0f;
    }
    else {
      path_trace_work->render_estimator_samples(statistics,
                                                render_work.path_trace.start_sample,
                                                num_samples,
                                                render_work.path_trace.sample_offset);
    }

    DCHECK(isfinite(statistics.occupancy));

    const double work_end_time = time_dt();
    const double work_time = work_end_time - work_start_time;
    if (photon_replicas_ && photon_test_hybrid(device_->info)) {
      const char *label = getenv("CYCLES_PHOTON_TEST_LABEL");
      fprintf(stderr,
              "PHOTON_HYBRID case=%s replica=%d backend=%s seed=%u sample=%d samples=%d "
              "begin=%.9f end=%.9f phase=%s\n",
              label ? label : "render",
              i,
              path_trace_work->get_device()->info.type == DEVICE_CPU ? "CPU" : "OPTIX",
              path_trace_work->photon_sampling_seed(),
              render_work.path_trace.start_sample,
              num_samples,
              work_start_time - start_time,
              work_end_time - start_time,
              device_scene_->data.film.photon_compact ? "photon_cache" :
              photon_cache_native_                    ? "native_tiles" :
              photon_estimator_ == 0                  ? "native_phase" :
              photon_estimator_ == 1                  ? "photon_phase" :
                                                        "coupled");
    }
    work_balance_infos_[i].time_spent += work_time;
    work_balance_infos_[i].occupancy = statistics.occupancy;

    LOG_INFO << "Rendered " << num_samples << " samples in " << work_time << " seconds ("
             << work_time / num_samples
             << " seconds per sample), occupancy: " << statistics.occupancy;
    if (photon_replicas_ && !is_cancel_requested() && !path_trace_work->get_device()->have_error())
    {
      merge_photon_replica(*path_trace_work, i);
    }
  };
  if (photon_test_replicas_) {
    for (int i = 0; i < num_works; ++i) {
      trace_work(i);
    }
  }
  else {
    parallel_for(0, num_works, trace_work);
  }
  if (has_blocked_photon_work()) {
    return;
  }
  if (photon_replicas_ && !is_cancel_requested() && !device_->have_error()) {
    photon_reduce_work_->init_execution();
    photon_reduce_work_->copy_render_buffers_to_device();
    photon_reduce_work_->set_estimator_progress(render_work.path_trace.start_sample +
                                                    render_work.path_trace.num_samples,
                                                render_work.path_trace.sample_offset);
  }

  if (!is_cancel_requested() && !device_->have_error() && sampling_epoch_complete_cb) {
    sampling_epoch_complete_cb(epoch);
  }

  float occupancy_accum = 0.0f;
  for (const WorkBalanceInfo &balance_info : work_balance_infos_) {
    occupancy_accum += balance_info.occupancy;
  }
  const float occupancy = occupancy_accum / num_works;
  render_scheduler_.report_path_trace_occupancy(render_work, occupancy);

  render_scheduler_.report_path_trace_time(
      render_work, time_dt() - start_time, is_cancel_requested());
}

void PathTrace::adaptive_sample(RenderWork &render_work)
{
  if (!render_work.adaptive_sampling.filter) {
    return;
  }

  bool did_reschedule_on_idle = false;

  while (true) {
    LOG_DEBUG << "Will filter adaptive stopping buffer, threshold "
              << render_work.adaptive_sampling.threshold;
    if (render_work.adaptive_sampling.reset) {
      LOG_DEBUG << "Will re-calculate convergency flag for currently converged pixels.";
    }

    const double start_time = time_dt();

    uint num_active_pixels = 0;
    if (photon_replicas_) {
      num_active_pixels = photon_reduce_work_->adaptive_sampling_converge_filter_count_active(
          render_work.adaptive_sampling.threshold, render_work.adaptive_sampling.reset);
    }
    else {
      parallel_for_each(path_trace_works_, [&](unique_ptr<PathTraceWork> &path_trace_work) {
        const uint num_active_pixels_in_work =
            path_trace_work->adaptive_sampling_converge_filter_count_active(
                render_work.adaptive_sampling.threshold, render_work.adaptive_sampling.reset);
        if (num_active_pixels_in_work) {
          atomic_add_and_fetch_u(&num_active_pixels, num_active_pixels_in_work);
        }
      });
    }

    render_scheduler_.report_adaptive_filter_time(
        render_work, time_dt() - start_time, is_cancel_requested());

    if (num_active_pixels == 0) {
      LOG_DEBUG << "All pixels converged.";
      if (!render_scheduler_.render_work_reschedule_on_converge(render_work)) {
        break;
      }
      LOG_DEBUG << "Continuing with lower threshold.";
    }
    else if (did_reschedule_on_idle) {
      break;
    }
    else if (num_active_pixels < 128 * 128) {
      /* NOTE: The hardcoded value of 128^2 is more of an empirical value to keep GPU busy so that
       * there is no performance loss from the progressive noise floor feature.
       *
       * A better heuristic is possible here: for example, use maximum of 128^2 and percentage of
       * the final resolution. */
      if (!render_scheduler_.render_work_reschedule_on_idle(render_work)) {
        LOG_DEBUG << "Rescheduling is not possible: final threshold is reached.";
        break;
      }
      LOG_DEBUG << "Rescheduling lower threshold.";
      did_reschedule_on_idle = true;
    }
    else {
      break;
    }
  }
  if (photon_replicas_) {
    broadcast_photon_convergence();
  }
}

bool PathTrace::begin_dlss_animation_frame(const int frame, const string &key)
{
  if (key.empty()) {
    animation_ = {};
    return false;
  }
  animation_.reuse = animation_.complete && animation_.frame + 1 == frame &&
                     animation_.key == key && animation_.denoiser != nullptr;
  if (!animation_.reuse) {
    animation_.joint = {};
    animation_.guides.free_memory();
  }
  animation_.complete = false;
  animation_.frame = frame;
  animation_.key = key;
  return animation_.reuse;
}

void PathTrace::set_dlss_output_size(const int2 size, const int tile_size)
{
  dlss_output_size_ = size;
  dlss_tile_size_ = tile_size;
  if (display_) {
    display_->set_output_size(size);
  }
}

void PathTrace::set_denoiser_params(const DenoiseParams &params)
{
  if (!lpe_denoise_params_.equals(params) || lpe_denoise_params_.use_gpu != params.use_gpu) {
    if (lpe_denoise_params_.type != params.type || lpe_denoise_params_.use_gpu != params.use_gpu)
      lpe_denoiser_.reset();
    lpe_denoised_plan_.reset();
    lpe_denoise_params_ = params;
  }
  if (!params.use) {
    denoiser_.reset();
    render_scheduler_.set_denoiser_params(params);
    return;
  }

  GraphicsInteropDevice interop_device;
  if (display_) {
    interop_device = display_->graphics_interop_get_device();
  }

  Device *effective_denoise_device;
  Device *cpu_fallback_device = cpu_device_.get();
  const DenoiseParams effective_denoise_params = get_effective_denoise_params(
      denoise_device_, cpu_fallback_device, params, interop_device, effective_denoise_device);

  bool need_to_recreate_denoiser = false;
  if (denoiser_) {
    const DenoiseParams old_denoiser_params = denoiser_->get_params();

    const bool is_cpu_denoising = old_denoiser_params.type == DENOISER_OPENIMAGEDENOISE &&
                                  old_denoiser_params.use_gpu == false;
    const bool always_gpu_denoising = effective_denoise_params.type == DENOISER_DLSS ||
                                      effective_denoise_params.type == DENOISER_OPTIX;
    const bool requested_gpu_denoising = always_gpu_denoising ||
                                         (effective_denoise_params.type ==
                                              DENOISER_OPENIMAGEDENOISE &&
                                          effective_denoise_params.use_gpu == true);
    if (requested_gpu_denoising && is_cpu_denoising &&
        effective_denoise_device->info.type == DEVICE_CPU)
    {
      /* It won't be possible to use GPU denoising when according to user settings we have
       * only CPU as available denoising device. So we just exiting early to avoid
       * unnecessary denoiser recreation or parameters update. */
      return;
    }

    const bool is_same_denoising_device_type = old_denoiser_params.use_gpu ==
                                               effective_denoise_params.use_gpu;
    /* Optix Denoiser is not supporting CPU devices, so use_gpu option is not
     * shown in the UI and changes in the option value should not be checked. */
    if (old_denoiser_params.type == effective_denoise_params.type &&
        (is_same_denoising_device_type || always_gpu_denoising))
    {
      denoiser_->set_params(effective_denoise_params);
    }
    else {
      need_to_recreate_denoiser = true;
    }
  }
  else {
    /* if there is no denoiser and param.use is true, then we need to create it. */
    need_to_recreate_denoiser = true;
  }

  if (need_to_recreate_denoiser) {
    denoiser_ = Denoiser::create(
        effective_denoise_device, cpu_fallback_device, effective_denoise_params, interop_device);

    if (denoiser_) {
      /* Only take into account the "immediate" cancel to have interactive rendering responding to
       * navigation as quickly as possible, but allow to run denoiser after user hit Escape key
       * while doing offline rendering. */
      denoiser_->is_cancelled_cb = [this]() { return render_cancel_.is_requested; };
    }
  }

  /* Use actual parameters, if available */
  if (denoise_device_ && denoiser_) {
    render_scheduler_.set_denoiser_params(denoiser_->get_params());
  }
  else {
    render_scheduler_.set_denoiser_params(effective_denoise_params);
  }
}

void PathTrace::set_adaptive_sampling(const AdaptiveSampling &adaptive_sampling)
{
  render_scheduler_.set_adaptive_sampling(adaptive_sampling);
}

void PathTrace::cryptomatte_postprocess(const RenderWork &render_work)
{
  if (!render_work.cryptomatte.postprocess) {
    return;
  }
  LOG_DEBUG << "Perform cryptomatte work.";

  if (photon_replicas_) {
    photon_reduce_work_->cryptomatte_postproces();
    return;
  }
  parallel_for_each(path_trace_works_, [&](unique_ptr<PathTraceWork> &path_trace_work) {
    path_trace_work->cryptomatte_postproces();
  });
}

/* A light group can itself be a Combined pass. Material colors and AO share
 * history and spatial weights, but never receive a radiance residual. */
static bool dlss_material_pass(const PassType type)
{
  return type == PASS_DIFFUSE_COLOR || type == PASS_GLOSSY_COLOR ||
         type == PASS_TRANSMISSION_COLOR || type == PASS_SUBSURFACE_COLOR || type == PASS_AO ||
         type == PASS_SHADOW_CATCHER || type == PASS_VOLUME_MAJORANT;
}

static bool dlss_joint_pass(const PassType type, const bool lightgroup)
{
  return lightgroup || (type > PASS_COMBINED && type < PASS_CATEGORY_LIGHT_END) ||
         dlss_material_pass(type);
}

/* All additive partitions receive the same temporal coefficients. This preserves
 * overlapping LPE identities without assigning a lamp to an unrelated residual.
 * Noisy Image, counts, masks and Deep bypass this host-side history. */
bool PathTrace::update_joint_history(const BufferParams &p, const float *src,
                                     const int samples, const int2 size)
{
#ifdef WITH_DLSS
  auto &t = *temporal_probe_;
  auto &joint = joint_frame_;
  const int channels = int(joint.offsets.size()) * 3;
  const int combined = p.get_pass_offset(PASS_COMBINED);
  const int catcher = p.get_pass_offset(PASS_SHADOW_CATCHER);
  const int majorant = p.get_pass_offset(PASS_VOLUME_MAJORANT);
  const int depth = p.get_pass_offset(PASS_DENOISING_DEPTH);
  const int normal = p.get_pass_offset(PASS_DENOISING_NORMAL);
  const int motion = p.get_pass_offset(PASS_DENOISING_BACKWARD_MOTION);
  const bool animation = !animation_.key.empty() && tile_manager_.get_num_tiles() == 1;
  const size_t pixels = size_t(p.width) * p.height;
  if (combined < 0 || !channels || t.output.size() != size_t(size.x) * size.y ||
      (animation && (depth < 0 || normal < 0 || motion < 0)))
  {
    return false;
  }

  /* Keep a single previous camera observation per pixel. Channel names and slots
   * must still match, even when the number of enabled passes is unchanged. */
  const bool first = t.calls == 1;
  const bool reproject = first && animation && animation_.reuse &&
                         animation_.passes == p.passes && animation_.guides.size() == pixels &&
                         animation_.joint.offsets == joint.offsets &&
                         animation_.joint.pixels.size() == pixels * channels &&
                         !std::getenv("CYCLES_DLSS_TEST_HISTORY_RESET");
  const bool save = animation && completed_buffer_samples_ == render_scheduler_.get_num_samples();
  vector<float4> next_guides;
  if (save) {
    next_guides.resize(pixels);
  }
  if (first) {
    t.weights.assign(pixels, 0.0f);
    t.previous_passes.assign(pixels * channels, 0.0f);
  }
  const int step = samples - t.joint_samples;
  if (step <= 0) {
    return false;
  }
  parallel_for(p.window_y, p.window_y + p.window_height, [&](int y) {
    const int ry = int((2 * int64_t(y) + 1) * size.y / (2 * p.height));
    for (int x = p.window_x; x < p.window_x + p.window_width; ++x) {
      const int rx = int((2 * int64_t(x) + 1) * size.x / (2 * p.width));
      const size_t i = size_t(y) * p.width + x;
      const float *film = src + i * p.pass_stride;
      const float4 target = t.output[size_t(ry) * size.x + rx];
      const float3 filtered = make_float3(target.x, target.y, target.z);
      float *dst = joint.pixels.data() +
                   (size_t(p.full_y + y) * p.full_width + p.full_x + x) * channels;

      if (save || reproject) {
        const float3 n = safe_normalize(
            make_float3(film[normal], film[normal + 1], film[normal + 2]));
        const float z = film[depth] / samples;
        if (save) {
          next_guides[i] = make_float4(n.x, n.y, n.z, z);
        }
        if (reproject) {
          const float px = x + film[motion] / samples;
          const float py = y + film[motion + 1] / samples;
          const float pz = z + film[motion + 2] / samples;
          if (px >= 0 && px <= p.width - 1 && py >= 0 && py <= p.height - 1) {
            /* Reject disocclusions before interpolation. Use the same taps for
             * every signed component, including overlapping LPE selections. */
            for (int yy = int(py); yy <= min(int(py) + 1, p.height - 1); ++yy) {
              for (int xx = int(px); xx <= min(int(px) + 1, p.width - 1); ++xx) {
                const size_t j = size_t(yy) * p.width + xx;
                const float4 g = animation_.guides[j];
                const float3 pn = make_float3(g.x, g.y, g.z);
                if (fabsf(g.w - pz) > 0.02f * max(fabsf(pz), 1.0e-4f) ||
                    len_squared(n - pn) > 0.2f)
                {
                  continue;
                }
                const float *old = animation_.joint.pixels.data() + j * channels;
                const float3 prev = make_float3(old[0], old[1], old[2]);
                const float error = len(prev - filtered) / (len(prev) + len(filtered) + 1.0e-6f);
                const float w = (1.0f - fabsf(px - xx)) * (1.0f - fabsf(py - yy)) *
                                min(8, animation_.joint_samples) * sqr(1.0f - error);
                t.weights[i] += w;
                for (int c = 0; c < channels; ++c) {
                  dst[c] += old[c] * w;
                }
              }
            }
            if (t.weights[i] > 0.0f) {
              for (int c = 0; c < channels; ++c) {
                dst[c] /= t.weights[i];
              }
            }
          }
        }
      }
      /* Difference the untouched Film sums exactly once. Common confidence from
       * RR keeps a single bright path from being discarded in just one pass. */
      const float3 rgb = make_float3(film[combined], film[combined + 1], film[combined + 2]) /
                         samples;
      const float confidence = len(rgb) + len(filtered) + 1.0e-6f;
      const float weight = step / (1.0f + len(rgb - filtered) / confidence);
      t.weights[i] += weight;
      const float gain = weight / t.weights[i];
      float *previous = t.previous_passes.data() + i * channels;
      for (const auto &[offset, slot] : joint.offsets) {
        for (int c = 0; c < 3; ++c) {
          float &v = dst[slot + c];
          float &sum = previous[slot + c];
          /* Track resolved ratios and transmittance directly. Differencing
           * cumulative divisions would bias subsequent samples. */
          if (offset == majorant) {
            v += gain * (t.majorant[i] - v);
          }
          else if (offset == catcher && !t.catcher.empty()) {
            v += gain * (t.catcher[3 * i + c] - v);
          }
          else {
            v += gain * ((film[offset + c] - sum) / step - v);
            sum = film[offset + c];
          }
        }
      }
    }
  });
  t.joint_samples = samples;
  if (first && animation) {
    animation_.joint = {};
    animation_.guides.free_memory();
  }
  if (save) {
    animation_.passes = p.passes;
    animation_.guides.swap(next_guides);
    animation_.joint_samples = samples;
  }
  LOG_DEBUG << "DLSS joint sample " << t.calls << " planes " << channels / 3
            << " reproject " << reproject;
  return true;
#else
  return false;
#endif
}

int PathTrace::dlss_samples_until_update() const
{
  if (temporal_probe_ && temporal_probe_->history) {
    const auto &h = *temporal_probe_->history;
    return max(1, h.batch - (completed_buffer_samples_ - h.consumed));
  }
  return 1;
}

int PathTrace::dlss_history_batch() const
{
#ifdef WITH_DLSS
  const char *value = std::getenv("CYCLES_DLSS_TEST_HISTORY_SPP");
  if (!value || !dlss_output_size_.x || !animation_.key.empty()) {
    return 0;
  }
  const auto &data = device_scene_->data;
  const bool photon = data.integrator.use_photon_caustics;
  const bool lt = device_scene_->light_tracing_paths != 0;
  if (lt || photon) {
    return 0;
  }
  if (temporal_tiles_ == 0 &&
      render_scheduler_.is_background() && denoiser_ &&
      denoiser_->get_params().type == DENOISER_DLSS && denoiser_->get_params().dlss_progressive &&
      !render_scheduler_.get_time_limit() && !render_scheduler_.is_adaptive_sampling_used() &&
      !render_scheduler_.get_sample_offset() && !get_deep_output_driver() && !lpe_query_active() &&
      !device_scene_->dlss_denoise_passes && data.cam.shuttertime == -1.0f &&
      data.cam.cliplength != FLT_MAX && data.cam.type == CAMERA_PERSPECTIVE &&
      !data.cam.aperturesize && data.integrator.pixel_jitter.x == FLT_MAX &&
      tile_manager_.get_num_tiles() == 1 && path_trace_works_.size() == 1 &&
      path_trace_works_.front()->get_device() == denoiser_->get_denoiser_device())
  {
    char *end = nullptr;
    const long batch = std::strtol(value, &end, 10);
    const int limit = render_scheduler_.get_num_samples();
    if (batch > 0 && batch <= limit && *end == '\0') {
      return int(batch);
    }
  }
#endif
  return 0;
}

void PathTrace::trace_history_test(RenderWork &work)
{
#ifdef WITH_DLSS
  const auto &pt = work.path_trace;
  const auto &data = device_scene_->data;
  if (!temporal_probe_ && pt.num_samples == 1 && pt.start_sample == 0) {
    if (const int batch = dlss_history_batch()) {
      temporal_probe_ = make_unique<TemporalProbe>();
      temporal_probe_->history = make_unique<SampleHistory>();
      auto &h = *temporal_probe_->history;
      h.batch = batch;
      h.reset_each = std::getenv("CYCLES_DLSS_TEST_HISTORY_RESET") != nullptr;
      h.cumulative_control = std::getenv("CYCLES_DLSS_TEST_HISTORY_CUMULATIVE") != nullptr;
      LOG_INFO << "DLSS history test batch " << h.batch << " reset_each " << h.reset_each
               << " cumulative " << h.cumulative_control;
    }
  }
  if (pt.num_samples && temporal_probe_ && temporal_probe_->history) {
    auto &h = *temporal_probe_->history;
    if (pt.start_sample == h.consumed) {
      h.jitter = h.sequence.next();
    }
    /* camera_sample subtracts this value from the integer corner. Keep the
     * center of the final render pixel at (x + 0.5, y + 0.5). NGX receives
     * only the displacement relative to that center. */
    KernelData local = data;
    local.integrator.pixel_jitter = h.jitter - make_float2(0.5f);
    auto *gpu = path_trace_works_.front()->get_device();
    gpu->const_copy_to("data", &local, sizeof(local));
    SCOPED_DEFER({
      local = data;
      gpu->const_copy_to("data", &local, sizeof(local));
    });
    trace_with_lpe_preview(work);
    return;
  }
#endif
  trace_with_lpe_preview(work);
}

/* Final render only. DLSS receives the scene and caustics from the same Film.
 * Raw Film remains the source for Noisy Image and unfiltered LPE passes. */
bool PathTrace::denoise_temporal(const RenderWork &work)
{
#ifdef WITH_DLSS
  const bool joint = device_scene_->dlss_denoise_passes;
  const auto &data = device_scene_->data;
  const bool photon = data.integrator.use_photon_caustics;
  const bool lt = device_scene_->light_tracing_paths != 0;
  /* A deferred solver needs the completed Film before denoising. */
  const bool waiting_for_light = (lt && device_scene_->light_tracing_order == 1) ||
                                 (photon && (photon_cache_native_ || photon_estimator_ == 1 ||
                                             !photon_final_phase_));
  if (!dlss_output_size_.x || !render_scheduler_.is_background() ||
      !denoiser_ || denoiser_->get_params().type != DENOISER_DLSS ||
      !denoiser_->get_params().dlss_progressive || render_scheduler_.is_adaptive_sampling_used() ||
      get_deep_output_driver() || lpe_query_active() || waiting_for_light)
  {
    return false;
  }
  const BufferParams &p = render_state_.effective_big_tile_params;
  /* Both counts are relative to the requested subset. The absolute offset is
   * used only when tracing. Keep the latest observation for early timeouts. */
  const int total = render_scheduler_.get_num_samples();
  const int spp = completed_buffer_samples_;
  const int samples = get_num_samples_in_buffer();
  const bool last = spp == total;
  const bool animation = !animation_.key.empty() && tile_manager_.get_num_tiles() == 1;
  const size_t pixels = size_t(p.width) * p.height;
  const auto disable = [&]() {
    LOG_WARNING << "DLSS temporal inputs unavailable at " << spp << "/" << total
                << ", falling back to merged Film";
    temporal_probe_.reset();
    temporal_frame_.free_memory();
    joint_frame_ = {};
    temporal_tiles_ = -1;
    return false;
  };
  if (temporal_tiles_ < 0) {
    return false;
  }
  if (!work.path_trace.num_samples) {
    return temporal_probe_ != nullptr;
  }
  SampleHistory *history = temporal_probe_ ? temporal_probe_->history.get() : nullptr;
  if (p.width != p.stride || p.full_x < 0 || p.full_y < 0 || p.full_x + p.width > p.full_width ||
      p.full_y + p.height > p.full_height || (!history && work.path_trace.num_samples != 1) ||
      samples < 1 || spp > total)
  {
    return disable();
  }
  if (history) {
    if (samples != spp || spp <= history->consumed || spp - history->consumed > history->batch) {
      return disable();
    }
    if (!last && spp - history->consumed < history->batch) {
      temporal_probe_->preview = false;
      return true;
    }
  }
  const int2 raster = make_int2(p.full_width, p.full_height);
  const bool disjoint = history && !history->cumulative_control;
  /* Film is kept intact for unfiltered passes. An observation contains only
   * the new radiance, with the centered, progressive camera guides. */
  const bool incremental = !history && (total > 1 || animation);
  const int2 output = dlss_output_size_;
  const int2 start = make_int2(dlss_boundary(p.full_x, raster.x, output.x),
                               dlss_boundary(p.full_y, raster.y, output.y));
  const int2 size = make_int2(dlss_boundary(p.full_x + p.width, raster.x, output.x),
                              dlss_boundary(p.full_y + p.height, raster.y, output.y)) -
                    start;
  const double begin = time_dt();
  RenderBuffers gathered(cpu_device_.get());
  RenderBuffers *resident = nullptr;
  const bool matte = p.get_pass_offset(PASS_SHADOW_CATCHER_MATTE) != PASS_UNUSED;
  if (!matte && !incremental && !disjoint && !joint && !photon_replicas_ &&
      path_trace_works_.size() == 1 &&
      path_trace_works_.front()->get_device() == denoiser_->get_denoiser_device())
  {
    auto *buffer = path_trace_works_.front()->get_render_buffers();
    if (buffer->params.width == p.width && buffer->params.height == p.height &&
        buffer->params.pass_stride == p.pass_stride && buffer->params.stride == p.width)
    {
      resident = buffer;
    }
  }
  const RenderBuffers *host = nullptr;
  if (!resident && (photon_replicas_ || path_trace_works_.size() == 1)) {
    PathTraceWork *source = photon_replicas_ ? photon_reduce_work_.get() :
                                               path_trace_works_[0].get();
    if (source->get_render_buffers()->buffer.size() < pixels * p.pass_stride ||
        !source->copy_render_buffers_from_device())
    {
      return disable();
    }
    host = source->get_render_buffers();
  }
  else if (!resident) {
    gathered.reset(p);
    copy_to_render_buffers(&gathered);
    host = &gathered;
  }
  const float *src = host ? host->buffer.data() : nullptr;
  if (!temporal_probe_) {
    temporal_probe_ = make_unique<TemporalProbe>();
    if (spp != 1) {
      return disable();
    }
    if (joint) {
      if (joint_frame_.offsets.empty()) {
        auto &offsets = joint_frame_.offsets;
        offsets.emplace(p.get_pass_offset(PASS_COMBINED), 0);
        for (const auto &pass : p.passes) {
          const int channels = pass.type == PASS_VOLUME_MAJORANT ? 1 : 3;
          if (pass.mode != PassMode::NOISY || pass.offset < 0 ||
              pass.get_info().num_components != channels || pass.offset > p.pass_stride - channels)
          {
            continue;
          }
          if (dlss_joint_pass(pass.type, !pass.lightgroup.empty())) {
            offsets.emplace(pass.offset, int(offsets.size() * 3));
          }
        }
        joint_frame_.pixels.assign(size_t(raster.x) * raster.y * 3 * offsets.size(), 0.0f);
      }
    }
  }
  auto &t = *temporal_probe_;
  const bool majorant = joint && p.get_pass_offset(PASS_VOLUME_MAJORANT) != PASS_UNUSED;
  if (majorant || (matte && (joint || p.use_approximate_shadow_catcher))) {
    /* Use the same alpha and ratio conventions as the Film accessor. Leave
     * both Noisy Image and Noisy Shadow Catcher untouched for compositing. */
    const auto resolve = [&](const PassType type, const int channels, vector<float> &out) {
      const auto *pass = p.find_pass(type, PassMode::NOISY);
      if (!pass) {
        return false;
      }
      PassAccessor::PassAccessInfo info(*pass);
      info.use_approximate_shadow_catcher = p.use_approximate_shadow_catcher;
      info.use_approximate_shadow_catcher_background = !p.use_transparent_background;
      const PassAccessorCPU accessor(info, 1.0f, samples);
      out.resize(pixels * channels);
      return accessor.get_render_tile_pixels(host, p, {out.data(), channels});
    };
    if ((majorant && !resolve(PASS_VOLUME_MAJORANT, 1, t.majorant)) ||
        (matte && joint && !resolve(PASS_SHADOW_CATCHER, 3, t.catcher)) ||
        (matte && p.use_approximate_shadow_catcher &&
         !resolve(PASS_SHADOW_CATCHER_MATTE, 4, t.matte)))
    {
      return disable();
    }
  }
  if (!resident && !t.input) {
    BufferParams packed;
    if (!DLSSDenoiser::pack_layout(p, packed, t.offsets)) {
      return disable();
    }
    packed.full_x = packed.full_y = packed.window_x = packed.window_y = 0;
    packed.full_width = packed.window_width = packed.width;
    packed.full_height = packed.window_height = packed.height;
    packed.update_offset_stride();
    t.input = make_unique<RenderBuffers>(denoiser_->get_denoiser_device());
    t.input->reset(packed);
    if (incremental) {
      t.previous.assign(pixels, zero_float4());
    }
    if (disjoint) {
      history->previous.assign(pixels * t.offsets.size(), 0.0f);
    }
    if (!t.input->buffer.data()) {
      return disable();
    }
  }
  auto &input = resident ? *resident : *t.input;
  std::atomic<bool> valid(true);
  if (!resident) {
    input.params.samples = disjoint ? spp - history->consumed : samples;
    const int count = input.params.get_pass_offset(PASS_SAMPLE_COUNT);
    const int motion = disjoint ? input.params.get_pass_offset(PASS_DENOISING_BACKWARD_MOTION) : 0;
    const int specular = disjoint ? input.params.get_pass_offset(PASS_DENOISING_SPECULAR_MOTION) : 0;
    if (disjoint && (motion < 0 || specular < 0 || count < 0)) {
      return disable();
    }
    parallel_for(0, p.height, [&](int y) {
      for (int x = 0; x < p.width; ++x) {
        const size_t i = size_t(y) * p.width + x;
        const float *pixel = src + i * p.pass_stride;
        float *q = input.buffer.data() + i * input.params.pass_stride;
        for (int k = 0; k < int(t.offsets.size()); ++k) {
          q[k] = pixel[t.offsets[k]];
        }
        if (!t.matte.empty()) {
          const float *rgba = t.matte.data() + 4 * i;
          for (int c = 0; c < 3; ++c) {
            q[c] = rgba[c] * samples;
          }
          q[3] = (1.0f - rgba[3]) * samples;
        }
        if (count != PASS_UNUSED && pass_float_as_uint(q[count]) != uint(samples)) {
          valid.store(false, std::memory_order_relaxed);
          return;
        }
        if (incremental) {
          float4 &prior = t.previous[i];
          const float4 sum = make_float4(q[0], q[1], q[2], q[3]);
          /* Keep the same normalization as the guides and the sample-count
           * pass. One round may include multiple photon replicas. */
          const float4 obs = (sum - prior) * float(spp);
          prior = sum;
          q[0] = obs.x;
          q[1] = obs.y;
          q[2] = obs.z;
          q[3] = obs.w;
        }
        if (disjoint) {
          /* The two motion passes refer to animation frames. For repeated
           * observations at a fixed scene time only the camera jitter changes. */
          float *previous = history->previous.data() + i * t.offsets.size();
          for (int k = 0; k < int(t.offsets.size()); ++k) {
            if (k == count) {
              const uint n = uint(input.params.samples);
              memcpy(q + k, &n, sizeof(n));
            }
            else {
              const float sum = q[k];
              q[k] -= previous[k];
              previous[k] = sum;
            }
          }
          q[motion] = q[motion + 1] = q[specular] = q[specular + 1] = 0.0f;
        }
      }
    });
  }
  auto *rr = static_cast<DLSSDenoiser *>(denoiser_.get());
  /* One history per shot. Only its first observation in each following frame
   * looks back through the scene motion vectors. */
  if (animation) {
    if (!animation_.denoiser) {
      animation_.denoiser = make_unique<DLSSDenoiser>(denoiser_->get_denoiser_device(),
                                                      denoiser_->get_params());
    }
    animation_.denoiser->set_params(denoiser_->get_params());
    rr = static_cast<DLSSDenoiser *>(animation_.denoiser.get());
  }
  using History = DLSSDenoiser::History;
  History mode = History::RESET;
  const bool force_reset = std::getenv("CYCLES_DLSS_TEST_HISTORY_RESET") != nullptr;
  if (!force_reset) {
    if (t.calls) {
      mode = History::SAME_FRAME;
    }
    else if (animation && animation_.reuse) {
      mode = History::PREVIOUS_FRAME;
    }
  }
  const bool reuse = mode != History::RESET;
  const float2 jitter = disjoint ? history->jitter : make_float2(0.0f);
  t.preview = display_ && (last || spp == 1 || film_->display_pass_name_changed() ||
                           (work.display.update && begin - t.last_preview >= 0.1));
  const bool readback = incremental || last || joint || t.preview || render_scheduler_.get_time_limit();
  if (photon && incremental && !matte && std::getenv("CYCLES_DLSS_TEST_PHOTON_INPUT")) {
    /* Inspect the actual RR upload, before the integrated pass reuses its storage.
     * Summing these normalized observations must reproduce the raw Combined film. */
    const int caustics = p.get_pass_offset(PASS_CAUSTICS);
    double observation = 0.0, film_sum = 0.0, photon_sum = 0.0;
    for (size_t i = 0; i < pixels; ++i) {
      const float *q = input.buffer.data() + i * input.params.pass_stride;
      const float *pixel = src + i * p.pass_stride;
      for (int c = 0; c < 3; ++c) {
        observation += double(q[c]) / samples;
        film_sum += pixel[t.offsets[c]];
        if (caustics != PASS_UNUSED) {
          photon_sum += pixel[caustics + c];
        }
      }
    }
    LOG_INFO << "DLSS joint photon input spp " << spp << " observation " << observation
             << " film " << film_sum << " caustics " << photon_sum;
  }
  if (!valid.load() || !rr->reconstruct_tile(input, size, t.output, mode, readback,
                                             resident ? samples : 0, jitter)) {
    return disable();
  }
  if (history) {
    LOG_INFO << "DLSS history input " << (disjoint ? history->consumed : 0) << ".." << spp
             << " reuse " << reuse << " jitter " << jitter.x << " " << jitter.y
             << " camera " << history->jitter.x << " " << history->jitter.y;
    history->consumed = spp;
    if (last) {
      history->previous.free_memory();
    }
  }
  ++t.calls;
  if (incremental) {
    /* RR's finite memory is useful for new detail, but a long render should
     * also benefit from the full integration time. Track the per-round result
     * throughout the exposure, with a linear ramp to discount the warm-up. */
    if (t.calls == 1) {
      t.mean = t.output;
    }
    else {
      const float gain = 2.0f / (t.calls + 1);
      parallel_for(0, size.y, [&](int y) {
        for (int x = 0; x < size.x; ++x) {
          const size_t i = size_t(y) * size.x + x;
          t.mean[i] += gain * (t.output[i] - t.mean[i]);
        }
      });
    }

    /* A slower history constrains the radiance drift of the one-sample signal.
     * Seed it late in a new shot, then advance it at frame rate.
     * Repeatedly feeding overlapping Film sums biases RR toward early samples.
     * Only this second history runs at reduced cadence. */
    const bool continuing = animation && animation_.reuse && animation_.stable_ready;
    const int seed_sample = total - max(1, total / 4);
    if ((total > 1 && !continuing && spp == seed_sample) || (last && (total > 1 || continuing))) {
      auto &stable = animation ? animation_.stable : t.stable;
      if (!stable) {
        stable = make_unique<DLSSDenoiser>(denoiser_->get_denoiser_device(),
                                          denoiser_->get_params());
      }
      stable->set_params(denoiser_->get_params());
      const History integrated = force_reset ? History::RESET :
                                 !t.integrated.empty() ? History::SAME_FRAME :
                                 continuing ? History::PREVIOUS_FRAME : History::RESET;
      parallel_for(0, p.height, [&](int y) {
        for (int x = 0; x < p.width; ++x) {
          const size_t i = size_t(y) * p.width + x;
          float *q = input.buffer.data() + i * input.params.pass_stride;
          memcpy(q, &t.previous[i], sizeof(float4));
        }
      });
      LOG_DEBUG << "DLSS integrated spp " << spp << "/" << total << " history "
                << (integrated == History::PREVIOUS_FRAME ? "frame" :
                    integrated == History::SAME_FRAME ? "sample" : "reset");
      if (!static_cast<DLSSDenoiser *>(stable.get())->reconstruct_tile(
              input, size, t.integrated, integrated))
      {
        return disable();
      }
    }
    if (t.integrated.empty()) {
      t.output = t.mean;
    }
    else {
      /* Preserve short-term detail in both the preview and the saved image.
       * Give the noisier short exposure more weight as the other ages. */
      constexpr float detail_weight = 0.125f;
      const float weight = last ? detail_weight :
                                  1.0f - (1.0f - detail_weight) * seed_sample / spp;
      parallel_for(0, size.y, [&](int y) {
        for (int x = 0; x < size.x; ++x) {
          const size_t i = size_t(y) * size.x + x;
          t.output[i] = mix(t.integrated[i], t.mean[i], weight);
        }
      });
    }
  }
  if (joint && !update_joint_history(p, src, samples, size)) {
    return disable();
  }
  if (animation && last) {
    animation_.complete = true;
    animation_.stable_ready = !t.integrated.empty();
    LOG_INFO << "DLSS animation observation frame " << animation_.frame << " reuse "
             << animation_.reuse << " camera samples " << samples << " input " << raster
             << " output " << size;
  }
  LOG_INFO << "DLSS temporal spp " << spp << "/" << total << " calls " << t.calls
           << " joint " << joint << " resident " << bool(resident) << " readback " << readback
           << " history " << (mode == History::PREVIOUS_FRAME ? "frame" :
                              mode == History::SAME_FRAME ? "sample" : "reset")
           << " elapsed_ms " << (time_dt() - begin) * 1000;
  if (last) {
    if (tile_manager_.get_num_tiles() == 1) {
      temporal_frame_.swap(t.output);
    }
    else {
      const int2 a = make_int2(p.full_x + p.window_x, p.full_y + p.window_y);
      DLSSDenoiser::merge_tile(t.output, raster, output, a,
                                a + make_int2(p.window_width, p.window_height),
                                tile_manager_.get_tile_overscan(), temporal_frame_);
    }
    ++temporal_tiles_;
    t.input.reset();
    if (!t.preview) {
      t.output.free_memory();
    }
    t.weights.free_memory();
    t.previous_passes.free_memory();
    t.majorant.free_memory();
    t.catcher.free_memory();
    t.matte.free_memory();
    t.previous.free_memory();
    t.mean.free_memory();
    t.integrated.free_memory();
    t.stable.reset();
  }
  return true;
#else
  (void)work;
  return false;
#endif
}

void PathTrace::denoise(const RenderWork &render_work)
{
#ifdef WITH_DLSS
  /* The LPE display can reconstruct its own edited color later in update_display(). */
  if (!render_scheduler_.is_background() && denoiser_ &&
      denoiser_->get_params().type == DENOISER_DLSS)
  {
    static_cast<DLSSDenoiser *>(denoiser_.get())
        ->set_preview_path_settings(device_scene_->data.integrator);
  }
#endif
  const auto preview = film_->get_lpe_preview();
  if (display_ && !(render_scheduler_.is_background() && denoiser_ &&
                    denoiser_->get_params().type == DENOISER_DLSS) &&
      (preview->combined || preview->evaluate || !preview->pass.empty() || !preview->terms.empty())) {
    /* This display needs its edited image denoised, not the unedited Combined. */
    return;
  }
  if (denoise_temporal(render_work)) {
    return;
  }
  if (!render_work.tile.denoise) {
    return;
  }

  if (!denoiser_) {
    /* Denoiser was not configured, so nothing to do here. */
    return;
  }

  LOG_DEBUG << "Perform denoising work.";

  const double start_time = time_dt();

  RenderBuffers *buffer_to_denoise = nullptr;
  bool allow_inplace_modification = false;

  Device *denoiser_device = denoiser_->get_denoiser_device();
  if (path_trace_works_.size() > 1 && denoiser_device && !big_tile_denoise_work_) {
    big_tile_denoise_work_ = PathTraceWork::create(denoiser_device, film_, device_scene_, nullptr);
  }

  if (big_tile_denoise_work_) {
    big_tile_denoise_work_->set_effective_buffer_params(
        render_state_.effective_big_tile_params,
        render_state_.effective_big_tile_params,
        render_state_.effective_denoised_big_tile_params,
        render_state_.effective_denoised_big_tile_params);

    buffer_to_denoise = big_tile_denoise_work_->get_render_buffers();
    buffer_to_denoise->reset(render_state_.effective_denoised_big_tile_params);

    copy_to_render_buffers(buffer_to_denoise);

    allow_inplace_modification = true;
  }
  else {
    DCHECK_EQ(path_trace_works_.size(), 1);

    buffer_to_denoise = path_trace_works_.front()->get_render_buffers();
  }

  if (denoiser_->denoise_buffer(render_state_.effective_big_tile_params,
                                render_state_.effective_denoised_big_tile_params,
                                buffer_to_denoise,
                                get_num_samples_in_buffer(),
                                allow_inplace_modification,
                                device_scene_->data.integrator.pixel_jitter))
  {
    render_state_.has_denoised_result = true;
  }

  render_scheduler_.report_denoise_time(render_work, time_dt() - start_time);
}

void PathTrace::denoise_volume_guiding_buffers(const RenderWork &render_work,
                                               const bool has_volume)
{
  if (!has_volume || !render_work.volume_guiding_denoise) {
    return;
  }

  LOG_DEBUG << "Denoise volume guiding buffers.";

  const double start_time = time_dt();

  /* TODO: in the multi-GPU case, we can denoise on one device and copy to the rest, instead of
   * denoising on each device separately. */
  parallel_for_each(path_trace_works_, [&](unique_ptr<PathTraceWork> &path_trace_work) {
    path_trace_work->denoise_volume_guiding_buffers();
  });

  render_scheduler_.report_volume_guiding_denoise_time(render_work, time_dt() - start_time);
}

void PathTrace::set_output_driver(unique_ptr<OutputDriver> driver)
{
  output_driver_ = std::move(driver);
}

void PathTrace::set_display_driver(unique_ptr<DisplayDriver> driver)
{
  /* The display driver is the source of the drawing context which might be used by
   * path trace works. Make sure there is no graphics interop using resources from
   * the old display, as it might no longer be available after this call. */
  destroy_gpu_resources();

  if (driver) {
    display_ = make_unique<PathTraceDisplay>(std::move(driver));
  }
  else {
    display_ = nullptr;
  }
}

void PathTrace::set_deep_output_driver(unique_ptr<DeepOutputDriver> driver)
{
  deep_output_driver_ = std::move(driver);
}

void PathTrace::zero_display()
{
  if (display_) {
    display_->zero();
  }
}

void PathTrace::draw()
{
  if (!display_) {
    return;
  }

  did_draw_after_reset_ |= display_->draw();
}

void PathTrace::flush_display()
{
  if (!display_) {
    return;
  }

  display_->flush();
}

/* F12 and the final writer use the same joint estimates. Only the selected
 * output is evaluated here, before taking the graphics context lock. */
bool PathTrace::display_temporal(const RenderWork &work)
{
  if (!display_ || !temporal_probe_ || !render_scheduler_.is_background() ||
      device_->have_error() || getenv("CYCLES_PHOTON_TEST_PREVIEW_FILE"))
  {
    return false;
  }
  const auto name = film_->get_display_pass_name();
  const auto plan = film_->get_lpe_preview();
  const bool combined = name.empty() ? film_->get_display_pass() == PASS_COMBINED :
                                       name == ustring("Combined");
  const auto program = film_->get_lpe_program();
  const auto *expression = !combined && program ? program->find_display_output(name.string()) :
                                                 nullptr;
  if (combined) {
    if (plan->combined || plan->evaluate || !plan->terms.empty() || !plan->pass.empty()) {
      return false;
    }
  }
  else {
    if (joint_frame_.pixels.empty() || tile_manager_.get_num_tiles() != 1 || name.empty() ||
        name == ustring("Noisy Shadow Catcher")) {
      return false;
    }
    const auto *pass = big_tile_params_.get_actual_display_pass(name.string(), PassMode::NOISY);
    if (!expression && (!pass || !dlss_joint_pass(pass->type, !pass->lightgroup.empty()) ||
                        !joint_frame_.offsets.count(pass->offset)))
    {
      return false;
    }
  }
  auto &t = *temporal_probe_;
  if (!t.preview) {
    return true;
  }
  const auto &p = render_state_.effective_big_tile_params;
  const auto project = [&](int x, int y) {
    return make_int2(dlss_boundary(x, p.full_width, dlss_output_size_.x),
                     dlss_boundary(y, p.full_height, dlss_output_size_.y));
  };
  const int2 start = project(p.full_x, p.full_y);
  const int2 size = project(p.full_x + p.width, p.full_y + p.height) - start;
  const int2 a = project(p.full_x + p.window_x, p.full_y + p.window_y);
  const int2 b = project(p.full_x + p.window_x + p.window_width,
                         p.full_y + p.window_y + p.window_height);
  const int2 core = b - a;
  const auto &image = t.output.empty() ? temporal_frame_ : t.output;
  if (image.size() != size_t(size.x) * size.y) {
    return false;
  }
  const double now = time_dt();
  std::vector<float> rgb;
  if (!combined) {
    /* The single-device Film is already on the host for update_joint_history.
     * Use a gathered copy for a split render. Masks inside LPE expressions can
     * then read their original, unfiltered Film values at the same resolution. */
    RenderBuffers gathered(cpu_device_.get());
    RenderBuffers *source;
    if (photon_replicas_ || path_trace_works_.size() == 1) {
      source = (photon_replicas_ ? photon_reduce_work_.get() : path_trace_works_[0].get())
                   ->get_render_buffers();
    }
    else {
      gathered.reset(p);
      copy_to_render_buffers(&gathered);
      source = &gathered;
    }
    if (source->params.width != p.width || source->params.height != p.height ||
        source->params.stride != p.width || source->params.pass_stride != p.pass_stride ||
        !source->buffer.data())
    {
      return false;
    }
    full_frame_state_ = {source, size, image.data(), true, &joint_frame_};
    SCOPED_DEFER(full_frame_state_ = {});
    const PathTraceTile tile(*this);
    if (expression) {
      if (!program->display_evaluate ||
          !program->display_evaluate(*program, expression->expression, tile, rgb) ||
          rgb.size() != image.size() * 3)
      {
        return false;
      }
    }
    else {
      rgb.resize(image.size() * 3);
      if (!tile.get_pass_pixels(name.string(), 3, rgb.data())) {
        return false;
      }
    }
  }
  const auto convert = [&](const float4 v) {
    return half4{float_to_half_display(v.x * p.exposure),
                 float_to_half_display(v.y * p.exposure),
                 float_to_half_display(v.z * p.exposure),
                 float_to_half(clamp(v.w, 0.0f, 1.0f))};
  };
  if (!display_->update_begin(core.x, core.y)) {
    return false;
  }
  SCOPED_DEFER(display_->update_end());
  half4 *mapped = display_->map_texture_buffer();
  if (!mapped) {
    return false;
  }
  parallel_for(0, core.y, [&](int y) {
    const size_t src = size_t(y + a.y - start.y) * size.x + a.x - start.x;
    half4 *dst = mapped + size_t(y) * core.x;
    for (int x = 0; x < core.x; ++x) {
      if (combined) {
        dst[x] = convert(image[src + x]);
      }
      else {
        const float *v = rgb.data() + 3 * (src + x);
        dst[x] = {float_to_half_display(v[0]),
                  float_to_half_display(v[1]),
                  float_to_half_display(v[2]),
                  float_to_half(1.0f)};
      }
    }
  });
  display_->unmap_texture_buffer();
  t.preview = false;
  t.last_preview = now;
  LOG_DEBUG << "DLSS F12 preview sample " << completed_buffer_samples_ << " core " << core
            << " offset " << a << " pass " << (combined ? "Combined" : name.c_str());
  render_scheduler_.report_display_update_time(work, time_dt() - now);
  return true;
}

void PathTrace::update_display(const RenderWork &render_work)
{
  /* The render window can select Combined between scene sync and the first
   * sample. Resolve that choice before routing this update to RR or raw Film. */
  const ustring previous_display_name = film_->get_display_pass_name();
  if (display_ && temporal_probe_) {
    film_->update_display_pass_name();
  }
  if (display_temporal(render_work)) {
    return;
  }
  if (photon_cache_native_) {
    update_photon_cache_display(render_work, render_work.tile.write);
    return;
  }

  /* A user pass change should be shown after this completed batch, even when
   * the normal progressive display cadence would skip the update. */
  const uint64_t lpe_display_revision = lpe_display_revision_.load(std::memory_order_acquire);
  if (!render_work.display.update && previous_display_name == film_->get_display_pass_name() &&
      !film_->display_pass_name_changed() &&
      lpe_display_revision == lpe_displayed_revision_)
  {
    return;
  }

  /* A failed GPU batch has no pixels to upload. Vulkan pixel buffers are
   * allocated by the writer; an empty upload can hide the original error. */
  if (device_->have_error()) {
    return;
  }

  if (!display_ && !output_driver_) {
    LOG_DEBUG << "Ignore display update.";
    return;
  }

  if (full_params_.width == 0 || full_params_.height == 0) {
    LOG_DEBUG << "Skipping PathTraceDisplay update due to 0 size of the render buffer.";
    return;
  }

  const double start_time = time_dt();

  if (output_driver_) {
    LOG_DEBUG << "Invoke buffer update callback.";

    const PathTraceTile tile(*this);
    output_driver_->update_render_tile(tile);
  }

  if (display_) {
    LOG_DEBUG << "Perform copy to GPUDisplay work.";

    if (!temporal_probe_) {
      film_->update_display_pass_name();
    }
    const bool lpe_denoised = update_lpe_denoised_preview(render_work);
    const ustring display_name = film_->get_display_pass_name();
    const auto program = film_->get_lpe_program();
    const LPEOutput *lpe_output = program ? program->find_display_output(display_name.string()) : nullptr;
    const string buffer_name = program ? program->display_buffer_name(display_name.string()) :
                                         display_name.string();
    const bool output_expression = lpe_output && buffer_name == display_name.string();
    const auto display_pass = [&](const PassMode mode) {
      return display_name.empty() ?
                 big_tile_params_.get_actual_display_pass(film_->get_display_pass(), mode) :
                 big_tile_params_.get_actual_display_pass(buffer_name, mode);
    };
    const BufferPass *noisy_pass = display_pass(PassMode::NOISY);
    const BufferPass *denoised_pass = display_pass(PassMode::DENOISED);
    if (display_name != previous_display_name && getenv("CYCLES_DISPLAY_PASS_TRACE")) {
      fprintf(stderr, "[Cycles display] name=%s group=%s offset=%d samples=%d\n",
              display_name.c_str(), noisy_pass ? noisy_pass->lightgroup.c_str() : "",
              noisy_pass ? noisy_pass->offset : PASS_UNUSED, get_num_samples_in_buffer());
    }
    const PassType pass_type = noisy_pass ? noisy_pass->type : film_->get_display_pass();
    const auto lpe_preview = film_->get_lpe_preview();
    const bool expression_preview = bool(lpe_preview->evaluate);
    const bool dlss_edit = lpe_denoised && denoiser_ &&
                           denoiser_->get_params().type == DENOISER_DLSS &&
                           lpe_denoised_plan_ == lpe_preview && pass_type == PASS_COMBINED &&
                           !output_expression;
    const bool show_denoised = dlss_edit ||
        (!lpe_preview->combined && !expression_preview && lpe_preview->terms.empty() &&
        lpe_preview->pass.empty() &&
        ((render_work.display.use_denoised_result && has_denoised_result() && denoised_pass &&
          denoised_pass->offset != PASS_UNUSED) || is_volume_guiding_pass(pass_type)));

    const int texture_width = show_denoised ?
                                  render_state_.effective_denoised_big_tile_params.window_width :
                                  render_state_.effective_big_tile_params.window_width;
    const int texture_height = show_denoised ?
                                   render_state_.effective_denoised_big_tile_params.window_height :
                                   render_state_.effective_big_tile_params.window_height;
    std::vector<float> output_pixels;
    if (output_expression) {
      const PathTraceTile tile(*this, true);
      if (!program->display_evaluate ||
          !program->display_evaluate(*program, lpe_output->expression, tile, output_pixels) ||
          output_pixels.size() != size_t(texture_width) * texture_height * 3) {
        LOG_WARNING << "Unable to evaluate LPE display output " << display_name;
        return;
      }
    }
    /* Resolve CPU expressions/readbacks before update_begin takes Blender's graphics-context
     * lock. An expensive Light Edit/Viewer must not hold up the main thread's drawing while
     * waiting for Cycles device buffers or evaluating the image graph. */
    std::vector<half4> prepared_rgba;
    if (output_expression) {
      prepared_rgba.resize(size_t(texture_width) * texture_height);
      parallel_for(int64_t(0), int64_t(prepared_rgba.size()), [&](int64_t i) {
        const float *p = output_pixels.data() + i * 3;
        prepared_rgba[i] = {float_to_half_display(p[0]),
                            float_to_half_display(p[1]),
                            float_to_half_display(p[2]),
                            float_to_half(1.0f)};
      });
    }
    else if (lpe_denoised && lpe_denoised_plan_ == lpe_preview &&
             lpe_denoised_rgba_.size() == size_t(texture_width) * texture_height * 4)
    {
      prepared_rgba.resize(size_t(texture_width) * texture_height);
      parallel_for(int64_t(0), int64_t(prepared_rgba.size()), [&](int64_t i) {
        const float *p = lpe_denoised_rgba_.data() + i * 4;
        prepared_rgba[i] = {float_to_half_display(p[0]),
                            float_to_half_display(p[1]),
                            float_to_half_display(p[2]),
                            float_to_half(p[3])};
      });
    }
    else if (expression_preview) {
      const PathTraceTile tile(*this, true);
      std::vector<float> rgb;
      const string selection = film_->get_lpe_display_output();
      /* Use the native effective viewport dimensions, including HiDPI pixel
       * sizes and initial coarse previews. Never substitute Combined on failure. */
      if (tile.size != make_int2(texture_width, texture_height) ||
          !lpe_preview->evaluate(tile, rgb) ||
          rgb.size() != size_t(texture_width) * texture_height * 3)
      {
        return;
      }
      capture_lpe_expression_preview(tile, selection);
      prepared_rgba.resize(size_t(texture_width) * texture_height);
      parallel_for(int64_t(0), int64_t(prepared_rgba.size()), [&](int64_t i) {
        prepared_rgba[i] = {float_to_half_display(rgb[3 * i]),
                            float_to_half_display(rgb[3 * i + 1]),
                            float_to_half_display(rgb[3 * i + 2]),
                            float_to_half(1.0f)};
      });
    }
    if (!display_->update_begin(texture_width, texture_height)) {
      LOG_ERROR << "Error beginning GPUDisplay update.";
      return;
    }

    const PassMode pass_mode = show_denoised ? PassMode::DENOISED : PassMode::NOISY;
    const int num_samples = get_num_samples_in_buffer();
    if (!prepared_rgba.empty()) {
      display_->copy_pixels_to_texture(prepared_rgba.data(), 0, 0, texture_width, texture_height);
    }
    else if (big_tile_denoise_work_ && show_denoised) {
      big_tile_denoise_work_->copy_to_display(display_.get(), pass_mode, num_samples);
    }
    else if (photon_replicas_) {
      photon_reduce_work_->copy_to_display(display_.get(), pass_mode, num_samples);
    }
    else {
      for (auto &&path_trace_work : path_trace_works_) {
        path_trace_work->copy_to_display(display_.get(), pass_mode, num_samples);
      }
    }

    display_->update_end();
  }

  lpe_displayed_revision_ = lpe_display_revision;
  render_scheduler_.report_display_update_time(render_work, time_dt() - start_time);
}

void PathTrace::rebalance(const RenderWork &render_work)
{
  if (photon_replicas_ || !render_work.rebalance) {
    return;
  }

  const int num_works = path_trace_works_.size();

  if (num_works == 1) {
    LOG_DEBUG << "Ignoring rebalance work due to single device render.";
    return;
  }

  const double start_time = time_dt();

  if (LOG_IS_ON(LOG_LEVEL_DEBUG)) {
    LOG_DEBUG << "Perform rebalance work.";
    LOG_DEBUG << "Per-device path tracing time (seconds):";
    for (int i = 0; i < num_works; ++i) {
      LOG_DEBUG << path_trace_works_[i]->get_device()->info.description << ": "
                << work_balance_infos_[i].time_spent;
    }
  }

  const bool did_rebalance = work_balance_do_rebalance(work_balance_infos_);

  if (LOG_IS_ON(LOG_LEVEL_DEBUG)) {
    LOG_DEBUG << "Calculated per-device weights for works:";
    for (int i = 0; i < num_works; ++i) {
      LOG_DEBUG << path_trace_works_[i]->get_device()->info.description << ": "
                << work_balance_infos_[i].weight;
    }
  }

  if (!did_rebalance) {
    LOG_DEBUG << "Balance in path trace works did not change.";
    render_scheduler_.report_rebalance_time(render_work, time_dt() - start_time, false);
    return;
  }

  RenderBuffers big_tile_cpu_buffers(cpu_device_.get());
  big_tile_cpu_buffers.reset(render_state_.effective_big_tile_params);

  copy_to_render_buffers(&big_tile_cpu_buffers);

  render_state_.need_reset_params = true;
  update_work_buffer_params_if_needed(render_work);

  copy_from_render_buffers(&big_tile_cpu_buffers);

  render_scheduler_.report_rebalance_time(render_work, time_dt() - start_time, true);
}

void PathTrace::sync_deep_output_buffers()
{
  if (!deep_output_driver_ || !deep_output_driver_->is_enabled()) {
    return;
  }

  vector<DeepOutputDriver::SliceParams> slices;
  slices.reserve(path_trace_works_.size());

  for (auto &&path_trace_work : path_trace_works_) {
    const BufferParams &params = path_trace_work->get_effective_buffer_params();
    DeepOutputDriver::SliceParams slice;
    slice.device = path_trace_work->get_device();
    /* Deep pixels and tile offsets are local to the rendered data window. */
    slice.full_x = params.full_x - full_params_.full_x;
    slice.full_y = params.full_y - full_params_.full_y;
    slice.width = params.width;
    slice.height = params.height;
    slice.window_x = params.window_x;
    slice.window_y = params.window_y;
    slice.window_width = params.window_width;
    slice.window_height = params.window_height;
    slices.push_back(slice);
  }

  deep_output_driver_->sync_device_buffers(slices, device_scene_->data);
  deep_output_driver_->update_device_kernel_data(device_scene_->data, photon_estimator_ == 1);
}

void PathTrace::write_tile_buffer(const RenderWork &render_work)
{
  if (!render_work.tile.write) {
    return;
  }

  LOG_DEBUG << "Write tile result.";

  render_state_.tile_written = true;

  const bool has_multiple_tiles = tile_manager_.has_multiple_tiles();

  if (deep_output_driver_ && deep_output_driver_->is_enabled()) {
    const int2 tile_size = get_render_tile_size();
    const int2 tile_offset = get_render_tile_offset();
    vector<float> beauty_pixels(static_cast<size_t>(tile_size.x) * tile_size.y * 4);
    vector<float> sample_count_pixels(static_cast<size_t>(tile_size.x) * tile_size.y);
    bool has_beauty = false;
    bool has_sample_count = false;

    get_deep_tile_pixels(beauty_pixels, has_beauty, sample_count_pixels, has_sample_count);

    /* The raw Combined buffer includes the catcher as an ordinary object. Use the
     * native, un-denoised camera matte for both tiled and single-tile Deep output. */
    const bool has_catcher = device_scene_->data.film.deep_physical &&
                             device_scene_->data.integrator.has_shadow_catcher;
    if (has_catcher) {
      const PathTraceTile tile(*this);
      has_beauty = tile.get_pass_pixels(PASS_SHADOW_CATCHER_MATTE, 4, beauty_pixels.data());
      const BufferParams &params = get_render_tile_params();
      const bool opaque_background = params.use_approximate_shadow_catcher &&
                                     !params.use_transparent_background;
      deep_output_driver_->set_catcher_background(opaque_background);
      if (has_beauty && opaque_background) {
        /* The split catcher rays do not write Physical Deep side planes. Read
         * only the requested native Environment, before denoising/compositing. */
        for (const auto &source : film_->deep_native_sources) {
          if (source.type == PASS_BACKGROUND && source.lightgroup.empty()) {
            vector<float> environment(size_t(tile_size.x) * tile_size.y * 3);
            if (!tile.get_pass_pixels(PASS_BACKGROUND, 3, environment.data())) {
              device_->set_error("Physical Deep: failed to read the catcher environment");
              return;
            }
            deep_output_driver_->set_catcher_environment(
                source.channel, tile_offset, tile_size, std::move(environment));
            break;
          }
        }
        /* Keep the final RGB and the shadow opacity before it is overlaid on the world. */
        vector<float> matte(beauty_pixels.size());
        has_beauty = tile.get_pass_pixels(PASS_SHADOW_CATCHER_MATTE, 4, matte.data(), false);
        for (size_t i = 3; i < beauty_pixels.size(); i += 4) {
          beauty_pixels[i] = matte[i];
        }
      }
      if (!has_beauty) {
        device_->set_error("Physical Deep: failed to read the shadow catcher matte");
      }
      if (has_beauty && !has_multiple_tiles) {
        deep_output_driver_->set_beauty_buffer(beauty_pixels.data(), tile_size.x, tile_size.y);
      }
    }

    if (has_multiple_tiles) {
      deep_output_driver_->accumulate_tile(has_beauty ? beauty_pixels.data() : nullptr,
                                           has_sample_count ? sample_count_pixels.data() : nullptr,
                                           float(get_num_render_tile_samples()),
                                           tile_size.x,
                                           tile_size.y,
                                           tile_offset.x,
                                           tile_offset.y);
    }
    else if (has_sample_count) {
      /* Deep photon bins accumulate every camera sample, even when the user did
       * not request the public Debug Sample Count pass. Keep the actual count. */
      deep_output_driver_->set_sample_count_buffer(sample_count_pixels.data(),
                                                   tile_size.x,
                                                   tile_size.y,
                                                   float(get_num_render_tile_samples()));
    }
  }

  /* Write render tile result, but only if not using tiled rendering.
   *
   * Tiles are written to a file during rendering, and written to the software at the end
   * of rendering (wither when all tiles are finished, or when rendering was requested to be
   * canceled).
   *
   * Important thing is: tile should be written to the software via callback only once. */
  if (!has_multiple_tiles) {
    LOG_DEBUG << "Write tile result via buffer write callback.";
    tile_buffer_write();
  }
  /* Write tile to disk, so that the render work's render buffer can be re-used for the next tile.
   */
  else {
    LOG_DEBUG << "Write tile result to disk.";
    tile_buffer_write_to_disk();
  }
}

void PathTrace::finalize_full_buffer_on_disk(const RenderWork &render_work)
{
  if (!render_work.full.write) {
    return;
  }

  LOG_DEBUG << "Handle full-frame render buffer work.";

  if (!tile_manager_.has_written_tiles()) {
    LOG_DEBUG << "No tiles on disk.";
    return;
  }

  /* Make sure writing to the file is fully finished.
   * This will include writing all possible missing tiles, ensuring validness of the file. */
  tile_manager_.finish_write_tiles();

  /* NOTE: The rest of full-frame post-processing (such as full-frame denoising) will be done after
   * all scenes and layers are rendered by the Session (which happens after freeing Session memory,
   * so that we never hold scene and full-frame buffer in memory at the same time). */
}

void PathTrace::cancel()
{
  thread_scoped_lock lock(render_cancel_.mutex);

  /* With interactive denoisers like DLSS always render 1 complete sample,
   * otherwise interactivity becomes bad. Otherwise cancel immediately so
   * the main thread isn't blocked. */
  if (!render_scheduler_.is_denoiser_interactive() || get_num_samples_in_buffer() > 1) {
    render_cancel_.is_requested = true;
  }

  while (render_cancel_.is_rendering) {
    render_cancel_.condition.wait(lock);
  }

  render_cancel_.is_requested = false;

  if (display_) {
    display_->reset();
  }
}

int PathTrace::get_num_samples_in_buffer()
{
  return completed_buffer_samples_ * (photon_replicas_ ? int(path_trace_works_.size()) : 1);
}

bool PathTrace::is_cancel_requested()
{
  if (render_cancel_.is_requested) {
    return true;
  }

  if (progress_ != nullptr) {
    if (progress_->get_cancel()) {
      return true;
    }
  }

  return false;
}

void PathTrace::tile_buffer_write()
{
  if (!output_driver_) {
    return;
  }

  const PathTraceTile tile(*this);
  output_driver_->write_render_tile(tile);
}

void PathTrace::tile_buffer_read()
{
  if (!device_scene_->data.bake.use) {
    return;
  }

  if (!output_driver_) {
    return;
  }

  /* Read buffers back from device. */
  parallel_for_each(path_trace_works_, [&](unique_ptr<PathTraceWork> &path_trace_work) {
    path_trace_work->copy_render_buffers_from_device();
  });

  /* Read (subset of) passes from output driver. */
  const PathTraceTile tile(*this);
  if (output_driver_->read_render_tile(tile)) {
    /* Copy buffers to device again. */
    parallel_for_each(path_trace_works_, [](unique_ptr<PathTraceWork> &path_trace_work) {
      path_trace_work->copy_render_buffers_to_device();
    });
  }
}

void PathTrace::get_deep_tile_pixels(vector<float> &beauty_pixels,
                                     bool &has_beauty_pixels,
                                     vector<float> &sample_count_pixels,
                                     bool &has_sample_count_pixels)
{
  has_beauty_pixels = false;
  has_sample_count_pixels = false;

  if (!copy_render_tile_from_device()) {
    return;
  }

  const int2 tile_size = get_render_tile_size();
  const int2 tile_offset = get_render_tile_offset();
  const int fallback_sample_count = get_num_render_tile_samples();

  for (const unique_ptr<PathTraceWork> &path_trace_work : path_trace_works_) {
    RenderBuffers *buffers = path_trace_work->get_render_buffers();
    const BufferParams &params = buffers->params;

    const int combined_offset = params.get_pass_offset(PASS_COMBINED);
    const int sample_count_offset = params.get_pass_offset(PASS_SAMPLE_COUNT);

    if (params.width <= 0 || params.height <= 0 || params.stride <= 0 || params.pass_stride <= 0 ||
        buffers->buffer.size() < static_cast<size_t>(params.width) * params.height *
                                     params.pass_stride)
    {
      continue;
    }

    if (combined_offset == PASS_UNUSED && sample_count_offset == PASS_UNUSED) {
      continue;
    }

    const int64_t pass_stride = params.pass_stride;
    const int64_t row_stride = params.stride * pass_stride;
    const float *buffer = buffers->buffer.data();

    for (int y = 0; y < params.window_height; y++) {
      const int local_y = params.window_y + y;
      const int global_y = params.full_y + local_y;
      const int tile_y = global_y - tile_offset.y;
      if (local_y < 0 || local_y >= params.height || tile_y < 0 || tile_y >= tile_size.y) {
        continue;
      }

      const float *row = buffer + static_cast<int64_t>(local_y) * row_stride;
      for (int x = 0; x < params.window_width; x++) {
        const int local_x = params.window_x + x;
        const int global_x = params.full_x + local_x;
        const int tile_x = global_x - tile_offset.x;
        if (local_x < 0 || local_x >= params.width || tile_x < 0 || tile_x >= tile_size.x) {
          continue;
        }

        const float *pixel = row + static_cast<int64_t>(local_x) * pass_stride;
        const size_t dst_index = static_cast<size_t>(tile_y) * tile_size.x + tile_x;

        uint32_t sample_count = fallback_sample_count;
        if (sample_count_offset != PASS_UNUSED) {
          sample_count = pass_float_as_uint(pixel[sample_count_offset]);
          sample_count_pixels[dst_index] = fallback_sample_count > 0 ?
                                               float(sample_count) / float(fallback_sample_count) :
                                               0.0f;
          has_sample_count_pixels = true;
        }

        if (combined_offset != PASS_UNUSED) {
          const float scale = sample_count > 0 ? 1.0f / float(sample_count) : 0.0f;
          const size_t beauty_index = dst_index * 4;
          beauty_pixels[beauty_index + 0] = pixel[combined_offset + 0] * scale * params.exposure;
          beauty_pixels[beauty_index + 1] = pixel[combined_offset + 1] * scale * params.exposure;
          beauty_pixels[beauty_index + 2] = pixel[combined_offset + 2] * scale * params.exposure;
          beauty_pixels[beauty_index + 3] = combined_transparency_to_alpha(
              pixel[combined_offset + 3] * scale);
          has_beauty_pixels = true;
        }
      }
    }
  }
}

void PathTrace::tile_buffer_write_to_disk()
{
  /* Sample count pass is required to support per-tile partial results stored in the file. */
  DCHECK_NE(big_tile_params_.get_pass_offset(PASS_SAMPLE_COUNT), PASS_UNUSED);

  const int num_rendered_samples = render_scheduler_.get_num_rendered_samples();

  if (num_rendered_samples == 0) {
    /* The tile has zero samples, no need to write it. */
    return;
  }

  /* Get access to the CPU-side render buffers of the current big tile. */
  RenderBuffers *buffers;
  RenderBuffers big_tile_cpu_buffers(cpu_device_.get());

  if (path_trace_works_.size() == 1) {
    path_trace_works_[0]->copy_render_buffers_from_device();
    buffers = path_trace_works_[0]->get_render_buffers();
  }
  else {
    big_tile_cpu_buffers.reset(render_state_.effective_big_tile_params);
    copy_to_render_buffers(&big_tile_cpu_buffers);

    buffers = &big_tile_cpu_buffers;
  }

  if (!tile_manager_.write_tile(*buffers, photon_replicas_ ? int(path_trace_works_.size()) : 1)) {
    device_->set_error("Error writing tile to file");
  }
  else {
    store_photon_preview_tile(*buffers);
  }
}

void PathTrace::progress_update_if_needed(const RenderWork &render_work)
{
  if (progress_ != nullptr) {
    const int2 tile_size = get_render_tile_size();
    const uint64_t num_samples_added = uint64_t(tile_size.x) * tile_size.y *
                                       render_work.path_trace.num_samples;
    const int current_sample = render_scheduler_.get_total_rendered_samples();
    progress_->add_samples(num_samples_added, current_sample);
  }

  if (progress_update_cb) {
    progress_update_cb();
  }
}

void PathTrace::progress_set_status(const string &status, const string &substatus)
{
  if (progress_ != nullptr) {
    progress_->set_status(status, substatus);
  }
}

void PathTrace::copy_to_render_buffers(RenderBuffers *render_buffers)
{
  if (photon_replicas_) {
    photon_reduce_work_->copy_to_render_buffers(render_buffers);
    render_buffers->copy_to_device();
    return;
  }
  parallel_for_each(path_trace_works_,
                    [&render_buffers](unique_ptr<PathTraceWork> &path_trace_work) {
                      path_trace_work->copy_to_render_buffers(render_buffers);
                    });
  render_buffers->copy_to_device();
}

void PathTrace::copy_from_render_buffers(RenderBuffers *render_buffers)
{
  render_buffers->copy_from_device();
  parallel_for_each(path_trace_works_,
                    [&render_buffers](unique_ptr<PathTraceWork> &path_trace_work) {
                      path_trace_work->copy_from_render_buffers(render_buffers);
                    });
}

bool PathTrace::copy_render_tile_from_device()
{
  if (full_frame_state_.render_buffers) {
    /* Full-frame buffer is always allocated on CPU. */
    return true;
  }

  if (big_tile_denoise_work_ && render_state_.has_denoised_result) {
    if (!big_tile_denoise_work_->copy_render_buffers_from_device()) {
      return false;
    }
    if (!photon_replicas_) {
      return true;
    }
  }
  if (photon_replicas_) {
    return photon_reduce_work_->copy_render_buffers_from_device();
  }

  bool success = true;

  parallel_for_each(path_trace_works_, [&](unique_ptr<PathTraceWork> &path_trace_work) {
    if (!success) {
      return;
    }
    if (!path_trace_work->copy_render_buffers_from_device()) {
      success = false;
    }
  });

  return success;
}

static string get_layer_view_name(const RenderBuffers &buffers)
{
  string result;

  if (!buffers.params.layer.empty()) {
    result += string(buffers.params.layer);
  }

  if (!buffers.params.view.empty()) {
    if (!result.empty()) {
      result += ", ";
    }
    result += string(buffers.params.view);
  }

  return result;
}

void PathTrace::set_full_buffer_state(std::shared_ptr<FullBufferState> state)
{
  full_buffer_state_ = std::move(state);
}

void PathTrace::capture_full_buffer_context(const string_view filename)
{
  /* Scene film state is replaced by the next layer before deferred file replay. */
  full_buffer_state_->lpe_programs[string(filename)] = film_->get_lpe_program();
  if (temporal_tiles_ == 0 && tile_manager_.get_num_tiles() == 1 &&
      render_scheduler_.get_time_limit() && temporal_probe_ && temporal_probe_->calls &&
      !temporal_probe_->output.empty())
  {
    temporal_frame_.swap(temporal_probe_->output);
    ++temporal_tiles_;
  }
  const bool temporal = temporal_tiles_ == tile_manager_.get_num_tiles() && !temporal_frame_.empty();
  /* The photon cache already forces disk replay. At native resolution reuse
   * the compact RR path too, avoiding a second GPU copy of all three segments. */
  const bool compact = photon_cache_native_ && denoiser_ &&
                       denoiser_->get_params().type == DENOISER_DLSS &&
                       !full_params_.full_x && !full_params_.full_y &&
                       full_params_.width == full_params_.full_width &&
                       full_params_.height == full_params_.full_height &&
                       device_scene_->data.film.pass_shadow_catcher == PASS_UNUSED;
  if (dlss_output_size_.x || temporal || compact) {
    auto &output = full_buffer_state_->dlss_outputs[string(filename)];
    const auto &p = render_state_.effective_denoised_big_tile_params;
    output = {dlss_output_size_.x ? dlss_output_size_ :
                  compact ? make_int2(full_params_.width, full_params_.height) :
                            make_int2(p.width, p.height),
              dlss_tile_size_, {}, device_scene_->dlss_denoise_passes};
    if (temporal) {
      output.temporal.swap(temporal_frame_);
      output.joint = std::move(joint_frame_);
    }
  }
}

void PathTrace::process_full_buffer_from_disk(string_view filename)
{
  LOG_DEBUG << "Processing full frame buffer file " << filename;

  progress_set_status("Reading full buffer from disk");

  RenderBuffers full_frame_buffers(cpu_device_.get());

  DenoiseParams denoise_params;
  if (!tile_manager_.read_full_buffer_from_disk(filename, &full_frame_buffers, &denoise_params)) {
    const string error_message = "Error reading tiles from file";
    if (progress_) {
      progress_->set_error(error_message);
      progress_->set_cancel(error_message);
    }
    else {
      LOG_ERROR << error_message;
    }
    return;
  }

  const auto current_lpe_program = film_->get_lpe_program();
  const auto saved_lpe_program = full_buffer_state_->lpe_programs.find(string(filename));
  if (saved_lpe_program != full_buffer_state_->lpe_programs.end()) {
    film_->set_lpe_program(saved_lpe_program->second);
  }
  SCOPED_DEFER([&]() {
    film_->set_lpe_program(current_lpe_program);
    full_buffer_state_->lpe_programs.erase(string(filename));
  }());

  const auto photons = full_buffer_state_->photons.find(string(filename));
  const bool separate_photons = photons != full_buffer_state_->photons.end() &&
                                !photons->second.photon_gain.empty();
  const bool merge_raw_photons = photons != full_buffer_state_->photons.end() && !separate_photons;
  if (merge_raw_photons) {
    apply_photon_cache(filename, full_frame_buffers);
    if (progress_->get_error()) {
      return;
    }
  }
  auto &projections = full_buffer_state_->projections;
  const auto projection = projections.find(string(filename));
  if (projection != projections.end()) {
    const auto &cache = projection->second;
    const auto &params = full_frame_buffers.params;
    if (cache.width != params.width || cache.height != params.height ||
        cache.stride != params.pass_stride || params.full_x || params.full_y)
    {
      progress_->set_error("Light Tracing cache does not match native Film.");
      projections.erase(projection);
      return;
    }
    cache.add_to(params, full_frame_buffers.buffer.data(), 1.0f);
    projections.erase(projection);
  }

  const string layer_view_name = get_layer_view_name(full_frame_buffers);

  render_state_.has_denoised_result = false;
  int2 output_size = make_int2(0, 0);
  int output_tile = 0;
  bool denoise_passes = false;
  vector<float4> reconstructed;
  FullBufferState::JointHistory joint;
  auto &outputs = full_buffer_state_->dlss_outputs;
  const auto target = outputs.find(string(filename));
  if (target != outputs.end()) {
    output_size = target->second.size;
    output_tile = target->second.tile_size;
    denoise_passes = target->second.denoise_passes;
    /* A late raw cache merge changes Combined and all additive partitions.
     * Only reuse history that already saw the photons during tracing. */
    if (!merge_raw_photons) {
      reconstructed.swap(target->second.temporal);
      joint = std::move(target->second.joint);
    }
    outputs.erase(target);
  }

  if (output_size.x && reconstructed.size() == size_t(output_size.x) * output_size.y) {
    render_state_.has_denoised_result = true;
    LOG_INFO << "DLSS temporal Combined published after Film merge";
  }
  else if (output_size.x && !progress_->get_cancel()) {
    progress_set_status(layer_view_name, "DLSS Ray Reconstruction");
#ifdef WITH_DLSS
    denoise_params.use_gpu = true;
    denoise_params.dlss_progressive = true;
    set_denoiser_params(denoise_params);
    if (denoiser_ && denoiser_->get_params().type == DENOISER_DLSS) {
      auto *dlss = static_cast<DLSSDenoiser *>(denoiser_.get());
      render_state_.has_denoised_result = dlss->reconstruct_film(
          full_frame_buffers, output_size, output_tile, reconstructed, progress_);
      /* Isolated final-render benchmark for contribution-pass reconstruction. The generated
       * images are intentionally discarded so this probe cannot alter the render result. */
      const char *pass_benchmark = getenv("CYCLES_DLSS_PASS_BENCH");
      if (render_state_.has_denoised_result && pass_benchmark && strcmp(pass_benchmark, "1") == 0) {
        for (const string_view pass_name : {"Caustics", "__LPE_raw_0", "__LPE_raw_1"}) {
          vector<float4> pass_output;
          const double pass_start = time_dt();
          const bool pass_success = dlss->reconstruct_film(
              full_frame_buffers, output_size, output_tile, pass_output, progress_, pass_name);
          LOG_INFO << "DLSS pass reconstruction probe " << pass_name << " success " << pass_success
                   << " ms " << (time_dt() - pass_start) * 1000 << " output_pixels "
                   << pass_output.size();
          if (!pass_success) {
            LOG_WARNING << "DLSS pass reconstruction probe unavailable for " << pass_name;
          }
        }
      }
    }
#endif
    if (!render_state_.has_denoised_result) {
      if (!progress_->get_cancel()) {
        progress_->set_error("DLSS reconstruction of merged render failed");
      }
      return;
    }
  }
  else if (denoise_params.use && denoiser_ && !progress_->get_cancel()) {
    progress_set_status(layer_view_name, "Denoising");

    /* If GPU should be used is not based on file metadata. */
    denoise_params.use_gpu = render_scheduler_.is_denoiser_gpu_used();

    /* Re-use the denoiser as much as possible, avoiding possible device re-initialization.
     *
     * It will not conflict with the regular rendering as:
     *  - Rendering is supposed to be finished here.
     *  - The next rendering will go via Session's `run_update_for_next_iteration` which will
     *    ensure proper denoiser is used. */
    /* Disk tiles are on the output raster and must not share a temporal history. */
    const bool dlss = denoise_params.type == DENOISER_DLSS;
    if (dlss) {
      denoise_params.upscale_factor = 1.0f;
      denoise_params.dlss_progressive = true;
    }
    set_denoiser_params(denoise_params);
    const int samples = dlss ? max(1, full_frame_buffers.params.samples) : 0;
    render_state_.has_denoised_result = denoiser_->denoise_buffer(
        full_frame_buffers.params, full_frame_buffers.params, &full_frame_buffers, samples, false);
  }

  vector<packed_float3> photon_overlay;
  if (separate_photons) {
    /* A reconstructed camera is stored outside Film. Keep the photon term separate
     * until output, so neither the reconstruction nor its pass weights see it. */
    apply_photon_cache(
        filename, full_frame_buffers, reconstructed.empty() ? nullptr : &photon_overlay);
  }

  /* Full-buffer replay writes the whole loaded physical buffer back to Blender as one tile.
   * Normalize the replay window to the loaded buffer extent so pass accessors do not apply the
   * display-window offset a second time. */
  full_frame_buffers.params.window_x = 0;
  full_frame_buffers.params.window_y = 0;
  full_frame_buffers.params.window_width = full_frame_buffers.params.width;
  full_frame_buffers.params.window_height = full_frame_buffers.params.height;

  full_frame_state_.filtered_photons = separate_photons;
  full_frame_state_.photon_overlay = photon_overlay.empty() ? nullptr : photon_overlay.data();
  full_frame_state_.render_buffers = &full_frame_buffers;
  full_frame_state_.output_size = output_size;
  full_frame_state_.reconstruction = reconstructed.empty() ? nullptr : reconstructed.data();
  full_frame_state_.denoise_passes = denoise_passes && !reconstructed.empty();
  full_frame_state_.joint = joint.pixels.empty() ? nullptr : &joint;

  progress_set_status(layer_view_name, "Finishing");

  /* Write the full result pretending that there is a single tile.
   * Requires some state change, but allows to use same communication API with the software. */
  tile_buffer_write();

  full_frame_state_ = {};
  if (animation_.complete && !joint.pixels.empty()) {
    animation_.joint = std::move(joint);
  }
}

int PathTrace::get_num_render_tile_samples() const
{
  if (full_frame_state_.render_buffers) {
    return full_frame_state_.render_buffers->params.samples;
  }

  return completed_buffer_samples_ * (photon_replicas_ ? int(path_trace_works_.size()) : 1);
}

bool PathTrace::get_render_tile_pixels(const PassAccessor &pass_accessor,
                                       const PassAccessor::Destination &destination,
                                       const bool effective)
{
  const RenderBuffers *full = full_frame_state_.render_buffers;
  const auto &result = render_state_.effective_denoised_big_tile_params;
  const int2 output = full ? full_frame_state_.output_size : make_int2(result.width, result.height);
  if (full && (!output.x || effective)) {
    return pass_accessor.get_render_tile_pixels(full, destination);
  }
  const float4 *reconstruction = full ? full_frame_state_.reconstruction : nullptr;
  const packed_float3 *overlay = full_frame_state_.photon_overlay;
  /* Match the pixel centers used by the unfiltered Film passes below. */
  const auto input_pixel = [&](const int x, const int y) {
    const size_t sy = (2 * size_t(y) + 1) * full->params.height / (2 * output.y);
    const size_t sx = (2 * size_t(x) + 1) * full->params.width / (2 * output.x);
    return sy * full->params.width + sx;
  };
  if (reconstruction &&
      pass_accessor.get_pass_access_info().mode == PassMode::DENOISED &&
      (pass_accessor.get_pass_access_info().type == PASS_COMBINED ||
       pass_accessor.get_pass_access_info().type == PASS_SHADOW_CATCHER_MATTE))
  {
    const int channels = destination.num_components;
    if (!destination.pixels || (channels != 3 && channels != 4)) {
      return false;
    }
    parallel_for(0, output.y, [&](const int y) {
      for (int x = 0; x < output.x; ++x) {
        const size_t i = size_t(y) * output.x + x;
        const float4 v = reconstruction[i];
        float *pixel = destination.pixels + i * channels;
        const float exposure = full ? full->params.exposure : result.exposure;
        pixel[0] = v.x * exposure;
        pixel[1] = v.y * exposure;
        pixel[2] = v.z * exposure;
        if (overlay && pass_accessor.get_pass_access_info().type == PASS_COMBINED) {
          const float3 photon = float3(overlay[input_pixel(x, y)]) * exposure;
          pixel[0] += photon.x;
          pixel[1] += photon.y;
          pixel[2] += photon.z;
        }
        if (channels == 4) {
          pixel[3] = clamp(v.w, 0.0f, 1.0f);
        }
      }
    });
    return true;
  }

  /* A shared linear split of DLSS radiance preserves additive partitions. Filter
   * numerator and material color with identical taps before dividing out color.
   * Raw data, masks, Noisy Image and Deep never enter this path. */
  auto a = pass_accessor.get_pass_access_info();
  /* The public volume guiding outputs use a packed one-float display buffer.
   * Their linear, three-component sources are the ones tracked by the history. */
  if (full && reconstruction && a.type == PASS_SHADOW_CATCHER) {
    if (full->params.get_pass_offset(PASS_SHADOW_CATCHER_MATTE) == PASS_UNUSED) {
      if (!destination.pixels || destination.num_components != 3) {
        return false;
      }
      std::fill_n(destination.pixels, size_t(output.x) * output.y * 3, 1.0f);
      return true;
    }
    if (a.mode == PassMode::NOISY || !full_frame_state_.joint) {
      /* Shadow catchers always render at native resolution. */
      a.mode = PassMode::NOISY;
      a.offset = full->params.get_pass_offset(a.type);
      return PassAccessorCPU(a, full->params.exposure, full->params.samples)
          .get_render_tile_pixels(full, destination);
    }
    a.offset = full->params.get_pass_offset(a.type);
    a.mode = PassMode::NOISY;
  }
  if (full && full_frame_state_.joint && is_volume_guiding_pass(a.type)) {
    a.offset = full->params.get_pass_offset(a.type, PassMode::NOISY);
    a.mode = PassMode::NOISY;
  }
  const bool color = dlss_material_pass(a.type);
  const bool scalar = a.type == PASS_VOLUME_MAJORANT;
  const int channels = destination.num_components;
  if (full && full_frame_state_.denoise_passes && reconstruction && !effective &&
      a.mode == PassMode::NOISY && (channels == 3 || (scalar && channels == 1)) &&
      destination.pixels && a.offset >= 0 && dlss_joint_pass(a.type, a.is_lightgroup) &&
      (!scalar || (full_frame_state_.joint && full_frame_state_.joint->offsets.count(a.offset))))
  {
    const BufferParams &p = full->params;
    const int combined = p.get_pass_offset(PASS_COMBINED);
    const int count = p.get_pass_offset(PASS_SAMPLE_COUNT);
    const auto meta = Pass::get_info(a.type, a.mode, a.include_albedo, a.is_lightgroup);
    const int div = scalar || meta.divide_type == PASS_NONE ? PASS_UNUSED :
                                                              p.get_pass_offset(meta.divide_type);
    if (combined != PASS_UNUSED && meta.num_components == (scalar ? 1 : 3) &&
        a.offset + meta.num_components <= p.pass_stride &&
        (scalar || meta.divide_type == PASS_NONE || div != PASS_UNUSED)) {
      const double start = time_dt();
      /* Independent replay retains [merged, camera, photon] segments. Compute
       * the DLSS partition using only the unmerged camera segment. */
      const int camera_offset = overlay ? p.pass_stride / 3 : 0;
      const float *buffer = full->buffer.data() + camera_offset;
      const auto *joint = full_frame_state_.joint;
      const int slot = joint && joint->offsets.count(a.offset) ? joint->offsets.at(a.offset) : -1;
      const int div_slot = joint && joint->offsets.count(div) ? joint->offsets.at(div) : -1;
      const int stride = joint ? int(joint->offsets.size()) * 3 : 0;
      parallel_for(0, output.y, [&](int y) {
        const float fy = (float(y) + 0.5f) * p.height / output.y - 0.5f;
        const int cy = int(fy + 0.5f);
        for (int x = 0; x < output.x; ++x) {
          const float fx = (float(x) + 0.5f) * p.width / output.x - 0.5f;
          const int cx = int(fx + 0.5f);
          const size_t i = size_t(y) * output.x + x;
          const float4 target = reconstruction[i];
          float sum[3] = {}, total[3] = {}, albedo[3] = {};
          float mass = 0.0f, magnitude[3] = {}, aligned[3] = {};
          for (int yy = max(0, cy - 1); yy <= min(p.height - 1, cy + 1); ++yy) {
            for (int xx = max(0, cx - 1); xx <= min(p.width - 1, cx + 1); ++xx) {
              const float *v = buffer + (size_t(yy) * p.width + xx) * p.pass_stride;
              const int n = count == PASS_UNUSED ? p.samples : int(pass_float_as_uint(v[count]));
              if (n <= 0) {
                continue;
              }
              const float dx = fx - xx, dy = fy - yy;
              /* Smooth the lighting split where RR sees a continuous surface.
               * Every partition uses the same guidance, including albedo. */
              const int u = int((2 * int64_t(xx) + 1) * output.x / (2 * p.width));
              const int vout = int((2 * int64_t(yy) + 1) * output.y / (2 * p.height));
              const float4 guide = reconstruction[size_t(vout) * output.x + u];
              const float edge = sqr(guide.x - target.x) + sqr(guide.y - target.y) +
                                 sqr(guide.z - target.z);
              const float energy = sqr(guide.x) + sqr(guide.y) + sqr(guide.z) +
                                   sqr(target.x) + sqr(target.y) + sqr(target.z);
              const float distance = 1.0f + 0.5f * (dx * dx + dy * dy) +
                                     8.0f * edge / (energy + 1.0e-6f);
              const float w = 1.0f / (distance * distance);
              mass += w;
              const float *history = slot >= 0 ?
                  joint->pixels.data() + (size_t(yy) * p.width + xx) * stride : nullptr;
              for (int c = 0; c < 3; ++c) {
                const float component = history ? history[slot + c] : v[a.offset + c] / n;
                const float beauty = history ? history[c] : v[combined + c] / n;
                sum[c] += component * w;
                total[c] += beauty * w;
                magnitude[c] += fabsf(beauty) * w;
                aligned[c] += component * (beauty < 0.0f ? -w : w);
                if (div != PASS_UNUSED) {
                  albedo[c] += (history && div_slot >= 0 ? history[div_slot + c] :
                                                          v[div + c] / n) * w;
                }
              }
            }
          }
          const float rgb[3] = {target.x, target.y, target.z};
          /* At 1 spp RR can recover light even if every ray in this footprint
           * missed it. Use the nearest supported ring for the signed split.
           * Only the proportions expand, never the image or material filter. */
          if (!color && slot >= 0) {
            const auto missing = [&](int c) {
              return magnitude[c] <= 1.0e-8f * mass && fabsf(rgb[c]) > 1.0e-8f;
            };
            for (int r = 2; r <= 8 && (missing(0) || missing(1) || missing(2)); ++r) {
              const bool fill[3] = {missing(0), missing(1), missing(2)};
              for (int yy = max(0, cy - r); yy <= min(p.height - 1, cy + r); ++yy) {
                for (int xx = max(0, cx - r); xx <= min(p.width - 1, cx + r); ++xx) {
                  if (abs(xx - cx) != r && abs(yy - cy) != r) {
                    continue;
                  }
                  const float *v = joint->pixels.data() + (size_t(yy) * p.width + xx) * stride;
                  for (int c = 0; c < 3; ++c) {
                    if (fill[c]) {
                      magnitude[c] += fabsf(v[c]);
                      aligned[c] += v[c] < 0.0f ? -v[slot + c] : v[slot + c];
                    }
                  }
                }
              }
            }
          }
          for (int c = 0; c < channels; ++c) {
            float value = 0.0f;
            if (mass > 0.0f) {
              /* Spectral RGB can change sign even within one pixel footprint.
               * Distribute the reconstruction residual with a common signed
               * projection. Across a partition, aligned sums to magnitude. */
              value = sum[c] / mass;
              if (!color) {
                if (magnitude[c] > 1e-8f * mass) {
                  value += (rgb[c] - total[c] / mass) * (aligned[c] / magnitude[c]);
                }
                value *= p.exposure;
              }
              if (div != PASS_UNUSED) {
                value = fabsf(albedo[c]) > 1e-8f * mass ? value * mass / albedo[c] : 0.0f;
              }
            }
            if (overlay && !color && div == PASS_UNUSED) {
              /* LPE, light groups and Caustics use the same photon gains as
               * ordinary replay, or the raw contribution when disabled. */
              const float *merged = full->buffer.data() + input_pixel(x, y) * p.pass_stride;
              const int n = count == PASS_UNUSED ? p.samples : int(pass_float_as_uint(merged[count]));
              if (n > 0) {
                value += (merged[a.offset + c] - merged[camera_offset + a.offset + c]) *
                         (p.exposure / float(n));
              }
            }
            destination.pixels[channels * i + c] = value;
          }
        }
      });
      LOG_DEBUG << "DLSS joint pass " << a.offset << " type " << int(a.type)
                << " history " << (slot >= 0) << " ms " << (time_dt() - start) * 1000;
      return true;
    }
  }

  /* Read packed noisy
   * rows at their actual stride, preserving discrete values on expansion. */
  const BufferParams &src = full ? full->params : render_state_.effective_big_tile_params;
  const BufferParams &dst = render_state_.effective_denoised_big_tile_params;
  const int width = full ? output.x : dst.width;
  const int height = full ? output.y : dst.height;
  if (full || (!effective && render_scheduler_.is_background() && denoiser_ &&
               denoiser_->get_params().type == DENOISER_DLSS && destination.pixels &&
               pass_accessor.get_pass_access_info().mode == PassMode::NOISY &&
               (src.width != width || src.height != height)))
  {
    if (!destination.pixels) {
      return false;
    }
    const int channels = destination.num_components;
    vector<float> raw(size_t(src.width) * src.height * channels);
    const PassAccessor::Destination temporary(raw.data(), channels);
    if (!get_render_tile_pixels(pass_accessor, temporary, true)) {
      return false;
    }
    for (int y = 0; y < height; ++y) {
      const size_t sy = (2 * size_t(y) + 1) * src.height / (2 * height);
      for (int x = 0; x < width; ++x) {
        const size_t sx = (2 * size_t(x) + 1) * src.width / (2 * width);
        std::copy_n(raw.data() + (sy * src.width + sx) * channels,
                    channels,
                    destination.pixels + (size_t(y) * width + x) * channels);
      }
    }
    return true;
  }

  if (big_tile_denoise_work_ && render_state_.has_denoised_result) {
    /* Only use the big tile denoised buffer to access the denoised passes.
     * The guiding passes are allowed to be modified in-place for the needs of the denoiser,
     * so copy those from the original devices buffers. */
    if (pass_accessor.get_pass_access_info().mode == PassMode::DENOISED) {
      return big_tile_denoise_work_->get_render_tile_pixels(pass_accessor, destination);
    }
  }

  if (photon_replicas_) {
    return photon_reduce_work_->get_render_tile_pixels(pass_accessor, destination, effective);
  }
  bool success = true;

  parallel_for_each(path_trace_works_, [&](unique_ptr<PathTraceWork> &path_trace_work) {
    if (!success) {
      return;
    }
    if (!path_trace_work->get_render_tile_pixels(pass_accessor, destination, effective)) {
      success = false;
    }
  });

  return success;
}

bool PathTrace::set_render_tile_pixels(PassAccessor &pass_accessor,
                                       const PassAccessor::Source &source)
{
  bool success = true;

  parallel_for_each(path_trace_works_, [&](unique_ptr<PathTraceWork> &path_trace_work) {
    if (!success) {
      return;
    }
    if (!path_trace_work->set_render_tile_pixels(pass_accessor, source)) {
      success = false;
    }
  });

  return success;
}

int2 PathTrace::get_render_tile_size() const
{
  if (full_frame_state_.output_size.x) {
    return full_frame_state_.output_size;
  }
  if (full_frame_state_.render_buffers) {
    return make_int2(full_frame_state_.render_buffers->params.window_width,
                     full_frame_state_.render_buffers->params.window_height);
  }

  if (device_scene_->data.film.photon_compact) {
    return make_int2(big_tile_params_.window_width, big_tile_params_.window_height);
  }
  const Tile &tile = tile_manager_.get_current_tile();
  return make_int2(tile.window_width, tile.window_height);
}

int2 PathTrace::get_display_tile_size() const
{
  return make_int2(render_state_.effective_big_tile_params.window_width,
                   render_state_.effective_big_tile_params.window_height);
}

bool PathTrace::is_full_resolution() const
{
  return render_state_.resolution_divider == 1;
}

void PathTrace::refresh_display()
{
  if (get_num_render_tile_samples() <= 0)
    return;
  RenderWork work;
  work.display.update = true;
  work.tile.lpe_denoise = render_scheduler_.lpe_denoise_ready_for_edit();
  update_display(work);
}

int2 PathTrace::get_render_tile_offset() const
{
  if (full_frame_state_.render_buffers) {
    return make_int2(0, 0);
  }

  const Tile &tile = tile_manager_.get_current_tile();
  return make_int2(tile.x + tile.window_x, tile.y + tile.window_y);
}

int2 PathTrace::get_render_size() const
{
  if (full_frame_state_.output_size.x) {
    return full_frame_state_.output_size;
  }
  return tile_manager_.get_size();
}

const BufferParams &PathTrace::get_render_tile_params() const
{
  if (full_frame_state_.render_buffers) {
    return full_frame_state_.render_buffers->params;
  }

  return big_tile_params_;
}

bool PathTrace::has_denoised_result() const
{
  return render_state_.has_denoised_result || full_frame_state_.reconstruction != nullptr;
}

void PathTrace::destroy_gpu_resources()
{
  /* Destroy any GPU resource which was used for graphics interop.
   * Need to have access to the PathTraceDisplay as it is the only source of drawing context which
   * is used for interop. */
  if (display_) {
    for (auto &&path_trace_work : path_trace_works_) {
      path_trace_work->destroy_gpu_resources(display_.get());
    }

    if (big_tile_denoise_work_) {
      big_tile_denoise_work_->destroy_gpu_resources(display_.get());
    }
    if (photon_reduce_work_) {
      photon_reduce_work_->destroy_gpu_resources(display_.get());
    }
  }
}

/* --------------------------------------------------------------------
 * Report generation.
 */

static const char *device_type_for_description(const DeviceType type)
{
  switch (type) {
    case DEVICE_NONE:
      return "None";

    case DEVICE_CPU:
      return "CPU";
    case DEVICE_CUDA:
      return "CUDA";
    case DEVICE_OPTIX:
      return "OptiX";
    case DEVICE_HIP:
      return "HIP";
    case DEVICE_HIPRT:
      return "HIPRT";
    case DEVICE_ONEAPI:
      return "oneAPI";
    case DEVICE_DUMMY:
      return "Dummy";
    case DEVICE_MULTI:
      return "Multi";
    case DEVICE_METAL:
      return "Metal";
  }

  return "UNKNOWN";
}

/* Construct description of the device which will appear in the full report. */
/* TODO(sergey): Consider making it more reusable utility. */
static string full_device_info_description(const DeviceInfo &device_info)
{
  string full_description = device_info.description;

  full_description += " (" + string(device_type_for_description(device_info.type)) + ")";

  if (device_info.display_device) {
    full_description += " (display)";
  }

  if (device_info.type == DEVICE_CPU) {
    full_description += " (" + to_string(device_info.cpu_threads) + " threads)";
  }

  full_description += " [" + device_info.id + "]";

  return full_description;
}

/* Construct string which will contain information about devices, possibly multiple of the devices.
 *
 * In the simple case the result looks like:
 *
 *   Message: Full Device Description
 *
 * If there are multiple devices then the result looks like:
 *
 *   Message: Full First Device Description
 *            Full Second Device Description
 *
 * Note that the newlines are placed in a way so that the result can be easily concatenated to the
 * full report. */
static string device_info_list_report(const string &message,
                                      const DeviceInfo &device_info,
                                      const bool show_hardware_raytracing)
{
  string result = "\n" + message + ": ";
  const string pad(message.length() + 2, ' ');

  if (device_info.multi_devices.empty()) {
    result += full_device_info_description(device_info) + "\n";
    if (show_hardware_raytracing) {
      result += pad +
                "  Hardware Ray-Tracing: " + (device_info.use_hardware_raytracing ? "On" : "Off") +
                "\n";
    }
    return result;
  }

  bool is_first = true;
  for (const DeviceInfo &sub_device_info : device_info.multi_devices) {
    if (!is_first) {
      result += pad;
    }

    result += full_device_info_description(sub_device_info) + "\n";
    if (show_hardware_raytracing) {
      result += pad + "  Hardware Ray-Tracing: " +
                (sub_device_info.use_hardware_raytracing ? "On" : "Off") + "\n";
    }

    is_first = false;
  }

  return result;
}

static string path_trace_devices_report(const vector<unique_ptr<PathTraceWork>> &path_trace_works)
{
  DeviceInfo device_info;
  device_info.type = DEVICE_MULTI;

  for (auto &&path_trace_work : path_trace_works) {
    device_info.multi_devices.push_back(path_trace_work->get_device()->info);
  }

  return device_info_list_report("Path tracing on", device_info, true);
}

static string denoiser_device_report(const Denoiser *denoiser)
{
  if (!denoiser) {
    return "";
  }

  if (!denoiser->get_params().use) {
    return "";
  }

  const Device *denoiser_device = denoiser->get_denoiser_device();
  if (!denoiser_device) {
    return "";
  }

  return device_info_list_report("Denoising on", denoiser_device->info, false);
}

string PathTrace::full_report() const
{
  string result = "Full path tracing report:\n";

  result += path_trace_devices_report(path_trace_works_);
  result += denoiser_device_report(denoiser_.get());

  /* Report from the render scheduler, which includes:
   * - Render mode (interactive, offline, headless)
   * - Adaptive sampling and denoiser parameters
   * - Breakdown of timing. */
  result += render_scheduler_.full_report();

  return result;
}

void PathTrace::set_guiding_params(const GuidingParams &guiding_params, const bool reset)
{
#if defined(WITH_PATH_GUIDING)
  if (guiding_params_.modified(guiding_params)) {
    guiding_params_ = guiding_params;

#  if !(OPENPGL_VERSION_MAJOR == 0 && OPENPGL_VERSION_MINOR <= 5)
#    define OPENPGL_USE_FIELD_CONFIG
#  endif

    if (guiding_params_.use) {
#  ifdef OPENPGL_USE_FIELD_CONFIG
      openpgl::cpp::FieldConfig field_config;
#  else
      PGLFieldArguments field_args;
#  endif
      switch (guiding_params_.type) {
        default:
        /* Parallax-aware von Mises-Fisher mixture models. */
        case GUIDING_TYPE_PARALLAX_AWARE_VMM: {
#  ifdef OPENPGL_USE_FIELD_CONFIG
          field_config.Init(
              PGL_SPATIAL_STRUCTURE_TYPE::PGL_SPATIAL_STRUCTURE_KDTREE,
              PGL_DIRECTIONAL_DISTRIBUTION_TYPE::PGL_DIRECTIONAL_DISTRIBUTION_PARALLAX_AWARE_VMM,
              guiding_params.deterministic);
#  else
          pglFieldArgumentsSetDefaults(
              field_args,
              PGL_SPATIAL_STRUCTURE_TYPE::PGL_SPATIAL_STRUCTURE_KDTREE,
              PGL_DIRECTIONAL_DISTRIBUTION_TYPE::PGL_DIRECTIONAL_DISTRIBUTION_PARALLAX_AWARE_VMM);
#  endif
          break;
        }
        /* Directional quad-trees. */
        case GUIDING_TYPE_DIRECTIONAL_QUAD_TREE: {
#  ifdef OPENPGL_USE_FIELD_CONFIG
          field_config.Init(
              PGL_SPATIAL_STRUCTURE_TYPE::PGL_SPATIAL_STRUCTURE_KDTREE,
              PGL_DIRECTIONAL_DISTRIBUTION_TYPE::PGL_DIRECTIONAL_DISTRIBUTION_QUADTREE,
              guiding_params.deterministic);
#  else
          pglFieldArgumentsSetDefaults(
              field_args,
              PGL_SPATIAL_STRUCTURE_TYPE::PGL_SPATIAL_STRUCTURE_KDTREE,
              PGL_DIRECTIONAL_DISTRIBUTION_TYPE::PGL_DIRECTIONAL_DISTRIBUTION_QUADTREE);
#  endif
          break;
        }
        /* von Mises-Fisher mixture models. */
        case GUIDING_TYPE_VMM: {
#  ifdef OPENPGL_USE_FIELD_CONFIG
          field_config.Init(PGL_SPATIAL_STRUCTURE_TYPE::PGL_SPATIAL_STRUCTURE_KDTREE,
                            PGL_DIRECTIONAL_DISTRIBUTION_TYPE::PGL_DIRECTIONAL_DISTRIBUTION_VMM,
                            guiding_params.deterministic);
#  else
          pglFieldArgumentsSetDefaults(
              field_args,
              PGL_SPATIAL_STRUCTURE_TYPE::PGL_SPATIAL_STRUCTURE_KDTREE,
              PGL_DIRECTIONAL_DISTRIBUTION_TYPE::PGL_DIRECTIONAL_DISTRIBUTION_VMM);
#  endif
          break;
        }
      }
#  ifdef OPENPGL_USE_FIELD_CONFIG
      field_config.SetSpatialStructureArgMaxDepth(16);
#  else
      field_args.deterministic = guiding_params.deterministic;
      reinterpret_cast<PGLKDTreeArguments *>(field_args.spatialSturctureArguments)->maxDepth = 16;
#  endif
      openpgl::cpp::Device *guiding_device = static_cast<openpgl::cpp::Device *>(
          device_->get_guiding_device());
      if (guiding_device) {
        guiding_sample_data_storage_ = make_unique<openpgl::cpp::SampleStorage>();
#  ifdef OPENPGL_USE_FIELD_CONFIG
        guiding_field_ = make_unique<openpgl::cpp::Field>(guiding_device, field_config);
#  else
        guiding_field_ = make_unique<openpgl::cpp::Field>(guiding_device, field_args);
#  endif
      }
      else {
        guiding_sample_data_storage_ = nullptr;
        guiding_field_ = nullptr;
      }
    }
    else {
      guiding_sample_data_storage_ = nullptr;
      guiding_field_ = nullptr;
    }
  }
  else if (reset) {
    if (guiding_field_) {
      guiding_field_->Reset();
    }
  }
#else
  (void)guiding_params;
  (void)reset;
#endif
}

void PathTrace::guiding_prepare_structures()
{
#if defined(WITH_PATH_GUIDING)
  const bool train = (guiding_params_.training_samples == 0) ||
                     (guiding_field_->GetIteration() < guiding_params_.training_samples);

  for (auto &&path_trace_work : path_trace_works_) {
    path_trace_work->guiding_init_kernel_globals(
        guiding_field_.get(), guiding_sample_data_storage_.get(), train);
  }

  if (train) {
    /* For training the guiding distribution we need to force the number of samples
     * per update to be limited, for reproducible results and reasonable training size.
     *
     * Idea: we could stochastically discard samples with a probability of 1/num_samples_per_update
     * we can then update only after the num_samples_per_update iterations are rendered. */
    render_scheduler_.set_limit_samples_per_update(4);
  }
  else {
    render_scheduler_.set_limit_samples_per_update(0);
  }
#endif
}

void PathTrace::guiding_update_structures()
{
#if defined(WITH_PATH_GUIDING)
  LOG_DEBUG << "Update path guiding structures";

  LOG_TRACE << "Number of surface samples: " << guiding_sample_data_storage_->GetSizeSurface();
  LOG_TRACE << "Number of volume samples: " << guiding_sample_data_storage_->GetSizeVolume();

  const size_t num_valid_samples = guiding_sample_data_storage_->GetSizeSurface() +
                                   guiding_sample_data_storage_->GetSizeVolume();

  /* we wait until we have at least 1024 samples */
  if (num_valid_samples >= 1024) {
    guiding_field_->Update(*guiding_sample_data_storage_);
    guiding_update_count++;

    LOG_TRACE << "Path guiding field valid: " << guiding_field_->Validate();

    guiding_sample_data_storage_->Clear();
  }
#endif
}

CCL_NAMESPACE_END
