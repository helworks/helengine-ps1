"""Re-read one frozen dense frame after timeline_end. Raw data stays in memory."""
from dataclasses import dataclass, field
from pathlib import Path
import sys
from types import MappingProxyType

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'execution'))
try:
    import frame_scan
    from psx_execution import require
finally:
    sys.path.pop(0)

MAX_RANGES = 64


@dataclass(frozen=True)
class Snapshot:
    frame: int
    reg: str
    mem: str
    combined: str
    registers: MappingProxyType = field(repr=False)
    regions: tuple[bytes, ...] = field(repr=False)


def capture(call, identity, row, *, pins=None):
    """Verify the final frame_scan row and read its five regions in WINDOWS order."""
    frame = row['frame']
    require(type(frame) is int and frame >= 0 and type(row['pc']) is int
            and isinstance(row['mem'], str), 'dense frame required')

    def status():
        s = call('status', {})
        require(frame_scan.identity(s, pins=pins) == identity and s['state'] == 'frozen'
                and type(s['frame']) is int and s['frame'] == frame, 'generation or frame')
        return s['capability_revision']

    def registers():
        values = dict(call('get_state', {'cpu': 'main'})['state'])
        require(frame_scan.register_hash(values) == row['reg']
                and values['g0.PC'] == row['pc'], 'register mismatch')
        return values

    epochs = set()
    data = bytearray()

    def read(method, args):
        reply = call(method, args)
        boundary = reply['boundary']
        clocks = [c['value'] for c in boundary['clocks'] if c['domain'] == 'mednafen.frame']
        require(boundary['runtime_generation'] == identity['launch']
                and clocks == [frame] and type(clocks[0]) is int, 'batch binding')
        epoch = (boundary['stop_epoch'], boundary['memory_mapping_epoch'])
        epochs.add(epoch)
        require(all(epoch) and len(epochs) == 1, 'batch epoch')
        require(len(reply['reads']) == 1, 'batch size')
        data.extend(bytes.fromhex(reply['reads'][0]['hex']))
        return reply

    revision = status()
    regs = registers()
    # Reuse the scanner's range checks and canonical digest on the very same replies.
    mem = frame_scan.memory_hash(read)
    require(mem == row['mem'] and len(data) == frame_scan.SIZE, 'memory mismatch')
    require(registers() == regs and status() == revision, 'endpoint drift')
    regions = []
    offset = 0
    for _, _, size in frame_scan.WINDOWS:
        regions.append(bytes(memoryview(data)[offset:offset + size]))
        offset += size
    return Snapshot(frame, row['reg'], mem, frame_scan.combined(row['reg'], mem),
                    MappingProxyType(regs), tuple(regions))


def _region(window, left, right):
    name, base, size = window
    require(len(left) == len(right) == size, 'region size')
    ranges = []
    changed = count = 0
    if left != right:
        previous = -2
        for i, (a, b) in enumerate(zip(left, right)):
            if a == b:
                continue
            changed += 1
            if i != previous + 1:
                count += 1
                if count <= MAX_RANGES:
                    ranges.append([base + i, base + i + 1])
            elif count <= MAX_RANGES:
                ranges[-1][1] += 1
            previous = i
    return dict(memoryType=name, base=base, size=size, changedBytes=changed,
                rangeCount=count, ranges=ranges, truncated=count > MAX_RANGES)


def diff(left, right):
    """Report names and half-open address ranges only. Counts include omitted ranges."""
    require(left.frame == right.frame, 'different frames')
    require(left.registers.keys() == right.registers.keys(), 'different register sets')
    require(len(left.regions) == len(right.regions) == len(frame_scan.WINDOWS), 'region count')
    registers = sorted(k for k, v in left.registers.items() if right.registers[k] != v)
    regions = [_region(*args) for args in zip(frame_scan.WINDOWS, left.regions, right.regions)]
    return dict(frame=left.frame, registers=registers, regions=regions,
                changedBytes=sum(r['changedBytes'] for r in regions))
