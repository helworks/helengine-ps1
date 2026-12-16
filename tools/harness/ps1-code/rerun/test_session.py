"""Offline lifecycle tests for the pinned PS1 MCP. No sockets or processes."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import session
sys.path.insert(0, str(session.HERE.parent / "execution"))
try:
    from test_execution import fixture
finally:
    sys.path.pop(0)


class Fake:
    def __init__(self):
        self.status, _, _ = fixture()
        self.rows = []
        self.stops = []
        self.closed = False
        self.fail = None
        self.review = None

    def start(self, binary, env, folder):
        self.env = env
        self.home = Path(env["EMUCAP_EMU_HOME"])
        self.binary = binary
        return self

    def call(self, tool, args, ok):
        assert ok is False
        self.rows.append(tool)
        if tool == self.fail:
            return {"error": "refused"}, True, 0
        if tool == "bootstrap":
            data = {}
        elif tool == "launch_plan" and self.review and "indirect_media_approval" not in args:
            approval = dict(adapter="mednafen", members=[self.review])
            action = dict(kind="review_input", review=dict(members=[dict(declared_name=self.review)]),
                          then_call=dict(tool="launch_plan", arguments=dict(args, indirect_media_approval=approval)))
            data = dict(ready_to_launch=False, next_action=action)
        elif tool == "launch_plan":
            data = dict(ready_to_launch=True, preferred_launcher=dict(args=args))
        elif tool == "launch":
            self.args = args
            cue = Path(args["content_path"])
            runtime = self.status["runtime_instance"]
            lid = runtime["launch_id"]
            copy = self.home / "sessions" / "41111" / "generations" / lid / "content" / cue.name
            copy.parent.mkdir(parents=True)
            for ext in (".cue", ".bin"):
                shutil.copyfile(cue.with_suffix(ext), copy.with_suffix(ext))
            self.copy = copy
            runtime.update(system="psx", port=41111, content=str(copy))
            runtime["content_identity"].update(digest=session.media_digest("ps1", cue), member_count=2)
            emulator = self.status["emulator_identity"]
            emulator.update(system="psx", content=str(copy))
            self.status.update(frame=0, native_control=dict(parked=True, valid=True,
                               context="frame_boundary", completed_frames=0))
            data = dict(launched=True, ready=True, connected=True, state="frozen",
                        adapter="mednafen", launch_id=lid, port=41111, pid=runtime["emulator_pid"],
                        source_content=str(cue), content_identity_binding="generation_copy",
                        runtime_content=str(copy), runtime_instance=deepcopy(runtime),
                        binary=self.binary, host_build=deepcopy(emulator["host_build"]))
        elif tool == "status":
            data = deepcopy(self.status)
        elif tool == "stop":
            self.stops.append(args)
            data = dict(stopped=True, launch_id=args["launch_id"])
        elif tool == "disassemble":
            data = [{"text": "x" * 9000}]
        else:
            raise AssertionError(tool)
        return data, False, 0

    def close(self):
        self.closed = True


@unittest.skipUnless(os.getenv("HELWORKS_SWEET_TEMP"), "set a verified Sweet Storage lease")
class SessionTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory(dir=os.environ["HELWORKS_SWEET_TEMP"])
        self.addCleanup(root.cleanup)
        self.root = Path(root.name).resolve()
        self.binary = self.root / "mock-mcp"
        self.binary.write_bytes(b"inert")
        self.cue = self.root / "helengine_ps1.cue"
        self.cue.write_bytes(b'FILE "helengine_ps1.bin" BINARY\n TRACK 01 MODE2/2352\n INDEX 01 00:00:00\n')
        self.cue.with_suffix(".bin").write_bytes(bytes(2352))
        self.sha = session.media_digest("ps1", self.cue)
        self.folder = self.root / "private"
        self.fake = Fake()
        expected = self.fake.status["emulator_identity"]["host_build"]["binary_sha256"]
        for mock in (patch.object(session, "Mcp", self.fake.start),
                     patch.object(session, "_private_port", return_value=41111),
                     patch("experiment.digest", return_value=expected)):
            mock.start()
            self.addCleanup(mock.stop)

    def open(self):
        return session.open_cold(self.binary, self.cue, self.folder, self.sha)

    def test_cold_generation_and_full_streaming_journal(self):
        with patch.dict(os.environ, EMUCAP_PSX_PROFILE="125:8", EMUCAP_PORT="9999"):
            with self.open() as call:
                self.assertEqual(self.fake.env["EMUCAP_PORT"], "41111")
                self.assertNotIn("EMUCAP_PSX_PROFILE", self.fake.env)
                self.assertNotIn("hardware_profile", self.fake.args)
                self.assertTrue(self.fake.args["start_frozen"])
                self.assertEqual(self.fake.args["psx_backend"], "mednafen")
                self.assertEqual(self.fake.home, self.folder / "home")
                self.assertEqual(call("status", {})["frame"], 0)
                for _ in range(10):
                    self.assertEqual(len(call("disassemble", {})[0]["text"]), 9000)
                self.assertFalse(self.fake.rows)
                self.fake.status["native_control"]["context"] = "cpu_callback"
                with self.assertRaises(ValueError):
                    call("stop", {})
        self.assertTrue(self.fake.closed)
        self.assertEqual(self.fake.stops, [{"launch_id": "fixture"}])
        with self.assertRaises(ValueError):
            call("status", {})
        journal = self.folder / "journal.jsonl"
        rows = [json.loads(line) for line in journal.read_text().splitlines()]
        self.assertEqual(rows[-1]["tool"], "stop")
        self.assertEqual(len(rows[-3]["response"][0]["text"]), 9000)
        if os.name == "posix":
            for path in (self.folder, self.fake.home, journal):
                self.assertFalse(path.stat().st_mode & 0o077)

    def test_bad_source_and_reused_directory_never_start(self):
        with self.assertRaises(ValueError):
            with session.open_cold(self.binary, self.cue, self.folder, "00" * 32):
                self.fail()
        self.folder.mkdir()
        with self.assertRaises(FileExistsError):
            with self.open():
                self.fail()
        self.assertFalse(hasattr(self.fake, "env"))

    def test_review_is_bound_to_the_expected_track(self):
        self.fake.review = "helengine_ps1.bin"
        with self.open():
            self.assertEqual(self.fake.args["indirect_media_approval"]["members"], [self.fake.review])

    def test_unexpected_track_never_launches(self):
        self.fake.review = "other.bin"
        with self.assertRaises(ValueError):
            with self.open():
                self.fail()
        self.assertFalse(hasattr(self.fake, "args"))
        self.assertTrue(self.fake.closed)

    def test_wrong_emulator_hash_stops_before_handoff(self):
        with patch("experiment.digest", return_value="13" * 32):
            with self.assertRaises(ValueError):
                with self.open():
                    self.fail()
        self.assertEqual(self.fake.stops, [{"launch_id": "fixture"}])

    def test_uncontrolled_start_stops_original_generation(self):
        self.fake.status["launch_start"]["controlled"] = False
        with self.assertRaises(ValueError):
            with self.open():
                self.fail()
        self.assertEqual(self.fake.stops, [{"launch_id": "fixture"}])
        self.assertTrue(self.fake.closed)

    def test_no_profile_and_no_foreign_owner(self):
        with self.assertRaises(ValueError):
            with self.open() as call:
                self.fake.status["hardware_profile"] = {}
                call("status", {})
        self.assertTrue(self.fake.closed)

    def test_generation_change_cannot_redirect_stop(self):
        with self.assertRaises(ValueError):
            with self.open():
                self.fake.status["runtime_instance"]["launch_id"] = "foreign"
        self.assertEqual(self.fake.stops, [{"launch_id": "fixture"}])

    def test_copy_tampering_detected_on_exit(self):
        with self.assertRaises(ValueError):
            with self.open():
                self.fake.copy.with_suffix(".bin").write_bytes(b"x" * 2352)
        self.assertTrue(self.fake.closed)

    def test_caller_exception_stops_and_closes(self):
        with self.assertRaisesRegex(RuntimeError, "consumer"):
            with self.open():
                raise RuntimeError("consumer")
        self.assertEqual(self.fake.stops, [{"launch_id": "fixture"}])
        self.assertTrue(self.fake.closed)

    def test_failed_launch_closes_without_stop(self):
        self.fake.fail = "launch"
        with self.assertRaises(ValueError):
            with self.open():
                self.fail()
        self.assertTrue(self.fake.closed)
        self.assertFalse(self.fake.stops)

    def test_failed_stop_closes_and_fails_the_run(self):
        self.fake.fail = "stop"
        with self.assertRaises(ValueError):
            with self.open():
                pass
        self.assertTrue(self.fake.closed)


if __name__ == "__main__":
    unittest.main()
