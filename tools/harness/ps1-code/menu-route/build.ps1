param([ValidateSet('A','B')]$Variant,[string]$Root,[string]$Attempt='run')
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\iteration\storage.ps1')
$repo=(Resolve-Path "$PSScriptRoot\..\..\..\..").Path
$engine=(Resolve-Path "$repo\..\helengine").Path
$base=[IO.Path]::GetFullPath("$repo\..\builds\helengine-ps1\ps1\cd")
$cli="$base\managed\bin\helengine.buildcli\debug\helengine.buildcli.dll"
if ((Get-FileHash $cli).Hash -ne '57117786BCF1682441B703DFB3E377617E6F0CB2FC8C8A2A6F9B642D54D85C5B') {throw 'CLI differs'}
if ($Attempt -notmatch '^[a-z0-9]+$' -or [IO.Path]::GetDirectoryName((Resolve-Path $Root).Path) -ne $storage) {throw 'Private prepared pair required'}
$image=(Get-Content "$repo\toolchain.lock.json" -Raw | ConvertFrom-Json).image.reference
docker image inspect $image --format '{{.Id}}'
if ($LASTEXITCODE) {throw 'No local image'}
if (!(git -C "$repo\third_party\nugget" status --porcelain)) {throw 'Nugget needs preparation'}
$w="$Root\$Variant\$Attempt"
$game="$Root\$Variant\game"
if (!(Test-Path "$Root\prepared.json") -or (Test-Path "$w\private-cli")) {throw 'Prepared project and unused CLI location required'}
$fixed=[IO.Path]::GetFullPath("$repo\..\builds\helengine-ps1\code-loop\managed\bin\helengine.buildcli\debug\codegen")
if ((Get-FileHash "$fixed\cs2.cpp.dll").Hash -ne 'DE40908718F8F6B4B87D32F4706B6A7F23F4C84D87A2B32C908D18F2DB56B10E') {throw 'Unexpected C++ generator'}
New-Item -ItemType Directory "$w\registry" -Force | Out-Null
New-Item -ItemType Directory "$w\private-cli" | Out-Null
Get-ChildItem (Split-Path -Parent $cli) -Exclude 'codegen' | Copy-Item -Recurse -Destination "$w\private-cli"
Copy-Item -LiteralPath $fixed -Destination "$w\private-cli\codegen" -Recurse
$cli="$w\private-cli\helengine.buildcli.dll"
$settings=Get-Content "$base\registry\platforms.json" -Raw | ConvertFrom-Json
$settings.platforms[0].generatedCoreCppRootPath=''
$settings | ConvertTo-Json -Depth 8 | Set-Content "$w\registry\platforms.json" -Encoding UTF8
$env:MSBUILDDISABLENODEREUSE='1'
$env:DOTNET_CLI_USE_MSBUILD_SERVER='0'
$env:DOTNET_PROCESSOR_COUNT='3'
$env:DOTNET_CLI_TELEMETRY_OPTOUT='1'
$env:HELENGINE_PS1_REPOSITORY_ROOT=$repo
$env:HELENGINE_ENGINE_USER_SETTINGS_ROOT="$w\registry"
$env:HELENGINE_SOURCE_ROOT=$engine
$env:HELENGINE_PS1_BUILD_RUN_ROOT="$w\native"
$env:HELENGINE_BUILD_WORKSPACE_ROOT="$w\workspace"
$env:HELENGINE_BUILD_CACHE_ROOT="$w\cache"
$env:HELENGINE_BUILD_CONFIGURATION='Release'
$env:HELENGINE_BUILD_PROFILE='release'
$env:HELENGINE_PS1_DEVELOPMENT_8MIB='0'
$env:HELENGINE_PS1_HVID_ROOT=''
$env:HELWORKS_HARNESS_WORKSPACE=$w
$env:PS1_BUILD_JOBS='5'
$env:UseArtifactsOutput='true'
$env:UseSharedCompilation='false'
$env:ArtifactsPath="$w\managed"
$env:NuGetAudit='false'
$env:RestoreSources="$HOME\.nuget\packages"
$env:PYTHONDONTWRITEBYTECODE='1'
git -C $engine rev-parse HEAD | Set-Content "$w\engine.txt"
git -C $repo rev-parse HEAD | Set-Content "$w\platform.txt"
$ErrorActionPreference='Continue'
dotnet $cli --default-font-source C:\Windows\Fonts\arial.ttf --project "$game\project.heproj" '--scenes=DemoDiscMainMenu;harness-code' --build ps1 --build-profile release --output "$w\package" *> "$w\build.log"
if ($LASTEXITCODE) {Get-Content "$w\build.log" -Tail 12; throw "CLI failed $LASTEXITCODE"}
Write-Output "$w\package"
