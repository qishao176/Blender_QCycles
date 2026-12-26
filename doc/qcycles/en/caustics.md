# 03 Caustics and shader nodes

[User Manual](README.md) / Caustics and shader nodes | **English** · [简体中文](../caustics.md)

**Location** · Render Properties → Light Paths → Caustics → Shadow Caustics Method

A curved surface can concentrate reflected light into a bright line. Glass can focus refracted light into a patch on another surface. QCycles provides three methods for shadow caustics. Choose one method for the scene, then specify the participating lights, casting objects and materials.

[Glass sphere](#glass-sphere-on-a-floor) · [Sources and materials](#light-sources-and-casting-materials) · [Sampling](#photon-sampling) · [Footprints and reconstruction](#photon-behavior) · [Denoising](#photon-rendering-and-denoising) · [LT](#light-tracing) · [Shader nodes](#shader-nodes) · [Troubleshooting](#troubleshooting)

| Method | When to use it | Devices and receivers |
| --- | --- | --- |
| Manifold (MNEE, default) | Keep the Cycles manifold solver or check an existing scene. | Enable **Receive Shadow Caustics** on the receiver. |
| Photon | Broad patterns, caustics seen in mirrors or through glass, beams in fog, or shots that need control over reconstruction width. | CPU, CUDA or OptiX. Eligible surfaces receive automatically. |
| Light Tracing (LT) | Fine lines and sharp edges directly visible to the camera, where geometric detail matters. | CUDA or OptiX and a perspective camera. Eligible surfaces receive automatically. Reflections and volume projections can be sparser. |

## Glass sphere on a floor

**Example** · [03a-glass.blend](../examples/03a-glass.blend) uses CPU and Photon with `LPE_KeyPhoton` and `LPE_KeyAll` connected. Enable an NVIDIA GPU and select GPU Compute before switching to LT.

![Render with Photon, switch to GPU Compute and Light Tracing, then compare the spot in the glass ball’s shadow.](../figures/lesson-03a-en.png)

*03A · The screenshot shows Photon. You can do step 1 on CPU. With a CUDA or OptiX GPU enabled, choose GPU Compute at arrow 2, then Light Tracing at arrow 1. Compare the area at arrow 3 in the `Caustics` pass of each render.*

Start with an empty scene. Dimensions use default scene units and positions are world coordinates. With existing geometry, start at step 2.

1. **Set up the shot.** Put a diffuse plane of side length `12` at the origin. At `(0, 0, 1)`, add a smooth-shaded UV sphere of radius `0.6`. Give it a white **Glass BSDF** with Roughness `0` and IOR `1.5`. Place a `620 W` point light of radius `0` at `(-2.3, -0.65, 4)`. Set world strength to `0`. Aim a `68 mm` perspective camera from `(1.1, -6.6, 3.9)` at `(0.25, 0, 0.55)`.
2. **Scene.** In Caustics, keep **Refractive** enabled and set **Shadow Caustics Method** to **Photon**. If the panel reports a missing source or caster, complete the next two steps.
3. **Light.** Select the point light and enable **Cast Shadow** and **Shadow Caustics** in **Light Data Properties → Settings**. Leave **Photon** enabled in **Object Properties → Visibility → Ray Visibility**.
4. **Glass sphere.** Enable **Cast Shadow Caustics** in **Object Properties → Shading → Caustics**. Enable **Refractive** in **Material Properties → Settings → Caustics**. For a collection instance, enable casting on every instancer in the chain.
5. **Floor.** Use an ordinary diffuse material. No extra nodes or casting flags are needed. To compare with MNEE, switch back to Manifold and enable **Receive Shadow Caustics** on the floor.
6. **Check the result.** Enable **Caustics** in **View Layer Properties → Passes → Light → Other** and press `F12`. Switch between `Combined`, which already includes the bright patch, and `Caustics`, which isolates it with the material color. To try LT, check the [LT requirements](#light-tracing) and change the method while keeping the shot fixed.

| Shadow Caustics off on the light | Photon · Differential Ellipse | LT · Direct projection |
| --- | --- | --- |
| ![Only a dark sphere shadow on the floor](../figures/glass-baseline.png) | ![A focused patch with a soft transition inside the shadow](../figures/glass-photon.png) | ![A directly projected hotspot with sparse samples around it](../figures/glass-lt.png) |

*Same camera, OptiX, 560 × 356, 256 camera samples, denoising and adaptive sampling off. Photon uses 65,536 paths per round and a radius of 0.05. LT uses 131,072 paths per round. Compare the shape of the patches. The two methods have different workloads.*

## Light sources and casting materials

### Participation

| Location | Initial state | What to check |
| --- | --- | --- |
| Render Properties → Light Paths → Caustics | Reflective and Refractive on | Permit the appropriate event in the scene. A mirror needs reflection and light passing through glass needs refraction. |
| Light Data → Settings | Shadow Caustics off | Opt this light into the chosen method. Check power, color, shadow casting and photon visibility. |
| Object → Shading → Caustics | Casting off | Mark the object that focuses light elsewhere. A disabled instancer anywhere in the chain prevents casting. |
| Material → Settings → Caustics | Reflective and Refractive off | Enable each material actually assigned to the hit faces. Use reflection for metal and refraction for glass. Both can be enabled. |

**Filter Glossy** blurs some glossy contributions. Start at `0` when checking fine lines. Allow enough total, glossy and transmission bounces in Light Paths for the required interfaces.

### Lights and world

- **Photon visibility** defaults to on. Disable **Photon** on a light instance to compare the shot without its light-side caustics. Regular light visibility has separate controls.
- **Photon Strength** (default `1`) works in Photon and LT. Set it to `0` to remove the light’s caustics. **Photon Size** (default `1`) works only in Photon. It scales the light’s surface and volume footprints after reconstruction while preserving integrated energy. Larger footprints usually lower the peak.
- **Point, Spot, Area and Sun** lights can participate. An area light used as a world **Portal** cannot also act as an ordinary emitter. With light linking, check that the first casting surface near the source belongs to the allowed set.
- **HDR world.** In **World Properties → Settings → Surface**, choose a sampling method other than None. Enable Shadow Caustics, Cast Shadow and Photon ray visibility for the world. Expand **HDR Photon Source**. **Photon Source Contrast** (`32`) compares the peak with average world brightness. Lower it to include weaker bright regions. **Photon Source Radius** (`1`) scales the detected angular radius up to 90°. Use **Show Photon Source** to check the emission direction against a red outline in the rendered viewport. Check the environment texture and threshold if there is no dominant bright region.

### Normals, roughness and media

These two overrides affect light-side casting. An object override applies to all of its materials. A material override applies to every object using it. **Enabling either copy of a switch activates the override.**

| Setting | Object default | Material default | Effect |
| --- | --- | --- | --- |
| Force Geometry Normals / Ignore Material Normals for Photons | On | Off | Ignore Normal Map and Bump while keeping smooth shading, custom mesh normals and real displacement. Turn both off to let bump on water shape the caustics. |
| Force Zero Roughness for Photons | Off | Off | Cast reflections, refractions and coats at zero roughness. Use it to test whether the casting material is spreading the patch. |

For overlapping closed glass, ice and water volumes, enable **Object Properties → Shading → Nested Dielectric** on the objects and all their instancers. Set **Medium Priority** in **Material Properties → Settings → Nested Dielectric**. The default `0` excludes the material. Higher numbers take precedence. Try glass `3`, ice `2` and water `1`. **Merge Same Material** (off by default) treats overlapping regions sharing that material as one medium.

**Glossy Terminator Smoothing (Disney)** is in **Material Properties → Settings → Surface** and defaults to off. Try it when grazing light creates an abrupt highlight boundary on a rough, bumped material such as car paint. It affects camera and photon shading. Check both normal switches above when testing the influence of normal maps.

## Photon sampling

**Location** · Render Properties → Light Paths → Caustics → Photon Sampling

Photons leave a light and deposit records after eligible reflections or refractions. Camera paths look up nearby records at the receiver. First get enough photons to the target. Then adjust how much area each record covers.

| Setting | Default | How to adjust it |
| --- | --- | --- |
| Photons per Round | 65,536 | Number of paths attempted per round. Increasing it raises map density, memory use, tracing and query cost. Only some attempts reach a useful receiver. |
| Emission Interval | 1 | Number of photon-side camera samples between emissions. Higher values reuse maps, reducing the number of independent distributions and shutter times. |
| OptiX Photon SER | Off | Reorder photon shader evaluations on supported OptiX devices. Compare times on complex materials. CPU and CUDA are unaffected. |
| Photon Query Index | On | Group records by light and surface or volume to skip irrelevant records. Leave it on initially for fog and multiple lights. |
| Separate Photon Sampling | On | Count and normalize regular lighting and caustics separately before combining. Disable it to use the camera budget. |
| Photon Sampling Budget | Shared Maximum Samples | Both use the same limit. **Independent Maximum Samples** exposes **Maximum Photon Samples** (default `256`). |

**Example.** With a limit of `256`, interval `4` and `65,536` photons per round, a complete render typically builds `64` maps and attempts about `4.19 million` paths. Increase photons per round if each map is sparse. If patches persist across rounds, reduce the interval first. Preview has its own limit. A finite viewport sample count also limits an independent budget.

**GPU memory.** The panel estimates a suggested count from one quarter of the smallest enabled GPU’s total memory, allowing for records and indices at full map occupancy. Geometry, textures, passes and other applications also need memory. Exceeding the suggestion does not automatically reduce the count. Reduce photons per round first, then consider more rounds.

### Built-in presets

Use the preset menu in the **Photon Behavior** header. All three presets set `512` independent photon samples, interval `1`, 3D Gaussian emission guiding, independent OptiX photon denoising and pass denoising. They preserve camera sampling and per-light size. Save your current settings first if you want to return to them.

| Preset | Photons per round | Footprint | Check first |
| --- | --- | --- | --- |
| Fast | 16,384 | 3D Gaussian Surface Density, 8 target neighbors | Source direction, caster eligibility and patch position |
| High Precision | 65,536 | 3D Gaussian Surface Density, 16 target neighbors | Fine detail on complex surfaces |
| Fog | 65,536 | Differential Ellipse, adaptive reconstruction, radius 0.2 | Focused regions and beam width in fog |

## Photon behavior

**Location** · Render Properties → Light Paths → Caustics → Photon Behavior

### Footprints

| Photon Footprint | How it forms the patch | What to adjust |
| --- | --- | --- |
| Fixed Radius | Reconstructs over a fixed circular area. | Establish a size reference. A smaller radius keeps detail but can leave holes. |
| Differential Ellipse (default) | Carries beam width and orientation through specular interfaces. | Stretch along bright lines while keeping them narrow across their width. Check spectral differentials for gaps in prism bands. |
| 3D Gaussian Surface Density | Fits a local 3D Gaussian to nearby photon flux at the first eligible diffuse or rough reflective receiver. | Adjust support and target neighbors for smoothness. The fixed and elliptical reconstruction controls are hidden in this mode. |

**3D Gaussian Surface Density.** **Maximum Gaussian Support** defaults to `0.05` and bounds the three-standard-deviation extent in world space before per-light scaling. **Gaussian Target Neighbors** defaults to `16` with a range of `4–128`. Try `8` for lost detail, or compare `16` and `32` for gaps. Enable **Gaussian Surface Diagnostics** per view layer. Inspect `Gaussian Flux`, `Gaussian Surface Density` and `Gaussian Radiance` alongside `Gaussian Support Count`, `Gaussian Confidence` and `Gaussian Rejected Count` to find regions with too few usable neighbors.

**Fixed Radius and Differential Ellipse.** Lengths below use world space. Check the footprint against the object size after rescaling geometry.

| Control | Default | Effect |
| --- | --- | --- |
| Photon Radius | 0.05 | Base radius. Increase slightly for gaps, or reduce it and add more deposits for overly wide lines. |
| Minimum Photon Radius | 0 | Differential only. At `0` the minimum semi-axis before reconstruction is 5% of Photon Radius. |
| Spectral Differentials | On | Extend ellipses along wavelength variation in dispersive glass. Ordinary glass still needs a dispersive shader to split colors. |
| Rough Photon Spread | 1 | Broaden along the sampled rough direction, up to four times Photon Radius before reconstruction. At `0` the extra spread stops while the material can still scatter. |
| Gather Limit | 0 | Evaluate all candidates at `0`. A finite value caps total evaluations across all lights at each surface point and can add noise. |
| Photon Scatter / Ellipse Scatter Factor | 0 / 0.25 | Jitter the lookup position in the tangent plane in units of fixed radii or elliptical footprints. Differential mode uses its own factor even for circular fallbacks. |
| Photon Noise Strength / Ellipse Photon Noise Factor | 1 / 0.25 | The first controls fixed-radius and volume grain. The second controls differential grain. Set to `0` to inspect the smooth kernel. More grain leaves radius unchanged. The two settings are independent. |

**Volume Spread** affects only volumes in Photon and LT. The default is `5`. Use `1` for the original width. Values at or below zero act as `1`. Photon scales the volume radius and LT uses a projected pixel footprint.

### Adaptive photon reconstruction

Enable **Photon Behavior → Adaptive Photon Reconstruction → Adaptive Photon Radius** (off by default). After each emission round, reconstruction broadens sparse footprints according to nearby coverage. If no photons reach the area, check emission and occlusion first. Volumes use local uniform scaling.

| Reconstruction Method | Behavior |
| --- | --- |
| Local Scalar (default) | Enlarge the original footprint uniformly based on nearby density. Start here to check whether coverage is causing noise. |
| Regional Coverage | Estimate weighted coverage over a separate statistical radius. Can broaden a region even when a few photons carry most of its energy. |
| Regional Anisotropic | Expand each axis independently to preserve directional gradients along narrow bright lines. |
| Adaptive Ellipse Multiplier | Estimate a scale from the overlap of original footprints while preserving their orientation and aspect ratio. |

- **Target Photon Neighbors** (`16`) favors smoother reconstruction as it increases. **Maximum Radius Multiplier** (`2`) caps expansion. Set it to `1` to disable reconstruction. Local Scalar and Adaptive Ellipse Multiplier scale each original footprint. The regional methods use Photon Radius as their reference.
- **Statistical Radius Multiplier** (`1`) controls how far to look for neighbors. A larger radius finds more distant records and costs more to evaluate. To gather more evidence while retaining fine lines, increase this value and keep Maximum Radius Multiplier fixed.
- **Reconstruction Neighbors** defaults to **Same Light and Receiver**. Try **Last Interface Normal**, **Full Caster Path** or **Caster Path and Normal** to prevent crossing beams from influencing each other. Stricter criteria leave fewer neighbors. Lower **Interface Normal Angle** (default `30°`) to separate facets.
- **Previous Interface Continuity** defaults to off and is available outside Local Scalar. It weights neighbors by the previous interface position, normal variation and scattering identity, using additional storage. **Gradient Protection** defaults to on with strength `1`. Increase the strength if bright edges spread, or use `0` to inspect coverage alone.
- **Adaptive Ellipse Multiplier only.** When Statistical Radius Multiplier exceeds `1`, **Cell Adaptive Neighborhood** is available and defaults to on. You can then enable **Local Neural Bandwidth** (off by default) to refine local width. **Compatibility Neighbor Selection** (off by default) samples compatible neighbors with probability compensation. **Neighbor Evaluations** defaults to `16` and ranges from `1–32`. Fewer evaluations reduce statistical work and may increase variation. These controls affect statistics and leave LPE membership unchanged.

### Photon guiding

**3D Gaussian Emission Guiding** (off by default) learns which caster positions contributed to the image in previous rounds and steers later emissions toward them. Photon mode supports Area, Sun and zero-radius Point and Spot lights. **Area Light Texture Importance Sampling** (off by default) separately learns where to emit on the area light, useful for patterned light boxes. At zero spread only position guiding applies.

Emission guiding decides where to send the next round of light. Surface density estimation reconstructs energy already deposited. [GPU surface path guiding](gpu-guiding.md) controls bounces on camera paths. Toggle them independently to see what each does.

## Photon rendering and denoising

**Location** · Render Properties → Light Paths → Caustics → Photon Rendering and Denoising

- **Photon Render Order.** **Before Sampling** (default) computes caustics first so you can check their shape. **After Sampling** shows the regular image first. **Simultaneous** alternates the two and requires tiling and independent photon denoising to be off. Normally you must enable separate sampling to choose the order.
- **Use Photon Cache** defaults to on. Compute caustics once in a compact full-frame buffer before combining them with the scene. **Performance → Memory → Use Tiling** and independent photon denoising require a full photon image and separate computation, so the cache switch may be unavailable.
- **Independent Photon Denoising** defaults to off. Normally photons follow scene denoising. Enable it to filter the completed photon image separately, then add it to the processed camera image. `Noisy Image` keeps the raw photons.
- **Denoise Photon Passes** defaults to off. Enable it to apply the same gain to the photon component of Caustics, light groups and LPEs. Disable it when inspecting raw contributions.

| Photon Denoiser | How it works |
| --- | --- |
| OptiX (default) | Uses an NVIDIA GPU. Strength ranges from `1–8` and defaults to `5` to help retain color bands. `8` uses the full denoised result. May fall back to CPU OpenImageDenoise or the RGB filter if unavailable. |
| OpenImageDenoise | Filter the entire photon image on the CPU. |
| RGB Color Noise | Reduce colored speckles using local RGB contrast. Higher strength adds filtering steps. |
| Preserve Hue | Smooth intensity while preserving the original color ratios at each pixel. |

> [!NOTE]
> [Deep EXR](deep-exr.md) uses joint convergence and raw samples. Ordinary [DLSS final rendering](dlss.md) samples caustics with the camera. With independent photon denoising enabled, DLSS reconstructs the camera image first and the filtered photons are added afterward. This combination cannot reuse animation history.

## Light Tracing

**Location** · Render Properties → Light Paths → Caustics → Shadow Caustics Method → Light Tracing

LT emits paths from lights and projects eligible contributions into the camera. The number of successful projections largely determines the quality of directly visible lines. Photon Radius in Photon mode has no effect on these lines.

### Start projecting

1. Select **GPU Compute** with CUDA or OptiX. For multiple GPUs, use the same model and backend. Devices split the total light-side budget and learn guiding separately. Adding cards keeps the total paths per round fixed.
2. Use a perspective camera. Disable Render Region, stereo offsets and rolling shutter. With depth of field, check that focus distance is positive and verify the aperture. Use the default SVM shaders with OSL off. Keep paths within the supported range of 1–64 vertices.
3. Use the same light, object and material permissions as the [glass sphere example](#glass-sphere-on-a-floor). Start with an ideal mirror or glass. Keep surface ray visibility and Cast Shadow enabled on the light, and set its shadow color to black.
4. In a perspective rendered viewport, stop navigating and wait for the first projection. If only regular lighting appears, check the interval, camera and device. A final render can report an error for unsupported configurations.

### Light path budget and order

| Control | Default | Behavior |
| --- | --- | --- |
| Final Light Paths per Round | 65,536 | Total attempted paths per final projection, range `1–262,144`. Raise this first for broken lines or isolated bright points. |
| Separate Caustic Sampling | On | A shared limit follows the camera budget. With Independent Maximum Samples, **Maximum Light Rounds** defaults to `256`. This counts projection rounds. |
| Viewport Light Paths | 32,768 | Preview only, range `1–262,144` per round. |
| Viewport Sample Interval | 1 | Camera samples between projections. A limit of `64` and interval of `4` allow up to `16` rounds, subject to a lower independent limit. A viewport limit below the interval prevents the first projection. |

In a final render, `65,536` paths over `32` rounds give `2,097,152` attempts. The viewport interval leaves this total unchanged. The ordinary adaptive noise threshold does not end LT early.

Choose **Simultaneous**, **Before Sampling** or **After Sampling** in **Render Properties → Performance → Memory → Render Calculation Order**. Untiled LT defaults to Simultaneous unless another order is specified. Tiling uses a full-frame caustic image shared by all tiles and a before/after order. Check the budget and order after changing methods because some settings are shared.

### Caustics in mirrors and volumes

- **Mirror Caustics** (on by default) lets ideal camera-side reflections continue to a receiver. Zero-radius Point and Spot lights also support refraction and multiple ideal bounces. Turn it off to isolate direct projections.
- **Photon Fallback Radius** (default `0.0001`) appears with Mirror Caustics and affects indirect queries only. Below one pixel, the lookup uses the projected pixel footprint on the receiver. Directly visible patches and beams in fog keep their width.
- **Beams in fog.** Start with homogeneous fog and a zero-radius Point or Spot light. Use **Volume Spread** for width. With sun or world illumination, use a bounded medium. Volume caustics cannot be combined with shadow linking on a caustic light. An opaque object with caustic casting off can act as a baffle.
- **3D Gaussian guiding** (off by default) supports stationary zero-radius Point and Spot lights in LT. Each round retains some of the base distribution to explore new regions.
- **Passes.** Use `Caustics` or [Total Light and Caustics in LPE](lpe.md). LT cannot write physical Deep samples. Use [Simple Deep Color](deep-exr.md#physical-and-simple-deep-color) for approximate coverage.

## Shader nodes

These exercises use **Photon**. Select the object’s material in the **Shader Editor**. An ordinary diffuse surface can receive caustics directly. Add the following nodes to inspect photon paths, control transmission or record extra lighting on a transparent surface.

### Photon Path

**Add** · `Shift A` → Input → Photon Path

This node has no inputs. Flag outputs return `0` or `1` for the current evaluation and can drive a mix factor. Length measures distance. Depth counts events.

| Output | Meaning |
| --- | --- |
| Is Photon Ray / Is Camera Ray | Light-side photon tracing and camera rays respectively. The camera flag is independent of photon visibility. |
| Is Photon Receiver Evaluation | True while evaluating a custom receiver response. Connecting this socket alone creates no capture record. |
| Is Singular Ray | The previous event was ideal reflection or refraction. |
| Is Diffuse Ray / Is Glossy Ray | The first includes diffuse or rough scattering, including rough refraction. The second indicates specular reflection. |
| Is Transparent Ray / Is Transmission Ray | Straight-through transparency versus smooth or rough refraction. These events differ even when directions coincide at normal incidence. |
| Photon Ray Length / Photon Depth | Total distance and completed scattering count. Portal jumps add neither jump distance nor a scattering event. |
| Diffuse Length / Diffuse Depth | Accumulated travel after diffuse or rough scattering and the current run of consecutive such events. |
| Glossy Length / Glossy Depth | Accumulated travel after specular reflection and the current run of consecutive specular reflections. |
| Reflection Length / Reflection Depth | Accumulated travel after any reflection and the total reflection count, including rough reflections. |
| Transmission Length / Transmission Depth | Accumulated travel after refraction and the total refraction count. Straight-through transparency adds no refraction depth. |
| Volume Length / Volume Depth / Volume Layers | Distance in media, number of volume scattering events and number of entries into media. Overlapping distances count once. Starting inside a medium counts as entering a layer. |
| Portal Depth | Number of ray portals traversed. |

**Example.** To select photons that just underwent rough refraction, connect `Is Diffuse Ray` and `Is Transmission Ray` to a Math node set to **Multiply**. Both flags can be true. To select the second and later refractions, use `Transmission Depth → Greater Than 1`.

### Photon Capture / Transmission

**Add** · `Shift A` → Shader → Photon Capture / Transmission

Connect the original surface shader and the node’s **Shader** output to **Add Shader**, then connect the result to **Material Output → Surface**. Keep the original shader branch to determine how ordinary camera rays see the surface.

| Input | Default | Effect |
| --- | --- | --- |
| Capture Gain | 1 | Scale the incident caustic recorded at this surface. At `0`, skip this measurement. |
| Photon Transmittance / Transmission Gain | 0 | In straight-through mode, `0` blocks photons and `1` passes all their energy. Capture and transmission are evaluated independently. |
| Refract Photons | Off | On a refractive glass caster, record the incident caustic and continue with material reflection or refraction. When eligible, this bypasses straight-through transmittance. |
| Refraction Boost | 0 | Multiply transmitted flux after refraction by `1 + boost`. A value of `1` doubles transmission at each refracting interface. The factors compound across interfaces. The recorded incident light and Fresnel reflection are unchanged. |

### Inspect a beam with a transparent probe

**Example** · Open [03b-photon-probe.blend](../examples/03b-photon-probe.blend) and inspect the `Probe` material in the Shading workspace. Press `Home` over the Shader Editor to see all nodes, then scroll up over Photon Capture / Transmission to zoom in. Press `F12` and compare `LPE_Probe` with `LPE_Floor`. You can jump straight to step 4.

![Set Capture Gain to 0, leave Photon Transmittance at 1 and render again to keep only the lower spot on the floor.](../figures/lesson-03b-en.png)

*03B · Both values start at `1`. Arrow 3 points to the spot on the probe. The cooler spot just below and to the right is on the floor. Change only Capture Gain to `0` and press `F12`. The upper spot should disappear.*

Place a thin plane between the sphere and floor. The camera should see through it while the plane records the photon distribution at that height.

1. Add **Transparent BSDF**, **Diffuse BSDF** and **Mix Shader**. Connect Transparent to the first shader input and Diffuse to the second. Connect **Photon Path → Is Photon Receiver Evaluation** to the mix factor.
2. Connect the mix result and **Photon Capture / Transmission** to Add Shader, then Material Output. Leave refraction off and set both capture gain and transmittance to `1`.
3. Isolate the plane with `Light(Key).Photon → Object(Probe).Total Light → Output`. Build the same path for the floor. Check that both layers are visible. See [Standard and Exact](lpe.md#standard-and-exact-on-the-object-node) to isolate the floor seen through the probe.
4. Set Capture Gain to `0`. The probe contribution should disappear while the floor stays lit. Restore capture to `1`, set transmittance to `0` and check where the beam is cut off behind the probe.

> [!WARNING]
> Explicit capture contributes to `Combined`. Recording and passing the full energy adds an extra lighting contribution even without an auxiliary pass. For an energy check, remove the probe or set capture to `0` and transmittance to `1`.

## Troubleshooting

| Symptom | Check first |
| --- | --- |
| Missing source or caster warning, but rendering completes | You may have only regular lighting. Check the light, visibility, instancer chain, assigned material and allowed scene events. |
| Photon is unavailable | Choose CPU or matching NVIDIA GPUs on one backend. Avoid mixing CPU and GPU. Disable baking, OSL, rolling shutter and shadow catchers. Keep default non-camera ray visibility on geometry. Start with a mesh caster. |
| Light error | Use black shadow color and enable Cast Shadow. Photon mode does not support shadow linking on caustic lights. For sunlight through fog, use a closed mesh or VDB volume. |
| Direct projection appears but the mirror is empty | Check LT Mirror Caustics and bounce limits. Compare Photon for complex rough receivers, indirect views or volumes. |
| Fixed patches, broken lines or excessive blur | Compare additional rounds with more photons per round. Test radius, target neighbors and denoising independently. Far from the world origin, check [Far Origin Precision](cycles-fixes.md#far-origin-precision). |
| Budget, cache or simultaneous sampling is grayed out | Check tiling, independent denoising, DLSS and Deep outputs in the compositor. The output configuration affects which controls are available. |

[← Light Path Expressions](lpe.md) · [Contents](README.md) · [Deep EXR →](deep-exr.md)
