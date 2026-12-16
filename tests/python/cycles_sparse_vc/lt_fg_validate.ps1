# SPDX-License-Identifier: Apache-2.0
# Default is offline. -RenderMissing reuses complete captures after checking their settings.
param([switch]$RenderMissing, [string[]]$Cases)
$ErrorActionPreference = 'Stop'
$workspace = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
$base = Join-Path $workspace 'build/validation/sparse_vc'
$output = Join-Path $base 'fg_plus/validation'
$logs = Join-Path $workspace 'build/logs'
$blender = Join-Path $workspace 'build/bin/Release/blender.exe'
$scene = Join-Path $base 'light_tracing/LightTracing_Suzanne.blend'
$groups = @('multi','multi_split','motion','camera','ref16','shutter_audit','pglass',
            'plates_motion','plates_photon','plates','plates_radius','plates_extra',
            'plates_check','glass_check','pglass_extra','proof_lt','proof_photon','plates_proof')
foreach ($item in $Cases) {
    if ($item -notin $groups) { throw "Unknown test group $item" }
}
if ($Cases -and !$RenderMissing) { throw 'Use -RenderMissing with -Cases' }
$settings = @{
    CYCLES_CACHE_PATH = "$base/cache/cycles"
    CUDA_CACHE_PATH = "$base/cache/cuda"
    OPTIX_CACHE_PATH = "$base/cache/optix"
    BLENDER_USER_EXTENSIONS = "$base/cache/extensions"
    QCYCLES_LT_FG = 'gather'
    CYCLES_PHOTON_TEST_DEVICES = $null
}
$old = @{}
$common = @('-b','--factory-startup','--disable-autoexec','-t','4','--python-exit-code','1',
            '--debug-cycles','--log','cycles','--log-level','debug',$scene)
function Invoke-CausticsCheck([string]$GroupName, [string[]]$ScriptOptions) {
    $log = Join-Path $logs "lt_verify_$GroupName.log"
    if (Test-Path -LiteralPath $log) {
        $log = Join-Path $logs "lt_verify_$GroupName.recheck.log"
    }
    Write-Output "$GroupName  $log"
    & $blender @common @ScriptOptions *> $log
    if ($LASTEXITCODE) {
        Get-Content -LiteralPath $log -Tail 15
        throw "Blender failed in $GroupName"
    }
}
try {
    foreach ($name in $settings.Keys) {
        $old[$name] = [Environment]::GetEnvironmentVariable($name)
        [Environment]::SetEnvironmentVariable($name, $settings[$name])
    }
    if ($RenderMissing) {
        foreach ($group in $groups) {
            if ($Cases -and $group -notin $Cases) { continue }
            Invoke-CausticsCheck $group @('--python', "$PSScriptRoot/lt_fg_validation.py",'--',$group)
        }
    }
    Invoke-CausticsCheck 'report' @('--python', "$PSScriptRoot/lt_fg_verify_report.py")
    Write-Output "$output/compare.html"
}
finally {
    foreach ($name in $old.Keys) { [Environment]::SetEnvironmentVariable($name, $old[$name]) }
}
