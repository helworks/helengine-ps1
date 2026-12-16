"""Offline PS1 profile tests with a synthetic, in-process MCP client."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import experiment
from experiment import digest, media_digest, session
from hardware import plan, validate_report


class Mednafen:
    def __init__(self, binary, env, folder):
        self.binary = binary
        self.home = Path(env["EMUCAP_EMU_HOME"])
        self.calls = []
        self.closed = False
        self.lid = "launch-test"
        self.approved = None

    def call(self, method, args):
        self.calls.append(method)
        if method == "bootstrap":
            reply = {}
        elif method == "launch_plan" and self.approved is None:
            members = [dict(declared_name="helengine_ps1.bin", role="track", optional=False),
                       dict(declared_name="helengine_ps1.sbi", role="optional_sidecar", optional=True)]
            approval = dict(adapter="mednafen", members=[m["declared_name"] for m in members],
                            entry_binding="sha256:" + "a"*64)
            self.approved = dict(args, indirect_media_approval=approval)
            action = dict(kind="review_input", review=dict(members=members),
                          then_call=dict(tool="launch_plan", arguments=deepcopy(self.approved)))
            reply = dict(ready_to_launch=False, next_action=action)
        elif method == "launch_plan":
            if args != self.approved:
                raise AssertionError("reviewed arguments changed")
            reply = dict(ready_to_launch=True, preferred_launcher=dict(args=deepcopy(args)))
        elif method == "launch":
            if not self.approved or any(args.get(k) != v for k,v in self.approved.items()):
                raise AssertionError("missing disc approval")
            self.args = args
            cue = Path(args["content_path"])
            runtime = dict(launch_id=self.lid, adapter="mednafen", system="psx",
                           port=12345, emulator_pid=1234, process_state="alive",
                           start_frozen=args["start_frozen"], lease=dict(state="held"))
            loc = self.home/"sessions"/str(runtime["port"])/"generations"/self.lid/"content"
            loc.mkdir(parents=True)
            for p in (cue, cue.with_suffix(".bin")):
                shutil.copyfile(p, loc/p.name)
            runtime["content"] = str(loc/cue.name)
            runtime["content_identity"] = dict(scope="cue_graph", algorithm="sha256", member_count=2,
                digest=media_digest("ps1", cue), size=cue.stat().st_size + cue.with_suffix(".bin").stat().st_size)
            cfg = args["hardware_profile"]
            source = "mednafen.psx.R3000A.issue+MainRAM" + ("+IO" if "io" in cfg else "")
            if "gpu_percent" in cfg:
                source += "+GPU"
            profile = dict(deepcopy(cfg), verified=True, source=source)
            host = dict(binary_sha256=digest(Path(self.binary)))
            identity = dict(adapter="mednafen", system="psx", launch_id=self.lid,
                            content=runtime["content"], host_build=host)
            link = dict(state="bound", current_launch_id=self.lid, live_launch_id=self.lid)
            ram = dict(memory_type="ram", address=0, length=cfg["ram_mib"]["ram"] << 20)
            self.status = dict(adapter="mednafen", system="psx", connected=True, state="frozen", frame=0,
                               hardware_profile_launch_id=self.lid, hardware_profile=profile,
                               listening_port=runtime["port"], runtime_instance=runtime,
                               emulator_identity=identity, identity_guard=dict(protected=True),
                               continuity=dict(runtime_binding=link), memory_batch_capability=dict(windows=[ram]))
            reply = dict(launched=True, connected=True, ready=True, state="frozen", adapter="mednafen",
                         launch_id=self.lid, port=runtime["port"], pid=runtime["emulator_pid"],
                         binary=self.binary, host_build=deepcopy(host), source_content=str(cue),
                         content_identity_binding="generation_copy",runtime_content=runtime["content"],
                         runtime_instance=deepcopy(runtime),hardware_profile=deepcopy(profile))
            reply["runtime_instance"]["lease"] = dict(state="unknown")
        elif method == "status":
            reply = deepcopy(self.status)
        elif method == "read_memory_batch":
            self.ranges = args["ranges"]
            boundary = dict(runtime_generation=self.lid, memory_mapping_epoch="f0#s0", stop_epoch="f0#s0",
                            clocks=[dict(domain="mednafen.frame",value=0)])
            reply = dict(boundary=boundary, state="frozen", consistency="frozen_boundary",total_bytes=len(self.ranges),
                         reads=[dict(req,index=i,hex="00") for i,req in enumerate(self.ranges)])
        elif method == "stop":
            reply = dict(stopped=True,launch_id=self.lid)
        else:
            raise AssertionError(method)
        return reply, False, 0

    def close(self):
        self.closed = True


class PS1(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()
        self.cue = self.root/"helengine_ps1.cue"
        self.cue.write_bytes(b'FILE "helengine_ps1.bin" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n')
        self.bin = self.cue.with_suffix(".bin")
        self.bin.write_bytes(bytes(2352))

    def run_profile(self, name, cfg):
        return session(self.bin, self.cue, self.root/name, "ps1", cfg, factory=Mednafen)

    def test_combinations(self):
        cases = plan("ps1", 125, {"ram":8})
        self.assertEqual(list(cases), ["stock","cpu","ram","combined"])
        for name, cfg in cases.items():
            with self.run_profile(name, cfg) as (client, report):
                self.assertEqual(client.args["psx_backend"], "mednafen")
                self.assertEqual(client.args["system"], "psx")
                self.assertEqual(report["profile"], name)
                self.assertEqual(client.calls[:4], ["bootstrap","launch_plan","launch_plan","launch"])
                if cfg["ram_mib"]["ram"] == 8:
                    self.assertEqual([r["address"] for r in client.ranges],
                                     [0x1fffff,0x200000,0x3fffff,0x400000,0x5fffff,0x600000,0x7fffff])
                else:
                    self.assertNotIn("read_memory_batch", client.calls)
            self.assertTrue(client.closed)

    def test_extended_cpu_and_ram(self):
        cases = plan("ps1", 8000, {"ram":256}, io={"cd_read":16})
        self.assertEqual(len(cases), 8)
        cfg = cases["combined_io"]
        with self.run_profile("extended", cfg) as (client, report):
            self.assertEqual(client.args["hardware_profile"], cfg)
            self.assertEqual(report["effective"]["cpu_percent"], 8000)
            self.assertEqual(report["effective"]["ram_mib"], {"ram":256})
            self.assertEqual(report["effective"]["io"]["cd_read"], 16)
            self.assertEqual([r["address"] for r in client.ranges],
                             [0x1fffff, 0x200000, 0x3fffff, 0x400000, 0x5fffff, 0x600000,
                              0x7fffff, 0x800000, 0xffffff, 0x1000000, 0x1ffffff, 0x2000000,
                              0x3ffffff, 0x4000000, 0x7ffffff, 0x8000000, 0xfffffff])
        self.assertTrue(client.closed)
        for cpu in (201, 7999, 8000):
            self.assertEqual(plan("ps1", cpu)["cpu"]["cpu_percent"], cpu)
        self.mutated_reply("truncated", "status", lambda reply:
                           reply["memory_batch_capability"]["windows"][0].update(length=8 << 20), cfg=cfg)
        self.mutated_reply("clamped", "status", lambda reply:
                           reply["hardware_profile"].update(cpu_percent=200), cfg=cfg)
        self.mutated_reply("wrapped", "read_memory_batch", lambda reply:
                           reply["reads"][-1].update(address=0x7fffff), cfg=cfg)

    def test_media_identity(self):
        with self.assertRaises(ValueError):
            with self.run_profile("tamper",plan("ps1",100)["stock"]) as (client, _):
                Path(client.status["runtime_instance"]["content"]).with_suffix(".bin").write_bytes(b"x"*2352)
        self.assertFalse((self.root/"tamper/hardware.json").exists())
        self.cue.with_suffix(".sbi").touch()
        with self.assertRaises(ValueError):
            media_digest("ps1", self.cue)

    def test_invalid_ps1(self):
        for cpu, ram in ((99,2), (8001,8), (8000.0,256), (125,4), (125,6), (125,16),
                         (125,255), (125,257), (8000,256.0)):
            with self.assertRaises(ValueError):
                plan("ps1", cpu, {"ram":ram})

    def test_identity_drift(self):
        for field, value in (("emulator_pid", 42), ("protected", False), ("content", "other")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                with self.run_profile(field,plan("ps1",125,{"ram":8})["combined"]) as (client, _):
                    key = "identity_guard" if field=="protected" else "runtime_instance"
                    client.status[key][field] = value
            self.assertFalse((self.root/field/"hardware.json").exists())

    def mutated_reply(self, name, tool, mutate, occurrence=1, cfg=None):
        clients = []
        class Altered(Mednafen):
            def call(self, method, args):
                reply, failed, elapsed = super().call(method, args)
                if method == tool and self.calls.count(method) == occurrence:
                    clients.append(self)
                    mutate(reply)
                return reply, failed, elapsed
        if cfg is None:
            cfg = plan("ps1",125,{"ram":8})["combined"]
        with self.assertRaises(ValueError):
            with session(self.bin,self.cue,self.root/name,"ps1",cfg,factory=Altered):
                pass
        self.assertEqual(len(clients),1)
        self.assertTrue(clients[0].closed)
        self.assertEqual(clients[0].calls[-1],"stop")
        self.assertFalse((self.root/name/"hardware.json").exists())

    def test_inconsistent_launch_receipt(self):
        for key,value in (("pid",111),("adapter","another"),("runtime_content","elsewhere"),
                          ("source_content","other"),("content_identity_binding","source"),
                          ("host_build",{"binary_sha256":"0"*64}),("ready",False),("connected",False),
                          ("state","running"),("port",42),("hardware_profile",{})):
            with self.subTest(key=key):
                self.mutated_reply(key,"launch",lambda r:r.update({key:value}))
        for key,value in (("launch_id","different"),("emulator_pid",111),("adapter","other"),
                          ("content","wrong"),("content_identity",{}),("port",42),("system","nes")):
            with self.subTest(capsule=key):
                self.mutated_reply("capsule-"+key,"launch",lambda r:r["runtime_instance"].update({key:value}))

    def test_every_status_including_after_expansion(self):
        for index in (1,2,3,4):
            for key,mutate in (
                ("pid",lambda r:r["runtime_instance"].update(emulator_pid=123)),
                ("guard",lambda r:r["identity_guard"].update(protected=False)),
                ("host",lambda r:r["emulator_identity"]["host_build"].update(binary_sha256="a"*64)),
                ("generation",lambda r:r["runtime_instance"].update(launch_id="wrong")),
                ("port",lambda r:r.update(listening_port=42)),
                ("disc",lambda r:r["runtime_instance"]["content_identity"].update(digest="0"*64)),
                ("connected",lambda r:r.update(connected=False)),
            ):
                with self.subTest(status=index, field=key):
                    self.mutated_reply(f"status-{index}-{key}","status",mutate,index)

    def test_unbound_batch(self):
        self.mutated_reply("boundary","read_memory_batch",
                           lambda r:r["boundary"].update(runtime_generation="wrong"))

    def test_duplicate_top_level_port_is_optional(self):
        class Compact(Mednafen):
            def call(self, method, args):
                reply, failed, elapsed = super().call(method,args)
                if method == "launch":
                    reply.pop("port")
                elif method == "status":
                    reply.pop("listening_port")
                return reply,failed,elapsed
        cfg = plan("ps1",125,{"ram":8})["combined"]
        with session(self.bin,self.cue,self.root/"compact","ps1",cfg,factory=Compact):
            pass
        self.assertTrue((self.root/"compact/hardware.json").is_file())

    def test_io_launch_and_readback(self):
        factors = dict(cd_read=2, cd_seek=3, card_read=4, card_write=16)
        cfg = plan("ps1",125,{"ram":8},io=factors)["combined_io"]
        with self.run_profile("io",cfg) as (client,report):
            self.assertEqual(client.args["hardware_profile"]["io"],factors)
            self.assertEqual(report["effective"]["io"],factors)
            self.assertEqual(report["effective"]["source"],"mednafen.psx.R3000A.issue+MainRAM+IO")
            self.assertFalse(report["ranking_eligible"])
        self.assertEqual(json.loads((self.root/"io/hardware.json").read_bytes()),report)
        for i,key in enumerate(factors,1):
            self.mutated_reply("io-"+key,"status",lambda r:r["hardware_profile"]["io"].update({key:1}),
                               i,cfg)
        self.mutated_reply("io-missing","launch",lambda r:r["hardware_profile"].pop("io"),cfg=cfg)
        self.mutated_reply("io-float","launch",lambda r:r["hardware_profile"]["io"].update(cd_read=2.0),
                           cfg=cfg)
        self.mutated_reply("io-float-batch","status",lambda r:r["hardware_profile"]["io"].update(cd_seek=3.0),
                           4,cfg)

    def test_gpu_cli_and_persistence(self):
        # Exercise the real argument parser and session with an in-process client.
        folder = self.root / "matrix"
        args = ["experiment.py", "ps1", str(self.bin), str(self.cue), str(folder),
                "--gpu", "100", "--cpu", "8000", "--ram", "256", "--card-read", "16"]
        def offline(*args):
            return session(*args, factory=Mednafen)
        with patch("sys.argv", args), patch.object(experiment, "session", offline), patch("builtins.print"):
            experiment.main()
        reports = {}
        for directory in folder.iterdir():
            report = validate_report(json.loads((directory/"hardware.json").read_bytes()))
            self.assertEqual(report["profile"], directory.name)
            self.assertFalse(report["ranking_eligible"])
            reports[directory.name] = report
        self.assertEqual(len({r["profile_sha256"] for r in reports.values()}), 16)
        for name in ("gpu","cpu_gpu","ram_gpu","combined_gpu","io_gpu","cpu_io_gpu",
                     "ram_io_gpu","combined_io_gpu"):
            self.assertEqual(reports[name]["requested"]["gpu_percent"], 100)
            self.assertEqual(reports[name]["effective"]["gpu_percent"], 100)
        self.assertEqual(reports["combined_io_gpu"]["effective"]["source"],
                         "mednafen.psx.R3000A.issue+MainRAM+IO+GPU")

    def test_gpu_readback_drift(self):
        cfg = plan("ps1",8000,{"ram":256},gpu_percent=8000)["combined_gpu"]
        with self.run_profile("gpu-max",cfg) as (client,report):
            self.assertEqual(client.args["hardware_profile"]["gpu_percent"],8000)
            self.assertEqual(report["effective"]["source"],"mednafen.psx.R3000A.issue+MainRAM+GPU")
        self.mutated_reply("gpu-missing","launch",lambda r:r["hardware_profile"].pop("gpu_percent"),cfg=cfg)
        for i,value in enumerate((100,7999,8000.0,None),1):
            self.mutated_reply("gpu-"+str(i),"status",
                               lambda r:r["hardware_profile"].update(gpu_percent=value),i,cfg)

    def test_explicit_unscaled_io_is_separate_from_legacy(self):
        matrix = plan("ps1",100,io={"cd_read":1})
        with self.run_profile("legacy",matrix["stock"]) as (client,legacy):
            self.assertNotIn("io",client.args["hardware_profile"])
        with self.run_profile("unscaled",matrix["io"]) as (client,io):
            self.assertEqual(io["effective"]["io"],dict(cd_read=1,cd_seek=1,card_read=1,card_write=1))
        self.assertNotEqual(legacy["profile_sha256"],io["profile_sha256"])
