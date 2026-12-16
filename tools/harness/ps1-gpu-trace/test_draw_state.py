"""Synthetic PSX packet tests. All records stay in memory."""

import io
import json
import unittest

from decoder import decode
from draw_state import Tracker


def packet(word, *tail, port="gp0", status="complete"):
    return dict(port=port, opcode=word >> 24, header=[word, *tail], status=status)


class DrawStateTests(unittest.TestCase):
    def setUp(self):
        self.accept = Tracker().accept

    def control(self, word):
        self.assertIsNone(self.accept(packet(word, port="gp1")))

    def draw(self):
        return self.accept(packet(0x68000000, 0))

    def test_environment_and_signed_edges(self):
        for word in (0xe10037ff, 0xe2000000 | 3 | 5 << 5 | 7 << 10 | 9 << 15,
                     0xe3000000 | 20 | 30 << 10, 0xe4ffffff,
                     0xe5000000 | 1024 | 1023 << 11, 0xe6000003):
            self.assertIsNone(self.accept(packet(word)))
        s = self.draw()
        self.assertEqual(s, json.loads(json.dumps(s)))
        self.assertEqual(s["source"], "inferred_from_submitted_commands")
        self.assertEqual(s["texture_window"], dict(mask=[3, 5], offset=[7, 9]))
        self.assertEqual(s["clip_min"], [20, 30])
        self.assertEqual(s["clip_max"], [1023, 1023])
        self.assertEqual(s["offset"], [-1024, 1023])
        self.assertEqual(s["mask"], dict(force=True, check=True))
        self.assertEqual(s["sprite_flip"], [True, True])
        self.assertTrue(s["draw_to_display"] and s["dither"])
        self.assertEqual(s["tpage"], dict(x=960, y=256, abr=3, texture_mode=3,
                                         texture_disabled=False))

    def test_display_control_and_resets(self):
        initial = self.draw()
        self.assertEqual(initial["display"], dict(disabled=True, start=[0, 0],
                                                  range_x=[512, 3072], range_y=[16, 256], mode=0))
        self.accept(packet(0x1f000000))
        for word in (0x03000000, 0x04000006, 0x05ffffff, 0x06abc123,
                     0x07000000 | 19 | 610 << 10, 0x0800ffa5, 0x09000001, 0x01000000):
            self.control(word)
        before_ack = self.draw()
        self.assertTrue(before_ack["irq_pending"])
        self.assertTrue(before_ack["texture_disable_allowed"])
        self.assertEqual(before_ack["dma_direction"], 2)
        self.assertEqual(before_ack["display"], dict(disabled=False, start=[1022, 511],
                                                     range_x=[0x123, 0xabc], range_y=[19, 610], mode=165))
        self.control(0x02000000)
        self.assertFalse(self.draw()["irq_pending"])
        self.control(0)
        self.assertEqual(initial, self.draw())
        self.assertTrue(before_ack["irq_pending"])
        self.assertEqual(before_ack["display"]["mode"], 165)

    def test_textured_polygons_and_gate(self):
        self.accept(packet(0xe1003e00))
        old = self.draw()
        self.assertFalse(old["tpage"]["texture_disabled"])
        self.control(0x09000001)
        flat = self.accept(packet(0x24000000, 0, 0, 0, 0x08b20000, 0, 0))
        self.assertEqual(flat["tpage"], dict(x=128, y=256, abr=1, texture_mode=1,
                                            texture_disabled=True))
        self.assertEqual(self.draw(), flat)
        self.control(0x09000000)
        shaded = self.accept(packet(0x3c000000, 0, 0, 0, 0, 0x01410000, *([0] * 6)))
        self.assertEqual(shaded["tpage"], dict(x=64, y=0, abr=2, texture_mode=2,
                                              texture_disabled=True))
        for key in ("dither", "draw_to_display", "sprite_flip"):
            self.assertEqual(old[key], shaded[key])
        self.assertEqual(flat["tpage"]["x"], 128)
        self.assertEqual(old["tpage"]["x"], 0)
        shaded["display"]["start"][0] = 123
        self.assertEqual(self.draw()["display"]["start"][0], 0)
        self.control(0x09000001)
        self.accept(packet(0xe1000000))
        self.assertFalse(self.draw()["tpage"]["texture_disabled"])

    def test_incomplete_and_transfers(self):
        original = self.draw()
        for status in ("aborted", "incomplete"):
            self.assertIsNone(self.accept(packet(0x24000000, status=status)))
            self.assertIsNone(self.accept(packet(0xe100003f, status=status)))
        for op in (0x80, 0xa0, 0xc0):
            self.assertIsNone(self.accept(packet(op << 24, 0, 0)))
        self.assertEqual(self.draw(), original)

    def test_decoder_control_during_packet_and_frame_change(self):
        words = [(0, 0xe50007ff), (0, 0x24000000), (1, 0x01000000),
                 (0, 0x02000000), (1, 0x03000000), (0, 0), (0, 0),
                 (0, 0x40000000), (0, 0), (0, 0),
                 (0, 0x48000000), (0, 0), (0, 0), (0, 0x50005000)]
        rows = [dict(type="header", schema="helworks.ps1.gpu.v1", run_id="a"*32,
                     content_sha256="b"*64, profile=None, limit=100)]
        rows.extend(dict(type="word", seq=i, frame=1 + int(i >= 5), source="cpu",
                         port=f"gp{port}", word=w, timestamp=i, accepted=True)
                    for i, (port, w) in enumerate(words))
        rows.append(dict(type="end", frames=2, seen=len(words), written=len(words), dropped=0))
        stream = io.BytesIO("".join(json.dumps(r) + "\n" for r in rows).encode())
        states = []
        result = decode(stream, on_packet=lambda p: states.append(self.accept(p)))
        self.assertEqual(result["aborted"], 1)
        self.assertEqual(result["crossFrame"], 1)
        draws = [s for s in states if s is not None]
        self.assertEqual(len(draws), 3)
        for draw in draws:
            self.assertEqual(draw["offset"], [-1, 0])
            self.assertFalse(draw["display"]["disabled"])


if __name__ == "__main__":
    unittest.main()
