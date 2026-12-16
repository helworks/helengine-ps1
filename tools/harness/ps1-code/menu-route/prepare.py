"""Prepare two private PS1 projects without starting the build CLI or emulator."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import uuid

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'rerun'))
import sources

PROJECT = Path('C:/dev/helprojs/demodisc')
MENU = 'assets/scenes/DemoDiscMainMenu.helen'
MENU_PIN = '622fb24535018fe784cc0fb4d7115c66570b14aa77e51ba3d098fd7a5d2cfd95'
RUNTIME = 'assets/codebase/menu/MenuComponent.cs'
RUNTIME_PIN = '3f6236d63b066496ec341ce9c481733d9ef30e78b4a4d07521d9d29f56d9ff92'
SCENES = 'DemoDiscMainMenu;harness-code'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def number(value):
    return struct.pack('<I', value)


def string(value):
    return number(len(value)) + value


def field(key, value):
    return string(key) + string(string(value))


def route(menu):
    """Change the first Rendering item in the pinned baked menu."""
    if digest(menu) != MENU_PIN:
        raise ValueError('unreviewed menu')
    # The tagged block ends at TargetId. Shorten the containing payload and
    # both string length fields. Keep the entity names aligned with ItemId.
    component = string(b'DemoDisc.menu.MenuItemComponent, DemoDisc') + number(0)
    old = field(b'TargetId', b'video_playback')
    end = menu.index(old) + len(old)
    start = menu.rindex(component, 0, end) + len(component)
    body = menu[start + 4:end]
    if (number(len(body)) != menu[start:start+4]
            or field(b'PanelId', b'scene-select') not in body
            or field(b'ItemId', b'scene-video-playback') not in body
            or string(b'ActionKind') + number(4) + number(2) not in body):
        raise ValueError('unrecognized menu component')
    body = body.replace(old, field(b'TargetId', b'harness-code'))
    result = menu[:start] + number(len(body)) + body + menu[end:]
    for before, after, count in (
        (b'scene-video-playback', b'scene-code-iteration', 3),
        (field(b'Text', b'Video Playback'), field(b'Text', b'Code Iteration'), 6),
    ):
        if result.count(before) != count or len(before) != len(after):
            raise ValueError('unexpected menu labels')
        result = result.replace(before, after)
    return result


def copy_tree(src, dst):
    # Same input scope and link checks as rerun/sources.py. Never copy caches.
    if sources._directory(src):
        dst.mkdir()
        for child in src.iterdir():
            copy_tree(child, dst / child.name)
    else:
        with src.open('rb') as before, dst.open('xb') as after:
            shutil.copyfileobj(before, after)


def prepare():
    base = Path(os.environ['HELWORKS_SWEET_TEMP'])
    if (base.parent != Path('C:/sweet-temp') or base.resolve(strict=True) != base
            or not sources._directory(base) or not sources._directory(PROJECT)):
        raise ValueError('expected a private Sweet Storage lease and a real Demo Disc directory')
    root = base / ('menu-' + uuid.uuid4().hex[:12])
    root.mkdir()
    a, b = (root / variant / 'game' for variant in 'AB')
    a.mkdir(parents=True)
    for key in sorted(sources.DIRECTORIES | {sources.PROJECT}):
        copy_tree(PROJECT / key, a / key)
    if digest((a / RUNTIME).read_bytes()) != RUNTIME_PIN:
        raise ValueError('unreviewed menu runtime')
    menu = route((a / MENU).read_bytes())
    (a / MENU).write_bytes(menu)
    b.parent.mkdir()
    copy_tree(a, b)
    script = b / sources.CHANGED
    script.write_bytes(script.read_bytes().replace(b'CodeGain = 3u;', b'CodeGain = 5u;', 1))
    pair = sources.verify_sources(a, b)
    result = dict(qualification=False, built=False, emulatorRun=False,
                  scenes=SCENES, originalMenu=MENU_PIN, menu=digest(menu),
                  runtime=RUNTIME_PIN, pair=pair)
    with (root / 'prepared.json').open('x', encoding='utf8') as f:
        json.dump(result, f, sort_keys=True, indent=2)
    return root


if __name__ == '__main__':
    print(prepare())
