/* SPDX-FileCopyrightText: 2025 NVIDIA Corporation
 * SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#ifdef WITH_DLSS

#  include "integrator/denoiser_gpu.h"

struct NVSDK_NGX_Handle;
struct NVSDK_NGX_CUDADevice;

CCL_NAMESPACE_BEGIN

class Progress;

/* Implementation of denoising API which uses DLSS. */
class DLSSDenoiser : public DenoiserGPU {
 public:
  DLSSDenoiser(Device *denoiser_device, const DenoiseParams &params);
  ~DLSSDenoiser();

  static bool is_device_supported(const DeviceInfo &device);
  static bool pack_layout(const BufferParams &src,
                          BufferParams &packed,
                          vector<int> &offsets,
                          string_view input_pass = "Combined");
  /* Only a transition between animation frames has scene motion. */
  enum class History { RESET, SAME_FRAME, PREVIOUS_FRAME };
  bool reconstruct_tile(RenderBuffers &input,
                        int2 size,
                        vector<float4> &rgba,
                        History history = History::RESET,
                        bool readback = true,
                        int resident_samples = 0,
                        float2 jitter = make_float2(0.0f));

  static void merge_tile(const vector<float4> &tile,
                         int2 input,
                         int2 output,
                         int2 origin,
                         int2 end,
                         int margin,
                         vector<float4> &rgba);

  /* The merged input stays on its original raster, including its count and LPE passes. */
  bool reconstruct_film(RenderBuffers &film,
                        int2 size,
                        int tile_size,
                        vector<float4> &rgba,
                        Progress *progress,
                        string_view input_pass = "Combined");
  /* Keep motion history until the surface estimator or the ray precision policy changes. */
  void set_preview_path_settings(const KernelIntegrator &integrator);
  bool reconstruct_preview(const BufferParams &src,
                           const BufferParams &dst,
                           RenderBuffers *buffers,
                           int samples,
                           float2 jitter,
                           const PassAccessor::PassAccessInfo &edits,
                           bool changed);

 private:
  bool evaluate(const DenoiseContext &context,
                const DenoisePass &pass,
                bool reset_history,
                float2 jitter);
  bool denoise_create_if_needed(DenoiseContext &context) override;

  bool denoise_configure_if_needed(DenoiseContext &context) override;

  bool denoise_filter_color_preprocess(const DenoiseContext &context,
                                       const DenoisePass &pass) override;
  bool denoise_filter_color_postprocess(const DenoiseContext &context,
                                        const DenoisePass &pass) override;

  bool denoise_filter_guiding_preprocess(DenoiseContext &context) override;
  bool preprocess_guides(DenoiseContext &context, bool use_motion);

  bool denoise_run(const DenoiseContext &context, const DenoisePass &pass) override;

  NVSDK_NGX_Handle *handle_ = nullptr;
  NVSDK_NGX_CUDADevice *ngx_device_ = nullptr;

  struct CUDATexture {
    void init(Device *device, int width, int height, int num_components);
    void destroy();

    void *array = nullptr;
    uint64_t texture_handle = 0;
    uint64_t surface_handle = 0;
  };
  CUDATexture tex_color_;
  CUDATexture tex_depth_;
  CUDATexture tex_diffuse_albedo_;
  CUDATexture tex_specular_albedo_;
  CUDATexture tex_normal_roughness_;
  CUDATexture tex_motion_;
  CUDATexture tex_specular_motion_;
  CUDATexture tex_output_;

  int last_width_ = 0;
  int last_height_ = 0;
  int last_input_width_ = 0;
  int last_input_height_ = 0;
  bool previous_edited_ = false;
  bool edit_changed_ = false;
  float preview_gaussian_support_ = 0.0f;
  int preview_gaussian_neighbors_ = 0;
  bool preview_far_origin_precision_ = false;
  bool preview_path_settings_changed_ = false;
  float last_upscale_factor_ = 0.0f;
};

CCL_NAMESPACE_END

#endif
