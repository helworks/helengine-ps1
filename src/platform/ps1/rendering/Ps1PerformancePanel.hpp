#pragma once

#include "platform/ps1/rendering/Ps1FrameOverlayText.hpp"

namespace helengine::ps1 {

/** A cached GP0 image upload, chained after the last camera. No atlas or texture-page reservation. */
struct Ps1PerformancePanel {
    static constexpr unsigned Width = 104, Height = 37;
    static constexpr unsigned Left = 320 - 13 - Width, Top = 16;
    static constexpr unsigned Words = 3 + Width * Height / 2;
    static constexpr unsigned Padding = (16 - Words % 16) % 16;

    std::uint32_t command = 0xa0000000;
    std::uint32_t destination = 0;
    std::uint32_t extent = Width | (Height << 16);
    std::uint16_t pixels[Height][Width]{};
    // PSYQo oversized DMA packets require a multiple of 16 words. GP0 zero is NOP.
    std::uint32_t nop[Padding]{};

    static constexpr std::uint16_t Color(unsigned rgb) {
        return ((rgb >> 19) & 31) | ((rgb >> 6) & 992) | ((rgb << 7) & 31744);
    }

    /** Each row is a five-bit mask, high bit on the left. Only the panel alphabet is needed. */
    static const std::uint8_t* Glyph(char value) {
        static constexpr std::uint8_t glyphs[][7] = {
            {14,17,19,21,25,17,14}, {4,12,4,4,4,4,14}, {14,17,1,2,4,8,31},
            {30,1,1,14,1,1,30}, {2,6,10,18,31,2,2}, {31,16,16,30,1,1,30},
            {14,16,16,30,17,17,14}, {31,1,2,4,8,8,8}, {14,17,17,14,17,17,14},
            {14,17,17,15,1,1,14},
            {31,16,16,30,16,16,16}, {30,17,17,30,16,16,16}, {15,16,16,14,1,1,30},
            {30,17,17,30,20,18,17}, {14,17,17,31,17,17,17}, {17,27,21,21,17,17,17},
            {17,18,20,24,20,18,17}, {14,4,4,4,4,4,14}, {30,17,17,30,17,17,30},
            {0,0,26,21,21,21,21}, {0,0,15,16,14,1,30}, {4,4,4,4,4,4,4},
            {0,0,0,0,0,6,6}, {0,0,0,14,0,0,0}, {0,16,8,4,8,16,0}
        };
        constexpr char alphabet[] = "0123456789FPSRAMKIBms|.->";
        static_assert(sizeof(glyphs) / sizeof(glyphs[0]) == sizeof(alphabet) - 1);
        for (unsigned i = 0; alphabet[i]; ++i) if (alphabet[i] == value) return glyphs[i];
        return nullptr;
    }

    void Label(unsigned x, unsigned y, const char* text, std::uint16_t color) {
        for (; *text; ++text, x += 6) {
            const auto* glyph = Glyph(*text);
            if (!glyph) continue;
            for (unsigned row = 0; row < 7; ++row)
                for (unsigned bit = 0; bit < 5; ++bit)
                    if (glyph[row] & (16u >> bit)) pixels[y + row][x + bit] = color;
        }
    }

    /** Only rebuild the packet for the idle parity, once per sample. */
    void Paint(const Ps1FrameOverlayText& text, unsigned bufferY) {
        destination = Left | ((Top + bufferY) << 16);
        for (auto& row : pixels) {
            row[0] = row[1] = Color(0x88c6ce);
            for (unsigned x = 2; x < Width; ++x) row[x] = Color(0x10171e);
        }
        const auto label = Color(0x9fc3d1), value = Color(0xffeed3);
        Label(8, 5, "FPS", label);
        Label(8, 15, "RAM", label);
        Label(68, 5, text.fps, value);
        Label(50, 15, text.ram, value);
        Label(8, 25, text.timing, value);
    }
};

static_assert(sizeof(Ps1PerformancePanel) % 64 == 0);

}  // namespace helengine::ps1
