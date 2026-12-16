"""Create an independent PSX dense driver from the configured warmcd sources."""
from hashlib import sha256
from pathlib import Path
import argparse

HERE = Path(__file__).resolve().parent
BASE = '61eb6b4aba1531e2563a76aedaeaccf1de68267866c075874d17ec98a4018405'
SOURCE = '7f6bc15e617084871c45946d381e76258dde797e34b9460013715bcc46ad0b3e'

def patched(source):
    """Apply the exact reviewed driver hunks in memory. No offsets or fuzz."""
    import re
    lines = source.splitlines(True)
    patch = (HERE/'driver.patch').read_text(encoding='utf-8')
    chunks = re.split(r'^@@ -([0-9]+),([0-9]+) [+]([0-9]+),([0-9]+) @@\n', patch, flags=re.M)
    if len(chunks) < 6:
        raise ValueError('no patch hunks')
    for i in reversed(range(1, len(chunks), 5)):
        start, count, _, new_count = map(int, chunks[i:i+4])
        body = [' \n' if line == '\n' else line for line in chunks[i+4].splitlines(True)]
        old = [line[1:] for line in body if line.startswith((' ', '-'))]
        new = [line[1:] for line in body if line.startswith((' ', '+'))]
        if len(old) != count or len(new) != new_count or lines[start-1:start-1+count] != old:
            raise ValueError(f'unexpected driver hunk at {start}')
        lines[start-1:start-1+count] = new
    return ''.join(lines)


def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('wrong warmcd source: ' + old)
    return text.replace(old, new)


def prepare(core, output):
    driver = core / 'src/drivers'
    source = (driver / 'emucap.cpp').read_bytes()
    if sha256(source).hexdigest() != SOURCE:
        raise ValueError('unexpected warmcd emucap.cpp')
    text = patched(source.decode())
    header = (HERE / 'dense.hpp').read_text(encoding='utf-8').encode()
    pin = sha256(b'psx_dense-v1\0' + bytes.fromhex(BASE) + sha256(text.encode()).digest()
                 + sha256(header).digest()).hexdigest()
    build = once((driver / 'emucap_build.h').read_text(), BASE, pin)
    output.mkdir(exist_ok=False)
    (output / 'dense.hpp').write_bytes(header)
    (output / 'emucap.cpp').write_bytes(text.encode())
    (output / 'emucap_build.h').write_bytes(build.encode())
    return pin


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('core', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print(prepare(args.core.resolve(strict=True), args.output.resolve()))
