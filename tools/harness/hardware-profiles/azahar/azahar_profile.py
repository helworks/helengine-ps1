"""Translate a managed launch profile and attest the matching Azahar generation."""
import json
from pathlib import Path
import re
import stat

CPU = "EMUCAP_AZAHAR_CPU_PERCENT"
RAM = "EMUCAP_AZAHAR_FCRAM_MIB"
FILE = "azahar-hardware-profile.json"
SOURCE = "azahar.core_timing+kernel.fcram"
LAUNCH = re.compile(r"launch-[a-z0-9-]{1,89}")


def environment(profile):
    if profile is None:
        return {}
    if type(profile) is not dict or set(profile)-{"cpu_percent","ram_mib"} or not profile:
        raise ValueError("unknown or empty Azahar hardware profile")
    cpu = profile.get("cpu_percent",100)
    if type(cpu) is not int or cpu not in range(100,401,25):
        raise ValueError("Azahar CPU must be 100..400 in increments of 25")
    ram = profile.get("ram_mib",{"fcram":256})
    if type(ram) is not dict or set(ram)!={"fcram"} or type(ram["fcram"]) is not int or ram["fcram"]!=256:
        raise ValueError("Azahar New 3DS supports fixed 256 MiB FCRAM only")
    return {CPU:str(cpu), RAM:"256"}


def generation_home(status, emu_home):
    runtime = status["runtime_instance"]
    launch,port,pid = (runtime[k] for k in ("launch_id","port","emulator_pid"))
    if not (status.get("connected") is True and status.get("adapter")==runtime["adapter"]=="azahar"
            and status.get("system")==runtime["system"]=="3ds" and runtime["process_state"]=="alive"
            and type(launch) is str and LAUNCH.fullmatch(launch)
            and type(port) is int and 1<=port<=65535 and type(pid) is int and pid>0):
        raise ValueError("unbound Azahar runtime")
    binding = status["continuity"]["runtime_binding"]
    if not (binding["state"]=="bound" and binding["live_launch_id"]==binding["current_launch_id"]==launch):
        raise ValueError("Azahar launch changed")
    root=Path(emu_home).resolve(strict=True)
    home=root/"sessions"/str(port)/"generations"/launch/"emulators"/"azahar"
    if not home.is_dir() or home.resolve(strict=True)!=home:
        raise ValueError("unsafe Azahar generation path")
    return home


def unique(pairs):
    obj=dict(pairs)
    if len(obj)!=len(pairs):
        raise ValueError("duplicate Azahar readback keys")
    return obj


def readback(profile, generation_home, *, pid=None):
    if profile is None:
        return None
    env = environment(profile)
    home = Path(generation_home)
    path = home/FILE
    info = path.lstat()
    launch = home.parent.parent.name
    if not (home.name=="azahar" and home.parent.name=="emulators" and LAUNCH.fullmatch(launch)
            and stat.S_ISREG(info.st_mode) and info.st_nlink==1 and 0<info.st_size<=1024):
        raise ValueError("unsafe Azahar readback")
    data=json.loads(path.read_bytes(), object_pairs_hook=unique)
    if (type(data) is not dict or set(data)!={"launch_id","pid","cpu_percent","fcram_bytes","cores","source"}
            or data["launch_id"]!=launch or data["source"]!=SOURCE
            or any(type(data[k]) is not int for k in ("pid","cpu_percent","fcram_bytes","cores"))
            or data["pid"]<=0 or (pid is not None and data["pid"]!=pid)
            or data["cpu_percent"]!=int(env[CPU]) or data["cores"]!=4
            or data["fcram_bytes"]!=int(env[RAM])*1048576):
        raise ValueError("Azahar applied profile mismatch")
    return dict(cpu_percent=data["cpu_percent"],ram_mib={"fcram":data["fcram_bytes"]//1048576},
                verified=True, source=data["source"])


def from_status(profile,status,emu_home):
    if profile is None:
        return None
    return readback(profile,generation_home(status,emu_home),pid=status["runtime_instance"]["emulator_pid"])
