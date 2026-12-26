# 07 Lightweight GPU surface path guiding

[User Manual](README.md) / Lightweight GPU surface path guiding | **English** · [简体中文](../gpu-guiding.md)

**Location** · Render Properties → Sampling → GPU Surface Path Guiding

**Devices** · NVIDIA CUDA or OptiX | **Default** · Off

An area light sits behind a baffle. Light enters the room through a narrow opening in the corner. When a camera ray hits a wall, only a few bounce directions find that light. GPU surface path guiding records which directions brought back useful illumination and sends more samples in those directions. Every path still requires ray tracing, visibility tests and material evaluation.

## Quick setup

**Example** · [07-guiding.blend](../examples/07-guiding.blend) has `512` samples and `128` training samples. Enable CUDA or OptiX, turn guiding off for a baseline render, then turn it on and compare the dark wall between the two blocks.

![Render with GPU Surface Path Guiding off and on. Keep 128 training samples and compare the grain on the wall between the blocks.](../figures/lesson-07-en.png)

*07 · The screenshot shows guiding enabled. Use the checkbox at arrow 1 to render once with guiding off and once with it on. Use `512` total samples for each render. Keep `128` training samples and a probability of `0.5` when enabled. Compare grain at arrow 3 and total render time.*

1. In **Preferences → System → Cycles Render Devices**, choose **OptiX** or **CUDA** and enable your GPU. Return to Render Properties and choose **Cycles** and **GPU Compute**.
2. Under **Sampling**, expand **GPU Surface Path Guiding** and enable its header switch. Start with **Training Samples** at `128` and **GPU Guiding Probability** at `0.5`.
3. Choose a noisy, indirectly lit region and a cleaner area receiving direct light. Disable denoising and the adaptive noise threshold for the first comparison. Render the same fixed sample count with guiding off and on.
4. Compare noise in both regions at the same exposure and record total frame time. If indirect lighting improves enough, try lowering the total sample count. Repeat with your delivery denoising and adaptive sampling settings restored.

## Settings

| Control | Default | How to adjust it |
| --- | --- | --- |
| GPU Surface Path Guiding | Off | Learn useful bounce directions on surfaces in batches. Clear the checkbox to disable it completely. |
| Training Samples | 128 | Update the guide starting with the first camera sample. Freeze the distribution at the limit. Minimum `1`. Compare `128` and `256` when early samples provide little information. |
| GPU Guiding Probability | 0.5 | Range `0–0.9`. On eligible surfaces with a usable learned distribution, this is the probability of choosing a direction from the guide. Other samples use the material’s scattering distribution. Try `0.25` if results are unstable. |

**Training counts toward the total.** With `1,024` total samples and `128` training samples, the first `128` contribute to the image and update the guide. The remaining `896` use the frozen distribution. If rendering ends at `64` samples, training stops there too. Each sample subset learns from its own starting point.

**A probability of zero** restores ordinary material direction sampling but can leave training and buffer costs. Use the panel switch to time the disabled baseline.

## Which paths benefit?

| Shot or material | What to look for |
| --- | --- |
| Small windows, occlusion, corners and walls lit by bounced light | Try guiding here first. Inspect grain in diffuse indirect light. |
| Diffuse, rough diffuse, some sheen and rough reflections | Eligible. Microfacet reflections need sufficient roughness. |
| Ideal mirrors, refraction, glass transmission, subsurface scattering, hair and volumes | These events keep ordinary sampling. An active unsupported component in a mixed shader can cause the entire shading point to fall back. |
| Broad direct illumination or a uniform environment | Many directions already find light, so guiding can cost more than it saves. |
| Sparse glass caustics or dispersion bands | Check [photon sampling](caustics.md#photon-sampling), emission guiding and reconstruction radius first. |

The guide divides space into a fixed number of cells and gathers direction statistics by position and surface normal. Regions with too little information keep ordinary sampling. Increasing training samples improves the statistics while keeping the same grid resolution. This feature runs during ordinary path tracing and is disabled for baking. CPU guiding has a separate **Path Guiding** panel and requires a build with OpenPGL.

## Render comparison in the same room

| Guiding off · 512 samples | Guiding on · 512 samples |
| --- | --- |
| ![Visible grain on the dark wall and floor in the room behind a baffle](../figures/guide-off.png) | ![More stable indirect light in front of the baffle and beside the blocks](../figures/guide-on.png) |

*The area light sits behind the baffle, with an opening on the right. Open the images at full size. Compare the dark wall and floor between the blocks first, then the bright area on the right.*

The following measurements are from one run of the same scene. RTX 5070, OptiX, 448 × 448, `128` training samples, probability `0.5`, denoising and adaptive sampling off. The unguided reference used a different seed and `4,096` samples. Error is relative root mean square error in linear RGB. Lower values are closer to the reference. Times include scene synchronization, rendering, writing EXR and reading it back, excluding warm-up.

| Guiding | Total samples | Indirect crop error | Full-frame error | Time |
| --- | ---: | ---: | ---: | ---: |
| Off | 512 | 23.97% | 2.80% | 1.50 s |
| On | 512 | 18.19% | 2.95% | 1.79 s |
| On | 256 | 25.14% | 4.08% | 0.91 s |

At 512 samples the indirectly lit region came closer to the reference, while full-frame error rose slightly and the render took longer. Halving the sample count pushed the dark-region error slightly above the unguided baseline for this shot. Judge the region that matters to the shot, the whole frame and the elapsed time together.

## Working with other features

- **Photon or LT emission guiding** chooses where to emit light. GPU surface guiding steers bounces on ordinary camera paths. A separate photon stage does not run this camera guide.
- **Adaptive photon reconstruction** adjusts the coverage of deposited photons. Increasing GPU Guiding Probability leaves the photon radius unchanged.
- **LPEs and light groups** help identify the path that changed. Compare the same expressions and display transform. Noise patterns may differ at finite sample counts.
- **DLSS** changes input density and image reconstruction. Disable it for the first guiding comparison or match input density and camera budget across tests.

**Missing panel?** Check the render engine, device and GPU enabled in Preferences. **No visible change?** Check the sample count, whether the receiver mixes in transmission or near-perfect reflection, and whether most of the noise comes from volumes or photon caustics.

[← DLSS for viewport and final renders](dlss.md) · [Contents](README.md) · [Project home](../../../README.md)
