"""Compile the recorded PS1 Code gain edit with the published local C# converter."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import xml.etree.ElementTree as ET


PS1_OPTIONS = """runtime-specialization=ps1-embedded-archive
generated-math-convention=engine-row-vector
pointer-size-bytes=4
load-native-runtime-metadata=false
scene-code-modules=true
codegen-header-template-definitions=true
codegen-module-lifetime-pins=true
codegen-use-std-string=false
codegen-use-std-vector=false
codegen-use-std-unordered-map=false
codegen-use-std-unordered-set=false
codegen-use-std-shared-ptr=false
codegen-use-std-function=false
codegen-use-std-chrono=false
codegen-use-rtti=true
codegen-use-exceptions=false
codegen-use-std-math=false
codegen-runtime-math-header=Ps1Math.hpp
codegen-use-hosted-file-system=false
codegen-runtime-provider-header=Ps1RuntimeProvider.hpp
codegen-compact-native-exception-messages=true""".splitlines()


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Converter:
    def __init__(self, base, temp, reference, profile=None):
        self.base = base
        self.reference = reference
        self.temp = temp
        slot = base/'code-iteration'
        self.tool = slot/'managed/bin/helengine.buildcli/debug/codegen/codegen.exe'
        self.catalog = base.parents[1]/'helengine/engine/helengine.editor/codegen/features/helengine-feature-catalog.json'
        if profile:
            project = profile/'Harness.csproj'
            source = profile
        else:
            project, = (slot/'cache/v2').glob('*/b/ps1/Release/release/build-graph/code-projects/Harness/Harness.csproj')
            source = slot/'game/assets/codebase/Harness'
        self.source = temp/'sources'
        self.source.mkdir()
        self.component = self.source/'HarnessSceneComponent.cs'
        self.original = (source/'HarnessSceneComponent.cs').read_bytes()
        state = (source/'HarnessState.cs').read_bytes()
        self.original_state = state
        require(hashlib.sha256(state).hexdigest() == reference['A']['source']['sha256']['codebase/Harness/HarnessState.cs'],
                'unexpected state')
        (self.source/'HarnessState.cs').write_bytes(state)
        (self.source/'GlobalUsings.g.cs').write_bytes(project.with_name('GlobalUsings.g.cs').read_bytes())
        tree = ET.parse(project)
        if profile:
            for item in tree.findall('ItemGroup/Reference'):
                name = item.attrib['HintPath']
                require(name == Path(name).name and name.endswith('.dll'), 'bad reference name')
                item.set('HintPath', str(profile/'references'/name))
        tree.find('./PropertyGroup/BaseIntermediateOutputPath').text = str(temp/'obj') + os.sep
        group, = [g for g in tree.findall('ItemGroup') if g.find('Compile') is not None]
        group.clear()
        for name in ('GlobalUsings.g.cs','HarnessSceneComponent.cs','HarnessState.cs'):
            ET.SubElement(group,'Compile',Include=str(self.source/name))
        self.project = temp/'Harness.csproj'
        tree.write(self.project, encoding='utf-8')
        self.env = dict(os.environ, TEMP=str(temp), TMP=str(temp), NuGetAudit='false',
                        RestoreSources=str(Path.home()/'.nuget/packages'), DOTNET_PROCESSOR_COUNT='3',
                        DOTNET_CLI_USE_MSBUILD_SERVER='0', MSBUILDDISABLENODEREUSE='1')
        self.index = 0

    def convert(self, version):
        begin = time.monotonic()
        info = self.reference[version]['source']
        data = bytearray(self.original)
        data[info['byteOffset']] = ord(str(info['codeGain']))
        require(hashlib.sha256(data).hexdigest() == info['sha256']['codebase/Harness/HarnessSceneComponent.cs'],
                'unexpected source change')
        output = self.emit(data, self.original_state)
        recorded = self.base/('link-singleA' if version == 'A' else 'link-editB')/'native/generated-core'
        for name in ('HarnessSceneComponent.cpp','HarnessSceneComponent.hpp','HarnessState.cpp','HarnessState.hpp'):
            require((output/name).read_bytes() == (recorded/name).read_bytes(), 'unexpected generated file ' + name)
        header = (output/'HarnessSceneComponent.hpp').read_bytes()
        return {'variant': version, 'header': base64.b64encode(header).decode(),
                'conversionMs': round(1000*(time.monotonic()-begin))}

    def emit(self, component, state, worker=None):
        self.component.write_bytes(component)
        (self.source/'HarnessState.cs').write_bytes(state)
        self.index += 1
        output = self.temp/('output-' + str(self.index))
        if worker is None:
            result = subprocess.run(self.command(output), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    env=self.env, timeout=120)
            require(result.returncode == 0, result.stdout.decode(errors='replace')[-1300:])
        else:
            worker.convert(output)
        report = json.loads((output/'cpp-conversion-report.json').read_bytes())
        require(not report['hasErrors'] and report['emittedTypeCount'] == 2, 'conversion failed')
        return output

    def command(self, output):
        command = [self.tool, '--cpp', '--project', self.project, '--output', output,
                   '--feature-catalog', self.catalog, '--platform', 'ps1',
                   '--set','include-project-defined-preprocessor-symbols=true',
                   '--language','cpp','--endianness','little']
        for option in PS1_OPTIONS:
            command += ['--set', option]
        return command
