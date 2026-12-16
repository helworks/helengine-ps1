[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('SmallDebug', 'Release')]
    [string] $Configuration,

    [ValidateSet('Clear', 'Static', 'Rotate', 'DepthOrder', 'InvalidPose', 'Capacity', 'CompletionStress')]
    [string] $DemoMode = 'Clear',

    [string[]] $SdkDefine = @(),

    [switch] $CoreBoot,

    [string] $GeneratedCoreRoot,

    [string] $NativeObjectCacheRoot,

    [switch] $Authored,

    # The shared platform builder forwards environment settings to this authored Release build.
    [switch] $CpuProfile = ($env:HELENGINE_PS1_CPU_PROFILE -eq '1'),

    [switch] $Development8MiB = ($env:HELENGINE_PS1_DEVELOPMENT_8MIB -eq '1'),

    [string] $AuthoredContentRoot,

    [string] $AuthoredDeclarations,

    [string] $RunRoot,

    [string] $SceneModulePlan,

    # External videos remain disc files; this root is never added to authored declarations.
    [string] $HvidRoot = $env:HELENGINE_PS1_HVID_ROOT
)

function Read-Ps1BenchmarkConfig {
    param([Parameter(Mandatory=$true)][string]$Path)
    # Explicit opt-in build identity. These defines are already fingerprinted by the wrapper.
    $config = [IO.File]::ReadAllText((Resolve-Path -LiteralPath $Path).Path) | ConvertFrom-Json
    $names = @('mode','scene','scene_guid','capture_id','warmup_app_frames','requested_app_frames','iteration')
    foreach ($property in $config.PSObject.Properties) {
        if ($property.Name -cnotin $names) { throw "Unknown PS1 benchmark field: $($property.Name)" }
    }
    foreach ($name in $names) {
        if ($name -cnotin @($config.PSObject.Properties.Name)) { throw "Missing PS1 benchmark field: $name" }
    }
    if ($config.mode -cnotin @('baseline','trace')) { throw 'Invalid PS1 benchmark mode' }
    foreach ($name in @('scene','scene_guid','capture_id')) {
        if ($config.$name -isnot [string] -or $config.$name -cnotmatch '^[A-Za-z0-9_.-]{1,80}$') { throw "Invalid PS1 benchmark token: $name" }
    }
    foreach ($name in @('warmup_app_frames','requested_app_frames','iteration')) {
        if (($config.$name -isnot [int] -and $config.$name -isnot [long]) -or $config.$name -lt 0 -or $config.$name -gt [uint32]::MaxValue) { throw "Invalid PS1 benchmark integer: $name" }
    }
    $limit = if ($config.mode -ceq 'trace') { 3 } else { 30 }
    if ($config.requested_app_frames -lt 1 -or $config.requested_app_frames -gt $limit) { throw 'Invalid PS1 benchmark frame count' }
    $defines = @('PS1_BENCHMARK_' + $config.mode.ToUpperInvariant() + '=1')
    foreach ($pair in @(@('PS1_BENCH_SCENE','scene'),@('PS1_BENCH_SCENE_GUID','scene_guid'),@('PS1_BENCH_CAPTURE_ID','capture_id'))) {
        $defines += $pair[0] + '=\"' + $config.($pair[1]) + '\"'
    }
    $defines += 'PS1_BENCH_WARMUP=' + $config.warmup_app_frames
    $defines += 'PS1_BENCH_FRAMES=' + $config.requested_app_frames
    $defines += 'PS1_BENCH_ITERATION=' + $config.iteration
    return [PSCustomObject]@{CpuProfile=($config.mode -ceq 'trace');SdkDefine=$defines}
}
if (-not [string]::IsNullOrWhiteSpace($env:HELENGINE_PS1_BENCHMARK_CONFIG)) {
    if (-not $Authored -or $Configuration -cne 'Release') { throw 'PS1 benchmark requires authored Release' }
    if (@($SdkDefine | Where-Object { $_ -cmatch '^PS1_BENCH' }).Count -ne 0) { throw 'Conflicting PS1 benchmark defines' }
    $benchmarkConfig = Read-Ps1BenchmarkConfig $env:HELENGINE_PS1_BENCHMARK_CONFIG
    if ($CpuProfile -and -not $benchmarkConfig.CpuProfile) { throw 'Baseline cannot enable the CPU profiler' }
    $CpuProfile = [bool]$benchmarkConfig.CpuProfile
    $SdkDefine += $benchmarkConfig.SdkDefine
}

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$sceneModules = -not [string]::IsNullOrWhiteSpace($SceneModulePlan)
if ($sceneModules) {
    if (-not $Authored -or [string]::IsNullOrWhiteSpace($RunRoot)) { throw 'SceneModulePlan requires Authored and an explicit fixed RunRoot.' }
    $SceneModulePlan = (Resolve-Path -LiteralPath $SceneModulePlan).Path
}

$hvidFiles = @()
if (-not [string]::IsNullOrWhiteSpace($HvidRoot)) {
    if (-not [IO.Path]::IsPathRooted($HvidRoot)) { throw 'HvidRoot must be absolute.' }
    $HvidRoot = (Resolve-Path -LiteralPath $HvidRoot).Path
    $hvidDirectory = Get-Item -LiteralPath $HvidRoot -Force
    if (-not $hvidDirectory.PSIsContainer -or ($hvidDirectory.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'HvidRoot must be an ordinary directory.' }
    $hvidFiles = @(Get-ChildItem -LiteralPath $HvidRoot -Force | Where-Object { $_.Extension -ieq '.hvid' })
    foreach ($video in $hvidFiles) {
        if ($video.PSIsContainer -or ($video.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw "HVID input must be an ordinary file: $($video.FullName)" }
    }
    if ($hvidFiles.Count -gt 0 -and -not $sceneModules) { throw 'External HVID videos require the scene-module CD build.' }
}
$hasHvid = $hvidFiles.Count -gt 0
if ($Development8MiB -and -not $sceneModules) { throw 'Development8MiB requires a scene-module CD.' }

if ($CpuProfile -and (-not $Authored -or $Configuration -ne 'Release')) {
    throw 'CpuProfile requires authored Release.'
}

if ($Authored) {
    # Authored mode links generated Core exactly like the boot checkpoint and adds the
    # embedded content archive plus the generated scene catalog.
    if ($CoreBoot) { throw 'Authored and CoreBoot are mutually exclusive; Authored implies the Core link.' }
    if ([string]::IsNullOrWhiteSpace($GeneratedCoreRoot)) { throw 'Authored requires GeneratedCoreRoot.' }
    if ([string]::IsNullOrWhiteSpace($AuthoredContentRoot)) { throw 'Authored requires AuthoredContentRoot.' }
    if ([string]::IsNullOrWhiteSpace($AuthoredDeclarations)) { throw 'Authored requires AuthoredDeclarations.' }
    $AuthoredContentRoot = (Resolve-Path -LiteralPath $AuthoredContentRoot).Path
    $AuthoredDeclarations = (Resolve-Path -LiteralPath $AuthoredDeclarations).Path
    if (-not (Test-Path -LiteralPath (Join-Path $GeneratedCoreRoot 'ps1_runtime_scene_catalog.cpp') -PathType Leaf)) {
        throw 'Authored input is missing: ps1_runtime_scene_catalog.cpp (run the PS1 platform builder first).'
    }
    $CoreBoot = $true
} elseif (-not [string]::IsNullOrWhiteSpace($AuthoredContentRoot) -or -not [string]::IsNullOrWhiteSpace($AuthoredDeclarations)) {
    throw 'AuthoredContentRoot and AuthoredDeclarations must be paired with Authored.'
}

if ($CoreBoot) {
    if ([string]::IsNullOrWhiteSpace($GeneratedCoreRoot)) { throw 'CoreBoot requires GeneratedCoreRoot.' }
    $GeneratedCoreRoot = (Resolve-Path -LiteralPath $GeneratedCoreRoot).Path
    foreach ($requiredCoreFile in @('helengine_core_unity.cpp', 'Core.cpp', 'Core.hpp', 'helcpp_config.hpp')) {
        if (-not (Test-Path -LiteralPath (Join-Path $GeneratedCoreRoot $requiredCoreFile) -PathType Leaf)) {
            throw "CoreBoot input is missing: $requiredCoreFile"
        }
    }
    $coreConfig = Get-Content -LiteralPath (Join-Path $GeneratedCoreRoot 'helcpp_config.hpp') -Raw
    foreach ($requiredDefine in @('HE_CPP_PLATFORM_PS1 1', 'HE_CPP_PLATFORM_IS_LITTLE_ENDIAN 1', 'HE_CPP_USE_EXCEPTIONS 0', 'HE_CPP_USE_RTTI 1')) {
        if ($coreConfig -notmatch ('(?m)^#define ' + [regex]::Escape($requiredDefine) + '\s*$')) {
            throw "CoreBoot configuration must define $requiredDefine"
        }
    }
} elseif (-not [string]::IsNullOrWhiteSpace($GeneratedCoreRoot)) {
    throw 'GeneratedCoreRoot must be paired with CoreBoot.'
}

$sourceRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$buildRoot = Join-Path (Split-Path $sourceRoot -Parent) 'builds\helengine-ps1'
if ([string]::IsNullOrWhiteSpace($RunRoot)) { $RunRoot = $env:HELENGINE_PS1_BUILD_RUN_ROOT }
if ([string]::IsNullOrWhiteSpace($RunRoot)) { throw 'RunRoot must name an explicit fixed native build directory.' }
if (-not [IO.Path]::IsPathRooted($RunRoot) -or
    ([IO.Path]::DirectorySeparatorChar -eq '\' -and [IO.Path]::GetPathRoot($RunRoot).Length -lt 3)) {
    throw 'RunRoot must be absolute.'
}
$runPathRoot = [IO.Path]::GetPathRoot([IO.Path]::GetFullPath($RunRoot)).TrimEnd('\', '/')
$runRoot = [IO.Path]::GetFullPath($RunRoot).TrimEnd('\', '/')
if ($runRoot -eq $runPathRoot) { throw 'RunRoot cannot be a volume root.' }
foreach ($inputRoot in @($sourceRoot, $GeneratedCoreRoot, $AuthoredContentRoot, $HvidRoot)) {
    if ([string]::IsNullOrWhiteSpace($inputRoot)) { continue }
    $inputPath = [IO.Path]::GetFullPath($inputRoot).TrimEnd('\', '/')
    $pathComparison = if ([IO.Path]::DirectorySeparatorChar -eq '\') { [StringComparison]::OrdinalIgnoreCase } else { [StringComparison]::Ordinal }
    if ($runRoot.Equals($inputPath, $pathComparison) -or $runRoot.StartsWith($inputPath + [IO.Path]::DirectorySeparatorChar, $pathComparison) -or $inputPath.StartsWith($runRoot + [IO.Path]::DirectorySeparatorChar, $pathComparison)) {
        throw "RunRoot must not overlap source inputs: $inputPath"
    }
}
$sdkPatchRelative = 'patches\nugget\0001-frame-completion.patch'
$toolchainLockRelative = 'toolchain.lock.json'

function Quote-ProcessArgument {
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string] $Value)
    # Windows CRT escaping: double backslashes before quotes and the closing quote.
    $escaped = [regex]::Replace($Value, '(\\*)"', '$1$1\"')
    $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
    return '"' + $escaped + '"'
}

function Read-ToolchainLock {
    param([Parameter(Mandatory = $true)][string] $Path)

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "Toolchain lock is missing: $Path"
    }
    try {
        $lock = Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json
        $imageReference = [string]$lock.image.reference
        $sdkCommit = [string]$lock.sdk.commit
        $mathCommit = [string]$lock.math.commit
    } catch {
        throw "Toolchain lock is not valid JSON or is missing required fields: $Path"
    }
    if ($imageReference -notmatch '^.+@sha256:[0-9a-fA-F]{64}$') {
        throw "Toolchain image reference must be digest-pinned: $imageReference"
    }
    if ($sdkCommit -notmatch '^[0-9a-fA-F]{40}$') {
        throw "Toolchain SDK commit must be a full revision: $sdkCommit"
    }
    if ($mathCommit -notmatch '^[0-9a-fA-F]{40}$') {
        throw "Toolchain math commit must be a full revision: $mathCommit"
    }
    return $lock
}

function Get-GitRevision {
    param([Parameter(Mandatory = $true)][string] $RepositoryPath)

    if (-not (Test-Path -LiteralPath $RepositoryPath -PathType Container)) {
        throw "SDK checkout path is missing: $RepositoryPath"
    }
    $revision = (& git -c "safe.directory=$RepositoryPath" -C $RepositoryPath rev-parse HEAD 2>$null | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $revision -notmatch '^[0-9a-fA-F]{40}$') {
        throw "Unable to resolve SDK revision at $RepositoryPath"
    }
    return $revision
}

function Invoke-CapturedProcess {
    param(
        [Parameter(Mandatory = $true)][string] $FilePath,
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][AllowEmptyString()][string[]] $ArgumentList,
        [Parameter(Mandatory = $true)][string] $WorkingDirectory,
        [Parameter(Mandatory = $true)][string] $StdoutPath,
        [Parameter(Mandatory = $true)][string] $StderrPath
    )

    # Preserve each argument, including empty values and paths with quotes or spaces.
    $startInfo = [Diagnostics.ProcessStartInfo]::new()
    $startInfo.FileName = $FilePath
    $startInfo.WorkingDirectory = $WorkingDirectory
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    if ($startInfo.PSObject.Properties.Name -contains 'ArgumentList') {
        foreach ($argument in $ArgumentList) { $startInfo.ArgumentList.Add($argument) }
    } else {
        # The platform builder supports Windows PowerShell 5 as its fallback host.
        $startInfo.Arguments = (@($ArgumentList | ForEach-Object { Quote-ProcessArgument -Value $_ }) -join ' ')
    }
    $process = [Diagnostics.Process]::new()
    $process.StartInfo = $startInfo
    try {
        if (-not $process.Start()) { throw 'Process did not start.' }
        # Read both pipes concurrently so a verbose child cannot block on a full pipe.
        $stdoutTask = $process.StandardOutput.ReadToEndAsync()
        $stderrTask = $process.StandardError.ReadToEndAsync()
        $process.WaitForExit()
        [IO.File]::WriteAllText($StdoutPath, $stdoutTask.GetAwaiter().GetResult())
        [IO.File]::WriteAllText($StderrPath, $stderrTask.GetAwaiter().GetResult())
        return [pscustomobject]@{
            ExitCode = $process.ExitCode
            StdoutPath = $StdoutPath
            StderrPath = $StderrPath
        }
    } catch {
        throw ("Failed to start {0}: {1}" -f $FilePath, $_.Exception.Message)
    } finally {
        $process.Dispose()
    }
}

function Merge-ProcessLogs {
    param(
        [Parameter(Mandatory = $true)][string] $StdoutPath,
        [Parameter(Mandatory = $true)][string] $StderrPath,
        [Parameter(Mandatory = $true)][string] $CombinedPath
    )

    $lines = @()
    if (Test-Path -LiteralPath $StdoutPath) { $lines += @(Get-Content -LiteralPath $StdoutPath) }
    if (Test-Path -LiteralPath $StderrPath) { $lines += @(Get-Content -LiteralPath $StderrPath) }
    $lines | Out-File -LiteralPath $CombinedPath -Encoding utf8
}

function Get-ProcessFailureDetail {
    param(
        [Parameter(Mandatory = $true)][string] $StdoutPath,
        [Parameter(Mandatory = $true)][string] $StderrPath
    )

    $lines = @()
    if (Test-Path -LiteralPath $StderrPath) { $lines += @(Get-Content -LiteralPath $StderrPath -Tail 80) }
    if ($lines.Count -eq 0 -and (Test-Path -LiteralPath $StdoutPath)) {
        $lines += @(Get-Content -LiteralPath $StdoutPath -Tail 80)
    }
    if ($lines.Count -eq 0) { return '<no native output captured>' }
    return ($lines -join [Environment]::NewLine)
}

function Get-RelativeInputPath {
    param(
        [Parameter(Mandatory = $true)][string] $BasePath,
        [Parameter(Mandatory = $true)][string] $FullPath
    )
    $base = [IO.Path]::GetFullPath($BasePath).TrimEnd('\', '/')
    $full = [IO.Path]::GetFullPath($FullPath)
    $comparison = if ([IO.Path]::DirectorySeparatorChar -eq '\') { [StringComparison]::OrdinalIgnoreCase } else { [StringComparison]::Ordinal }
    $prefix = $base + [IO.Path]::DirectorySeparatorChar
    if (-not $full.StartsWith($prefix, $comparison)) { throw 'Input path escapes its declared root.' }
    return $full.Substring($prefix.Length)
}

function Confirm-PinnedSdkPatch {
    param([string]$SdkRoot, [string]$PatchPath, [string]$StateRoot)
    $untracked = @(& git -C $SdkRoot ls-files --others --exclude-standard)
    if ($LASTEXITCODE -ne 0 -or $untracked.Count -ne 0) { throw 'SDK has untracked inputs; refusing to patch or build them.' }
    $status = @(& git -C $SdkRoot status --porcelain)
    if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect pinned SDK checkout.' }
    if ($status.Count -eq 0) {
        # A second independent build can reach a pristine shared SDK at the same time.
        $prepare = [Threading.Mutex]::new($false, 'helengine-ps1-nugget-prepare')
        $held = $false
        try {
            try { $held = $prepare.WaitOne(30000) } catch [Threading.AbandonedMutexException] { $held = $true }
            if (!$held) { throw 'Timed out waiting for PS1 SDK preparation.' }
            $status = @(& git -C $SdkRoot status --porcelain)
            if ($LASTEXITCODE -ne 0) { throw 'Cannot recheck SDK checkout.' }
            if ($status.Count -eq 0) {
                & git -C $SdkRoot apply --check $PatchPath
                if ($LASTEXITCODE -ne 0) { throw 'Existing pinned SDK patch does not apply cleanly.' }
                & git -C $SdkRoot apply $PatchPath
                if ($LASTEXITCODE -ne 0) { throw 'Applying existing pinned SDK patch failed.' }
            }
        } finally {
            if ($held) { $prepare.ReleaseMutex() }
            $prepare.Dispose()
        }
    }
    $savedIndex = $env:GIT_INDEX_FILE
    try {
        $env:GIT_INDEX_FILE = Join-Path $StateRoot 'sdk-patch.index'
        & git -C $SdkRoot read-tree HEAD
        if ($LASTEXITCODE -ne 0) { throw 'Cannot prepare isolated SDK patch proof index.' }
        & git -C $SdkRoot apply --cached $PatchPath
        if ($LASTEXITCODE -ne 0) { throw 'Cannot derive the exact pinned SDK patch proof.' }
        $expected = (@(& git -C $SdkRoot diff --no-ext-diff --no-textconv --binary --full-index --cached HEAD) -join [Environment]::NewLine)
        if ($LASTEXITCODE -ne 0) { throw 'Cannot read expected SDK patch proof.' }
        $actual = (@(& git -C $SdkRoot diff --no-ext-diff --no-textconv --binary --full-index HEAD) -join [Environment]::NewLine)
        if ($LASTEXITCODE -ne 0 -or $expected -cne $actual) { throw 'SDK changes differ from the existing required patch.' }
        $sha = [Security.Cryptography.SHA256]::Create()
        try { return ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($actual)))).Replace('-', '').ToLowerInvariant() }
        finally { $sha.Dispose() }
    } finally { $env:GIT_INDEX_FILE = $savedIndex }
}

function Copy-InputPath {
    param(
        [Parameter(Mandatory = $true)][string] $SourcePath,
        [Parameter(Mandatory = $true)][string] $DestinationRoot,
        [Parameter(Mandatory = $true)][AllowEmptyString()][string] $RelativeRoot
    )

    $resolved = (Resolve-Path -LiteralPath $SourcePath).Path
    if ((Get-Item -LiteralPath $resolved).PSIsContainer) {
        $base = $resolved
        $files = Get-ChildItem -LiteralPath $base -Recurse -File -Force
    } else {
        $base = Split-Path -Parent $resolved
        $files = @(Get-Item -LiteralPath $resolved -Force)
    }

    $prefix = $base.TrimEnd('\','/') + [IO.Path]::DirectorySeparatorChar
    $target = [IO.Path]::Combine($DestinationRoot, $RelativeRoot)
    foreach ($file in $files) {
        if (!$file.FullName.StartsWith($prefix, [StringComparison]::Ordinal)) { throw 'Staging input escapes source directory.' }
        $relative = $file.FullName.Substring($prefix.Length)
        $segments = $relative -split '[\\/]'
        if ($segments -contains '.git' -or $segments -contains 'out' -or $segments -contains 'bin' -or $segments -contains 'obj') { continue }
        if ($file.Extension -in @('.o', '.dep', '.a', '.elf', '.map', '.ps-exe', '.cpe')) { continue }
        $destination = [IO.Path]::Combine($target, $relative)
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($destination))
        [IO.File]::Copy($file.FullName, $destination, $true)
    }
}

function Get-InputHashes {
    param([Parameter(Mandatory = $true)][string] $Root, [switch] $Staged)
    $ignoredExtensions = @('.o', '.dep', '.a', '.elf', '.map', '.ps-exe', '.cpe')
    $ignoredGeneratedFiles = @(
        '.ps1-wrapper.lock',
        'patch-check.log', 'patch-check.stdout.log', 'patch-check.stderr.log',
        'patch-apply.log', 'patch-apply.stdout.log', 'patch-apply.stderr.log',
        'build.log', 'docker.stdout.log', 'docker.stderr.log',
        'retail-memory-check.log', 'retail-memory-check.stdout.log',
        'retail-memory-check.stderr.log', 'manifest.json', 'last-launch.json'
    )
    $base = [IO.DirectoryInfo]::new($Root)
    $prefix = $base.FullName.TrimEnd('\','/') + [IO.Path]::DirectorySeparatorChar
    $pending = [Collections.Generic.Stack[IO.DirectoryInfo]]::new()
    $pending.Push($base)
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        while ($pending.Count) {
            $folder = $pending.Pop()
            foreach ($file in $folder.EnumerateFileSystemInfos()) {
                if ($file.Name -in @('.git','out')) { continue }
                if ($file -is [IO.DirectoryInfo]) {
                    if ($Staged -and $folder -eq $base -and $file.Name -cnotin @('generated-core','authored-content','scene-modules','hvid-input','hvid-tools')) { continue }
                    if ($Staged -and $folder.FullName -ceq ($prefix + 'scene-modules')) { continue }
                    if ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Unexpected input directory link: $($file.FullName)" }
                    $pending.Push($file)
                    continue
                }
                $relative = $file.FullName.Substring($prefix.Length).Replace('\','/')
                if ($Staged) {
                    if ($relative -cnotmatch '^(generated-core/|authored-content/|hvid-input/|hvid-tools/|authored-declarations\.json$|scene-modules/partition-plan\.json$)') { continue }
                } elseif ($file.Name -match '^duckstation(?:[-.].*)?\.(?:log|json)$' -or
                          $file.Name -in $ignoredGeneratedFiles -or $file.Extension -in $ignoredExtensions) { continue }
                $stream = $file.OpenRead()
                try { $hash = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLowerInvariant() }
                finally { $stream.Dispose() }
                [ordered]@{ path = $relative; sha256 = $hash }
            }
        }
    } finally { $sha.Dispose() }
}

. (Join-Path $PSScriptRoot 'native-object-cache.ps1')
$runLease = $cacheLease = $null
$failureExitCode = 1
try {
    $runLease = Enter-Ps1BuildDirectory $runRoot
    if ($Authored -and $env:HELENGINE_MENU_GENERATED_AUDIT_SCRIPT) {
        & $env:HELENGINE_MENU_GENERATED_AUDIT_SCRIPT -GeneratedCoreRoot $GeneratedCoreRoot
    }
    $toolchainLockPath = Join-Path $sourceRoot $toolchainLockRelative
    $toolchainLock = Read-ToolchainLock -Path $toolchainLockPath
    $dockerImage = [string]$toolchainLock.image.reference
    $sdkSource = Join-Path $sourceRoot 'third_party\nugget'
    $sdkRevision = Get-GitRevision -RepositoryPath $sdkSource
    if ($sdkRevision.ToLowerInvariant() -ne ([string]$toolchainLock.sdk.commit).ToLowerInvariant()) {
        throw "SDK revision mismatch: expected $($toolchainLock.sdk.commit), got $sdkRevision"
    }
    $mathSource = Join-Path $sourceRoot 'third_party\uC-sdk'
    $mathRevision = Get-GitRevision -RepositoryPath $mathSource
    if ($mathRevision.ToLowerInvariant() -ne ([string]$toolchainLock.math.commit).ToLowerInvariant()) {
        throw "Math library revision mismatch: expected $($toolchainLock.math.commit), got $mathRevision"
    }
    $mathStatus = @(& git -c "safe.directory=$mathSource" -C $mathSource status --porcelain --untracked-files=all 2>$null)
    if ($LASTEXITCODE -ne 0 -or $mathStatus.Count -ne 0) {
        throw "Math library checkout is dirty or unreadable at $mathSource"
    }
    if ([string]::IsNullOrWhiteSpace($NativeObjectCacheRoot)) {
        $NativeObjectCacheRoot = Join-Path (Split-Path -Parent $runRoot) 'native-objects'
    }
    if (-not [IO.Path]::IsPathRooted($NativeObjectCacheRoot) -or ([IO.Path]::DirectorySeparatorChar -eq '\' -and [IO.Path]::GetPathRoot($NativeObjectCacheRoot).Length -lt 3)) { throw 'NativeObjectCacheRoot must be absolute.' }
    $cachePathRoot = [IO.Path]::GetPathRoot([IO.Path]::GetFullPath($NativeObjectCacheRoot)).TrimEnd('\', '/')
    $NativeObjectCacheRoot = [IO.Path]::GetFullPath($NativeObjectCacheRoot).TrimEnd('\', '/')
    if ($NativeObjectCacheRoot -eq $cachePathRoot) { throw 'NativeObjectCacheRoot cannot be a volume root.' }
    foreach ($inputRoot in @($sourceRoot, $GeneratedCoreRoot, $AuthoredContentRoot, $HvidRoot, $runRoot)) {
        if ([string]::IsNullOrWhiteSpace($inputRoot)) { continue }
        $inputPath = [IO.Path]::GetFullPath($inputRoot).TrimEnd('\', '/')
        $comparison = if ([IO.Path]::DirectorySeparatorChar -eq '\') { [StringComparison]::OrdinalIgnoreCase } else { [StringComparison]::Ordinal }
        if ($NativeObjectCacheRoot.Equals($inputPath, $comparison) -or $NativeObjectCacheRoot.StartsWith($inputPath + [IO.Path]::DirectorySeparatorChar, $comparison) -or $inputPath.StartsWith($NativeObjectCacheRoot + [IO.Path]::DirectorySeparatorChar, $comparison)) {
            throw "NativeObjectCacheRoot must not overlap source inputs: $inputPath"
        }
    }
    $cacheLease = Enter-Ps1BuildDirectory $NativeObjectCacheRoot
    $sdkSubmoduleRevisions = [ordered]@{}
    foreach ($submodule in $toolchainLock.sdk.submodules.PSObject.Properties) {
        $submoduleRelative = ([string]$submodule.Name).Replace('/', '\')
        $submodulePath = Join-Path $sdkSource $submoduleRelative
        $submoduleRevision = Get-GitRevision -RepositoryPath $submodulePath
        if ($submoduleRevision.ToLowerInvariant() -ne ([string]$submodule.Value).ToLowerInvariant()) {
            throw "SDK submodule revision mismatch for $($submodule.Name): expected $($submodule.Value), got $submoduleRevision"
        }
        $sdkSubmoduleRevisions[$submodule.Name] = $submoduleRevision
    }
    $revision = Get-GitRevision -RepositoryPath $sourceRoot
    $status = @(& git -c "safe.directory=$sourceRoot" -C $sourceRoot status --porcelain 2>$null)
    $dirty = $status.Count -gt 0

    if ($CoreBoot) {
        Copy-InputPath -SourcePath $GeneratedCoreRoot -DestinationRoot $runRoot -RelativeRoot 'generated-core'
    }
    if ($Authored) {
        Copy-InputPath -SourcePath $AuthoredContentRoot -DestinationRoot $runRoot -RelativeRoot 'authored-content'
        # The packer runs inside the container from /work, so declared sources are rewritten to the copied tree.
        $declared = Get-Content -LiteralPath $AuthoredDeclarations -Raw | ConvertFrom-Json
        $containerFiles = @()
        foreach ($entry in @($declared.files)) {
            $relativePath = [string]$entry.relativePath
            if (-not (Test-Path -LiteralPath (Join-Path (Join-Path $runRoot 'authored-content') ($relativePath.Replace('/', '\'))) -PathType Leaf)) {
                throw "Declared authored asset is missing from the staged content: $relativePath"
            }
            $containerFiles += [ordered]@{ relativePath = $relativePath; sourcePath = ('authored-content/' + $relativePath) }
        }
        if ($containerFiles.Count -eq 0) { throw 'Authored declarations list no files.' }
        [IO.File]::WriteAllText((Join-Path $runRoot 'authored-declarations.json'), ([ordered]@{ files = $containerFiles } | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding($false)))
    }

    # Refresh only wrapper-owned input files, so removals and renames invalidate CD reuse.
    foreach ($relative in @('hvid-input', 'hvid-tools')) {
        $hvidStageRoot = Join-Path $runRoot $relative
        if (Test-Path -LiteralPath $hvidStageRoot) {
            $stageDirectory = Get-Item -LiteralPath $hvidStageRoot -Force
            if (-not $stageDirectory.PSIsContainer -or ($stageDirectory.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw "Unexpected HVID staging path: $hvidStageRoot" }
            foreach ($oldFile in Get-ChildItem -LiteralPath $hvidStageRoot -Force) {
                if ($oldFile.PSIsContainer -or ($oldFile.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw "Unexpected HVID staging entry: $($oldFile.FullName)" }
                Remove-Item -LiteralPath $oldFile.FullName -Force
            }
        }
    }
    if ($hasHvid) {
        $hvidToolsRoot = Join-Path (Split-Path -Parent $sourceRoot) 'helengine/tools/helvideo'
        foreach ($tool in @('helvideo.py', 'hvid_format.py', 'spu.py', 'bs_v2.py', 'working_files.py')) {
            Copy-InputPath -SourcePath (Join-Path $hvidToolsRoot $tool) -DestinationRoot $runRoot -RelativeRoot 'hvid-tools'
        }
        foreach ($video in $hvidFiles) {
            Copy-InputPath -SourcePath $video.FullName -DestinationRoot $runRoot -RelativeRoot 'hvid-input'
        }
    }

    $patchCopy = Join-Path $sourceRoot $sdkPatchRelative
    $sdkPatchDiffSha256 = Confirm-PinnedSdkPatch -SdkRoot $sdkSource -PatchPath $patchCopy -StateRoot $runRoot

    if ($sceneModules) {
        foreach ($relativeHeader in @('helcpp_config.hpp', 'runtime/feature_config.hpp')) {
            if (-not (Test-Path -LiteralPath (Join-Path $runRoot ('generated-core/' + $relativeHeader)) -PathType Leaf)) {
                throw "Scene modules require the composed native configuration header: $relativeHeader"
            }
        }
        $moduleTask = Join-Path $runRoot 'scene-modules'
        New-Item -ItemType Directory -Path $moduleTask -Force | Out-Null
        Copy-Item -LiteralPath $SceneModulePlan -Destination (Join-Path $moduleTask 'partition-plan.json') -Force
    }

    $inputHashes = @(Get-InputHashes -Root $runRoot -Staged)
    $sourceInputHashes = @(Get-InputHashes -Root $sourceRoot)
    $generatedInputs = @($inputHashes | Where-Object { $_.path.StartsWith('generated-core/', [StringComparison]::Ordinal) })
    if ($CoreBoot) {
        foreach ($inputFile in $generatedInputs) {
            $origin = [IO.Path]::Combine($GeneratedCoreRoot, $inputFile.path.Substring('generated-core/'.Length))
            if (![IO.File]::Exists($origin)) { throw "Stale generated file in RunRoot. Use a fresh RunRoot: $($inputFile.path)" }
        }
    }
    # Guard against old timestamps in replaced native checkouts. Generated code
    # changes are tracked separately using GCC depfiles and the last successful index.
    # Keep launchers and standalone tests in the source inventory, but never discard
    # the compiler cache merely because a non-build entry point was edited.
    $nativeSources = @($sourceInputHashes | Where-Object {
        $_.path -cmatch '^(src|third_party|linker|scripts)/' -and
        $_.path -cnotmatch '^scripts/(launch_in_emulator_linux\.py|launch_in_emulator\.ps1|test-[^/]+\.(py|ps1))$'
    } |
        ForEach-Object { $_.sha256 + ' ' + $_.path } | Sort-Object)
    $nativeFingerprintInput = @(
        $dockerImage,
        [string]$toolchainLock.sdk.commit,
        $sdkRevision,
        $mathRevision,
        (Get-FileHash -LiteralPath $patchCopy -Algorithm SHA256).Hash.ToLowerInvariant(),
        $Configuration,
        $DemoMode,
        [string][bool]$CoreBoot,
        [string][bool]$Authored,
        [string][bool]$CpuProfile,
        [string][bool]$sceneModules,
        [string][bool]$hasHvid,
        [string]($sceneModules -and ((Get-Content -LiteralPath $SceneModulePlan -Raw | ConvertFrom-Json).scenes.sceneId -ccontains 'benchmark_cd')),
        [string][bool]$Development8MiB,
        (Get-FileHash -LiteralPath (Join-Path $sourceRoot 'Makefile') -Algorithm SHA256).Hash.ToLowerInvariant(),
        ($nativeSources -join "`n"),
        $(if ($sceneModules) { Get-Ps1PartitionIdentity (Join-Path $moduleTask 'partition-plan.json') } else { '' }),
        $(if ($sceneModules) { (Get-FileHash -LiteralPath (Join-Path $runRoot 'generated-core/helcpp_config.hpp') -Algorithm SHA256).Hash.ToLowerInvariant() } else { '' }),
        $(if ($sceneModules) { (Get-FileHash -LiteralPath (Join-Path $runRoot 'generated-core/runtime/feature_config.hpp') -Algorithm SHA256).Hash.ToLowerInvariant() } else { '' }),
        ($SdkDefine -join ' ')
    ) -join "`n"
    $fingerprintBytes = [Text.Encoding]::UTF8.GetBytes($nativeFingerprintInput)
    $fingerprintHasher = [Security.Cryptography.SHA256]::Create()
    try {
        $nativeFingerprint = ([BitConverter]::ToString($fingerprintHasher.ComputeHash($fingerprintBytes))).Replace('-', '').ToLowerInvariant()
    } finally {
        $fingerprintHasher.Dispose()
    }
    $nativeCachePath = Join-Path $NativeObjectCacheRoot 'objects'
    New-Item -ItemType Directory -Force -Path $nativeCachePath | Out-Null
    $fingerprintPath = Join-Path $NativeObjectCacheRoot 'native-fingerprint.txt'
    $indexPath = Join-Path $NativeObjectCacheRoot 'generated-inputs.sha256'
    $warm = [IO.File]::Exists($fingerprintPath) -and [IO.File]::ReadAllText($fingerprintPath) -ceq $nativeFingerprint
    # Interrupted builds must never advertise a partially updated cache as reusable.
    [IO.File]::WriteAllText($fingerprintPath, '')
    $reused = $false
    $resultPath = Join-Path $NativeObjectCacheRoot 'scene-result.sha256'
    if ($sceneModules) {
        $moduleNames = @('helengine_ps1.bin', 'helengine_ps1.cue', 'helengine_ps1.json', 'helengine_ps1.elf', 'helengine_ps1.ps-exe', 'helengine_ps1.map', 'scene-modules-receipt.json')
        $resultKey = Get-Ps1SceneResultKey $nativeFingerprint $inputHashes (Get-FileHash -LiteralPath $toolchainLockPath -Algorithm SHA256).Hash
    }
    if (!$warm -or ($CoreBoot -and !(Set-Ps1GeneratedInputTimes $runRoot $generatedInputs $indexPath))) {
        Reset-NativeCompilerOutputs -Root $nativeCachePath
    } elseif ($sceneModules) {
        $reused = Test-Ps1SceneResult $resultPath $resultKey (Join-Path $runRoot 'out') $moduleNames
    }
    $readOnlyMounts = @()
    foreach ($relative in @('Makefile', 'toolchain.lock.json', 'src', 'scripts', 'linker', 'third_party')) {
        $readOnlyMounts += @('--mount', ('type=bind,source={0},target=/work/{1},readonly' -f (Join-Path $sourceRoot $relative), $relative))
    }
    $containerPrefix = @('run', '--rm', '--mount', "type=bind,source=$runRoot,target=/work",
        '--mount', "type=bind,source=$NativeObjectCacheRoot,target=/nativecache") + $readOnlyMounts +
        @('--env', 'NATIVE_OBJECT_ROOT=/nativecache/objects', '--workdir', '/work')
    $buildLog = Join-Path $runRoot 'build.log'
    $dockerStdout = Join-Path $runRoot 'docker.stdout.log'
    $dockerStderr = Join-Path $runRoot 'docker.stderr.log'
    $dockerArgs = $containerPrefix + @(
        $dockerImage,
        'make',
        "BUILD=$Configuration",
        "DEMO_MODE=$($DemoMode.ToUpperInvariant())",
        "CORE_BOOT=$([int][bool]$CoreBoot)",
        "AUTHORED=$([int][bool]$Authored)",
        "CPU_PROFILE=$([int][bool]$CpuProfile)",
        "HVID=$([int][bool]$hasHvid)",
        "SDK_DEFINES=$($SdkDefine -join ' ')",
        'all'
    )
    if ($sceneModules) {
        if ($env:PS1_BUILD_JOBS) { $containerPrefix += @('--env', 'PS1_BUILD_JOBS') }
        $dockerArgs = $containerPrefix + @(
            $dockerImage, 'python3', '-B', '/work/scripts/build-scene-modules.py',
            '--plan', '/work/scene-modules/partition-plan.json', '--configuration', $Configuration,
            '--sdk-defines', ($SdkDefine -join ' '))
        if ($CpuProfile) { $dockerArgs += '--cpu-profile' }
        if ($Development8MiB) { $dockerArgs += '--dev-8mb' }
        if ($hasHvid) { $dockerArgs += @('--hvid-root', '/work/hvid-input', '--hvid-validator', '/work/hvid-tools/helvideo.py') }
    }
    if ([IO.Path]::DirectorySeparatorChar -eq '/') {
        # Bind-mounted compiler outputs must remain writable by the build host.
        $nativeUid = [string](& id -u)
        $nativeGid = [string](& id -g)
        if ($nativeUid -notmatch '^\d+$' -or $nativeGid -notmatch '^\d+$') { throw 'Could not resolve the native build host uid/gid.' }
        $dockerUser = '{0}:{1}' -f $nativeUid, $nativeGid
        $dockerArgs = @($dockerArgs[0..1]) + @('--user', $dockerUser) + @($dockerArgs[2..($dockerArgs.Count - 1)])
    }
    if ($reused) {
        Write-Output 'PS1 native scene cache hit: verified all published artifacts.'
    } else {
        $dockerResult = Invoke-CapturedProcess -FilePath 'docker' -ArgumentList $dockerArgs -WorkingDirectory $runRoot -StdoutPath $dockerStdout -StderrPath $dockerStderr
        Merge-ProcessLogs -StdoutPath $dockerResult.StdoutPath -StderrPath $dockerResult.StderrPath -CombinedPath $buildLog
        $dockerExit = $dockerResult.ExitCode
        if ($dockerExit -ne 0) {
            $failureExitCode = $dockerExit
            throw ("Docker build failed with exit code {0}{1}{2}" -f $dockerExit, [Environment]::NewLine, (Get-ProcessFailureDetail -StdoutPath $dockerResult.StdoutPath -StderrPath $dockerResult.StderrPath))
        }
    }

    if ($sceneModules) {
        $moduleReceipt = Get-Content -LiteralPath (Join-Path $runRoot 'out\scene-modules-receipt.json') -Raw | ConvertFrom-Json
        if (-not $moduleReceipt.passed) { throw 'Scene-module artifact receipt did not pass.' }
        $moduleArtifactRecords = @()
        foreach ($name in $moduleNames) {
            $artifact = Join-Path $runRoot ('out\' + $name)
            if (-not (Test-Path -LiteralPath $artifact -PathType Leaf)) { throw "Expected scene-module artifact is missing: $artifact" }
            $moduleArtifactRecords += [ordered]@{ path = $artifact; sha256 = (Get-FileHash -LiteralPath $artifact -Algorithm SHA256).Hash.ToLowerInvariant(); bytes = (Get-Item -LiteralPath $artifact).Length }
        }
        $moduleManifest = [ordered]@{
            schema = 1; configuration = $Configuration; core_boot = $true; authored = $true; scene_modules = $true
            reused_verified_artifacts = $reused
            cpu_profile = [bool]$CpuProfile
            ram_mib = $(if ($Development8MiB) { 8 } else { 2 })
            entry_point = (Join-Path $runRoot 'out\helengine_ps1.cue')
            scene_module_plan = $SceneModulePlan; scene_module_validation = $moduleReceipt
            hvid_root = $HvidRoot; external_hvid = $(if ($hasHvid) { $moduleReceipt.externalHvid } else { $null })
            source = [ordered]@{ revision = $revision; dirty = $dirty }; docker_image = $dockerImage
            sdk = [ordered]@{ revision = $sdkRevision; submodules = $sdkSubmoduleRevisions }
            math = [ordered]@{ revision = $mathRevision }
            generated_core_root = $GeneratedCoreRoot; authored_content_root = $AuthoredContentRoot
            copied_inputs = $inputHashes; source_inputs = $sourceInputHashes; sdk_patch_diff_sha256 = $sdkPatchDiffSha256; artifacts = $moduleArtifactRecords; build_directory = $runRoot
        }
        $moduleManifestPath = Join-Path $runRoot 'manifest.json'
        $moduleManifest | ConvertTo-Json -Depth 20 | Out-File -LiteralPath $moduleManifestPath -Encoding utf8
        $resultLines = @($resultKey) + @($moduleArtifactRecords | ForEach-Object { $_.sha256 + ' ' + [IO.Path]::GetFileName($_.path) })
        [IO.File]::WriteAllLines($resultPath, [string[]]$resultLines)
        Complete-Ps1NativeCache $indexPath $generatedInputs $fingerprintPath $nativeFingerprint
        Write-Output $moduleManifestPath
        return
    }

    $artifactDirectory = Join-Path $runRoot 'out'
    $elf = Join-Path $artifactDirectory 'helengine_ps1.elf'
    $exe = Join-Path $artifactDirectory 'helengine_ps1.ps-exe'
    $map = Join-Path $artifactDirectory 'helengine_ps1.map'
    foreach ($artifact in @($elf, $exe, $map)) {
        if (-not (Test-Path -LiteralPath $artifact -PathType Leaf)) { throw "Expected build artifact is missing: $artifact" }
    }

    $validationStdout = Join-Path $runRoot 'retail-memory-check.stdout.log'
    $validationStderr = Join-Path $runRoot 'retail-memory-check.stderr.log'
    $validationArgs = $containerPrefix + @(
        $dockerImage,
        'python3', '-B', '/work/scripts/check-retail-memory.py',
        '--elf', '/work/out/helengine_ps1.elf',
        '--exe', '/work/out/helengine_ps1.ps-exe'
    )
    $validationResult = Invoke-CapturedProcess -FilePath 'docker' -ArgumentList $validationArgs -WorkingDirectory $runRoot -StdoutPath $validationStdout -StderrPath $validationStderr
    $validationLog = Join-Path $runRoot 'retail-memory-check.log'
    Merge-ProcessLogs -StdoutPath $validationResult.StdoutPath -StderrPath $validationResult.StderrPath -CombinedPath $validationLog
    $validationExit = $validationResult.ExitCode
    if ($validationExit -ne 0) {
        $failureExitCode = $validationExit
        throw ("Retail memory checker rejected the built ELF/PS-X EXE with exit code {0}{1}{2}" -f $validationExit, [Environment]::NewLine, (Get-ProcessFailureDetail -StdoutPath $validationResult.StdoutPath -StderrPath $validationResult.StderrPath))
    }
    $validationOutput = @(Get-Content -LiteralPath $validationResult.StdoutPath)
    $validationSummary = ($validationOutput -join [Environment]::NewLine) | ConvertFrom-Json

    $toolchainLockCopy = Join-Path $sourceRoot 'toolchain.lock.json'
    $patchHash = (Get-FileHash -LiteralPath $patchCopy -Algorithm SHA256).Hash.ToLowerInvariant()
    $lockHash = (Get-FileHash -LiteralPath $toolchainLockCopy -Algorithm SHA256).Hash.ToLowerInvariant()
    $artifactRecords = @()
    foreach ($artifact in @($elf, $exe, $map)) {
        $artifactRecords += [ordered]@{
            path = (Resolve-Path -LiteralPath $artifact).Path
            sha256 = (Get-FileHash -LiteralPath $artifact -Algorithm SHA256).Hash.ToLowerInvariant()
            bytes = (Get-Item -LiteralPath $artifact).Length
        }
    }
    $manifest = [ordered]@{
        schema = 1
        created_utc = [DateTime]::UtcNow.ToString('o')
        configuration = $Configuration
        demo_mode = $DemoMode
        core_boot = [bool]$CoreBoot
        authored = [bool]$Authored
        cpu_profile = [bool]$CpuProfile
        authored_content_root = $AuthoredContentRoot
        generated_core_root = $GeneratedCoreRoot
        sdk_defines = @($SdkDefine)
        sdk = [ordered]@{
            revision = $sdkRevision
            submodules = $sdkSubmoduleRevisions
        }
        math = [ordered]@{ revision = $mathRevision }
        docker_image = $dockerImage
        source = [ordered]@{ revision = $revision; dirty = $dirty }
        toolchain_lock_sha256 = $lockHash
        sdk_patch_sha256 = $patchHash
        copied_inputs = $inputHashes
        source_inputs = $sourceInputHashes
        sdk_patch_diff_sha256 = $sdkPatchDiffSha256
        artifacts = $artifactRecords
        retail_memory = $validationSummary
        build_directory = (Resolve-Path -LiteralPath $runRoot).Path
    }
    $manifestPath = Join-Path $runRoot 'manifest.json'
    $manifest | ConvertTo-Json -Depth 12 | Out-File -LiteralPath $manifestPath -Encoding utf8
    Complete-Ps1NativeCache $indexPath $generatedInputs $fingerprintPath $nativeFingerprint
    Write-Output (Resolve-Path -LiteralPath $manifestPath).Path
} catch {
    # Write directly to stderr: Windows PowerShell can replace an explicit
    # `exit <code>` with 1 when a terminating Write-Error is left pending.
    [Console]::Error.WriteLine($_.Exception.Message)
    exit $failureExitCode
} finally {
    if ($null -ne $cacheLease) { $cacheLease.Dispose() }
    if ($null -ne $runLease) { $runLease.Dispose() }
}

