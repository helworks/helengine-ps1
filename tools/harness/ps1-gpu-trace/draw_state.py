"""Infer Mednafen PSX register values from decoder.py packet completion order.

Start a tracker at cold power and feed every packet, including GP1 controls,
across frames. A snapshot describes submitted commands. The trace cannot
establish FIFO execution order relative to GP1, actual scanout, VRAM contents
or a draw's pixel contribution. In particular a FIFO flush can discard queued
commands, and a GP1 control can interrupt a multiword GP0 packet. Start a new
capture after an external reset or restore. A restore needs a known baseline.
"""

from copy import deepcopy


def _signed11(bits):
    return ((bits & 2047) ^ 1024) - 1024


class Tracker:
    def __init__(self):
        self._reset()

    def _reset(self):
        # Mednafen 1.32.1 src/psx/gpu.cpp SoftReset(), also used by GPU_Power.
        self._state = dict(
            source="inferred_from_submitted_commands",
            tpage=dict(x=0, y=0, abr=0, texture_mode=0, texture_disabled=False),
            texture_disable_allowed=False, dither=False, draw_to_display=False,
            sprite_flip=[False, False], texture_window=dict(mask=[0, 0], offset=[0, 0]),
            clip_min=[0, 0], clip_max=[0, 0], offset=[0, 0],
            mask=dict(force=False, check=False), dma_direction=0, irq_pending=False,
            display=dict(disabled=True, start=[0, 0], range_x=[512, 3072],
                         range_y=[16, 256], mode=0),
        )

    def _page(self, value):
        # SetTPage() uses VRAM coordinates and the raw two-bit texture mode.
        page = self._state["tpage"]
        page.update(x=(value & 15) * 64, y=(value & 16) * 16,
                    abr=(value >> 5) & 3, texture_mode=(value >> 7) & 3)
        if self._state["texture_disable_allowed"]:
            page["texture_disabled"] = bool(value & 0x800)

    def _control(self, op, value):
        state = self._state
        display = state["display"]
        if op == 0:
            self._reset()
        # GP1(01) only flushes the parser/FIFO. The decoder handles aborts.
        elif op == 2:
            state["irq_pending"] = False
        elif op == 3:
            display["disabled"] = bool(value & 1)
        elif op == 4:
            state["dma_direction"] = value & 3
        elif op == 5:
            display["start"] = [value & 0x3fe, (value >> 10) & 511]
        elif op == 6:
            display["range_x"] = [value & 4095, (value >> 12) & 4095]
        elif op == 7:
            display["range_y"] = [value & 1023, (value >> 10) & 1023]
        elif op == 8:
            display["mode"] = value & 255
        elif op == 9:
            state["texture_disable_allowed"] = bool(value & 1)

    def accept(self, packet):
        """Return an independent JSON snapshot for a complete fill or primitive."""
        if packet["status"] != "complete":
            return None
        op, header = packet["opcode"], packet["header"]
        value = header[0]
        if packet["port"] == "gp1":
            self._control(op, value)
            return None
        state = self._state
        if op == 0x1f:
            state["irq_pending"] = True
        elif op == 0xe1:
            self._page(value)
            state.update(dither=bool(value & 512), draw_to_display=bool(value & 1024),
                         sprite_flip=[bool(value & 4096), bool(value & 8192)])
        elif op == 0xe2:
            # Raw 5-bit fields in units of eight texels.
            state["texture_window"] = dict(mask=[value & 31, (value >> 5) & 31],
                                           offset=[(value >> 10) & 31, (value >> 15) & 31])
        elif op in (0xe3, 0xe4):
            key = "clip_min" if op == 0xe3 else "clip_max"
            state[key] = [value & 1023, (value >> 10) & 1023]
        elif op == 0xe5:
            state["offset"] = [_signed11(value), _signed11(value >> 11)]
        elif op == 0xe6:
            state["mask"] = dict(force=bool(value & 1), check=bool(value & 2))
        elif op == 2 or 0x20 <= op < 0x80:
            if 0x20 <= op < 0x40 and op & 4:
                # ProcessFIFO applies vertex 2's TPAGE before polygon dispatch.
                self._page(header[5 if op & 16 else 4] >> 16)
            return deepcopy(state)
        return None
