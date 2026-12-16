"""Verify independent HVID benchmark outputs against the exact input assets and write a CSV summary."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
import struct


def marker(log, name):
    """Require exactly one complete measurement and parse its numeric fields."""
    hits = re.findall(r"HVID_" + name + r" ([^\r\n\x1b]*)", log)
    if len(hits) != 1:
        raise ValueError(f"Missing or repeated HVID_{name}")
    return {k: int(v, 0) for k, v in re.findall(r"(\w+)=(0x[0-9a-fA-F]+|-?\d+)", hits[0])}


def measure(folder, assets, name, ram, instrumented=False):
    """Match the original HVID by SHA-256. Count only the first uninterrupted playthrough."""
    key = ("alloc-" if instrumented else "") + f"hvid-{name}-{ram}"
    receipt = json.loads((folder / (key + ".json")).read_text(encoding="utf-8-sig"))
    log = (folder / (key + ".log")).read_text(errors="replace")
    path = assets / (name + ".hvid")
    if hashlib.sha256(path.read_bytes()).hexdigest() != receipt["videoSha256"]:
        raise ValueError(f"Different source asset for {key}")
    with path.open("rb") as source:
        h = source.read(96)
    width, height = struct.unpack_from("<HH", h, 12)
    n, d = struct.unpack_from("<II", h, 24)
    frames, duration = struct.unpack_from("<II", h, 48)
    if "HVID_ERROR" in log or "HVID_PLAY " not in log or "HVID_SEEK " not in log:
        raise ValueError(f"Incomplete test sequence for {key}")
    loop, stop, done = (marker(log, m) for m in ("LOOP", "STOP", "DONE"))
    if done["sample"] != duration or stop["heap"] != done["heap"]:
        raise ValueError(f"Duration or heap high-water mismatch for {key}")
    if loop["displayed"] + loop["dropped"] != frames:
        raise ValueError(f"Unaccounted frames for {key}")
    if instrumented or "HVID_ALLOC " in log:
        alloc = marker(log, "ALLOC")
        release = marker(log, "RELEASE")
        if alloc["duringPlayback"] or release["live"] != release["baseline"] or alloc["baseline"] != release["baseline"]:
            raise ValueError(f"Allocation accounting failed for {key}")
    return dict(profile=name, ramMiB=ram, cpuPercent=400 if ram == 8 else 100, width=width, height=height,
                targetFps=n / d, seconds=round(duration / 22050, 4), fileBytes=path.stat().st_size,
                payloadKiBps=round(path.stat().st_size * 22050 / duration / 1024, 2), frames=frames,
                presented=loop["displayed"], dropped=loop["dropped"], underruns=loop["underruns"],
                displayedFps=round(loop["displayed"] * 22050 / duration, 2),
                vlcUs=loop["avgDecodeUs"], mdecAndDmaUs=loop["avgDmaUs"], maxAbsDriftMs=loop["maxDriftMs"],
                stopHeap=hex(stop["heap"]), finishHeap=hex(done["heap"]), sha256=receipt["videoSha256"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("assets", type=Path)
    parser.add_argument("--allocations", action="store_true", help="Also require both allocation probe runs")
    args = parser.parse_args()
    if args.allocations:
        for profile, memory in (("TEST", 2), ("V320A", 8)):
            measure(args.results, args.assets, profile, memory, instrumented=True)
        print("Verified allocation counters and release for both memory profiles")
    results = [measure(args.results, args.assets, name, ram)
               for ram in (8, 2) for name in ("TEST", "V320A", "V320B", "V320C", "WIDE")]
    with (args.results / "hvid-benchmarks.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=results[0].keys())
        writer.writeheader()
        writer.writerows(results)
    print(f"Verified {len(results)} runs, {sum(r['frames'] for r in results)} source frames")
