"""Offline candidate-cache tests using GCC's actual dependency resolution and nm."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("ps1_candidates", HERE / "compile-scene-module-candidates.py")
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)


@unittest.skipUnless(shutil.which("g++") and shutil.which("nm"), "GNU tools")
class CandidateCache(unittest.TestCase):
    def setUp(self):
        parent = HERE.parents[1] / "builds/helengine-ps1/candidate-tests"
        parent.mkdir(exist_ok=True, parents=True)
        temp = tempfile.TemporaryDirectory(dir=parent, prefix="cache test ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "objects"
        self.early = self.root / "first"
        self.late = self.root / "second"
        for path in (self.out, self.early, self.late):
            path.mkdir()
        self.source = self.root / "one.cpp"
        self.other = self.root / "two.cpp"
        self.source.write_text('#include "nested.h"\n#if __has_include("opt.h")\n#define BONUS 4\n'
                               '#else\n#define BONUS 0\n#endif\nextern "C" int one() { return VAL+BONUS; }\n')
        self.other.write_text('extern "C" int two(){return 9;}\n')
        (self.late / "nested.h").write_text('#include <value.h>\n')
        self.header = self.late / "value.h"
        self.header.write_text("#define VAL 3\n")
        self.flags = ["-std=c++20", "-O1", "-g", "-I" + str(self.early), "-isystem", str(self.late)]
        self.args = SimpleNamespace(workspace=self.root, output=self.out, path_map=[(self.root, self.root)], jobs=2,
                                    compiler="g++", nm="nm")
        self.units = [dict(sourcePath=str(p)) for p in (self.source, self.other)]
        self.obj = self.out / (driver.candidate_id(self.units[0]) + ".o")
        self.record = self.obj.with_suffix(".cache.json")

    def compile(self, expected):
        with patch.object(driver.subprocess, "run", wraps=subprocess.run) as run:
            units = driver.compile_units(self.units, self.args, self.flags)
        calls = [call.args[0] for call in run.call_args_list if "-c" in call.args[0]]
        self.assertCountEqual([cmd[cmd.index("-c")+1] for cmd in calls], [str(p) for p in expected])
        self.assertEqual([u["definedSymbols"] for u in units], [["one"], ["two"]])
        return units

    def test_warm_and_changed_inputs(self):
        cold = self.compile([self.source, self.other])
        self.assertTrue(self.record.exists())
        self.assertEqual(self.compile([]), cold)
        stamp = self.header.stat().st_mtime_ns
        self.header.write_text("#define VAL 5\n")
        os.utime(self.header, ns=(stamp, stamp))
        self.compile([self.source])
        self.other.write_text('extern "C" int two(){return 8;}\n')
        self.compile([self.other])
        self.flags.append("-DGAIN=2")
        self.compile([self.source, self.other])
        with patch.object(driver, "toolchain_key", return_value="changed-driver"):
            self.compile([self.source, self.other])

    def test_header_shadowing_and_feature_probe(self):
        self.compile([self.source, self.other])
        shadow = self.early / "value.h"
        shadow.write_text("#define VAL 6\n")
        self.compile([self.source])
        shadow.unlink()
        self.compile([self.source])
        opt = self.early / "opt.h"
        opt.touch()
        self.compile([self.source])
        opt.unlink()
        self.compile([self.source])
        self.header.unlink()
        with self.assertRaisesRegex(RuntimeError, "one.cpp"):
            driver.compile_units(self.units, self.args, self.flags)
        self.assertFalse(self.record.exists())
        self.assertFalse(self.obj.exists())

    def test_corruption_and_symbol_failure(self):
        self.compile([self.source, self.other])
        for path in (self.obj, self.record, self.obj.with_suffix(".log")):
            path.write_bytes(b"broken")
            self.compile([self.source])
        self.obj.unlink()
        with patch.object(driver, "symbols", side_effect=subprocess.CalledProcessError(1, "nm")):
            with self.assertRaises(subprocess.CalledProcessError):
                driver.compile_units(self.units[:1], self.args, self.flags)
        self.assertFalse(self.record.exists())
        self.compile([self.source])

    def test_uncertain_inputs_are_never_published(self):
        self.source.write_text('extern "C" const char* one(){return __TIME__;}\n')
        self.compile([self.source, self.other])
        self.assertFalse(self.record.exists())
        self.compile([self.source])
        with patch.object(driver, "toolchain_key", return_value=None):
            self.compile([self.source, self.other])
            self.assertFalse(any(self.out.glob("*.cache.json")))

    def test_changed_input_during_build_fails_closed(self):
        with patch.object(driver, "unit_key", side_effect=["before", "after"]):
            with self.assertRaisesRegex(RuntimeError, "changed during compilation"):
                driver.compile_units(self.units[:1], self.args, self.flags)
        self.assertFalse(self.record.exists())

    def test_warm_groups_and_shared_headers(self):
        for i in range(6):
            path = self.root / f"unit {i}.cpp"
            path.write_text(f'#include "nested.h"\nextern "C" int host{i}(int);\n'
                            f'extern "C" int unit{i}() {{ return host{i}(VAL); }}\n')
            self.units.append(dict(sourcePath=str(path)))
        cold = driver.compile_units(self.units, self.args, self.flags)
        tools = driver.helper.tools
        with patch.object(driver.subprocess, "run", wraps=subprocess.run) as run, \
             patch.object(tools, "digest", wraps=tools.digest) as digest:
            warm = driver.compile_units(self.units, self.args, self.flags)
        self.assertEqual(cold, warm)
        self.assertEqual(len([c for c in digest.call_args_list if c.args[0] == self.header]), 2)
        nm = [c.args[0] for c in run.call_args_list if c.args[0][0] == "nm"]
        self.assertEqual(len(nm), 2)
        for cmd in nm:
            self.assertEqual(cmd[3:], [u["objectPath"] for u in cold])
        self.assertEqual(warm[1]["undefinedSymbols"], [])
        for i, unit in enumerate(warm[2:]):
            self.assertIn(f"host{i}", unit["undefinedSymbols"])
            self.assertEqual(unit["definedSymbols"], [f"unit{i}"])

    def test_shared_content_changed_before_batch_closes(self):
        self.other.write_text('#include "nested.h"\nextern "C" int two(){return VAL;}\n')
        self.compile([self.source, self.other])
        real = driver.read_warm_symbols
        def mutate(units, args):
            real(units, args)
            stamp = self.header.stat().st_mtime_ns
            self.header.write_text("#define VAL 7\n")
            os.utime(self.header, ns=(stamp, stamp))
        with patch.object(driver, "read_warm_symbols", side_effect=mutate):
            with self.assertRaisesRegex(RuntimeError, "Shared input changed"):
                self.compile([])
        self.compile([self.source, self.other])

    def test_group_order_errors_and_failure(self):
        expected = self.compile([self.source, self.other])
        paths = [row["objectPath"] for row in expected]
        original = subprocess.run
        def reordered(command, **kwargs):
            if command[0] == "nm" and len(command) > 4:
                command = command[:3] + list(reversed(command[3:]))
            return original(command, **kwargs)
        with patch.object(driver.subprocess, "run", side_effect=reordered):
            self.assertEqual(driver.symbol_batch("nm", paths, True), [["one"], ["two"]])
        with patch.object(driver.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "nm")):
            with self.assertRaises(subprocess.CalledProcessError):
                driver.symbol_batch("nm", paths, False)


if __name__ == "__main__":
    unittest.main()
