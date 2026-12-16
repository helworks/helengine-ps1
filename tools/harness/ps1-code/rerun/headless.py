"""Run one cold PS1 Code diagnostic per invocation, without an image capture."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path

import endpoint
import observer
import session
from game import require, runtime
from psx_execution import identity, observe

INPUT = '55d9931cc6a77b2c4fd5c78836737d3feb3dc80df97e264064dbba801774ae11'
MCP = '71a52083f6186a5a9d7d8b3c48563105e4ddd104e35c6066058762ce30f162ac'
GUEST = 'acae9d1a0b7392c3a8b7f5cd18ed0d45e84d0be81908b1490c433208bf8e5107'
LABELS = ('A1','A2','B1','B2')
REFUSALS = dict(missing='unreadable_image', foreign='invalid_platform_or_format',
                out_of_range='invalid_target', unchanged='unchanged_code')


def binding(root, variant):
    data = (root/'preflight.json').read_bytes()
    require(sha256(data).hexdigest() == INPUT, 'unexpected Code pair')
    manifest = json.loads(data)
    build = manifest['builds'][variant]
    target = manifest['builds']['targets'][variant]
    cue = root/('disc-'+variant)/'helengine_ps1.cue'
    graph = manifest['cueGraphs'][variant]
    require(session.media_digest('ps1', cue) == graph, 'wrong Code disc')
    return build, target, cue, graph


def endpoint_at(call, who, frame):
    scan = endpoint.frame_scan
    regs = call('get_state', {'cpu':'main'})['state']
    row = dict(frame=frame, pc=regs['g0.PC'], reg=scan.register_hash(regs),
               mem=scan.memory_hash(call))
    snap = endpoint.capture(call, who, row)
    row.update(combined=snap.combined, vram=sha256(snap.regions[4]).hexdigest())
    return row, snap


def game_state(ram, build, target, *, menu=False):
    code = runtime.active_function(ram, build, target)
    diag = runtime.frame_diagnostics(ram, build)
    obj = observer._component(ram, build)
    state = runtime.find_state(ram, build, component=obj, **build['fields']['layout'])
    require(diag['transition'] == 0 and state['tick'] > 0, 'inactive Code scene')
    result = (1 + state['tick'] * target['gain']) & 0xffffffff
    hud = [m[0][:-1].decode('ascii') for m in observer.HUD.finditer(ram)]
    expected = [f'RESULT {result}', f"REV 1  GAIN {target['gain']}"]
    if menu:
        # The two-scene image allocates the revision label before the result label.
        require(build['startup'] == 'DemoDiscMainMenu' and target['member'] == 'MOD00000.BIN',
                'unexpected menu image')
        expected.reverse()
    return dict(completed=diag['completedFrames'], tick=state['tick'], result=result,
                gain=target['gain'], code=code['code_sha256'], hud=hud,
                hudMatches=bool(hud) and hud == expected * (len(hud)//2))


def preflight(cue, frame, last_frame, active, expected_graph, replacement):
    """Check a candidate against the reviewed pair, without touching the running VM."""
    if type(frame) is not int or type(last_frame) is not int or not 0 <= frame <= last_frame:
        return 'invalid_target'
    if not cue.is_file() or not os.access(cue, os.R_OK):
        return 'unreadable_image'
    if cue.suffix.lower() != '.cue':
        return 'invalid_platform_or_format'
    if cue.is_symlink() or cue.with_suffix('.bin').is_symlink():
        return 'unsafe_member'
    try:
        digest = session.media_digest('ps1',cue)
    except OSError:
        return 'unreadable_image'
    except ValueError:
        return 'invalid_platform_or_format'
    if digest != expected_graph:
        return 'media_changed'
    if active == replacement:
        return 'unchanged_code'
    return 'ready'


def controls(root, variant, active, snapshot):
    _, other, changed, target_graph = binding(root, 'B' if variant=='A' else 'A')
    _, current, same, source_graph = binding(root, variant)
    require(current['functionSha256']==active, 'wrong active function')
    changed_hash = other['functionSha256']
    require(preflight(changed,900,900,active,target_graph,changed_hash)=='ready',
            'valid replacement refused')
    cases = dict(missing=(root/'absent.cue',900,target_graph,changed_hash),
                 foreign=(root/'preflight.json',900,target_graph,changed_hash),
                 out_of_range=(changed,901,target_graph,changed_hash),
                 unchanged=(same,900,source_graph,active))
    reports = {}
    for kind,(path,frame,graph,code) in cases.items():
        before = snapshot()
        reason = preflight(path,frame,900,active,graph,code)
        after = snapshot()
        require(reason==REFUSALS[kind] and after==before, 'dirty or incorrect refusal: '+kind)
        reports[kind] = dict(source='local_preflight', reason=reason, dispatched=False,
                             before=before, after=after)
    return reports


def sample(binary, root, folder, label):
    require(label in LABELS, 'unknown launch')
    build, target, cue, graph = binding(root, label[0])
    require(sha256(binary.read_bytes()).hexdigest() == MCP and
            sha256(Path(os.environ['MEDNAFEN_BIN']).read_bytes()).hexdigest() == GUEST,
            'wrong Mednafen pair')
    require(os.getenv('SDL_VIDEODRIVER') == 'dummy' and os.getenv('SDL_AUDIODRIVER') == 'dummy'
            and not os.getenv('DISPLAY') and not os.getenv('WAYLAND_DISPLAY'), 'headless only')
    output = folder/label
    with session.open_cold(binary, cue, output, graph) as call:
        start = call('status', {})
        who = identity(start)
        ack = call('debug', dict(operation='set_input', arguments=dict(buttons=[]),
                                 known_capability_revision=start['capability_revision']))
        require(ack['status']=='ok' and ack['applied_buttons']==[], 'neutral input')
        first, _ = endpoint_at(call, who, 0)
        step = call('step', dict(unit='frames', count=900))
        require(step['status']=='completed' and step['state']=='frozen' and step['unit']=='frames'
                and step['frame']==step['count']==step['requested']==900, 'unexpected endpoint')
        last, snap = endpoint_at(call, who, 900)
        game = game_state(snap.regions[2], build, target)
        require(game['hudMatches'], 'unexpected HUD in memory')
        def snapshot():
            point, _ = endpoint_at(call, who, 900)
            require(point==last, 'state changed at F900')
            return point['combined']
        refusals = controls(root, label[0], game['code'], snapshot)
        with (output/'endpoint.json').open('x') as f:
            json.dump(dict(first=first, last=last, game=game), f)
        execution = observe(call, entry=target['entry'], site=target['site'],
                            opcode=target['opcode'], witness=target)
        require(execution['identity']==who, 'MIPS launch changed')
        with (output/'execution.json').open('x') as f:
            json.dump(execution, f)
        trace = execution['gainTrace']
        require(trace['gain']==target['gain'] and trace['tick']==game['tick']+1
                and trace['result']==1+target['gain']*trace['tick'], 'MIPS result')
        result = dict(qualification=False, label=label, preflight=INPUT, launch=who['launch'],
                      cueGraph=graph, first=first, last=last, game=game,
                      nextTick=trace['tick'], nextResult=trace['result'], refusals=refusals)
    with (output/'sample.json').open('x') as f:
        json.dump(result, f, sort_keys=True)
    return result


def compare(rows):
    require(set(rows)==set(LABELS) and len({s['launch'] for s in rows.values()})==4,
            'expected four independent cold launches')
    for key, s in rows.items():
        require(s['label']==key and s['preflight']==INPUT and s['qualification'] is False,
                'unexpected origin')
        g = s['game']
        gain = 3 if key[0]=='A' else 5
        require(g['gain']==gain and g['hudMatches'] is True and g['tick']>0
                and g['result']==1+gain*g['tick'] and s['nextTick']==g['tick']+1
                and s['nextResult']==1+gain*s['nextTick'], 'game or instruction mismatch')
        require(s['first']['frame']==0 and s['last']['frame']==900, 'wrong endpoint')
        require(s.get('refusals')=={
            k:dict(source='local_preflight', reason=reason, dispatched=False,
                   before=s['last']['combined'], after=s['last']['combined'])
            for k,reason in REFUSALS.items()}, 'invalid negative controls')
        pair = [f"RESULT {g['result']}", f"REV 1  GAIN {gain}"]
        require(g['hud'] and g['hud']==pair*(len(g['hud'])//2), 'HUD mismatch')
        twin = rows[key[0]+'1']
        require(all(s[k]==twin[k] for k in ('first','last','game','cueGraph','nextTick','nextResult')),
                'cold replay mismatch')
    a,b = rows['A1'],rows['B1']
    require(a['first']==b['first'] and a['cueGraph']!=b['cueGraph']
            and a['game']['code']!=b['game']['code'] and a['last']['mem']!=b['last']['mem']
            and a['last']['vram']!=b['last']['vram'], 'no distinct game change')
    require(all(a['game'][k]==b['game'][k] for k in ('tick','completed')), 'different game times')
    return dict(qualification=False, frame=900, tick=a['game']['tick'], localRefusals=16,
                results=[a['game']['result'],b['game']['result']],
                nextResults=[a['nextResult'],b['nextResult']])


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('root', type=Path)
    cli.add_argument('output', type=Path)
    cli.add_argument('--run', choices=LABELS)
    cli.add_argument('--binary', type=Path)
    a = cli.parse_args()
    if bool(a.run) != bool(a.binary):
        cli.error('--run requires --binary')
    os.umask(0o077)
    if a.run:
        result = sample(a.binary, a.root, a.output, a.run)
    else:
        rows = {k:json.loads((a.output/k/'sample.json').read_bytes()) for k in LABELS}
        for label, row in rows.items():
            require(binding(a.root, label[0])[3]==row['cueGraph'], 'sample has wrong media')
        result = compare(rows)
    print(json.dumps(result))
