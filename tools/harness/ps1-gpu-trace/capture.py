"""Capture a cold, neutral PS1 run using the Linux diagnostic build."""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'hardware-profiles')]
import experiment
import hardware
from report import inspect_trace
from hardware import require

WINDOW_PIN = '80b3f02169e2fc474381827d8e4b27d344a6d77af6d55cf29f31da364b901298'
WARM_PIN = '34cd46f209a0af05a24b85e290a7357c657082da2d738b23f29000f07adc2a1c'
WARMCD_PIN = '61eb6b4aba1531e2563a76aedaeaccf1de68267866c075874d17ec98a4018405'


def token(cfg):
    hardware.settings('ps1', cfg)
    fields = [cfg['cpu_percent'], cfg['ram_mib']['ram']]
    if 'io' in cfg:
        fields.extend(cfg['io'][k] for k in hardware.PS1_IO)
    if 'gpu_percent' in cfg:
        fields.append('gpu=' + str(cfg['gpu_percent']))
    return ':'.join(map(str, fields))


def vram(client, launch, frame):
    """Check all 1 MiB at the same frozen stop. Retain only the digest."""
    epoch = None
    digest = hashlib.sha256()
    for addr in range(0, 1 << 20, 65536):
        ranges = [dict(memory_type='gpu', address=addr, length=65536)]
        batch = experiment.request(client, 'read_memory_batch', dict(ranges=ranges))
        bound = batch['boundary']
        if epoch is None:
            epoch = bound['stop_epoch']
        require(bound['runtime_generation'] == launch and isinstance(epoch, str)
                and epoch.startswith(f'f{frame}#s') and epoch.split('#s')[1].isdigit()
                and epoch == bound['stop_epoch'] == bound['memory_mapping_epoch']
                and bound['clocks'] == [dict(domain='mednafen.frame', value=frame)], 'VRAM stop changed')
        digest.update(experiment.decode_batch(batch, ranges))
    return digest.hexdigest()


def require_activity(result, cpu_after, max_idle_frames):
    last = result['last_draw_frame']
    if cpu_after:
        require(last is not None and last > cpu_after, 'no GPU dispatch after CPU switch')
    if max_idle_frames is not None:
        require(last is not None and result['trailing_frames'] <= max_idle_frames,
                f"last GPU dispatch at {last}, idle for {result['trailing_frames']} frames")


def capture(bundle, media, output, cfg, frames, limit, *, dispatch=True, cpu_after=0,
            cd_pause_guard=False, max_idle_frames=None):
    require(type(frames) is int and frames > 0 and type(limit) is int and 1 <= limit <= 10_000_000,
            'frame count or word limit')
    require(type(cpu_after) is int and 0 <= cpu_after < frames and cpu_after <= 9999999
            and (not cpu_after or cfg['cpu_percent'] > 100), 'invalid CPU switch frame')
    require(max_idle_frames is None or (dispatch and type(max_idle_frames) is int
            and 0 <= max_idle_frames < frames), 'invalid idle frame limit or missing dispatch')
    variant, pin = ('warm', WARM_PIN) if cpu_after else ('window', WINDOW_PIN)
    if cd_pause_guard:
        require(cpu_after and cfg.get('io', {}).get('cd_read', 1) > 1,
                'CD pause guard requires delayed CPU and accelerated CD')
        variant, pin = 'warmcd', WARMCD_PIN
    binary = (bundle/variant/'emucap-mcp').resolve(strict=True)
    guest = (bundle/variant/'mednafen').resolve(strict=True)
    meta = json.loads(guest.with_suffix('.emucap-build.json').read_bytes(), object_pairs_hook=hardware.unique)
    require(meta['patchset_sha256'] == pin and meta['binary_sha256'] == experiment.digest(guest),
            'unexpected trace build')
    media = media.resolve(strict=True)
    identity = experiment.media_digest('ps1', media)
    expected = token(cfg) + (f':after={cpu_after}' if cpu_after else '')
    rid = secrets.token_hex(16)
    output = output.absolute()
    output.mkdir(mode=0o700, exist_ok=False)
    output = output.resolve(strict=True)
    words, draws = output/'words.jsonl', output/'dispatch.jsonl'

    def factory(executable, env, log_dir):
        env = {k:v for k,v in env.items() if not k.startswith('HELWORKS_PS1_GPU_')}
        env.update(MEDNAFEN_BIN=str(guest), HELWORKS_PS1_GPU_TRACE=str(words),
                   HELWORKS_PS1_GPU_FRAMES=str(frames),
                   HELWORKS_PS1_GPU_RUN_ID=rid, HELWORKS_PS1_GPU_CONTENT_SHA256=identity,
                   HELWORKS_PS1_GPU_LIMIT=str(limit), SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy')
        if cpu_after:
            env['HELWORKS_PS1_GPU_CPU_AFTER'] = str(cpu_after)
        if dispatch:
            env['HELWORKS_PS1_GPU_EXECUTION'] = str(draws)
        return experiment.Mcp(executable, env, log_dir)

    with experiment.session(binary, media, output/'session', 'ps1', cfg, factory=factory) as (client, hw):
        require(hw['build'] == 'sha256:' + meta['binary_sha256'] and hw['content_sha256'] == identity,
                'wrong runtime')
        call = lambda name, args=None: experiment.request(client, name, args)
        s = call('status')
        require(s['frame'] == 0 and s['launch_start']['controlled'] is True
                and s['launch_start']['boundary'] == 'pre_first_instruction', 'expected F0')
        ack = call('debug', dict(operation='set_input', arguments=dict(buttons=[]),
                                 known_capability_revision=s['capability_revision']))
        require(ack['status'] == 'ok' and ack['applied_buttons'] == [], 'expected neutral input')
        step = call('step', dict(unit='frames', count=frames))
        require(step['status'] == 'completed' and step['state'] == 'frozen' and step['unit'] == 'frames'
                and step['frame'] == step['count'] == step['requested'] == frames, 'wrong final stop')
        pixels = vram(client, hw['launch_id'], frames)

    report = inspect_trace(words, run_id=rid, content_sha256=identity)
    summary = report['summary']
    require(summary['header']['profile'] == expected and summary['header']['limit'] == limit
            and summary['end']['frames'] == frames and summary['end']['written'] > 0, 'trace coverage')
    report.update(binding=hardware.binding(hw), runId=rid, frame=frames, vramSha256=pixels,
                  mcpSha256=experiment.digest(binary), emulator=meta, input='neutral')
    if cpu_after:
        report['cpuSchedule'] = dict(stockThroughFrame=cpu_after, firstAcceleratedFrame=cpu_after+1,
                                     targetPercent=cfg['cpu_percent'])
    if cd_pause_guard:
        report['cdPauseGuard'] = True
    if dispatch:
        from execution.validate import validate
        report['dispatch'] = validate(words, draws, submissions_sha256=summary['sha256'])
        require_activity(report['dispatch'], cpu_after, max_idle_frames)
        if max_idle_frames is not None:
            report['maxIdleFrames'] = max_idle_frames
    with (output/'report.json').open('x', encoding='utf8') as out:
        json.dump(report, out, sort_keys=True, allow_nan=False)
    return report


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('bundle','media','output'):
        cli.add_argument(name, type=Path)
    cli.add_argument('--frames', type=int, required=True)
    cli.add_argument('--limit', type=int, default=1_000_000)
    cli.add_argument('--cpu', type=int, default=100)
    cli.add_argument('--cpu-after', type=int, default=0, metavar='N',
                     help='keep CPU at 100%% through frame N, then use --cpu (requires warm build)')
    cli.add_argument('--ram', type=int, default=2)
    cli.add_argument('--submissions-only', action='store_true')
    cli.add_argument('--max-idle-frames', type=int, metavar='N',
                     help='reject runs ending with more than N frames without a GPU dispatch')
    cli.add_argument('--cd-pause-guard', action='store_true',
                     help='let an in-flight Pause command finish before another fast CD data sector')
    hardware.io_arguments(cli)
    hardware.gpu_argument(cli)
    a = cli.parse_args()
    try:
        cfg = list(hardware.plan('ps1', a.cpu, {'ram':a.ram}, hardware.io_overrides(a), a.gpu).values())[-1]
        r = capture(a.bundle, a.media, a.output, cfg, a.frames, a.limit,
                    dispatch=not a.submissions_only, cpu_after=a.cpu_after,
                    cd_pause_guard=a.cd_pause_guard, max_idle_frames=a.max_idle_frames)
        print(json.dumps(r['summary'], indent=2))
        if 'dispatch' in r:
            print(json.dumps({k:r['dispatch'][k] for k in ('draws','last_draw_frame','trailing_frames')}))
    except (ValueError, OSError, RuntimeError, KeyError) as exc:
        cli.error(str(exc))
