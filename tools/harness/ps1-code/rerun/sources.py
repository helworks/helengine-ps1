"""Read-only comparison of frozen Demo Disc project copies for PS1 Harness Code."""
from hashlib import sha256
import json
from pathlib import Path
import stat
import sys

_previous_path = sys.path.copy()
try:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'symbols'))
    import ps1_symbols as symbols
finally:
    sys.path[:] = _previous_path

DIRECTORIES = {'assets', 'settings', 'platforms', 'helenui', 'tools'}
PROJECT = 'project.heproj'
CHANGED = 'assets/' + symbols.COMPONENT
PINNED = {'assets/' + p: p for p in (symbols.COMPONENT, symbols.STATE, symbols.SCENE)}


def _directory(path):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or
            getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f'linked input {path}')
    if stat.S_ISDIR(info.st_mode):
        return True
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f'invalid input {path}')
    return False


def _snapshot(root, version):
    root = Path(root).absolute()
    if not _directory(root) or root.resolve(strict=True) != root:
        raise ValueError(f'invalid project root {root}')
    # Only the top-level runtime cache is outside the source contract.
    entries = {p.name: p for p in root.iterdir()}
    cache = entries.pop('cache', None)
    if cache is not None and not _directory(cache):
        raise ValueError('cache must be a directory')
    if entries.keys() != DIRECTORIES | {PROJECT}:
        raise ValueError(f'unexpected project layout {root}')

    manifest, pinned, seen = {}, {}, set()

    def visit(path):
        name = path.relative_to(root).as_posix()
        if name.casefold() in seen:
            raise ValueError(f'ambiguous input {name}')
        seen.add(name.casefold())
        directory = _directory(path)
        if path.parent == root and directory != (name in DIRECTORIES):
            raise ValueError(f'invalid project entry {name}')
        if directory:
            manifest[name] = None
            for child in path.iterdir():
                visit(child)
        elif name in PINNED:
            data = path.read_bytes()
            pinned[PINNED[name]] = data
            manifest[name] = sha256(data).hexdigest()
        else:
            digest = sha256()
            with path.open('rb') as stream:
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
            manifest[name] = digest.hexdigest()

    for path in entries.values():
        visit(path)
    if not PINNED.keys() <= manifest.keys() or len(pinned) != len(PINNED):
        raise ValueError(f'missing Harness input in {version}')
    return manifest, symbols.source_bytes(pinned, version), pinned[symbols.COMPONENT]


def _tree_hash(manifest):
    return sha256(json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def verify_sources(project_a, project_b):
    """Prove the pairwise delta, pinning the component, state and scenario to PS1 symbols."""
    try:
        a, source_a, before = _snapshot(project_a, 'A')
        b, source_b, after = _snapshot(project_b, 'B')
    except OSError as exc:
        raise ValueError(f'cannot read Demo Disc input {exc}') from exc
    changed = a.keys() ^ b.keys()
    changed.update(name for name in a.keys() & b.keys() if a[name] != b[name])
    if changed != {CHANGED}:
        raise ValueError(f'unexpected source changes {sorted(changed - {CHANGED})[:5]}')
    offset = source_a['byteOffset']
    if (source_b['byteOffset'] != offset or before[offset:offset+1] != b'3'
            or after != before[:offset] + b'5' + before[offset+1:]):
        raise ValueError('expected only CodeGain 3 -> 5')
    return dict(sources=dict(A=source_a, B=source_b), changedPath=CHANGED, byteOffset=offset,
                fileCount=sum(value is not None for value in a.values()),
                treeSha256=dict(A=_tree_hash(a), B=_tree_hash(b)), generatedMetadata=[])
