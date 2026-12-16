"""Audit the independent F635/F636 memory probe against the menu movie and the two PS-EXEs."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from audit_route import Journal, MENU, PINS, verify_dense, endpoint, media, require


def audit(pair, movie, probes):
    raw = (pair/'pair.json').read_bytes()
    require(sha256(raw).hexdigest()==MENU,'unexpected pair')
    snapshots, receipts, digests, positions = {}, {}, {}, set()
    for v in 'AB':
        cue, build, site = media(pair,json.loads(raw),v)
        rows = json.loads((movie/(v+'1.json')).read_bytes())
        require(all(r['frame']==f and not r['buttons'] for f,r in enumerate(rows[:637])), 'boot inputs')
        with (probes/v/'journal.jsonl').open('rb') as stream:
            journal = Journal(stream,build['cueGraph'])
            guest = journal.start(cue.relative_to(pair).parts)
            require(guest.call('set_input',buttons=[])['applied_buttons']==[],'pad')
            for frame,count in [(635,635),(636,1)]:
                require(guest.call('step',frames=count)['frame']==frame,'boot frame')
                # Stop epochs are local to the launch. This probe advances the first 635 frames in one call.
                data = guest.call('psx_dense')
                verify_dense(data,guest.who['launch'],frame)
                require(data['memory_sha256']==rows[frame]['mem'] and data['image']==rows[frame]['image']
                        and [w['sha256'] for w in data['windows']]==rows[frame]['windows'],'boot state mismatch')
            snapshots[v] = endpoint.capture(journal,guest.who,rows[636],pins=PINS)
            receipts[v] = journal.finish()
        module = (pair/v/'modules'/site['member']).read_bytes()
        exe = (pair/v/'package/helengine_ps1.ps-exe').read_bytes()
        require(sha256(exe).hexdigest()==build['artifacts']['helengine_ps1.ps-exe'],'wrong executable')
        signature = sha256(module).digest()
        require(exe.count(signature)==1,'unbound module hash')
        offset = int.from_bytes(exe[24:28],'little')-0x80000000+exe.index(signature)-2048
        ram = snapshots[v].regions[2]
        require(0 <= offset <= len(ram)-32 and ram[offset:offset+32]==signature, 'module hash not in RAM')
        positions.add(offset)
        digests[v] = signature
    offset, = positions
    difference = endpoint.diff(snapshots['A'],snapshots['B'])
    count = sum(x!=y for x,y in zip(digests['A'],digests['B']))
    require(count>0 and difference['changedBytes']==count and not difference['registers'],
            'other boot differences')
    return dict(qualification=False, frame=636, region='ram', address=hex(offset), changedBytes=count,
                moduleSha256={v:d.hex() for v,d in digests.items()}, journals=receipts)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('pair','movie','probes'):
        parser.add_argument('--'+key,required=True,type=Path)
    print(json.dumps(audit(**vars(parser.parse_args())),indent=2))
