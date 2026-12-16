"""Offline PS1 job scheduling and native tool equivalence. No product or SDK writes."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
OUTPUT = HERE.parents[1] / "builds/helengine-ps1"


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


driver = load("build-scene-modules")
candidates = load("compile-scene-module-candidates")
kernel = driver.helper


class Parallel(unittest.TestCase):
    def setUp(self):
        base = OUTPUT / "parallel-tests"
        base.mkdir(exist_ok=True, parents=True)
        tmp = tempfile.TemporaryDirectory(dir=base, prefix="parallel-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.files = []
        for i in range(6):
            source = self.root / f"s{i}.cpp"
            source.write_text(f'extern "C" int host(int); extern "C" int f{i}() {{ return host({i}); }}\n')
            self.files.append(str(source))
        self.args = SimpleNamespace(compiler="g++", nm="nm", workspace=self.root, path_map=[(self.root,self.root)],
                                    output=self.root, configuration="Release", cpu_profile=False, sdk_defines="")
        self.log = self.root / "commands.log"

    def test_quota(self):
        with patch.object(os, "sched_getaffinity", return_value={2, 3, 5}, create=True):
            self.assertEqual(kernel.job_budget(8, self.root), 3)
            (self.root / "cpu.max").write_text("250000 100000\n")
            self.assertEqual(kernel.job_budget(4, self.root), 2)
            self.assertEqual(kernel.job_budget(1, self.root), 1)
            cpu = self.root / "cpu"
            cpu.mkdir()
            (cpu / "cpu.cfs_quota_us").write_text("50000")
            (cpu / "cpu.cfs_period_us").write_text("100000")
            self.assertEqual(kernel.job_budget(4, self.root), 1)
            with self.assertRaises(ValueError):
                kernel.job_budget(0, self.root)

    def test_overlap_order_and_failure(self):
        for jobs in (1, 3):
            barrier = threading.Barrier(jobs, timeout=5)
            started = []
            def worker(i):
                started.append(i)
                barrier.wait()
                time.sleep((3-i%3)*.005)
                return i
            self.assertEqual(kernel.ordered_jobs(range(6), jobs, worker), list(range(6)))
            started.clear()
            def fail(i):
                raise ValueError(str(worker(i)))
            with self.assertRaisesRegex(ValueError, "^0$"):
                kernel.ordered_jobs(range(40), jobs, fail)
            self.assertEqual(sorted(started), list(range(jobs)))

    def test_collision(self):
        with kernel.exclusive_outputs(self.root):
            with self.assertRaises(RuntimeError):
                with kernel.exclusive_outputs(self.root):
                    self.fail("concurrent output owner")
        with kernel.exclusive_outputs(self.root):
            pass
        self.args.jobs = 3
        unit = dict(sourcePath=self.files[0])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            candidates.compile_units([unit, unit], self.args, [])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            driver.compile_overlays(self.modules()*2, self.root, [], 3, self.log)
        self.assertFalse(self.log.exists())

    def modules(self):
        return [dict(moduleId=name, sourcePaths=self.files[start:start+3], registrationSourcePath=self.files[-1])
                for name, start in (("A", 0), ("B", 2))]

    def build(self, jobs):
        self.args.jobs = jobs
        self.log.write_text("")
        modules = self.modules()
        definitions, imports = driver.compile_overlays(modules, self.root, ["-O1"], jobs, self.log, "g++", "nm")
        self.assertIn("host", imports)
        self.assertIn("f2", definitions["A"] & definitions["B"])
        self.assertEqual(len(set(modules[0]["objects"] + modules[1]["objects"])), 8)
        units = candidates.compile_units([dict(sourcePath=f) for f in self.files], self.args, ["-O1"])
        self.assertEqual([u["sourcePath"] for u in units], self.files)
        root = self.root / "native-kernel"
        root.mkdir(exist_ok=True)
        (root / "metadata").mkdir(exist_ok=True)
        (root / "metadata/ps1_scene_module_metadata.hpp").write_text("// fixture")
        entries = [dict(sourcePath=f, objectPath=f+".o", commandArguments=["g++", "-MMD", "-MF", f+".d",
                          "-O1", "-c", f, "-o", f+".o"]) for f in self.files]
        with patch.object(kernel, "prepare_native_commands", return_value=(root, self.root, self.log, root, entries)):
            native = kernel.compile_native_kernel(self.args, self.root, HERE.parent)
        self.assertEqual([u["sourcePath"] for u in native["nativeUnits"]], self.files)
        self.assertEqual(native, json.loads((root / "native-symbols.json").read_bytes()))
        hashes = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in self.root.iterdir()
                  if f.suffix in (".o", ".d", ".log")}
        return modules, definitions, imports, units, native, hashes

    @unittest.skipUnless(shutil.which("g++") and shutil.which("nm"), "GNU tools")
    def test_equivalent_native_outputs(self):
        serial = self.build(1)
        self.assertEqual(self.build(3), serial)

    @unittest.skipUnless(shutil.which("g++") and shutil.which("nm"), "GNU tools")
    def test_compiler_failure(self):
        Path(self.files[1]).write_text("#error broken_source")
        for jobs in (1, 3):
            self.args.jobs = jobs
            self.log.write_text("")
            with self.assertRaises(RuntimeError):
                driver.compile_overlays(self.modules(), self.root, [], jobs, self.log, "g++", "nm")
            self.assertIn("broken_source", self.log.read_text())
            self.assertNotIn('["nm"', self.log.read_text())
            with self.assertRaisesRegex(RuntimeError, "s1.cpp"):
                candidates.compile_units([dict(sourcePath=f) for f in self.files], self.args, [])
            source = self.files[1]
            root = self.root / "native-kernel"
            root.mkdir(exist_ok=True)
            manifest = root / "native-symbols.json"
            manifest.write_text("stale")
            entry = dict(sourcePath=source, objectPath=source+".o",
                         commandArguments=["g++", "-c", source, "-o", source+".o"])
            with patch.object(kernel, "prepare_native_commands", return_value=(root, self.root, self.log, root, [entry])):
                with self.assertRaises(RuntimeError):
                    kernel.compile_native_kernel(self.args, self.root, HERE.parent)
            self.assertFalse(manifest.exists())

    def test_resident_make(self):
        make = shutil.which("make") or shutil.which("mingw32-make")
        if not make:
            self.skipTest("GNU make")
        (self.root / "Makefile").write_text("all: sdk one two\n\t@echo $(PS1_MODULE_IMPORT_FLAGS)\n"
            "sdk:\n\t+$(MAKE) -f SDK.mk\none two:\n\t@echo $@\n")
        sdk = self.root / "SDK.mk"
        for jobs in (1, 3):
            self.args.jobs = jobs
            args = driver.resident_command(self.args, {"z", "a"})
            self.assertEqual(args[1], "-j" + str(jobs))
            args[0] = make
            sdk.write_text("all:\n\t@echo SDK-ok\n")
            output = subprocess.run(args, cwd=self.root, capture_output=True, text=True, timeout=15)
            self.assertEqual(0, output.returncode, output.stderr)
            self.assertIn("SDK-ok", output.stdout)
            self.assertIn("-Wl,-u,a -Wl,-u,z", output.stdout)
            self.assertNotIn("jobserver unavailable", output.stderr)
            sdk.write_text("all:\n\t$(error bad-sdk)\n")
            with self.assertRaises(RuntimeError):
                kernel.command_batch([args], 1, self.log, self.root)
            self.assertIn("bad-sdk", self.log.read_text())


if __name__ == "__main__":
    unittest.main()
