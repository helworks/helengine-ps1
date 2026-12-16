param(
    [Parameter(Mandatory)][string]$WorkRoot,
    [switch]$Tools, [switch]$Author, [switch]$Build, [switch]$MenuFirst
)
$ErrorActionPreference = 'Stop'
if (!(Test-Path -LiteralPath $WorkRoot -PathType Container) -or
    !((Resolve-Path -LiteralPath $WorkRoot).Path.StartsWith('C:\sweet-temp\agent-'))) { throw 'Pass a Sweet Storage lease' }
$env:TMP=$env:TEMP=$WorkRoot
$env:PYTHONDONTWRITEBYTECODE='1'
$P=Split-Path -Parent $PSScriptRoot
$E='C:\dev\helworks\helengine'
$D='C:\dev\helprojs\demodisc'
$B='C:\dev\helworks\builds\helengine-ps1\ps1\cd'
$env:HELENGINE_SOURCE_ROOT=$E
$env:HELENGINE_PS1_REPOSITORY_ROOT=$P
$env:HELENGINE_ENGINE_USER_SETTINGS_ROOT="$B\registry"
$env:HELENGINE_BUILD_WORKSPACE_ROOT="$B\workspace"
$env:HELENGINE_BUILD_CACHE_ROOT="$B\cache"
$env:HELENGINE_BUILD_PROFILE='release'
$env:HELENGINE_BUILD_CONFIGURATION='Release'
$env:HELENGINE_PS1_BUILD_RUN_ROOT="$B\native"
$env:HELENGINE_PS1_DEVELOPMENT_8MIB='0'
$env:HELENGINE_PS1_HVID_ROOT=''
$env:PS1_BUILD_JOBS='6'
$env:UseArtifactsOutput='true'
$env:ArtifactsPath="$B\managed"
$hostRoot="$B\managed\bin\helengine.buildcli\debug"
$cli=@("$hostRoot\helengine.buildcli.dll",'--default-font-source',"$D\assets\fonts\Fredoka.ttf",'--project',"$D\project.heproj")
function Invoke-CDTool([string]$Name,[string[]]$Arguments) {
    $log="$B\$Name.log"
    $ErrorActionPreference='Continue'
    & dotnet @Arguments *> $log
    $ErrorActionPreference='Stop'
    if ($LASTEXITCODE) { Get-Content $log -Tail 16 | ForEach-Object { $_.Substring(0,[Math]::Min(380,$_.Length)) }; throw "$Name failed ($LASTEXITCODE)" }
    Write-Output "$Name OK"
}
[IO.Directory]::CreateDirectory("$B\registry") | Out-Null
[IO.Directory]::CreateDirectory("$B\generated-core") | Out-Null
$revision=git -C $E rev-parse HEAD
if ($Tools) {
    $flags=@('--artifacts-path',"$B\managed",'-p:RunAnalyzers=false','-p:NuGetAudit=false','-m:5')
    Invoke-CDTool cli (@('build',"$E\tools\build-cli\helengine.buildcli.csproj")+$flags)
    Invoke-CDTool builder (@('build',"$P\builder\helengine.ps1.builder.csproj")+$flags)
    Invoke-CDTool codegen @('publish',"$E\engine\vendor\csharpcodegen\codegen\codegen.csproj",'-c','Release','--artifacts-path',"$B\generator",'-o',"$hostRoot\codegen",'-p:NuGetAudit=false','-p:RunAnalyzers=false','-m:5')
    $registry=@{platforms=@(@{platformId='ps1';displayName='PlayStation';playerSourceRootPath=$P
        pluginManifestPath='';generatedCoreCppRootPath="$B\generated-core"
        builderAssemblyPath="$B\managed\bin\helengine.ps1.builder\debug\helengine.ps1.builder.dll"
        engineVersion=(Get-Content "$D\project.heproj" -Raw | ConvertFrom-Json).requiredEngineVersion})}
    $registry | ConvertTo-Json -Depth 4 | Set-Content "$B\registry\platforms.json" -Encoding UTF8
}
if ($Author) {
    Invoke-CDTool author ($cli+@('--editor-command','benchmarks.generate-cd'))
    Invoke-CDTool menu ($cli+@('--editor-command','menu.regenerate-desktop-demo-disc-menu'))
}
if ($Build) {
    $scenes=if ($MenuFirst) {'DemoDiscMainMenu;benchmark_cd'} else {'benchmark_cd;DemoDiscMainMenu'}
    @{engine=$revision;ps1=(git rev-parse HEAD);demo=(git -C $D rev-parse HEAD);codegen=(git -C "$E\engine\vendor\csharpcodegen" rev-parse HEAD);scenes=$scenes} | ConvertTo-Json | Set-Content "$B\revisions.json" -Encoding UTF8
    Invoke-CDTool disc ($cli+@("--scenes=$scenes",'--build','ps1','--build-profile','release','--output',"$B\package"))
}
