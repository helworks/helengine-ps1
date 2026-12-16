import unittest

from prepare import MENU, PROJECT, field, route


class MenuRoute(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = (PROJECT / MENU).read_bytes()

    def test_route(self):
        menu = route(self.original)
        self.assertEqual(len(self.original) - len(menu), 2)
        self.assertEqual(menu.count(field(b'Text', b'Code Iteration')), 6)
        self.assertEqual(menu.count(field(b'TargetId', b'harness-code')), 1)
        self.assertNotIn(b'video_playback', menu)
        self.assertLess(menu.index(b'scene-code-iteration'), menu.index(b'scene-cube-test'))

    def test_refuse_drift_and_second_application(self):
        for data in (self.original[:-1], route(self.original), b''):
            with self.assertRaises(ValueError):
                route(data)


if __name__ == '__main__':
    unittest.main()
