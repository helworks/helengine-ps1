"""Offline guards for the single-threaded runner. No compiler or Docker required."""
import contextlib
import io
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import runner


class Dispatch(unittest.TestCase):
    def setUp(self):
        self.r = runner.Runner.__new__(runner.Runner)
        self.r.explicit = True
        self.r.batch = Mock(return_value=['linked'])
        self.r.modules = {name: SimpleNamespace(main=Mock(return_value=0))
                          for name in runner.STEPS if name != 'make'}
        self.r.times = {}
        self.log = io.StringIO()
        self.out = SimpleNamespace(open=lambda *a, **kw: contextlib.nullcontext(self.log))

    def step(self, name):
        command = ['make', 'all'] if name == 'make' else ['python3', '-B', runner.SCRIPTS/(name+'.py')]
        self.r.dispatch([command], 1, self.out)

    def cycle(self):
        for name in runner.STEPS:
            self.step(name)

    def test_repeat(self):
        self.r.driver = SimpleNamespace(main=self.cycle)
        original = sys.argv
        with patch.object(runner, 'PLAN', SimpleNamespace(read_text=lambda **kw: '{"modules":[],"slots":[]}')):
            for _ in range(2):
                values = self.r.build()
                self.assertEqual(tuple(values)[:-1], runner.STEPS)
                self.assertIs(sys.argv, original)
        self.assertEqual(self.r.batch.call_count, 2)
        self.assertEqual(self.r.batch.call_args.args[0], [['make', 'all', '-r']])
        self.assertEqual(self.log.getvalue().count('check-retail-memory.py'), 2)
        for module in self.r.modules.values():
            self.assertEqual(module.main.call_count, 2)

    def test_failed_memory_blocks_packaging(self):
        self.r.modules['check-retail-memory'].main.side_effect = ValueError('BSS')
        original = sys.argv
        with self.assertRaisesRegex(ValueError, 'BSS'):
            self.cycle()
        self.assertIs(sys.argv, original)
        self.assertNotIn('pack-scene-module-disc', self.log.getvalue())
        self.r.modules['pack-scene-module-disc'].main.assert_not_called()

    def test_make_uses_byte_delta_for_inputs_not_a_hardcoded_object_list(self):
        self.r.unit_delta = (('HarnessState.cpp',False),('HarnessSceneComponent.hpp',True))
        self.cycle()
        self.assertEqual(self.r.batch.call_args.args[0][0], [
            'make','all','-r','--assume-old=/work/generated-core/HarnessState.cpp',
            '--what-if=/work/generated-core/HarnessSceneComponent.hpp'])

    def test_quick_only_changes_flags_for_generated_units_and_resident_link(self):
        self.r.quick = True
        self.r.batch.return_value = ["Makefile:233: update target 'HarnessState.o' due to: HarnessState.cpp"]
        self.cycle()
        argv = self.r.batch.call_args.args[0][0]
        self.assertEqual(argv[:4], ['make','all','-r','--trace'])
        self.assertIn('generated-core/%.o: private CXXFLAGS += -g0 -pipe',argv[4])
        self.assertIn('helengine_ps1.elf: private LDFLAGS += -Wl,--strip-debug',argv[5])
        self.assertEqual(self.r.reasons,self.r.batch.return_value)
        self.r.modules['check-retail-memory'].main.assert_called_once()

    def test_missing_link_or_extra_stage(self):
        self.r.driver = SimpleNamespace(main=lambda: None)
        with patch.object(runner, 'PLAN', SimpleNamespace(read_text=lambda **kw: '{"modules":[],"slots":[]}')):
            with self.assertRaisesRegex(RuntimeError, 'missing replay checks'):
                self.r.build()
        with self.assertRaisesRegex(RuntimeError, 'unexpected command'):
            self.step('check-retail-memory')
        self.cycle()
        with self.assertRaisesRegex(RuntimeError, 'extra command'):
            self.step('make')

    def test_overlays(self):
        for text in ('{"modules":[1],"slots":[]}', '{"modules":[],"slots":[1]}'):
            with patch.object(runner, 'PLAN', SimpleNamespace(read_text=lambda **kw: text)):
                with self.assertRaisesRegex(ValueError, 'empty overlay plan'):
                    self.r.build()
        self.r.batch.assert_not_called()

    def test_malformed_executable(self):
        scripts = Path(__file__).resolve().parents[6]/'builds/helengine-ps1/link-singleA/scripts'
        if not (scripts/'check-retail-memory.py').is_file():
            self.skipTest('saved PS1 scripts absent')
        with patch.object(runner, 'SCRIPTS', scripts):
            memory = runner.load('check-retail-memory')
            with self.assertRaises(ValueError):
                runner.invoke(memory, [str(scripts/'check-retail-memory.py'), '--elf', __file__, '--exe', __file__])


if __name__ == '__main__':
    unittest.main()
