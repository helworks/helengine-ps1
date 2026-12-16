"""Recompute the Code diagnostic from the four private journals without launching MCP."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import headless as code
from game import require


def replay(root, folder, label):
    build, target, cue, graph = code.binding(root, label[0])
    recorded = json.loads((folder/'sample.json').read_bytes())
    digest = sha256()
    count = 0
    with (folder/'journal.jsonl').open('rb') as journal:
        def call(name, args=None):
            nonlocal count
            raw = next(journal, None)
            require(raw is not None, 'truncated journal')
            count += 1
            digest.update(raw)
            row = json.loads(raw)
            require(row['tool']==name and row['failed'] is False and
                    (args is None or row['args']==args), f'unexpected request {count}: {name}')
            return row['response']

        class RecordedClient:
            def call(self, method, args):
                return call(method, args), False, 0

        args = code.session.disc_plan(RecordedClient(), cue, graph)
        opened = call('launch', dict(args,start_frozen=True,psx_backend='mednafen'))
        start = call('status', {})
        owner = code.session._binding(start, graph)
        require(opened['launched'] is True and opened['launch_id']==owner['launch']
                and start['frame']==0 and start['state']=='frozen'
                and start['launch_start']['controlled'] is True
                and start['launch_start']['boundary']=='pre_first_instruction', 'wrong launch')
        start = call('status', {})
        require(code.identity(start)==owner and start['frame']==0, 'start moved')
        ack = call('debug',dict(operation='set_input',arguments=dict(buttons=[]),
                                known_capability_revision=start['capability_revision']))
        require(ack['status']=='ok' and ack['applied_buttons']==[], 'non-neutral input')
        first, _ = code.endpoint_at(call,owner,0)
        step = call('step',dict(unit='frames',count=900))
        require(step['status']=='completed' and step['state']=='frozen' and step['unit']=='frames'
                and step['count']==step['requested']==step['frame']==900,'wrong step')
        last, snap = code.endpoint_at(call,owner,900)
        game = code.game_state(snap.regions[2],build,target)

        def snapshot():
            point, _ = code.endpoint_at(call,owner,900)
            require(point==last, 'changed stop during preflight')
            return point['combined']

        refusals = code.controls(root,label[0],game['code'],snapshot)
        execution = code.observe(call,entry=target['entry'],site=target['site'],
                                 opcode=target['opcode'],witness=target)
        require(execution['identity']==owner and execution==json.loads(
                (folder/'execution.json').read_bytes()), 'different MIPS trace')
        final = call('status', {})
        require(code.identity(final)==owner and final['state']=='frozen','final generation changed')
        stop = call('stop',dict(launch_id=owner['launch']))
        require(stop['stopped'] is True and stop['launch_id']==owner['launch']
                and next(journal,None) is None,'missing stop or extra commands')
    trace = execution['gainTrace']
    require(recorded==dict(qualification=False,label=label,preflight=code.INPUT,
                           launch=owner['launch'],cueGraph=graph,first=first,last=last,game=game,
                           nextTick=trace['tick'],nextResult=trace['result'],refusals=refusals),
            'summary disagrees with journal')
    return recorded, dict(commands=count,sha256=digest.hexdigest()), snap


def audit(root, output):
    rows, journals, snapshots = {}, {}, {}
    for label in code.LABELS:
        rows[label], journals[label], snap = replay(root,output/label,label)
        first = snapshots.setdefault(label[0],snap)
        require(first==snap,'non-repeatable register or memory data')
    diff = code.endpoint.diff(snapshots['A'],snapshots['B'])
    return dict(code.compare(rows),journals=journals,difference=diff)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('output',type=Path)
    a = parser.parse_args()
    print(json.dumps(audit(a.root,a.output),indent=2))
