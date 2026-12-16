# SPDX-License-Identifier: Apache-2.0
# Run on an already built workspace installation. Only the compat outputs are regenerated.
param([string[]]$Cases = @('links','links_fg','area','gain','gain_fg','controls',
                           'events','events_fg','events_photon','events_photon_fg',
                           'events_flux','events_photon_flux','events_mirror','events_photon_mirror',
                           'finite_rough','regression'),
      [switch]$Prewarm)
$ErrorActionPreference = 'Stop'
$workspace = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
$base = Join-Path $workspace 'build/validation/sparse_vc'
$logs = Join-Path $workspace 'build/logs'
$blender = Join-Path $workspace 'build/bin/Release/blender.exe'
$common = @('-b','--factory-startup','--disable-autoexec','-t','4','--python-exit-code','1',
            '--debug-cycles','--log','cycles','--log-level','debug')
$settings = @{
    CYCLES_CACHE_PATH = "$base/cache/cycles"
    CUDA_CACHE_PATH = "$base/cache/cuda"
    OPTIX_CACHE_PATH = "$base/cache/optix"
    BLENDER_USER_EXTENSIONS = "$base/cache/extensions"
    QCYCLES_LT_FG = 'gather'
    CYCLES_PHOTON_TEST_DEVICES = $null
}
$old = @{}
$failed = @()
try {
    foreach ($key in $settings.Keys) {
        $old[$key] = [Environment]::GetEnvironmentVariable($key)
        [Environment]::SetEnvironmentVariable($key, $settings[$key])
    }
    if ($Prewarm) {
        $log = Join-Path $logs 'lt_compat_prewarm.log'
        & $blender @common --python-expr "import bpy; assert 'FINISHED' in bpy.ops.cycles.prewarm_optix_cache(cpu_threads=8)" *> $log
        if ($LASTEXITCODE) { throw "Prewarm failed, see $log" }
    }
    foreach ($test in $Cases) {
        if ($test -notmatch '^(links|gain)(_fg)?$|^events(_photon)?(_fg|_flux|_mirror)?$|^(area|controls|regression|finite_rough)$') {
            throw "Unknown test $test"
        }
        $log = Join-Path $logs "lt_compat_$test.log"
        $scene = @()
        if ($test -eq 'regression') { $scene = @("$base/light_tracing/LightTracing_Suzanne.blend") }
        Write-Output "Running $test"
        & $blender @common @scene --python "$PSScriptRoot/lt_fg_compat.py" -- $test *> $log
        if ($LASTEXITCODE) {
            $failed += $test
            Get-Content -LiteralPath $log -Tail 12
        }
        else { Select-String -Path $log -Pattern '^DONE' | ForEach-Object { $_.Line } }
    }
    if ($failed.Count) { throw "Compatibility failures in $failed" }
    if (!$PSBoundParameters.ContainsKey('Cases')) {
        & $blender @common --python "$PSScriptRoot/lt_fg_compat_report.py" *> (Join-Path $logs 'lt_compat_report.log')
        if ($LASTEXITCODE) { throw 'Failed to build the compatibility report' }
    }
}
finally {
    foreach ($key in $old.Keys) { [Environment]::SetEnvironmentVariable($key, $old[$key]) }
}
