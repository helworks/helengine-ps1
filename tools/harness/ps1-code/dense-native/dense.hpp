#pragma once
#include <mednafen/hash/sha256.h>
#include <algorithm>
#include <array>
#include <stdexcept>
#include <string>
#include <vector>

namespace PsxDense {
using Hash = Mednafen::sha256_hasher;
using Digest = Mednafen::sha256_digest;

inline std::string hex(const Digest& data) {
    constexpr char digits[] = "0123456789abcdef";
    std::string out;
    out.reserve(64);
    for (auto v : data) {
        out += digits[v >> 4];
        out += digits[v & 15];
    }
    return out;
}

struct Image {
    int width, height;
    Digest rgb;
};

// Input is the completed emulation surface, never the presentation buffer.
// Match src/video/png.cpp EncodeImage's crop, color conversion and black tail.
template<class Surface, class Rect>
Image image(const Surface& src, const Rect& rect, const int32* widths) {
    if (rect.x < 0 || rect.y < 0 || rect.h <= 0 || rect.h > src.h ||
        rect.y > src.h - rect.h || rect.x >= src.w || src.pitchinpix < src.w ||
        (src.format.opp != 2 && src.format.opp != 4) ||
        !(src.format.opp == 2 ? bool(src.pixels16) : bool(src.pixels)))
        throw std::runtime_error("invalid PSX surface");
    auto width = [&](int y) {
        return widths && widths[0] != -1 ? widths[rect.y + y] : rect.w;
    };
    int max_width = 0;
    for (int y = 0; y < rect.h; ++y) {
        int n = width(y);
        if (n < 0 || n > src.w - rect.x) throw std::runtime_error("invalid PSX row");
        max_width = std::max(max_width, n);
    }
    if (!max_width) throw std::runtime_error("empty PSX frame");
    std::vector<uint8> row(size_t(max_width) * 3);
    Hash rgb;
    for (int y = 0; y < rect.h; ++y) {
        const size_t offset = size_t(rect.y + y) * src.pitchinpix + rect.x;
        const int n = width(y);
        for (int x = 0; x < n; ++x) {
            int red, green, blue;
            const auto i = offset + x;
            src.format.DecodeColor(src.format.opp == 2 ? src.pixels16[i] : src.pixels[i],
                                   red, green, blue);
            row[x * 3] = red;
            row[x * 3 + 1] = green;
            row[x * 3 + 2] = blue;
        }
        std::fill(row.begin() + 3 * n, row.end(), 0);
        rgb.process(row.data(), row.size());
    }
    return {max_width, rect.h, rgb.digest()};
}

// Match src/live/timeline.rs. Window digests enter the outer hash as raw bytes.
template<class Window, class Read>
Digest window(Hash& memory, const Window& w, Read read) {
    Hash region;
    std::vector<uint8> chunk(65536);
    for (uint64 off = 0; off < w.length; ) {
        const auto n = std::min<uint64>(chunk.size(), w.length - off);
        read(w.address + off, n, chunk.data());
        region.process(chunk.data(), n);
        off += n;
    }
    const std::string tag = w.memory_type + ":" + std::to_string(w.address)
                          + ":" + std::to_string(w.length) + ":";
    memory.process(tag.data(), tag.size());
    const Digest digest = region.digest();
    memory.process(digest.data(), digest.size());
    return digest;
}
} // namespace PsxDense
