"""Local MCP tools for a single reviewed A/B pair. No filesystem upload or emulator selection."""
import json
from pathlib import Path

import endpoint
from psx_execution import require


def tool(name, description, **fields):
    return dict(name=name, description=description, inputSchema=dict(
        type='object', properties=fields, required=list(fields), additionalProperties=False))


TOOLS = [
    tool('code_record', 'Cold launch the configured PS1 Demo Disc A, record its inputs and freeze at the target.'),
    tool('code_status', 'Read the live frozen PS1 endpoint and recording identity.'),
    tool('code_rerun', 'Replay the exact input prefix on the configured A or B disc and compare to A.',
         recording_id=dict(type='string'), build_b=dict(type='string', description='Absolute CUE from code_record'),
         target=dict(type='integer',minimum=1)),
]


def compare(reference, candidate):
    old, left = reference
    new, right = candidate
    require(left.frame == right.frame and len(old['rows']) == len(new['rows']) == right.frame+1,
            'unequal prefix')
    first = dict(registers=None, memory=None, state=None, image=None)
    for f, (a,b) in enumerate(zip(old['rows'],new['rows'])):
        require(a['frame']==b['frame']==f and all(a[k]==b[k] for k in
                ('buttons','appliedMask','lastGameInput','lastGameButtons')), 'input divergence')
        for category, field in [('registers','reg'),('memory','mem'),('state','combined'),('image','image')]:
            if first[category] is None and a[field] != b[field]:
                first[category] = f
    require(first['state'] != 0, 'cold state mismatch')
    diff = endpoint.diff(left,right)
    require(bool(diff['changedBytes']) == (left.mem != right.mem) and
            bool(diff['registers']) == (left.reg != right.reg), 'inconsistent endpoint comparison')
    return dict(first=first, diff=diff, images=[scan['rows'][-1]['image'] for scan in (old,new)],
                game=[scan['rows'][-1]['game'] for scan in (old,new)])


class CodeTools:
    def __init__(self, session, rows):
        self.session = session
        self.rows = rows

    def status(self):
        s = self.session
        require(s.recording is not None and s.guest is not None, 'no recording')
        current = s.guest.call('status')
        dense = s.guest.call('psx_dense')
        require(current['state'] == dense['state'] == 'frozen' and current['frame'] == dense['frame']
                and dense['boundary']['runtime_generation'] == s.guest.who['launch'], 'lost frozen endpoint')
        return dict(recording_id=s.recording, frame=current['frame'], state='frozen',
                    generation=s.guest.who['launch'], cueGraph=s.guest.who['cueGraph'],
                    memory=dense['memory_sha256'], image=dense['image'], qualification=False,
                    registers=endpoint.frame_scan.register_hash(s.guest.call('get_state')['state']))

    def call(self, name, args):
        schema = next((item['inputSchema'] for item in TOOLS if item['name']==name), None)
        require(schema is not None and type(args) is dict and set(args) == set(schema['required']),
                'unexpected operation or arguments')
        s = self.session
        if name == 'code_status':
            current = self.status()
            if getattr(s,'proof',None):
                s.proof.status(current)
            return current
        if name == 'code_record':
            scan, _ = s.record(self.rows)
            return dict(self.status(), discs={v:str(s.media[v][0]) for v in 'AB'},
                        game=scan['rows'][-1]['game'], recorded_frames=len(self.rows))
        rid, cue, target = args['recording_id'], args['build_b'], args['target']
        require(type(rid) is str and type(cue) is str and Path(cue).is_absolute(), 'invalid recording or path')
        decision = s.check(rid,Path(cue),target)
        if decision not in ('A','B'):
            if getattr(s,'proof',None):
                s.proof.pending = decision
            raise ValueError(decision)
        baseline = s.original
        if target < len(self.rows):
            # Only the recording endpoint keeps raw regions. Re-read A at a shorter X for exact ranges.
            baseline = s.code_rerun(rid,s.media['A'][0],target)
            for a,b in zip(s.original[0]['rows'],baseline[0]['rows']):
                require(all(a[k]==b[k] for k in ('frame','buttons','lastGameInput','combined','image')),
                        'reference prefix changed')
        candidate = s.code_rerun(rid,Path(cue),target)
        delta = compare(baseline,candidate)
        if decision == 'A':
            require(all(value is None for value in delta['first'].values()), 'same-disc replay diverged')
        if getattr(s,'proof',None):
            s.proof.replay(candidate,delta)
        return dict(self.status(), **delta)


def dispatch(tools, request):
    mid, method = request.get('id'), request.get('method')
    params = request.get('params', {})
    if method == 'initialize':
        result = dict(protocolVersion='2025-06-18',capabilities=dict(tools={}),
                      serverInfo=dict(name='helworks-ps1-code',version='0.1.0'))
    elif method == 'ping':
        result = {}
    elif method == 'tools/list':
        result = dict(tools=TOOLS)
    elif method == 'tools/call' and isinstance(params,dict):
        try:
            data = tools.call(params.get('name'),params.get('arguments',{}))
            result = dict(isError=False,structuredContent=data,
                          content=[dict(type='text',text=json.dumps(data,separators=(',',':')))])
        except (ValueError,RuntimeError,OSError) as error:
            result = dict(isError=True,content=[dict(type='text',text=str(error)[:240])])
    else:
        return dict(jsonrpc='2.0',id=mid,error=dict(code=-32601,message='Method not found'))
    return dict(jsonrpc='2.0',id=mid,result=result)


def serve(session, rows, reader, writer):
    tools = CodeTools(session,rows)
    for line in reader:
        try:
            request = json.loads(line)
        except ValueError:
            reply = dict(jsonrpc='2.0',id=None,error=dict(code=-32700,message='Parse error'))
        else:
            if not isinstance(request,dict) or request.get('jsonrpc') != '2.0':
                reply = dict(jsonrpc='2.0',id=None,error=dict(code=-32600,message='Invalid request'))
            elif 'id' not in request:
                continue
            else:
                reply = dispatch(tools,request)
        print(json.dumps(reply,separators=(',',':'),allow_nan=False),file=writer,flush=True)
