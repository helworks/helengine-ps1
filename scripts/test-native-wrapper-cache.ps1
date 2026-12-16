# Exercise the real staging, fingerprint, result and lease paths without a toolchain.
param([string]$WorkRoot = $env:HELWORKS_SWEET_TEMP)
$ErrorActionPreference = 'Stop'
$base = (Resolve-Path -LiteralPath $WorkRoot).Path
$case = [IO.Directory]::CreateDirectory((Join-Path $base ([guid]::NewGuid().ToString('N')))).FullName
foreach ($name in @('repo/scripts','repo/patches/nugget','gen/runtime','assets')) {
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
    $out = [IO.Directory]::CreateDirectory((Join-Path $WorkingDirectory 'out')).FullName
    foreach ($ext in @('bin','cue','elf','map','ps-exe','json')) {
        [IO.File]::WriteAllText((Join-Path $out "helengine_ps1.$ext"), 'fixture-' + $ext)
    }
    [IO.File]::WriteAllText((Join-Path $out 'scene-modules-receipt.json'), '{"passed":true}')
    return @{ExitCode=0; StdoutPath=$StdoutPath; StderrPath=$StderrPath}
}
'@
$wrapper = Join-Path $case 'repo/scripts/build.ps1'
$text = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'build.ps1'))
$marker = '$runLease = $cacheLease = $null'
if (!$text.Contains($marker)) { throw 'Wrapper setup changed.' }
[IO.File]::WriteAllText($wrapper, $text.Replace($marker, $fake + [Environment]::NewLine + $marker))
[IO.File]::Copy((Join-Path $PSScriptRoot 'native-object-cache.ps1'), (Join-Path $case 'repo/scripts/native-object-cache.ps1'))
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
$run = Join-Path $case 'run'
$parameters = @{Configuration='Release';Authored=$true;GeneratedCoreRoot="$case/gen";AuthoredContentRoot="$case/assets";AuthoredDeclarations="$case/decl.json";RunRoot=$run;SceneModulePlan="$case/plan.json"}
function Check-Build([int]$Count,[bool]$Expected) {
    $output = @(& $wrapper @parameters)
    $result = [IO.File]::ReadAllText($output[-1]) | ConvertFrom-Json
    if ($result.reused_verified_artifacts -ne $Expected -or [IO.File]::ReadAllText((Join-Path $run 'calls.txt')).Length -ne $Count) {
        throw "Expected $Count builds and reused=$Expected"
    }
}
Check-Build 1 $false
Check-Build 1 $true
Write-Fixture 'gen/Core.hpp' 'new'
Check-Build 2 $false
Check-Build 2 $true
Write-Fixture 'assets/manifest.json' 'different'
Check-Build 3 $false
Write-Fixture 'run/out/helengine_ps1.bin' 'corrupt'
Check-Build 4 $false
Write-Fixture 'native-objects/native-fingerprint.txt' ''
Check-Build 5 $false
Check-Build 5 $true
Write-Fixture 'repo/scripts/launch_in_emulator_linux.py' 'launcher'
Write-Fixture 'repo/scripts/test-hvid-assets.py' 'fixture'
Check-Build 5 $true
Write-Fixture 'repo/scripts/launch_in_emulator_linux.py' 'different launcher'
Write-Fixture 'repo/scripts/test-hvid-assets.py' 'different test'
Check-Build 5 $true
Write-Fixture 'repo/scripts/build-scene-modules.py' 'different driver'
Check-Build 6 $false
Write-Output 'PASS PS1 wrapper: 11 invocations, 6 simulated compilations and 5 verified hits.'
