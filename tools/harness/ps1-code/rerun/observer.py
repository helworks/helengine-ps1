"""Frozen PS1 Code observations. No launch, stepping, restore or writes.

The caller owns the frozen session and supplies a signature and RGB24 digest
from that same observation. HUD strings are memory evidence, not OCR.
"""
import re
import struct

import checkpoint
import game
from game import require

BASE = 0x80000000
SIZE = 2**21
CHUNK = 65536
HUD = re.compile(rb'(?<![A-Za-z0-9_])(?:RESULT [0-9]+|REV [0-9]+  GAIN [0-9]+)\x00')


def _component(ram, build):
    require(build['fields']['complete'] is True, 'incomplete field layout')
    fields = build['fields']['layout']
    vptr, = (obj['vptr'] for im in build['images'] for obj in im['objects']
             if obj['name'] == '_ZTV21HarnessSceneComponent')
    game.runtime.offset(vptr)
    lo, hi = build.get('memory', {}).get('heap', (BASE, BASE+SIZE))
    require(BASE <= lo < hi <= BASE+SIZE, 'heap bounds')
    marker = struct.pack('<I', vptr)
    found = []
    pos = lo-BASE
    while (pos := ram.find(marker, pos, hi-BASE)) >= 0:
        pc = BASE+pos
        pos += 1
        if pc % 4 or pc + max(fields['scenario_offset'], fields['state_offset']) + 4 > hi:
            continue
        try:
            state = game.runtime.find_state(ram, build, component=pc, **fields)
        except (ValueError, struct.error):
            # A vtable address can also be present in constants or stale pointers.
            continue
        if lo <= state['state'] and state['state']+fields['tick_offset']+4 <= hi:
            found.append(pc)
    require(len(found) == 1, 'expected one HarnessSceneComponent in scenario 6')
    return found[0]


def from_ram(ram, build, witness, *, frame, signature, rgb):
    """Read an already captured physical RAM image without retaining the dump."""
    require(isinstance(ram, (bytes, bytearray)) and len(ram) == SIZE, 'PS1 RAM')
    component = _component(ram, build)
    # Keep every matching string in address order, including unexpected gains
    # or old results. Filtering by the desired answer would hide stale data.
    hud = [match[0][:-1].decode('ascii') for match in HUD.finditer(ram)]
    return game.sample(ram, build, witness, component=component, frame=frame,
                       signature=signature, rgb=rgb, hud=hud)


def read_ram(call, *, session_frame):
    """Read the 2 MiB RAM window under one Mednafen stop and mapping epoch."""
    frame, who = checkpoint._status(call, None, session_frame)
    before = call('get_state', {'cpu':'main'})['state']
    require(isinstance(before, dict) and type(before.get('g0.PC')) is int, 'missing CPU state')
    image = bytearray()
    epoch = None
    for start in range(0, SIZE, CHUNK):
        req = dict(memory_type='ram', address=start, length=CHUNK)
        reply = call('read_memory_batch', {'ranges':[req]})
        require(reply['state'] == 'frozen' and reply['consistency'] == 'frozen_boundary'
                and reply['total_bytes'] == CHUNK and len(reply['reads']) == 1, 'incomplete RAM batch')
        boundary = reply['boundary']
        clocks = boundary['clocks']
        require(boundary['runtime_generation'] == who['launch']
                and clocks == [dict(domain='mednafen.frame', value=frame)]
                and type(clocks[0]['value']) is int, 'wrong launch or clock')
        pair = boundary['stop_epoch'], boundary['memory_mapping_epoch']
        require(all(isinstance(v,str) and v for v in pair) and (epoch is None or pair == epoch),
                'mixed RAM epochs')
        epoch = pair
        part = reply['reads'][0]
        require(type(part['index']) is int and part['index'] == 0
                and all(type(part[k]) is type(v) and part[k] == v for k,v in req.items()), 'RAM range')
        chunk = bytes.fromhex(part['hex'])
        require(len(chunk) == CHUNK, 'short RAM read')
        image.extend(chunk)
    require(call('get_state', {'cpu':'main'})['state'] == before, 'CPU drift')
    require(checkpoint._status(call, who['cueGraph'], frame) == (frame, who), 'session drift')
    return bytes(image)


def observe(call, build, witness, *, frame, signature, rgb, session_frame=None):
    """frame is the comparison point. session_frame is the current host counter."""
    ram = read_ram(call, session_frame=frame if session_frame is None else session_frame)
    return from_ram(ram, build, witness, frame=frame, signature=signature, rgb=rgb)
