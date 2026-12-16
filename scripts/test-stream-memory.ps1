[CmdletBinding()]
param([string] $OutputRoot = 'C:/dev/helworks/builds/helengine-ps1/stream-memory')
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repo = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$allowed = [IO.Path]::GetFullPath('C:/dev/helworks/builds/helengine-ps1').TrimEnd('\') + '\'
$base = [IO.Path]::GetFullPath($OutputRoot)
if (-not $base.StartsWith($allowed, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Output must be in the PS1 build workspace.'
}
$output = Join-Path $base ('check-' + [guid]::NewGuid().ToString('N').Substring(0,12))
New-Item -ItemType Directory -Path $output | Out-Null
Write-Output $output
$image = (Get-Content -LiteralPath (Join-Path $repo 'toolchain.lock.json') -Raw | ConvertFrom-Json).image.reference
$common = @('run', '--rm', '--network', 'none', '--mount', "type=bind,source=$repo,target=/repo,readonly",
    '--mount', "type=bind,source=$output,target=/proof", '--workdir', '/proof', $image)
function Invoke-StreamCheck([string] $Name, [string[]] $Arguments) {
    $log = Join-Path $output "$Name.log"
    $ErrorActionPreference = 'Continue'
    & docker @common @Arguments *> $log
    if ($LASTEXITCODE -ne 0) {
        Get-Content -LiteralPath $log -Tail 32
        throw "Failure running $Name. See $log"
    }
}
$checks = @('Ps1InlineFramePages','Ps1FramePages','Ps1StreamPages','Ps1Delta16','Ps1RecordPool','Ps1Indexed16')
foreach ($test in $checks) {
    $compile = @('g++','-std=c++20','-O1','-g','-DPS1_PC_PORT','-fno-omit-frame-pointer',
        '-fsanitize=address,undefined','-fno-sanitize-recover=all',
        '-I/repo/tests/host/packet-overflow-spy','-I/repo/src',"/repo/tests/host/$($test)Tests.cpp")
    if ($test -eq 'Ps1FramePages') { $compile += '/repo/src/platform/ps1/rendering/Ps1FrameContext.cpp' }
    Invoke-StreamCheck "$test-build" ($compile + @('-o',"/proof/$test"))
    Invoke-StreamCheck "$test-run" @("/proof/$test")
    Write-Output "OK $test"
}
foreach ($codec in 'Delta16','Indexed16') {
    Invoke-StreamCheck "$codec-roundtrip" @('python3', '-B', "/repo/scripts/test-ps1-$($codec.ToLowerInvariant()).py", "/proof/Ps1$codec")
    Get-Content -LiteralPath (Join-Path $output "$codec-roundtrip.log")
}
[ordered]@{ passed=$true; checks=$checks; roundtrip=@('Delta16','Indexed16')
    sanitizers=@('AddressSanitizer','UndefinedBehaviorSanitizer'); toolchain=$image } |
    ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $output 'checks.json') -Encoding utf8
