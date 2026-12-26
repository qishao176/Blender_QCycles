# 05 Contribution analysis

[User Manual](README.md) / Contribution analysis | **English** · [简体中文](../contribution-query.md)

**Location** · LPE Node Editor or Image Editor → `N` sidebar → Contribution Query

**Select a region** · Rendered 3D Viewport or Image Editor displaying Render Result

If a highlight is too bright and you do not know which light to adjust, Contribution Query traces fresh paths inside a selection and ranks them by luminance contribution. Send a result to the [LPE tree](lpe.md) for a separate preview or output.

## Start with a highlight

**Example** · Open [05-query.blend](../examples/05-query.blend) and press `F12`. Select the warm spot on the left and the cool spot on the right separately. The leading lights should be `Left` and `Right` respectively, each followed by diffuse scattering on `Bounce Card` and glossy reflection on `Mirror`.

![Click Sampling Region in Contribution Query and draw separate boxes over the orange and blue spots to identify each light.](../figures/lesson-05-en.png)

*05 · Press `N` over the render and open Contribution Query. The two outlines show where to sample. Draw one box at a time. Click Sampling Region, box the orange spot and wait for the results before repeating on blue. Click Start Query if prompted.*

1. Set the 3D Viewport to **Rendered** and open an LPE Node Editor beside it. Alternatively, press `F12` and select **Render Result** and the desired view layer in the Image Editor. If a multilayer `Composite` leaves the query layer ambiguous, select a specific view layer first.
2. Press `N` and open **Contribution Query**. Both editors share the selection and results. Start with **Detailed Paths**, `256` samples and `6` results.
3. Click **Sampling Region**. When the crosshair appears, drag with the left mouse button to draw a small box over the highlight, for example `16 × 16` pixels. Release, check the green dashed outline and dimensions, then let the view settle. Watch the sampling progress. If the panel shows **Start Query**, click it. Press `Esc` while drawing to cancel.
4. Check the **Local Render** thumbnail to confirm the target, then compare each row’s contribution image and percentage. If the box contains two highlights, shrink or move it to inspect them separately.
5. Click **Add Object Path** or **Add Material Path** on the desired row. Return to the layer’s LPE editor and press `Home` to frame all nodes. New paths usually appear below existing nodes.

![Local query results showing two paths through a white card and a mirror, with glossy and diffuse scattering on the card](../figures/query-en.png)

*This panel illustration uses a CPU render of a different card with a mixed shader. Both rows start at the left light and reach the camera via the mirror. Glossy scattering on the card accounts for 60.59% and diffuse scattering for 39.41%. To reduce the concentrated highlight on the card, inspect the first row’s glossy path.*

## Sampling and ranking

| Control | Default | Use |
| --- | --- | --- |
| Query Visibility | Follows where you draw the box until manually set | Choose viewport or final render visibility for objects, collections and lighting. |
| Query Device | CPU | Ordinary queries can switch to GPU. LT automatically uses GPU and hides this control. |
| Query Samples | 256 | Camera sample budget per selected pixel, minimum `1`. Increase it if rankings keep changing. |
| Sampling Results | 6 | Show the top `1–10` paths. Displaying more rows leaves sampling quality unchanged. |
| Query Mode | Detailed Paths | Separate events or choose Total Light to group the same route. Changing modes resamples the region. |
| Event Detail | Compact | Shown for Detailed Paths. Choose Detailed for full event names. Ranking stays the same. |

### Read the percentages

Each row gives the path’s linear luminance in the box divided by **the sum of all classified positive luminance contributions**. Regular lighting and photons are first normalized by their own sample counts. The visible rows can add up to less than 100% when only the top results are shown. The percentage describes the selected region. It cannot tell you the light’s share of the entire frame.

**Detailed Paths** separates different reflection, transmission and diffuse events on the same route. You can add the two rows above independently. **Total Light** groups events by source and the ordered sequence of object instances and materials. Use this to find the main source first. A different object or an extra bounce still produces a separate route.

> [!NOTE]
> Queries take fresh samples. Rare paths that were never sampled are absent. The local preview excludes final compositor grading and display denoising. To check a weak path, increase Query Samples and verify it in an LPE render.

## Visibility and regions

| Selection made in | Viewport visibility | Render visibility |
| --- | --- | --- |
| 3D Viewport | Default. Uses that viewport’s hidden objects, local view, local collections, scene lights and world or studio environment. | Keeps the current framing and uses final render object and collection visibility and scene lighting. |
| Render Result | Uses the layer’s global viewport visibility and scene lighting. | Default. Queries the camera and layer corresponding to Render Result. |

- A viewport box stays in screen space. Orbiting or zooming restarts the query from the new view. Image Editor selections follow image pixels. With Render Region enabled, only the intersection is sampled. Redraw a box entirely outside the region.
- Above `1,024` pixels the panel warns about CPU cost. It still samples the whole selection. A `32 × 32` box already contains that many pixels. Use a smaller one for a narrow bright line.
- **Pause Query / Resume Query** preserves progress. When finished, click **Start Query** to sample again. **Clear Region** (`×`) removes the box and stops the query. The last published thumbnails, rankings and add-path buttons can remain. Results stopped early are marked **Unfinished**.

## Devices and caustics

**CPU.** A separate process uses a temporary copy of the scene. The first query saves and synchronizes the copy. Changing lights, materials or geometry can trigger another synchronization. Query sampling leaves your project render path and Deep File Output destinations for final rendering.

**GPU.** Ordinary queries first try to reuse a CUDA or OptiX rendered viewport matching the framing, resolution, optics and visibility. Eligible surface photons can participate. Check for CPU fallback if no session matches, initial GPU memory is insufficient, shutter motion sampling is required, or the scene uses incompatible features such as volumes, MNEE, shadow catchers, Deep or OSL. Closing the borrowed viewport preserves published results. Start again to select a device.

**Light Tracing (LT).** LT first looks for a matching viewport. Otherwise a separate process uses the first enabled CUDA or OptiX device. Viewport queries use the viewport light paths per round. A standalone Render Result query uses the final count. Each sample has one emission round. A smaller box reduces camera work while paths from the light still project over the full frame. LT queries require a GPU and do not replace volume queries.

## Work with a generated path

- **Object Path** targets specific objects. Choose it to isolate one lampshade when several share the same glass material.
- **Material Path** selects materials along the route. A pass can include other objects outside the selection that share the material. The box discovers a path and the expression evaluates across the full image.
- **Detailed Paths** sets ordinary events to Exact and light-side caustic interfaces to Exact Caustic Caster. Keep a separate node for each hit on the same object. Photon contributions can start at `Photon`. LT uses `Total Light`.
- **Total Light** mode keeps the default Standard match and uses the `Total Light` socket, or `Emission` for an emitting surface. See [Standard and Exact on the Object node](lpe.md#standard-and-exact-on-the-object-node) for an example with a transparent sheet.
- Adding a route creates a tree if needed and a separate output item. Rename the item and use `Ctrl Shift Left Click` to preview it. Set the output to **Always** for a resident viewport pass. Resolve warnings about read-only trees, missing sources or state budget limits before trying again.

**If the result differs from the image**, check the layer, frame and viewport studio lighting. Look for post-processing that created the highlight. For compositor glare, select the emitter or reflection that produced it.

[← Deep EXR](deep-exr.md) · [Contents](README.md) · [DLSS for viewport and final renders →](dlss.md)
