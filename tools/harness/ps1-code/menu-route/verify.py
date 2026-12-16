"""Verify a freshly built menu pair and retain its artifacts. Offline only."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare
import disc
from session import media_digest
from sources import symbols, verify_sources

OUTPUT = prepare.HERE.parents[4] / 'builds/helengine-ps1/menu-route-20261216'


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def digest(file):
    return sha256(file.read_bytes()).hexdigest()


def cooked_route(blob):
    """Check the actual positional MenuItemComponent payloads in the PS1 image."""
    marker = prepare.string(b'DemoDisc.menu.MenuItemComponent, DemoDisc') + bytes(4)
    cursor = 0
    first = {}
    while (at := blob.find(marker, cursor)) != -1:
        start = at + len(marker)
        size, = struct.unpack_from('<I', blob, start)
        cursor = start + 4 + size
        body = blob[start + 4:cursor]
        require(len(body) == size and body[:8] == b'\x02\x01  \x08\0\0\0', 'runtime item header')
        kind, = struct.unpack_from('<I', body, 8)
        pos = 20  # Header, action and two RGBA colors.
        fields = []
        for gap in (0, 0, 8):
            pos += gap
            length, = struct.unpack_from('<I', body, pos)
            fields.append(body[pos+4:pos+4+length].decode('utf8'))
            pos += 4 + length
        require(pos == size, 'runtime item length')
        item, panel, target = fields
        first.setdefault(panel, [item, kind, target])
    require(first.get('main') == ['main-scenes', 1, 'scene-select'], 'Rendering route')
    require(first.get('scene-select') == ['scene-code-iteration', 2, 'harness-code'], 'Code route')
    require(prepare.string(b'Code Iteration') in blob, 'Code label')
    return [first['main'], first['scene-select']]


def inspect(root, version, attempt):
    work = root / version / attempt
    native, package = work / 'native', work / 'package'
    manifest = json.loads((native / 'manifest.json').read_text(encoding='utf-8-sig'))
    require(manifest['scene_module_validation']['passed'] is True, 'native validation')
    artifacts = {}
    for item in manifest['artifacts']:
        name = Path(item['path']).name
        expected = item['sha256'].lower()
        require(name not in artifacts, 'duplicate artifact')
        for folder in (native / 'scene-modules/build-out', native / 'out', package):
            require(digest(folder / name) == expected, 'package mismatch: ' + name)
        artifacts[name] = expected
    required = {'helengine_ps1.' + ext for ext in ('cue', 'bin', 'elf', 'map', 'json', 'ps-exe')}
    require(required | {'scene-modules-receipt.json'} <= artifacts.keys(), 'missing artifacts')
    data = symbols.inspect(native, root / version / 'game/assets', version)
    require(data['generated']['scenes'] == prepare.SCENES.split(';'), 'menu and Code expected')
    boot = (native / 'generated-core/ps1_runtime_scene_catalog.cpp').read_text(encoding='utf-8-sig')
    require('const char kStartupSceneId[] = "DemoDiscMainMenu";' in boot, 'wrong PS1 boot scene')
    require(data['fields']['complete'], 'missing Harness layout')
    data['startup'] = 'DemoDiscMainMenu'
    data['route'] = cooked_route((package / disc.BIN).read_bytes())
    data.update(artifacts=artifacts, engine=(work/'engine.txt').read_text(encoding='ascii').strip(),
                platform=(work/'platform.txt').read_text(encoding='ascii').strip(),
                dockerImage=manifest['docker_image'])
    return data


def verify_delta(left, right, targets):
    """Reconstruct B from A's two changed instructions and dependent hashes."""
    module = 'MOD00000.BIN'
    require(all(targets[v]['member'] == module for v in 'AB'), 'unexpected code module')
    before, after = [(folder / 'modules' / module).read_bytes() for folder in (left, right)]
    base, = struct.unpack_from('<I', before, 16)
    changed = bytearray(before)
    for delta, old, new in ((0x3c, 0x40, 0x80), (0xdc, 3, 5)):
        offset = 128 + targets['A']['entry'] + delta - base
        require(128 <= offset < len(changed) and changed[offset] == old, 'unexpected gain site')
        changed[offset] = new
    changed[92:124] = sha256(changed[128:]).digest()
    require(changed == after, 'unexpected module difference')
    exe_a, exe_b = [(folder / 'package/helengine_ps1.ps-exe').read_bytes() for folder in (left, right)]
    require(exe_a.count(sha256(before).digest()) == 1 and
            exe_a.replace(sha256(before).digest(), sha256(after).digest()) == exe_b, 'resident delta')
    a, b = [(folder / 'package' / disc.BIN).read_bytes() for folder in (left, right)]
    require(a.count(exe_a) == 1 and a.count(before) == 1 and
            a.replace(exe_a, exe_b).replace(before, after) == b, 'unexpected disc difference')


def retain(source, target):
    if source.is_symlink() or not source.is_file():
        raise ValueError('unexpected artifact')
    target.parent.mkdir(exist_ok=True, parents=True)
    with source.open('rb') as src, target.open('xb') as dest:
        shutil.copyfileobj(src, dest)
    require(digest(source) == digest(target), 'retained artifact mismatch')


def verify(root, attempt):
    require(root.parent == disc.sweet_root() and attempt.isalnum(), 'private prepared pair required')
    report = json.loads((root / 'prepared.json').read_bytes())
    # Cooking refreshes two imported textures in both worktrees. Compare both
    # complete post-build trees and reconstruct the original digests separately.
    after = verify_sources(*[root / v / 'game' for v in 'AB'])
    report['afterBuild'] = after
    report['refreshedTextures'] = {}
    for v in 'AB':
        tree, _, _ = prepare.sources._snapshot(root / v / 'game', v)
        for stem in ('main_menu_background', 'helengine-logo'):
            name = f'assets/textures/menu/{stem}.png.hasset'
            original = digest(prepare.PROJECT / name)
            if tree[name] != original:
                report['refreshedTextures'][name] = dict(before=original, after=tree[name])
                tree[name] = original
        require(prepare.sources._tree_hash(tree) == report['pair']['treeSha256'][v], 'changed tree')
    expected = prepare.route((prepare.PROJECT / prepare.MENU).read_bytes())
    require((root / 'A/game' / prepare.MENU).read_bytes() == expected, 'unexpected menu')
    results = {v: inspect(root, v, attempt) for v in 'AB'}
    report['targets'] = symbols.pair(results['A'], results['B'])
    for key in ('engine', 'platform', 'dockerImage'):
        require(results['A'][key] == results['B'][key], 'mismatched ' + key)
    for v in 'AB':
        work = root / v / attempt
        raw = work / 'disc'
        if not raw.exists():
            disc.prepare(work / 'package', raw)
        disc.verify(work / 'package', raw / disc.CUE)
        results[v]['cueGraph'] = media_digest('ps1', raw / disc.CUE)
        results[v]['track2352'] = digest(raw / disc.BIN)
    require(results['A']['cueGraph'] != results['B']['cueGraph'], 'same graph')
    OUTPUT.mkdir()
    for v in 'AB':
        work = root / v / attempt
        out = OUTPUT / v
        for name in results[v]['artifacts']:
            retain(work / 'package' / name, out / 'package' / name)
        for name in (disc.CUE, disc.BIN):
            retain(work / 'disc' / name, out / 'disc' / name)
        require(media_digest('ps1', out / 'disc' / disc.CUE) == results[v]['cueGraph'], 'cue graph')
        for file in (work / 'native/scene-modules/modules').glob('*'):
            if file.is_file() and file.suffix.lower() in ('.bin', '.elf', '.map', '.json'):
                retain(file, out / 'modules' / file.name)
        for file in ('manifest.json', 'generated-core/ps1_runtime_scene_catalog.cpp',
                     'generated-core/runtime/runtime_scene_catalog_manifest.cpp',
                     'generated-core/runtime/runtime_code_module_manifest.cpp',
                     'generated-core/HarnessSceneComponent.cpp', 'generated-core/HarnessSceneComponent.hpp'):
            retain(work / 'native' / file, out / file)
        for name in (prepare.MENU, prepare.sources.CHANGED):
            retain(root / v / 'game' / name, out / name)
    verify_delta(OUTPUT / 'A', OUTPUT / 'B', report['targets'])
    report.update(built=True, variants=results)
    with (OUTPUT / 'pair.json').open('x', encoding='utf-8') as f:
        json.dump(report, f, indent=2)
    print(OUTPUT)


if __name__ == '__main__':
    verify(Path(sys.argv[1]).resolve(strict=True), sys.argv[2])
