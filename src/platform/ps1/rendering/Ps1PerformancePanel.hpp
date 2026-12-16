#pragma once

#include "platform/ps1/rendering/Ps1FrameOverlayText.hpp"

namespace helengine::ps1 {

/// Fixed screen-space layout shared by both parities. The 4-bit atlas has one row of
/// 5x7 glyphs, a transparent space, and a 16-word aligned CLUT on the last scanline.
struct Ps1PerformancePanel {
    static constexpr unsigned Width = 104, Height = 37;
    static constexpr unsigned Left = 320 - 13 - Width, Top = 16;
    static constexpr unsigned AtlasWords = 36, AtlasRows = 8;
    static constexpr unsigned Cells = 3 + 3 + 5 + 8 + 15;
    static constexpr char Alphabet[] = "0123456789FPSRAMKIBms|.-> ";
    static_assert((sizeof(Alphabet) - 1) * 5 <= AtlasWords * 4);
    static_assert(AtlasWords >= 15 + 16);
    struct alignas(4) Atlas { std::uint16_t words[AtlasRows][AtlasWords]{}; };

    static constexpr unsigned PaletteOffset(unsigned x) { return (0u - x) & 15u; }

    static constexpr std::uint16_t Color(unsigned rgb) {
        return ((rgb >> 19) & 31) | ((rgb >> 6) & 992) | ((rgb << 7) & 31744);
    }

    /// The caller supplies zeroed upload scratch. No CPU copy survives the upload.
    static void BuildAtlas(Atlas& atlas, unsigned x) {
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
        static_assert(sizeof(glyphs) / sizeof(glyphs[0]) == sizeof(Alphabet) - 2);
        for (unsigned i = 0; i < sizeof(Alphabet) - 2; ++i) {
            const unsigned ink = i >= 10 && i < 16 ? 1 : 2;
            for (unsigned y = 0; y < 7; ++y) {
                for (unsigned bit = 0; bit < 5; ++bit) {
                    const unsigned u = 5 * i + bit;
                    if (glyphs[i][y] & (16u >> bit)) atlas.words[y][u / 4] |= ink << (4 * (u % 4));
                }
            }
        }
        auto* palette = &atlas.words[7][PaletteOffset(x)];
        palette[1] = Color(0x9fc3d1);
        palette[2] = Color(0xffeed3);
    }

    template<class Emit>
    static void Layout(const Ps1FrameOverlayText& text, Emit emit) {
        const auto line = [&](unsigned x, unsigned y, const char* label, unsigned count) {
            for (unsigned n = 0; n < count; ++n) {
                unsigned i = 0;
                while (i < sizeof(Alphabet) - 2 && Alphabet[i] != label[n]) ++i;
                emit(Left + x + n * 6, Top + y, i * 5);
            }
        };
        line(8, 5, "FPS", 3);
        line(8, 15, "RAM", 3);
        line(68, 5, text.fps, sizeof(text.fps) - 1);
        line(50, 15, text.ram, sizeof(text.ram) - 1);
        line(8, 25, text.timing, sizeof(text.timing) - 1);
    }
};

}  // namespace helengine::ps1
