"""Guest hardware experiments. No host clock, host RAM or ranking writes."""
import argparse
import hashlib
import json
from pathlib import Path
import re

# CPU ceiling and step, then stock and maximum MiB per guest bank.
LIMITS = {
    "ps1": (8000, 1, {"ram": (2, 256)}),
    "gc": (500, 1, {"mem1": (24, 64)}),
    "wii": (500, 1, {"mem1": (24, 64), "mem2": (64, 128)}),
    "3ds": (400, 25, {"fcram": (256, 256)}),  # New 3DS
}
PS1_IO = ("cd_read", "cd_seek", "card_read", "card_write")
PS1_SOURCE = "mednafen.psx.R3000A.issue+MainRAM"


def ps1_source(cfg):
    return PS1_SOURCE + ("+IO" if "io" in cfg else "") + ("+GPU" if "gpu_percent" in cfg else "")


def gpu_argument(parser):
    parser.add_argument("--gpu", type=int, help="PS1 GPU percentage (100..8000)")


def io_arguments(parser):
    for key in PS1_IO:
        parser.add_argument("--" + key.replace("_", "-"), type=int, help="PS1 multiplier (1..16)")


def io_overrides(args):
    return {k: v for k, v in vars(args).items() if k in PS1_IO and v is not None} or None


def require(ok, message):
    if not ok:
        raise ValueError(message)


def limits(platform):
    require(type(platform) is str and platform in LIMITS, "unsupported platform")
    return LIMITS[platform]


def stock(platform):
    return dict(cpu_percent=100, ram_mib={k: v[0] for k, v in limits(platform)[2].items()})


def settings(platform, value):
    ceiling, step, banks = limits(platform)
    require(type(value) is dict, "profile object")
    fields = {"cpu_percent", "ram_mib"}
    if platform == "ps1":
        fields.update({"io", "gpu_percent"}.intersection(value))
    require(set(value) == fields, "profile fields")
    cpu, ram = value["cpu_percent"], value["ram_mib"]
    require(type(cpu) is int and 100 <= cpu <= ceiling and cpu % step == 0, "CPU range or step")
    require(type(ram) is dict and ram.keys() == banks.keys(), "RAM banks")
    for bank, (low, high) in banks.items():
        require(type(ram[bank]) is int and low <= ram[bank] <= high, "RAM range: " + bank)
    if platform == "ps1":
        require(ram["ram"] in (2, 8, 256), "PS1 supports only 2, 8 or 256 MiB")
    cfg = dict(cpu_percent=cpu, ram_mib=dict(ram))
    if "gpu_percent" in value:
        gpu = value["gpu_percent"]
        require(type(gpu) is int and 100 <= gpu <= 8000, "PS1 GPU range")
        cfg["gpu_percent"] = gpu
    if "io" in value:
        io = value["io"]
        require(type(io) is dict and set(io) == set(PS1_IO), "PS1 I/O fields")
        for key in PS1_IO:
            require(type(io[key]) is int and 1 <= io[key] <= 16, "PS1 I/O multiplier " + key)
        cfg["io"] = dict(io)
    return cfg


def label(platform, value):
    cfg = settings(platform, value)
    index = int(cfg["cpu_percent"] > 100) + 2 * (cfg["ram_mib"] != stock(platform)["ram_mib"])
    name = ("stock", "cpu", "ram", "combined")[index]
    if "io" in cfg:
        name = "io" if name == "stock" else name + "_io"
    if "gpu_percent" in cfg:
        name = "gpu" if name == "stock" else name + "_gpu"
    return name


def plan(platform, cpu_percent, ram_mib=None, io=None, gpu_percent=None):
    base = stock(platform)
    require(ram_mib is None or type(ram_mib) is dict, "RAM overrides")
    require(io is None or (platform == "ps1" and type(io) is dict and bool(io)
                           and set(io) <= set(PS1_IO)), "PS1 I/O overrides")
    result = {}
    for ram in (base["ram_mib"], {**base["ram_mib"], **(ram_mib or {})}):
        for cpu in (100, cpu_percent):
            cfg = settings(platform, dict(cpu_percent=cpu, ram_mib=ram))
            result[label(platform, cfg)] = cfg
    if io is not None:
        factors = {key: io.get(key, 1) for key in PS1_IO}
        for cfg in list(result.values()):
            variant = settings(platform, dict(cfg, io=factors))
            result[label(platform, variant)] = variant
    if gpu_percent is not None:
        for cfg in list(result.values()):
            variant = settings(platform, dict(cfg, gpu_percent=gpu_percent))
            result[label(platform, variant)] = variant
    return result


def fingerprint(report):
    identity = {k: report[k] for k in ("platform", "adapter", "build", "requested")}
    data = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def validate_report(report):
    require(type(report) is dict and report.get("schema") == "helworks.hardware/1", "schema")
    for field in ("platform", "adapter", "build", "launch_id", "content_sha256"):
        s = report.get(field)
        require(type(s) is str and s.strip() == s and s and s.isprintable(), field)
    require(re.fullmatch("[0-9a-f]{64}", report["content_sha256"]), "content digest")
    platform = report["platform"]
    require(settings(platform, report.get("baseline")) == stock(platform), "wrong baseline")
    requested = settings(platform, report.get("requested"))
    require(report.get("profile") == label(platform, requested), "incorrect profile label")
    require(report.get("ranking_eligible") is False, "experiments are excluded from ranking")
    effective = report.get("effective")
    require(type(effective) is dict and effective.get("verified") is True, "missing readback")
    source = effective.get("source")
    require(type(source) is str and source.strip() and source.isprintable(), "readback source")
    require(("io" in effective) == ("io" in requested), "unexpected or missing I/O readback")
    require(("gpu_percent" in effective) == ("gpu_percent" in requested), "unexpected or missing GPU readback")
    if platform == "ps1":
        require(source == ps1_source(requested), "PS1 readback source")
    actual = settings(platform, {k: effective.get(k) for k in requested})
    require(actual == requested, "guest did not apply requested hardware")
    require(report.get("profile_sha256") == fingerprint(report), "profile digest")
    return report


def make_report(platform, adapter, build, launch_id, content_sha256, requested, effective):
    report = dict(schema="helworks.hardware/1", platform=platform, adapter=adapter, build=build,
                  launch_id=launch_id, content_sha256=content_sha256, baseline=stock(platform),
                  requested=settings(platform, requested), effective=effective,
                  profile=label(platform, requested), ranking_eligible=False)
    report["profile_sha256"] = fingerprint(report)
    return validate_report(report)


def binding(report):
    """Require the same guest hardware, content and generation for all experiment artifacts."""
    validate_report(report)
    return {k: report[k] for k in ("profile_sha256", "content_sha256", "launch_id")}


def check_binding(report, recorded):
    require(binding(report) == recorded, "incompatible save, replay or timeline")


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("plan")
    create.add_argument("platform", choices=LIMITS)
    create.add_argument("--cpu", type=int, default=100)
    gpu_argument(create)
    io_arguments(create)
    for key in ("mem1", "mem2", "fcram", "ram"):
        create.add_argument("--" + key, type=int)
    sub.add_parser("verify").add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "plan":
            overrides = {k: v for k, v in vars(args).items()
                         if k in ("mem1", "mem2", "fcram", "ram") and v is not None}
            output = plan(args.platform, args.cpu, overrides, io=io_overrides(args), gpu_percent=args.gpu)
        else:
            output = validate_report(json.loads(args.report.read_bytes(), object_pairs_hook=unique))
        print(json.dumps(output, indent=2))
    except (OSError, ValueError) as err:
        parser.error(str(err))
