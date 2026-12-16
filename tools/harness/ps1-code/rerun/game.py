"""Game observations for the PS1 Harness Code A/A/B rerun.

Session, reset/restore, input replay, and instruction evidence are separate
contracts. Hashes supplied by callers must come from their frozen captures.
"""
import re
import struct
import sys
from pathlib import Path

SYMBOLS = Path(__file__).resolve().parents[1] / 'symbols'
sys.path.insert(0, str(SYMBOLS))
try:
    import runtime
finally:
    sys.path.pop(0)

MASK = 0xffffffff
GAINS = {'A': 3, 'B': 5}
FIELDS = ('frame', 'completed', 'tick', 'hud', 'signature', 'rgb', 'codeSha256')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _check(row, gain):
    require(isinstance(row, dict) and all(k in row for k in FIELDS), 'missing game observation')
    for name in ('signature', 'rgb', 'codeSha256'):
        digest = row[name]
        require(isinstance(digest, str) and re.fullmatch('[a-f0-9]{64}', digest), name)
    for name in ('frame', 'completed'):
        require(type(row[name]) is int and row[name] > 0, name)
    ticks = row['tick']
    require(type(ticks) is list and len(ticks) == 1 and type(ticks[0]) is int
            and 0 < ticks[0] <= MASK, 'one positive uint32 Tick required')
    result = (1 + gain * ticks[0]) & MASK
    hud = row['hud']
    pair = [f'RESULT {result}', f'REV 1  GAIN {gain}']
    require(type(hud) is list and len(hud) >= 2 and hud == pair * (len(hud)//2),
            'unexpected RESULT or REV/GAIN in HUD')
    return result


def sample(ram, build, witness, *, component, frame, signature, rgb, hud):
    """Decode a frozen 2 MiB RAM observation using the linked symbols of this build.

    The caller identifies the receiver and provides HUD strings, the capture
    signature and decoded RGB24 hash from that same stop.
    """
    require(isinstance(ram, (bytes, bytearray)) and len(ram) == 2**21, 'PS1 RAM')
    require(type(component) is int, 'component')
    gain = GAINS.get(build['version'])
    source = build['source']
    require(source.get('scenario') == 6 and source.get('codeRevision') == 1
            and gain is not None and gain == source['codeGain'] == witness['gain']
            and witness['symbol'] == '_ZN21HarnessSceneComponent11PresentCodeEv',
            'PresentCode variant')
    fields = build['fields']
    require(fields['complete'] is True and set(fields['layout']) ==
            {'scenario_offset', 'state_offset', 'tick_offset'}, 'getter layout')
    try:
        function = runtime.active_function(ram, build, witness)
        state = runtime.find_state(ram, build, component=component, **fields['layout'])
        diag = runtime.frame_diagnostics(ram, build)
    except (KeyError, IndexError, StopIteration, struct.error) as exc:
        raise ValueError('missing symbol or field') from exc
    require(diag['transition'] == 0, 'scene transition')
    row = dict(frame=frame, completed=diag['completedFrames'], tick=[state['tick']],
               hud=hud.copy() if type(hud) is list else hud, signature=signature, rgb=rgb,
               codeSha256=function['code_sha256'])
    _check(row, gain)
    return row


def validate(before, replay, changed):
    """Compare the three observations only. Does not attest their execution history."""
    result_a = _check(before, GAINS['A'])
    _check(replay, GAINS['A'])
    result_b = _check(changed, GAINS['B'])
    require(all(before[k] == replay[k] for k in FIELDS), 'A replay differs')
    require(all(before[k] == changed[k] for k in ('frame', 'completed', 'tick')),
            'different observation point')
    for key in ('codeSha256', 'signature', 'rgb'):
        require(before[key] != changed[key], 'unchanged ' + key)
    require(result_a != result_b, 'indistinguishable uint32 results')
    return dict(frame=before['frame'], completed=before['completed'], tick=before['tick'][0],
                gainA=GAINS['A'], gainB=GAINS['B'], resultA=result_a, resultB=result_b,
                rgbChanged=True, qualification=False, restorationVerified=False, executionVerified=False)
