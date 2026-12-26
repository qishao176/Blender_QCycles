# 06 DLSS for viewport and final renders

[User Manual](README.md) / DLSS for viewport and final renders | **English** · [简体中文](../dlss.md)

**Viewport** · Render Properties → Sampling → Viewport → Denoise

**Final render** · Render Properties → Sampling → Render → Denoise

QCycles uses NVIDIA DLSS Ray Reconstruction for interactive previews and final renders. Each panel has its own denoiser. You can use DLSS for framing in the viewport and another denoiser for delivery, or enable DLSS only for final renders.

## Before you start

**Example** · [06-dlss.blend](../examples/06-dlss.blend) has progressive preview and final DLSS enabled. Select a compatible GPU, compare the moving and stationary views, then press `F12` to inspect `Noisy Image` and `Combined`. The three-frame exercise uses `8 → 4 → 4` samples when history is valid. `Ctrl F12` writes to the `renders` folder beside the file.

![The upper density is 33.64% for a still viewport. Change only the lower render density from 65% to 100%, then press F12 to compare the reflection.](../figures/lesson-06-en.png)

*06 · The upper `33.64%` applies when the viewport is still. The left image is a final render at the lower setting of `65%`. Change only that field to `100%`, press `F12` and inspect the edge of the white reflection at arrow 3.*

1. Use a QCycles build that includes DLSS. In **Preferences → System → Cycles Render Devices**, choose OptiX or CUDA and enable a compatible NVIDIA GPU. In Render Properties, choose **Cycles → GPU Compute** and use Path Tracing.
2. Expand the desired **Denoise** panel and enable the header switch. Explicitly set **Denoiser** to **DLSS**. Automatic selection does not specify DLSS.
3. If a device is unavailable, check the GPU, driver and build. The viewport message in this version lists compute capability 7.5 and driver version 620 or later. The driver must also pass the Ray Reconstruction support check. VCM does not offer this mode.

## Viewport preview

Switch the 3D Viewport to **Rendered**. Viewport denoising defaults to off in a new scene. With DLSS selected, **Progressive Accumulation** (off by default) determines how the preview behaves.

| Mode | Controls | When to use it |
| --- | --- | --- |
| Real-time · Progressive Accumulation off | Choose an **Upscale Mode**, initially **Balanced**. | Fast orbiting, panning and lighting setup. Light Edit changes restart viewport sampling. |
| Progressive · Progressive Accumulation on | Set a sampling density and optionally a lower density while navigating. | Reconstruct during navigation and accumulate when the view stops. Inspect fine lines, reflections and [real-time LPE light edits](lpe.md#real-time-light-editing). |

### Real-time upscale modes

The first percentage applies to each image dimension. The second gives the approximate fraction of input pixels relative to the output.

| Mode | Width and height | Input pixels |
| --- | ---: | ---: |
| None | 100% | 100% |
| Quality | 66.7% | 44.44% |
| Balanced | 58% | 33.64% |
| Performance | 50% | 25% |
| Ultra Performance | 33.3% | 11.11% |

### Progressive preview settings

- **Sampling Density** (`1–100%`) controls the fraction of pixels traced per sample. Until you set it manually, the value comes from the upscale preset. Balanced gives `33.64%`.
- **Reduce Density During Navigation** defaults to off. Enable it to show **Navigation Density** (default `15%`). A lower value than stationary density reduces work while moving the view.
- Active viewport DLSS restricts noise threshold and preview scrambling distance controls. Stop navigating and allow stationary accumulation to judge detail.

**Try it.** Start at `33.64%` while still and `15%` during navigation. If glass edges or lettering remain soft after you stop, raise the stationary density first. If the image is soft only while orbiting, increase navigation density or disable the reduction.

## Final renders

1. Enable **Sampling → Render → Denoise**, select **DLSS** and check **View Layer Properties → Filter → Denoising**. Test a single view layer and a full frame with Deep outputs disabled.
2. Leave **Sampling Density** at `100%`. In the parent **Sampling → Render** panel, set **First Frame Samples** and **Subsequent Frame Samples**. These replace the usual maximum samples and noise threshold. Check whether a time limit ends the render early.
3. Press `F12` for a reference frame, then lower the input density. Compare fine railings, glass edges, bright lettering and caustics. Final rendering always uses progressive reconstruction, independent of the viewport switch.

| Setting | Default | Meaning |
| --- | --- | --- |
| Sampling Density | 100% | Range `1–100%`. At 100%, DLSS uses native input dimensions and still performs temporal reconstruction across samples within the frame. |
| First Frame Samples | 64 | Camera budget for stills, the first animation frame, camera cuts and frames without reusable history. |
| Subsequent Frame Samples | 8 | Used only for consecutive frames with valid history. Raise it for fast motion, newly revealed backgrounds or unstable glass reflections. |
| DLSS Denoise Passes | Off | Reconstruct supported lighting components, light groups and LPE contributions together with Combined. |

**Input dimensions.** Multiply each output dimension by approximately `√(density ÷ 100)`, entering density as a percentage. A `1920 × 1080` delivery at `25%` traces about `960 × 540` pixels before reconstruction. Output resolution percentage and sampling density are independent.

## Animation history

Render consecutive frames with **Render → Render Animation** (`Ctrl F12`) and a frame step of `1`. With one camera and valid history, the default budgets over three frames are `64 → 8 → 8`. Switch to a different camera on the third frame and they become `64 → 8 → 64`. Starting a new process per frame or repeatedly pressing `F12` loses this continuous history.

Plan for first-frame cost in these situations.

- Skipping frames, switching cameras, reopening a render session, or changing output dimensions or sampling density.
- Multiple views, multiple view layers, Render Region, Sample Subset or Overscan.
- Missing interframe motion information, for example when zooming during the shutter interval already uses the projection transform. Changing Far Origin Precision or Gaussian surface density settings can also reset history.
- Independent photon denoising. Deep output has its own raw sampling workflow.

**Ghosting.** Compare the same frame as a still and in a sequence. If only the sequence shows a trail at an occluding edge, raise Subsequent Frame Samples from `8` to `16`, then compare at `100%` density. If lighting also streaks along moving objects in a still, check [relative motion blur](cycles-fixes.md#relative-motion-blur).

## Passes, caustics and memory

| Raw samples · Noisy Image | DLSS reconstruction · Combined |
| --- | --- |
| ![Visible grain on the spheres and floor before reconstruction](../figures/dlss-raw.png) | ![Reconstructed spheres and floor with three bright reflections on the metal sphere](../figures/dlss-final.png) |

*Two outputs from the same frame. OptiX, 456 × 256, 65% sampling density, 8 first-frame samples, DLSS Denoise Passes enabled. Identify each reflection in the [three-light LPE example](lpe.md#separate-key-fill-and-rim-lights).*

| Feature | Behavior with DLSS |
| --- | --- |
| DLSS Denoise Passes off | DLSS reconstructs `Combined`. Lighting passes keep raw sampling information. At low density, equal output dimensions do not guarantee equal detail. Compare the sum with `Noisy Image`. |
| DLSS Denoise Passes on | Sum non-overlapping light groups or LPEs covering all sources and compare with reconstructed `Combined`. `Noisy Image` remains available for raw checks. |
| Tiling | DLSS needs full-frame history and temporarily disables tiling during rendering. Lower input density or use fewer passes if memory is tight. Choose another denoiser for tiled delivery. |
| Photon or LT without independent denoising | Caustics sample with the camera and share its limit. Separate sampling, independent full-frame caching and manual order are restricted for this render. |
| Independent photon denoising | Photons are computed and filtered separately, then added after DLSS finishes the camera image. This disables interframe history. [Photon rendering and denoising](caustics.md#photon-rendering-and-denoising) controls pass filtering. |
| Render Region | Uses native input with restricted pass reconstruction. Do not rely on frame history. For upscale comparisons, disable the region and zoom in after rendering. |
| Deep EXR | Retains native resolution and raw depth samples without DLSS reconstruction. Even if the main output is PNG, check for active Deep File Output nodes in the compositor. |

**Check pass totals.** Assign two lights to separate light groups and disable the world and other emitters. Add the two `Combined_GroupName` passes in linear space and choose the reference image from the table. For components such as diffuse and glossy, multiply by the corresponding color as required by the pass definition before adding the other lighting. Overlapping LPEs double-count shared contributions and are unsuitable for this check.

[← Contribution analysis](contribution-query.md) · [Contents](README.md) · [GPU surface path guiding →](gpu-guiding.md)
