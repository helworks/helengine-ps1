#pragma once

#include "platform/ps1/rendering/Ps1AuthoredUiGeometry.hpp"

namespace helengine::ps1 {

/// Retains one moving, single-pass run, including every offscreen glyph. Endpoints
/// are stored relative to the origin, before clipping, in half-pixel units.
/// Exact ties must round away from zero again after crossing the screen origin.
class Ps1MovingText {
public:
    static constexpr unsigned Capacity = 96;

    void Begin(int x, int y) {
        OriginX = x;
        OriginY = y;
        Count = 0;
    }

    bool Record(Ps1UiPoint position, Ps1UiSize size, Ps1ScreenRect viewport, const Ps1UiVertex (&quad)[4]) {
        if (Count >= Capacity) return false;
        Glyph& g = Glyphs[Count];
        const float x = position.x + viewport.x, y = position.y + viewport.y;
        const float right = position.x + size.width + viewport.x;
        const float bottom = position.y + size.height + viewport.y;
        if (!Encode(x, OriginX, g.Left) || !Encode(y, OriginY, g.Top) ||
            !Encode(right, OriginX, g.Right) || !Encode(bottom, OriginY, g.Bottom)) return false;
        g.U0 = quad[0].u; g.V0 = quad[0].v;
        g.U1 = quad[3].u; g.V1 = quad[3].v;
        ++Count;
        return true;
    }

    unsigned Size() const { return Count; }

    /// Check before replacing cached output so a fallback can still use the normal rejection path.
    bool CanPlace(int x, int y) const {
        if (x < -16384 || x > 16383 || y < -16384 || y > 16383) return false;
        return true;
    }

    void Place(unsigned index, int x, int y, Ps1UiVertex (&quad)[4]) const {
        const Glyph& g = Glyphs[index];
        const auto left = Pixel(g.Left, x), top = Pixel(g.Top, y);
        auto right = Pixel(g.Right, x), bottom = Pixel(g.Bottom, y);
        if (right <= left) ++right;
        if (bottom <= top) ++bottom;
        quad[0] = {left, top, g.U0, g.V0};
        quad[1] = {right, top, g.U1, g.V0};
        quad[2] = {left, bottom, g.U0, g.V1};
        quad[3] = {right, bottom, g.U1, g.V1};
    }

private:
    struct Glyph {
        std::int16_t Left, Top, Right, Bottom;
        std::uint8_t U0, V0, U1, V1;
    };

    static bool Encode(float value, int origin, std::int16_t& output) {
        const int pixel = static_cast<int>(ui_geometry_detail::Round(value));
        const float delta = value - static_cast<float>(pixel);
        // Avoid retaining coordinates close enough to a rounding boundary for
        // a different float addition order to move the edge by a pixel.
        const int tie = delta == 0.5f ? 1 : delta == -0.5f ? -1 : 0;
        if (!tie && (delta > 0.49f || delta < -0.49f)) return false;
        const int local = (pixel - origin) * 2 + tie;
        if (local < -32766 || local > 32766) return false;
        output = static_cast<std::int16_t>(local);
        return true;
    }

    static std::int16_t Pixel(int local, int origin) {
        const int value = local + origin * 2;
        return static_cast<std::int16_t>((value + (value < 0 ? -1 : 1)) / 2);
    }

    Glyph Glyphs[Capacity]{};
    unsigned Count = 0;
    int OriginX = 0, OriginY = 0;
};

}  // namespace helengine::ps1
