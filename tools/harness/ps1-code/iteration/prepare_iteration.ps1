# Prepare a fresh, isolated PS1 Code project. Reuse the same project for A and B.
[CmdletBinding()]
param([string]$DemoDisc = 'C:\dev\helprojs\demodisc')
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'storage.ps1')
$workspace = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..\..\..'))
$repo = Join-Path $workspace 'helengine-ps1'
$engine = Join-Path $workspace 'helengine'
$w = Join-Path $workspace 'builds\helengine-ps1\code-loop'
$proj = Join-Path $w 'game'
$out = Join-Path $w 'managed'
if (Test-Path -LiteralPath $proj) { throw "PS1 project already exists at $proj. Use run_iteration.ps1." }
if (!(Test-Path -LiteralPath "$DemoDisc\project.heproj" -PathType Leaf)) { throw 'Missing Demo Disc project.' }
[void][IO.Directory]::CreateDirectory($w)
$lease = [IO.File]::Open("$w\.iteration.lock",'OpenOrCreate','ReadWrite','None')
Push-Location $repo
try {
    $env:MSBUILDDISABLENODEREUSE='1'
    $env:DOTNET_CLI_USE_MSBUILD_SERVER='0'
    $env:DOTNET_PROCESSOR_COUNT='3'
    $flags=@('-m:3','-nodeReuse:false','-p:UseSharedCompilation=false','-p:UseArtifactsOutput=true','-p:NuGetAudit=false','--source',"$HOME\.nuget\packages",'-v:q')
    foreach ($item in @("$engine\tools\build-cli\helengine.buildcli.csproj","$repo\builder\helengine.ps1.builder.csproj")) {
        $log=Join-Path $w ([IO.Path]::GetFileNameWithoutExtension($item) + '.log')
        dotnet build $item @flags "-p:ArtifactsPath=$out" *> $log
        if ($LASTEXITCODE) { throw "Managed build failed. See $log" }
    }
    dotnet publish "$workspace\csharpcodegen\codegen\codegen.csproj" @flags "-p:ArtifactsPath=$w\cg" -c Release -o "$out\bin\helengine.buildcli\debug\codegen" *> "$w\codegen.log"
    if ($LASTEXITCODE) { throw "Codegen build failed. See $w\codegen.log" }
    [void][IO.Directory]::CreateDirectory($proj)
    foreach ($d in @('assets','settings','platforms','helenui','tools')) {
        robocopy "$DemoDisc\$d" "$proj\$d" /E /XJ /R:1 /W:1 /NFL /NDL /NJH /NJS /NP /XD .generated-build .git obj bin __pycache__
        if ($LASTEXITCODE -ge 8) { throw "Could not copy $d" }
    }
    Copy-Item -LiteralPath "$DemoDisc\project.heproj" -Destination "$proj\project.heproj"
    $version = (Get-Content "$proj\project.heproj" -Raw | ConvertFrom-Json).requiredEngineVersion
    [void][IO.Directory]::CreateDirectory("$w\registry")
    $platform = @{
        engineVersion=$version
        platformId='ps1'
        displayName='PlayStation'
        builderAssemblyPath="$out\bin\helengine.ps1.builder\debug\helengine.ps1.builder.dll"
        playerSourceRootPath=$repo
        generatedCoreCppRootPath=''
        pluginManifestPath=''
    }
    @{platforms=@($platform)} | ConvertTo-Json -Depth 6 | Out-File "$w\registry\platforms.json" -Encoding utf8
    Write-Output "Project ready in $proj"
} finally {
    Pop-Location
    $lease.Dispose()
}
