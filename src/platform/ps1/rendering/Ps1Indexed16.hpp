#pragma once

#include <cstdint>

namespace helengine::ps1 {

// One strip of little-endian 16-bit texels. The 16-bit count is followed by
// that many palette entries and one index per pixel. A zero count means raw
// pixels. Keep the STP bit and the transparent zero word intact.
class Ps1Indexed16 final {
  public:
    static constexpr unsigned MaxPixels = 4096;

    // The source and destination must be disjoint. Only advance the cursor
    // after a complete page. Treat the output as undefined on failure.
    static bool Decode(const std::uint8_t*& src, unsigned& remaining,
                       std::uint16_t* dst, unsigned pixels) {
        if (!src || !dst || !pixels || pixels > MaxPixels || remaining < 2) return false;
        const unsigned colors = Read16(src);
        if (colors > 256) return false;
        const unsigned bytes = 2 + (colors ? 2 * colors + pixels : 2 * pixels);
        if (remaining < bytes) return false;
        const auto* palette = src + 2;
        if (!colors) {
#if defined(__BYTE_ORDER__) && __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
            __builtin_memcpy(dst, palette, pixels * 2);
#else
            for (unsigned i = 0; i < pixels; ++i) dst[i] = Read16(palette + 2 * i);
#endif
        } else {
            const auto* indices = palette + 2 * colors;
            for (unsigned i = 0; i < pixels; ++i) {
                const unsigned index = indices[i];
                if (index >= colors) return false;
                dst[i] = Read16(palette + 2 * index);
            }
        }
        src += bytes;
        remaining -= bytes;
        return true;
    }

  private:
    static unsigned Read16(const std::uint8_t* p) {
        return p[0] | (unsigned(p[1]) << 8);
    }
};

} // namespace helengine::ps1
