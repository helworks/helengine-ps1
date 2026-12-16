"""Verify a packaged scene-module HVID disc against the selected RAM map and original movies."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy


def digest(stream, count):
    """Bound memory usage even when the clip spans most of a CD."""
    result = hashlib.sha256()
    while count:
        data = stream.read(min(count, 65536))
        if not data:
            raise ValueError("Unexpected end of HVID data")
        result.update(data)
        count -= len(data)
    return result.hexdigest()


def verify(root, assets, ram):
    """Cross-check the linker, boot header, ISO extents, source hashes and packaging receipts."""
    checker = runpy.run_path(str(Path(__file__).parents[2] / "scripts" / "check-retail-memory.py"))
    memory = checker["validate_files"](root / "helengine_ps1.elf", root / "helengine_ps1.ps-exe", dev_8mb=ram == 8)
    package = json.loads((root / "scene-modules-receipt.json").read_text(encoding="utf-8-sig"))
    disc = json.loads((root / "helengine_ps1.json").read_text(encoding="utf-8-sig"))
    image = root / "helengine_ps1.bin"
    if package["ramMiB"] != ram or not package["passed"] or package["heapCeiling"] != memory["stack_start"]:
        raise ValueError("Scene-module memory profile mismatch")
    if disc["sectorBytes"] != 2048 or disc["sectorMode"] != "MODE2/2048":
        raise ValueError("Unexpected CD layout")
    files = {entry["name"]: entry for entry in disc["files"]}
    videos = package["externalHvid"]["files"]
    originals = {file.name: file for file in assets.iterdir() if file.suffix.lower() == ".hvid"}
    if not videos or set(originals) != {item["sourceName"] for item in videos}:
        raise ValueError("Source and disc video sets differ")
    with image.open("rb") as stream:
        if digest(stream, image.stat().st_size) != disc["discSha256"]:
            raise ValueError("Disc hash mismatch")
        config = files["SYSTEM.CNF"]
        stream.seek(config["firstSector"] * 2048)
        if f"STACK = {memory['stack_pointer']:08X}".encode() not in stream.read(config["byteLength"]):
            raise ValueError("SYSTEM.CNF stack mismatch")
        for item in videos:
            source = originals[item["sourceName"]]
            entry = files[item["discName"]]
            size = source.stat().st_size
            stream.seek(entry["firstSector"] * 2048)
            with source.open("rb") as original:
                if not (size == entry["byteLength"] == item["byteLength"] and
                        digest(original, size) == entry["sha256"] == item["sha256"] == digest(stream, size)):
                    raise ValueError(f"Source and disc disagree for {source}")
    print(f"Verified {len(videos)} HVID extents, {ram} MiB map and stack, SHA256 {disc['discSha256']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("assets", type=Path)
    parser.add_argument("--ram-mb", type=int, choices=(2, 8), default=2)
    args = parser.parse_args()
    verify(args.root, args.assets, args.ram_mb)
