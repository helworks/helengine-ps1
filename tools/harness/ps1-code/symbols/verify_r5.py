"""Offline regeneration check for targets.json on the original R5 pair only."""
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from artifacts import check
from ps1_symbols import inspect,pair


def verify(directory):
    pins=json.loads((HERE/'targets.json').read_bytes())
    media=pins['media']
    expected=pins['symbols']
    builds=[]
    discs=[]
    for v in ('A','B'):
        run=directory/v
        native=run/'native'
        result=inspect(native,run/'demodisc/assets',v)
        builds.append(result)
        image,=result['images']
        wanted=pins['builds'][v]
        generated=result['generated']
        check(generated['resultLine']==184 and generated['HarnessSceneComponent.cpp']['sha256']==media['componentCppSha256'],'generated result')
        check(image['member']=='BOOT.EXE' and image['base']==media['loadBase']
              and image['elfSha256']==wanted['elf'] and image['memberSha256']==wanted['exe']
              and image['sections']['.text']['sha256']==wanted['text']
              and image['sections']['.text']['bytes']==media['textBytes'],'linked code')
        for name,pin in [('helengine_ps1.bin',wanted['disc']),('helengine_ps1.cue',media['cueSha256']),
                         ('helengine_ps1.map',media['mapSha256']),('scene-modules-receipt.json',media['receiptSha256'])]:
            check(result['media'][name]==pin,name)
        check(result['fields']['layout']==pins['layout'] and result['fields']['complete'],'fields')
        check(wanted['componentObject'] in [e.get('objectSha256') for e in result['fields']['evidence']],'compilation object')
        objects={o['name']:o for o in image['objects']}
        check(objects['_ZTV21HarnessSceneComponent']['vptr']==expected['vptrComponent']
              and objects['_ZTV12HarnessState']['vptr']==expected['vptrState']
              and objects['helengine_ps1_frame_diagnostics']['completedFrames']==expected['completedFrames'],'runtime symbols')
        out=native/'scene-modules/build-out'
        exe=(out/'helengine_ps1.ps-exe').read_bytes()
        disc=(out/'helengine_ps1.bin').read_bytes()
        discs.append(disc)
        check(len(exe)==media['exeBytes'] and disc.count(exe)==1 and disc.index(exe)==media['exeOffsetInDisc'],'exe placement')
    check(len(discs[0])==len(discs[1]) and [i for i,(x,y) in enumerate(zip(*discs)) if x!=y]==media['changedDiscBytes'],'disc delta')
    targets=pair(*builds)
    check(targets==dict(pins['targets'],qualification=False),'witnesses')
    return targets


if __name__=='__main__':
    if len(sys.argv)!=2:
        raise SystemExit('Supply the freestanding directory containing the original A and B runs')
    print(json.dumps(verify(Path(sys.argv[1])),indent=2))
