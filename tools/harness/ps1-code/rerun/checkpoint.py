"""Session-local PSX checkpoints. The caller owns an exclusive, frozen session.

call(method, args) returns the successful payload or raises. Both processes
must see the same absolute private path. expected_frame is the *current*
host frame for each operation. Verify game progress separately after load.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import re


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _digest(value):
    return isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value) is not None


def _frame(value):
    _require(type(value) is int and value >= 0, 'invalid session frame')
    return value


def _status(call, cue, frame, *, saving=False):
    s = call('status', {})
    try:
        r = s['runtime_instance']
        e = s['emulator_identity']
        b = s['continuity']['runtime_binding']
        c = r['content_identity']
        n = s['native_control']
        launch = r['launch_id']
        pid = r['emulator_pid']
        _require(s['connected'] is True and s['system'] == 'psx' and s['state'] == 'frozen'
                 and s['identity_guard']['protected'] is True and r['process_state'] == 'alive'
                 and r['adapter'] == e['adapter'] == 'mednafen', 'expected frozen managed PSX')
        _require(isinstance(launch, str) and launch and type(pid) is int and pid > 0
                 and b['state'] == 'bound' and launch == b['current_launch_id']
                 == b['live_launch_id'] == e['launch_id'], 'generation binding')
        _require(isinstance(r['content'], str) and r['content'] and r['content'] == e['content']
                 and c['scope'] == 'cue_graph' and c['algorithm'] == 'sha256'
                 and _digest(c['digest']) and (cue is None or cue == c['digest']), 'wrong disc')
        current = _frame(s['frame'])
        _require(frame is None or current == _frame(frame), 'unexpected session frame')
        contexts = ('frame_boundary',) if saving else ('frame_boundary', 'cpu_callback')
        _require(n['context'] in contexts and n['valid'] is True and n['parked'] is True
                 and _frame(n['completed_frames']) == current, 'invalid native stop')
        who = dict(launch=launch, pid=pid, content=r['content'], cueGraph=c['digest'])
        return current, who
    except (KeyError, TypeError) as exc:
        raise ValueError('incomplete session status') from exc


def _paths(path):
    state = Path(path)
    _require(state.is_absolute() and state.parent.resolve(strict=True) == state.parent
             and state.parent.is_dir(), 'absolute state path in a private directory required')
    return state, Path(str(state) + '.emucap-binding.json')


def _read(path):
    _require(not path.is_symlink() and path.is_file(), 'missing or linked checkpoint file')
    return path.read_bytes()


def _files(paths, who, reply):
    state, record = paths
    raw = _read(state)
    sidecar = _read(record)
    meta = json.loads(sidecar)
    actual = dict(bytes=len(raw), sha256=sha256(raw).hexdigest())
    try:
        cb = reply['content_binding']
        _require(reply['status'] == 'completed' and reply['save_point']['verified'] is True
                 and reply['save_point']['stop'] == 'frame_boundary', 'unverified save')
        _require(raw and type(meta['state']['bytes']) is int and meta['state'] == actual
                 and cb['state'] == actual and cb['record'] == str(record), 'state or record mismatch')
        binding = meta['binding']
        media = binding['content']
        _require(cb['format'] == meta['format'] == 'emucap-state-binding'
                 and cb['version'] == meta['version'] == 1 and cb['binding'] == binding
                 and meta['saved_launch_id'] == who['launch'] and _digest(meta['digest'])
                 and binding['system'] == 'psx' and binding['adapter'] == 'mednafen'
                 and media['scope'] == 'cue_graph' and media['algorithm'] == 'sha256'
                 and media['digest'] == who['cueGraph'], 'wrong disc or generation in binding')
    except (KeyError, TypeError) as exc:
        raise ValueError('incomplete checkpoint binding') from exc
    return dict(state=actual, binding=dict(bytes=len(sidecar), sha256=sha256(sidecar).hexdigest()))


def save(call, path, *, expected_cue=None, expected_frame=None):
    """Save to a new state/sidecar pair at a verified frame boundary."""
    paths = _paths(path)
    _require(not any(os.path.lexists(p) for p in paths), 'checkpoint path already in use')
    frame, who = _status(call, expected_cue, expected_frame, saving=True)
    reply = call('save_state', {'path': str(paths[0])})
    _, after = _status(call, who['cueGraph'], frame, saving=True)
    _require(after == who, 'generation changed during save')
    files = _files(paths, who, reply)
    return dict(path=str(paths[0]), identity=who, frame=frame, files=files, reply=reply)


def restore(call, checkpoint, *, expected_cue=None, expected_frame=None):
    """Reuse a checkpoint only within its original launch, with no host frame rewind."""
    saved = _frame(checkpoint['frame'])
    who = checkpoint['identity']
    _require(expected_cue is None or expected_cue == who['cueGraph'], 'wrong disc for checkpoint')
    paths = _paths(checkpoint['path'])
    files = _files(paths, who, checkpoint['reply'])
    _require(files == checkpoint['files'], 'checkpoint changed before load')
    frame, current = _status(call, who['cueGraph'], expected_frame)
    _require(current == who and frame >= saved, 'generation changed or session frame regressed')
    reply = call('load_state', {'path': str(paths[0])})
    _, after = _status(call, who['cueGraph'], frame)
    _require(after == who, 'generation changed during load')
    _require(isinstance(reply, dict) and reply.get('status') == 'completed'
             and reply.get('frame_counter') == 'host_session'
             and reply.get('frame_counter_rewound') is False, 'invalid load counter receipt')
    _require(_files(paths, who, checkpoint['reply']) == files, 'checkpoint changed during load')
    return dict(path=str(paths[0]), frame=frame, saved_frame=saved, identity=after, reply=reply)
