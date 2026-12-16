"""Host-only tests. The caller supplies a dedicated, unexpired storage lease."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import unittest

import patch_mednafen as patch


class Coherence(unittest.TestCase):
    def test_contract(self):
        raw = (patch.HERE.parents[1] / "symbols/targets.json").read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         "b67ba98ee3ece64e528670978ad49edd38b7123059bdf95d2f74bf33fef28e18")
        targets = json.loads(raw)
        h = (patch.HERE / "helworks_r5.h").read_text()
        for variant in ("A","B"):
            point = targets["targets"][variant]
            self.assertIn(point["functionSha256"],patch.METHOD)
            self.assertIn(targets["builds"][variant]["disc"],h)
            self.assertEqual(point["entry"],0x8004b81c)
            self.assertEqual(point["site"],0x8004b858)
            self.assertEqual(point["opcode"],0x00029040 if variant=="A" else 0x00029080)
        self.assertEqual(targets["symbols"]["presentCodeBytes"],840)
        offset = targets["media"]["functionOffsetInDisc"]
        self.assertEqual([0x8004b81c + index - offset for index in targets["media"]["changedDiscBytes"]],
                         [0x8004b858,0x8004b8f8])
        for operation in ("PokeMem","ReadInstruction(","ActiveStateReplaced =","SetRegister("):
            self.assertNotIn(operation,patch.METHOD)

    def test_coherence(self):
        root = Path(os.environ["PS1_CACHE_LEASE"]).resolve(strict=True)
        self.assertTrue(root.is_dir() and not patch.HERE.is_relative_to(root))
        environment = {**os.environ, "TEMP":str(root), "TMP":str(root), "TMPDIR":str(root)}
        (root / "r5_method.inc").write_text(patch.METHOD,encoding="utf8")
        program = root / "cache-tests.exe"
        subprocess.run(["g++","-std=c++17","-Wall","-Wextra","-Werror","-Wshadow","-O2","-pthread",
                        "-I",str(root),str(patch.HERE/"test_coherence.cpp"),"-o",str(program)],
                       env=environment,check=True,timeout=60)
        subprocess.run([str(program)],check=True,timeout=10,env=environment)

    @unittest.skipUnless(os.environ.get("PS1_READONLY_SOURCE"),"pinned source copy not provided")
    def test_diff(self):
        root = Path(os.environ["PS1_READONLY_SOURCE"]).resolve(strict=True)
        diff = patch.generate(root)
        self.assertEqual(diff.count("+++ b/"),3)
        self.assertNotIn("ICache_Bulk",diff)
        self.assertNotIn("PokeMem",diff)
        subprocess.run(["git","apply","--check","--whitespace=error","-"],input=diff.encode(),
                       cwd=root,check=True,timeout=10)


if __name__ == "__main__":
    unittest.main()
