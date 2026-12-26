# 01 Cycles fixes

[User Manual](README.md) / Cycles fixes | **English** · [简体中文](../cycles-fixes.md)

A headlight moves with the car, yet the light on the bumper stretches into a streak. In another shot, black specks appear along a glass edge after you move the whole scene. Check shutter timing for the first problem and world-coordinate precision for the second.

| Switch | Location in Render Properties | Default | Affects |
| --- | --- | --- | --- |
| Use Relative Motion Blur | Motion Blur | Off | Regular lighting paths, including Manifold caustics (MNEE) |
| Correct Photon Motion Blur | Motion Blur | On | Photon emission and gathering on camera paths |
| Far Origin Precision | Top of the Light Paths panel | Off | Secondary rays at surfaces, some area light sampling and photon aiming |

## Relative motion blur

**Example** · [01a-motion.blend](../examples/01a-motion.blend) opens on frame 2. Press `F12` for a reference, then turn off only Correct Photon Motion Blur.

![Keep Motion Blur on, uncheck Correct Photon Motion Blur and render frame 2 again to compare the width of the bright spot.](../figures/lesson-01a-en.png)

*01A · The screenshot shows the correction on. Leave Motion Blur and Use Relative Motion Blur checked. Clear only the box at arrow 2, press `F12` again and look for a horizontal streak at arrow 3.*

**Location** · Render Properties → Motion Blur · View Layer Properties → Filter → Motion Blur

Lights, objects and the camera can all move while the shutter is open. When the camera moves with the car, a headlight fixed to the body stays almost still in the frame while the road moves past. Relative motion correction evaluates the light transform at the sample time and accounts for the pivot of a rigid mount and the endpoints of the shutter curve. Parts of the shot that move relative to the camera still blur.

### Set up a comparison

1. Enable **Motion Blur** for the scene and the active view layer. Check **Object Properties → Motion Blur** on moving objects. Choose a frame in the middle of the animation so motion is defined at both ends of the shutter interval.
2. Center the shutter on the frame and set **Shutter** to `0.5` frames. Keep the camera, sample count and exposure fixed. Temporarily disable denoising and press `F12` for a reference render.
3. Enable **Use Relative Motion Blur** and render again. Check whether the pool of light still slides across an object attached to the same rig as the lamp. Look at moving background details to confirm that shutter blur is still visible.
4. For [photon caustics](caustics.md), enable **View Layer Properties → Passes → Light → Caustics**. Leave the regular correction unchanged and toggle only **Correct Photon Motion Blur**. Compare the bright patch in the `Caustics` pass.

| Photon correction off | Photon correction on |
| --- | --- |
| ![The bright patch under the glass sphere stretches into a horizontal line](../figures/motion-off.png) | ![The patch stays in place in the shadow during the same motion](../figures/motion-on.png) |

*The point light, glass sphere, floor and camera move together by 1.9 units per frame along X. Both renders use regular motion correction, a one-frame shutter, CPU rendering, 32 samples, 12,288 photons per round and no denoising. Compare the width of the brightest part of the shadow.*

| Regular correction | Photon correction | When to use it |
| --- | --- | --- |
| Off | On | The default for new scenes. Keep the original behavior for regular paths and correct photon timing. |
| On | On | Check direct light and caustics together when the light, glass and camera share a moving rig. |
| On | Off | Isolate the effect of regular correction or review the earlier photon motion behavior. |
| Off | Off | Compare with the earlier shutter behavior. To disable motion blur entirely, turn off the switch in the panel header. |

> [!NOTE]
> Photon emission and gathering share a shutter time for each map. Reusing the map also reuses its time. If a moving caustic breaks into a series of separate images, reduce **Photon Sampling → Emission Interval** to `1`, then increase the number of rounds. More photons per round mainly improve density at a single instant.

### Limitations and troubleshooting

- Photon caustics require a global shutter. Set **Motion Blur → Rolling Shutter** to **None**. LT also requires a global shutter.
- With photon motion correction enabled, moving caustic lights support rigid translation and rotation. If you see a non-rigid transform error, check the light and its parents for animated scale or shear.
- If one frame still shows a streak, shorten the shutter, then translate the light, caster, receiver and camera together. If the patch stays sharp when they move together and streaks only when the glass moves independently, the patch really is moving. If ghosting appears only in a reconstructed sequence, check [DLSS animation history](dlss.md#animation-history).

## Far Origin Precision

**Example** · [01b-far-origin.blend](../examples/01b-far-origin.blend) already places the entire rig far from the origin. Keep CPU rendering enabled and toggle the fix to compare the disk of light.

![Toggle Far Origin Precision in Light Paths, render each time and check the rim of the white disk.](../figures/lesson-01b-en.png)

*01B · The screenshot shows the fix enabled. With the box at arrow 2 unchecked, the edge can break up or the entire disk can vanish. Check the box and press `F12` again to compare the same area.*

**Location** · Render Properties → Light Paths → Far Origin Precision

Distance here means distance from the world origin `(0, 0, 0)`. A headlight shown in close-up may still be tens of thousands of units from the origin. At large coordinates, the gap between adjacent representable positions grows. Exit points on glass, thin surfaces and narrow beams are particularly sensitive to this loss of precision.

When enabled, Cycles adjusts the ray origin on triangles that need an offset, reducing the chance of a ray hitting the surface it just left. It also improves some calculations for zero-spread area lights and photon emission directions. Object coordinates, light power, camera clipping and sample limits stay the same.

| Near the origin, off | Translated scene, off | Same distant location, on |
| --- | --- | --- |
| ![White disk of light near the origin](../figures/disk-near.png) | ![The disk disappears and the render is black after translation](../figures/disk-off.png) | ![The disk reappears with the correction enabled](../figures/disk-on.png) |

*A disk area light with zero spread illuminates a diffuse plane. The camera, light and floor keep their relative positions as they move from near the origin to the vicinity of `(10000, -10000, 10000)`. CPU, 64 samples, shadow caustics disabled. The black middle image is the actual render.*

### Decide whether to enable the fix

1. Fix the frame, seed and sample count, and disable denoising. Save a render with the fix off. Inspect thin glass edges, contact shadows and narrow highlights.
2. Enable **Far Origin Precision** alone and render the same frame. Compare the main image first, then `Caustics`. You can test regular rays with photons disabled.
3. If the cause is unclear, make a copy of the scene. Translate the camera, lights and geometry together to a point near the origin. Check that the move leaves world-space textures, volumes and constraints unchanged. Use this render as your reference.
4. If distant objects end at a clean cut, check the camera’s **Clip End**. If the patch changes only with the number of photons emitted per round, see [Photon sampling](caustics.md#photon-sampling). Lost vertex detail, coincident faces and zero-thickness interfaces still need to be fixed in the geometry.

[← Contents](README.md) · [Next · Light Path Expressions →](lpe.md)
