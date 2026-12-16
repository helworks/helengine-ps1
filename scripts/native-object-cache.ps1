function Get-Ps1SceneResultKey {
    param([string]$Fingerprint, [array]$Inputs, [string]$ToolchainHash)
    $paths = [string[]]@($Inputs | ForEach-Object { $_.sha256 + ' ' + $_.path })
    [Array]::Sort($paths, [StringComparer]::Ordinal)
    $bytes = [Text.Encoding]::UTF8.GetBytes($Fingerprint + "`n" + $ToolchainHash + "`n" + ($paths -join "`n"))
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '') }
    finally { $sha.Dispose() }
}

function Test-Ps1SceneResult {
    param([string]$Path, [string]$Key, [string]$Output, [string[]]$Names)
    if (![IO.File]::Exists($Path)) { return $false }
    $lines = [IO.File]::ReadAllLines($Path)
    if ($lines.Length -ne ($Names.Length + 1) -or $lines[0] -cne $Key) { return $false }
    for ($i = 0; $i -lt $Names.Length; $i++) {
        $file = [IO.Path]::Combine($Output, $Names[$i])
        if (![IO.File]::Exists($file)) { return $false }
        $hash = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($lines[$i + 1] -cne ($hash + ' ' + $Names[$i])) { return $false }
    }
    return $true
}

function Enter-Ps1BuildDirectory {
    param([Parameter(Mandatory=$true)][string]$Root)
    [void][IO.Directory]::CreateDirectory($Root)
    # Leave the empty file in place. Unlinking it could let two builders lock different inodes.
    $lock = Join-Path $Root '.ps1-wrapper.lock'
    try {
        return [IO.File]::Open($lock, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    } catch [IO.IOException] {
        throw "PS1 build directory busy or unavailable: $Root"
    }
}

function Get-Ps1PartitionIdentity {
    param([Parameter(Mandatory=$true)][string]$Path)
    # The module builder remaps the plan's generated root to /work/generated-core.
    # Replace only complete JSON path prefixes. Keep ownership, flags and order intact.
    $raw = [IO.File]::ReadAllText($Path)
    $root = [string]($raw | ConvertFrom-Json).generatedCoreRoot
    if ([string]::IsNullOrWhiteSpace($root)) { throw 'Missing generatedCoreRoot in PS1 partition plan.' }
    $prefix = '"' + $root.TrimEnd('\','/').Replace('\','\\')
    $raw = $raw.Replace($prefix + '/', '"/work/generated-core/').Replace($prefix + '\\', '"/work/generated-core\\')
    return $raw.Replace($prefix + '"', '"/work/generated-core"')
}

function Set-Ps1GeneratedInputTimes {
    param([string]$Root, [array]$Inputs, [string]$IndexPath)
    # GCC depfiles name paths in /work. A new generator invocation can touch every
    # header or restore old timestamps. Only the staged copies get normalized.
    $old = [Collections.Generic.Dictionary[string,string]]::new([StringComparer]::Ordinal)
    if ([IO.File]::Exists($IndexPath)) {
        foreach ($line in [IO.File]::ReadAllLines($IndexPath)) {
            if ($line -cnotmatch '^[0-9a-f]{64} generated-core/.+$') { return $false }
            $old[$line.Substring(65)] = $line.Substring(0,64)
        }
    } else { return $false }
    if ($old.Count -ne $Inputs.Count) { return $false }
    foreach ($item in $Inputs) {
        # A new path can shadow an existing include without appearing in its old depfile.
        if (!$old.ContainsKey($item.path)) { return $false }
    }
    $now = [DateTime]::UtcNow
    $stable = [DateTime]::new(2000, 1, 1, 0, 0, 0, [DateTimeKind]::Utc)
    foreach ($item in $Inputs) {
        $stamp = if ($old[$item.path] -ceq $item.sha256) { $stable } else { $now }
        [IO.File]::SetLastWriteTimeUtc([IO.Path]::Combine($Root, $item.path), $stamp)
    }
    return $true
}

function Complete-Ps1NativeCache {
    param([string]$IndexPath, [array]$Inputs, [string]$FingerprintPath, [string]$Fingerprint)
    [IO.File]::WriteAllLines($IndexPath, [string[]]@($Inputs | ForEach-Object { $_.sha256 + ' ' + $_.path }))
    [IO.File]::WriteAllText($FingerprintPath, $Fingerprint)
}

function Reset-NativeCompilerOutputs {
    <# Removes only derived compiler files before restoring the cache for the selected flags. #>
    param([Parameter(Mandatory=$true)][string]$Root)
    if(![IO.Path]::IsPathRooted($Root)){throw 'Native compiler output root must be absolute.'}
    $resolved=[IO.Path]::GetFullPath($Root).TrimEnd('\','/')
    if($resolved -eq [IO.Path]::GetPathRoot($resolved).TrimEnd('\','/')){throw 'Native compiler output root cannot be a volume root.'}
    $directory=Get-Item -LiteralPath $resolved -Force -ErrorAction Stop
    if(!$directory.PSIsContainer){throw 'Native compiler output root must be a directory.'}
    $items=@($directory)+@(Get-ChildItem -LiteralPath $resolved -Recurse -Force -ErrorAction Stop)
    if(@($items | Where-Object {($_.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0}).Count -ne 0){
        throw 'Native compiler output root must not contain reparse points.'
    }
    $files=@($items | Where-Object {!$_.PSIsContainer -and $_.Extension -in @('.o','.dep','.a')})
    foreach($file in $files){
        $target=[IO.Path]::GetFullPath($file.FullName)
        $comparison=if([IO.Path]::DirectorySeparatorChar -eq '\'){[StringComparison]::OrdinalIgnoreCase}else{[StringComparison]::Ordinal}
        if(!$target.StartsWith($resolved+[IO.Path]::DirectorySeparatorChar,$comparison)){throw 'Compiler output escapes the selected root.'}
    }
    foreach($file in $files){Remove-Item -LiteralPath $file.FullName -Force -ErrorAction Stop}
    Write-Host "Reset native compiler outputs: $($files.Count) files"
}
