#include "platform/ps1/rendering/Ps1CubeMesh.hpp"
#include "platform/ps1/rendering/Ps1DepthBucket.hpp"
#include "platform/ps1/rendering/Ps1PacketBudget.hpp"
#include "platform/ps1/rendering/Ps1RotationClock.hpp"
#include "platform/ps1/rendering/Ps1TextLayout.hpp"
#include "platform/ps1/rendering/Ps1PerformancePanel.hpp"

#include <cassert>
#include <cstdint>
#include <cstring>

namespace {

void TestPacketBudget() {
    helengine::ps1::Ps1PacketBudget budget(2);
    std::uint32_t slot = 99;
    assert(budget.TryReserve(slot) && slot == 0);
    assert(budget.TryReserve(slot) && slot == 1);
    slot = 99;
    assert(!budget.TryReserve(slot) && slot == 99 && budget.Used() == 2);
    budget.Reset();
    assert(budget.TryReserve(slot) && slot == 0);

    helengine::ps1::Ps1PacketBudget zero(0);
    assert(!zero.TryReserve(slot));

    using Limits = helengine::ps1::Ps1FramePacketLimits;
    assert(Limits::PacketBudgetBytes == 35 * 1024);
    assert(Limits::GouraudTriangles == 64);
    assert(Limits::UiTriangles == 256);
    assert(Limits::TexturedTriangles == 896);
    assert(Limits::TexturedQuads == 448);
    assert(Limits::UiSpriteCapacity == 512);
    assert(Limits::FixedBytes == 27408);
    assert(Limits::SceneTriangles == 376);
    assert(Limits::UiTriangles > 128);
    assert(Limits::TexturedQuads >= 291);
    assert(Limits::FixedBytes + Limits::SceneTriangles * Limits::TriangleFragmentBytes <= Limits::PacketBudgetBytes);
    helengine::ps1::Ps1PacketBudget ui(Limits::UiTriangles);
    for (std::uint32_t i = 0; i < Limits::UiTriangles; ++i) assert(ui.TryReserve(slot));
    assert(!ui.TryReserve(slot) && ui.Used() == Limits::UiTriangles);
    ui.Reset(Limits::UiTriangles);
    assert(ui.TryReserve(slot) && slot == 0);
}

void TestTextLayout() {
    using namespace helengine::ps1;
    struct Emitted { char letter; float x; float y; } glyphs[8]{};
    unsigned count = 0;
    auto lookup = [](char ch, Ps1TextGlyph& glyph) {
        if (ch < 'A' || ch > 'Z') return false;
        glyph = {4.0f, 6.0f, 1.0f, 5.0f};
        return true;
    };
    auto emit = [&](char ch, const Ps1TextGlyph&, float x, float y) {
        glyphs[count++] = {ch, x, y};
        return true;
    };
    assert(LayoutPs1Text("AB C\nD", 6, 10.0f, 20.0f, 16.0f, 2.0f, 2.0f, 40.0f,
                         Ps1TextAlignment::Right, lookup, emit));
    assert(count == 4);
    assert(glyphs[0].x == 18.0f && glyphs[0].y == 22.0f);
    assert(glyphs[1].x == 28.0f && glyphs[1].y == 22.0f);
    assert(glyphs[2].x == 42.0f && glyphs[2].y == 22.0f);
    assert(glyphs[3].x == 42.0f && glyphs[3].y == 38.0f);

    count = 0;
    unsigned lookups = 0;
    auto countedLookup = [&](char ch, Ps1TextGlyph& glyph) {
        ++lookups;
        return lookup(ch, glyph);
    };
    assert(LayoutPs1Text("AB C\nD", 6, 10.0f, 20.0f, 16.0f, 2.0f, 2.0f, 40.0f,
                         Ps1TextAlignment::Left, countedLookup, emit));
    assert(lookups == 4 && count == 4);
    assert(glyphs[0].x == 10.0f && glyphs[0].y == 22.0f);
    assert(glyphs[1].x == 20.0f && glyphs[1].y == 22.0f);
    assert(glyphs[2].x == 34.0f && glyphs[2].y == 22.0f);
    assert(glyphs[3].x == 10.0f && glyphs[3].y == 38.0f);
}

void TestTextGlyphCache() {
    using namespace helengine::ps1;
    Ps1TextGlyphCache cache;
    int fontA = 1, fontB = 2;
    int fetches = 0;
    auto fetch = [&](char ch, Ps1TextGlyph& glyph) {
        ++fetches;
        if (ch == '?') return false;
        glyph = {4.0f, 6.0f, 1.0f, 5.0f};
        return true;
    };
    Ps1TextGlyph glyph{};
    assert(cache.Lookup('A', &fontA, glyph, fetch) && glyph.advance == 5.0f);
    assert(cache.Lookup('A', &fontA, glyph, fetch) && fetches == 1);
    assert(!cache.Lookup('?', &fontA, glyph, fetch));
    assert(!cache.Lookup('?', &fontA, glyph, fetch) && fetches == 2);
    assert(cache.Lookup('A', &fontB, glyph, fetch) && fetches == 3);
    // Cooked font metrics survive frame boundaries until a texture is released.
    assert(cache.Lookup('A', &fontB, glyph, fetch) && fetches == 3);
    cache.Invalidate();
    assert(cache.Lookup('A', &fontA, glyph, fetch) && fetches == 4);
}

void TestFrameOverlayText() {
    helengine::ps1::Ps1FrameOverlayText text{};
    assert(std::strcmp(text.timing, "   --ms|   --ms") == 0);
    assert(helengine::ps1::TryFormatFrameOverlayText({10, 505050, 37280, 318000, 1315}, text));
    assert(std::strcmp(text.fps, " 19.8") == 0);
    assert(std::strcmp(text.ram, "1315 KIB") == 0);
    assert(std::strcmp(text.timing, "  3.7ms| 31.8ms") == 0);
    using Panel = helengine::ps1::Ps1PerformancePanel;
    static_assert(sizeof(Panel::Atlas) == 576);
    for (unsigned x = 0; x + Panel::AtlasWords <= 64; ++x) {
        Panel::Atlas atlas{};
        Panel::BuildAtlas(atlas, x);
        const auto palette = Panel::PaletteOffset(x);
        assert((x + palette) % 16 == 0 && palette + 16 <= Panel::AtlasWords);
        assert(atlas.words[7][palette] == 0);
        assert(atlas.words[7][palette + 1] == Panel::Color(0x9fc3d1));
        assert(atlas.words[7][palette + 2] == Panel::Color(0xffeed3));
        const auto ink = [&](unsigned u, unsigned y) { return (atlas.words[y][u / 4] >> (4 * (u % 4))) & 15; };
        unsigned count = 0;
        Panel::Layout(text, [&](unsigned px, unsigned py, unsigned u) {
            assert(px >= Panel::Left && px + 5 <= Panel::Left + Panel::Width);
            assert(py >= Panel::Top && py + 7 <= Panel::Top + Panel::Height);
            assert(x * 4 + u + 5 <= 256);
            if (count == 0) assert(px == 211 && py == 21 && ink(u, 0) == 1);
            if (count == 6) {
                for (unsigned i = 0; i < 5; ++i)
                    for (unsigned j = 0; j < 7; ++j) assert(ink(u + i, j) == 0);
            }
            if (count == 26) assert(px == 253 && py == 41 && ink(u + 2, 0) == 2);
            ++count;
        });
        assert(count == Panel::Cells);
    }
    assert(helengine::ps1::TryFormatFrameOverlayText({1, 1100000, 123450, 1000000, 8192}, text));
    assert(std::strcmp(text.timing, "123.5ms| >999ms") == 0);
    assert(helengine::ps1::TryFormatFrameOverlayText({30, 500000, 0, 1500, 998}, text));
    assert(std::strcmp(text.fps, " 60.0") == 0);
    assert(std::strcmp(text.ram, " 998 KIB") == 0);
    assert(std::strcmp(text.timing, "  0.0ms|  0.1ms") == 0);
    unsigned position = 0;
    Panel::Layout(text, [&](unsigned px, unsigned py, unsigned u) {
        if (position++ == 26) assert(px == 253 && py == 41 && Panel::Alphabet[u / 5] == '|');
    });
    assert(position == Panel::Cells);
    assert(!helengine::ps1::TryFormatFrameOverlayText({0, 500000, 0, 0, 1024}, text));
    assert(!helengine::ps1::TryFormatFrameOverlayText({1, 0, 0, 0, 1024}, text));
    assert(!helengine::ps1::TryFormatFrameOverlayText({1, 500000, 0, 0, 10000}, text));
}

void CheckHardwareDepth(unsigned a, unsigned b, unsigned c, float nearDepth, float farDepth) {
    using Depth = helengine::ps1::Ps1DepthBucket;
    std::uint16_t reference = 0, actual = 0;
    const bool valid = Depth::TryMap(float(a), float(b), float(c), nearDepth, farDepth, reference);
    const auto range = Depth::Prepare(nearDepth, farDepth);
    assert(Depth::TryMapHardware(range, a, b, c, nearDepth, farDepth, actual) == valid);
    if (valid) assert(reference == actual);
}

void TestHardwareDepth() {
    // Sweep each integer of the direct volume, including every exact 1/256 boundary.
    for (unsigned z = 0; z <= 32761; ++z) {
        CheckHardwareDepth(z, z, z, 1, 32769);
        CheckHardwareDepth(z, z + 1, z + 2, 12.8f, 128000.0f);
        CheckHardwareDepth(z, z, z, 159.875f, 1183.5f);
    }
    std::uint32_t state = 7823;
    for (unsigned i = 0; i < 200000; ++i) {
        state = state * 1664525u + 1013904223u;
        const float nearDepth = (1u + (state & 0xffffu)) / 16.0f;
        const float farDepth = nearDepth + 0.125f + (state >> 16) * 4.0f;
        const unsigned a = (state >> 1) & 32767;
        const unsigned b = (state >> 17) & 32767;
        CheckHardwareDepth(a, b, (a + b) / 2, nearDepth, farDepth);
    }
    CheckHardwareDepth(1, 1, 1, 1, 1.0001f);
    CheckHardwareDepth(65000, 65000, 65000, 1, 1000000);
    CheckHardwareDepth(12, 13, 14, 20, 0);
}

void TestDepthBuckets() {
    std::uint16_t bucket = 999;
    assert(helengine::ps1::Ps1DepthBucket::ToCombinedSceneBucket(0) == 256);
    assert(helengine::ps1::Ps1DepthBucket::ToCombinedSceneBucket(255) == 511);
    assert(helengine::ps1::Ps1DepthBucket::CombinedBucketCount == 512);
    assert(helengine::ps1::Ps1DepthBucket::TryMap(160, 160, 160, bucket) && bucket == 0);
    assert(helengine::ps1::Ps1DepthBucket::TryMap(1183, 1183, 1183, bucket) && bucket == 255);
    assert(!helengine::ps1::Ps1DepthBucket::TryMap(159, 512, 512, bucket));
    assert(!helengine::ps1::Ps1DepthBucket::TryMap(512, 1184, 512, bucket));
    assert(!helengine::ps1::Ps1DepthBucket::TryMap(-1, 512, 512, bucket));
}

struct Vec3i {
    int x;
    int y;
    int z;
};

Vec3i Sub(const helengine::ps1::Ps1CubeMesh::Position& a, const helengine::ps1::Ps1CubeMesh::Position& b) {
    return {a.X - b.X, a.Y - b.Y, a.Z - b.Z};
}

Vec3i Cross(const Vec3i& a, const Vec3i& b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}

void TestCubeMesh() {
    for (const auto& face : helengine::ps1::Ps1CubeMesh::Faces) {
        assert(face.A < 8 && face.B < 8 && face.C < 8);
        const auto& a = helengine::ps1::Ps1CubeMesh::Positions[face.A];
        const auto& b = helengine::ps1::Ps1CubeMesh::Positions[face.B];
        const auto& c = helengine::ps1::Ps1CubeMesh::Positions[face.C];
        const Vec3i normal = Cross(Sub(b, a), Sub(c, a));
        const int dot = normal.x * (a.X + b.X + c.X) + normal.y * (a.Y + b.Y + c.Y) +
                        normal.z * (a.Z + b.Z + c.Z);
        assert(dot > 0);
    }
    for (unsigned i = 0; i < 6; ++i) {
        assert(helengine::ps1::Ps1CubeMesh::Faces[i * 2].Rgb ==
               helengine::ps1::Ps1CubeMesh::Faces[i * 2 + 1].Rgb);
    }
}

void TestRotationClock() {
    helengine::ps1::Ps1RotationClock a;
    helengine::ps1::Ps1RotationClock b;
    a.Reset(0);
    b.Reset(0);
    for (std::uint32_t t = 10000; t <= 1000000; t += 10000) a.Advance(t);
    for (std::uint32_t t = 20000; t <= 1000000; t += 20000) b.Advance(t);
    assert(a.PhaseX() == b.PhaseX() && a.PhaseY() == b.PhaseY());
    assert(a.PhaseX() == 170 && a.PhaseY() == 256);

    helengine::ps1::Ps1RotationClock paused;
    paused.Reset(0);
    paused.Advance(1000000);
    assert(paused.PhaseX() == 17 && paused.PhaseY() == 25);

    helengine::ps1::Ps1RotationClock zero;
    zero.Reset(42);
    zero.Advance(42);
    assert(zero.PhaseX() == 0 && zero.PhaseY() == 0);

    helengine::ps1::Ps1RotationClock wrapped;
    wrapped.Reset(0xffffff00u);
    wrapped.Advance(0x00002610u);
    assert(wrapped.PhaseX() == 1 && wrapped.PhaseY() == 2);
}

}  // namespace

int main() {
    TestPacketBudget();
    TestTextLayout();
    TestTextGlyphCache();
    TestFrameOverlayText();
    TestDepthBuckets();
    TestHardwareDepth();
    TestCubeMesh();
    TestRotationClock();
    return 0;
}
