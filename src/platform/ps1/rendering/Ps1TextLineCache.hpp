#pragma once

#include "platform/ps1/rendering/Ps1AuthoredUiGeometry.hpp"
#include "platform/ps1/rendering/Ps1TextLayout.hpp"

namespace helengine::ps1 {

/// Inputs that must stay identical when an existing single-pass label changes content.
struct Ps1TextLineStyle {
    float X, Y, LineHeight, SpaceWidth, Scale, BoxWidth;
    Ps1TextAlignment Alignment;
    std::uint16_t TextureWidth, TextureHeight;
    Ps1ScreenRect Viewport, Clip;
};

/// Rebuild only edited lines in a retained multiline label. Scratch is the unused
/// tail of the current frame's packet array, and never aliases retained packets.
/// A rejected edit leaves the cache intact for the regular full layout path.
template <class Packet, std::size_t Capacity, class Lookup>
bool TryUpdatePs1TextLines(const char* oldText, std::size_t oldSize, const char* text, std::size_t size,
                           const Ps1TextLineStyle& style, Lookup lookup, Packet (&packets)[Capacity],
                           std::uint16_t& count, std::int16_t& minY, std::int16_t& maxY,
                           Packet* scratch, unsigned available, std::uint32_t revision) {
    if (!count || count > Capacity || !oldSize || !size || !revision) return false;
    if (available > Capacity) available = Capacity;
    bool changed[Capacity]{};
    Ps1MeasuredTextLine measured;
    unsigned source = 0, dest = 0;
    std::size_t oldStart = 0, start = 0;
    float lineY = 0.0f;

    // Use the exact same glyph builder, rounding and UV clipping as a full layout.
    const auto emit = [&](char, const Ps1TextGlyph& glyph, float x, float y) {
        if (dest >= available || !glyph.sourceValid) return false;
        auto& vertices = scratch[dest].Vertices;
        if (!TryBuildGlyphQuadTexels({x, y}, {glyph.width * style.Scale, glyph.height * style.Scale},
            {glyph.sourceX, glyph.sourceY, glyph.sourceWidth, glyph.sourceHeight},
            style.TextureWidth, style.TextureHeight, style.Viewport, vertices)) return false;
        if (ClipPs1GlyphQuad(vertices, style.Clip)) changed[dest++] = true;
        return true;
    };

    for (;;) {
        std::size_t oldEnd = oldStart, end = start;
        unsigned glyphs = 0;
        while (oldEnd < oldSize && oldText[oldEnd] != '\n') {
            if (oldText[oldEnd] != ' ') ++glyphs;
            ++oldEnd;
        }
        while (end < size && text[end] != '\n') ++end;
        // Missing and fully clipped glyphs break the mapping to retained indices.
        // Inserted or removed lines also change the Y position of subsequent rows.
        if (source + glyphs > count || (oldEnd == oldSize) != (end == size) ||
            (start == 0 && end == size)) return false;

        if (oldEnd - oldStart == end - start &&
            __builtin_memcmp(oldText + oldStart, text + start, end - start) == 0) {
            if (dest + glyphs > available) return false;
            if (source != dest) {
                // The packet cache also keys on address. A shifted glyph must
                // invalidate that address even if its own geometry did not change.
                for (unsigned i = 0; i < glyphs; ++i) {
                    __builtin_memcpy(scratch[dest + i].Vertices, packets[source + i].Vertices,
                                     sizeof(packets[0].Vertices));
                    changed[dest + i] = true;
                }
            }
            dest += glyphs;
        } else if (!LayoutPs1Text(text + start, end - start, style.X, style.Y + lineY,
                                  style.LineHeight, style.SpaceWidth, style.Scale, style.BoxWidth,
                                  style.Alignment, lookup, emit, &measured)) {
            return false;
        }
        source += glyphs;
        if (end == size) break;
        start = end + 1;
        oldStart = oldEnd + 1;
        lineY += style.LineHeight;
    }
    if (source != count) return false;

    minY = 32767;
    maxY = -32768;
    for (unsigned i = 0; i < dest; ++i) {
        // The entire run shares one font, material, pass and bucket.
        if (changed[i]) {
            if (i >= count) packets[i] = packets[0];
            __builtin_memcpy(packets[i].Vertices, scratch[i].Vertices, sizeof(packets[i].Vertices));
            packets[i].PacketRevision = revision;
        }
        const auto& vertices = packets[i].Vertices;
        if (vertices[0].y < minY) minY = vertices[0].y;
        if (vertices[3].y > maxY) maxY = vertices[3].y;
    }
    count = static_cast<std::uint16_t>(dest);
    return true;
}

}  // namespace helengine::ps1
