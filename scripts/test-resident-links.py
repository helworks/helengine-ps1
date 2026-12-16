"""Exercise resident pass selection and publication gates without invoking a compiler."""
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("driver", HERE / "build-scene-modules.py")
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)


class ResidentLinks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=HERE.parents[1] / "builds/helengine-ps1")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.task = self.root / "scene-modules"
        self.pending = self.task / "build-out"
        self.core = self.root / "generated-core"
        (self.core / "runtime").mkdir(parents=True)
        for name in ("helcpp_config.hpp", "runtime/feature_config.hpp", "register.cpp"):
            (self.core / name).write_bytes(b"")
        (self.root / "toolchain.lock.json").write_bytes(b"{}")
        self.args = SimpleNamespace(configuration="Release", cpu_profile=False, jobs=2,
                                    sdk_defines="", runtime_heap_reserve_bytes=65536, plan=self.root / "plan.json")
        self.calls = []
        self.bss = 0x80040014
        self.heap_delta = 0

    def commands(self, commands, jobs, log):
        command, = commands
        self.calls.append(command)
        if command[0] == "make":
            for suffix in ("elf", "ps-exe", "map"):
                (self.pending / ("helengine_ps1." + suffix)).write_bytes(bytes(4096))
        if any(str(item).endswith("pack-scene-module-disc.py") for item in command):
            for suffix in ("bin", "cue", "json"):
                (self.pending / ("helengine_ps1." + suffix)).write_bytes(b"disc")
        return [""]

    def read_symbols(self, nm, elf):
        if elf.name.startswith("MOD"):
            return {"__module_start": 0, "__module_end": 24, "__module_load_end": 16}
        arenas = (self.task / "arenas.ld").read_text()
        boundary = 0x80041000 if "SECTIONS" in arenas else self.bss
        return {"__bss_end": boundary, "__heap_base": boundary, "__heap_start": boundary + self.heap_delta}

    def run_plan(self, overlay=False):
        modules = []
        if overlay:
            modules.append(dict(moduleId="demo", slot=0, dependencyModuleIds=[], importSymbols=[],
                                registrationSourcePath=str(self.core / "register.cpp"), sourcePaths=[]))
        plan = dict(schemaVersion=1, generatedCoreRoot=str(self.core), residentSources=[], modules=modules,
                    slots=[dict(index=0)] if overlay else [], maximumSceneCacheByteLength=4096,
                    assets=[], scenes=[dict(assetPaths=[], requiredCodeModuleIds=["demo"] if overlay else [])],
                    numericPolicy="real-v1-s32-a32")
        self.args.plan.write_text(json.dumps(plan))
        packer = SimpleNamespace(require_numeric_config=lambda *args: None, read_symbols=self.read_symbols,
                                 package=lambda *args: {})
        with patch.object(driver.helper, "command_batch", self.commands), \
             patch.object(driver, "compile_overlays", return_value=({"demo": set()}, set())), \
             patch.object(driver.importlib.util, "module_from_spec", return_value=packer), \
             patch.object(driver.importlib.util, "spec_from_file_location",
                          return_value=SimpleNamespace(loader=SimpleNamespace(exec_module=lambda m: None))):
            if overlay:
                plan["modules"][0]["objects"] = []
                self.args.plan.write_text(json.dumps(plan))
            driver.build(self.args, self.root)

    def check_passes(self, expected):
        self.assertEqual(sum(command[0] == "make" for command in self.calls), len(expected))
        self.assertEqual(["--module-receipts" in cmd for cmd in self.calls
                          if any(str(arg).endswith("write-scene-module-metadata.py") for arg in cmd)], expected)
        self.assertIn("check-retail-memory.py", str(self.calls[-2]))
        self.assertEqual(len(list((self.root / "out").iterdir())), 7)

    def test_no_overlay_links_final_metadata_once(self):
        self.run_plan()
        self.check_passes([True])
        self.assertEqual((self.task / "arenas.ld").read_text(), driver.NO_ARENAS)

    def test_overlay_keeps_measurement_and_digest_links(self):
        self.run_plan(overlay=True)
        self.check_passes([False, False, True])

    def test_invalid_heap_still_blocks_publication(self):
        self.heap_delta = 4
        with self.assertRaisesRegex(ValueError, "heap/BSS"):
            self.run_plan()
        self.assertFalse((self.root / "out").exists())

    def test_retail_gate_still_blocks_publication(self):
        self.bss = 0x801efff0
        with self.assertRaisesRegex(ValueError, "exceed retail RAM"):
            self.run_plan()
        self.assertFalse((self.root / "out").exists())


if __name__ == "__main__":
    unittest.main()
