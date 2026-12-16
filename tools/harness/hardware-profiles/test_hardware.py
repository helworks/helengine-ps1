from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from experiment import azahar_profile, benchmark, session
from hardware import (binding, check_binding, fingerprint, label, make_report, plan,
                      settings, stock, unique, validate_report)


class Client:
    def __init__(self, binary, env, root):
        self.home = Path(env["EMUCAP_EMU_HOME"])
        self.env = env
        self.closed = False
        self.binary = binary
        self.calls = []
        self.launch = "launch-1"

    def call(self, method, args):
        self.calls.append(method)
        if method == "launch":
            self.args = args
            self.system = args["system"]
            self.adapter = "azahar" if self.system == "3ds" else "dolphin"
            response = dict(launched=True, binary=self.binary, launch_id=self.launch)
            if self.adapter == "azahar":
                folder = self.home / "sessions/111/generations/launch-1/emulators/azahar"
                folder.mkdir(parents=True)
                info = dict(pid=31, launch_id=self.launch, source=azahar_profile.SOURCE,
                            cores=4, fcram_bytes=256 << 20, cpu_percent=int(self.env[azahar_profile.CPU]))
                (folder / azahar_profile.FILE).write_text(json.dumps(info))
        elif method == "status":
            runtime = dict(launch_id=self.launch, content=self.args["content_path"],
                           process_state="alive", start_frozen=True, system=self.system,
                           port=111, emulator_pid=31, adapter=self.adapter)
            live = dict(state="bound", current_launch_id=self.launch, live_launch_id=self.launch)
            response = dict(runtime_instance=runtime, state="frozen", system=self.system,
                            continuity=dict(runtime_binding=live), adapter="azahar",
                            connected=True, emulator_build="test-core")
            if self.adapter == "dolphin":
                response.update(adapter="dolphin-native", hardware_profile_launch_id=self.launch,
                                hardware_profile=dict(deepcopy(self.args["hardware_profile"]),
                                                      verified=True, source="dolphin.CoreTiming+MemoryManager"))
        elif method == "read_memory_batch":
            reads = [dict(r, index=i, hex="00000000") for i, r in enumerate(args["ranges"])]
            response = dict(reads=reads, total_bytes=len(reads)*4, state="frozen",
                            consistency="frozen_boundary", boundary=dict(runtime_generation=self.launch,
                            stop_epoch="f0#s0", memory_mapping_epoch="f0#s0"))
        elif method == "stop":
            response = dict(stopped=True, launch_id=args["launch_id"])
        else:
            raise AssertionError(method)
        return response, False, 0

    def close(self):
        self.closed = True


class Hardware(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.media = self.root / "disc"
        self.media.write_bytes(b"demo")

    def create(self, *args):
        self.client = Client(*args)
        return self.client

    def experiment(self, platform, settings, name="run"):
        return session(self.media, self.media, self.root/name, platform, settings, factory=self.create)

    def test_matrix(self):
        matrix = plan("wii", 125, {"mem2": 96})
        self.assertEqual(list(matrix), ["stock", "cpu", "ram", "combined"])
        self.assertEqual(matrix["combined"]["ram_mib"], {"mem1":24, "mem2":96})
        self.assertEqual(list(plan("gc", 100)), ["stock"])
        self.assertEqual(list(plan("3ds", 150)), ["stock", "cpu"])
        self.assertEqual(label("wii", settings("wii", matrix["combined"])), "combined")

    def test_io_matrix(self):
        base = plan("ps1",125,{"ram":8})
        full = plan("ps1",125,{"ram":8},io={"cd_seek":16})
        self.assertEqual(list(full),[*base,"io","cpu_io","ram_io","combined_io"])
        self.assertEqual({k:full[k] for k in base},base)
        self.assertEqual(full["io"]["io"],dict(cd_read=1,cd_seek=16,card_read=1,card_write=1))
        full["io"]["io"]["cd_seek"]=1
        self.assertEqual(full["cpu_io"]["io"]["cd_seek"],16)
        for platform in ("wii","gc","3ds"):
            with self.assertRaises(ValueError):
                plan(platform,100,io={"cd_read":2})
        for io in ({},{"host":2},{"cd_read":0},{"card_write":17},{"cd_seek":True},{"card_read":2.0}):
            with self.assertRaises(ValueError):
                plan("ps1",100,io=io)
        with self.assertRaises(ValueError):
            settings("ps1",dict(stock("ps1"),io={"cd_read":2}))

    def test_gpu_matrix(self):
        legacy = plan("ps1", 8000, {"ram":256}, io={"card_read":16})
        for gpu in (100, 101, 7999, 8000):
            full = plan("ps1", 8000, {"ram":256}, io={"card_read":16}, gpu_percent=gpu)
            names = ["gpu","cpu_gpu","ram_gpu","combined_gpu","io_gpu","cpu_io_gpu",
                     "ram_io_gpu","combined_io_gpu"]
            self.assertEqual(list(full), [*legacy, *names])
            for (name, cfg), variant in zip(legacy.items(), names):
                self.assertEqual(full[name], cfg)
                self.assertEqual(full[variant], dict(cfg, gpu_percent=gpu))
                self.assertEqual(label("ps1", full[variant]), variant)
            full["combined_io_gpu"]["io"]["card_read"] = 1
            self.assertEqual(full["combined_io"]["io"]["card_read"], 16)
        self.assertEqual(list(plan("ps1",100,gpu_percent=100)), ["stock","gpu"])
        for platform in ("gc","wii","3ds"):
            with self.assertRaises(ValueError):
                plan(platform,100,gpu_percent=100)
        for gpu in (99,8001,-100,True,False,100.0,"100",{}):
            with self.subTest(gpu=gpu), self.assertRaises(ValueError):
                plan("ps1",100,gpu_percent=gpu)
        with self.assertRaises(ValueError):
            settings("ps1",dict(stock("ps1"),gpu_percent=None))

    def test_gpu_receipt(self):
        source = "mednafen.psx.R3000A.issue+MainRAM"
        def report(cfg, suffix):
            effective = dict(deepcopy(cfg), verified=True, source=source + suffix)
            return make_report("ps1","mednafen","test","launch-1","a"*64,cfg,effective)
        cases = plan("ps1",100,io={"cd_read":1},gpu_percent=100)
        legacy = report(cases["stock"], "")
        gpu = report(cases["gpu"], "+GPU")
        both = report(cases["io_gpu"], "+IO+GPU")
        with self.assertRaises(ValueError):
            check_binding(gpu, binding(legacy))
        with self.assertRaises(ValueError):
            check_binding(both, binding(gpu))
        for suffix in ("+GPU+IO", "+GPU", "+IO", ""):
            with self.assertRaises(ValueError):
                report(cases["io_gpu"], suffix)
        for wrong in (101,100.0,True,None):
            changed = deepcopy(gpu)
            changed["effective"]["gpu_percent"] = wrong
            with self.assertRaises(ValueError):
                validate_report(changed)
        del gpu["effective"]["gpu_percent"]
        legacy["effective"]["gpu_percent"] = 100
        for changed in (gpu, legacy):
            with self.assertRaises(ValueError):
                validate_report(changed)

    def test_io_receipt(self):
        pins=set()
        for key in ("cd_read","cd_seek","card_read","card_write"):
            cfg=plan("ps1",100,io={key:2})["io"]
            effective=dict(deepcopy(cfg),verified=True,source="mednafen.psx.R3000A.issue+MainRAM+IO")
            result=make_report("ps1","mednafen","test","launch-1","a"*64,cfg,effective)
            pins.add(result["profile_sha256"])
            for wrong in (1,True,2.0):
                changed=deepcopy(result)
                changed["effective"]["io"][key]=wrong
                with self.assertRaises(ValueError):
                    validate_report(changed)
            with self.assertRaises(ValueError):
                make_report("ps1","mednafen","test","launch-1","a"*64,stock("ps1"),effective)
            effective["source"]="mednafen.psx.R3000A.issue+MainRAM"
            with self.assertRaises(ValueError):
                validate_report(result)
        self.assertEqual(len(pins),4)

    def test_invalid(self):
        for args in [("3ds", 125, {"fcram":512}), ("3ds", 126), ("3ds", 425),
                     ("gc", 501), ("gc", True), ("gc", 101.0), ("gc", 99), ("ps3", 100),
                     ("gc", 100, {"mem2":64}), ("wii", 125, {"mem1":23}),
                     ("wii", 125, {"mem2":129}), ("gc", 100, {"mem1":True})]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                plan(*args)
        with self.assertRaises(ValueError):
            json.loads('{"cpu_percent":100,"cpu_percent":200}', object_pairs_hook=unique)

    def test_reports(self):
        for platform in ("gc", "wii", "3ds"):
            ram = {} if platform == "3ds" else {"mem1":32}
            for name, cfg in plan(platform, 125, ram).items():
                path = platform + name
                with patch.dict(os.environ, {azahar_profile.CPU:"400", "EMUCAP_DOLPHIN_PROFILE":"bad"}):
                    with self.experiment(platform, cfg, path) as (client, report):
                        self.assertEqual(report["profile"], name)
                        self.assertTrue(client.args["start_frozen"])
                        self.assertFalse(report["ranking_eligible"])
                        self.assertNotIn("EMUCAP_DOLPHIN_PROFILE", client.env)
                        if platform != "3ds":
                            self.assertNotIn(azahar_profile.CPU, client.env)
                            self.assertEqual(client.args["hardware_profile"], cfg)
                        else:
                            self.assertNotIn("hardware_profile", client.args)
                            self.assertEqual(client.env[azahar_profile.CPU], str(cfg["cpu_percent"]))
                self.assertTrue(client.closed)
                actions = ["status"]
                if name in ("ram","combined"):
                    actions.append("read_memory_batch")
                self.assertEqual(client.calls, ["launch"] + actions * 2 + ["stop"])
                self.assertEqual(json.loads((self.root/path/"hardware.json").read_text()), report)

    def test_stale_readback(self):
        original = Client.call
        for field, bad in (("hardware_profile_launch_id", "old"), ("hardware_profile", None),
                           ("adapter", "other"), ("connected", 1), ("state", "running")):
            def changed(client, method, args):
                data, failed, dt = original(client, method, args)
                if method == "status":
                    data[field] = bad
                return data, failed, dt
            with patch.object(Client, "call", changed), self.assertRaises(ValueError):
                with self.experiment("gc", stock("gc"), field):
                    self.fail("accepted unverified readback")
            self.assertTrue(self.client.closed)
            self.assertEqual(self.client.calls[-1], "stop")
            self.assertFalse((self.root/field/"hardware.json").exists())

    def test_media_changed(self):
        with self.assertRaises(ValueError):
            with self.experiment("gc", stock("gc")):
                self.media.write_bytes(b"changed")
        self.assertFalse((self.root/"run/hardware.json").exists())

    def test_unreadable_expansion(self):
        original = Client.call
        def changed(client, method, args):
            data, failed, dt = original(client, method, args)
            if method == "read_memory_batch":
                data["reads"][-1]["hex"] = ""
            return data, failed, dt
        cfg = plan("wii", 150, {"mem2":128})["combined"]
        with patch.object(Client, "call", changed), self.assertRaises(ValueError):
            with self.experiment("wii", cfg):
                self.fail("truncated read")
        self.assertFalse((self.root/"run/hardware.json").exists())

    def test_benchmark(self):
        def measure(client, scene):
            self.assertEqual(scene, "benchmark_cubes")
            return dict(state="Done at 256 / 960 x 544", result="256 objects 40.0 FPS 25.0 ms",
                        detail="Best at 30 FPS / 256 objects")
        ctx = dict(width=960, height=544, frame_cap=60, renderer="mock", repeated=False,
                   host="host", device="dev", revision="rev")
        cfg = plan("wii", 125, {"mem1":32, "mem2":96})["combined"]
        result = benchmark(self.media, self.media, self.root/"test", "wii", cfg, "benchmark_cubes",
                           ctx, measure, factory=self.create)
        self.assertEqual(json.loads((self.root/"test/benchmark.json").read_text()), result)
        self.assertEqual([r["address"] for r in result["hardware"]["expansion_reads"]],
                         [0x81800000, 0x81fffffc, 0x94000000, 0x95fffffc])

    def test_no_reuse(self):
        with self.experiment("gc", stock("gc")) as (_, run):
            tag = binding(run)
            check_binding(run, tag)
            for k, v in (("launch_id","other"), ("content_sha256","1"*64), ("build","other")):
                changed = dict(run, **{k:v})
                changed["profile_sha256"] = fingerprint(changed)
                with self.assertRaises(ValueError):
                    check_binding(changed, tag)
        cfg = plan("gc", 200)["cpu"]
        cpu = make_report("gc", run["adapter"], run["build"], run["launch_id"],
                          run["content_sha256"], cfg, dict(cfg, verified=True, source="test"))
        with self.assertRaises(ValueError):
            check_binding(cpu, tag)
        with self.assertRaises(FileExistsError):
            with self.experiment("gc", stock("gc")):
                pass

    def test_report_tamper(self):
        with self.experiment("gc", stock("gc")) as (_, run):
            for key, value in (("ranking_eligible", 0), ("profile", "ram"), ("baseline", {}),
                               ("content_sha256", "a"), ("profile_sha256", ""), ("build", "")):
                with self.assertRaises(ValueError):
                    validate_report(dict(run, **{key:value}))
            for key, value in (("verified", 1), ("source", " "), ("cpu_percent", 100.0),
                               ("cpu_percent", 125), ("ram_mib", {"mem1":32})):
                with self.assertRaises(ValueError):
                    validate_report(dict(run, effective=dict(run["effective"], **{key:value})))


if __name__ == "__main__":
    unittest.main()
