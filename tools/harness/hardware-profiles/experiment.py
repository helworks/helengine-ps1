"""Opt-in harness driver. Start a new frozen generation for every hardware profile."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
import re
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "proof-shared-inputs"),
               str(HERE.parent / "gamecube-pause")]
from azahar import azahar_profile
from hardware import (binding, check_binding, gpu_argument, io_arguments, io_overrides,
                      make_report, plan, ps1_source, require, settings)
from mcpclient import Mcp
from proof_checks import decode_batch

SYSTEMS = {"gc": "gamecube", "wii": "wii", "3ds": "3ds", "ps1": "psx"}


def digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def media_digest(platform, file):
    if platform != "ps1":
        return digest(file)
    # Match emucap src/cue.rs for the Demo Disc single-track layout.
    require(file.suffix.lower() == ".cue" and file.stat().st_size < 65536, "PS1 CUE required")
    raw = file.read_bytes()
    track = re.fullmatch(rb'FILE "([A-Za-z0-9_.-]+[.]bin)" BINARY\s+TRACK 01 MODE2/2352\s+INDEX 01 00:00:00\s*',
                         raw, re.I)
    require(track, "single-track PS1 Demo Disc required")
    name = track.group(1)
    require(name == b"helengine_ps1.bin" and file.name == "helengine_ps1.cue"
            and not any(p.name.casefold()=="helengine_ps1.sbi" for p in file.parent.iterdir()),
            "unexpected PS1 disc layout")
    binary = file.parent / name.decode("ascii")
    require(binary.is_file() and binary.resolve() == binary and
            0 < binary.stat().st_size <= 2**31 and binary.stat().st_size % 2352 == 0, "invalid PS1 BIN")
    graph = hashlib.sha256(b"emucap-cue-graph-sha256\0")
    for key, member in ((b"entry.cue", file), (name, binary)):
        graph.update(len(key).to_bytes(8, "little"))
        graph.update(key)
        graph.update(member.stat().st_size.to_bytes(8, "little"))
        with member.open("rb") as stream:
            for chunk in iter(lambda: stream.read(65536), b""):
                graph.update(chunk)
    return graph.hexdigest()


def disc_plan(client, media, sha):
    request(client, "bootstrap")
    args = dict(system="psx", content_path=str(media))
    plan = request(client, "launch_plan", args)
    action = plan.get("next_action") or {}
    if action.get("kind") == "review_input" and not plan.get("ready_to_launch"):
        step = action["then_call"]
        expected = {"helengine_ps1.bin", "helengine_ps1.sbi"}
        require(step["tool"] == "launch_plan" and
                all(m["declared_name"] in expected for m in action["review"]["members"]) and
                {k:v for k,v in step["arguments"].items() if k!="indirect_media_approval"} == args,
                "unexpected indirect media")
        approval = step["arguments"]["indirect_media_approval"]
        require(approval["adapter"] == "mednafen" and set(approval["members"]) <= expected
                and "helengine_ps1.bin" in approval["members"] and media_digest("ps1", media) == sha,
                "wrong PS1 members")
        args = step["arguments"]
        plan = request(client, "launch_plan", args)
    require(plan.get("ready_to_launch") is True, "PS1 launch plan")
    proposed = plan["preferred_launcher"]["args"]
    require(all(proposed.get(k) == v for k,v in args.items()), "wrong PS1 launch plan")
    return args


def request(client, method, args=None):
    data, failed, _ = client.call(method, args or {})
    require(not failed and isinstance(data, dict), method + " failed")
    return data


def same_ps1_profile(left, right):
    # Python equates True, 1 and 1.0. The MCP profile requires JSON integers.
    return (json.dumps(left.get("hardware_profile"), sort_keys=True, allow_nan=False) ==
            json.dumps(right.get("hardware_profile"), sort_keys=True, allow_nan=False))


def require_ps1_owner(opened, status, media, binary):
    runtime = status.get("runtime_instance") or {}
    initial = opened.get("runtime_instance") or {}
    host = status.get("emulator_identity") or {}
    pid = runtime.get("emulator_pid")
    port = runtime.get("port")
    # The lease changes from unknown to held on attachment. Compare only the
    # generation fields, checking duplicate top-level ports when present.
    fields = ("launch_id","system","adapter","emulator_pid","port","content","content_identity","start_frozen")
    require(opened.get("connected") is True and opened.get("ready") is True
            and opened.get("state") == "frozen"
            and all(k in runtime and type(initial.get(k)) is type(runtime[k])
                    and initial[k] == runtime[k] for k in fields)
            and type(port) is int and 0 < port <= 65535
            and opened.get("port",port) == status.get("listening_port",port) == port
            and same_ps1_profile(opened, status)
            and type(pid) is int and pid > 0 and type(opened.get("pid")) is int and pid == opened["pid"]
            and opened.get("adapter") == host.get("adapter") == "mednafen"
            and host.get("system") == "psx"
            and host.get("launch_id") == opened.get("launch_id") == runtime.get("launch_id")
            and opened.get("source_content") == str(media)
            and opened.get("content_identity_binding") == "generation_copy"
            and opened.get("runtime_content") == runtime.get("content") == host.get("content")
            and (status.get("identity_guard") or {}).get("protected") is True
            and (opened.get("host_build") or {}).get("binary_sha256") ==
                (host.get("host_build") or {}).get("binary_sha256") == digest(binary),
            "PS1 owner or binary changed")
    copy = Path(runtime["content"])
    for suffix in (".cue", ".bin"):
        require(not copy.with_suffix(suffix).samefile(media.with_suffix(suffix)),
                "PS1 requires an independent generation copy")


def check_expansion(client, report, status):
    ranges = []
    for bank, address in (("mem1", 0x80000000), ("mem2", 0x90000000)):
        start = report["baseline"]["ram_mib"].get(bank)
        end = report["requested"]["ram_mib"].get(bank)
        if start != end:
            for offset in (start << 20, (end << 20) - 4):
                ranges.append(dict(memory_type="main", address=address+offset, length=4))
    if report["platform"] == "ps1":
        size = report["requested"]["ram_mib"]["ram"] << 20
        windows = status["memory_batch_capability"]["windows"]
        main = [w for w in windows if w["memory_type"] == "ram"]
        require(len(main) == 1 and main[0]["address"] == 0 and main[0]["length"] == size,
                "PS1 RAM window")
        if size > 2 << 20:
            # Probe both sides of each former mirror, the 24-bit DMA boundary,
            # higher CPU address bits and the last byte of the declared window.
            edges = (2, 4, 6, 8, 16, 32, 64, 128)
            offsets = [offset for mib in edges if (mib << 20) < size
                       for offset in ((mib << 20) - 1, mib << 20)]
            ranges = [dict(memory_type="ram", address=i, length=1) for i in offsets + [size - 1]]
    if ranges:
        data = request(client, "read_memory_batch", {"ranges":ranges})
        boundary = data.get("boundary") or {}
        epoch = boundary.get("stop_epoch")
        require(boundary.get("runtime_generation") == report["launch_id"] and
                type(epoch) is str and epoch and epoch == boundary.get("memory_mapping_epoch"),
                "unbound guest RAM")
        if report["platform"] == "ps1":
            require(boundary.get("clocks") == [{"domain":"mednafen.frame","value":status["frame"]}]
                    and re.fullmatch(r"f%d#s[0-9]+" % status["frame"], epoch), "PS1 read epoch")
            after = request(client, "status")
            stable = ("state","frame","connected","system","adapter",
                      "emulator_identity","runtime_instance","hardware_profile_launch_id",
                      "memory_batch_capability")
            port = status["runtime_instance"]["port"]
            require(all(after.get(k) == status.get(k) for k in stable)
                    and same_ps1_profile(after, status)
                    and after.get("listening_port",port) == port
                    and (after.get("identity_guard") or {}).get("protected") is True
                    and (after.get("continuity") or {}).get("runtime_binding") ==
                    status["continuity"]["runtime_binding"],
                    "PS1 moved during readback")
        decode_batch(data, ranges)
        report["expansion_reads"] = ranges


def attest(status, launch, platform, media, sha, cfg, home, guest_binary):
    system = SYSTEMS[platform]
    adapter = {"3ds":"azahar", "ps1":"mednafen"}.get(platform, "dolphin-native")
    runtime = status.get("runtime_instance") or {}
    live = (status.get("continuity") or {}).get("runtime_binding") or {}
    require(status.get("connected") is True and status.get("state") == "frozen"
            and runtime.get("process_state") == "alive" and runtime.get("start_frozen") is True
            and status.get("adapter") == adapter
            and runtime.get("adapter") == ("dolphin" if adapter == "dolphin-native" else adapter)
            and status.get("system") == runtime.get("system") == system
            and (platform == "ps1" or runtime.get("content") == str(media))
            and live.get("state") == "bound"
            and live.get("current_launch_id") == live.get("live_launch_id")
            == runtime.get("launch_id") == launch, "wrong runtime or boundary")
    if platform == "3ds":
        effective = azahar_profile.from_status(cfg, status, home)
        build = status.get("emulator_build")
    else:
        effective = status.get("hardware_profile")
        source = "dolphin.CoreTiming+MemoryManager"
        if platform == "ps1":
            source = ps1_source(cfg)
            copy = Path(runtime["content"])
            require(copy == home / "sessions" / str(runtime["port"]) / "generations" / launch /
                    "content" / media.name and copy.resolve() == copy and
                    media_digest(platform, copy) == sha, "PS1 generation copy")
            disc = runtime.get("content_identity") or {}
            require(disc.get("scope") == "cue_graph" and disc.get("algorithm") == "sha256"
                    and disc.get("digest") == sha and disc.get("member_count") == 2, "PS1 content")
        require(status.get("hardware_profile_launch_id") == launch and
                isinstance(effective, dict) and
                effective.get("source") == source, "missing generation-bound readback")
        build = "sha256:" + digest(guest_binary)
    return make_report(platform, adapter, build, launch, sha, cfg, effective)


@contextmanager
def session(binary, media, folder, platform, profile, *, factory=Mcp):
    """Yield (client, hardware report) to a benchmark running in this generation."""
    cfg = settings(platform, profile)
    media = Path(media).resolve(strict=True)
    binary = Path(binary).resolve(strict=True)
    require(media.is_file() and binary.is_file(), "regular files required")
    sha = media_digest(platform, media)
    folder = Path(folder).resolve()
    folder.mkdir(mode=0o700, exist_ok=False)
    home = folder / "home"
    home.mkdir(mode=0o700)
    env = dict(os.environ, EMUCAP_EMU_HOME=str(home))
    for key in (azahar_profile.CPU, azahar_profile.RAM, "EMUCAP_DOLPHIN_PROFILE", "EMUCAP_PSX_PROFILE"):
        env.pop(key, None)
    args = dict(system=SYSTEMS[platform], content_path=str(media), start_frozen=True)
    if platform == "3ds":
        env.update(azahar_profile.environment(cfg))
    else:
        args["hardware_profile"] = cfg
        if platform == "ps1":
            args["psx_backend"] = "mednafen"
    client = factory(str(binary), env, str(folder))
    launch = None
    try:
        if platform == "ps1":
            args.update(disc_plan(client, media, sha))
        opened = request(client, "launch", args)
        require(opened.get("launched") is True, "launch refused")
        launch = opened.get("launch_id")
        require(type(launch) is str and launch,
                "missing launch identity")
        guest_binary = Path(opened["binary"]).resolve(strict=True)
        require(guest_binary.is_file(), "missing guest binary")

        def current():
            status = request(client, "status")
            if platform == "ps1":
                require_ps1_owner(opened, status, media, guest_binary)
            report = attest(status, launch, platform, media, sha, cfg, home, guest_binary)
            check_expansion(client, report, status)
            return report

        report = current()
        token = binding(report)
        yield client, report
        # A benchmark must freeze on completion. A changed generation invalidates the run.
        check_binding(report, token)
        final = current()
        check_binding(final, token)
        require(final == report and sha == media_digest(platform, media), "experiment identity changed")
    finally:
        try:
            if type(launch) is str and launch:
                stop = request(client, "stop", {"launch_id": launch})
                require(stop.get("stopped") is True and stop.get("launch_id") == launch,
                        "failed to stop experiment generation")
        finally:
            client.close()
    with (folder / "hardware.json").open("x", encoding="utf-8") as stream:
        json.dump(final, stream, indent=2)
        stream.write("\n")


def benchmark(binary, media, folder, platform, profile, scene, context, measure, *, factory=Mcp):
    """A producer reads the three final Demo Disc labels, then returns with the core frozen."""
    from benchmarks.compare import sample
    with session(binary, media, folder, platform, profile, factory=factory) as (client, report):
        labels = measure(client, scene)
        run = dict(schema="helworks.demodisc-benchmark/1", platform=platform,
                   launch_id=report["launch_id"], content_sha256=report["content_sha256"],
                   hardware=report, scene=scene, context=context, labels=labels)
        sample(run)
    with (Path(folder) / "benchmark.json").open("x", encoding="utf-8") as stream:
        json.dump(run, stream, indent=2, allow_nan=False)
        stream.write("\n")
    return run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform", choices=SYSTEMS)
    parser.add_argument("binary", type=Path, help="emucap-mcp")
    parser.add_argument("media", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cpu", type=int, default=100)
    gpu_argument(parser)
    io_arguments(parser)
    for bank in ("mem1", "mem2", "fcram", "ram"):
        parser.add_argument("--" + bank, type=int)
    args = parser.parse_args()
    ram = {k: v for k, v in vars(args).items()
           if k in ("mem1", "mem2", "fcram", "ram") and v is not None}
    matrix = plan(args.platform, args.cpu, ram, io=io_overrides(args), gpu_percent=args.gpu)
    args.output.mkdir(mode=0o700, exist_ok=False)
    for name, cfg in matrix.items():
        with session(args.binary, args.media, args.output / name, args.platform, cfg):
            pass  # CLI performs admission only, without advancing the guest.
        print(name, "verified")


if __name__ == "__main__":
    main()
