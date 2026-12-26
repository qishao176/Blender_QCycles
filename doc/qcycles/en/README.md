# QCycles User Manual

**English** · [简体中文](../README.md) | Blender 5.3.1 · Cycles Path Tracing | [Project home](../../../README.md)

This manual covers the rendering features and optional fixes in QCycles. Each chapter shows where to find the controls, walks you through a shot, and explains how settings interact and what to check when a render looks wrong. Defaults refer to new scenes. Existing files, startup files and presets can store different values.

[Download example files](#example-files) · [Real-time light editing](lpe.md#real-time-light-editing)

## Contents

| Chapter | What you can do |
| --- | --- |
| 01 [Cycles fixes](cycles-fixes.md) | Correct shutter timing for moving lights and photons independently. Diagnose self-intersections and sampling errors far from the world origin. |
| 02 [Light Path Expressions (LPE)](lpe.md) | Isolate a light by object, material or scattering event. Preview the result, adjust the lighting and save passes. |
| 03 [Caustics and shader nodes](caustics.md) | Render glass caustics, choose Photon or Light Tracing (LT), and configure sampling, footprints, denoising and receiver shading. |
| 04 [Deep EXR](deep-exr.md) | Export a full image with occlusion or save only the depth samples that contribute to a particular beam of light. |
| 05 [Contribution analysis](contribution-query.md) | Trace a highlight back to its source and scattering events, then turn a result into an LPE. |
| 06 [DLSS for viewport and final renders](dlss.md) | Reduce the cost of navigating a scene and set up reconstruction for stills, animation and lighting passes. |
| 07 [Lightweight GPU surface path guiding](gpu-guiding.md) | Help indirect rays find light and compare noise and render time for the same shot. |

## Example files

Open a file below on GitHub, click **Download raw file**, then open the downloaded `.blend` in QCycles 5.3.1. Each scene works on its own without external assets, add-ons or scripts. In the **Scripting** workspace, select `START HERE` in the Text Editor for the exercise. If **Load UI** is disabled when opening a file, switch an area to the Text Editor or LPE Node Editor manually.

| File | Exercise | Device |
| --- | --- | --- |
| [01a-motion.blend](../examples/01a-motion.blend) | Toggle photon motion correction at frame 2 and compare the width of the hotspot in the shadow. | CPU |
| [01b-far-origin.blend](../examples/01b-far-origin.blend) | Toggle Far Origin Precision and check the disk of light. | CPU |
| [02-live-lighting.blend](../examples/02-live-lighting.blend) | Dim the warm key in [real-time light editing](lpe.md#real-time-light-editing) and inspect the three LPE passes. | CPU |
| [03a-glass.blend](../examples/03a-glass.blend) | Compare Photon and LT, then inspect `Caustics` and `LPE_KeyPhoton`. | CPU by default, CUDA or OptiX for LT |
| [03b-photon-probe.blend](../examples/03b-photon-probe.blend) | Adjust capture and transmission on a transparent probe and compare its lighting with the floor. | CPU |
| [04-deep-exr.blend](../examples/04-deep-exr.blend) | Export occlusion and contribution Deep EXRs from one view layer. | Single CPU device |
| [05-query.blend](../examples/05-query.blend) | Select the warm and cool reflections separately to identify each hidden light. | CPU |
| [06-dlss.blend](../examples/06-dlss.blend) | Compare moving and stationary previews, inspect passes and render three animation frames. | DLSS-capable NVIDIA GPU |
| [07-guiding.blend](../examples/07-guiding.blend) | Compare guiding, sample count and render time in a room behind a baffle. | CUDA or OptiX |

**Output folders.** Download to a writable folder and save a working copy. Pressing `F12` in the Deep example writes two EXRs to a `deep` folder beside the file. Rendering an animation writes to `renders`. Rendering the same frame again replaces matching files. Some exercises use lower resolutions or sample counts for quick iteration, so grain may differ from the illustrations.

## Getting started

1. Open your scene in the QCycles build of Blender. In **Render Properties → Render Engine**, choose **Cycles**. The examples use the default **Path Tracing** integrator. New scenes already use it.
2. For GPU rendering, go to **Edit → Preferences → System → Cycles Render Devices**, choose **OptiX** or **CUDA**, and enable your NVIDIA GPU. In Render Properties, set **Device** to **GPU Compute**. Start with one GPU when testing caustics to simplify troubleshooting.
3. Check the active scene and view layer at the top of the window. The view layer affects the LPE tree, enabled passes, motion blur and denoising. Press `Z` and choose **Rendered** for interactive preview (IPR), or press `F12` to render the current frame.
4. Optionally, enable **QCycles Production Guide** in **Preferences → Add-ons**. Open the 3D Viewport sidebar with `N` and select **QCycles**. The guide edits the current scene directly. Each chapter also gives the location in the Properties editor or the relevant node editor.

## Devices and output

| Task | Requirements | Restrictions to keep in mind |
| --- | --- | --- |
| Photon caustics | CPU, CUDA or OptiX | Multiple GPUs must use the same model and backend. Use one device for Deep output with photons. |
| Light Tracing | CUDA or OptiX and a perspective camera | Disable Render Region. Deep output supports Simple Deep Color only. Physical Deep LPEs are unavailable. |
| LPE and Contribution Query | Ordinary queries default to CPU and can use a matching NVIDIA rendered viewport | LT queries require a GPU. Queries take fresh samples in the selected region. |
| DLSS | A build with DLSS and an enabled NVIDIA device that supports it | Use full frames for final renders. Deep output keeps the original samples. |
| GPU surface path guiding | CUDA or OptiX | Applies to eligible reflective surfaces on camera paths. Photon emission has a separate guide. |

## Follow a shot through the manual

Start by rendering the bright patch under a [glass sphere on a floor](caustics.md#glass-sphere-on-a-floor). Then choose the next step for your shot.

- **Isolate a known light.** Follow the [LPE example](lpe.md#isolate-photons-from-one-light). Connect the light’s `Photon` socket to an output and name it `KeyPhoton`.
- **Identify an unfamiliar highlight.** Draw a box around it in [Contribution Query](contribution-query.md) and compare the leading object and material paths.
- **Place another object in fog.** Use [Deep EXR](deep-exr.md) to export occlusion and lighting contributions separately. Check the linear originals before deciding whether to use [DLSS](dlss.md) for the flat preview.

> [!TIP]
> `Combined` already contains the caustics in the render. To make an isolated contribution 1.5 times as bright, compute `Combined + 0.5 × pass` in linear space. Adding the entire pass again doubles that contribution. Match sampling and denoising settings when comparing results.

[Next · Cycles fixes →](cycles-fixes.md)
