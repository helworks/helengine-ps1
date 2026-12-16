"""Windows side of the opt-in, muted PS1 preview. Every edit starts a fresh process."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import time


def wsl(path):
    path = Path(path).resolve(strict=True)
    if path.drive.lower() != 'c:':
        raise ValueError('local PS1 preview requires a path on C:')
    return '/mnt/c/' + path.relative_to(path.anchor).as_posix()


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


class LocalRerun:
    ram_preview = False

    def __init__(self, lease, base, firmware, frames, ram_preview=False):
        self.frames = frames
        self.lease = lease
        self.ram_preview = ram_preview
        root = base/'ps1-gpu-8000'
        binary = root/'dense/mednafen'
        self.identity = dict(guest=sha(binary), firmware=sha(firmware))
        if self.identity['guest'] != '96bb19d699647e2fc8529463a71cb6b5787a578205318044308a9b14f75f357c':
            raise ValueError('expected the reviewed psx_dense build')
        if self.identity['firmware'] != '6e47b4ec230ccd742d5f1afbd565a0516e2e13923b68272403a4c4e1d43bde46':
            raise ValueError('expected OpenBIOS 12c22eed')
        self.cmd = ['wsl.exe', '--exec', 'env', 'HELWORKS_SWEET_TEMP='+wsl(lease),
                    'python3', '-B', wsl(Path(__file__).with_name('local_guest.py')),
                    '--binary', wsl(binary), '--runtime', wsl(root/'runtime'),
                    '--firmware', wsl(firmware), '--frames', str(frames)]
        self.observed = {}

    def command(self, cue, home):
        args = [*self.cmd, '--cue', wsl(cue), '--home', wsl(home)]
        if not self.ram_preview:
            return args
        if (cue.name != 'helengine_ps1.cue' or cue.read_text(encoding='ascii').split() !=
                ['FILE','"helengine_ps1.bin"','BINARY','TRACK','01','MODE2/2352','INDEX','01','00:00:00']
                or cue.with_suffix('.bin').stat().st_size > 16 * 1024 * 1024):
            raise ValueError('RAM preview requires the small single-track gameplay disc')
        # Private mount vanishes with the guest. Pass paths as argv, never as shell code.
        return [*args[:4], 'unshare', '--user', '--map-root-user', '--mount', '--propagation','private',
                'sh','-ec', 'home=$1; shift; mount -t tmpfs -o size=64m,mode=0700,nosuid,nodev tmpfs "$home"; exec "$@"',
                'sh', wsl(home), *args[4:], '--cache-disc']

    def measure(self, cue, expected):
        start = time.perf_counter()
        if sha(cue.with_suffix('.bin')) != expected:
            raise ValueError('raw disc changed before replay')
        # Native Windows cleanup avoids a long series of WSL filesystem round trips.
        with tempfile.TemporaryDirectory(dir=self.lease, prefix='ps1-guest-') as home:
            result = subprocess.run(self.command(cue,home),
                                    check=True, stdout=subprocess.PIPE, timeout=90)
        data = json.loads(result.stdout)
        if sha(cue.with_suffix('.bin')) != expected:
            raise ValueError('raw disc changed during replay')
        point = self.endpoint(data, self.frames)
        if self.observed.setdefault(expected, point) != point:
            raise ValueError('non-repeatable PS1 endpoint')
        return dict(**self.identity, **point, qualification=False, rawSha256=expected, ramPreview=self.ram_preview,
                    launchMs=round(data['launch_s']*1000, 2), stepMs=round(data['step_s']*1000, 2),
                    readMs=round(data['read_s']*1000, 2), guestMs=round(data['elapsed_s']*1000, 2),
                    rerunMs=round((time.perf_counter()-start)*1000, 2))

    @staticmethod
    def endpoint(data, frames):
        for key, frame in (('initial', 0), ('final', frames)):
            row = data[key]
            if (row['frame'], row['system'], row['state']) != (frame, 'psx', 'frozen'):
                raise ValueError('wrong PS1 stop')
        dense, state = data['dense'], data['state']
        if not dense or dense['frame'] != frames or not dense['image'] or len(state) != 117:
            raise ValueError('missing endpoint observation')
        registers = json.dumps({'main':state}, sort_keys=True, separators=(',',':')).encode()
        return dict(frame=frames, registers=hashlib.sha256(registers).hexdigest(),
                    memory=dense['memory_sha256'], ram=data['ram_sha256'], image=dense['image'],
                    hud=data['hud'], result=data['result'], tick=data['tick'])
