"""PS1 menu disc bindings and deterministic, one-based input movie."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'iteration'))
from dense_replay import BINARY, FIRMWARE, digest, headless, require


def binding(root, manifest, version):
    cue = root/version/'disc/helengine_ps1.cue'
    build = manifest['variants'][version]
    require(build['startup'] == 'DemoDiscMainMenu' and
            build['generated']['scenes'] == ['DemoDiscMainMenu','harness-code'], 'unexpected scene order')
    require(headless.session.media_digest('ps1',cue) == build['cueGraph'], 'wrong disc')
    return cue, build, manifest['targets'][version]


def movie(frames, presses, hold):
    require(type(hold) is int and hold > 0 and len(presses) == 2 and
            1 < presses[0] < presses[0]+hold < presses[1] < presses[1]+hold <= frames, 'invalid presses')
    return [['cross'] if any(p <= f < p+hold for p in presses) else [] for f in range(1, frames+1)]


def intervals(rows):
    start = 0
    for i in range(1, len(rows)+1):
        if i == len(rows) or rows[i] != rows[start]:
            yield i, rows[start]
            start = i
