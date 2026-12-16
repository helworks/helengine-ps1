"""Verify that unsupported PS1 captures stop before creating a runtime archive."""
import io
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from build_profile import SCRIPTS, add_file, profile_path, select_inputs, sha
from storage_paths import leased_root


def manifest():
    source = ['Makefile', 'toolchain.lock.json', 'src/runtime.cpp', 'linker/retail-memory.ld',
              'third_party/nugget/Makefile', 'scripts/test-aux.py', *['scripts/'+s for s in SCRIPTS]]
    return dict(configuration='Release', scene_modules=True,
                scene_module_validation=dict(passed=True, slots=[], sceneCount=1, heapCeiling=0x801f0000, externalHvid={'files':[]}),
                source_inputs=[dict(path=n,sha256=sha(n.encode())) for n in source],
                copied_inputs=[dict(path='scene-modules/partition-plan.json',sha256='a')])


class Capture(unittest.TestCase):
    def test_excludes_test_helpers(self):
        sources, copied = select_inputs(manifest())
        self.assertNotIn('scripts/test-aux.py', sources)
        self.assertIn('src/runtime.cpp', sources)
        self.assertIn('scene-modules/partition-plan.json', copied)

    def test_refuses_unhandled_profiles(self):
        for changes in ({'cpu_profile':True}, {'scene_modules':False}, {'hvid_root':'other'},
                        {'ram_mib':8}, {'configuration':'Debug'}, {'external_hvid':{'files':['test']}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                select_inputs(dict(manifest(), **changes))
        for changes in ({'passed':False}, {'sceneCount':2}, {'slots':[1]}, {'ramMiB':8},
                        {'heapCeiling':0x807f0000}, {'externalHvid':{'files':['test']}}):
            m = manifest()
            m['scene_module_validation'].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                select_inputs(m)

    def test_unexpected_attachments(self):
        for path in ('../other', 'authored-content/a.HVID', 'hvid-input/raw', 'C:/escape', 'a\\b'):
            m = manifest()
            m['copied_inputs'].append(dict(path=path,sha256='b'))
            with self.subTest(path=path), self.assertRaises(ValueError):
                select_inputs(m)

    def test_profile_names_stay_local(self):
        for bad in ('', '.', '..', '../escape', 'a/b', 'D:/drive', 'c\\d'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                profile_path(bad)

    def test_checks_bytes_before_archiving(self):
        with tempfile.TemporaryDirectory(dir=leased_root()) as folder:
            root = Path(folder)
            path = root/'file'
            path.write_bytes(b'first')
            with tarfile.open(fileobj=io.BytesIO(),mode='w') as tar:
                add_file(tar,root,'file','work/file',sha(b'first'))
                path.write_bytes(b'other')
                with self.assertRaisesRegex(ValueError, 'changed'):
                    add_file(tar,root,'file','work/changed',sha(b'first'))
                self.assertEqual(tar.getnames(),['work/file'])

    def test_no_implicit_storage(self):
        with patch.dict(os.environ, {'HELWORKS_SWEET_TEMP':''}), self.assertRaises(ValueError):
            leased_root()


if __name__ == '__main__':
    unittest.main()
