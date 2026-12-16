"""Read-only PS-X EXE / HPM1 symbol provenance. Python standard library only."""
from hashlib import sha256
import json
import re
import struct
from pathlib import Path


def check(ok, what):
    if not ok:
        raise ValueError(what)


def digest(data):
    return sha256(data).hexdigest()


def span(blob, offset, length):
    check(0 <= offset <= offset+length <= len(blob), 'out of bounds')
    return blob[offset:offset+length]


def cstr(table, offset):
    check(0 <= offset < len(table), 'string index')
    return table[offset:table.index(b'\0',offset)].decode('utf8')


class Elf:
    def __init__(self, blob, *, relocatable=False):
        self.digest = digest(blob)
        self.relocatable=relocatable
        check(blob[:7]==b'\x7fELF\x01\x01\x01' and struct.unpack_from('<HHI',blob,16)==(1 if relocatable else 2,8,1),
              'expected ELF32 LE MIPS with matching type')
        offset, = struct.unpack_from('<I',blob,32)
        width,count,names = struct.unpack_from('<HHH',blob,46)
        check(width==40 and 0<names<count,'section header')
        rows=list(struct.iter_unpack('<10I',span(blob,offset,count*40)))
        self.relocations={r[7] for r in rows if r[1] in (4,9) and r[5]}
        def section(i):
            return span(blob,*rows[i][4:6])
        strings=section(names)
        self.loaded={}
        self.functions={}
        self.objects={}
        self.zeroed={}
        for i,(name,kind,flags,address,start,size,link,_,_,entry) in enumerate(rows):
            if kind==1 and flags&2 and size:
                self.loaded[i]=(cstr(strings,name),address,section(i),bool(flags&4))
            if kind!=2:
                continue
            check(entry==16 and 0<link<count and rows[link][1]==3,'symbol table')
            table=section(link)
            for key,pc,length,info,_,index in struct.iter_unpack('<IIIBBH',section(i)):
                if not (0<index<count and length and (info&15) in (1,2)):
                    continue
                _,typ,bits,base,_,extent,*_=rows[index]
                if not bits&2 or typ not in (1,8):
                    continue
                check(base<=pc and pc+length<=base+extent,'symbol range')
                symbol=cstr(table,key)
                if typ==8:
                    if info&15==1:
                        self.zeroed.setdefault(symbol,[]).append((pc,length,index))
                elif info&15==2 and bits&4:
                    self.functions.setdefault(symbol,[]).append((pc,length,index))
                elif info&15==1:
                    self.objects.setdefault(symbol,[]).append((pc,length,index))
        check(self.functions,'missing function symbols')

    def read(self, triple):
        pc,length,index=triple
        _,base,raw,_=self.loaded[index]
        return span(raw,pc-base,length)

    def bind(self, base, image):
        check(not self.relocatable,'relocatable object is not a linked image')
        sections={}
        for name,address,raw,executable in self.loaded.values():
            if name=='.PSX_EXE_Header':
                continue
            check(span(image,address-base,len(raw))==raw,'media mismatch '+name)
            check(name not in sections,'duplicate loaded section')
            sections[name]=dict(address=address,bytes=len(raw),sha256=digest(raw),executable=executable)
        check('.text' in sections and sections['.text']['executable'],'missing executable section')
        return sections


def iso(blob):
    unit=2048
    if blob[16*2352+24:16*2352+31]==b'\1CD001\1':
        check(len(blob)%2352==0,'raw track')
        blob=b''.join(blob[i+24:i+2072] for i in range(0,len(blob),2352))
    pvd=span(blob,16*unit,unit)
    check(pvd[:7]==b'\1CD001\1' and struct.unpack_from('<H',pvd,128)==(unit,), 'ISO9660')
    def record(row):
        lba,=struct.unpack_from('<I',row,2)
        length,=struct.unpack_from('<I',row,10)
        check((lba,length)==(struct.unpack_from('>I',row,6)[0],struct.unpack_from('>I',row,14)[0]),'ISO mirror')
        return span(blob,lba*unit,length)
    root=record(pvd[156:])
    pos=0
    members={}
    while pos<len(root):
        length=root[pos]
        if not length:
            pos=(pos//unit+1)*unit
            continue
        row=span(root,pos,length)
        check(length>=34 and row[25] in (0,2),'directory entry')
        if row[25]==0:
            name=span(row,33,row[32]).decode('ascii').removesuffix(';1')
            check(re.fullmatch(r'[A-Z0-9_]{1,8}\.[A-Z0-9_]{1,3}',name) and name not in members,'ISO file')
            members[name]=record(row)
        pos+=length
    check(b'BOOT.EXE;1' in members['SYSTEM.CNF'],'boot target')
    return members


def programs(native, raw_path=None):
    root=Path(native)/'scene-modules'
    out=root/'build-out'
    disc=(out/'helengine_ps1.bin').read_bytes()
    check((out/'helengine_ps1.cue').read_text().splitlines()==
          ['FILE "helengine_ps1.bin" BINARY','  TRACK 01 MODE2/2048','    INDEX 01 00:00:00'],'cue')
    members=iso(disc)
    if raw_path:
        raw=Path(raw_path).read_bytes()
        check(len(raw)%2352==0 and b''.join(raw[i+24:i+2072] for i in range(0,len(raw),2352))==disc,
              'track differs from built image')
    receipt=json.loads((out/'scene-modules-receipt.json').read_bytes())
    check(receipt['passed'] is True and receipt['entryPoint']=='helengine_ps1.cue','build receipt')
    rep=re.fullmatch(r'real-v1-s(16|32|64)-a(16|32|64)',receipt['numericPolicy'])
    check(rep,'numeric policy')
    numeric=1 | (int(rep[1])<<8) | (int(rep[2])<<16)
    boot=members['BOOT.EXE']
    address,length=struct.unpack_from('<II',boot,24)
    check(boot[:8]==b'PS-X EXE' and len(boot)==2048+length and
          boot==(out/'helengine_ps1.ps-exe').read_bytes(),'boot bytes')
    def image(name,path,base,payload):
        elf=Elf(path.read_bytes())
        if name=='BOOT.EXE':
            check([raw for n,_,raw,_ in elf.loaded.values() if n=='.PSX_EXE_Header']==[boot[:2048]],
                  'boot ELF header')
        check(0x80010000<=base<base+len(payload)<=0x801f0000,'RAM range')
        return elf,dict(member=name,elfSha256=elf.digest,memberSha256=digest(members[name]),
                        base=base,payloadBytes=len(payload),payloadSha256=digest(payload),
                        sections=elf.bind(base,payload))
    yield image('BOOT.EXE',out/'helengine_ps1.elf',address,boot[2048:])
    for name,data in members.items():
        if not re.fullmatch(r'MOD\d{5}\.BIN',name):
            continue
        path=root/'modules'/name
        head=struct.unpack_from('<15I',data)
        base,count=head[4:6]
        check(data==path.read_bytes() and head[:4]==(0x314d5048,2,128,len(data)) and
              count==head[6]==len(data)-128 and data[60:92].hex()==receipt['residentBuildId'] and
              data[92:124].hex()==digest(data[128:]) and struct.unpack_from('<I',data,124)==(numeric,),
              'HPM1 '+name)
        yield image(name,path.with_suffix('.elf'),base,data[128:])
