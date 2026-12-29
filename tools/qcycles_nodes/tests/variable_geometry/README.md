# Variable geometry protocol tests

Run from this folder on Windows x64 with a matching QCycles Blender and an x64 Visual Studio developer prompt.

```bat
python -B run.py ..\..\..\..\build\prod\install\blender.exe %TEMP%\qx-variable
```

Outside a developer prompt, add `--vsdevcmd "%ProgramFiles%\Microsoft Visual Studio\2022\Professional\Common7\Tools\VsDevCmd.bat"`. To run one suite, add `--suite valid`, `--suite invalid`, `--suite inputs`, `--suite transaction`, `--suite stress`, `--suite lifecycle`, `--suite native_io`, `--suite controls`, `--suite grids`, `--suite references`, `--suite components` or `--suite packed`. Use Python 3.10 or later with assertions enabled.

The harness builds a dedicated worker from this checkout, creates a temporary ZIP, installs it through Blender's Extension operator, runs a native geometry modifier, and removes the profile and ZIP on exit. The process starts offline with factory preferences and file scripts disabled. Do not distribute the fault fixture as a production package. Expected failures print Blender warnings. A complete run ends with `PASS variable geometry all`.

- **Valid outputs** cover empty meshes and point clouds, loose vertices, triangles, typed columns on four domains, signed negative IDs including −1, native integer and boolean controls, warning propagation and subsequent normal output.
- **Rejected outputs** cover counts, budgets, both replies' metadata, mapped sentinel changes, face offsets, edges, corners, edge associations, non-finite values and booleans. Each rejection must retain the original mesh and sentinel attribute. A synchronization-only Windows handle must signal process exit and the status PID must clear. A fresh normal evaluation must succeed with a new worker generation. OOM cases report CPU/GPU status codes without allocating to exhaustion. The fixture exercises controlled process exits and a CRT abort in the worker. Timeout and cancellation interrupt a sleeping worker. The 64-byte sentinel tests only touch the mapped trailer.
- **Input validation** requires rejection before IPC for absent, wrong-domain, wrong-type and non-finite attributes. This checks the host request counter, existing worker identity and a successful correction.
- **Transactions** feed a native simulation zone into a second variable geometry node. Animated failures on alternating frames must leave the previous simulation state intact. The next successful frame advances by one native clamped delta. The test checks repeated evaluation, backwards reads, and the native reset on returning to the start of a gapped history.
- **Scale** runs a writer and a reader in sequence within one package process. It grows from 1,000 to 1,000,000 points, then shrinks to zero and three. The mesh has one triangle plus loose vertices. The reader checks all input positions, IDs and velocities. Python samples the final result. Timings include native modifier evaluation, CPU transport, validation, and point-cloud conversion where applicable. They exclude Python sampling and do not measure dense polygon rendering or GPU performance.
- **Lifecycle** runs a mesh writer, a point-cloud writer, and a native simulation step. Each is followed by a reader. Read-only scrubbing includes 6 → 3 → 2 → 5 → 4. Explicit object updates test repeated same-frame evaluation separately because edits invalidate later simulation history. A live object controls the stateless transform or scales the actual zone delta. Current-frame edits have to replace the candidate and invalidate the following frames. A resize and driver edit are undone and redone three times per graph through Blender's own operators, reacquiring all object references after each restore.
- **Native components** keeps the curve or instance branch in Blender. An ordered POINTS operation receives the control positions, a signed integer key and a displacement, then returns positions and keys. The test checks the IPC byte counts, actual geometry, duplicate-key rollback, recovery, and save/reopen. See the example below.
- **Packed render** saves a four-frame scene with three objects. One uses an ordinary node followed by Bake. One bakes the native simulation output. The third uses a native zone and a downstream reader, with only its final Bake selected for packing. The test reopens with a freshly enabled package, then again after disabling it and revoking node trust in the temporary profile. Both passes read stored attributes backwards and render Cycles CPU with motion blur. It checks all three alpha silhouettes in every PNG using coverage and horizontal centroid, and requires zero worker requests and no worker process. Run this suite last because it disables the test package.

The package budget is 248 MiB including host estimates. The staging pool is 256 MiB and the worker job limit is 128 MiB. Windows reports separate lifetime peak working sets for Blender and its live worker. The suite adds those peaks conservatively, checks for a total below 950 MiB, and stops scaling if the host peak reaches 760 MiB. These checks measure resident memory. Device memory and system commit are outside this test.

## Native reference routing

Run `--suite references` to pass two Combine Bundle values and a Closure Zone through an external selector. A native Separate Bundle supplies the chosen value to Evaluate Closure. The evaluated result translates a mesh. Checks cover selection, edit invalidation, save/reopen, null inputs, invalid references, recovery and rejection of private ticket links in both directions.

The fixture uses `native_references_v1`. Public `NodeSocketBundle` and `NodeSocketClosure` sockets use `SINGLE` without a default. A `NodeSocketBundle` with both `private_type` and `version` remains a separate private resource. The worker receives one signed Int32 per reference, containing the 1-based input ordinal among all declared ports or zero for null. It may return zero or an ordinal it received for the same public type in this evaluation. Bundle members, captured values and closure execution stay in Blender. No persistent identity or lazy evaluation of the selector's inputs is implied.

## Native curve and instance I/O

Run `--suite native_io` for the variable-size `CURVES` and `INSTANCES` protocol. The temporary ZIP installs four test nodes. A mesh vertex input produces a cyclic Poly spline and an open Catmull-Rom spline. A second worker operation reads the curves from a mixed geometry set and returns a point cloud with the radius added to Z. The test checks the offsets, spline types, radii, cyclic flags and resulting coordinates. Run `--suite controls` for mixed Bézier/NURBS creation, custom knots, a second worker read/write, evaluated Curve to Points and malformed candidates. Run `--suite grids` for native Grid to Points comparisons on voxels and compressed tiles. Run `--suite references` for native bundle selection and downstream closure evaluation.

The instance writer creates two transforms referencing the input geometry. Another operation reads the instance component and reverses the order while changing Z. The test checks matrix shear, signed 32-bit IDs, reference indices and native Realize Instances as a separate downstream node. A second graph uses two Object Info references. It compares each reordered instance with the native input before and after saving and reopening the scene.

Each writer also emits an empty candidate and five invalid candidates. Invalid counts, references, transforms, offsets, radii, spline types and booleans must roll back the modifier and retire the worker. A subsequent valid evaluation must recover. The fixtures use synthetic data and stay in the isolated test profile.

## Native curve and instance reference

Run the component suite separately to keep two optional example files. Use a new destination.

```bat
python -B run.py ..\..\..\..\build\prod\install\blender.exe %TEMP%\qx-variable --suite components --example %TEMP%\qx-components
```

Open **Native Components.blend** to inspect the equivalent Geometry Nodes graphs without the test extension. Select **Bezier Controls** or **Sparse Instances** and change **Gain** in the modifier. The native reference replaces just the worker operation with a displacement on the same point cloud. **Worker Components.blend** records the actual regression graphs. Its temporary package is available during the automated test only. Re-run the suite to execute it. Neither example contains an executable or requires file scripts.

- **Curves** use Domain Size and Sample Index on the control-point domain. An open spline with four FREE points and a cyclic spline with three AUTO points share one data-block. The test compares positions, offsets, handles, types, radii and tilt against direct Set Position under three displacements and an upstream edit. Set Position translates free handles and recalculates automatic handles. No evaluated resampling or spline reconstruction occurs.
- **Instances** keep two source object references in the original branch. Instances to Points selects origins using the `active` boolean. Accumulate Field on the instance domain gives the zero-based rank of each selected row via Trailing. Sample Index reads the returned position and key at that rank. A matching integer key and the original selection gate Set Position. The test checks all five transforms including non-orthogonal axes, unselected rows, reference handles, and the absence of a realized mesh. A selection of two uses 348 request bytes and 56 reply bytes. Empty selection still sends the 292-byte header and gain, with a 24-byte shape reply.
- **Contract** requires one output in the same order per input, with unique keys among selected rows. The worker rejects duplicates before any write. It is capped at 100,000 rows for this test. The point index is local to one evaluation. Across topology changes a persistent tool needs its own stable identifiers. Keys are compared as 32-bit integers, including negative IDs and values over 2²⁴. A key mismatch skips that row and does not implement reordering.
- **Limits** cover top-level translation and topology-preserving control edits only. These checks do not address persistent edits to evaluated data, new splines, new references, nested traversal, independent handle edits or identity across a bake. No Blender object handles or matrices enter the worker.

## Additional developer checks

`--suite grids` includes creation of Float, Vector, Int and Bool grids and named Volume geometry from scalar parameters alone. The native consumer reads back positions and values. The fixture covers empty and changing counts, invalid indices, duplicates and sparse branch budget rejection. `--suite valid` switches visible inputs and verifies that connected sockets, IDs and values survive. For session-only failure recording, use the separate opt-in [capture suite](../../replay/README.md).
