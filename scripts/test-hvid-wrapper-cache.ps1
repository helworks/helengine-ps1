# Exercise the real staging, fingerprint, result and lease paths without a toolchain.
param(
    [Parameter(Mandatory = $true)][string] $WorkRoot,
    [Parameter(Mandatory = $true)][string] $Fixture
)
$ErrorActionPreference = 'Stop'
$base = (Resolve-Path -LiteralPath $WorkRoot).Path
$case = [IO.Directory]::CreateDirectory((Join-Path $base 'hvid-wrapper-cache')).FullName
foreach ($name in @('repo/scripts','repo/patches/nugget','gen/runtime','assets','videos','helengine/tools/helvideo')) {
    [void][IO.Directory]::CreateDirectory((Join-Path $case $name))
}
$fake = @'
function Get-GitRevision { param($RepositoryPath) return 'a' * 40 }
function git { $global:LASTEXITCODE = 0 }
function Confirm-PinnedSdkPatch { param($SdkRoot,$PatchPath,$StateRoot) return 'test-patch' }
function Invoke-CapturedProcess {
    param($FilePath,$ArgumentList,$WorkingDirectory,$StdoutPath,$StderrPath)
    if ($FilePath -ne 'docker' -or $ArgumentList -notcontains '/work/scripts/build-scene-modules.py') { throw 'Unexpected command.' }
    [IO.File]::AppendAllText((Join-Path $WorkingDirectory 'calls.txt'), 'x')
    $present = Test-Path -LiteralPath (Join-Path $WorkingDirectory 'hvid-input/TEST.hvid')
    if (($ArgumentList -contains '--hvid-root') -ne $present) { throw 'HVID switch differs from inputs.' }
    $out = [IO.Directory]::CreateDirectory((Join-Path $WorkingDirectory 'out')).FullName
    foreach ($ext in @('bin','cue','elf','map','ps-exe','json')) {
        [IO.File]::WriteAllText((Join-Path $out "helengine_ps1.$ext"), 'fixture-' + $ext)
    }
    [IO.File]::WriteAllText((Join-Path $out 'scene-modules-receipt.json'), '{"passed":true,"externalHvid":{"schemaVersion":1,"files":[]}}')
    return @{ExitCode=0; StdoutPath=$StdoutPath; StderrPath=$StderrPath}
}
'@
$wrapper = Join-Path $case 'repo/scripts/build.ps1'
$text = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'build.ps1'))
$marker = '$runLease = $cacheLease = $null'
if (!$text.Contains($marker)) { throw 'Wrapper setup changed.' }
[IO.File]::WriteAllText($wrapper, $text.Replace($marker, $fake + [Environment]::NewLine + $marker))
[IO.File]::Copy((Join-Path $PSScriptRoot 'native-object-cache.ps1'), (Join-Path $case 'repo/scripts/native-object-cache.ps1'), $true)
function Write-Fixture([string]$Path, [string]$Text) { [IO.File]::WriteAllText((Join-Path $case $Path),$Text) }
$revision = 'a' * 40
$lock = @{sdk=@{commit=$revision;submodules=@{}};math=@{commit=$revision};image=@{reference='fixture@sha256:' + ('a' * 64)}}
Write-Fixture 'repo/toolchain.lock.json' ($lock | ConvertTo-Json -Depth 5)
Write-Fixture 'repo/Makefile' 'fixture'
Write-Fixture 'repo/patches/nugget/0001-frame-completion.patch' 'fixture'
foreach ($path in @('Core.hpp','Core.cpp','helengine_core_unity.cpp','ps1_runtime_scene_catalog.cpp','runtime/feature_config.hpp')) {
    Write-Fixture "gen/$path" 'old'
}
Write-Fixture 'gen/helcpp_config.hpp' (@('#define HE_CPP_PLATFORM_PS1 1','#define HE_CPP_PLATFORM_IS_LITTLE_ENDIAN 1','#define HE_CPP_USE_EXCEPTIONS 0','#define HE_CPP_USE_RTTI 1') -join [Environment]::NewLine)
Write-Fixture 'assets/manifest.json' 'data'
Write-Fixture 'decl.json' '{"files":[{"relativePath":"manifest.json"}]}'
Write-Fixture 'plan.json' '{"generatedCoreRoot":"/gen/A","residentSources":["/gen/A/Core.cpp"]}'
foreach ($tool in @('helvideo.py','hvid_format.py','spu.py','bs_v2.py','working_files.py')) { Write-Fixture ('helengine/tools/helvideo/' + $tool) 'verifier-fixture' }
Copy-Item -LiteralPath $Fixture -Destination (Join-Path $case 'videos/TEST.hvid') -Force
$run = Join-Path $case 'run'
$parameters = @{Configuration='Release';Authored=$true;GeneratedCoreRoot="$case/gen";AuthoredContentRoot="$case/assets";AuthoredDeclarations="$case/decl.json";RunRoot=$run;SceneModulePlan="$case/plan.json";HvidRoot="$case/videos"}
function Check-Build([int]$Count,[bool]$Expected) {
    $output = @(& $wrapper @parameters)
    $result = [IO.File]::ReadAllText($output[-1]) | ConvertFrom-Json
    if ($result.reused_verified_artifacts -ne $Expected -or [IO.File]::ReadAllText((Join-Path $run 'calls.txt')).Length -ne $Count) {
        throw "Expected $Count builds and reused=$Expected"
    }
}
# Reset only the fixed test's counters and successful-cache marker for repeatable runs.
[IO.Directory]::CreateDirectory((Join-Path $case 'native-objects')) | Out-Null
Write-Fixture 'native-objects/native-fingerprint.txt' ''
if (Test-Path -LiteralPath (Join-Path $run 'calls.txt')) { Remove-Item -LiteralPath (Join-Path $run 'calls.txt') -Force }
Check-Build 1 $false
Check-Build 1 $true
$copiedHashes = (Get-Content -LiteralPath (Join-Path $run 'manifest.json') -Raw | ConvertFrom-Json).copied_inputs
if (!($copiedHashes | Where-Object { $_.path -eq 'hvid-input/TEST.hvid' })) { throw 'HVID source is missing from CD cache identity.' }
if (!($copiedHashes | Where-Object { $_.path -eq 'hvid-tools/hvid_format.py' })) { throw 'HVID verifier is missing from CD cache identity.' }
# Changing bytes with the same length and timestamp must force another CD package.
$videoPath = Join-Path $case 'videos/TEST.hvid'
$timestamp = [IO.File]::GetLastWriteTimeUtc($videoPath)
$bytes = [IO.File]::ReadAllBytes($videoPath)
$bytes[0] = $bytes[0] -bxor 1
[IO.File]::WriteAllBytes($videoPath, $bytes)
[IO.File]::SetLastWriteTimeUtc($videoPath, $timestamp)
Check-Build 2 $false
Check-Build 2 $true
Write-Fixture 'helengine/tools/helvideo/hvid_format.py' 'changed-verifier-fixture'
Check-Build 3 $false
Remove-Item -LiteralPath $videoPath -Force
Check-Build 4 $false
Check-Build 4 $true
if (Test-Path -LiteralPath (Join-Path $run 'hvid-input/TEST.hvid')) { throw 'Removed source survived in staged inputs.' }
Write-Output 'PASS HVID wrapper: content/validator/removal invalidate CD cache; identical inputs reuse verified results.'
