"""Pure evidence validation for a full-memory, single-launch GameCube Pause recording."""


def batches(cap):
    """Cover every advertised window in order without exceeding any advertised limit."""
    limit = min(cap['max_range_bytes'], cap['max_total_bytes'])
    if limit < 1 or cap['max_ranges'] < 1 or not cap['windows']:
        raise ValueError('Invalid memory capability')
    for window in cap['windows']:
        start, length = window['address'], window['length']
        if length < 1: raise ValueError('Empty advertised memory window')
        for offset in range(0, length, limit):
            yield [dict(memory_type=window['memory_type'], address=start+offset,
                        length=min(limit, length-offset))]


def decode_batch(reply, ranges):
    """Require exact metadata and bytes from a frozen atomic batch."""
    if reply.get('state') != 'frozen' or reply.get('consistency') != 'frozen_boundary':
        raise ValueError('Memory was not observed at a frozen boundary')
    reads = reply.get('reads', [])
    expected = sum(r['length'] for r in ranges)
    if len(reads) != len(ranges) or reply.get('total_bytes') != expected:
        raise ValueError('Memory reply does not cover the requested ranges')
    result = []
    for i, (read, region) in enumerate(zip(reads, ranges)):
        if read.get('index') != i or any(read.get(k) != region[k] for k in ('memory_type','address','length')):
            raise ValueError('Wrong memory range identity')
        raw = bytes.fromhex(read['hex'])
        if len(raw) != region['length']: raise ValueError('Truncated memory bytes')
        result.append(raw)
    return b''.join(result)


def frozen_equal(samples):
    """Require five complete observations and no drift within or between them."""
    if len(samples) < 5: return False
    first = samples[0]
    return all(s['state'] == s['stateAfter'] == 'frozen' and
               s['frame'] == s['frameAfter'] == first['frame'] and
               all(s[k] == first[k] for k in ('launchId','registers','ram')) for s in samples)


def coverage(status, registers, ram):
    """Require full GC MEM1 plus every advertised CPU and additional memory window."""
    cpus = {c['id'] for c in status['cpu_targets']}
    if not cpus or set(registers) != cpus or any(not v for v in registers.values()): return False
    expected = sorted((w['memory_type'],w['address'],w['length']) for w in status['memory_batch_capability']['windows'])
    actual = sorted((w['memory_type'],w['address'],w['bytes']) for w in ram)
    required = {('main',0x80000000,24*1024*1024)}
    if actual != expected or not required.issubset(set(expected)): return False
    ppc = {'cpu.r'+str(i) for i in range(32)} | {'cpu.'+k for k in ('pc','lr','ctr','cr','xer','msr')}
    return ppc.issubset(registers.get('main',{}))


def validate_binding_state(raw, binding):
    """Decode only the statically verified PowerPC HarnessState ABI."""
    if len(raw) != 36: raise ValueError('Wrong HarnessState byte count')
    state = {name:int.from_bytes(raw[offset:offset+length],'big')
             for name,offset,length in [('vptr',0,4),('Tick',4,4),('Held',8,8),
                                        ('Seen',16,8),('Released',24,8),('Digest',32,4)]}
    if state['vptr'] != binding['breakpoint']['stateExpectedVptr']:
        raise ValueError('Live object is not the pinned HarnessState')
    return state
