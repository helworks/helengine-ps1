"""Run the native-kernel cache with a synthetic Make plan, real GNU tools and isolated outputs."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("kernel", HERE / "scene_module_native_kernel.py")
kernel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kernel)


@unittest.skipUnless(shutil.which("g++") and shutil.which("nm"), "GNU tools")
class KernelCache(unittest.TestCase):
    def setUp(self):
        parent = HERE.parents[1] / "builds/helengine-ps1/native-kernel-tests"
        parent.mkdir(exist_ok=True, parents=True)
        temp = tempfile.TemporaryDirectory(dir=parent, prefix="cache test ")
        self.addCleanup(temp.cleanup)
        output = Path(temp.name)
        self.args = SimpleNamespace(output=output, jobs=2, compiler="g++", nm="nm")
        self.root = output / "native-kernel"
        self.work = self.root / "inputs"
        self.objects = self.root / "objects"
        self.log = self.root / "probe.log"
        self.manifest = self.root / "native-symbols.json"
        for directory in (self.objects, self.work / "src", self.work / "early",
                          self.work / "sdk", self.work / "metadata"):
            directory.mkdir(parents=True)
        (self.work / "metadata/ps1_scene_module_metadata.hpp").write_text("// fixture")
        self.source = self.work / "src/a.cpp"
        self.other = self.work / "src/b.cpp"
        self.source.write_text('#include "nested.h"\n#if __has_include("opt.h")\n#define INC 2\n'
                               '#else\n#define INC 3\n#endif\nextern "C" int host(int);\n'
                               'extern "C" int a() { return host(VAL+INC); }\n')
        self.other.write_text('extern "C" int b() { return 1; }\n')
        (self.work / "sdk/nested.h").write_text("#include <value.h>\n")
        self.header = self.work / "sdk/value.h"
        self.header.write_text("#define VAL 4\n")
        self.entries = []
        for source in (self.source, self.other):
            obj = self.objects / (source.stem + ".o")
            args = ["g++", "-std=c++20", "-fno-rtti", "-g", "-Iearly", "-isystem", "sdk",
                    "-MMD", "-MP", "-MT", str(obj), "-MF", str(obj.with_suffix(".d")),
                    "-c", "-o", str(obj), str(source)]
            self.entries.append(dict(sourcePath=str(source), objectPath=str(obj), commandArguments=args))
        self.files = kernel.kernel_files(self.entries[0])
        prepared = (self.root, self.work, self.log, self.work, self.entries)
        patcher = patch.object(kernel, "prepare_native_commands", return_value=prepared)
        patcher.start()
        self.addCleanup(patcher.stop)

    def build(self, *expected):
        with patch.object(kernel.subprocess, "run", wraps=subprocess.run) as calls:
            result = kernel.compile_native_kernel(self.args, self.work, HERE.parent)
        commands = [call.args[0] for call in calls.call_args_list]
        self.assertCountEqual([Path(cmd[-1]) for cmd in commands if "-c" in cmd], expected)
        self.assertEqual(sum(cmd[0] == "nm" for cmd in commands), 2)
        self.assertEqual(result, json.loads(self.manifest.read_bytes()))
        return result

    def test_warm_and_cold(self):
        self.args.jobs = 1
        cold = self.build(self.source, self.other)
        self.assertIn("host", cold["residentNativeImportSymbols"])
        before = [f.stat().st_mtime_ns for f in self.files]
        self.args.jobs = 3
        self.assertEqual(cold, self.build())
        self.assertEqual(before, [f.stat().st_mtime_ns for f in self.files])
        self.header.touch()
        self.build()
        stamp = self.header.stat().st_mtime_ns
        self.header.write_text("#define VAL 9\n")
        os.utime(self.header, ns=(stamp, stamp))
        self.build(self.source)
        self.other.write_text('extern "C" int b() { return 2; }\n')
        self.build(self.other)
        self.entries[0]["commandArguments"].insert(1, "-DNEW=1")
        self.build(self.source)
        with patch.object(kernel.tools, "toolchain_key", return_value="new-compiler"):
            self.build(self.source, self.other)

    def test_shadowing_and_optional_headers(self):
        self.build(self.source, self.other)
        for name in ("value.h", "opt.h"):
            shadow = self.work / "early" / name
            shadow.write_text("#define VAL 7\n")
            self.build(self.source)
            shadow.unlink()
            self.build(self.source)

    def test_corrupt_and_failed_scan(self):
        self.build(self.source, self.other)
        for path in self.files:
            path.write_bytes(b"corrupt")
            self.build(self.source)
        self.args.nm = "missing-tool-for-cache-test"
        self.files[0].unlink()
        with self.assertRaises(OSError):
            self.build()
        self.assertFalse(self.manifest.exists())
        self.assertFalse(self.files[2].exists())

    def test_rejected_inputs(self):
        self.build(self.source, self.other)
        self.source.write_text('extern "C" const char* a(){return __TIME__;}\n')
        self.build(self.source)
        self.assertFalse(self.files[2].exists())
        self.build(self.source)
        self.source.write_text('#error invalid\n')
        with self.assertRaises(RuntimeError):
            self.build()
        self.assertFalse(self.manifest.exists())
        self.assertFalse(self.files[2].exists())

    def test_changed_during_compile(self):
        self.args.jobs = 1
        with patch.object(kernel, "kernel_key", side_effect=["before", "other", "after"]):
            with self.assertRaisesRegex(RuntimeError, "inputs changed"):
                self.build()
        self.assertFalse(self.manifest.exists())
        self.assertFalse(self.files[2].exists())


if __name__ == "__main__":
    unittest.main()
