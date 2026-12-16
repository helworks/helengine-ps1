#pragma once

namespace helengine::ps1 {

/// Retain a presented Ps1Video frame across flips without a readback or another
/// texture. Call Mirror after the final list has been displayed. With PSYQo's
/// deferred chains this is two flips after submission. Do not submit clears
/// while retaining the frame. The regular flip selects the drawing offset.
class Ps1FrozenFrame final {
public:
    template<class Gpu>
    static void Mirror(Gpu& gpu) {
        gpu.waitChainIdle();
        const unsigned back = (gpu.getParity() & 1u) << 24;
        gpu.waitReady();
        gpu.sendRaw(0x80000000u);     // GP0(80h) VRAM to VRAM
        gpu.sendRaw(back ^ (1u << 24));
        gpu.sendRaw(back);
        gpu.sendRaw(320u | (240u << 16));
    }

    /// Fill just the requested rectangle of the back buffer. Use the same
    /// coordinates and 0xRRGGBB convention as Ps1UiBatch. Call on both parities
    /// to make a change persist. Empty rectangles are intentionally ignored.
    template<class Gpu>
    static bool Fill(Gpu& gpu, unsigned x, unsigned y, unsigned w, unsigned h, unsigned rgb) {
        if (x > 320 || y > 240 || w > 320 - x || h > 240 - y) return false;
        if (!w || !h) return true;
        gpu.waitReady();
        gpu.sendRaw(0x60000000u | ((rgb & 255u) << 16) | (rgb & 0xff00u) | ((rgb >> 16) & 255u));
        gpu.sendRaw(x | (y << 16));
        gpu.sendRaw(w | (h << 16));
        return true;
    }
};

} // namespace helengine::ps1
