"""Derive Code A/B targets from the actual linked PS1 media. Never flashes or edits."""
import argparse
import json
from pathlib import Path
import re
import struct
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from artifacts import Elf, check, digest, programs
from mips import member_loads, witnesses

COMPONENT='codebase/Harness/HarnessSceneComponent.cs'
STATE='codebase/Harness/HarnessState.cs'
SCENE='scenes/diagnostics/harness-code.helen'
PIN={
 'A':'62b181ad9e6dde64c072b58942b8d56ecfa904a5fd232b2d879d5444f77dd789',
 'B':'cfc7c32f97fc8e43e44098d6a6823612a63aa701dc8742c87d08c88c15f6f491',
 STATE:'b5e61ed10c081ff3d2837e52776f5d247f3a7e5a98a1140d77e838365ff15bf3',
 SCENE:'a55921700f4968787bf249af4ee7017945c4e316ff3dd8d882851c382d2e471d',
}
GAINS={'A':3,'B':5}
METHODS=('_ZN21HarnessSceneComponent11PresentCodeEv','_ZN21HarnessSceneComponent12PresentStateEv',
         '_ZN21HarnessSceneComponent6UpdateEv')
GETTERS={'_ZN12HarnessState8get_TickEv':'tick_offset',
         '_ZN21HarnessSceneComponent9get_StateEv':'state_offset',
         '_ZN21HarnessSceneComponent12get_ScenarioEv':'scenario_offset'}


def direct_getter(code):
    """Only accept lw v0,positive_offset(a0) / jr ra / nop."""
    if len(code)==12:
        load,jump,slot=struct.unpack('<III',code)
        offset=load&0xffff
        if load>>16==0x8c82 and 0<offset<=1024 and offset%4==0 and jump==0x03e00008 and slot==0:
            return offset
    return None


def field_layout(native,cpp,images):
    """Report linked getters or separately labelled SDK object evidence for discarded getters."""
    evidence=[]
    for image in images:
        for symbol in image['symbols']:
            if symbol.get('fieldOffset'):
                evidence.append(dict(origin=image['member'],name=symbol['name'],offset=symbol['fieldOffset'],
                                     address=symbol['address'],sha256=symbol['sha256']))
    root=native.parent/'scene-module-candidates'
    report=root/'object-symbols.json'
    if report.is_file():
        for unit in json.loads(report.read_bytes())['units']:
            name=unit['sourcePath'].replace('\\','/').split('/')[-1]
            if name not in ('HarnessState.cpp','HarnessSceneComponent.cpp'):
                continue
            check(cpp[name]['sha256']==unit['sourceSha256'],'candidate source differs '+name)
            file=Path(unit['objectPath']).name
            check(re.fullmatch('[a-f0-9]{24}\\.o',file),'candidate path')
            obj=Elf((root/file).read_bytes(),relocatable=True)
            for symbol in GETTERS:
                for item in obj.functions.get(symbol,[]):
                    if item[2] in obj.relocations:
                        continue
                    code=obj.read(item)
                    offset=direct_getter(code)
                    if offset:
                        evidence.append(dict(origin=file,name=symbol,offset=offset,sha256=digest(code),
                                             objectSha256=obj.digest,reportSha256=digest(report.read_bytes())))
    layout={}
    for record in evidence:
        key=GETTERS[record['name']]
        check(layout.setdefault(key,record['offset'])==record['offset'],'conflicting field offset')
    return dict(layout=layout,evidence=evidence,complete=set(layout)==set(GETTERS.values()))


def source(assets,version):
    check(version in GAINS,'version')
    def load(name):
        f=assets/name
        check(f.is_file() and not f.is_symlink() and f.resolve().is_relative_to(assets.resolve()),name)
        return f.read_bytes()
    return source_bytes({n:load(n) for n in (COMPONENT,STATE,SCENE)},version)


def source_bytes(data,version):
    gain=GAINS[version]
    pins={name:digest(data[name]) for name in (COMPONENT,STATE,SCENE)}
    check(pins=={COMPONENT:PIN[version],STATE:PIN[STATE],SCENE:PIN[SCENE]},'unexpected source')
    check(data[SCENE].count(b'Scenario\x04\0\0\0\x06\0\0\0')==1 and
          data[SCENE].count(b'DemoDisc.Harness.HarnessSceneComponent, Harness')==1,'scenario')
    check(data[COMPONENT][526:527]==str(gain).encode(),'gain byte')
    def line(needle,name=COMPONENT):
        matches=[i for i,s in enumerate(data[name].decode('utf8').splitlines(),1) if needle in s]
        check(len(matches)==1,'source anchor '+needle)
        return matches[0]
    return dict(scenario=6,codeRevision=1,codeGain=gain,byteOffset=526,sha256=pins,
                componentLines=dict(gain=line(f'CodeGain = {gain}u;'),revision=line('CodeRevision = 1u;'),
                    update=line('public override void Update()'),advance=line('StateValue.Advance(held)'),
                    presentState=line('void PresentState()'),branch=line('Scenario == 6'),
                    presentCode=line('void PresentCode()'),result=line('result = StateValue.Tick * CodeGain + CodeRevision;'),
                    text=line('SeenText.Text = "RESULT "'),marker=line('result % 288u')),
                stateLines=dict(advance=line('void Advance(ulong held)',STATE),tick=line('Tick++;',STATE)))


def generated(native):
    directory=native/'generated-core'
    result={}
    catalog=directory/'runtime/runtime_scene_catalog_manifest.cpp'
    module=directory/'runtime/runtime_code_module_manifest.cpp'
    scenes=re.findall(r'\{\s*"([^"]+)"\s*,\s*"cooked/[^"]+"',catalog.read_text(encoding='utf-8-sig'))
    check(scenes.count('harness-code')==1,'missing Code scene')
    result['scenes']=scenes
    result['catalogSha256']=digest(catalog.read_bytes())
    result['moduleManifestSha256']=digest(module.read_bytes())
    for name in ('HarnessSceneComponent','HarnessState'):
        for suffix in ('.cpp','.hpp'):
            file=directory/(name+suffix)
            data=file.read_bytes()
            lines=data.decode('utf-8-sig').splitlines()
            anchors=[i for i,s in enumerate(lines,1) if re.search(
                r'CodeGain|CodeRevision|::PresentCode\(|::Update\(|::PresentState\(|::Advance\(|::get_Tick\(',s)]
            result[file.name]=dict(sha256=digest(data),lines=anchors)
    text=(directory/'HarnessSceneComponent.cpp').read_text(encoding='utf-8-sig')
    check(all('HarnessSceneComponent::'+n+'(' in text for n in ('Update','PresentCode','PresentState')),
          'generated methods')
    header=(directory/'HarnessSceneComponent.hpp').read_text(encoding='utf-8-sig')
    for name in ('CodeGain','CodeRevision'):
        values=re.findall(r'\b'+name+r'\s*=\s*([0-9]+)[uUlL]*\s*;',header)
        check(len(values)==1,'ambiguous generated constant '+name)
        result[name]=int(values[0])
    line,=(i for i,s in enumerate(text.splitlines(),1) if all(
        token in s for token in ('StateValue','Tick','CodeGain','CodeRevision','*','+')))
    result['resultLine']=line
    return result


def inspect(native,assets,version,raw=None):
    refs=source(assets,version)
    cpp=generated(native)
    check(cpp['CodeGain']==refs['codeGain'] and cpp['CodeRevision']==1,'C++ constants differ')
    files=native/'scene-modules/build-out'
    media={n:digest((files/n).read_bytes()) for n in
           ('helengine_ps1.bin','helengine_ps1.cue','helengine_ps1.map','scene-modules-receipt.json')}
    if raw:
        media['track2352']=digest(raw.read_bytes())
    images=[]
    candidates=[]
    for elf,image in programs(native,raw):
        symbols=[]
        for name,items in elf.functions.items():
            if 'HarnessSceneComponent' not in name and 'HarnessState' not in name:
                continue
            for pc,length,index in items:
                code=elf.read((pc,length,index))
                info=dict(name=name,address=pc,bytes=length,sha256=digest(code))
                if name in GETTERS:
                    info['fieldOffset']=direct_getter(code)
                symbols.append(info)
                if name in METHODS or name.startswith(('_ZN12HarnessState','_ZN21HarnessSceneComponent')):
                    info['possibleMemberLoads']=list(member_loads(pc,code))
                if any(name==prefix or name.startswith(prefix+'.') for prefix in METHODS):
                    for item in witnesses(pc,code,GAINS[version]):
                        candidates.append(dict(symbol=name,member=image['member'],functionSha256=digest(code),**item))
        objects=[]
        for table in (elf.objects,elf.zeroed):
            for name,items in table.items():
                if name not in ('_ZTV21HarnessSceneComponent','_ZTV12HarnessState',
                                '_ZZ4mainE4host','helengine_ps1_frame_diagnostics','_ZN21HarnessSceneComponent8CodeGainE'):
                    continue
                for pc,length,index in items:
                    item=dict(name=name,address=pc,bytes=length)
                    if name.startswith('_ZTV'):
                        data=elf.read((pc,length,index))
                        check(length>=12 and not any(data[:4]),'unexpected vtable header')
                        item.update(vptr=pc+8,sha256=digest(data))
                    if name=='helengine_ps1_frame_diagnostics':
                        check(elf.read((pc,length,index))==struct.pack('<8I',0x48454650,0,1,0,0,0,0,0),
                              'unexpected diagnostics ABI')
                        item.update(completedFrames=pc+12,vblank=pc+16)
                    objects.append(item)
        images.append(dict(**image,symbols=symbols,objects=objects))
    receipt=json.loads((files/'scene-modules-receipt.json').read_bytes())
    check(receipt['sceneCount']==len(cpp['scenes']),'scene count')
    return dict(version=version,source=refs,generated=cpp,media=media,images=images,candidates=candidates,
                fields=field_layout(native,cpp,images),
                heapStart=receipt['heapStart'],heapCeiling=receipt['heapCeiling'],
                qualification=False)


def pair(a,b):
    check((a['version'],b['version'])==('A','B'),'build order')
    check(a['media']['helengine_ps1.bin']!=b['media']['helengine_ps1.bin'],'identical media')
    for build in (a,b):
        check(len(build['candidates'])==1,'ambiguous or missing arithmetic '+build['version'])
    x,y=(r['candidates'][0] for r in (a,b))
    check(x['symbol']==y['symbol'] and (x['gain'],y['gain'])==(3,5) and
          x['functionSha256']!=y['functionSha256'] and x['opcode']!=y['opcode'],'unproven gain delta')
    return dict(A=x,B=y,qualification=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for v in 'AB':
        parser.add_argument('--'+v,nargs=2,type=Path,metavar=('NATIVE','ASSETS'))
        parser.add_argument('--track-'+v,type=Path)
    args=vars(parser.parse_args())
    builds={v:inspect(*args[v],v,args['track_'+v]) for v in 'AB' if args[v]}
    check(builds,'supply --A or --B')
    if len(builds)==2:
        builds['targets']=pair(builds['A'],builds['B'])
    print(json.dumps(builds,indent=2))
