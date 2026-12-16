"""Verify HVID launch contracts without starting X, an emulator, audio, or capture."""
import importlib.util
import io
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch
import wave


SPEC = importlib.util.spec_from_file_location(
    "launcher", Path(__file__).parents[2] / "scripts" / "launch_in_emulator_linux.py")
launcher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(launcher)


class HvidLauncherTests(unittest.TestCase):
    """Exercise argument defaults, marker failures, recording isolation, and PCM evidence."""

    def test_default_mode_preserves_retail_ram_and_cpu(self):
        args = launcher.argument_parser().parse_args([])
        self.assertFalse(args.hvid)
        self.assertEqual((2, 100, 30), (args.ram_mb, args.cpu_percent, args.capture_fps))

    def test_demo_input_allows_only_bounded_gamepad_keys(self):
        self.assertEqual("...X.DXO", launcher.demo_input("...X.DXO"))
        for bad in ("", "Alt", "K", "." * 61):
            with self.assertRaises(launcher.argparse.ArgumentTypeError):
                launcher.demo_input(bad)

    @patch.object(launcher, "game_window", return_value="0xa4")
    @patch.object(launcher, "capture_hotkey")
    @patch.object(launcher.time, "sleep")
    @patch.object(launcher.subprocess, "run")
    def test_demo_input_targets_only_game_window(self, run, delay, send, select):
        with patch.dict(launcher.os.environ, DISPLAY=":88"):
            launcher.drive_demo(Path.cwd(), {}, ".XO")
        self.assertEqual(2, send.call_count)
        command = run.call_args.args[0]
        self.assertEqual("0xa4", command[command.index("-window_id") + 1])

    def test_requested_hvid_configuration(self):
        args = launcher.argument_parser().parse_args(
            ["--hvid", "--ram-mb", "8", "--cpu-percent", "400", "--measure"])
        self.assertTrue(args.hvid and args.measure)
        self.assertEqual((8, 400), (args.ram_mb, args.cpu_percent))

    @patch.object(launcher, "run_hvid")
    @patch.object(launcher, "verify")
    @patch.object(launcher, "boot_disc")
    @patch.object(launcher.subprocess, "Popen")
    @patch.object(launcher.Path, "cwd")
    def test_emulator_settings_apply_eight_mb_and_four_times_cpu(self, cwd, popen, boot, verify, run):
        args = launcher.argument_parser().parse_args(["--hvid", "--ram-mb", "8", "--cpu-percent", "400"])
        launcher.record_disc(args, {}, "internal")
        settings = (cwd.return_value / "app" / "usr/bin" / "settings.ini").write_text.call_args.args[0]
        self.assertIn("Enable8MBRAM = true", settings)
        self.assertIn("OverclockNumerator = 4", settings)
        self.assertIn("Backend = Null", settings)
        additions = (cwd.return_value / "app" / "usr/bin" / "settings.ini").open.return_value.__enter__.return_value.write.call_args.args[0]
        self.assertIn("[MediaCapture]", additions)
        self.assertIn("AudioContainer = wav", additions)
        run.assert_called_once()

    def test_marker_failure_wins_over_success(self):
        with self.assertRaisesRegex(RuntimeError, "HVID_ERROR"):
            launcher.hvid_markers("HVID_PLAY\nHVID_ERROR decode\nHVID_DONE\n")

    def test_completion_requires_play_marker(self):
        with self.assertRaisesRegex(RuntimeError, "without HVID_PLAY"):
            launcher.hvid_markers("HVID_DONE")

    def test_scene_crash_fails_even_after_playback(self):
        with self.assertRaisesRegex(RuntimeError, "aborted"):
            launcher.hvid_markers("HVID_PLAY\nPS1_CORE_FATAL array allocation failed")

    def test_valid_markers(self):
        self.assertEqual((False, False), launcher.hvid_markers("boot"))
        self.assertEqual((True, False), launcher.hvid_markers("HVID_PLAY"))
        self.assertEqual((True, True), launcher.hvid_markers("HVID_PLAY\nHVID_DONE"))

    @patch.dict(launcher.os.environ, {"DISPLAY": ":91"})
    def test_capture_targets_only_window_and_private_sink(self):
        args = launcher.argument_parser().parse_args(["--hvid"])
        command = launcher.hvid_capture_command(args, "0x123", "pulse")
        self.assertEqual("0x123", command[command.index("-window_id") + 1])
        self.assertIn("hvid.monitor", command)
        self.assertNotIn("default", command)
        self.assertEqual("hvid.mp4", command[-1])
        self.assertNotIn("-an", command)

    @patch.dict(launcher.os.environ, {"DISPLAY": ":91"})
    def test_internal_audio_recording_has_no_host_audio_input(self):
        args = launcher.argument_parser().parse_args(["--hvid"])
        command = launcher.hvid_capture_command(args, "0x123", "internal")
        self.assertEqual(1, command.count("-i"))
        self.assertIn("-an", command)
        self.assertNotIn("pulse", command)

    @patch.object(launcher.subprocess, "check_output")
    def test_window_selection_refuses_ambiguous_capture(self, output):
        output.return_value = '  0x123 "game": 640x480+0+0\n  0x456 "other": 640x480+0+0\n'
        with self.assertRaisesRegex(RuntimeError, "unique"):
            launcher.game_window(MagicMock(), {})

    @patch.object(launcher.subprocess, "Popen")
    def test_measure_requires_done_and_never_starts_recorder(self, popen):
        args = launcher.argument_parser().parse_args(["--hvid", "--measure"])
        root = MagicMock()
        (root / "emulator.log").read_text.return_value = "HVID_PLAY\nHVID_DONE"
        player = MagicMock()
        player.poll.return_value = None
        launcher.run_hvid(args, root, player, {}, "none")
        popen.assert_not_called()

    @patch.object(launcher.time, "monotonic", side_effect=[0, 181])
    @patch.object(launcher.subprocess, "Popen")
    def test_measure_timeout_is_bounded(self, popen, monotonic):
        args = launcher.argument_parser().parse_args(["--hvid", "--measure"])
        with self.assertRaisesRegex(TimeoutError, "timed out"):
            launcher.run_hvid(args, MagicMock(), MagicMock(), {}, "none")
        popen.assert_not_called()

    @patch.object(launcher.shutil, "which", return_value=None)
    @patch.object(launcher.subprocess, "Popen")
    def test_missing_pulse_uses_internal_without_starting_service(self, popen, which):
        with launcher.private_audio(Path("/private"), {}, True) as backend:
            self.assertEqual("internal", backend)
        popen.assert_not_called()

    def test_audio_evidence_rejects_silence_and_accepts_pcm(self):
        for sample, expected_peak in ((b"\0\0", 0), (b"\x00\x40", 16384)):
            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(22050)
                wav.writeframes(sample * 28)
            reader = wave.open(io.BytesIO(buffer.getvalue()), "rb")
            with patch.object(launcher.wave, "open", return_value=reader):
                if expected_peak:
                    result = launcher.validate_audio(Path("/private/hvid.wav"))
                    self.assertEqual((28, 22050, 16384),
                                     (result["frames"], result["sampleRate"], result["peak"]))
                else:
                    with self.assertRaisesRegex(RuntimeError, "silent"):
                        launcher.validate_audio(Path("/private/hvid.wav"))


if __name__ == "__main__":
    unittest.main()
