"""Bind live timeline events to the independently replayed MCP journals and guest frames."""
from hashlib import sha256
import json
from pathlib import Path
import struct

from audit_route import MENU, identity_plan, require
from proof_timeline import LABELS, boundary, guest_time


def responses(path):
    """Extract the image receipts and nine frozen reads, before the endpoint dump."""
    for line in path:
        item = json.loads(line)
        if item['tool'] in ('screenshot','read_memory_batch'):
            yield item['tool'],item['response']


def verify_point(item, count, run_id, expected, kind, at, **fields):
    require(item['runId']==run_id and item['raw']==expected,f'wrong raw evidence e{count}')
    event = item['event']
    values = dict(id=f'e{count}',type=kind,frame=at,t=guest_time(expected['label'],at))
    values.update(fields)  # Step/input commands start on the preceding frozen frame.
    if kind in ('note','check'):
        for k in ('what','whatEn','whatEs'):
            require(isinstance(event[k],str) and event[k].strip(),'missing event text')
            values[k] = event[k]
    require(event==values,f'wrong event e{count}')
    return event['id']


def verify_events(folder, pair, stdio):
    """Run alongside audit_route.audit(video=True); never write or repair an event."""
    start = json.loads((folder/'start.json').read_bytes())
    policy = Path(__file__).with_name('policy-v1.json').read_bytes()
    required = json.loads(policy)['requiredChecks']
    media = (pair/'pair.json').read_bytes()
    require(start['runId']==folder.name and sha256(media).hexdigest()==start['manifestSha256']==MENU
            and start['policySha256']==sha256(policy).hexdigest(),'run header mismatch')
    rpc = [json.loads(line)['result'] for line in stdio.read_bytes().splitlines()]
    recorded = sha256((folder/'recording.json').read_bytes()).hexdigest()
    launches = [rpc[i]['structuredContent'] for i in (2,12,13,14)]
    require(len(set(x['generation'] for x in launches))==4,'launch reuse')
    h = sha256()
    count = 0
    checked = []

    def take(kind, at, payload, **fields):
        nonlocal count
        line = next(stream,b'')
        require(line,'missing event')
        h.update(line)
        count += 1
        item = json.loads(line)
        expected = dict(payload,label=label,generation=status['generation'],
                        cueGraph=build['cueGraph'],recordingId=rid)
        return verify_point(item,count,folder.name,expected,kind,at,**fields)

    def check(name, evidence, requirement=None):
        checked.append(name)
        fields = dict(requirement=requirement) if requirement else {}
        take('check',f,evidence,checkId=name,ok=True,evidence=evidence,**fields)

    def memory():
        kind, reply = next(replies)
        require(kind=='read_memory_batch','expected a frozen memory read')
        return bytes.fromhex(reply['reads'][0]['hex'])

    with (folder/'events.jsonl').open('rb') as stream:
        for label,status in zip(LABELS,launches):
            build = json.loads(media)['variants'][label[0]]
            require(status['cueGraph']==build['cueGraph'] and status['recording_id']==recorded,'recording')
            rid = None if label=='A1' else recorded
            rows = json.loads((folder/(label+'.json')).read_bytes())
            require(len(rows)==3301,'frame count')
            if label!='A1':
                take('restart',0,dict(state=rows[0]['combined']),tEnd=guest_time(label,0))
            take('note',0,dict(row=rows[0],elf=build['images'][0]['elfSha256']))
            plan = identity_plan(pair,build)
            old = []
            with (folder/label/'journal.jsonl').open('rb') as journal:
                replies = responses(journal)
                for f,row in enumerate(rows[1:],1):
                    kind,shot = next(replies)
                    require(kind=='screenshot','missing shot')
                    keys = row['buttons']
                    if old!=keys:
                        take('input',f,dict(mask=row['appliedMask']),buttons=keys or old,
                             action='press' if keys else 'release',frame=f-1,tEnd=guest_time(label,f))
                        old = keys
                    take('step',f,dict(row=dict(row,game=None),shot=shot),frame=f-1,frameAfter=f,
                         frames=1,buttons=keys,tEnd=boundary(label,f))
                    key = label + ('.boot.' if f<=2440 else '.menu.' if f<=2799 else '.scene.')
                    if f in (1200,2440,2700,2799,3230,3300):
                        diag = list(struct.unpack('<8I',memory()))
                        eid = take('note',f,dict(diagnostics=diag))
                        if f in (1200,2700,3230):
                            before,begin = diag[3],eid
                        else:
                            require(diag[3]>before,'counter stalled')
                            check(key+'counter',dict(kind='counter',before=before,after=diag[3],
                                                     beforeEventId=begin,afterEventId=eid))
                    if f in plan:
                        _,address,expected = plan[f]
                        observed = memory()
                        require(observed==expected and address<=row['pc']<address+len(expected),'code mismatch')
                        check(key+'code',dict(kind='code',expectedSha256=sha256(expected).hexdigest(),
                                              actualSha256=sha256(observed).hexdigest(),bytesCompared=len(expected)))
                        check(key+'pc',dict(kind='pc',value=row['pc'],codeStart=address,codeEnd=address+len(expected)))
            game = rows[-1]['game']
            require((game['tick'],game['result'])==((45,136) if label[0]=='A' else (41,206)),'result')
            check(label+'.result',dict(game=game),'result')
            if label=='A1':
                rid = recorded
                for i in range(4,12,2):
                    reason = rpc[i]['content'][0]['text']
                    after = rpc[i+1]['structuredContent']
                    require(after==rpc[3]['structuredContent'],'mutating refusal')
                    check('reject.'+reason,dict(reason=reason,status=after))
            elif label=='B1':
                check('B1.replay',dict(first=status['first'],changedBytes=status['diff']['changedBytes']),'rerun')
            else:
                original = json.loads((folder/(label[0]+'1.json')).read_bytes())
                require(all(a['combined']==b['combined'] and a['image']==b['image']
                            for a,b in zip(original,rows,strict=True)),'unstable replay')
                check(label+'.replay',dict(first=dict.fromkeys(('registers','memory','state','image')),
                                           frames=f),'rerun')
        require(checked==required and not stream.read(1),'policy mismatch or unexpected event')
    return dict(eventsSha256=h.hexdigest(),checks=len(checked),events=count)
