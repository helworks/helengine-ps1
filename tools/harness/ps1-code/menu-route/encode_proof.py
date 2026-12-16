"""Encode the complete cold-boot PS1 proof. No audio or frame selection.

Run python -I -B encode_proof.py ROOT OUTPUT using a verified private
HELWORKS_SWEET_TEMP lease. OUTPUT must not exist. Keep encode.json and
frames.jsonl private. The first frame of each pass starts at 0,55,110,165s.
The encoder attests file order and timing only. The capture journal must
independently establish a single run, provenance, and the input movie.
"""
import argparse
from fractions import Fraction
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory

from PIL import Image

PASSES = ('A1', 'A2', 'B1', 'B2')
COUNT = 3300
FPS = 60
SIZE = (320, 240)
LIMIT = 2_000_000
CLIPS = (('clip.mp4', 'hevc', 'hvc1'), ('clip-h264.mp4', 'h264', 'avc1'))
FFMPEG = ('ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-n')
OUTPUT = ('-map', '0:v:0', '-map_metadata', '-1', '-map_chapters', '-1',
          '-an', '-sn', '-dn', '-vf', 'setsar=1', '-fps_mode', 'passthrough', '-threads:v', '4',
          '-video_track_timescale', '60000', '-movflags', '+faststart')


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def digest(path):
    with path.open('rb') as f:
        h = sha256()
        while part := f.read(1 << 20):
            h.update(part)
        return h.hexdigest()


def private_root():
    path = Path(os.environ['HELWORKS_SWEET_TEMP'])
    require(path.parent == Path('C:/sweet-temp') and path.is_dir()
            and path.resolve(strict=True) == path, 'verified Sweet Storage lease required')
    return path


def plain(path, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    require(expected(info.st_mode) and not (getattr(info, 'st_file_attributes', 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT), f'linked or invalid path: {path}')


def inventory(root, count):
    frames = root / 'frames'
    plain(frames, True)
    require({p.name for p in frames.iterdir()} == set(PASSES), 'expected four passes')
    names = [f'{i:06}.png' for i in range(1, count + 1)]
    for run in PASSES:
        path = frames / run
        plain(path, True)
        require(sorted(p.name for p in path.iterdir()) == names, f'{run}: wrong frame set')
        for name in names:
            plain(path / name)
    return [frames / run / name for run in PASSES for name in names]


def pixels(path):
    raw = path.read_bytes()
    with Image.open(io.BytesIO(raw), formats=['PNG']) as im:
        require(im.width <= 2048 and im.height <= 1024 and im.n_frames == 1,
                f'unsupported PS1 frame: {path}')
        rgb = im.convert('RGB')
        preview = rgb if im.size == SIZE else rgb.resize(SIZE, Image.Resampling.LANCZOS)
        frame = preview.tobytes()
        return frame, dict(width=im.width, height=im.height, pngSha256=sha256(raw).hexdigest(),
                           rgbSha256=sha256(rgb.tobytes()).hexdigest(),
                           normalizedSha256=sha256(frame).hexdigest())


def master(root, paths, work):
    path = work / 'master.mp4'
    journal = work / 'frames.jsonl'
    args = [*FFMPEG, '-f', 'rawvideo', '-pixel_format', 'rgb24', '-video_size', '320x240',
            '-framerate', str(FPS), '-i', 'pipe:0', *OUTPUT, '-c:v', 'libx264rgb',
            '-crf', '0', '-preset', 'veryfast', '-pix_fmt', 'rgb24', path]
    stream_hash = sha256()
    with journal.open('xb') as log, subprocess.Popen(args, stdin=subprocess.PIPE) as proc:
        try:
            with proc.stdin:
                for i, file in enumerate(paths):
                    data, details = pixels(file)
                    stream_hash.update(data)
                    proc.stdin.write(data)
                    row = dict(path=file.relative_to(root).as_posix(), index=i, pts=i,
                               frame=int(file.stem), passage=file.parent.name, **details)
                    log.write((json.dumps(row, separators=(',', ':')) + '\n').encode())
        except BaseException:
            if proc.poll() is None:
                proc.kill()
            raise
        require(proc.wait() == 0, 'master encode failed')
    # Compare all decoded normalized frames byte for byte via their stream hash.
    decoded = subprocess.check_output([*FFMPEG, '-i', path, '-map', '0:v:0', '-pix_fmt', 'rgb24',
                                       '-fps_mode', 'passthrough', '-f', 'hash', '-hash', 'sha256',
                                       'pipe:1'], text=True).strip()
    require(decoded == 'SHA256=' + stream_hash.hexdigest(), 'master RGB mismatch')
    return path, journal, stream_hash.hexdigest()


def inspect(path, codec, tag, count):
    report = json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-show_entries',
        'stream=codec_name,codec_tag_string,width,height,pix_fmt,sample_aspect_ratio,'
        'avg_frame_rate,time_base,duration_ts,nb_frames:frame=pts', '-of', 'json', path]))
    require(len(report['streams']) == 1, 'expected exactly one silent video stream')
    stream = report['streams'][0]
    require(stream['codec_name'] == codec and stream['codec_tag_string'] == tag, 'codec mismatch')
    require((stream['width'], stream['height']) == SIZE and stream['sample_aspect_ratio'] == '1:1',
            'geometry mismatch')
    require(stream['pix_fmt'] == ('gbrp' if path.name == 'master.mp4' else 'yuv420p'),
            'pixel format mismatch')
    scale = Fraction(stream['time_base'])
    require(Fraction(stream['avg_frame_rate']) == FPS and int(stream['nb_frames']) == count
            and scale * int(stream['duration_ts']) == Fraction(count, FPS), 'timing mismatch')
    frames = report['frames']
    require(len(frames) == count and all(f['pts'] * scale * FPS == i for i, f in enumerate(frames)),
            'unexpected presentation timestamps')
    return dict(path=path.name, sha256=digest(path), durationS=count / FPS, fps=FPS)


def clip(master_file, name, codec, tag, count):
    encoder = 'libx265' if codec == 'hevc' else 'libx264'
    extra = ['-x265-params', 'pools=4:frame-threads=2:log-level=error'] if codec == 'hevc' else []
    for crf in (21, 25, 29, 33, 38, 44, 50):
        trial = master_file.parent / f'{crf}-{name}'
        subprocess.run([*FFMPEG, '-i', master_file, *OUTPUT, '-c:v', encoder, '-preset', 'medium',
                        '-crf', str(crf), '-pix_fmt', 'yuv420p', '-tag:v', tag, *extra, trial],
                       check=True)
        if trial.stat().st_size <= LIMIT:
            path = trial.rename(master_file.parent / name)
            return inspect(path, codec, tag, count), path.stat().st_size, crf
    raise ValueError(f'{name} exceeds {LIMIT} bytes even at maximum compression')


def _encode(root, out, count):
    root = root.resolve(strict=True)
    require(not out.exists() and not out.is_symlink() and
            not out.resolve().is_relative_to(root / 'frames'), 'new output outside frames required')
    paths = inventory(root, count)
    with TemporaryDirectory(dir=private_root(), prefix='proof-') as folder:
        work = Path(folder)
        source, journal, stream = master(root, paths, work)
        total = len(paths)
        original = inspect(source, 'h264', 'avc1', total)
        video, fallback = [clip(source, *item, total) for item in CLIPS]
        report = dict(master=original, clips=[video[0], fallback[0]],
                      clipWindow=dict(startS=0, endS=total/FPS),
                      video=video[0]['path'], videoFallback=fallback[0]['path'],
                      bytes=video[1], fallbackBytes=fallback[1],
                      sha256=video[0]['sha256'], fallbackSha256=fallback[0]['sha256'],
                      frames=total, passes=list(PASSES), framesPerPass=count, timeBase='1/60',
                      frameLog=dict(path=journal.name, sha256=digest(journal)),
                      normalizedRGBSha256=stream, resize='320x240 Lanczos RGB24, full frame',
                      crf=dict(hevc=video[2], h264=fallback[2]))
        out.mkdir()
        for entry in (original, *report['clips'], report['frameLog']):
            dst = out / entry['path']
            with (work / entry['path']).open('rb') as before, dst.open('xb') as after:
                shutil.copyfileobj(before, after)
            require(digest(dst) == entry['sha256'], 'copy mismatch')
        with (out / 'encode.json').open('x', encoding='utf8') as f:
            json.dump(report, f, indent=2)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print(json.dumps(_encode(args.root, args.output, COUNT), indent=2))
