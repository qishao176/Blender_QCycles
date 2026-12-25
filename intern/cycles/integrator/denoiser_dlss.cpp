/* SPDX-FileCopyrightText: 2025 NVIDIA Corporation
 * SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#ifdef WITH_DLSS

#  include "integrator/denoiser_dlss.h"
#  include "integrator/pass_accessor_gpu.h"

#  include "device/cuda/device_impl.h"

#  include "session/dlss_tile.h"
#  include "util/path.h"
#  include "util/log.h"
#  include "util/progress.h"
#  include "util/scoped_defer.h"
#  include "util/task.h"
#  include "util/tbb.h"

#  define NVSDK_NGX_HEADER_ONLY
#  include <nvsdk_ngx.h>
#  include <nvsdk_ngx_defs.h>
#  include <nvsdk_ngx_defs_dlssd.h>

CCL_NAMESPACE_BEGIN

/* Application ID for Blender from NVIDIA. */
static const int NGX_APPLICATION_ID = 100334311;

static PassType get_actual_display_pass_type(const BufferParams &buffer_params)
{
  return buffer_params.get_actual_display_pass(PASS_COMBINED, PassMode::DENOISED)->type;
}

void DLSSDenoiser::CUDATexture::init(Device *device, int width, int height, int num_components)
{
  CUDA_ARRAY_DESCRIPTOR desc = {};
  desc.Width = width;
  desc.Height = height;
  desc.Format = CU_AD_FORMAT_FLOAT;
  desc.NumChannels = num_components;

  cuda_device_assert(device, cuArrayCreate((CUarray *)&array, &desc));

  CUDA_TEXTURE_DESC tex_desc = {};
  tex_desc.addressMode[0] = CU_TR_ADDRESS_MODE_CLAMP;
  tex_desc.addressMode[1] = CU_TR_ADDRESS_MODE_CLAMP;
  tex_desc.addressMode[2] = CU_TR_ADDRESS_MODE_CLAMP;
  tex_desc.flags = CU_TRSF_NORMALIZED_COORDINATES;

  CUDA_RESOURCE_DESC res_desc = {};
  res_desc.resType = CU_RESOURCE_TYPE_ARRAY;
  res_desc.res.array.hArray = (CUarray)array;

  cuda_device_assert(
      device, cuTexObjectCreate((CUtexObject *)&texture_handle, &res_desc, &tex_desc, nullptr));
  cuda_device_assert(device, cuSurfObjectCreate((CUsurfObject *)&surface_handle, &res_desc));
}
void DLSSDenoiser::CUDATexture::destroy()
{
  cuSurfObjectDestroy((CUsurfObject)surface_handle);
  surface_handle = 0;
  cuTexObjectDestroy((CUtexObject)texture_handle);
  texture_handle = 0;

  cuArrayDestroy((CUarray)array);
  array = 0;
}

DLSSDenoiser::DLSSDenoiser(Device *denoiser_device, const DenoiseParams &params)
    : DenoiserGPU(denoiser_device, params)
{
  CUDADevice *const cuda_device = static_cast<CUDADevice *>(denoiser_device_);
  const CUDAContextScope scope(cuda_device);

  /* Path to optionally search for features, in addition to the executable directory and driver. */
  const wstring app_path = string_to_wstring(path_get());
  /* Path to write NGX logs to. */
  const wstring app_data_path = string_to_wstring(path_cache_get());

  const wchar_t *const app_paths[] = {app_path.c_str()};

  NVSDK_NGX_FeatureCommonInfo feature_info = {};
  feature_info.PathListInfo.Path = app_paths;
  feature_info.PathListInfo.Length = 1;
  feature_info.LoggingInfo.LoggingCallback =
      [](const char *message, NVSDK_NGX_Logging_Level loggingLevel, NVSDK_NGX_Feature) {
        switch (loggingLevel) {
          case NVSDK_NGX_LOGGING_LEVEL_OFF:
          case NVSDK_NGX_LOGGING_LEVEL_NUM:
            assert(false);
            break;
          case NVSDK_NGX_LOGGING_LEVEL_ON:
            LOG_INFO << message;
            break;
          case NVSDK_NGX_LOGGING_LEVEL_VERBOSE:
            LOG_INFO << message;
            break;
        }
      };
  feature_info.LoggingInfo.MinimumLoggingLevel = NVSDK_NGX_LOGGING_LEVEL_ON;

  /* Create a fixed handle for this particular CUDA context and queue combination, since NGX uses
   * it for lookup internally. */
  ngx_device_ = new NVSDK_NGX_CUDADevice{
      cuda_device->cuContext, static_cast<CUDADeviceQueue *>(denoiser_queue_.get())->stream()};

  const NVSDK_NGX_Result result = NVSDK_NGX_CUDA_Init1(
      NGX_APPLICATION_ID, app_data_path.c_str(), ngx_device_, &feature_info);

  if (result == NVSDK_NGX_Result_FAIL_FeatureNotSupported) {
    delete ngx_device_;
    ngx_device_ = nullptr;
    set_error("Failed to load NGX driver");
  }
  else if (NVSDK_NGX_FAILED(result)) {
    set_error("Failed to initialize NGX driver");
  }
}

DLSSDenoiser::~DLSSDenoiser()
{
  CUDADevice *const cuda_device = static_cast<CUDADevice *>(denoiser_device_);
  const CUDAContextScope scope(cuda_device);

  tex_color_.destroy();
  tex_depth_.destroy();
  tex_diffuse_albedo_.destroy();
  tex_specular_albedo_.destroy();
  tex_normal_roughness_.destroy();
  tex_motion_.destroy();
  tex_specular_motion_.destroy();
  tex_output_.destroy();

  if (ngx_device_ == nullptr) {
    return;
  }

  if (handle_ != nullptr) {
    NVSDK_NGX_CUDA_ReleaseFeature(handle_);
  }

  const NVSDK_NGX_Result result = NVSDK_NGX_CUDA_Shutdown1(ngx_device_);

  if (NVSDK_NGX_FAILED(result)) {
    set_error("Failed to shutdown NGX driver");
  }

  delete ngx_device_;
}

bool DLSSDenoiser::is_device_supported(const DeviceInfo &device)
{
  if (device.type == DEVICE_MULTI) {
    for (const auto &sub : device.multi_devices) {
      if ((sub.denoisers & DENOISER_DLSS) && is_device_supported(sub)) {
        return true;
      }
    }
    return false;
  }
  if (device.type != DEVICE_CUDA && device.type != DEVICE_OPTIX) {
    return false;
  }

  /* 'NVSDK_NGX_CUDA_GetFeatureRequirements' is an expensive call, so cache the result (since
   * 'is_device_supported' is called a lot). */
  static ccl::map<int, NVSDK_NGX_Feature_Support_Result> supported_cache;
  if (const auto it = supported_cache.find(device.num); it != supported_cache.end()) {
    return it->second == NVSDK_NGX_FeatureSupportResult_Supported;
  }

  /* Path to write NGX logs to. */
  const wstring app_data_path = string_to_wstring(path_cache_get());

  CUdevice cuDevice = 0;
  cuDeviceGet(&cuDevice, device.num);

  /* Query driver whether the DLSS-RR feature is supported on this particular device. */
  NVSDK_NGX_FeatureDiscoveryInfo discovery_info = {};
  discovery_info.SDKVersion = NVSDK_NGX_Version_API;
  discovery_info.FeatureID = NVSDK_NGX_Feature_RayReconstruction;
  discovery_info.Identifier.IdentifierType = NVSDK_NGX_Application_Identifier_Type_Application_Id;
  discovery_info.Identifier.v.ApplicationId = NGX_APPLICATION_ID;
  discovery_info.ApplicationDataPath = app_data_path.c_str();

  NVSDK_NGX_FeatureRequirement requirement = {NVSDK_NGX_FeatureSupportResult_Supported};

  const NVSDK_NGX_Result result = NVSDK_NGX_CUDA_GetFeatureRequirements(
      cuDevice, &discovery_info, &requirement);

  if (NVSDK_NGX_SUCCEED(result)) {
    supported_cache.emplace(device.num, requirement.FeatureSupported);
    return requirement.FeatureSupported == NVSDK_NGX_FeatureSupportResult_Supported;
  }
  else {
    return false;
  }
}

void DLSSDenoiser::set_preview_path_settings(const KernelIntegrator &integrator)
{
  /* Disabled footprints share the original history policy. A new photon round, frame or
   * camera transform alone must not flush the realtime motion history. */
  const bool enabled = integrator.use_gaussian_surface_density;
  const float support = enabled ? integrator.gaussian_surface_support : 0.0f;
  const int neighbors = enabled ? integrator.gaussian_surface_neighbors : 0;
  const bool far_origin = integrator.use_far_origin_precision;
  if (support != preview_gaussian_support_ || neighbors != preview_gaussian_neighbors_ ||
      far_origin != preview_far_origin_precision_)
  {
    preview_far_origin_precision_ = far_origin;
    preview_gaussian_support_ = support;
    preview_gaussian_neighbors_ = neighbors;
    preview_path_settings_changed_ = true;
  }
}

bool DLSSDenoiser::reconstruct_preview(const BufferParams &src,
                                       const BufferParams &dst,
                                       RenderBuffers *buffers,
                                       const int samples,
                                       const float2 jitter,
                                       const PassAccessor::PassAccessInfo &edits,
                                       const bool changed)
{
  preview_color_ = &edits;
  edit_changed_ = changed;
  SCOPED_DEFER({
    preview_color_ = nullptr;
    edit_changed_ = false;
  });
  return denoise_buffer(src, dst, buffers, samples, false, jitter);
}

bool DLSSDenoiser::reconstruct_film(RenderBuffers &film,
                                    const int2 size,
                                    const int tile_size,
                                    vector<float4> &rgba,
                                    Progress *progress,
                                    const string_view input_pass)
{
  const BufferParams &src = film.params;
  const BufferPass *input_buffer_pass = input_pass == "Combined" ?
                                            src.get_actual_display_pass(PASS_COMBINED, PassMode::NOISY) :
                                            src.find_pass(input_pass);
  if (input_pass != "Combined" &&
      (!input_buffer_pass || input_buffer_pass->mode != PassMode::NOISY ||
       input_buffer_pass->offset == PASS_UNUSED ||
       input_buffer_pass->get_info().num_components != 3))
  {
    LOG_INFO << "DLSS pass probe input unavailable " << input_pass << " found "
             << (input_buffer_pass != nullptr) << " mode "
             << (input_buffer_pass ? int(input_buffer_pass->mode) : -1) << " offset "
             << (input_buffer_pass ? input_buffer_pass->offset : PASS_UNUSED) << " channels "
             << (input_buffer_pass ? input_buffer_pass->get_info().num_components : 0);
  }
  if (input_pass != "Combined") {
    for (const BufferPass &pass : src.passes) {
      LOG_INFO << "DLSS pass probe available " << pass.name << " mode " << int(pass.mode)
               << " type " << int(pass.type) << " offset " << pass.offset << " channels "
               << pass.get_info().num_components;
    }
  }
  if (src.full_x || src.full_y || src.width < 1 || src.height < 1 ||
      src.width > size.x || src.height > size.y ||
      film.buffer.size() < size_t(src.width) * src.height * src.pass_stride ||
      src.get_pass_offset(PASS_COMBINED, PassMode::DENOISED) == PASS_UNUSED ||
      !input_buffer_pass || input_buffer_pass->mode != PassMode::NOISY ||
      input_buffer_pass->offset == PASS_UNUSED ||
      (input_pass != "Combined" && input_buffer_pass->get_info().num_components != 3))
  {
    return false;
  }
  BufferParams packed;
  vector<int> offsets;
  if (!pack_layout(src, packed, offsets, input_pass)) {
    LOG_INFO << "DLSS pass probe layout unavailable " << input_pass;
    return false;
  }

  const int2 raster = make_int2(src.width, src.height);
  const int2 core = dlss_core(raster, size, tile_size);
  const int margin = dlss_margin(raster, size, core);
  LOG_INFO << "DLSS grid " << divide_up(src.width, core.x) << "x" << divide_up(src.height, core.y)
           << " input core " << core << " margin " << margin;
  RenderBuffers input(denoiser_device_);
  vector<float4> tile;
  rgba.clear();
  for (int y0 = 0; y0 < src.height; y0 += core.y) {
    for (int x0 = 0; x0 < src.width; x0 += core.x) {
      if (progress && progress->get_cancel()) {
        return false;
      }
      const int x1 = min(x0 + core.x, src.width), y1 = min(y0 + core.y, src.height);
      const int sx = max(0, x0 - margin), sy = max(0, y0 - margin);
      const int ex = min(src.width, x1 + margin), ey = min(src.height, y1 + margin);
      const int w = ex - sx, h = ey - sy;
      const int2 extent = make_int2(dlss_boundary(ex, src.width, size.x) -
                                        dlss_boundary(sx, src.width, size.x),
                                    dlss_boundary(ey, src.height, size.y) -
                                        dlss_boundary(sy, src.height, size.y));
      packed.full_width = packed.window_width = packed.width = w;
      packed.full_height = packed.window_height = packed.height = h;
      packed.window_x = packed.window_y = 0;
      packed.update_offset_stride();
      input.reset(packed);
      if (!input.buffer.data()) {
        return false;
      }
      parallel_for(0, h, [&](const int y) {
        const float *p = film.buffer.data() + (size_t(sy + y) * src.width + sx) * src.pass_stride;
        float *q = input.buffer.data() + size_t(y) * w * packed.pass_stride;
        for (int x = 0; x < w; ++x, p += src.pass_stride, q += packed.pass_stride) {
          for (size_t k = 0; k < offsets.size(); ++k) {
            q[k] = offsets[k] == PASS_UNUSED ? 0.0f : p[offsets[k]];
          }
        }
      });
      if (!reconstruct_tile(input, extent, tile)) {
        return false;
      }
      if (core == raster) {
        rgba.swap(tile);
        return true;
      }
      merge_tile(tile, raster, size, make_int2(x0, y0), make_int2(x1, y1), margin, rgba);
    }
  }
  return true;
}

/* Use the same half-open raster for the live and deferred paths. The two
 * ramps at each internal edge sum to one. Never fold external padding back
 * into the image or change the normalization of the raw Film. */
void DLSSDenoiser::merge_tile(const vector<float4> &tile,
                               const int2 input,
                               const int2 output,
                               const int2 origin,
                               const int2 end,
                               const int margin,
                               vector<float4> &rgba)
{
  if (rgba.empty()) {
    rgba.assign(size_t(output.x) * output.y, zero_float4());
  }
  const auto project = [&](int2 p) {
    return make_int2(dlss_boundary(clamp(p.x, 0, input.x), input.x, output.x),
                     dlss_boundary(clamp(p.y, 0, input.y), input.y, output.y));
  };
  const int2 d = make_int2(margin, margin);
  const int2 start = project(origin - d), stop = project(end + d);
  const int2 a = project(origin), b = project(end);
  const int feather = min(12, min(int(int64_t(margin) * output.x / input.x),
                                  int(int64_t(margin) * output.y / input.y)) / 2);
  const auto ramp = [&](int x, int low, int high, int total) {
    if (!feather) {
      return 1.0f;
    }
    const int edge = min(low ? x - low : feather, high < total ? high - 1 - x : feather);
    return min(1.0f, (float(edge + feather) + 0.5f) / (2 * feather));
  };
  LOG_DEBUG << "DLSS region " << a << " to " << b << " context " << start << " to " << stop
            << " feather " << feather;
  assert(tile.size() == size_t(stop.x - start.x) * (stop.y - start.y));
  parallel_for(max(0, a.y - feather), min(output.y, b.y + feather), [&](int y) {
    const float wy = ramp(y, a.y, b.y, output.y);
    for (int x = max(0, a.x - feather); x < min(output.x, b.x + feather); ++x) {
      const float weight = wy * ramp(x, a.x, b.x, output.x);
      rgba[size_t(y) * output.x + x] +=
          tile[size_t(y - start.y) * (stop.x - start.x) + x - start.x] * weight;
    }
  });
}

/* Copy only Combined and its camera features, never raw estimator segments or AOVs. */
bool DLSSDenoiser::pack_layout(const BufferParams &src,
                               BufferParams &packed,
                               vector<int> &offsets,
                               const string_view input_pass)
{
  const BufferPass *output = src.find_pass(PASS_COMBINED, PassMode::DENOISED);
  const BufferPass *input_buffer_pass = input_pass == "Combined" ?
                                            src.get_actual_display_pass(PASS_COMBINED, PassMode::NOISY) :
                                            src.find_pass(input_pass);
  if (!output || output->offset == PASS_UNUSED || !input_buffer_pass ||
      input_buffer_pass->offset == PASS_UNUSED || input_buffer_pass->mode != PassMode::NOISY ||
      (input_pass != "Combined" && input_buffer_pass->get_info().num_components != 3))
  {
    return false;
  }
  packed = src;
  packed.passes.clear();
  offsets.clear();
  for (const PassType type : {PASS_COMBINED, PASS_DENOISING_ALBEDO,
                              PASS_DENOISING_SPECULAR_ALBEDO, PASS_DENOISING_NORMAL,
                              PASS_DENOISING_ROUGHNESS, PASS_DENOISING_DEPTH,
                              PASS_DENOISING_BACKWARD_MOTION, PASS_DENOISING_SPECULAR_MOTION,
                              PASS_SAMPLE_COUNT})
  {
    const BufferPass *pass = type == PASS_COMBINED ? input_buffer_pass :
                                                     src.find_pass(type, PassMode::NOISY);
    if (!pass || pass->offset == PASS_UNUSED) {
      if (type == PASS_SAMPLE_COUNT) {
        continue;
      }
      return false;
    }
    packed.passes.push_back(*pass);
    if (type == PASS_COMBINED) {
      /* Pack the requested contribution as the color signal while preserving camera guides.
       * NGX still sees its expected Combined input slot. */
      packed.passes.back().type = PASS_COMBINED;
      packed.passes.back().name = ustring("Combined");
      packed.passes.back().lightgroup = ustring();
    }
    packed.passes.back().offset = int(offsets.size());
    for (int c = 0; c < pass->get_info().num_components; ++c) {
      offsets.push_back(pass->offset + c);
    }
    if (type == PASS_COMBINED && pass->get_info().num_components == 3) {
      /* Contribution passes are RGB. Supply opaque alpha in DLSS's RGBA Combined slot. */
      offsets.push_back(PASS_UNUSED);
    }
  }
  packed.passes.push_back(*output);
  packed.passes.back().offset = int(offsets.size());
  packed.update_passes();
  if (packed.pass_stride != int(offsets.size()) + 4) {
    LOG_INFO << "DLSS pass probe stride mismatch " << input_pass << " packed "
             << packed.pass_stride << " expected " << offsets.size() + 4;
    return false;
  }
  return true;
}

bool DLSSDenoiser::reconstruct_tile(RenderBuffers &input,
                                   const int2 size,
                                   vector<float4> &rgba,
                                   const History history,
                                   const bool readback,
                                   const int resident_samples,
                                   const float2 jitter)
{
  /* A single local GPU already owns the camera Film. Use its denoised scratch slot
   * directly, including for overscan, without a host round trip through all AOVs. */
  BufferParams src = input.params;
  DenoisePass pass(PASS_COMBINED, src);
  if (resident_samples != 0) {
    if (resident_samples < 1 || src.stride != src.width || pass.denoised_offset < 0 ||
        pass.noisy_offset < 0 || pass.noisy_offset > src.pass_stride - 4)
    {
      return false;
    }
    src.samples = resident_samples;
    src.full_x = src.full_y = src.window_x = src.window_y = 0;
    src.full_width = src.window_width = src.width;
    src.full_height = src.window_height = src.height;
    src.update_offset_stride();
  }
  BufferParams dst = src;
  dst.full_width = dst.window_width = dst.width = size.x;
  dst.full_height = dst.window_height = dst.height = size.y;
  dst.update_offset_stride();

  if (resident_samples == 0) {
    denoiser_queue_->copy_to_device(input.buffer);
  }
  /* The scheduler uses scale 1 for an already reduced Film. Select SR just as
   * at deferred replay, without changing the PT resolution divider. */
  DenoiseParams settings = params_;
  if (settings.upscale_factor == 1.0f && (size.x > src.width || size.y > src.height)) {
    settings.upscale_factor = max(float(size.x) / src.width, float(size.y) / src.height);
  }
  DenoiseContext context(denoiser_device_, settings, src, dst, &input,
                         max(1, src.samples), false, make_float2(0.0f));
  if (!denoise_ensure(context) || !preprocess_guides(context, history != History::SAME_FRAME)) {
    return false;
  }
  denoise_color_read(context, pass);
  if (!denoise_filter_color_preprocess(context, pass) ||
      !evaluate(context, pass, history == History::RESET, jitter) ||
      !denoiser_queue_->synchronize())
  {
    return false;
  }
  if (!readback) {
    return true;
  }
  /* NGX returns normalized RGBA. Do not multiply it by a sample count from another
   * pixel or allocate a second, output-sized copy of every raw pass. */
  CUDADevice *cuda = static_cast<CUDADevice *>(denoiser_device_);
  const CUDAContextScope scope(cuda);
  rgba.resize(size_t(size.x) * size.y);
  CUDA_MEMCPY2D copy = {};
  copy.srcMemoryType = CU_MEMORYTYPE_ARRAY;
  copy.srcArray = static_cast<CUarray>(tex_output_.array);
  copy.dstMemoryType = CU_MEMORYTYPE_HOST;
  copy.dstHost = rgba.data();
  copy.dstPitch = copy.WidthInBytes = size_t(size.x) * sizeof(float4);
  copy.Height = size.y;
  cuda_device_assert(cuda, cuMemcpy2D(&copy));
  return !cuda->have_error();
}

bool DLSSDenoiser::denoise_create_if_needed(DenoiseContext &context)
{
  const bool recreate_denoiser = last_width_ != context.denoised_buffer_params.width ||
                                 last_height_ != context.denoised_buffer_params.height ||
                                 last_input_width_ != context.buffer_params.width ||
                                 last_input_height_ != context.buffer_params.height ||
                                 last_upscale_factor_ != context.denoise_params.upscale_factor;
  if (handle_ != nullptr && !recreate_denoiser) {
    return true;
  }

  CUDADevice *const cuda_device = static_cast<CUDADevice *>(denoiser_device_);
  const CUDAContextScope scope(cuda_device);

  if (handle_ != nullptr) {
    denoiser_queue_->synchronize();

    NVSDK_NGX_CUDA_ReleaseFeature(handle_);
    handle_ = nullptr;
  }

  tex_color_.destroy();
  tex_depth_.destroy();
  tex_diffuse_albedo_.destroy();
  tex_specular_albedo_.destroy();
  tex_normal_roughness_.destroy();
  tex_motion_.destroy();
  tex_specular_motion_.destroy();
  tex_output_.destroy();

  /* Feature creation fails below these dimensions.
   * Avoid hard error that stops rendering and only disable denoising for very small viewports. */
  if (context.denoised_buffer_params.width < 32 || context.denoised_buffer_params.height < 32) {
    last_width_ = 0;
    last_height_ = 0;
    return false;
  }

  NVSDK_NGX_Parameter *params = nullptr;
  if (NVSDK_NGX_FAILED(NVSDK_NGX_CUDA_AllocateParameters(&params))) {
    return false;
  }

  /* Input params (with resolution divider applied). */
  params->Set(NVSDK_NGX_Parameter_Width, context.buffer_params.width);
  params->Set(NVSDK_NGX_Parameter_Height, context.buffer_params.height);
  /* Output params. */
  params->Set(NVSDK_NGX_Parameter_OutWidth, context.denoised_buffer_params.width);
  params->Set(NVSDK_NGX_Parameter_OutHeight, context.denoised_buffer_params.height);

  /* Usually the DLSS quality mode is set first and then DLSS should be queried for the optimal
   * upscale factor to go along with it. In Cycles the upscale factor is already determined before
   * the denoiser is initialized though, so we do it backwards and instead try to find a
   * reasonable quality mode to match the denoiser settings here. */
  NVSDK_NGX_PerfQuality_Value perf_quality_value = NVSDK_NGX_PerfQuality_Value_DLAA;
  if (context.denoise_params.upscale_factor > 1) {
    switch (context.denoise_params.quality) {
      default:
      case DENOISER_QUALITY_HIGH:
        perf_quality_value = NVSDK_NGX_PerfQuality_Value_MaxQuality;
        break;
      case DENOISER_QUALITY_BALANCED:
        perf_quality_value = NVSDK_NGX_PerfQuality_Value_Balanced;
        break;
      case DENOISER_QUALITY_FAST:
        perf_quality_value = NVSDK_NGX_PerfQuality_Value_MaxPerf;
        if (context.denoise_params.upscale_factor >= 3) {
          perf_quality_value = NVSDK_NGX_PerfQuality_Value_UltraPerformance;
        }
        break;
    }
  }
  params->Set(NVSDK_NGX_Parameter_PerfQualityValue, perf_quality_value);

  params->Set(NVSDK_NGX_Parameter_DLSS_Denoise_Mode, NVSDK_NGX_DLSS_Denoise_Mode_DLUnified);
  params->Set(NVSDK_NGX_Parameter_DLSS_Feature_Create_Flags,
              NVSDK_NGX_DLSS_Feature_Flags_IsHDR | NVSDK_NGX_DLSS_Feature_Flags_MVLowRes |
                  NVSDK_NGX_DLSS_Feature_Flags_AlphaUpscaling);
  params->Set(NVSDK_NGX_Parameter_DLSS_Enable_Output_Subrects, 0);
  params->Set(NVSDK_NGX_Parameter_Use_HW_Depth, NVSDK_NGX_DLSS_Depth_Type_Linear);
  /* Normals and roughness are packed into one texture in 'denoise_filter_guiding_preprocess'. */
  params->Set(NVSDK_NGX_Parameter_DLSS_Roughness_Mode, NVSDK_NGX_DLSS_Roughness_Mode_Packed);

  /* Free internal resources immediately on release instead of doing delayed destruction. This is
   * safe to do since the denoiser queue is synchronized before release above. */
  params->Set(NVSDK_NGX_Parameter_FreeMemOnReleaseFeature, 1);

  const NVSDK_NGX_Result result = NVSDK_NGX_CUDA_CreateFeature1(
      ngx_device_, NVSDK_NGX_Feature_RayReconstruction, params, &handle_);

  NVSDK_NGX_CUDA_DestroyParameters(params);

  if (NVSDK_NGX_FAILED(result)) {
    set_error("Failed to create DLSS instance");
    return false;
  }

  /* DLSS requires inputs and outputs in separate CUDA textures/surfaces, while Cycles stores them
   * in an interleaved buffer, so need to create these temporary textures and convert between the
   * two storage variants (in 'denoise_filter_color_preprocess',
   * 'denoise_filter_guiding_preprocess' and 'denoise_filter_color_postprocess'). */
  tex_color_.init(cuda_device, context.buffer_params.width, context.buffer_params.height, 4);
  tex_depth_.init(cuda_device, context.buffer_params.width, context.buffer_params.height, 1);
  tex_diffuse_albedo_.init(
      cuda_device, context.buffer_params.width, context.buffer_params.height, 4);
  tex_specular_albedo_.init(
      cuda_device, context.buffer_params.width, context.buffer_params.height, 4);
  tex_normal_roughness_.init(
      cuda_device, context.buffer_params.width, context.buffer_params.height, 4);
  tex_motion_.init(cuda_device, context.buffer_params.width, context.buffer_params.height, 2);
  tex_specular_motion_.init(
      cuda_device, context.buffer_params.width, context.buffer_params.height, 2);

  tex_output_.init(
      cuda_device, context.denoised_buffer_params.width, context.denoised_buffer_params.height, 4);

  last_width_ = context.denoised_buffer_params.width;
  last_height_ = context.denoised_buffer_params.height;
  last_input_width_ = context.buffer_params.width;
  last_input_height_ = context.buffer_params.height;
  last_upscale_factor_ = context.denoise_params.upscale_factor;

  return !cuda_device->have_error();
}

bool DLSSDenoiser::denoise_configure_if_needed(DenoiseContext & /*context*/)
{
  return true;
}

bool DLSSDenoiser::denoise_filter_color_preprocess(const DenoiseContext &context,
                                                   const DenoisePass &pass)
{
  if (pass.type != get_actual_display_pass_type(context.buffer_params)) {
    return DenoiserGPU::denoise_filter_color_preprocess(context, pass);
  }

  /* Input params (with resolution divider applied). */
  const BufferParams &buffer_params = context.buffer_params;

  const int work_size = buffer_params.width * buffer_params.height;

  const DeviceKernelArguments args(&tex_color_.surface_handle,
                                   &context.render_buffers->buffer.device_pointer,
                                   &buffer_params.full_x,
                                   &buffer_params.full_y,
                                   &buffer_params.width,
                                   &buffer_params.height,
                                   &buffer_params.offset,
                                   &buffer_params.stride,
                                   &buffer_params.pass_stride,
                                   &pass.denoised_offset,
                                   &pass.num_components);

  return denoiser_queue_->enqueue(
      DEVICE_KERNEL_FILTER_COLOR_PREPROCESS_TO_SURFACE, work_size, args);
}
bool DLSSDenoiser::denoise_filter_color_postprocess(const DenoiseContext &context,
                                                    const DenoisePass &pass)
{
  if (pass.type != get_actual_display_pass_type(context.buffer_params)) {
    return DenoiserGPU::denoise_filter_color_postprocess(context, pass);
  }

  /* Output params. */
  const BufferParams &buffer_params = context.denoised_buffer_params;

  /* Test-only readback before the display transform. This path is used by
   * progressive viewport rendering, not the deferred F12 reconstruction. */
  if (const char *capture = getenv("CYCLES_DLSS_TEST_VIEWPORT_RGBA")) {
    const char *sample = getenv("CYCLES_DLSS_TEST_VIEWPORT_SAMPLE");
    if (sample && atoi(sample) == context.num_samples && params_.dlss_progressive &&
        pass.type == PASS_COMBINED && denoiser_queue_->synchronize())
    {
      CUDADevice *cuda = static_cast<CUDADevice *>(denoiser_device_);
      const CUDAContextScope scope(cuda);
      vector<float4> pixels(size_t(buffer_params.width) * buffer_params.height);
      CUDA_MEMCPY2D copy = {};
      copy.srcMemoryType = CU_MEMORYTYPE_ARRAY;
      copy.srcArray = static_cast<CUarray>(tex_output_.array);
      copy.dstMemoryType = CU_MEMORYTYPE_HOST;
      copy.dstHost = pixels.data();
      copy.dstPitch = copy.WidthInBytes = size_t(buffer_params.width) * sizeof(float4);
      copy.Height = buffer_params.height;
      if (cuMemcpy2D(&copy) == CUDA_SUCCESS) {
        if (FILE *f = path_fopen(capture, "wb")) {
          const size_t written = fwrite(pixels.data(), sizeof(float4), pixels.size(), f);
          fclose(f);
          LOG_INFO << "DLSS viewport test pixels " << written << " exposure "
                   << buffer_params.exposure;
        }
      }
    }
  }

  const int work_size = buffer_params.width * buffer_params.height;

  const DeviceKernelArguments args(&tex_output_.surface_handle,
                                   &context.render_buffers->buffer.device_pointer,
                                   &buffer_params.full_x,
                                   &buffer_params.full_y,
                                   &buffer_params.width,
                                   &buffer_params.height,
                                   &buffer_params.offset,
                                   &buffer_params.stride,
                                   &buffer_params.pass_stride,
                                   &context.num_samples,
                                   &pass.noisy_offset,
                                   &pass.denoised_offset,
                                   &context.pass_sample_count,
                                   &pass.num_components,
                                   &params_.upscale_factor);

  return denoiser_queue_->enqueue(
      DEVICE_KERNEL_FILTER_COLOR_POSTPROCESS_FROM_SURFACE, work_size, args);
}

bool DLSSDenoiser::denoise_filter_guiding_preprocess(DenoiseContext &context)
{
  return preprocess_guides(context, true);
}

bool DLSSDenoiser::preprocess_guides(DenoiseContext &context, const bool use_motion)
{
  const BufferParams &buffer_params = context.buffer_params;

  const int work_size = buffer_params.width * buffer_params.height;

  const int pass_depth = context.buffer_params.get_pass_offset(PASS_DENOISING_DEPTH);
  const int pass_specular_albedo = context.buffer_params.get_pass_offset(
      PASS_DENOISING_SPECULAR_ALBEDO);
  const int pass_roughness = context.buffer_params.get_pass_offset(PASS_DENOISING_ROUGHNESS);
  const int pass_backward_motion = use_motion ?
                                       buffer_params.get_pass_offset(PASS_DENOISING_BACKWARD_MOTION) :
                                       PASS_UNUSED;
  const int pass_specular_motion = use_motion ?
                                       buffer_params.get_pass_offset(PASS_DENOISING_SPECULAR_MOTION) :
                                       PASS_UNUSED;

  const DeviceKernelArguments args(&tex_depth_.surface_handle,
                                   &tex_diffuse_albedo_.surface_handle,
                                   &tex_specular_albedo_.surface_handle,
                                   &tex_normal_roughness_.surface_handle,
                                   &tex_motion_.surface_handle,
                                   &tex_specular_motion_.surface_handle,
                                   &context.render_buffers->buffer.device_pointer,
                                   &buffer_params.offset,
                                   &buffer_params.stride,
                                   &buffer_params.pass_stride,
                                   &context.pass_sample_count,
                                   &pass_depth,
                                   &context.pass_denoising_albedo,
                                   &pass_specular_albedo,
                                   &context.pass_denoising_normal,
                                   &pass_roughness,
                                   &pass_backward_motion,
                                   &pass_specular_motion,
                                   &buffer_params.full_x,
                                   &buffer_params.full_y,
                                   &buffer_params.width,
                                   &buffer_params.height,
                                   &context.num_samples);

  return denoiser_queue_->enqueue(
      DEVICE_KERNEL_FILTER_GUIDING_PREPROCESS_TO_SURFACE, work_size, args);
}

bool DLSSDenoiser::denoise_run(const DenoiseContext &context, const DenoisePass &pass)
{
  /* Progressive viewport input is a centered accumulation. */
  return evaluate(context, pass, params_.dlss_progressive,
                  params_.dlss_progressive ? make_float2(0.0f) : context.pixel_jitter);
}

bool DLSSDenoiser::evaluate(const DenoiseContext &context,
                           const DenoisePass &pass,
                           const bool reset_history,
                           const float2 jitter)
{
  if (pass.type != get_actual_display_pass_type(context.buffer_params)) {
    return true;
  }

  NVSDK_NGX_Parameter *params = nullptr;
  if (NVSDK_NGX_FAILED(NVSDK_NGX_CUDA_AllocateParameters(&params))) {
    return false;
  }

  CUDADevice *const cuda_device = static_cast<CUDADevice *>(denoiser_device_);
  const CUDAContextScope scope(cuda_device);

  const bool progressive = params_.dlss_progressive;
  const bool edited = preview_color_ != nullptr;
  const bool reset = reset_history || edit_changed_ || previous_edited_ != edited ||
                     preview_path_settings_changed_;
  params->Set(NVSDK_NGX_Parameter_Reset, reset ? 1 : 0);
  params->Set(NVSDK_NGX_Parameter_Jitter_Offset_X, jitter.x);
  params->Set(NVSDK_NGX_Parameter_Jitter_Offset_Y, jitter.y);

  params->Set(NVSDK_NGX_Parameter_Color, &tex_color_.texture_handle);
  params->Set(NVSDK_NGX_Parameter_Depth, &tex_depth_.texture_handle);
  params->Set(NVSDK_NGX_Parameter_DiffuseAlbedo, &tex_diffuse_albedo_.texture_handle);
  params->Set(NVSDK_NGX_Parameter_SpecularAlbedo, &tex_specular_albedo_.texture_handle);
  params->Set(NVSDK_NGX_Parameter_GBuffer_Normals, &tex_normal_roughness_.texture_handle);
  params->Set(NVSDK_NGX_Parameter_GBuffer_Roughness, &tex_normal_roughness_.texture_handle);
  params->Set(NVSDK_NGX_Parameter_MotionVectors, &tex_motion_.texture_handle);
  params->Set(NVSDK_NGX_Parameter_GBuffer_SpecularMvec, &tex_specular_motion_.texture_handle);
  params->Set(NVSDK_NGX_Parameter_Output, &tex_output_.surface_handle);

  params->Set(NVSDK_NGX_Parameter_DLSS_Render_Subrect_Dimensions_Width,
              context.buffer_params.width);
  params->Set(NVSDK_NGX_Parameter_DLSS_Render_Subrect_Dimensions_Height,
              context.buffer_params.height);

  params->Set(NVSDK_NGX_Parameter_DLSS_Indicator_Invert_Y_Axis, 1);

  const NVSDK_NGX_Result result = NVSDK_NGX_CUDA_EvaluateFeature(handle_, params, nullptr);
  previous_edited_ = edited;

  NVSDK_NGX_CUDA_DestroyParameters(params);

  LOG_DEBUG << "DLSS RR " << (progressive ? "progressive" : "realtime") << " "
            << context.num_samples << " spp " << context.buffer_params.width << "x"
            << context.buffer_params.height << " -> " << context.denoised_buffer_params.width
            << "x" << context.denoised_buffer_params.height << " result " << int(result)
            << " reset " << reset << " scale " << context.denoise_params.upscale_factor;
  if (NVSDK_NGX_FAILED(result)) {
    set_error("DLSS Ray Reconstruction failed. Try increasing sampling density.");
    return false;
  }
  preview_path_settings_changed_ = false;
  return true;
}

CCL_NAMESPACE_END

#endif
