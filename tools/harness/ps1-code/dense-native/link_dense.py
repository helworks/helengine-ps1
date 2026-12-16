"""Relink an isolated dense emucap.o using the matching warmcd Linux build log."""
from hashlib import sha256
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

from apply_dense import BASE


def link(core, log, work, warm):
    binary = work / 'mednafen'
    sidecar = work / 'mednafen.emucap-build.json'
    if binary.exists() or sidecar.exists():
        raise FileExistsError(binary)
    meta = json.loads(warm.read_bytes())
    source = core / 'src'
    if meta['patchset_sha256'] != BASE or meta['binary_sha256'] != sha256((source/'mednafen').read_bytes()).hexdigest():
        raise ValueError('wrong warmcd binary or metadata')
    pin, = re.findall(r'^#define EMUCAP_MEDNAFEN_PATCHSET_SHA256 "([0-9a-f]{64})"$',
                      (work/'emucap_build.h').read_text(), re.M)
    lines = log.read_text().splitlines()
    command, = [shlex.split(line) for line in lines if line.startswith('g++ ') and ' -o mednafen ' in line]
    args = command[command.index('-o') + 2:]
    if any(not re.fullmatch(r'[\w./+-]+\.(?:a|o)|-lSDL2|-lz', a) or '..' in a or a.startswith('/') for a in args):
        raise ValueError('unexpected link input')
    archive = work / 'libmdfnsdl.a'
    shutil.copyfile(source/'drivers/libmdfnsdl.a', archive)
    subprocess.run(['ar', 'rcs', archive, work/'emucap.o'], check=True)
    args[args.index('drivers/libmdfnsdl.a')] = str(archive)
    root = core.parent
    lib = root/'libs/usr/lib/x86_64-linux-gnu'
    deps = root/'deps/usr/lib/x86_64-linux-gnu'
    subprocess.run(['g++', '-no-pie', '-o', binary, '-L'+str(lib), '-L'+str(deps),
                    '-Wl,-rpath-link,'+str(lib), '-Wl,-rpath-link,'+str(deps), '-Wl,-rpath-link,'+str(lib/'pulseaudio'), *args], cwd=source, check=True)
    data = binary.read_bytes()
    if pin.encode() not in data or BASE.encode() in data or b'psx_dense' not in data:
        raise ValueError('unexpected linked driver')
    meta.update(binary_sha256=sha256(data).hexdigest(), patchset_sha256=pin)
    sidecar.write_text(json.dumps(meta, indent=2) + '\n')
    print(sidecar.read_text())


if __name__ == '__main__':
    link(*(Path(a).resolve(strict=True) for a in sys.argv[1:]))
