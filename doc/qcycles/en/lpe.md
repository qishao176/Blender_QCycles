# 02 Light Path Expressions (LPE)

[User Manual](README.md) / Light Path Expressions | **English** · [简体中文](../lpe.md)

**Editor** · LPE Node Editor | **Scope** · Active view layer | **Add nodes** · `Shift A`

Light Path Expressions isolate lighting contributions as render passes. In QCycles, connect nodes from the light source through the objects or materials in order, ending at an output. If the camera sees a lit white card in a rear-view mirror, read the path as **light → white card → mirror → camera**.

To change brightness and color as the viewport renders, go to [Real-time light editing](#real-time-light-editing). If all you know is which part of the frame needs attention, use [Contribution Query](contribution-query.md) to generate a path.

[Standard and Exact on the Object node](#standard-and-exact-on-the-object-node) · [Transparent probe exercise](#try-it-with-a-transparent-probe)

## Isolate photons from one light

Open [03a-glass.blend](../examples/03a-glass.blend) to inspect the finished nodes, or start with the [glass sphere on a floor](caustics.md#glass-sphere-on-a-floor) in **Photon** mode. The point light in this example is called `Key`.

1. Open the editor type menu at the top left of an area and choose **LPE Node Editor**. Check the active view layer and click **New** in the header, or use the existing tree. Unpin the editor if needed to follow the tree bound to this layer.
2. Press `Shift A` to add **Input → Light** and **Output → Output**. Select the `Key` light object in the Light node.
3. Drag **Photon** to the empty socket on Output. Select Output and name the new item `KeyPhoton` in the node’s item list in the `N` sidebar. Connect **Total Light** to the next empty socket and name it `KeyAll`.
4. Press `F12`. In the Image Editor, choose **Render Result** and the correct view layer, then select `LPE_KeyPhoton` and `LPE_KeyAll` in the pass menu. Both also appear on the compositor’s **Render Layers** node.

```text
Light (Key) ── Photon ──────────→ Output · KeyPhoton
            └─ Total Light ─────→ Output · KeyAll
```

With a black world, one light and no emissive surfaces, `LPE_KeyPhoton` should match `Caustics`. `LPE_KeyAll` includes both regular lighting and caustics. Disable denoising for the comparison. When you add more lights, `Caustics` also includes their caustics.

### Separate key, fill and rim lights

Create a Light node for each of three area lights. Connect each `Total Light` socket to a different input on one Output node. Name the items `Key`, `Fill` and `Rim`. Each reflection on the metal sphere on the right can now be traced to its light.

| Key · LPE_Key | Fill · LPE_Fill | Rim · LPE_Rim |
| --- | --- | --- |
| ![The warm key lights the left sphere and makes the left reflection](../figures/light-key.png) | ![The cool fill makes the reflection on the right](../figures/light-fill.png) | ![The rear light outlines the spheres and makes the top reflection](../figures/light-rim.png) |

*All three passes come from one eight-sample DLSS render with pass reconstruction enabled. Some grain remains in individual passes. [See the full image](dlss.md#passes-caustics-and-memory).*

> [!IMPORTANT]
> Select **Light Tracing (LT)** contributions with **Total Light** or **Caustics**. The **Photon** socket selects only contributions from the photon estimator. If it turns black after switching methods, check `Total Lighting → Caustics`.

## Select sources, surfaces and events

### Input nodes

| Node | Use |
| --- | --- |
| Total Lighting | Start from all lights, the world and emissive geometry. `Emission` collects emitting geometry and its indirect contribution. `Caustics` collects caustics from all sources. |
| Light | Select one or more light objects. Use `+` in the sidebar to add items, or drag lights from the Outliner. |
| World | Select the world lighting and background used in the render, including a view layer world override. |
| Object or Material | Connect the preceding step to `Light Path` and continue from a scattering socket. Object distinguishes objects that share a material. Material can select surfaces across several objects. Start directly from `Emission` for an emitting surface. |
| Collection | Connect `Lights` or `Objects` to the corresponding selection item to select a collection. Check its child collections and instances for other objects. |

Multiple items on one selection node list alternatives. To require a path to go through A and then B, connect two nodes in series. In the examples below, a dot introduces the output socket and an arrow leads to the next path input.

| Target | Connect from left to right |
| --- | --- |
| Lit card reflected in a mirror | `Light(Key).Total Light → Object(Card).Diffuse → Object(Mirror).Glossy → Output` |
| Emissive sign seen through glass | `Object(Sign).Emission → Material(Glass).Transmission → Output` |
| Caustics cast by one sphere onto the floor | `Light(Key).Total Light → Object(Sphere).Caustics → Object(Floor).Total Light → Output` |
| Shadow of one object on the ground under a particular light | `Light(Key).Total Light → Object(Blocker).Shadow → Object(Ground).Total Light → Output` |
| Grayscale coverage of a reflected character | `Object(Character).Total Light → Object(Mirror).Glossy → Path Mask → Output` |

### Sockets and matching

- **Total Light** keeps all lighting that meets the upstream conditions. **Diffuse**, **SSS**, **Glossy**, **Transmission**, **Transparent** and **Volume** select diffuse, subsurface, glossy, refracted, straight-through transparent and volume events. Component sockets on a source select interactions on the light side. Use **Event** to test the entire path.
- **Caustics** on Object or Material selects a casting interface. Output it directly for all receivers, or continue to a receiver. Use a detailed contribution query to match the entrance and exit interfaces of glass separately.
- **Shadow** requires a preceding light or world and a following receiver. The receiver's **Total Light** gives RGB visibility for direct light affected by the selected casters. Its **Mask** gives shadow strength, equal to one minus the average of the three visibility channels.
- On ordinary paths, **Mask** and **Path Mask** output floating-point coverage, including influence seen in a mirror or through glass. A darker material need not have lower coverage. Keep a separate ID pass if you need object IDs.

### Extracting transparent shadows

Enable **Transparent Shadows** on the casting material. Use **Transparent BSDF** color or **Principled BSDF** Alpha to control straight-through transmission. For multiple layers, check the Cycles transparent bounce limit. Entering and leaving a closed mesh count as separate crossings. Use **Caustics** for light focused by refraction through glass.

LPE evaluates the same direct light sample with and without the selected objects or materials casting shadows. All other casters remain in the reference. Each channel reports actual light divided by reference light, clamped to the range from 0 to 1. A channel returns 1 when another object already blocks all reference light. The reference contributes only to the selected shadow passes and adds no light to Combined or light groups.

Each matching shadow rule needs its own reference ray. Select several casters in a single node if you only need their joint shadow. For a constant background, World or Total Lighting shadows can enable explicit environment sampling, which may change the noise pattern at finite sample counts. Setting World sampling to **None** disables World shadow extraction.

### Standard and Exact on the Object node

**Location** · LPE Node Editor → Object node → Route Match. The Material node has the same options.

Imagine looking at a floor through a clear sheet. **Use Standard to collect the light on the floor. Use Exact to separate a direct view from a view through the sheet.** To keep the view through the sheet with Exact, include the sheet in the path. Route Match changes which contributions enter the pass. Scene lighting, sample count and rendering precision stay the same.

| Route Match | How the Object node matches this step | When to use it |
| --- | --- | --- |
| Standard (default) | Checks the object and the selected output socket. Sockets such as `Total Light` and `Diffuse` allow an extra straight-through `Transparent` event to be skipped. | Collect floor lighting through a transparent probe or build a general selection by hand. |
| Exact | The selected object must occur at this position and the event must match the socket. An extra transparent hit here needs its own node. | Separate direct views from views through the sheet or reproduce a detailed [Contribution Query](contribution-query.md#work-with-a-generated-path) result. |
| Exact Caustic Caster | Matches one light-side interaction that casts a caustic. | Distinguish entry, internal reflection and exit in order. One piece of glass can require several nodes. Use ordinary Exact for the receiver and a camera-side mirror. |

**How does the socket affect the match?** The socket selects the event type. Route Match controls how this node matches its step. Other nodes keep their own settings. With Exact, `Total Light` still accepts several event types. Use `Diffuse` for diffuse scattering alone or `Transparent` to require a straight-through hit.

**Why do the results look the same?** Both modes can match a direct view of the floor. If the camera sees the floor in a mirror, both modes need the mirror reflection in the path. Standard can skip a straight-through transparent hit. It cannot freely skip reflection or refraction.

#### Try it with a transparent probe

Open a fresh copy of [03b-photon-probe.blend](../examples/03b-photon-probe.blend). Switch to **Light Paths** and press `Home` over the LPE Node Editor. Edit only the branch feeding the `Floor` input on Output. Leave the Light node on Standard and keep the existing `Probe` branch.

1. **Change only Route Match.** Press `F12` and select `LPE_Floor` in the Render Result pass menu. Find the bright spot. Press `Esc` and change Route Match on the `Floor` Object node from Standard to Exact. Render again and check the same pass. The spot disappears.
2. **Add the missing sheet.** Press `Esc` to return. In the LPE Node Editor, press `Shift A` and choose **Input → Object**. Place the new node in empty space, pick `Probe` and set Route Match to Exact. Drag from **Total Light** on `Floor` to **Light Path** on the new node.
3. **Reconnect the floor pass.** Drag **Transparent** on the new node to the `Floor` input on Output, replacing the previous link. Press `F12`. The spot returns in `LPE_Floor`. The ray goes straight through the sheet, so the **Transmission** socket would miss it.

![Arrows point to Route Match on Floor and the new Probe node, then to the Transparent socket feeding the Floor output.](../figures/route-match-en.png)

*The finished floor branch. Follow the light from the floor through the probe to the camera. The separate `LPE_Probe` branch is omitted here for clarity. You can leave it connected.*

| Standard · Floor only | Exact · Floor only | Exact · Floor → Probe via Transparent |
| --- | --- | --- |
| ![The bright spot is visible on the floor.](../figures/route-standard.png) | ![The spot disappears when the transparent event is missing.](../figures/route-exact.png) | ![The spot returns when the path includes the transparent event.](../figures/route-transparent.png) |

*Three paths from one CPU render with 32 samples and denoising off. The middle pass still contains faint light from parts of the floor seen directly around the sheet. The first and last passes show the same bright spot but select different sets of paths.*

### Event

Add **Utilities → Event**. Leave the path input empty to start from every source. The default is **Path Event Count** with **Exact Count** set to `1`.

| Mode | Conditions and example |
| --- | --- |
| Path Event Count | Choose `Glossy` and **At Least Once** to allow other events in between. Choose **Exact Count** and enter `0` to exclude glossy events. Chain Event nodes to impose several conditions on one path. |
| Scattering to Camera | After the last selected object or material, every remaining scattering event must match. Choose `Glossy` and **Require Further Scattering** to keep reflections of the floor and exclude direct views. The default **Allow Direct View** also includes paths with no further scattering. |

**Where counting ends.** Regular lighting and caustics sockets count from light to camera. From `Photon`, counting stops at the photon record and includes the receiver. A photon lands on a diffuse floor, then its light reaches the camera via a diffuse wall. The path has one diffuse event in the `Photon` range and two in the full `Total Lighting.Caustics` path.

### Merging and repeating paths

**Merge Paths** defaults to **Path Union**, which counts overlapping contributions once. Combining the same light’s `Total Light` and `Photon` gives its total contribution. **Add Contributions** adds the overlapping photons again, which can be useful to boost a component.

**Repeat Zone** evaluates its connections for the specified number of iterations. To accumulate the results, explicitly connect the previous iteration to an addition operation in the zone. Check a complex branch with one iteration before increasing the count.

## Preview passes

New Output nodes default to **Render Only**. Set an Output to **Always** to keep its passes available in interactive rendering. Use separate Output nodes for frequent previews and final-only passes. An empty socket adopts the type of the color or value connected to it. Give each output item a unique name in the tree.

1. Open the LPE editor beside a rendered viewport. `Ctrl Shift Left Click` a node to connect **LPE Viewer**. Repeat to cycle through sockets. Viewer **Denoise** defaults to off.
2. Switching between already sampled resident passes or cached Light Edit inputs can keep accumulation running. Previewing a previously unsampled path may restart sampling. Connect deliverable passes to Output.

## Real-time light editing

**Location** · LPE Node Editor → `Shift A` → Color → Light Override, then `Shift A` → Output → Light Edit

**Preview** · 3D Viewport → Rendered → `Combined`

**Light Edit** lets you adjust a light while the viewport accumulates samples. You can dim a warm key by one stop while keeping a cool fill and rim light in place. The edits also affect final renders for the active view layer. The source light retains its values until you click **Apply**.

### Dim the key by one stop

Open the [three-light studio](../examples/02-live-lighting.blend), switch to the **Light Paths** workspace and press `Home` over the node editor. The nodes are already connected. Point at the node labeled `Key - try Exposure -1` and scroll up to zoom in.

![Set Exposure to -1 on Light Override, watch the left ball darken, then restore 0 and click the color swatch.](../figures/lesson-02-en.png)

*02 · Press `Z` in the 3D Viewport and choose Rendered. The screenshot shows the starting light. Double-click `0.000` at arrow 1, type `-1` and press Enter. Once the left ball darkens, restore `0` and try the swatch at arrow 3. Leave Apply untouched while experimenting.*

To build the setup yourself, select a light object in **Input → Light** and connect **Total Light** to the edit chain. Connect the corresponding Light Edit output to Output if you want an isolated pass.

```text
Light (Key)  → Total Light → Light Override → Light Edit · Key → Output · Key
Light (Fill) → Total Light ───────────────────────────────────→ Output · Fill
Light (Rim)  → Total Light ───────────────────────────────────→ Output · Rim
```

1. In the adjacent 3D Viewport, press `Z` and choose **Rendered**. Hold the view still on `Combined` until you see the three reflections.
2. On **Light Override**, change **Exposure** from `0` to `-1`. Watch the warm light on the left and its reflection on the metal sphere. The key’s linear contribution drops by half. Fill and Rim keep their settings.
3. Restore exposure to `0` and try a color change. Select the override and press `M` to mute it, then press again to restore it. To control more lights independently, give each its own chain and use separate inputs on the same Light Edit node.
4. `Ctrl Shift Left Click` to preview the edited path, then return to `Combined` to judge the balance. Press `F12` and check `LPE_Key`, `LPE_Fill` and `LPE_Rim`. Inspect the original values in the light’s data properties.

| Original key | Key exposure −1 | Exposure restored, color changed |
| --- | --- | --- |
| ![A warm key lights the left sphere and reflects on the left of the metal sphere](../figures/edit-original.png) | ![The left sphere and floor darken while the cool fill remains visible](../figures/edit-half.png) | ![A mint green key changes the left reflection and the color on the floor](../figures/edit-tint.png) |

*Combined renders from the three-light studio. CPU, 456 × 256, 96 samples. Only the key override changes. The right image uses linear RGB `(0.38, 1, 0.66)` for the key. Watch the floor and left sphere, as the brightest part of the metal reflection can still appear almost white.*

| Node | Controls |
| --- | --- |
| Light Override | Set power, exposure, color and optional color temperature. Check all values when replacing a light’s settings to avoid changing several at once. |
| Hue Saturation Value / Hue Saturation Lightness | Adjust hue, saturation and value or lightness in HSV or HSL space. These nodes can follow an override. |
| Brightness Contrast | Adjust the brightness and contrast of the light color. Operations run in connection order. |
| Light Edit | Accepts the edit chains. Each input has a corresponding output and its own **Apply** button. Output is optional when you only want to edit lights. |

### Cache, final rendering and Apply

- **Immediate feedback.** As long as the view and light paths stay the same, the viewport can update the display from cached contributions and continue accumulating samples. Allow time for fresh sampling after changing light position, shape, occlusion or connections that require new paths. For [DLSS preview](dlss.md#viewport-preview), enable **Progressive Accumulation** to reuse samples.
- **Keep an editable setup.** Save the file with the chain active. Final rendering samples the edited light parameters. You can keyframe power and color on Light Override. Render again to check a change against a completed Render Result.
- **Write to the source.** Wait for any final render to finish. Select the view layer bound to this tree and click **Apply** beside the desired Light Edit input. Applied operations are muted to avoid applying them twice. Make shared light data single-user first. Linked data needs an editable library override. Save a copy first if you need the original values.

> [!NOTE]
> Light Edit changes how the source lights the scene. To change just one reflection on a wall, isolate it with an object or material path and adjust that pass in the compositor.

### Troubleshoot light edits

- **Connection error.** Start with a Light node that selects an actual light. Route color operations through Light Edit before Output. Check for conflicting edits to the same light.
- **Missing color after recoloring a saturated light.** A `near-zero channel` warning means the cache lacks information in one of the original light’s color channels. Check a fresh `F12` render.
- **Highlights differ from the final render.** The message `IPR edits use clamped samples` means a direct or indirect clamp affected the cache. In a copy of the scene, temporarily set both clamps to `0` to compare.

## Light groups and output checks

For simple grouping by light, create groups in **View Layer Properties → Passes → Light Groups** and assign the group names to your lights. Select a group, expand **Light Pass AOVs**, then select combined, direct and indirect components for diffuse, glossy, transmission, subsurface and volume lighting, or choose **All**. **Photon** is separate. Each group has its own settings. For group `Key`, the total is `Combined_Key` and its photon pass is `lg_Key_Photon`. Both can coexist with a manually named `LPE_Key`.

- **Missing pass.** Check the tree binding and the connections to Output. Pass names use `LPE_` followed by the output item name. Renaming the node label leaves pass names unchanged.
- **Red warning.** Open **N sidebar → LPE → State Budget**. Resolve invalid connections and duplicate names first. Each matching stage allows up to 64 states. One pass may require several.
- **Too many states.** Reduce repeat counts, duplicate selections and resident branches. Preview and final budgets appear separately. Separate photon stages and LT calculated before or after scene sampling can have distinct budgets. Check the panel for interleaved sampling and Deep. `2+` indicates a known lower bound. A range indicates unresolved matches.
- **Compositing.** Use multilayer EXR for flat passes. For lighting separated by depth, see [supported Deep EXR passes](deep-exr.md#supported-passes). Test a simple linear lighting path first.

[← Cycles fixes](cycles-fixes.md) · [Contents](README.md) · [Caustics and shader nodes →](caustics.md)
