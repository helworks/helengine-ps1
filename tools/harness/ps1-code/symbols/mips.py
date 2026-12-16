"""Identify a MIPS-I uint32 Tick * (3 or 5) + 1 witness."""
import struct

from artifacts import check

REGS='zero at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 s0 s1 s2 s3 s4 s5 s6 s7 t8 t9 k0 k1 gp sp s8 ra'.split()


def reg(i):
    return 'g0.'+REGS[i]


def member_loads(entry,data):
    """Report possible a0-relative fields, retaining load delay and call-clobber boundaries.

    This scans basic blocks linearly and does not prove that a particular branch ran.
    """
    paths={4:()}
    delayed=None
    call=False
    for i,(word,) in enumerate(struct.iter_unpack('<I',data)):
        op,fn=word>>26,word&63
        rs,rt,rd=[word>>n&31 for n in (21,16,11)]
        kind,dest,left,right=decode(word)
        pending=None
        copied=None
        if op in (35,36) and rs in paths and rt and 0<=word&0xffff<=1024:
            offsets=paths[rs]+(word&0xffff,)
            yield dict(pc=entry+4*i,opcode=word,register=reg(rt),offsets=list(offsets),
                       bytes=4 if op==35 else 1)
            if op==35 and len(offsets)<2:
                pending=(rt,offsets)
        elif op==0 and fn in (33,37) and not rs*rt:
            copied=paths.get(rs or rt)
        if delayed:
            paths[delayed[0]]=delayed[1]
        if dest:
            paths.pop(dest,None)
            if copied is not None:
                paths[dest]=copied
        if call:
            paths={r:v for r,v in paths.items() if r in (*range(16,24),30)}
            pending=None
        delayed=pending
        call=op==3 or (op==0 and fn==9)


def branch(word):
    op=word>>26
    return (op in (1,2,3,4,5,6,7) or (not op and word&63 in (8,9))
            or op in (16,17,18,19) and word>>21&31==8)


def decode(word):
    op=word>>26
    rs,rt,rd,sa=[word>>n&31 for n in (21,16,11,6)]
    if not op:
        fn=word&63
        if fn==0 and rs==0:
            return 'sll',rd,rt,sa
        if fn==33 and sa==0:
            return 'addu',rd,rs,rt
        if fn in (0x21,0x23,0x24,0x25,0x26,0x27,0x2a,0x2b,2,3,4,6,7,16,18):
            return 'write',rd,rs,rt
    if op==9:
        return 'addiu',rt,rs,word&65535
    if op in (10,11,12,13,14,15,32,33,34,35,36,37,38):
        return 'write',rt,rs,word&65535
    if op in (40,41,42,43,46):
        return 'store',0,rs,rt
    return 'barrier',0,0,0


def scheduled(entry,words,gain):
    """R5 PresentCode only. The revision is the delay slot of a later jalr."""
    if len(words)!=0x348//4:
        return
    shift={3:1,5:2}[gain]
    fixed={0x2c:0x8c820044,0x34:0x8c420004,0x3c:0x00029000|shift<<6,
           0x40:0x02429021,0x190:0x0280f809,0x194:0x26520001,0x19c:0x27a40028,
           0x1a0:0x02a0f809,0x1a4:0xa3a00044,0x1a8:0x02402825}
    if any(words[k//4]!=v for k,v in fixed.items()):
        return
    hi,lo=words[0x38//4],words[0x58//4]
    if hi>>16!=0x3c14 or lo>>16!=0x2694 or words[0x198//4]>>16!=0x26e5:
        return
    target=((hi&0xffff)<<16)+((lo&0xffff)^32768)-32768
    if not 0x80010000<=target<0x801f0000 or target%4:
        return
    for i in range(0x44//4,0x190//4):
        word=words[i]
        if i==0x58//4:
            continue
        if word&0xfc1fffff==0x0000f809:
            if branch(words[i-1]):
                return
            continue
        kind,dest,_,_=decode(word)
        if kind=='barrier' or dest in (18,20):
            return
    yield dict(mode='jalr-delay',entry=entry,site=entry+0x3c,opcode=fixed[0x3c],
               tickRegister='g0.v0',shift=shift,shiftRegister='g0.s2',addSite=entry+0x40,
               callSite=entry+0x190,callOpcode=fixed[0x190],callTarget=target,
               revisionSite=entry+0x194,revisionOpcode=fixed[0x194],resultRegister='g0.s2',
               resultPc=entry+0x198,useSite=entry+0x1a8,useOpcode=fixed[0x1a8],
               words=[f'{fixed[k]:08x}' for k in (0x3c,0x40)],gain=gain)


def witnesses(entry,data,gain):
    check(entry%4==0 and len(data)%4==0 and gain in (3,5),'alignment or gain')
    words=[v for v, in struct.iter_unpack('<I',data)]
    yield from scheduled(entry,words,gain)
    for i,word in enumerate(words):
        kind,dest,source,shift=decode(word)
        if kind!='sll' or 1+(1<<shift)!=gain or not dest or not source or dest==source:
            continue
        if i and branch(words[i-1]):
            continue
        live={source:1,dest:1<<shift}
        addition=None
        for j in range(i+1,min(i+18,len(words))):
            kind,rd,rs,rt=decode(words[j])
            if kind=='barrier':
                break
            if not rd:
                continue
            if kind=='addu' and {live.get(rs),live.get(rt)}=={1,gain-1}:
                live[rd]=gain
                addition=j
            elif kind=='addiu' and live.get(rs)==gain and rt==1:
                yield dict(entry=entry,site=entry+i*4,opcode=word,tickRegister=reg(source),
                           shift=shift,shiftRegister=reg(dest),addSite=entry+4*addition,
                           revisionSite=entry+4*j,resultRegister=reg(rd),resultPc=entry+4*(j+1),
                           words=[f'{w:08x}' for w in words[i:j+1]],gain=gain)
                break
            else:
                live.pop(rd,None)


def evidence(witness, execution, tick):
    """Check execution.psx_execution.observe output, not a claim about the UI."""
    check(type(tick) is int and 0<tick<=0xffffffff,'positive tick')
    before=execution['site']
    after=execution['after']
    check(execution['entry']['pc']==witness['entry'] and before['pc']==witness['site'] and
          before['opcode']==witness['opcode'] and after['pc']==before['pc']+4,'PC or opcode')
    check(before['regs']['g0.INBD']==0 and before['regs']['g0.NPC']==before['pc']+4 and
          before['regs'][witness['tickRegister']]==tick,'tick or delay slot')
    shifted=tick<<witness['shift'] & 0xffffffff
    check(after['regs'][witness['shiftRegister']]==shifted,'shift result')
    return dict(tick=tick,measuredShift=shifted,predictedResult=(tick+shifted+1)&0xffffffff)
