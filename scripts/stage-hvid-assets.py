"""Validate external HVID videos and stage deterministic ISO 8.3 disc files."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys

RESERVED = {"BOOT.EXE", "ASSETS.BIN", "SYSTEM.CNF"}


def disc_name(source_name):
    """Map NAME.hvid to NAME.HVD and NAME.variant.hvid to NAME.VAR."""
    match = re.fullmatch(r"([A-Za-z0-9_]{1,8})(?:\.([A-Za-z0-9_]{1,3}))?\.hvid", source_name, re.IGNORECASE | re.ASCII)
    if not match:
        raise ValueError("HVID name requires an ISO 8.3 base and optional 1..3 character variant: " + source_name)
    return match[1].upper() + "." + (match[2] or "HVD").upper()


def reject_links(path):
    """Reject symbolic links and Windows reparse points in existing path ancestors."""
    for part in (Path(path).absolute(), *Path(path).absolute().parents):
        if part.is_symlink() or (part.exists() and getattr(part.stat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("HVID paths must not traverse links: " + str(part))


def plan_assets(input_root, reserved=()):
    """Reject linked inputs, invalid names and case-insensitive disc collisions before writing."""
    input_root = Path(input_root)
    reject_links(input_root)
    if not input_root.is_dir() or input_root.is_symlink():
        raise ValueError("HVID input must be an existing ordinary directory: " + str(input_root))
    occupied = RESERVED | {str(name).upper() for name in reserved}
    planned = []
    for source in sorted(input_root.iterdir(), key=lambda item: item.name):
        if source.suffix.lower() != ".hvid":
            continue
        if not source.is_file() or source.is_symlink():
            raise ValueError("HVID input must be an ordinary file: " + str(source))
        name = disc_name(source.name)
        if name in occupied:
            raise ValueError("HVID disc name collision: " + source.name + " -> " + name)
        occupied.add(name)
        planned.append((source, name))
    return planned


def stage_assets(input_root, output_root, validator, reserved=()):
    """Verify every original container before copying any video into the disc-only staging tree."""
    planned = plan_assets(input_root, reserved)
    reject_links(output_root)
    output_root = Path(output_root).resolve()
    input_root = Path(input_root).resolve()
    if output_root == input_root or output_root.is_relative_to(input_root) or input_root.is_relative_to(output_root):
        raise ValueError("HVID output and input directories must not overlap")
    validator = Path(validator)
    if not validator.is_file():
        raise ValueError("HVID verifier is missing: " + str(validator))
    records = []
    for source, name in planned:
        reject_links(source)
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        result = subprocess.run([sys.executable, "-B", str(validator), "verify", str(source)],
                                capture_output=True, text=True)
        if result.returncode:
            raise ValueError("Invalid HVID input " + str(source) + ": " + (result.stderr or result.stdout)[-6000:])
        if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
            raise ValueError("HVID source changed while verifying: " + str(source))
        records.append({"sourceName": source.name, "discName": name, "byteLength": source.stat().st_size,
                        "sha256": digest})
    output_root.mkdir(parents=True, exist_ok=True)
    if output_root.is_symlink():
        raise ValueError("HVID output must not be a directory link")
    for (source, name), record in zip(planned, records):
        destination = output_root / name
        reject_links(destination)
        shutil.copyfile(source, destination)
        if hashlib.sha256(destination.read_bytes()).hexdigest() != record["sha256"]:
            raise ValueError("HVID source changed while staging: " + str(source))
    receipt = {"schemaVersion": 1, "files": records}
    reject_links(output_root / "manifest.json")
    (output_root / "manifest.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def main():
    """Expose staging to the native CD builder without adding videos to authored declarations."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-root", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--validator", required=True, type=Path)
    parser.add_argument("--reserved-name", action="append", default=[])
    args = parser.parse_args()
    print(json.dumps(stage_assets(args.input_root, args.output_root, args.validator, args.reserved_name)))


if __name__ == "__main__":
    main()
