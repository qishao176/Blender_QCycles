# 04 Deep EXR

[User Manual](README.md) / Deep EXR | **English** · [简体中文](../deep-exr.md)

**Scene output** · Output Properties → Output → Media Type → Deep EXR

**Per-pass output** · Compositor → `Shift A` → Output → File Output → Deep EXR

**Depth settings** · Render Properties → Performance → Memory

A flat image gives one composited color per pixel. Deep EXR can store several samples along that pixel, each with color, alpha, front depth `Z` and back depth `ZBack`. When inserting an object into fog, for example, you can keep the fog in front and hide the part behind it.

## Choose an output

- **Depth for the full image.** Set a writable path in Output Properties, choose **Deep EXR** and render the scene again. Use unique filenames for animation frames. For multiple view layers, use File Output nodes with explicit layers and paths.
- **Individual lights, caustics or LPEs.** Use File Output nodes in the compositor. Keep the normal flat scene output and write separate Deep files for compositing. Enable compositing during rendering.
- **Motion vectors, normals or Cryptomatte.** Add a separate multilayer EXR output for flat data passes.

### Deliver occlusion and one beam separately

**Example** · Save [04-deep-exr.blend](../examples/04-deep-exr.blend) in a writable folder. Press `Home` in the Compositing workspace to inspect the connections. On frame 1, `F12` writes `//deep/occlusion_0001.exr` and `//deep/contribution_0001.exr`. Rendering again replaces those files. The prefix `//` refers to the folder containing the blend file.

![Both File Output nodes use the deep folder. Keep Occlusion Deep above and Contribution Deep below, then press F12 for two EXRs.](../figures/lesson-04-en.png)

*04 · Both outputs are already connected. Check the folder at arrow 1 and the two modes at arrows 2 and 3. Press `F12`, then look in the `deep` folder beside your scene for both files. The image on the left is the flat render preview.*

In a scene with fog, enable the required passes on the active view layer. You can also start with the [glass sphere](caustics.md#glass-sphere-on-a-floor) and the [KeyPhoton path](lpe.md#isolate-photons-from-one-light) to check the caustic on the floor first.

1. In the compositor, create or open the scene’s render node tree. Add **Render Layers**, choose the scene and view layer, and keep the full image connected to the group output.
2. Add two **File Output** nodes. Choose **Deep EXR** from the PNG / Multilayer EXR / Deep EXR buttons on each. Set different paths or filenames, such as `occlusion_####` and `key_####`. Start with 32-bit color.
3. Connect `Image` directly from Render Layers to the first node. Set **Deep Content** to **Occlusion Deep**.
4. Connect `LPE_KeyPhoton` and `Caustics` from the same Render Layers node to two color inputs on the second node. Assign distinct input names and choose **Contribution Deep**. If the scene has no LPE, connect just `Caustics`.
5. Press `F12` to render again. Check both files’ modification times, root RGBA, depths and named channels. In a Deep-capable compositor, flatten each separately for inspection, for example with **DeepRead → DeepToImage**.

```text
Render Layers
  Image ────────────→ File Output A · Occlusion Deep
  LPE_KeyPhoton ────→ File Output B · Contribution Deep · KeyPhoton
  Caustics ─────────→ File Output B · Contribution Deep · Caustics
```

One File Output node can store multiple lighting passes in one Deep file. With one connected input, read the root RGBA. With several, the first connected input supplies the root RGBA and each input also creates a named layer sharing the depth table. Special characters may become underscores and duplicates get suffixes. Separate nodes let occlusion and contribution use different rules for retaining samples.

> [!IMPORTANT]
> All lighting inputs for one file must come directly from Render Layers outputs for the same scene and view layer. Use one Render Layers node for simplicity. Avoid intervening color corrections, denoisers, mixes and reroutes. Running only the compositor, resaving an old Render Result or reading a flat EXR cannot generate new depth samples.

## Deep Content

| Question | Occlusion Deep (default) | Contribution Deep |
| --- | --- | --- |
| Which depths survive? | All occlusion, including fog and surfaces unlit by the selected light. | Depth samples contributing to the selected lighting passes. |
| What does alpha mean? | Scene occlusion and coverage. | Coverage of retained samples. Unsuitable for full-scene occlusion or an object matte. |
| What happens to a beam in fog? | The point cloud includes dark fog occluding the light. | Mainly the illuminated region remains. Indirect light can extend outside the beam. |
| How do I composite it? | Use full-image occlusion to insert new objects. | Flatten disjoint lighting components separately and add in linear space. |
| How large is the file? | Unlit occluders also take space. | Usually smaller for sparse lighting. Combining more passes can increase the retained region. |

Both modes account for attenuation along the camera path in RGB. Applying full occlusion alpha repeatedly with Over for each light will darken the result. Total caustics and one light’s photon contribution also overlap. Adding both would count that light twice.

**Validation example.** In a 192 × 128 glass-sphere test, the full-image occlusion file contained 24,892 depth records. The contribution file shared by Caustics and `LPE_KeyPhoton` contained 8,897. It had root RGBA, `Z`, `ZBack` and two named RGBA layers. Counts depend on the scene, selected passes and merge tolerances.

## Physical and simple deep color

**Simple Deep Color** in **Render Properties → Performance → Memory** defaults to off. It determines how color is assigned to depth. **Deep Content** on File Output determines which records survive.

| Setting | Use |
| --- | --- |
| Off · Physical deep color | Store lighting at the visible depths along the path. Prefer this for separating front and rear fog, photon caustics and LPEs. Requesting separate lighting passes may force physical mode. |
| On · Simple Deep Color | Distribute full-image color over depth according to sample coverage. Useful for approximate coverage with limited separation of colors at different depths. |
| Light Tracing (LT) | Requires Simple Deep Color and supports only an approximation of the full image. Physical Deep and Deep LPEs are unavailable. Switch to Photon and render again for per-depth caustic components. |

## Supported passes

| Input | Notes |
| --- | --- |
| `Image` / `Combined`, `Noisy Image` | Full lighting. Use occlusion mode for standalone Alpha. Deep stores raw scene-linear samples. |
| Diffuse, Glossy, Transmission, Subsurface and Volume | Use enabled lighting, direct or indirect components. Material `Color` data is separate from the lighting. |
| Emission, Environment, Caustics and Ambient Occlusion | Enable the available passes in the view layer, then connect directly. |
| Light groups | Group totals and the group’s enabled lighting and photon components. |
| LPE | Lighting selections, light edits expressible as constant linear gain, addition with constant coefficients and linear mixes. |

**Unsupported inputs** include standalone Z, normals, position, motion vectors, Cryptomatte, material attributes, path masks and LPEs requiring division, clamping or other nonlinear operations. `Z` and `ZBack` in the Deep file belong to the lighting samples themselves. Export the raw selection first and perform nonlinear operations downstream.

## Precision and memory

| Setting | Default or options | When to adjust |
| --- | --- | --- |
| Color Depth | 16 or 32 bits | Start with 32 bits for highlights, low alpha or many layers. At 16 bits, color and alpha are quantized while depth remains 32-bit. |
| Compression | None, RLE, ZIPS | Choose a codec in the Deep menu. Incompatible existing settings switch to ZIPS. |
| Deep Merge Tolerance | 0.01 | Depth distance for merging nearby samples. Lower it if thin layers merge. |
| Alpha Merge Tolerance | 0.01 | Allowed alpha difference for a merge. Reduce it if edge coverage is lost. Both tolerances range from `0–1`. |
| Deep Tile Budget | 1,024 MB | Per-device budget for Deep tile buffers. Lower it when memory is tight. `0` removes this limit. Textures, geometry and other buffers have separate costs. |
| Deep Photon Depth Layers | 64 | Appears when Simple Deep Color, Photon and Deep output are enabled together. Range `8–256`. More layers can preserve finer volume photon depths at a higher memory cost. |

Depth storage is finite. Very small gaps, volume steps and subpixel edges may be approximated or merged. Some downstream applications discard bright samples with zero alpha, so the writer may preserve a tiny nonzero coverage. To check brightness, flatten the Deep file and compare the **same pass from the same render, without denoising or a display transform**.

## Troubleshooting

- **File did not update.** Check that compositing is enabled during rendering, the node is active, the path is writable and filenames are unique. Look for `Skipping Deep EXR output` in the log. An old file may remain if this render has no Deep data. Render again after changing connections.
- **Missing channel or error.** Start with `Image` alone and add lighting passes one by one. Check socket names, scene and view layer. Move data passes to a regular multilayer EXR.
- **Sampling changed.** Deep uses joint convergence and disables independent photon denoising and [DLSS reconstruction](dlss.md). Photon Deep uses one device. Multiview rendering is unsupported.
- **Need pixels beyond the frame.** Set **Output Properties → Overscan** with a perspective or orthographic camera, a single view and Render Region disabled. Check both `displayWindow` and `dataWindow` on import.

[← Caustics and shader nodes](caustics.md) · [Contents](README.md) · [Contribution analysis →](contribution-query.md)
