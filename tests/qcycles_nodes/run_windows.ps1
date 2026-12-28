# SPDX-License-Identifier: GPL-2.0-or-later
# Run after installation and build_packages.py. Never modify the user's profile.
param([string]$Blender, [int]$Threads = 4, [switch]$Stress, [switch]$Workbench, [switch]$ImageOnly, [switch]$GPU,
      [switch]$HostGPUFaults, [switch]$CudaHeap, [switch]$UHD, [switch]$Layers, [switch]$LayersHD,
      [switch]$LayersUHD, [switch]$Chains, [switch]$Schema, [switch]$Cycles,
      [ValidateSet("CUDA", "OPTIX", "HIP", "ONEAPI")][string]$CyclesGPU,
      [ValidateSet("opengl", "vulkan")][string]$CompositorBackend)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path "$PSScriptRoot/../..").Path
if (!$Blender) { $Blender = "$root/build/install/blender.exe" }
$out = "$root/build/qx"
$modes = @("denied", "trust-scripts", "test", "helpers", "frame", "mesh-frame", "bench", "schema", "private", "zones", "simulation", "preview", "image")
if ($ImageOnly) { $modes = @("image") }
$modes += "layers"
if ($GPU) { $modes += @("gpu", "layers-gpu") }
if ($GPU -and !$ImageOnly) { $modes += "schema-gpu" }
if ($Chains) {
    $modes = @("chains")
    if ($GPU) { $modes += "chains-gpu" }
}
if ($Schema) {
    $modes = @("schema")
    if ($GPU) { $modes += "schema-gpu" }
}
if ($Layers) {
    $modes = @("layers")
    if ($GPU) { $modes += "layers-gpu" }
}
if ($LayersHD -or $LayersUHD) {
    $modes = @("layers-hd")
    if ($GPU) { $modes += "layers-hd-gpu" }
}
if ($Cycles -or $CyclesGPU) { $modes = @("mesh-cycles") }
if ($Stress) { $modes += "stress" }
if ($UHD) {
    $modes = @("uhd")
    if ($GPU) { $modes += "uhd-gpu" }
}
if ($HostGPUFaults -or $CudaHeap) { $modes = @("gpu-memory") }
if ($HostGPUFaults) { $modes += @("layers", "layers-gpu", "schema-gpu") }
foreach ($mode in $modes) {
    $dir = "$out/run-" + [guid]::NewGuid().ToString("N")
    New-Item -ItemType Directory -Path $dir | Out-Null
    $env:BLENDER_USER_RESOURCES = $dir
    $env:BLENDER_USER_CONFIG = "$dir/config"
    $env:BLENDER_USER_EXTENSIONS = "$dir/extensions"
    $env:BLENDER_USER_SCRIPTS = "$dir/scripts"
    $env:BLENDER_USER_DATAFILES = "$dir/datafiles"
    $env:TEMP = $dir
    $env:TMP = $dir
    $env:TMPDIR = $dir
    $env:PYTHONDONTWRITEBYTECODE = "1"
    $trust = if ($mode -eq "denied") { "--disable-autoexec" } else { "--enable-autoexec" }
    $options = @("--$mode")
    if ($mode -eq "trust-scripts") { $options = @("--denied") }
    if ($mode.EndsWith("-gpu")) { $options = @(("--" + $mode.Substring(0, $mode.Length - 4)), "--gpu") }
    if ($mode -eq "mesh-cycles" -and $CyclesGPU) { $options += @("--mesh-cycles-gpu", $CyclesGPU) }
    if ($HostGPUFaults) { $options += "--host-faults" }
    if ($CudaHeap) { $options += "--cuda-heap" }
    if ($LayersUHD) { $options += "--full-uhd" }
    if ($Workbench) { $options += "--workbench" }
    $backend = @()
    if ($CompositorBackend -and $mode -like "*gpu*") {
        $backend = @("--gpu-backend", $CompositorBackend, "--debug-gpu-backend-no-fallback")
    }
    & $Blender -b --factory-startup @backend -t $Threads $trust --python-exit-code 1 --python "$PSScriptRoot/test_windows.py" -- @options *> "$out/$mode.log"
    if ($LASTEXITCODE) {
        Get-Content "$out/$mode.log" -Tail 17
        throw "$mode failed"
    }
    Select-String -Path "$out/$mode.log" -Pattern "QX .*PASS|QX 100k|QX handles" | ForEach-Object { $_.Line }
    if ($mode -eq "denied") {
        foreach ($restart in "trust-off", "trust-on") {
            & $Blender -b -t $Threads --disable-autoexec --python-exit-code 1 --python "$PSScriptRoot/test_windows.py" -- "--$restart" *> "$out/$restart.log"
            if ($LASTEXITCODE) {
                Get-Content "$out/$restart.log" -Tail 17
                throw "$restart failed"
            }
            Select-String -Path "$out/$restart.log" -Pattern "QX .*PASS" | ForEach-Object { $_.Line }
        }
    }
}
