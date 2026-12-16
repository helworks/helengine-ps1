"""Optional private RAM checks. Does not load files or open a transport."""
import struct
from artifacts import check,digest


def offset(pc):
    check(type(pc) is int and 0x80000000<=pc<=0x801ffffc and not pc%4,'KSEG0 pointer')
    return pc-0x80000000


def integer(ram,pc):
    return struct.unpack_from('<I',ram,offset(pc))[0]


def frame_diagnostics(ram,build):
    """Read a frozen snapshot from one verified PS1 image, independently from Tick."""
    check(len(ram)==2**21,'PS1 main RAM')
    address,=(item['address'] for image in build['images'] if image['member']=='BOOT.EXE'
              for item in image['objects'] if item['name']=='helengine_ps1_frame_diagnostics')
    data=struct.unpack_from('<8I',ram,offset(address))
    check(data[0]==0x48454650 and data[1]%2==0 and data[5] in (0,1),'incomplete diagnostics')
    return dict(zip(('magic','sequence','stage','completedFrames','vblank','transition','cameras','detail'),data))


def active_function(ram,build,w):
    check(len(ram)==2**21,'PS1 main RAM')
    image,=(item for item in build['images'] if item['member']==w['member'])
    routine,=(item for item in image['symbols'] if item['name']==w['symbol'] and item['address']==w['entry'])
    start=offset(w['entry'])
    code=ram[start:start+routine['bytes']]
    check(len(code)==routine['bytes'] and digest(code)==w['functionSha256']==routine['sha256'],'inactive function')
    check(0<=w['site']-w['entry']<=len(code)-4*len(w['words']),'instruction interval')
    check([integer(ram,w['site']+4*i) for i in range(len(w['words']))]==[int(x,16) for x in w['words']],
          'instruction bytes')
    return dict(code_start=w['entry'],code_end=w['entry']+len(code),code_sha256=digest(code))


def find_state(ram,build,*,component,state_offset,tick_offset,scenario_offset):
    """Call only with offsets from this build and a proven component base pointer."""
    check(len(ram)==2**21,'PS1 main RAM')
    for field in (state_offset,tick_offset,scenario_offset):
        check(type(field) is int and 0<field<=1024 and not field%4,'field offset')
    check(state_offset!=scenario_offset,'overlapping fields')
    def vptr(name):
        address,=(item['vptr'] for image in build['images'] for item in image['objects']
                  if item['name']==name)
        return address
    check(integer(ram,component)==vptr('_ZTV21HarnessSceneComponent'),'component vtable')
    state=integer(ram,component+state_offset)
    check(integer(ram,state)==vptr('_ZTV12HarnessState'),'state vtable')
    check(integer(ram,component+scenario_offset)==6,'scenario')
    return dict(component=component,state=state,tick=integer(ram,state+tick_offset))


def compare_frame(ram,build,witness,execution,layout):
    from mips import evidence
    active=active_function(ram,build,witness)
    check(execution['entry']['regs']['g0.a0']==layout['component'],'different receiver')
    if witness.get('mode')=='jalr-delay':
        fields=build['fields']
        check(fields['complete'] and fields['layout']==dict(scenario_offset=40,state_offset=68,tick_offset=4)
              and all(layout[k]==v for k,v in fields['layout'].items()),'R5 getter layout')
        for label in ('call','revision','use'):
            check(integer(ram,witness[label+'Site'])==witness[label+'Opcode'],'inactive '+label)
    state=find_state(ram,build,**layout)
    measured=evidence(witness,execution,state['tick'])
    trace=execution['gainTrace']
    check(trace['tick']==state['tick'] and trace['gain']==build['source']['codeGain']==witness['gain']
          and trace['result']==measured['predictedResult'],'gain result')
    if witness.get('mode')=='jalr-delay':
        check(trace['call']['regs']['g0.s4']==witness['callTarget']==trace['callee']['pc']
              and trace['call']['regs']['g0.s2']==(trace['result']-1)&0xffffffff
              and trace['used']['regs']['g0.a1']==trace['result'],'R5 product and use')
    return dict(**active,**state,gain=trace['gain'],result=trace['result'],qualification=False)
