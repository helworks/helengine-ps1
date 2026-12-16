"""Record only completed guest frames. Append canonical events while the MCP guest is frozen."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import struct
import sys

from pilot import digest, require
from proof_timeline import LABELS, guest_time, boundary
import residency

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'symbols'))
from artifacts import Elf

# Before/after observations bracket a PC observed inside a linked engine routine.
PHASES = (
    ('boot', 1200, 2440, 1425, 'PinnedStream4Read'),
    ('menu', 2700, 2799, 2721, 'DrawTextEP15ITextDrawable2D'),
    ('scene', 3230, 3300, None, 'FlushPendingInVisitOrder'),
)
MENU = '43fa169999ed9b9c171cd9283c6660eccd6af1671af6bfdb2429e120401b2961'


class Capture:
    def __init__(self, session, pin):
        self.session = session
        out = session.out
        self.path = out/'events.jsonl'
        policy = Path(__file__).with_name('policy-v1.json')
        self.required = json.loads(policy.read_bytes())['requiredChecks']
        require(pin == MENU, 'unreviewed movie')
        start = dict(runId=out.name, recordedUtc=datetime.now(timezone.utc).isoformat().replace('+00:00','Z'),
                     policySha256=digest(policy), manifestSha256=pin)
        with (out/'start.json').open('x') as stream:
            json.dump(start,stream)
        self.path.touch(exist_ok=False)
        self.n = self.index = 0
        self.checks = []
        self.pending = self.previous = self.b = None

    def emit(self, kind, raw, **fields):
        self.n += 1
        event = dict(id=f'e{self.n}', type=kind, frame=self.f, t=guest_time(self.label,self.f))
        event.update(fields)
        raw = dict(raw, label=self.label, generation=self.launch, cueGraph=self.graph,
                   recordingId=self.session.recording)
        with self.path.open('a',encoding='utf8') as stream:
            print(json.dumps(dict(runId=self.session.out.name,event=event,raw=raw),
                             separators=(',',':'),allow_nan=False),file=stream)
        return event['id']

    def note(self, raw, pt, en, es):
        return self.emit('note',raw,what=pt,whatEn=en,whatEs=es)

    def check(self, key, ok, evidence, pt, en, es, **fields):
        self.emit('check',evidence,checkId=key,ok=bool(ok),evidence=evidence,
                  what=pt,whatEn=en,whatEs=es,**fields)
        self.checks.append(key)
        require(ok and self.checks == self.required[:len(self.checks)],'failed policy '+key)

    def begin(self, label, build, row, launch):
        require(label == LABELS[self.index], 'wrong launch order')
        self.index += 1
        self.label, self.f, self.launch, self.graph = label, 0, launch, build['cueGraph']
        self.buttons = []
        self.folder = self.session.out/'frames'/label
        self.folder.mkdir(parents=True)
        self.elf = Elf((self.session.root/label[0]/'package/helengine_ps1.elf').read_bytes())
        image = build['images'][0]
        require(self.elf.digest == image['elfSha256'], 'wrong executable')
        self.diag, = [x['address'] for x in image['objects']
                      if x['name']=='helengine_ps1_frame_diagnostics' and x['bytes']==32]
        if self.index > 1:
            self.emit('restart',dict(state=row['combined']),tEnd=guest_time(label,0))
        self.note(dict(row=row,elf=self.elf.digest), f'{label} · Início a frio do Demo Disc',
                  f'{label} · Cold boot of Demo Disc',f'{label} · Arranque en frío del Demo Disc')

    def frame(self, request, row):
        self.f += 1
        f = self.f
        require(row['frame']==f,'missing frame')
        path = self.folder/f'{f:06d}.png'
        shot = request('screenshot',dict(save_path=str(path)))
        require(shot['kind']=='image' and shot['mime_type']=='image/png'
                and shot['saved_path']==str(path) and shot['provenance']['byte_len']==path.stat().st_size
                and shot['provenance']['sha256']==digest(path),'missing completed frame')
        keys = row['buttons']
        if keys != self.buttons:
            self.emit('input',dict(mask=row['appliedMask']),buttons=keys or self.buttons,
                      action='press' if keys else 'release',frame=f-1,tEnd=guest_time(self.label,f))
            self.buttons = keys
        self.emit('step',dict(row=row,shot=shot),frame=f-1,frameAfter=f,
                  frames=1,buttons=keys,tEnd=boundary(self.label,f))
        for phase,start,end,pc_frame,name in PHASES:
            pc_frame = pc_frame or (3261 if self.label[0]=='A' else 3260)
            key = self.label+'.'+phase
            def read(addr,size):
                return residency.read(request,dict(launch=self.launch),f,addr,size,
                                      {(row['epoch'],row['epoch'])})
            if f in (start,end):
                data = struct.unpack('<8I',read(self.diag,32))
                require(data[0]==0x48454650 and data[1]%2==0 and data[5] in (0,1),'diagnostics')
                count = data[3]
                event = self.note(dict(diagnostics=data),f'{key} · Contador {count}',
                                  f'{key} · Counter {count}',f'{key} · Contador {count}')
                if f == start:
                    self.before = count,event
                else:
                    old,prev = self.before
                    self.check(key+'.counter',count>old,
                               dict(kind='counter',before=old,after=count,beforeEventId=prev,afterEventId=event),
                               f'{key} · O jogo avançou',f'{key} · Game advanced',f'{key} · El juego avanzó')
            if f == pc_frame:
                pc = row['pc']
                symbol, = [triple for n,symbols in self.elf.functions.items() if name in n
                           for triple in symbols if triple[0]<=pc<triple[0]+triple[1]]
                addr,size,_ = symbol
                expected = self.elf.read(symbol)
                observed = read(addr,size)
                self.check(key+'.code',observed==expected,
                           dict(kind='code',expectedSha256=sha256(expected).hexdigest(),
                                actualSha256=sha256(observed).hexdigest(),bytesCompared=size),
                           f'{key} · Código confere com o ELF',f'{key} · Code matches ELF',
                           f'{key} · El código coincide con el ELF')
                self.check(key+'.pc',addr<=pc<addr+size,dict(kind='pc',value=pc,codeStart=addr,codeEnd=addr+size),
                           f'{key} · PC na função verificada',f'{key} · PC inside verified function',
                           f'{key} · PC dentro de la función verificada')

    def result(self, game):
        result = game['result']
        target = (3,45,136) if self.label[0]=='A' else (5,41,206)
        self.check(self.label+'.result',game['hudMatches'] and (game['gain'],game['tick'],result)==target,
                   dict(game=game),f'{self.label} · Resultado {result} no HUD e na RAM',
                   f'{self.label} · Result {result} in HUD and RAM',
                   f'{self.label} · Resultado {result} en HUD y RAM',requirement='result')

    def status(self, current):
        if self.pending:
            key = self.pending
            self.check('reject.'+key,self.previous==current,dict(reason=key,status=current),
                       f'{key} · Recusa preservou o jogo',f'{key} · Refusal preserved game state',
                       f'{key} · Rechazo sin cambios en el juego')
            self.pending = None
        self.previous = current

    def replay(self, candidate, delta):
        from code_server import compare
        if self.label == 'B1':
            self.b = candidate
            ok = delta['first']==dict(registers=2962,memory=636,state=636,image=3230)
            self.check('B1.replay',ok,dict(first=delta['first'],changedBytes=delta['diff']['changedBytes']),
                       'B1 · Mesmos comandos, imagem diferente em F3230',
                       'B1 · Same inputs, different image at F3230',
                       'B1 · Mismos controles, imagen distinta en F3230',requirement='rerun')
        else:
            baseline = self.session.original if self.label=='A2' else self.b
            repeat = compare(baseline,candidate)
            self.check(self.label+'.replay',not any(x is not None for x in repeat['first'].values())
                       and baseline[1]==candidate[1],dict(first=repeat['first'],frames=self.f),
                       f'{self.label} · Estado e imagem idênticos em toda a repetição',
                       f'{self.label} · Identical state and image throughout replay',
                       f'{self.label} · Estado e imagen idénticos en toda la repetición',requirement='rerun')
        if self.label=='B2':
            require(self.checks==self.required,'missing checks')
