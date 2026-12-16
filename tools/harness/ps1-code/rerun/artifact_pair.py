"""Read-only identity check for the Windows Demo Disc Harness Code A/B rerun.

The receipt concerns static media only. Ranges use KSEG0 addresses with exclusive
ends. A passing comparison does not approve state transfer or prove execution.
"""
import argparse
import json
from pathlib import Path
import re
import struct
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "symbols"))
try:
    from artifacts import Elf, check, digest, iso
    from mips import witnesses
finally:
    sys.path.pop(0)

REFERENCE = HERE.parent / "iteration" / "measurements.json"
REFERENCE_SHA256 = "db6c5824bb38a84a06d19f042c77a424747b48346aeeaa4b8ed3cc262b93e742"
PRESENT = "_ZN21HarnessSceneComponent11PresentCodeEv"
RANGE_INIT = "_ZN5eastl12basic_stringIcNS_9allocatorEE15RangeInitializeEPKc"
STEM = "helengine_ps1."
DISC = STEM + "bin"
EXE = STEM + "ps-exe"
ELF = STEM + "elf"
MAP = STEM + "map"
RECEIPT = "scene-modules-receipt.json"


def _folder(path):
    """Accept an exact artifact, a build directory, a native root or one run directory."""
    path = Path(path)
    if path.is_file():
        check(path.name in (EXE, DISC, ELF), "unexpected input filename")
        return path.parent
    candidates = [path, path / "scene-modules/build-out", path / "native/scene-modules/build-out"]
    found = [root for root in candidates if (root / DISC).is_file()]
    check(len(found) == 1, "expected one Demo Disc build directory")
    return found[0]


def _read(path, pins, hashes):
    """Hash the same byte snapshots used for structural checks, including failed comparisons."""
    root = _folder(path)
    raw = {}
    for name in pins:
        file = root / name
        check(file.is_file(), "missing " + name)
        check(file.stat().st_size <= 32 * 1024**2, "oversized " + name)
        raw[name] = file.read_bytes()
        hashes[name] = digest(raw[name])
    return raw


def _unique(mapping, key):
    """Refuse duplicate or absent ELF and linker symbols."""
    rows = mapping.get(key, [])
    check(len(rows) == 1, "missing or ambiguous symbol " + key)
    return rows[0]


def _memory_map(text, elf, blob, base, end, stack, receipt):
    """Bind the linker's file-backed, zero-filled, heap and stack intervals to ELF and EXE."""
    assignments = {}
    for value, name in re.findall(r"(?m)^ +0x([0-9a-f]+) +([A-Za-z_]+) +=", text):
        assignments.setdefault(name, []).append(int(value, 16))
    # The linker emits both the initial and final stack assignment.
    check(assignments.get("__stack_start") == [0x801f0000, 0x801f0000], "conflicting stack map")
    assignments["__stack_start"] = [0x801f0000]
    required = ["RAM_SIZE", "TLOAD_ADDR", "__ram_top", "__sp", "__stack_start",
                "__bss_start", "__bss_end", "__heap_base", "__heap_start"]
    values = {name: _unique(assignments, name) for name in required}
    heap = values["__heap_start"]
    ceiling = values["__stack_start"]
    check(values["RAM_SIZE"] == 2**21 and values["__ram_top"] == 0x80200000
          and base == values["TLOAD_ADDR"] == 0x80010000, "unexpected 2 MiB memory map")
    check(end == values["__bss_start"] and heap == values["__heap_base"] == values["__bss_end"]
          and heap == receipt["heapStart"] and ceiling == receipt["heapCeiling"]
          and stack == values["__sp"] and base < end < heap < ceiling <= stack < 0x80200000,
          "invalid load/BSS/heap/stack intervals")
    check(0 < receipt["runtimeHeapReserveBytes"] <= ceiling - heap, "heap reservation")
    sections = {}
    pattern = r"(?m)^(\.[A-Za-z0-9_]+)\s+0x([0-9a-f]+) +0x([0-9a-f]+)"
    for name, address, length in re.findall(pattern, text):
        sections.setdefault(name, []).append([int(address, 16), int(length, 16)])
    check(_unique(sections, ".sbss") == [end, heap-end], "linker BSS interval")
    table = struct.unpack_from("<I", blob, 32)[0]
    width, count = struct.unpack_from("<HH", blob, 46)
    nobits = []
    for index in range(count):
        _, kind, flags, addr, _, size = struct.unpack_from("<6I", blob, table + index * width)
        if flags & 2 and size:
            check(kind in (1, 8), "unsupported allocated section")
            if kind == 8:
                nobits.append([addr, size])
    check(nobits == [[end, heap-end]], "ELF BSS interval")
    cursor = base - 2048
    for name, address, raw, _ in sorted(elf.loaded.values(), key=lambda row: row[1]):
        check(_unique(sections, name) == [address, len(raw)], "map/ELF mismatch " + name)
        check(cursor <= address < address + len(raw) <= end, "overlapping section " + name)
        cursor = address + len(raw)
    check(cursor == end, "last loaded section does not meet BSS")
    return {"load": [base, end], "bss": [end, heap], "heap": [heap, ceiling],
            "stack": [ceiling, 0x80200000], "initialSp": stack}


def _objects(elf):
    """Extract object identities from this ELF for the existing frozen-RAM decoder."""
    result = []
    for name in ["_ZTV21HarnessSceneComponent", "_ZTV12HarnessState", "helengine_ps1_frame_diagnostics"]:
        symbol = _unique(elf.objects, name)
        data = elf.read(symbol)
        item = dict(name=name, address=symbol[0], bytes=len(data), sha256=digest(data))
        if name.startswith("_ZTV"):
            check(len(data) >= 12 and data[:4] == bytes(4), "unexpected vtable")
            item["vptr"] = symbol[0] + 8
        else:
            check(data == struct.pack("<8I", 0x48454650, 0, 1, 0, 0, 0, 0, 0), "diagnostics ABI")
            item.update(completedFrames=symbol[0]+12, vblank=symbol[0]+16)
        result.append(item)
    return result


def _inspect(raw, build, pins):
    """Prove ownership of the gain arithmetic and HUD constant by this PresentCode."""
    exe = raw[EXE]
    disc = raw[DISC]
    gain = 3 if build["version"] == "A" else 5
    check(iso(disc)["BOOT.EXE"] == exe and disc.count(exe) == 1, "BOOT.EXE placement")
    check(exe[:8] == b"PS-X EXE" and len(exe) >= 2048, "PS-X EXE signature")
    entry, _, base, size = struct.unpack_from("<4I", exe, 16)
    stack = struct.unpack_from("<I", exe, 48)[0]
    check(len(exe) == 2048 + size and size % 2048 == 0 and entry == base, "EXE extent or entry")
    check(struct.unpack_from("<I", raw[ELF], 24)[0] == entry, "ELF entry point")
    elf = Elf(raw[ELF])
    headers = [[addr, data] for name, addr, data, _ in elf.loaded.values() if name == ".PSX_EXE_Header"]
    check(headers == [[base-2048, exe[:2048]]], "ELF/EXE header mismatch")
    sections = elf.bind(base, exe[2048:])
    linked = raw[MAP].decode("utf-8")
    receipt = json.loads(raw[RECEIPT])
    check(receipt["passed"] is True and receipt["sceneCount"] == 1 and receipt["slots"] == []
          and receipt["entryPoint"] == STEM+"cue", "expected a single resident scene")
    layout = _memory_map(linked, elf, raw[ELF], base, base+size, stack, receipt)
    check(layout["heap"][0] == pins["heapStart"], "heap differs from reference")
    symbol = _unique(elf.functions, PRESENT)
    pc, length, index = symbol
    check(elf.loaded[index][0] == ".text" and (pc | length) % 4 == 0, "PresentCode extent")
    matches = re.findall(r"(?m)^ \.text\." + PRESENT +
                         r"\s+0x([0-9a-f]+) +0x([0-9a-f]+) [^\n]*/HarnessSceneComponent\.o\s+"
                         r"0x([0-9a-f]+) +HarnessSceneComponent::PresentCode\(\)$", linked)
    check(len(matches) == 1 and [int(x, 16) for x in matches[0]] == [pc, length, pc],
          "PresentCode linker extent or owner")
    code = elf.read(symbol)
    candidates = [dict(**w, member="BOOT.EXE", symbol=PRESENT, functionSha256=digest(code))
                  for w in witnesses(pc, code, gain)]
    check(len(candidates) == 1 and candidates[0]["mode"] == "jalr-delay", "gain arithmetic")
    witness = candidates[0]
    check(_unique(elf.functions, RANGE_INIT)[0] == witness["callTarget"], "unexpected call target")
    check(struct.unpack_from("<I", code, 0xdc)[0] == 0x24050000 + gain, "HUD gain immediate")
    check(candidates == pins["candidates"], "unreviewed PresentCode function")
    layout["presentCode"] = [pc, pc+length]
    image = dict(member="BOOT.EXE", base=base, payloadBytes=size, sections=sections,
                 objects=_objects(elf), symbols=[dict(name=PRESENT, address=pc, bytes=length,
                                                      sha256=digest(code))])
    build.update(memory=layout, images=[image], candidates=candidates,
                 discExeOffset=disc.index(exe), source=pins["source"],
                 fields=dict(layout=pins["fields"], complete=True, provenance="iteration/measurements.json"))


def _compare(raw, report, baseline):
    """Permit only the two byte changes established by the shift and display instructions."""
    a, b = raw["A"], raw["B"]
    check(a[MAP] == b[MAP], "linker maps differ")
    check(a[RECEIPT] == b[RECEIPT], "resident memory contracts differ")
    check(len(a[DISC]) == len(b[DISC]) == baseline["discBytes"], "disc size changed")
    deltas = report["changes"]
    count = 0
    for offset, (x, y) in enumerate(zip(a[DISC], b[DISC])):
        if x != y:
            count += 1
            if count <= 16:
                deltas.append(dict(offset=offset, A=x, B=y))
    report["changedByteCount"] = count
    check(count == 2 and deltas == baseline["changedBytes"],
          "disc delta exceeds or differs from the two CodeGain bytes")
    for version in "AB":
        _inspect(raw[version], report[version], baseline["variants"][version])
    left, right = report["A"], report["B"]
    layout = left["memory"]
    check(layout == right["memory"] and left["discExeOffset"] == right["discExeOffset"],
          "memory layout or BOOT.EXE position changed")
    pc, end = layout["presentCode"]
    for delta, addr in zip(deltas, [left["candidates"][0]["site"], pc+0xdc], strict=True):
        offset = 2048 + addr - layout["load"][0]
        check(pc <= addr <= end-4 and left["discExeOffset"] + offset == delta["offset"],
              "changed byte outside verified instruction")
        delta.update(pc=addr, exeOffset=offset)
    for version in "AB":
        for name, value in report[version]["media"].items():
            check(value == baseline["variants"][version]["media"][name],
                  f"{version} differs from reviewed artifact {name}")
    report["targets"] = {v: report[v]["candidates"][0] for v in "AB"}


def verify_pair(a: Path, b: Path) -> dict:
    """Return JSON-compatible identity evidence. Only compatible=True admits this static pair."""
    report = dict(compatible=False, reason=None, qualification=False, changes=[],
                  referenceSha256=REFERENCE_SHA256, scope="offline-demo-disc-code")
    for version in "AB":
        report[version] = dict(version=version, media={})
    try:
        data = REFERENCE.read_bytes().replace(b"\r\n", b"\n")
        check(digest(data) == REFERENCE_SHA256, "iteration reference changed")
        baseline = json.loads(data)
        raw = {}
        problems = []
        for version, path in {"A": a, "B": b}.items():
            try:
                raw[version] = _read(path, baseline["variants"][version]["media"],
                                     report[version]["media"])
            except (OSError, ValueError) as exc:
                problems.append(f"{version}: {exc}")
        check(not problems, "; ".join(problems))
        _compare(raw, report, baseline)
        report["compatible"] = True
    except (OSError, ValueError, TypeError, KeyError, IndexError, struct.error) as exc:
        report["reason"] = str(exc)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("A", type=Path)
    parser.add_argument("B", type=Path)
    args = parser.parse_args()
    receipt = verify_pair(args.A, args.B)
    print(json.dumps(receipt, indent=2))
    raise SystemExit(0 if receipt["compatible"] else 1)
