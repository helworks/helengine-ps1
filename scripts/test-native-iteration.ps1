[CmdletBinding()]
param()
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'native-object-cache.ps1')
$base = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\builds\helengine-ps1\iteration-tests'))
$root = [IO.Directory]::CreateDirectory((Join-Path $base ([guid]::NewGuid().ToString('N')))).FullName
$other = Join-Path $root 'other'
$first = Enter-Ps1BuildDirectory $root
try {
    $independent = Enter-Ps1BuildDirectory $other
    $independent.Dispose()
    $blocked = $false
    try { $duplicate = Enter-Ps1BuildDirectory $root; $duplicate.Dispose() }
    catch { if ($_.Exception.Message -notlike '*busy or unavailable*') { throw }; $blocked = $true }
    if (!$blocked) { throw 'A second invocation entered the same directory.' }
} finally { $first.Dispose() }
(Enter-Ps1BuildDirectory $root).Dispose()

$plan = Join-Path $root 'plan.json'
function Get-TestPlan([string]$Path, [string]$Name = 'a.cpp') {
    $value = [ordered]@{generatedCoreRoot=$Path; residentSources=@("$Path/$Name"); unitOwners=@{"$Path/$Name"='resident'}}
    [IO.File]::WriteAllText($plan, ($value | ConvertTo-Json))
    return Get-Ps1PartitionIdentity $plan
}
foreach ($path in @('/workspace/cache', 'C:\work space\cache')) {
    $a = Get-TestPlan "$path/A"
    if ($a -cne (Get-TestPlan "$path/B")) { throw 'Root-only move changed partition identity.' }
    if ($a -ceq (Get-TestPlan "$path/B" 'b.cpp')) { throw 'Source replacement failed to invalidate partition.' }
}
$generated = [IO.Directory]::CreateDirectory((Join-Path $root 'generated-core')).FullName
$index = Join-Path $root 'index'
$fingerprint = Join-Path $root 'fingerprint'
$header = Join-Path $generated 'header.hpp'
$source = Join-Path $generated 'main.cpp'
[IO.File]::WriteAllText($header,'before')
[IO.File]::WriteAllText($source,'stable')
function Get-TestInputs {
    foreach ($file in @($header,$source)) {
        [ordered]@{path='generated-core/' + [IO.Path]::GetFileName($file);sha256=(Get-FileHash -LiteralPath $file).Hash.ToLowerInvariant()}
    }
}
$inputs = @(Get-TestInputs)
if (Set-Ps1GeneratedInputTimes $root $inputs $index) { throw 'Accepted missing index.' }
Complete-Ps1NativeCache $index $inputs $fingerprint 'test'
$barrier = [DateTime]::UtcNow.AddSeconds(-1)
[IO.File]::WriteAllText($header,'after')
[IO.File]::SetLastWriteTimeUtc($header,$barrier.AddYears(-1))
[IO.File]::SetLastWriteTimeUtc($source,$barrier.AddYears(1))
$changed = @(Get-TestInputs)
if (!(Set-Ps1GeneratedInputTimes $root $changed $index)) { throw 'Rejected header edit.' }
if ([IO.File]::GetLastWriteTimeUtc($header) -le $barrier) { throw 'Missed backdated change.' }
if ([IO.File]::GetLastWriteTimeUtc($source) -ge $barrier) { throw 'Recompiled identical source.' }
if (Set-Ps1GeneratedInputTimes $root @($inputs[0]) $index) { throw 'Missing file accepted.' }
$changed[0].path = 'generated-core/replacement.hpp'
if (Set-Ps1GeneratedInputTimes $root $changed $index) { throw 'Renamed file accepted.' }
[IO.File]::WriteAllText($index,'broken')
if (Set-Ps1GeneratedInputTimes $root $inputs $index) { throw 'Corrupt index accepted.' }
$names = @('disc.bin','disc.cue','metadata.json','code.elf','game.ps-exe','code.map','receipt.json')
$result = Join-Path $root 'scene-result.sha256'
$key = Get-Ps1SceneResultKey 'flags' $inputs 'toolchain'
if ($key -cne (Get-Ps1SceneResultKey 'flags' @($inputs[1],$inputs[0]) 'toolchain')) { throw 'Enumeration order changed result key.' }
if ($key -ceq (Get-Ps1SceneResultKey 'flags' @(Get-TestInputs) 'toolchain')) { throw 'Header edit lost.' }
if ($key -ceq (Get-Ps1SceneResultKey 'flags' $inputs 'new')) { throw 'Toolchain edit lost.' }
if ($key -ceq (Get-Ps1SceneResultKey 'new' $inputs 'toolchain')) { throw 'Flag edit lost.' }
$lines = @($key)
foreach ($name in $names) {
    $file = Join-Path $other $name
    [IO.File]::WriteAllText($file,$name)
    $lines += (Get-FileHash -LiteralPath $file).Hash.ToLowerInvariant() + ' ' + $name
}
[IO.File]::WriteAllLines($result,[string[]]$lines)
if (!(Test-Ps1SceneResult $result $key $other $names)) { throw 'Valid scene rejected.' }
if (Test-Ps1SceneResult $result 'other' $other $names) { throw 'Wrong key accepted.' }
if (Test-Ps1SceneResult $result $key $root $names) { throw 'Missing files accepted.' }
foreach ($name in $names) {
    $file = Join-Path $other $name
    [IO.File]::WriteAllText($file,'tampered')
    if (Test-Ps1SceneResult $result $key $other $names) { throw "Tampered $name accepted." }
    [IO.File]::WriteAllText($file,$name)
}
$errors = $null
[void][Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot 'build.ps1'), [ref]$null, [ref]$errors)
if ($errors.Count) { throw ($errors | Out-String) }
Write-Output 'PASS PS1 native cache, partition identity, directory leases and wrapper syntax.'
