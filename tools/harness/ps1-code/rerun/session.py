"""One private, unprofiled PS1 generation and its streaming, local MCP journal."""
from collections import deque
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import sys

HERE = Path(__file__).resolve().parent
_paths = sys.path[:]
try:
    sys.path[:0] = [str(HERE.parent / "execution"), str(HERE.parents[1] / "hardware-profiles")]
    from experiment import Mcp, disc_plan, media_digest, require_ps1_owner
    from psx_execution import identity, require
finally:
    sys.path[:] = _paths


class _Journal:
    """Preserve full payloads on disk, including calls made by disc_plan."""

    def __init__(self, client, stream):
        self.client = client
        self.stream = stream
        self.launch = None
        # Mcp already appends a truncated summary to requests.jsonl.
        client.rows = deque(maxlen=0)

    def call(self, method, args):
        try:
            data, failed, elapsed = self.client.call(method, args, ok=False)
        except Exception as exc:
            self.record(dict(tool=method, args=args, failed=True, error=type(exc).__name__))
            raise
        if method == "launch" and not failed and isinstance(data, dict) and data.get("launched") is True:
            launch = data.get("launch_id")
            if isinstance(launch, str) and launch:
                self.launch = launch
        self.record(dict(tool=method, args=args, response=data, failed=failed, seconds=elapsed))
        return data, failed, elapsed

    def record(self, row):
        json.dump(row, self.stream, separators=(",", ":"), allow_nan=False)
        self.stream.write("\n")
        self.stream.flush()

    def request(self, method, args):
        data, failed, _ = self.call(method, args)
        require(not failed, method + " failed")
        return data


def _binding(status, cue_graph, pins=None):
    who = identity(status, pins=pins)
    runtime = status["runtime_instance"]
    require(who["cueGraph"] == cue_graph and runtime["content_identity"]["member_count"] == 2
            and runtime["system"] == "psx" and status.get("hardware_profile") is None
            and runtime.get("hardware_profile") is None and status.get("hardware_profile_launch_id") is None,
            "unexpected disc or hardware profile")
    return who


def _private_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _verify(journal, opened, media, home, port, cue_graph, cold, pins=None):
    status = journal.request("status", {})
    who = _binding(status, cue_graph, pins)
    native = status["native_control"]
    frame = status["frame"]
    require(status["state"] == "frozen" and type(frame) is int and frame >= 0
            and native["context"] in ("frame_boundary", "cpu_callback")
            and native["valid"] is True and native["parked"] is True
            and type(native["completed_frames"]) is int and native["completed_frames"] == frame,
            "expected a frozen native PSX stop")
    if cold:
        start = status["launch_start"]
        require(frame == 0 and native["context"] == "frame_boundary"
                and start["controlled"] is True and start["boundary"] == "pre_first_instruction",
                "expected controlled PSX frame zero")
    runtime = status["runtime_instance"]
    launch = who["launch"]
    require(launch == journal.launch and runtime["port"] == port
            and Path(launch).name == launch and launch not in (".", ".."),
            "unexpected PSX generation")
    copy = home / "sessions" / str(runtime["port"]) / "generations" / launch / "content" / media.name
    require(str(copy) == who["content"] and copy.resolve(strict=True) == copy
            and media_digest("ps1", copy) == cue_graph, "wrong private generation copy")
    guest = Path(opened["binary"])
    require(guest.is_absolute() and guest.is_file(), "missing Mednafen binary")
    require_ps1_owner(opened, status, media, guest)
    return who


@contextmanager
def open_cold(binary: Path, media: Path, folder: Path, cue_graph: str, *, pins=None, home_root=None):
    """Yield call(method, args) for one verified, frozen launch. Leave it frozen on success."""
    binary = Path(binary).resolve(strict=True)
    media = Path(media).absolute()
    require(binary.is_file() and media.resolve(strict=True) == media and media.is_file()
            and media_digest("ps1", media) == cue_graph, "unexpected PS1 source")
    folder = Path(folder).absolute()
    folder.mkdir(mode=0o700, exist_ok=False)
    require(folder.resolve(strict=True) == folder, "noncanonical session folder")
    home = folder / "home" if home_root is None else home_root / folder.name
    home.mkdir(mode=0o700)
    port = _private_port()
    env = dict(os.environ, EMUCAP_EMU_HOME=str(home), EMUCAP_PORT=str(port))
    for key in ("EMUCAP_PSX_PROFILE", "EMUCAP_EXECUTION_PROFILE", "EMUCAP_LAUNCH_ID",
                "EMUCAP_SESSION_TOKEN", "EMUCAP_CONTENT", "EMUCAP_DOLPHIN_PROFILE"):
        env.pop(key, None)
    for filename in ("mcp-stderr.log", "requests.jsonl", "journal.jsonl"):
        (folder / filename).touch(mode=0o600, exist_ok=False)

    with (folder / "journal.jsonl").open("a", encoding="utf-8") as stream:
        client = Mcp(str(binary), env, str(folder))
        journal = _Journal(client, stream)
        try:
            args = disc_plan(journal, media, cue_graph)
            opened = journal.request("launch", dict(args, start_frozen=True, psx_backend="mednafen"))
            require(journal.launch is not None, "missing PS1 launch receipt")
            origin = _verify(journal, opened, media, home, port, cue_graph, cold=True, pins=pins)

            def call(method, args):
                require(not stream.closed and method not in ("bootstrap", "launch_plan", "launch", "stop"),
                        "session lifecycle belongs to open_cold")
                payload = journal.request(method, args)
                if method == "status":
                    require(_binding(payload, cue_graph, pins) == origin, "PS1 generation changed")
                return payload

            yield call
            require(_verify(journal, opened, media, home, port, cue_graph, cold=False, pins=pins) == origin
                    and media_digest("ps1", media) == cue_graph, "PS1 session changed")
        finally:
            try:
                if journal.launch is not None:
                    stopped = journal.request("stop", {"launch_id": journal.launch})
                    require(stopped.get("stopped") is True and stopped.get("launch_id") == journal.launch,
                            "PS1 stop not confirmed")
            finally:
                client.close()
