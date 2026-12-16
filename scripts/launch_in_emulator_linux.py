"""Record an authenticated PS1 disc on a private Linux X server, with no desktop or host audio."""
import argparse
from contextlib import contextmanager
import ctypes
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import sys
import time
import wave


def stop_process(process):
    """Reap only a child started by this invocation, without affecting other sessions."""
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


@contextmanager
def private_audio(root, env, enabled):
    """Use a device-free private PulseAudio daemon, or DuckStation's internal WAV capture."""
    if not enabled or not shutil.which("pulseaudio"):
        yield "internal" if enabled else "none"
        return
    runtime = root / "hvid-runtime"
    runtime.mkdir(mode=0o700, exist_ok=True)
    socket = runtime / "pulse-native"
    if socket.exists():
        raise RuntimeError("Private audio socket already exists; refusing to touch another run")
    env.update(XDG_RUNTIME_DIR=str(runtime), PULSE_SERVER="unix:" + str(socket),
               PULSE_SINK="hvid", PULSE_SOURCE="hvid.monitor")
    with (root / "hvid-audio.log").open("w") as log:
        process = subprocess.Popen([
            "pulseaudio", "-n", "--daemonize=no", "--use-pid-file=no", "--exit-idle-time=-1",
            "--disallow-exit=yes", "--disallow-module-loading=yes", "--log-target=stderr",
            "--load=module-native-protocol-unix socket=" + str(socket) + " auth-anonymous=1",
            "--load=module-null-sink sink_name=hvid rate=44100 channels=2"],
            env=env, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 8
            while not socket.exists():
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Private PulseAudio failed; see hvid-audio.log")
                time.sleep(0.1)
            yield "pulse"
        finally:
            stop_process(process)


def capture_hotkey(window, symbol=0xFFC5, hold=0):
    """Send F8 or one mapped gamepad key to the isolated game window only."""
    x11 = ctypes.CDLL("libX11.so.6")
    xtst = ctypes.CDLL("libXtst.so.6")
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    x11.XKeysymToKeycode.restype = ctypes.c_uint
    x11.XSetInputFocus.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    xtst.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
    display = x11.XOpenDisplay(os.environ["DISPLAY"].encode())
    if not display:
        raise RuntimeError("Cannot connect to the private X server for audio capture")
    try:
        x11.XSetInputFocus(display, int(window, 16), 1, 0)
        key = x11.XKeysymToKeycode(display, symbol)
        if not key:
            raise RuntimeError("Private X server has no matching key mapping")
        for pressed in (1, 0):
            if not xtst.XTestFakeKeyEvent(display, key, pressed, 0):
                raise RuntimeError("Private X server rejected the key")
            if pressed and hold:
                x11.XSync(display, 0)
                time.sleep(hold)
        x11.XSync(display, 0)
    finally:
        x11.XCloseDisplay(display)


def game_window(root, env):
    """Select one 640x480 window on the isolated display; never capture the X root."""
    tree = subprocess.check_output(["xwininfo", "-root", "-tree"], env=env, text=True, timeout=5)
    (root / "windows.txt").write_text(tree)
    windows = re.findall(r'^\s*(0x[0-9a-f]+)\s+.*?640x480\+0\+0(?:\s|$)', tree, re.M)
    if len(windows) != 1:
        raise RuntimeError("A unique fullscreen game window is required")
    return windows[0]


def hvid_markers(text):
    """Reject a failure marker even when a completion marker also appears in the log."""
    if "HVID_ERROR" in text:
        raise RuntimeError("HVID_ERROR reported by the game; see emulator.log")
    if "PS1_CORE_FATAL" in text or "Abort at " in text:
        raise RuntimeError("PS1 runtime aborted; see emulator.log")
    playing = "HVID_PLAY" in text
    done = "HVID_DONE" in text
    if done and not playing:
        raise RuntimeError("HVID_DONE arrived without HVID_PLAY")
    return playing, done


def hvid_capture_command(args, window, audio):
    """Build a window-only recorder with an explicit private monitor when available."""
    command = ["ffmpeg", "-loglevel", "error", "-y", "-f", "x11grab", "-framerate", str(args.capture_fps),
               "-draw_mouse", "0", "-window_id", window, "-video_size", "640x480", "-i", os.environ["DISPLAY"]]
    if audio == "pulse":
        command += ["-thread_queue_size", "512", "-f", "pulse", "-i", "hvid.monitor"]
    command += ["-t", str(args.capture_seconds), "-map", "0:v:0"]
    command += ["-map", "1:a:0", "-c:a", "aac"] if audio == "pulse" else ["-an"]
    return command + ["-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "15",
                      "-pix_fmt", "yuv420p", "-movflags", "+faststart", "hvid.mp4"]


def validate_audio(path):
    """Require actual non-silent PCM samples from the emulator's internal WAV dump."""
    with wave.open(str(path), "rb") as wav:
        if wav.getsampwidth() != 2 or wav.getnframes() == 0:
            raise RuntimeError("Internal audio dump must contain 16-bit PCM samples")
        peak = 0
        frames = wav.getnframes()
        while frames:
            count = min(frames, 44100)
            data = wav.readframes(count)
            if not data:
                raise RuntimeError("Truncated internal audio dump")
            peak = max(peak, max(abs(int.from_bytes(data[i:i + 2], "little", signed=True))
                                 for i in range(0, len(data), 2)))
            frames -= count
        if not peak:
            raise RuntimeError("Internal audio dump is silent")
        return {"frames": wav.getnframes(), "sampleRate": wav.getframerate(),
                "channels": wav.getnchannels(), "peak": peak}


def drive_demo(root, env, sequence):
    """Exercise authored menus using only test-pad bindings and store game-window evidence."""
    keys = dict(U="w", D="s", L="a", R="d", X="k", O="j", T="t")
    window = game_window(root, env)
    for step in sequence:
        if step == ".":
            time.sleep(1)
        else:
            capture_hotkey(window, ord(keys[step]), 0.16)
            time.sleep(0.24)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "x11grab", "-draw_mouse", "0",
                    "-window_id", window, "-video_size", "640x480", "-i", os.environ["DISPLAY"],
                    "-frames:v", "1", "demo.png"], env=env, check=True, timeout=8)


def run_hvid(args, root, player, env, audio):
    """Wait for HVID_PLAY, capture a bounded window, and require HVID_DONE before success."""
    deadline = time.monotonic() + args.timeout_seconds
    recorder = None
    window = None
    internal_started = False
    internal_stopped = False
    started = None
    done = False
    dumps = root / "hvid-audio"
    previous = {path: path.stat().st_mtime_ns for path in dumps.glob("*.wav")}
    try:
        with (root / "hvid-capture.log").open("w") as capture_log:
            while time.monotonic() < deadline:
                log = (root / "emulator.log").read_text(errors="replace")
                playing, done = hvid_markers(log)
                if args.demo_input is not None:
                    if re.search(r"PS1_SCENE_CAMERAS count=[1-9]", log) and window is None:
                        drive_demo(root, env, args.demo_input)
                        window = game_window(root, env)
                        if args.measure:
                            hvid_markers((root / "emulator.log").read_text(errors="replace"))
                            return
                        continue
                    # The authored component loops and does not emit the standalone probe's DONE.
                    done = playing and recorder is not None and recorder.poll() == 0
                if player.poll() is not None:
                    raise RuntimeError("DuckStation stopped before HVID verification finished")
                if playing and not args.measure and recorder is None:
                    if done:
                        raise RuntimeError("HVID finished before capture could start")
                    window = game_window(root, env)
                    if audio == "internal":
                        capture_hotkey(window)
                        internal_started = True
                    recorder = subprocess.Popen(hvid_capture_command(args, window, audio), env=env,
                                                stdout=capture_log, stderr=capture_log)
                    started = time.monotonic()
                if recorder is not None:
                    result = recorder.poll()
                    if result not in (None, 0):
                        raise RuntimeError("Window capture failed; see hvid-capture.log")
                    if result == 0 and internal_started and not internal_stopped:
                        capture_hotkey(window)
                        internal_stopped = True
                    if result is None and time.monotonic() - started > args.capture_seconds + 15:
                        raise TimeoutError("Window capture did not finish within its time limit")
                if done and (args.measure or recorder is not None and recorder.poll() == 0):
                    break
                time.sleep(0.05)
            else:
                raise TimeoutError("HVID timed out waiting for playback/capture/HVID_DONE")
        if audio == "internal" and not args.measure:
            # StopMediaCapture finalizes asynchronously on the emulator's worker thread.
            time.sleep(1)
            candidates = [path for path in dumps.glob("*.wav")
                          if previous.get(path) != path.stat().st_mtime_ns]
            if len(candidates) != 1:
                raise RuntimeError("Expected one internal DuckStation WAV dump")
            evidence = validate_audio(candidates[0])
            target = root / "hvid-audio.wav"
            candidates[0].replace(target)
            evidence["path"] = str(target)
            (root / "hvid-audio.json").write_text(json.dumps(evidence, indent=2) + "\n")
            # Preserve the real X11 recording; the audio comes only from the emulator's SPU.
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(root / "hvid.mp4"),
                            "-i", str(target), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                            "-c:a", "aac", "-shortest", "-movflags", "+faststart",
                            str(root / "hvid-mux.mp4")], env=env, check=True, timeout=20)
            (root / "hvid-mux.mp4").replace(root / "hvid.mp4")
    finally:
        if recorder is not None:
            stop_process(recorder)
        if internal_started and not internal_stopped and player.poll() is None:
            capture_hotkey(window)


def verify(path, digest):
    """Refuse to launch stale content or a mismatched OpenBIOS image."""
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest.lower():
        raise RuntimeError(f"Unexpected SHA-256 for {path}")


def boot_disc(root):
    """Resolve the exact CUE and BIN from the platform's portable launch record."""
    manifest = json.loads((root / "launch-artifact.json").read_text(encoding="utf-8-sig"))
    if manifest["artifactKind"] != "ps1-cd":
        raise ValueError("A PS1 CD artifact is required")
    cue = root / PureWindowsPath(manifest["entryPoint"]).name
    image = root / PureWindowsPath(manifest["discImagePath"]).name
    verify(cue, manifest["artifactSha256"])
    verify(image, manifest["discImageSha256"])
    files = [line.strip() for line in cue.read_text().splitlines() if line.strip().upper().startswith("FILE ")]
    if files != [f'FILE "{image.name}" BINARY']:
        raise ValueError("CUE must reference the single verified BIN")
    return cue


def record(args):
    """Own the private audio and run lock for this invocation, including error cleanup."""
    root = Path.cwd()
    env = dict(os.environ, QT_QPA_PLATFORM="xcb", LIBGL_ALWAYS_SOFTWARE="1",
               PULSE_SERVER="unix:" + str(root / "no-sound"))
    for key in ("DATA", "CONFIG", "CACHE"):
        directory = root / key.lower()
        directory.mkdir(exist_ok=True)
        env["XDG_" + key + "_HOME"] = str(directory)
    lock = root / ".hvid-run.lock"
    if args.hvid:
        with lock.open("x") as handle:
            handle.write(str(os.getpid()))
        # These variables cannot point to a user's desktop/audio session in HVID mode.
        env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + str(root / "no-dbus")
        env["WAYLAND_DISPLAY"] = str(root / "no-wayland")
    try:
        with private_audio(root, env, args.hvid and not args.measure) as audio:
            record_disc(args, env, audio)
    finally:
        if args.hvid:
            lock.unlink()


def record_disc(args, env, audio):
    """Start an isolated portable emulator and attach FFmpeg to its own fullscreen window."""
    root = Path.cwd()
    cue = boot_disc(root)
    emulators = Path.home() / "dev/helworks/emus"
    bios = emulators / "firmware/ps1/openbios.bin"
    verify(bios, "713ea2aed58606282b3ff5e91d77f8c5892ea36f5adcd279d2c7dd26604a625d")
    app = root / "app"
    if not app.exists():
        shutil.copytree(emulators / "duckstation/app", app, symlinks=True)
    cfg = app / "usr/bin"
    (cfg / "portable.txt").touch()
    (cfg / "settings.ini").write_text(f"""[Main]
SettingsVersion = 3
SetupWizardIncomplete = false
ConfirmPowerOff = false
PauseOnFocusLoss = false
SaveStateOnExit = false
EnableDiscordPresence = false
[AutoUpdater]
CheckAtStartup = false
[BIOS]
SearchDirectory = {bios.parent}
PathNTSCU = openbios.bin
PathNTSCJ = openbios.bin
PathPAL = openbios.bin
TTYLogging = true
[Console]
Enable8MBRAM = {str(args.ram_mb == 8).lower()}
[CPU]
OverclockEnable = {str(args.cpu_percent != 100).lower()}
OverclockNumerator = {args.cpu_percent // 100}
OverclockDenominator = 1
[GPU]
Renderer = Software
ResolutionScale = 1
PGXPEnable = false
[Display]
ShowOSDMessages = false
ShowFPS = {str(args.show_fps).lower()}
ShowSpeed = false
ShowResolution = false
AspectRatio = 4:3
CropMode = Borders
FineCropMode = None
[Audio]
Backend = {"Cubeb" if audio == "pulse" else "Null"}
Driver = pulse
OutputDevice = hvid
[Logging]
LogToConsole = true
LogLevel = Info
[ControllerPorts]
ControllerSettingsInitialized = true
[Pad1]
Type = AnalogController
ForceAnalogOnReset = true
Cross = Keyboard/K
Triangle = Keyboard/T
Circle = Keyboard/J
Up = Keyboard/W
Down = Keyboard/S
Left = Keyboard/A
Right = Keyboard/D
""")
    if args.hvid:
        dumps = root / "hvid-audio"
        dumps.mkdir(exist_ok=True)
        with (cfg / "settings.ini").open("a") as settings:
            settings.write(f"""[MediaCapture]
Backend = FFmpeg
AudioContainer = wav
AudioCodec = pcm_s16le
[Folders]
Videos = {dumps}
[Hotkeys]
ToggleAudioCapture = Keyboard/F8
""")
    with (root / "emulator.log").open("w") as log:
        player = subprocess.Popen([str(app / "AppRun"), "-batch", "-nogui", "-fullscreen", "-fastboot", str(cue)],
                                  env=env, stdout=log, stderr=log)
        try:
            if args.hvid:
                run_hvid(args, root, player, env, audio)
                return
            for _ in range(90):
                if player.poll() is not None:
                    raise RuntimeError("DuckStation stopped before the disc loaded")
                if "PS1_AUTHORED_MODEL" in (root / "emulator.log").read_text(errors="replace"):
                    break
                time.sleep(0.5)
            else:
                raise TimeoutError("Missing PS1 model load marker")
            if args.measure or args.measure_profile or args.measure_steady:
                checkpoint = "PS1_AUTHORED_CADENCE seq=600"
                if args.measure_profile:
                    checkpoint = "HE_CPU_WINDOW_END "
                elif args.measure_steady:
                    checkpoint = "PS1_AUTHORED_STEADY_CADENCE frames=600 "
                # Native profiling warms up for 600 frames before the 600-frame reporting window.
                for _ in range(900 if args.measure_profile or args.measure_steady else 420):
                    text = (root / "emulator.log").read_text(errors="replace")
                    if checkpoint in text:
                        return
                    if player.poll() is not None:
                        raise RuntimeError("Stopped before the 600-frame timing checkpoint")
                    time.sleep(1)
                raise TimeoutError("Missing 600-frame timing checkpoint")
            time.sleep(3)
            tree = subprocess.check_output(["xwininfo", "-root", "-tree"], text=True)
            (root / "windows.txt").write_text(tree)
            windows = re.findall(r'^\s*(0x[0-9a-f]+)\s+.*?640x480\+0\+0', tree, re.M)
            if len(windows) != 1:
                raise RuntimeError("A unique fullscreen game window is required")
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "x11grab", "-framerate", str(args.capture_fps),
                            "-draw_mouse", "0", "-window_id", windows[0], "-video_size", "640x480",
                            "-i", os.environ["DISPLAY"], "-t", "12", "-an", "-c:v", "libx264", "-threads", "2",
                            "-preset", "veryfast", "-crf", "15", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                            "skeletal.mp4"], check=True, timeout=40)
        finally:
            player.terminate()
            try:
                player.wait(timeout=5)
            except subprocess.TimeoutExpired:
                player.kill()
                player.wait()


def argument_parser():
    """Describe the existing model modes and the independent bounded HVID verification mode."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-display", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--cpu-percent", type=int, choices=(100, 200, 300, 400), default=100)
    parser.add_argument("--show-fps", action="store_true", help="Show DuckStation's live FPS counter")
    parser.add_argument("--capture-fps", type=int, choices=(30, 60), default=30)
    parser.add_argument("--hvid", action="store_true", help="Wait for HVID_PLAY/HVID_DONE and record hvid.mp4")
    parser.add_argument("--demo-input", type=demo_input, help="Authored scene pad sequence UDLRXOT, dot waits one second")
    parser.add_argument("--ram-mb", type=int, choices=(2, 8), default=2)
    parser.add_argument("--timeout-seconds", type=int, choices=range(10, 901), default=180,
                        metavar="10..900", help="Overall HVID verification deadline (default: 180)")
    parser.add_argument("--capture-seconds", type=int, choices=range(1, 121), default=12,
                        metavar="1..120", help="Maximum HVID capture duration (default: 12)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--measure", action="store_true")
    mode.add_argument("--measure-profile", action="store_true")
    mode.add_argument("--measure-steady", action="store_true", help="Measure frames 1801 through 2400")
    return parser


def demo_input(value):
    """Allow only a bounded controller sequence on the private X server."""
    if not re.fullmatch(r"[UDLRXOT.]{1,60}", value):
        raise argparse.ArgumentTypeError("Expected 1..60 UDLRXOT. characters")
    return value


if __name__ == "__main__":
    parser = argument_parser()
    args = parser.parse_args()
    if args.demo_input is not None and not args.hvid:
        parser.error("--demo-input requires --hvid")
    if args.hvid and (args.measure_profile or args.measure_steady):
        parser.error("HVID supports --measure; model profiling modes require the default launcher mode")
    if args.hvid and args.timeout_seconds <= args.capture_seconds:
        parser.error("--timeout-seconds must exceed --capture-seconds")
    if args.private_display and "xvfb-run." in os.getenv("XAUTHORITY", ""):
        record(args)
    elif args.private_display:
        parser.error("A private Xvfb display is required")
    else:
        subprocess.run(["xvfb-run", "-a", "-s", "-screen 0 640x480x24 -nolisten tcp",
                        sys.executable, str(Path(__file__).resolve()), "--private-display", *sys.argv[1:]], check=True)
