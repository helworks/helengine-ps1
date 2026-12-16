param(
    [Parameter(Mandatory=$true)][ValidateSet('A','B')][string]$Variant,
    [Parameter(Mandatory=$true)][ValidatePattern('^[A-Za-z0-9_-]+$')][string]$Label,
    [ValidateSet('code-loop','code-iteration')][string]$Slot = 'code-loop',
    [ValidatePattern('^[A-Za-z0-9_-]+$')][string]$Previous,
    [ValidatePattern('^[A-Za-z0-9_-]+$')][string]$Baseline,
    [switch]$Timings,
    [switch]$ObserveOnly
)
$ErrorActionPreference = 'Stop'
$workspace = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..\..\..'))
$repo = Join-Path $workspace 'helengine-ps1'
$engine = Join-Path $workspace 'helengine'
$w = Join-Path (Join-Path $workspace 'builds\helengine-ps1') $Slot
$proj = Join-Path $w 'game'
$out = Join-Path $w 'managed'
$source = Join-Path $proj 'assets\codebase\Harness\HarnessSceneComponent.cs'
$cli = Join-Path $out 'bin\helengine.buildcli\debug\helengine.buildcli.dll'
$log = Join-Path $w ($Label + '.log')
$report = Join-Path $w ($Label + '.json')
$check = @('-3.11','-B',(Join-Path $PSScriptRoot 'audit_iteration.py'),$w,$Variant,$report)
if ($Timings) { $check += '--timings' }
if ($Previous) {
    $prior = Join-Path $w ($Previous + '.json')
    if (![IO.File]::Exists($prior)) { throw "Missing previous report $prior" }
    $check += @('--previous',$prior)
}
if ($Baseline) {
    $reference = Join-Path $w ($Baseline + '.json')
    if (![IO.File]::Exists($reference)) { throw "Missing baseline report $reference" }
    $check += @('--baseline',$reference)
}
foreach ($path in @($cli,$source,"$w\registry\platforms.json","$proj\project.heproj")) {
    if (![IO.File]::Exists($path)) { throw "Missing isolated PS1 input $path" }
}
for ($path = $source; $path -ne $workspace; $path = [IO.Path]::GetDirectoryName($path)) {
    if (!$path -or ([IO.File]::GetAttributes($path) -band [IO.FileAttributes]::ReparsePoint)) { throw 'Expected ordinary PS1 test paths.' }
}
if ([IO.File]::Exists($report)) { throw "Observation exists $report" }
$lease = [IO.File]::Open("$w\.iteration.lock",'OpenOrCreate','ReadWrite','None')
Push-Location $repo
try {
    if (!$ObserveOnly) {
        if ([IO.File]::Exists($log)) { throw "Build log exists $log" }
        $hashes = @{
            A = '62b181ad9e6dde64c072b58942b8d56ecfa904a5fd232b2d879d5444f77dd789'
            B = 'cfc7c32f97fc8e43e44098d6a6823612a63aa701dc8742c87d08c88c15f6f491'
        }
        $current = (Get-FileHash -LiteralPath $source).Hash
        if ($current -notin $hashes.Values) { throw 'Unexpected Harness source, preserving edits.' }
        if ($current -ne $hashes[$Variant]) {
            $bytes = [IO.File]::ReadAllBytes($source)
            $bytes[526] = if ($Variant -eq 'A') { 51 } else { 53 }
            $pending = $source + '.' + [guid]::NewGuid().ToString('N') + '.pending'
            [IO.File]::WriteAllBytes($pending,$bytes)
            if ((Get-FileHash -LiteralPath $pending).Hash -ne $hashes[$Variant]) { throw 'Unexpected edit' }
            [IO.File]::Replace($pending,$source,($pending + '.prior'))
            [IO.File]::Move(($pending + '.prior'), (Join-Path $w ($Label + '.prior')))
        }
        . (Join-Path $PSScriptRoot 'storage.ps1')
        $env:MSBUILDDISABLENODEREUSE='1'
        $env:DOTNET_CLI_USE_MSBUILD_SERVER='0'
        $env:DOTNET_PROCESSOR_COUNT='3'
        $env:HELENGINE_PS1_REPOSITORY_ROOT=$repo
        $env:HELENGINE_ENGINE_USER_SETTINGS_ROOT="$w\registry"
        $env:HELENGINE_SOURCE_ROOT=$engine
        $env:HELENGINE_PS1_BUILD_RUN_ROOT="$w\native"
        $env:HELENGINE_BUILD_WORKSPACE_ROOT="$w\workspace"
        $env:HELENGINE_BUILD_CACHE_ROOT="$w\cache"
        $env:HELENGINE_BUILD_CONFIGURATION="Release"
        $env:HELENGINE_BUILD_PROFILE="release"
        $env:HELWORKS_HARNESS_WORKSPACE=$w
        $env:PS1_BUILD_JOBS="4"
        $env:UseArtifactsOutput="true"
        $env:UseSharedCompilation="false"
        $env:ArtifactsPath=$out
        $env:NuGetAudit='false'
        $env:RestoreSources="$HOME\.nuget\packages"
        $watch = [Diagnostics.Stopwatch]::StartNew()
        $ErrorActionPreference = 'Continue'
        dotnet $cli --default-font-source C:\Windows\Fonts\arial.ttf --project "$proj\project.heproj" --scenes=harness-code --build ps1 --build-profile release --output "$w\package" *> $log
        $result = $LASTEXITCODE
        $watch.Stop()
        $ErrorActionPreference = 'Stop'
        Write-Output "$Label build ms=$($watch.ElapsedMilliseconds) exit=$result"
        if ($result) { throw "PS1 build failed. See $log" }
        [IO.File]::WriteAllText("$w\$Label.ms", $watch.ElapsedMilliseconds.ToString())
    }
    py @check
    if ($LASTEXITCODE) { throw 'PS1 Code verification failed.' }
} finally {
    Pop-Location
    $lease.Dispose()
}
