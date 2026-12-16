"""Drive a fresh local PS1 Code MCP server and verify frozen results and non-mutating refusals."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def check(value, reason):
    if not value:
        raise ValueError(reason)


def test_server(command, output):
    sequence = 0
    with output.open('x',encoding='utf8') as journal, subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
        def send(method, params, notify=False):
            nonlocal sequence
            item = dict(jsonrpc='2.0',method=method,params=params)
            if not notify:
                sequence += 1
                item['id'] = sequence
            print(json.dumps(item),file=child.stdin,flush=True)
            if notify:
                return
            line = child.stdout.readline()
            check(line,'MCP closed before reply')
            row = json.loads(line)
            check(row.get('id')==sequence and row['jsonrpc']=='2.0' and 'result' in row,'wrong RPC reply')
            print(json.dumps(row),file=journal,flush=True)
            return row['result']

        def call(name, expect=None, **args):
            reply = send('tools/call',dict(name=name,arguments=args))
            if expect:
                check(reply['isError'] and reply['content'][0]['text']==expect,'wrong refusal')
                return
            check(not reply['isError'],str(reply['content'])[:225])
            data = reply['structuredContent']
            check(data['state']=='frozen' and not data['qualification'],'unverified stop')
            return data

        init = send('initialize',dict(protocolVersion='2025-06-18',capabilities={},
                                     clientInfo=dict(name='ps1-code-test',version='1')))
        check(init['serverInfo']['name']=='helworks-ps1-code','wrong server')
        send('notifications/initialized',{},True)
        check({t['name'] for t in send('tools/list',{})['tools']}==
              {'code_status','code_record','code_rerun'},'missing tools')
        first = call('code_record')
        disc = first['discs']
        params = dict(recording_id=first['recording_id'],target=first['frame'],build_b=disc['B'])
        frozen = call('code_status')
        for reason, changed in [('unknown_recording',dict(recording_id='unknown')),
                                ('invalid_target',dict(target=first['frame']+1)),
                                ('unreadable_image',dict(build_b=str(output.parent/'absent.cue'))),
                                ('unreviewed_media',dict(build_b=str(output)))]:
            call('code_rerun',reason,**(params|changed))
            check(call('code_status')==frozen,'refusal altered active game')
        observed = {first['generation']}
        for v in 'ABB':
            result = call('code_rerun',**(params|dict(build_b=disc[v])))
            check(result['generation'] not in observed and result['frame']==first['frame'],'reused guest')
            observed.add(result['generation'])
            if v == 'A':
                check(not any(result['first'].values()) and result['diff']['changedBytes']==0,'A diverged')
            else:
                check(result['diff']['changedBytes']>0 and result['first']['image'],'B stayed identical')
                comparison = {k:x for k,x in result.items() if k!='generation'}
                if len(observed)==3:
                    b = comparison
                else:
                    check(comparison==b,'B changed on repeat')
            print(v,result['first'],result['diff']['changedBytes'],flush=True)
        child.stdin.close()
        check(child.wait(timeout=60)==0,'failed to close MCP')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--journal',type=Path,required=True)
    args, rest = parser.parse_known_args()
    test_server([sys.executable,'-B',str(Path(__file__).with_name('mcp_route.py')),'--stdio',*rest], args.journal)
