#pragma once

#include "platform/ps1/rendering/Ps1RasterRenderer.hpp"
#include "platform/ps1/rendering/Ps1TextLayout.hpp"

namespace helengine::ps1 {

// A borrowed, immutable direct-color atlas. Coordinates are VRAM words.
// Keep it and the batch alive for as long as the frame contexts can reuse packets.
struct Ps1UiAtlas16 {
    const std::uint16_t VramX, VramY;
    static constexpr std::uint16_t ClutX = 0, ClutY = 0;
    static constexpr unsigned PixelsPerWord() { return 1; }

    // Packed BGR555, in a region reserved by the caller. One upload can span
    // several texture pages, each sampled with its own origin.
    bool Upload(psyqo::GPU& gpu, const std::uint8_t* data, unsigned bytes,
                std::uint16_t width, std::uint16_t height) const {
        if (!data || (reinterpret_cast<std::uintptr_t>(data) & 3u) != 0 ||
            !width || !height || VramX + width > 1024 || VramY + height > 512 ||
            bytes != 2u * width * height || (bytes & 3u) != 0) return false;
        psyqo::Rect region;
        region.pos = {{.x=static_cast<std::int16_t>(VramX), .y=static_cast<std::int16_t>(VramY)}};
        region.size = {{.w=static_cast<std::int16_t>(width), .h=static_cast<std::int16_t>(height)}};
        gpu.uploadToVRAM(reinterpret_cast<const std::uint16_t*>(data), region);
        return true;
    }
};

enum class Ps1UiBlend : std::uint8_t { Opaque, Add, Half };

inline constexpr Ps1UiVertex Ps1UiCorner(int x, int y, int u = 0, int v = 0) {
    return {static_cast<std::int16_t>(x), static_cast<std::int16_t>(y),
            static_cast<std::uint8_t>(u), static_cast<std::uint8_t>(v)};
}

// Fixed-pitch atlas fonts have an explicit character order. Missing glyphs
// advance the pen by one cell, including spaces in centered labels.
struct Ps1UiGridFont {
    const Ps1UiAtlas16& Atlas;
    std::uint8_t Width, Height;
    std::uint16_t Cells[128]{};

    constexpr Ps1UiGridFont(const Ps1UiAtlas16& atlas, const char* alphabet, int columns,
                            int u, int v, int dx, int dy, int width, int height)
        : Atlas(atlas), Width(width), Height(height) {
        for (int i = 0; columns > 0 && alphabet[i]; ++i) {
            const auto ch = static_cast<unsigned char>(alphabet[i]);
            const int x = u + i % columns * dx, y = v + i / columns * dy;
            if (ch < 128 && x >= 0 && y >= 0 && x + width <= 255 && y + height <= 255)
                Cells[ch] = static_cast<std::uint16_t>(1 + x + y * 256);
        }
    }
};

// Native front end for a frame already opened by the game. As in the Core
// render manager, the raster renderer owns all primitive encoding and reuse.
// Input is in OT insertion order (smaller layers are in front, ties are LIFO).
template<unsigned Capacity>
class Ps1UiBatch final {
    static_assert(Capacity > 0);
    struct SpriteData {
        alignas(4) Ps1UiVertex Vertices[4];
        const Ps1UiAtlas16* Texture;
        std::uint32_t PacketRevision;
        psyqo::Color Color;
        std::uint16_t Bucket;
        bool SemiTransparent;
        bool Additive;
        bool IsTextured() const { return true; }
    };
    SpriteData Slots[Capacity]{};
    const SpriteData* Order[Capacity]{};
    Ps1FrameContext* Frame = nullptr;
    unsigned Count = 0, Pending = 0;
    bool Failed = false;

    static bool SameVertices(const Ps1UiVertex (&a)[4], const Ps1UiVertex (&b)[4]) {
        static_assert(sizeof(a) == 6 * sizeof(std::uint32_t));
        // PS1 memcmp visits every byte. Compare the six packed words instead.
        std::uint32_t left[6], right[6];
        __builtin_memcpy(left, a, sizeof(a));
        __builtin_memcpy(right, b, sizeof(b));
        return SamePs1TextKey(left, right);
    }

    static psyqo::Color Tint(unsigned rgb) {
        return {{.r=static_cast<std::uint8_t>(rgb >> 16), .g=static_cast<std::uint8_t>(rgb >> 8),
                 .b=static_cast<std::uint8_t>(rgb)}};
    }

    void Flush() {
        if (Pending && !Failed &&
            Ps1RasterRenderer::QueueAuthoredUiSprites(*Frame, Order + Capacity - Pending, Pending) != Pending)
            Failed = true;
        Pending = 0;
    }

public:
    Ps1UiBatch() = default;
    Ps1UiBatch(const Ps1UiBatch&) = delete;
    Ps1UiBatch& operator=(const Ps1UiBatch&) = delete;

    void Begin(Ps1FrameContext& frame) {
        Frame = &frame;
        Count = Pending = 0;
        Failed = !frame.IsBuilding();
    }
    bool End() {
        Flush();
        const bool ok = Frame && !Failed;
        Frame = nullptr;
        return ok;
    }
    unsigned SpriteCount() const { return Count; }

    // One-off projected geometry must not leave stack addresses in the cache.
    static bool ImmediateQuad(Ps1FrameContext& frame, const Ps1UiAtlas16& atlas,
                              Ps1UiVertex a, Ps1UiVertex b, Ps1UiVertex c, Ps1UiVertex d,
                              unsigned color, std::uint16_t layer, Ps1UiBlend blend) {
        const SpriteData packet{{a,b,c,d}, &atlas, 0, Tint(color), layer,
                                blend != Ps1UiBlend::Opaque, blend == Ps1UiBlend::Add};
        const SpriteData* order[] = {&packet};
        return Ps1RasterRenderer::QueueAuthoredUiSprites(frame, order, 1) == 1;
    }

    void Quad(const Ps1UiAtlas16& atlas, Ps1UiVertex a, Ps1UiVertex b, Ps1UiVertex c, Ps1UiVertex d,
              unsigned color, std::uint16_t layer, Ps1UiBlend blend = Ps1UiBlend::Opaque) {
        if (!Frame || Count == Capacity || layer >= 256 || Failed) { Failed = true; return; }
        auto& s = Slots[Count++];
        const auto tint = Tint(color);
        const bool semi = blend != Ps1UiBlend::Opaque;
        const bool add = blend == Ps1UiBlend::Add;
        alignas(4) const Ps1UiVertex vertices[]{a,b,c,d};
        // Compare actual fields; never hash padding or rely on the layer for a hit.
        // Bucket is consumed on every OT insertion even when the payload is cached.
        if (s.Texture != &atlas || s.SemiTransparent != semi || s.Additive != add ||
            s.Color.r != tint.r || s.Color.g != tint.g || s.Color.b != tint.b ||
            !SameVertices(s.Vertices, vertices)) {
            __builtin_memcpy(s.Vertices, vertices, sizeof(vertices));
            s.Texture = &atlas;
            s.Color = tint;
            s.SemiTransparent = semi;
            s.Additive = add;
            ++s.PacketRevision;
        }
        s.Bucket = layer;
        Order[Capacity - ++Pending] = &s;
    }

    void Sprite(const Ps1UiAtlas16& atlas, int x, int y, int w, int h, int u, int v, int du, int dv,
                unsigned color, std::uint16_t layer, Ps1UiBlend blend = Ps1UiBlend::Opaque) {
        Quad(atlas, Ps1UiCorner(x,y,u,v), Ps1UiCorner(x+w,y,u+du,v),
             Ps1UiCorner(x,y+h,u,v+dv), Ps1UiCorner(x+w,y+h,u+du,v+dv), color, layer, blend);
    }

    void Text(const Ps1UiGridFont& font, int x, int y, const char* text, int advance, unsigned color,
              std::uint16_t layer, Ps1TextAlignment alignment = Ps1TextAlignment::Left) {
        if (alignment != Ps1TextAlignment::Left) {
            int width = 0;
            for (auto s = text; *s; ++s) width += advance;
            x -= alignment == Ps1TextAlignment::Center ? width / 2 : width;
        }
        for (; *text; ++text, x += advance) {
            const auto ch = static_cast<unsigned char>(*text);
            if (ch >= 128 || !font.Cells[ch]) continue;
            const unsigned uv = font.Cells[ch] - 1u;
            Sprite(font.Atlas, x, y, font.Width, font.Height, uv & 255u, uv >> 8,
                   font.Width, font.Height, color, layer);
        }
    }

    static bool ImmediateRect(Ps1FrameContext& frame, int x, int y, int w, int h,
                              unsigned color, std::uint16_t layer) {
        if (w <= 0 || h <= 0) return true;
        const auto tl = Ps1UiCorner(x,y), tr = Ps1UiCorner(x+w,y);
        const auto bl = Ps1UiCorner(x,y+h), br = Ps1UiCorner(x+w,y+h);
        const Ps1UiVertex top[4]{tl,tr,bl,{}}, bottom[4]{tr,br,bl,{}};
        const auto tint = Tint(color);
        return Ps1RasterRenderer::QueueAuthoredUiTriangle(frame, top, tint, false, layer) &&
               Ps1RasterRenderer::QueueAuthoredUiTriangle(frame, bottom, tint, false, layer);
    }

    void FillRect(int x, int y, int w, int h, unsigned color, std::uint16_t layer) {
        Flush();
        if (!Frame || Failed || !ImmediateRect(*Frame, x, y, w, h, color, layer)) Failed = true;
    }
};

}  // namespace helengine::ps1
