"""Check external HVID staging, ISO contents and resident exclusion using an existing video."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from types import SimpleNamespace
import unittest

HERE = Path(__file__).resolve().parent


def load_script(name):
    """Load the production Python entrypoints without emitting bytecode files."""
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), HERE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


stage = load_script("stage-hvid-assets")
embed = load_script("embed-authored-assets")
driver = load_script("build-scene-modules")


class HvidAssets(unittest.TestCase):
    """Use copies of an existing verified HVID; no encoder or emulator is invoked."""

    def setUp(self):
        self.root = OPTIONS.output_root.resolve() / "hvid-pipeline-tests"
        self.inputs = self.root / "inputs"
        self.output = self.root / "staged"
        for directory in (self.root, self.inputs, self.output):
            directory.mkdir(parents=True, exist_ok=True)
            for child in directory.iterdir():
                if child.is_file():
                    child.unlink()
        self.original_hash = hashlib.sha256(OPTIONS.fixture.read_bytes()).hexdigest()

    def copy_video(self, name):
        """Copy the existing fixture under a conventional source name."""
        target = self.inputs / name
        shutil.copyfile(OPTIONS.fixture, target)
        return target

    def run_stage(self):
        """Exercise the same verifier command used by the CD build."""
        return stage.stage_assets(self.inputs, self.output, OPTIONS.validator)

    def test_name_contract(self):
        for source, expected in (("TEST.hvid", "TEST.HVD"), ("TEST.low.hvid", "TEST.LOW"),
                                 ("intro.hvid", "INTRO.HVD"), ("intro.low.hvid", "INTRO.LOW")):
            self.assertEqual(stage.disc_name(source), expected)
        for invalid in ("longbasename.hvid", "a.long.hvid", "a.b.c.hvid", "a-b.hvid", "á.hvid"):
            with self.assertRaises(ValueError):
                stage.disc_name(invalid)

    def test_collisions_rejected_before_output(self):
        self.copy_video("TEST.hvid")
        self.copy_video("test.hvd.hvid")
        with self.assertRaisesRegex(ValueError, "collision"):
            self.run_stage()
        self.assertEqual(list(self.output.iterdir()), [])

    def test_reserved_collision_rejected(self):
        self.copy_video("assets.bin.hvid")
        with self.assertRaisesRegex(ValueError, "collision"):
            self.run_stage()
        self.copy_video("MOD00000.bin.hvid")
        with self.assertRaisesRegex(ValueError, "collision"):
            stage.plan_assets(self.inputs, ["MOD00000.BIN"])

    def test_invalid_video_cannot_publish_stage(self):
        video = self.copy_video("TEST.hvid")
        with video.open("r+b") as destination:
            destination.write(b"BAD!")
        with self.assertRaisesRegex(ValueError, "Invalid HVID"):
            self.run_stage()
        self.assertEqual(list(self.output.iterdir()), [])

    def test_iso_contains_identical_external_videos_and_archive_excludes_them(self):
        self.copy_video("TEST.hvid")
        self.copy_video("TEST.low.hvid")
        receipt = self.run_stage()
        self.assertEqual([item["discName"] for item in receipt["files"]], ["TEST.HVD", "TEST.LOW"])
        for item in receipt["files"]:
            self.assertEqual(item["sha256"], self.original_hash)
        exe = self.root / "resident.ps-exe"
        image = bytearray(4096)
        image[:8] = b"PS-X EXE"
        struct.pack_into("<II", image, 24, 0x80010000, 2048)
        exe.write_bytes(image)
        content = self.root / "scene.hasset"
        content.write_bytes(b"HELE-content-fixture")
        archive = self.root / "ASSETS.BIN"
        archive.write_bytes(embed.pack_archive([("scene.hasset", content)]))
        command = [sys.executable, "-B", str(HERE / "pack-scene-module-disc.py"),
                   "--executable", str(exe), "--archive", str(archive), "--output", str(self.root / "disc.bin")]
        for item in receipt["files"]:
            command += ["--module", str(self.output / item["discName"])]
        subprocess.run(command, check=True, capture_output=True, text=True)
        disc = (self.root / "disc.bin").read_bytes()
        packed = json.loads((self.root / "disc.json").read_text(encoding="utf-8"))
        self.assertEqual({record["name"] for record in packed["files"]},
                         {"BOOT.EXE", "ASSETS.BIN", "SYSTEM.CNF", "TEST.HVD", "TEST.LOW"})
        for record in packed["files"]:
            if record["name"] in ("TEST.HVD", "TEST.LOW"):
                start = record["firstSector"] * 2048
                self.assertEqual(disc[start:start + record["byteLength"]], OPTIONS.fixture.read_bytes())
        self.assertEqual([entry.relative_path for entry in embed.parse_archive(archive.read_bytes())], ["scene.hasset"])
        self.assertEqual(exe.read_bytes(), image)
        self.assertEqual(hashlib.sha256(OPTIONS.fixture.read_bytes()).hexdigest(), self.original_hash)

    def test_embedded_archive_refuses_video_by_extension_and_magic(self):
        source = self.copy_video("TEST.hvid")
        with self.assertRaisesRegex(embed.ArchiveError, "external disc"):
            embed.pack_archive([("video.hvid", source)])
        renamed = self.root / "disguised.bin"
        shutil.copyfile(source, renamed)
        with self.assertRaisesRegex(embed.ArchiveError, "external disc"):
            embed.pack_archive([("disguised.bin", renamed)])

    def test_resident_hvid_define_follows_external_inputs(self):
        args = SimpleNamespace(jobs=1, configuration="Release", cpu_profile=False, sdk_defines="", hvid_root=None)
        self.assertIn("HVID=0", driver.resident_command(args, set()))
        self.assertIn("DEV_8MB=0", driver.resident_command(args, set()))
        args.dev_8mb = True
        self.assertIn("DEV_8MB=1", driver.resident_command(args, set()))
        args.hvid_root = self.inputs
        self.assertIn("HVID=1", driver.resident_command(args, set()))

    def test_removal_updates_receipt(self):
        source = self.copy_video("TEST.hvid")
        first = self.run_stage()
        source.unlink()
        second = self.run_stage()
        self.assertEqual(len(first["files"]), 1)
        self.assertEqual(second["files"], [])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", required=True, type=Path)
    parser.add_argument("--validator", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    OPTIONS, tests = parser.parse_known_args()
    unittest.main(argv=[sys.argv[0], *tests],
                  testRunner=unittest.TextTestRunner(stream=sys.stdout, verbosity=2))
