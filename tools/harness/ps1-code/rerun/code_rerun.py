"""Prepare the reviewed Windows PS1 Code pair. Only --run starts emulators."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import artifact_pair
import disc
import replay
import sources
from game import require
from session import media_digest

DEFAULT = HERE.parents[4] / 'builds/helengine-ps1'
TREES = {
    'A': 'e4387d4a0a6eee423d3b6560c411a48a3330cbe487e3c43815c97b23624311a4',
    'B': 'e721e943aa6fb99284ee0f2e82e5b5b15663cb4605db06286c9f10c6ebd57120',
}
GRAPHS = {
    'A': '13bf797470b58b41be42485a9a90aaf34507771f6d96586c9310769838ec22e8',
    'B': '3fed4ca36d10e3d259039d6f76d3cfed4629c127de17f8147e095728b371304c',
}


def prepare(root, folder):
    """Bind both project trees, symbols, disc user bytes and converted CUE identities."""
    inputs = sources.verify_sources(root/'code-iteration/game', root/'code-loop/game')
    require(inputs['treeSha256'] == TREES, 'unreviewed project trees')
    evidence = root/'code-loop/evidence'
    builds = artifact_pair.verify_pair(evidence/'A', evidence/'B')
    require(builds['compatible'] is True, builds['reason'])
    cues, graphs = {}, {}
    for v in 'AB':
        require(inputs['sources'][v] == builds[v]['source'], 'source and artifact disagree')
        cues[v] = disc.prepare(evidence/v, folder/('disc-'+v))
        graphs[v] = media_digest('ps1', cues[v])
        require(graphs[v] == GRAPHS[v], 'unexpected converted media')
    return inputs, builds, cues, graphs


def save(path, value):
    data = json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    with path.open('xb') as output:
        output.write(data)
    return sha256(data).hexdigest()


def execute(root, binary=None, movie=None):
    require((binary is None) == (movie is None), 'live mode needs a binary and input movie')
    if binary is not None:
        require(binary.is_absolute() and binary.is_file(), 'absolute MCP binary required')
        require(type(movie) is list and movie and all(type(row) is list
                and all(type(b) is str and b for b in row) and len(set(row)) == len(row)
                for row in movie), 'expected one list of unique buttons per frame')
    folder = Path(tempfile.mkdtemp(prefix='ps1-code-', dir=disc.sweet_root()))
    inputs, builds, cues, graphs = prepare(root.resolve(strict=True), folder)
    static = save(folder/'preflight.json', dict(inputs=inputs, builds=builds, cueGraphs=graphs))
    report = dict(preflightSha256=static, directory=str(folder), qualification=False,
                  fileCount=inputs['fileCount'], changedPath=inputs['changedPath'],
                  byteOffset=inputs['byteOffset'], changes=builds['changes'],
                  cueGraphs=graphs, emulatorRun=False)
    if binary is not None:
        report['movieSha256'] = save(folder/'movie.json', movie)
        report['replay'] = replay.run(binary, folder, movie, builds, cues, graphs)
        report['emulatorRun'] = True
    save(folder/'result.json', report)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--builds', type=Path, default=DEFAULT)
    parser.add_argument('--run', type=Path, metavar='EMUCAP_MCP',
                        help='run four cold launches and capture emulator frames')
    parser.add_argument('--movie', type=Path, help='JSON array of button lists from F1 through X')
    args = parser.parse_args()
    if bool(args.run) != bool(args.movie):
        parser.error('--run and --movie must be supplied together')
    try:
        movie = None
        if args.movie:
            movie = json.loads(args.movie.read_bytes())
            require(type(movie) is list, 'expected JSON movie array')
        print(json.dumps(execute(args.builds, args.run, movie), indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
