"""Package a PSYQo HVID playback test with the platform's existing Mode 2 data-disc writer."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import subprocess

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("output", type=Path, help="PS1 build directory containing hvid.ps-exe and TEST.HVD")
args = parser.parse_args()
root = args.output.resolve()
image = root / "hvid.bin"
cue = image.with_suffix(".cue")
archive = root / "hvid-empty.bin"
archive.write_bytes(bytes(2048))
pack = runpy.run_path(str(Path(__file__).with_name("pack-scene-module-disc.py")))["package"]
receipt = pack(root / "hvid.ps-exe", archive, [root / "TEST.HVD"], image)
engine = Path(__file__).resolve().parents[2] / "helengine"
manifest = {
    "artifactKind": "ps1-cd", "entryPoint": cue.name, "discImagePath": image.name,
    "artifactSha256": hashlib.sha256(cue.read_bytes()).hexdigest(),
    "discImageSha256": receipt["discSha256"],
    "engineRevision": subprocess.check_output(["git", "-C", str(engine), "rev-parse", "HEAD"], text=True).strip(),
    "ps1Revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
    "videoSha256": hashlib.sha256((root / "TEST.HVD").read_bytes()).hexdigest(),
}
(root / "launch-artifact.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
print(json.dumps(manifest))
