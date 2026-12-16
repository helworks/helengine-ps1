param(
    [string]$Sources,
    [switch]$Rerun,
    [switch]$DiskPreview,
    [ValidateRange(1,5000)][int]$Frames = 900,
    [ValidateRange(0,100000)][int]$Limit = 0
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'storage.ps1')
$project = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..\..')).Path
$builds = (Resolve-Path (Join-Path $project '..\builds\helengine-ps1')).Path
if (-not $Sources) { $Sources = Join-Path $builds 'gameplay-edit' }
$Sources = (Resolve-Path -LiteralPath $Sources).Path
$options = @('-3.11','-B', (Join-Path $PSScriptRoot 'gameplay_session.py'),
    '--profile','retail-dec15','--watch',$Sources,'--quick','--disc-only','--raw')
if ($Limit) { $options += @('--limit', "$Limit") }
if ($Rerun) {
    $bios = Join-Path $builds 'ps1-gpu-8000\firmware\scph5501.bin'
    $options += @('--rerun-firmware',$bios,'--frames',"$Frames")
    if (-not $DiskPreview) { $options += '--ram-preview' }
}
Push-Location -LiteralPath $project
try {
    & py @options
    if ($LASTEXITCODE -notin @(0,130)) { throw "PS1 watch failed ($LASTEXITCODE)" }
} finally {
    Pop-Location
}
