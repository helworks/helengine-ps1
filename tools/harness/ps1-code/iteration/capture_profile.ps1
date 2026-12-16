# Build and capture a new resident PS1 gameplay profile from an isolated copy of the prepared DemoDisc.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidatePattern('^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$')]
    [string]$ProfileName
)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'storage.ps1')
$workspace = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..\..\..'))
$repo = Join-Path $workspace 'helengine-ps1'
$base = Join-Path $workspace 'builds\helengine-ps1'
$slot = Join-Path $base 'code-iteration'
$w = Join-Path $storage ('cli-' + [guid]::NewGuid().ToString('N').Substring(0,8))
if (Test-Path -LiteralPath "$base\gameplay-profiles\$ProfileName") { throw 'Profile already exists' }
if ($env:HELENGINE_PS1_DEVELOPMENT_8MIB -eq '1' -or $env:HELENGINE_PS1_CPU_PROFILE -eq '1') {
    throw 'This capture expects a retail PS1 without CPU profiling.'
}
Push-Location $repo
try {
    $env:MSBUILDDISABLENODEREUSE='1'
    $env:DOTNET_CLI_USE_MSBUILD_SERVER='0'
    $env:DOTNET_PROCESSOR_COUNT='3'
    $env:HELENGINE_PS1_REPOSITORY_ROOT=$repo
    $env:HELENGINE_ENGINE_USER_SETTINGS_ROOT="$w\registry"
    $env:HELENGINE_SOURCE_ROOT=Join-Path $workspace 'helengine'
    $env:HELENGINE_PS1_BUILD_RUN_ROOT="$w\native"
    $env:HELENGINE_BUILD_WORKSPACE_ROOT="$w\workspace"
    $env:HELENGINE_BUILD_CACHE_ROOT="$w\cache"
    $env:HELENGINE_BUILD_CONFIGURATION="Release"
    $env:HELENGINE_BUILD_PROFILE="release"
    $env:HELWORKS_HARNESS_WORKSPACE=$w
    $env:PS1_BUILD_JOBS="4"
    $env:UseArtifactsOutput="true"
    $env:UseSharedCompilation="false"
    $env:ArtifactsPath="$w\managed"
    $env:NuGetAudit='false'
    $env:RestoreSources="$HOME\.nuget\packages"
    $cli="$slot\managed\bin\helengine.buildcli\debug\helengine.buildcli.dll"
    if($env:HELENGINE_PS1_HVID_ROOT){throw 'unexpected external HVID'}
    if(Test-Path -LiteralPath $w){throw 'output exists'}
    [void][IO.Directory]::CreateDirectory("$w\registry")
    foreach($d in @('assets','settings','platforms','helenui','tools')){
     robocopy "$slot\game\$d" "$w\game\$d" /E /XJ /R:1 /W:1 /NFL /NDL /NJH /NJS /NP /XD .generated-build .git obj bin __pycache__
     if ($LASTEXITCODE -ge 8) { throw "Copy failed $d" }
    }
    Copy-Item -LiteralPath "$slot\game\project.heproj" -Destination "$w\game\project.heproj"
    $reg=Get-Content "$slot\registry\platforms.json" -Raw|ConvertFrom-Json
    $reg.platforms[0].builderAssemblyPath="$w\managed\bin\helengine.ps1.builder\debug\helengine.ps1.builder.dll"
    $reg|ConvertTo-Json -Depth 6|Out-File "$w\registry\platforms.json" -Encoding utf8
    dotnet build "$repo\builder\helengine.ps1.builder.csproj" -m:3 -nodeReuse:false -p:UseSharedCompilation=false -p:UseArtifactsOutput=true -p:NuGetAudit=false --source "$HOME\.nuget\packages" -v:q "-p:ArtifactsPath=$w\managed" *> "$w\builder.log"
    if ($LASTEXITCODE){Get-Content "$w\builder.log" -Tail 8;throw 'Builder failed'}
    $label='freshA'
    if(Test-Path -LiteralPath "$w\$label.log"){throw 'log exists'}
    $watch=[Diagnostics.Stopwatch]::StartNew()
    $ErrorActionPreference='Continue'
    dotnet $cli --default-font-source C:\Windows\Fonts\arial.ttf --project "$w\game\project.heproj" --scenes=harness-code --build ps1 --build-profile release --output "$w\package" *> "$w\$label.log"
    $result=$LASTEXITCODE
    $watch.Stop()
    $ErrorActionPreference='Stop'
    [IO.File]::WriteAllText("$w\$label.ms",$watch.ElapsedMilliseconds.ToString())
    Write-Output "$label ms=$($watch.ElapsedMilliseconds) exit=$result"
    Get-Content "$w\$label.log" -Tail 8|ForEach-Object {$_.Substring(0,[Math]::Min(225,$_.Length))}
    if($result){throw "CLI failed. See $w\$label.log"}
    py -3.11 -B "$PSScriptRoot\build_profile.py" "$w" "$ProfileName" --label "$label"
    if ($LASTEXITCODE) { throw 'Profile verification failed' }
} finally {
    Pop-Location
}
