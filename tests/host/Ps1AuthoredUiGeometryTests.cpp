#include "platform/ps1/rendering/Ps1TextLineCache.hpp"
#include <initializer_list>
#include "platform/ps1/rendering/Ps1RectGeometryCache.hpp"
#include "platform/ps1/rendering/Ps1MovingText.hpp"
#include "platform/ps1/rendering/Ps1AuthoredUiGeometry.hpp"
#include "platform/ps1/rendering/Ps1SpriteGeometryCache.hpp"
#include "platform/ps1/rendering/Ps1VramAllocator.hpp"
#include "platform/ps1/rendering/Ps1IndexedTextureUpload.hpp"
#include "platform/ps1/rendering/Ps1TextLayout.hpp"

#include <cassert>
#include <cmath>

using namespace helengine::ps1;

static void TestGlyphRunOrderAndKey() {
    std::uint32_t a[37]{}, b[37]{};
    for (unsigned i = 0; i < 37; ++i) {
        assert(SamePs1TextKey(a, b));
        b[i] = 0x80000001u;
        assert(!SamePs1TextKey(a, b));
        a[i] = b[i];
    }
    constexpr unsigned capacity = Ps1MovingText::Capacity;
    struct Glyph { char data[66]; };
    Glyph glyphs[capacity]{};
    for (unsigned count = 0; count <= capacity; ++count) {
        const Glyph* order[capacity + 2]{};
        order[0] = glyphs;
        AppendPs1GlyphPointers(order + 1, glyphs, count);
        assert(order[0] == glyphs && !order[count + 1]);
        for (unsigned i = 0; i < count; ++i) assert(order[i + 1] == glyphs + i);
    }
}

static void TestTextRebuildAfterScrollAndClipChanges() {
    const auto lookup = [](char, Ps1TextGlyph& glyph) {
        glyph = {10, 10, 0, 10, 40, 50, 20, 20, true};
        return true;
    };
    Ps1UiVertex finalQuad[4]{};
    const auto rebuild = [&](float y, Ps1ScreenRect clip) {
        unsigned visible = 0;
        assert(LayoutPs1Text("A", 1, 10, y, 10, 1, 1, 10, Ps1TextAlignment::Left, lookup,
            [&](char, const Ps1TextGlyph& glyph, float x, float py) {
                assert(TryBuildGlyphQuadTexels({x, py}, {glyph.width, glyph.height},
                    {glyph.sourceX, glyph.sourceY, glyph.sourceWidth, glyph.sourceHeight},
                    256, 256, {0, 0, 320, 240}, finalQuad));
                if (ClipPs1GlyphQuad(finalQuad, clip)) ++visible;
                return true;
            }));
        return visible;
    };
    // Rebuild from font metrics after cropping, leaving the clip, and returning.
    // A retained cropped quad cannot restore the missing source texels.
    for (unsigned repeat = 0; repeat < 3; ++repeat) {
        assert(rebuild(20, {12, 22, 6, 6}) == 1);
        assert(finalQuad[0].y == 22 && finalQuad[0].v == 54);
        assert(finalQuad[3].y == 28 && finalQuad[3].v == 66);
        assert(rebuild(0, {12, 22, 6, 6}) == 0);
        assert(rebuild(24, {12, 22, 6, 6}) == 1);
        assert(finalQuad[0].y == 24 && finalQuad[0].v == 50);
        assert(finalQuad[3].y == 28 && finalQuad[3].v == 58);
        assert(rebuild(24, {12, 22, 6, 20}) == 1);
        assert(finalQuad[0].y == 24 && finalQuad[0].v == 50);
        assert(finalQuad[3].y == 34 && finalQuad[3].v == 70);
        assert(finalQuad[0].x == 12 && finalQuad[0].u == 44);
        assert(finalQuad[3].x == 18 && finalQuad[3].u == 56);
    }
}

static void TestSpriteProjection() {
    Ps1SpriteGeometryKey key{};
    key.SizeX = 73;
    key.SizeY = 51;
    key.Affine[0] = key.Affine[3] = 1.0f;
    key.Affine[4] = 31.5f;
    key.Affine[5] = -0.5f;
    assert(SpriteWorldIsTranslation(key));
    for (int i = 0; i < 4; ++i) {
        const float value = key.Affine[i];
        key.Affine[i] += 0.0001f;
        assert(!SpriteWorldIsTranslation(key));
        key.Affine[i] = value;
    }
    Ps1UiPoint corners[4]{};
    for (int step = -180; step <= 180; ++step) {
        const float a = step * 0.0174532925f;
        key.Affine[0] = std::cos(a) * -1.375f;
        key.Affine[1] = std::sin(a) * 0.625f;
        key.Affine[2] = std::sin(a) - 0.25f;
        key.Affine[3] = std::cos(a);
        for (const float pivot : {-0.125f, 0.0f, 0.35f, 0.5f, 1.0f}) {
            key.Pivot[0] = pivot;
            key.Pivot[1] = 1.0f - pivot;
            assert(TryProjectUnrotatedSprite(key, corners));
            const float* m = key.Affine;
            for (unsigned i = 0; i < 4; ++i) {
                const float x = -key.Pivot[0] * key.SizeX + (i & 1 ? key.SizeX : 0);
                const float y = -key.Pivot[1] * key.SizeY + (i & 2 ? key.SizeY : 0);
                assert(corners[i].x == x * m[0] + y * m[2] + m[4]);
                assert(corners[i].y == x * m[1] + y * m[3] + m[5]);
            }
        }
    }
    key.RotationRadians = 0.01f;
    assert(!TryProjectUnrotatedSprite(key, corners));
    key.RotationRadians = 0.0f;
    key.SizeX = 0;
    assert(!TryProjectUnrotatedSprite(key, corners));
    key.SizeX = 1;
    key.SizeY = -1;
    assert(!TryProjectUnrotatedSprite(key, corners));
}

static void TestVisibleRectangleBounds() {
    Ps1RectGeometryCache cache;
    Ps1RectGeometryCache::Mesh scratch;
    for (int step = -32; step <= 32; ++step) {
        for (float border : {0.0f, 0.25f, 1.5f, 6.0f, 40.0f}) {
            Ps1RectGeometryCache::Key key{{-7.5f, -4.25f}, {1.25f, 0.75f}, 43, 16, step * 0.1f, border, {2, 1, 320, 240}};
            const auto* mesh = cache.Resolve(0, key, scratch);
            assert(mesh && mesh->Count);
            for (unsigned i = 0; i < mesh->Count; ++i) {
                Ps1UiVertex v[4]{};
                for (auto& point : v) point = {42, 43, 44, 45};
                CopyPs1FlatPositions(mesh->Triangles[i], v);
                unsigned j = 0;
                const auto& t = mesh->Triangles[i];
                for (const auto& src : {t.a, t.b, t.c}) {
                    assert(v[j].x == src.x && v[j].y == src.y);
                    assert(v[j].u == 44 && v[j].v == 45);
                    ++j;
                }
                assert(v[3].x == 42 && v[3].y == 43 && v[3].u == 44 && v[3].v == 45);
            }
            for (unsigned mask = 1; mask <= 3; ++mask) {
                std::int16_t minY = 32767, maxY = -32768;
                for (unsigned i = 0; i < mesh->Count; ++i) {
                    if (!(mask & (i < mesh->FillCount ? 1u : 2u))) continue;
                    const auto& t = mesh->Triangles[i];
                    for (const auto y : {t.a.y, t.b.y, t.c.y}) {
                        if (y < minY) minY = y;
                        if (y > maxY) maxY = y;
                    }
                }
                if (minY > maxY) continue;
                std::int16_t low, high;
                mesh->VerticalBounds((mask & 2) != 0, low, high);
                assert(low == minY && high == maxY);
            }
        }
    }
}

static void TestRetainedRectangles() {
    Ps1RectGeometryCache cache;
    Ps1RectGeometryCache::Mesh scratch;
    Ps1RectGeometryCache::Key key{{10, 8}, {1, 1}, 40, 8, 0, 0, {0, 0, 320, 240}};
    const auto* mesh = cache.Resolve(0, key, scratch);
    assert(mesh && mesh != &scratch && mesh->Count == 2 && mesh->FillCount == 2);
    assert(cache.Resolve(0, key, scratch) == mesh);
    assert(mesh->Triangles[0].c.x == 50);
    // Every word must participate, including both halves of each pair.
    // Each isolated mutation below makes an otherwise cached key invalid.
    for (unsigned i = 0; i < 10; ++i) {
        assert(cache.Resolve(0, key, scratch));
        auto bad = key;
        if (i == 0) bad.Position.x = NAN;
        if (i == 1) bad.Position.y = NAN;
        if (i == 2) bad.Scale.x = 0;
        if (i == 3) bad.Scale.y = 0;
        if (i == 4) bad.Width = -1;
        if (i == 5) bad.Height = -1;
        if (i == 6) bad.Rotation = NAN;
        if (i == 7) bad.Border = -1;
        if (i == 8) bad.Viewport.x = 32767;
        if (i == 9) bad.Viewport.width = 0;
        assert(!cache.Resolve(0, bad, scratch));
    }
    assert(cache.Resolve(0, key, scratch));
    // Isolate changes in the first, penultimate and final words of the key.
    key.Position.x += 1;
    assert(cache.Resolve(0, key, scratch)->Triangles[0].c.x == 51);
    key.Viewport.y = 5;
    assert(cache.Resolve(0, key, scratch)->Triangles[0].a.y == 13);
    key.Viewport.height = 0;
    assert(!cache.Resolve(0, key, scratch));
    key.Viewport = {0, 0, 320, 240};
    assert(cache.Resolve(0, key, scratch)->Triangles[0].a.y == 8);
    key.Width = 0;
    assert(cache.Resolve(0, key, scratch)->Count == 0);
    key.Width = 50;
    key.Viewport.x = 8;
    key.Position.x = 4;
    key.Scale.x = 2;
    key.Border = 1;
    mesh = cache.Resolve(0, key, scratch);
    assert(mesh && mesh->Count == 10 && mesh->Triangles[0].a.x == 13);
    key.Rotation = 0.15f;
    mesh = cache.Resolve(0, key, scratch);
    assert(mesh && mesh->Count == 10);
    assert(cache.Resolve(Ps1RectGeometryCache::Capacity, key, scratch) == &scratch);
    assert(__builtin_memcmp(mesh->Triangles, scratch.Triangles, sizeof(scratch.Triangles)) == 0);
    key.Scale.y = -1;
    assert(!cache.Resolve(0, key, scratch));
    key.Scale.y = 1;
    assert(cache.Resolve(0, key, scratch)->Count == 10);
}

static void TestMovingTextLayout() {
    Ps1MovingText layout;
    const Ps1ScreenRect viewport{2, 3, 320, 240};
    const Ps1GlyphTexelRect uv{240, 8, 16, 18};
    const Ps1UiSize size{10, 12};
    Ps1UiVertex first[4]{};
    layout.Begin(40, 10);
    assert(TryBuildGlyphQuadTexels({40.5f, 9.5f}, size, uv, 256, 256, viewport, first));
    assert(layout.Record({40.5f, 9.5f}, size, viewport, first));
    // Cross zero, crop both edges, leave the clip, then restore the full source.
    for (int x = -22; x <= 100; ++x) {
        Ps1UiVertex moved[4]{}, direct[4]{};
        assert(layout.CanPlace(x, 0));
        layout.Place(0, x, 0, moved);
        assert(TryBuildGlyphQuadTexels({x + 0.5f, -0.5f}, size, uv, 256, 256, viewport, direct));
        assert(__builtin_memcmp(moved, direct, sizeof(moved)) == 0);
        const Ps1ScreenRect clip{10, 5, 25, 7};
        assert(ClipPs1GlyphQuad(moved, clip) == ClipPs1GlyphQuad(direct, clip));
        assert(__builtin_memcmp(moved, direct, sizeof(moved)) == 0);
    }
    assert(!layout.CanPlace(32000, 0));
    while (layout.Size() < Ps1MovingText::Capacity)
        assert(layout.Record({40.5f, 9.5f}, size, viewport, first));
    assert(!layout.Record({40.5f, 9.5f}, size, viewport, first));
}

struct LinePacket {
    Ps1UiVertex Vertices[4]{};
    std::uint32_t PacketRevision = 0;
    unsigned Material = 0;
};

static void TestMultilinePacketUpdates() {
    constexpr unsigned limit = 48;
    Ps1TextLineStyle style{12, 5, 17.5f, 7, 0.45f, 46, Ps1TextAlignment::Right,
                           256, 256, {0, 0, 320, 240}, {0, 0, 320, 240}};
    unsigned lookups = 0;
    const auto lookup = [&](char c, Ps1TextGlyph& glyph) {
        ++lookups;
        if (c == '?') return false;
        const bool narrow = c == '1';
        glyph = {narrow ? 14.f : 20.f, narrow ? 25.f : 24.f, narrow ? 8.f : 9.f,
                 narrow ? 13.f : 19.f, static_cast<std::int16_t>((c % 10) * 20), 32,
                 static_cast<std::int16_t>(narrow ? 14 : 20), 24, true, -1};
        return true;
    };
    const auto full = [&](const char* text, LinePacket* packets) {
        unsigned count = 0;
        const auto emit = [&](char, const Ps1TextGlyph& g, float x, float y) {
            assert(count < limit);
            LinePacket& p = packets[count];
            if (!TryBuildGlyphQuadTexels({x, y}, {g.width * style.Scale, g.height * style.Scale},
                {g.sourceX, g.sourceY, g.sourceWidth, g.sourceHeight},
                style.TextureWidth, style.TextureHeight, style.Viewport, p.Vertices)) return false;
            if (ClipPs1GlyphQuad(p.Vertices, style.Clip)) {
                p.PacketRevision = 1;
                p.Material = 57;
                ++count;
            }
            return true;
        };
        assert(LayoutPs1Text(text, __builtin_strlen(text), style.X, style.Y, style.LineHeight,
                             style.SpaceWidth, style.Scale, style.BoxWidth, style.Alignment, lookup, emit));
        return static_cast<std::uint16_t>(count);
    };
    LinePacket cache[limit]{}, scratch[limit]{}, expected[limit]{};
    std::uint16_t count = 0;
    std::int16_t low = 0, high = 0;
    const auto update = [&](const char* before, const char* after, unsigned available) {
        lookups = 0;
        return TryUpdatePs1TextLines(before, __builtin_strlen(before), after, __builtin_strlen(after),
                                     style, lookup, cache, count, low, high, scratch, available, 2);
    };
    const auto compare = [&](const char* before, const char* after) {
        count = full(before, cache);
        assert(update(before, after, limit));
        assert(count == full(after, expected));
        int top = 32767, bottom = -32768;
        for (unsigned i = 0; i < count; ++i) {
            assert(cache[i].Material == 57);
            assert(__builtin_memcmp(cache[i].Vertices, expected[i].Vertices, sizeof(cache[i].Vertices)) == 0);
            if (expected[i].Vertices[0].y < top) top = expected[i].Vertices[0].y;
            if (expected[i].Vertices[3].y > bottom) bottom = expected[i].Vertices[3].y;
        }
        assert(low == top && high == bottom);
    };

    const char* before = "01/10\n99\n31\nMAX\n1\n32\n0\n0";
    const char* after = "01/10\n100\n31\nMAX\n1\n32\n0\n0";
    for (auto align : {Ps1TextAlignment::Left, Ps1TextAlignment::Center, Ps1TextAlignment::Right}) {
        style.Alignment = align;
        compare(before, after);
        assert(cache[0].PacketRevision == 1 && cache[5].PacketRevision == 2);
        assert(cache[8].PacketRevision == 2);  // shifted following row
        compare(after, before);
        compare("1 \n\n--\n9\n", " 2\n7\n31\n\n");
        compare("99\n88\n9\n10", "100\n8\n\n111");
        compare("8\n33333333\n1", "1\n1 2?45 7\n2");
        compare("123456789\n2\n3", "987654321\n7\n ");
    }
    count = full("11\n2\n33", cache);
    assert(update("11\n2\n33", "11\n1\n33", limit));
    assert(lookups == 1);  // the changed row reuses its measured glyph
    assert(cache[0].PacketRevision == 1 && cache[2].PacketRevision == 2 && cache[3].PacketRevision == 1);

    count = full("7\n1", cache);
    assert(update("7\n1", "12345678\n1", limit));
    assert(lookups == 8);
    assert(update("12345678\n1", "123456789\n1", limit));
    assert(lookups == 18);  // long rows use the original two passes

    // Failure after staging a changed line must not expose any partially edited packets.
    LinePacket original[limit]{};
    count = full(before, cache);
    __builtin_memcpy(original, cache, sizeof(cache));
    const auto saved = count;
    assert(!update(before, after, saved));
    assert(!update(before, "7\n9", limit));
    assert(count == saved && __builtin_memcmp(original, cache, sizeof(cache)) == 0);
    count = full("1?\n9", cache);
    assert(!update("1?\n9", "12\n9", limit));
    style.Clip = {0, 0, 55, 240};
    compare("99\n33", "11\n33");
    style.Clip = {0, 0, 320, 19};
    count = full("99\n33", cache);
    assert(!update("99\n33", "91\n33", limit));
}

static void TestScreenRounding() {
    using namespace ui_geometry_detail;
    const auto reference = [](float value) {
        return static_cast<long>(value >= 0.0f ? value + 0.5f : value - 0.5f);
    };
    const auto check = [&](float x, float y, Ps1ScreenRect viewport) {
        const float px = x + static_cast<float>(viewport.x);
        const float py = y + static_cast<float>(viewport.y);
        const bool valid = std::isfinite(px) && std::isfinite(py) &&
            px >= -32768.0f && px <= 32767.0f && py >= -32768.0f && py <= 32767.0f;
        std::int16_t ox = 13, oy = 17;
        assert(ToScreen(x, y, viewport, ox, oy) == valid);
        if (valid) {
            assert(ox == reference(px) && oy == reference(py));
        } else {
            assert(ox == 13 && oy == 17);
        }
    };
    const Ps1ScreenRect screen{0, 0, 320, 240}, split{160, -120, 160, 120};
    // Include both neighbours of every half-pixel threshold. Adding 0.5f
    // to the float immediately below 0.5f itself rounds up to 1.0f.
    for (int i = -32769; i <= 32768; ++i) {
        const float half = static_cast<float>(i) + 0.5f;
        for (float x : {std::nextafter(half, -INFINITY), half, std::nextafter(half, INFINITY)}) {
            assert(Round(x) == reference(x));
            check(x, 0, screen);
            check(0, x, screen);
            check(x, -x, split);
        }
    }
    for (float x : {0.0f, -0.0f, -32768.0f, 32767.0f, 32768.0f, std::nextafter(-32768.f, -INFINITY),
                    std::nextafter(32767.f, INFINITY), 8388607.5f, 8388609.0f, -8388609.0f}) {
        assert(Round(x) == reference(x));
        check(x, 0, screen);
        check(0, x, screen);
    }
    // Sample the entire exponent range, including signed zeros, subnormals and NaNs.
    std::uint32_t bits = 0;
    for (unsigned i = 0; i < 100000; ++i) {
        bits = bits * 1664525u + 1013904223u;
        float x;
        __builtin_memcpy(&x, &bits, sizeof(x));
        assert(Finite(x) == std::isfinite(x));
        if (std::isfinite(x) && std::abs(x) < 1.0e9f) assert(Round(x) == reference(x));
        check(x, 0, screen);
        check(3, x, split);
    }
    for (float x : {INFINITY, -INFINITY, NAN}) {
        assert(!Finite(x));
        check(x, 2, screen);
    }
}

static void TestScreenFastPaths() {
    using ui_geometry_detail::UnrotatedScreenAxis;
    assert(UnrotatedScreenAxis(0, 0, 0, 1));
    assert(UnrotatedScreenAxis(1, -0.0f, 0, 0));
    assert(!UnrotatedScreenAxis(0, 0, std::nextafter(0.f, 1.f), 1));
    assert(!UnrotatedScreenAxis(0, .5f, 0, .5f));
    assert(!UnrotatedScreenAxis(INFINITY, 0, 0, 1));
    assert(!UnrotatedScreenAxis(0, 0, 0, NAN));

    Ps1UiVertex corners[4]{{-512, -256, 255, 255}, {511, -256, 0, 255},
                            {-512, 255, 255, 0}, {511, 255, 0, 0}};
    Ps1UiVertex split[16][4];
    std::uint16_t count = 0;
    assert(TrySplitGpuSafeSpriteQuad(corners, split, count) && count == 1);
    assert(__builtin_memcmp(corners, split[0], sizeof(corners)) == 0);
    corners[1].x = corners[3].x = 512;
    assert(TrySplitGpuSafeSpriteQuad(corners, split, count) && count == 4);
    corners[1].x = corners[3].x = 511;
    corners[2].y = corners[3].y = 256;
    assert(TrySplitGpuSafeSpriteQuad(corners, split, count) && count == 4);
}

int main() {
    TestScreenFastPaths();
    TestScreenRounding();
    TestMultilinePacketUpdates();
    TestRetainedRectangles();
    TestVisibleRectangleBounds();
    TestSpriteProjection();
    TestMovingTextLayout();
    // The final physical badge ignores the preceding camera's partial viewport and clip.
    {
        const Ps1ScreenRect partial{160, 120, 160, 120};
        const Ps1ScreenRect physical{0, 0, 320, 240};
        Ps1UiVertex sceneGlyph[4]{}, badgeGlyph[4]{};
        assert(TryBuildGlyphQuad({6, 6}, {4, 8}, {0, 0, 0.125f, 0.25f}, {128, 128}, partial, sceneGlyph));
        assert(sceneGlyph[0].x == 166 && sceneGlyph[0].y == 126);
        assert(TryBuildGlyphQuad({6, 6}, {4, 8}, {0, 0, 0.125f, 0.25f}, {128, 128}, physical, badgeGlyph));
        assert(badgeGlyph[0].x == 6 && badgeGlyph[0].y == 6);
        assert(badgeGlyph[2].y - badgeGlyph[0].y == 8);
        assert(!ClipPs1GlyphQuad(badgeGlyph, partial));
        assert(TryBuildGlyphQuad({6, 6}, {4, 8}, {0, 0, 0.125f, 0.25f}, {128, 128}, physical, badgeGlyph));
        assert(ClipPs1GlyphQuad(badgeGlyph, physical));
        Ps1UiTriangle background[2]{};
        std::uint16_t count = 0, fillCount = 0;
        assert(TryBuildRectTriangles({4, 4}, {30, 12}, {1, 1}, 0, 0, physical, background, 2, count, fillCount));
        assert(count == 2 && fillCount == 2);
        assert(background[0].a.x == 4 && background[0].a.y == 4);
    }
    TestTextRebuildAfterScrollAndClipChanges();
    TestGlyphRunOrderAndKey();
    // A mirrored, sheared quad keeps UVs on authored corners and the viewport offset.
    Ps1UiPoint affineCorners[4]{{30,20},{10,25},{38,60},{18,65}};
    Ps1UiVertex affineVertices[4]{};
    assert(TryBuildSpriteQuadFromCorners(affineCorners, {0,0,1,1}, {64,64}, {5,7,320,240}, affineVertices));
    assert(affineVertices[0].x == 35 && affineVertices[0].y == 27);
    assert(affineVertices[1].x == 15 && affineVertices[1].y == 32);
    assert(affineVertices[2].x == 43 && affineVertices[2].y == 67);
    assert(affineVertices[3].x == 23 && affineVertices[3].y == 72);
    assert(affineVertices[0].u == 0 && affineVertices[1].u == 63);
    assert(affineVertices[2].u == 0 && affineVertices[2].v == 63);
    Ps1SpriteGeometryCache affineCache;
    Ps1SpriteGeometryKey affineKey{
        nullptr, nullptr, {-20.0f, 5.0f, 8.0f, 40.0f, 30.0f, 20.0f}, {0.0f, 0.0f}, 0.0f,
        1, 1, {0.0f, 0.0f, 1.0f, 1.0f}, 64, 64, {5, 7, 320, 240}
    };
    affineKey.Drawable = &affineKey;
    affineCache.Remember(affineKey, affineVertices);
    assert(affineCache.TryGet(affineKey, affineVertices));
    affineKey.Affine[1] += 1.0f;
    assert(!affineCache.TryGet(affineKey, affineVertices));
    // Three-pixel rows start on alternating nibble boundaries in the shared payload.
    const std::uint8_t indices[] = {0x21, 0x43, 0x65};
    std::uint8_t firstRow[2]{}, secondRow[2]{};
    PackPs1Indexed4UploadRow(indices, 0, 3, firstRow);
    PackPs1Indexed4UploadRow(indices, 3, 3, secondRow);
    assert(firstRow[0] == 0x21 && firstRow[1] == 0x03);
    assert(secondRow[0] == 0x54 && secondRow[1] == 0x06);
    // The rotating authored backdrop previously crossed the GPU's vertical edge limit.
    unsigned oversizedFrames = 0;
    for (unsigned degrees = 0; degrees < 360; ++degrees) {
        const float angle = degrees * 3.14159265358979323846f / 180.0f;
        const float c = std::cos(angle), s = std::sin(angle);
        Ps1UiVertex backdrop[4]{}, safe[16][4]{};
        std::uint16_t count = 0;
        assert(TryBuildSpriteQuad({160.0f - 192.0f*c + 256.0f*s, 120.0f - 192.0f*s - 256.0f*c},
            {384.0f, 512.0f}, {1.0f, 1.0f}, angle, {0,0,1,1}, {256,256}, {0,0,320,240}, backdrop));
        assert(TrySplitGpuSafeSpriteQuad(backdrop, safe, count));
        if (count > 1) ++oversizedFrames;
        assert(count == 1 || count == 4);
        for (unsigned q = 0; q < count; ++q) for (unsigned a = 0; a < 4; ++a) for (unsigned b = a+1; b < 4; ++b) {
            assert(std::abs(safe[q][a].x-safe[q][b].x) <= 1023);
            assert(std::abs(safe[q][a].y-safe[q][b].y) <= 511);
        }
        assert(safe[0][0].x == backdrop[0].x && safe[0][0].y == backdrop[0].y);
        assert(safe[count-1][3].x == backdrop[3].x && safe[count-1][3].y == backdrop[3].y);
        assert(safe[0][0].u == 0 && safe[count-1][3].u == 255);
        if (count == 4) {
            assert(safe[0][1].x == safe[1][0].x && safe[0][1].y == safe[1][0].y);
            assert(safe[0][1].u == safe[1][0].u && safe[0][1].v == safe[1][0].v);
            assert(safe[0][2].x == safe[2][0].x && safe[0][2].v == safe[2][0].v);
        }
    }
    assert(oversizedFrames > 0 && oversizedFrames < 360);
    Ps1VramAllocator allocator;
    std::uint16_t textureX = 0;
    std::uint16_t textureY = 0;
    std::uint16_t paletteX = 0;
    std::uint16_t paletteY = 0;
    assert(allocator.TryAllocate(14, 27, textureX, textureY));
    assert(textureX == 320 && textureY == 0);
    assert(allocator.TryAllocateAligned(256, 1, 16, paletteX, paletteY));
    assert(paletteX == 336 && paletteY == 0);
    assert(paletteX >= textureX + 14 && paletteX % 16 == 0);
    assert(paletteX / 16 == 21);

    Ps1VramAllocator pageAllocator;
    std::uint16_t x = 0, y = 0;
    assert(pageAllocator.TryAllocate(14, 27, x, y) && x == 320);
    assert(pageAllocator.TryAllocateAligned(256, 1, 16, x, y) && x == 336);
    assert(pageAllocator.TryAllocate(14, 27, x, y) && x == 592);
    assert(pageAllocator.TryAllocateAligned(256, 1, 16, x, y) && x == 608);
    assert(pageAllocator.TryAllocateWithinHorizontalPage(64, 128, x, y));
    assert(x == 896 && y == 0 && x % 64 == 0);
    assert(pageAllocator.TryAllocateAligned(16, 1, 16, x, y) && x % 16 == 0);

    Ps1VramAllocator fontAtlasAllocator;
    // Direct-color pages reserve only their 16-bit words, without a CLUT.
    Ps1VramAllocator directColorAllocator;
    assert(directColorAllocator.TryAllocateWithinHorizontalPage(256, 256, 1, textureX, textureY));
    assert(textureX == 320 && textureY == 0);
    assert(directColorAllocator.UsedWords() == 256u * 256u && directColorAllocator.LiveCount() == 1);
    assert(!directColorAllocator.TryAllocateWithinHorizontalPage(257, 1, 1, x, y));
    assert(!directColorAllocator.TryAllocateWithinHorizontalPage(1, 257, 1, x, y));
    assert(directColorAllocator.Release(textureX, textureY, 256, 256));
    assert(directColorAllocator.UsedWords() == 0 && directColorAllocator.LiveCount() == 0);

    assert(fontAtlasAllocator.TryAllocateWithinHorizontalPage(16, 64, x, y));
    assert(fontAtlasAllocator.TryAllocateWithinHorizontalPage(16, 64, x, y));
    assert(fontAtlasAllocator.TryAllocateWithinHorizontalPage(64, 256, x, y));
    assert(x % 64 == 0 && y % 256 == 0);

    // 256 Indexed8 texels occupy 128 words, while TPAGE bases remain 64-word aligned.
    Ps1VramAllocator indexed8Allocator;
    assert(indexed8Allocator.TryAllocateWithinHorizontalPage(128, 256, 2, textureX, textureY));
    assert(textureX == 320 && textureY == 0 && textureX % 64 == 0);
    assert(textureX % 64 + 128 <= 128 && textureY % 256 + 256 <= 256);
    assert(indexed8Allocator.TryAllocateAligned(256, 1, 16, paletteX, paletteY));
    assert(indexed8Allocator.TryAllocateWithinHorizontalPage(64, 256, x, y));
    const auto neighbor = indexed8Allocator.GetRegion(2);
    for (unsigned i = 0; i < Ps1VramAllocator::Capacity; ++i) {
        const auto& a = indexed8Allocator.GetRegion(i);
        if (!a.width) continue;
        assert(a.x >= Ps1VramAllocator::FirstFreeColumn && a.x + a.width <= Ps1VramAllocator::VramWidth);
        assert(a.y + a.height <= Ps1VramAllocator::VramHeight);
        for (unsigned j = i + 1; j < Ps1VramAllocator::Capacity; ++j) {
            const auto& b = indexed8Allocator.GetRegion(j);
            if (b.width) assert(a.x + a.width <= b.x || b.x + b.width <= a.x ||
                                a.y + a.height <= b.y || b.y + b.height <= a.y);
        }
    }
    assert(indexed8Allocator.UsedWords() == 128u * 256u + 256u + 64u * 256u);
    assert(indexed8Allocator.Release(textureX, textureY, 128, 256));
    assert(indexed8Allocator.Release(paletteX, paletteY, 256, 1));
    assert(indexed8Allocator.TryAllocateWithinHorizontalPage(128, 256, 2, textureX, textureY));
    assert(textureX == 320 && textureY == 0);
    assert(indexed8Allocator.GetRegion(2).x == neighbor.x && indexed8Allocator.GetRegion(2).y == neighbor.y);
    const auto beforeInvalid = indexed8Allocator.UsedWords();
    assert(!indexed8Allocator.TryAllocateWithinHorizontalPage(129, 1, 2, x, y));
    assert(!indexed8Allocator.TryAllocateWithinHorizontalPage(65, 1, 4, x, y));
    assert(!indexed8Allocator.TryAllocateWithinHorizontalPage(65, 1, x, y));
    assert(!indexed8Allocator.TryAllocateWithinHorizontalPage(1, 257, 2, x, y));
    assert(!indexed8Allocator.TryAllocateWithinHorizontalPage(1, 1, 3, x, y));
    assert(indexed8Allocator.UsedWords() == beforeInvalid);

    // A partial 8bpp texture can cross the 64-word subdivision if U stays below 256.
    Ps1VramAllocator exactPageEdge;
    assert(exactPageEdge.TryAllocate(28, 256, x, y));
    assert(exactPageEdge.TryAllocateWithinHorizontalPage(100, 256, 2, x, y));
    assert(x == 348 && y == 0 && (x % 64 + 100) * 2 == 256);
    Ps1VramAllocator beyondPageEdge;
    assert(beyondPageEdge.TryAllocate(29, 256, x, y));
    assert(beyondPageEdge.TryAllocateWithinHorizontalPage(100, 256, 2, x, y));
    assert(x == 384 && y == 0 && x % 64 + 100 <= 128);
    Ps1VramAllocator verticalPageEdge;
    assert(verticalPageEdge.TryAllocate(704, 1, x, y));
    assert(verticalPageEdge.TryAllocateWithinHorizontalPage(128, 256, 2, x, y));
    assert(x == 320 && y == 256);

    Ps1UiVertex quad[4]{};
    const Ps1ScreenRect full{0, 0, 320, 240};
    assert(TryBuildSpriteQuad({20.0f, 30.0f}, {26.0f, 27.0f}, {1.0f, 1.0f}, 0.0f,
                              {0.0f, 0.0f, 1.0f, 1.0f}, {26.0f, 27.0f}, full, quad));
    assert(quad[0].x == 20 && quad[0].y == 30);
    assert(quad[1].x == 46 && quad[1].y == 30);
    assert(quad[2].x == 20 && quad[2].y == 57);
    assert(quad[0].u == 0 && quad[0].v == 0);
    assert(quad[1].u == 25 && quad[2].v == 26);
    assert(TryBuildSpriteQuad({0.0f, 0.0f}, {26.0f, 27.0f}, {1.0f, 1.0f}, 0.0f,
                              {0.25f, 0.25f, 0.5f, 0.5f}, {26.0f, 27.0f}, full, quad));
    assert(quad[0].u == 6 && quad[0].v == 7 && quad[1].u == 19 && quad[2].v == 20);

    const Ps1ScreenRect offset{160, 120, 160, 120};
    assert(TryBuildSpriteQuad({1.0f, 2.0f}, {2.0f, 2.0f}, {1.0f, 1.0f}, 0.0f,
                              {0.0f, 0.0f, 1.0f, 1.0f}, {2.0f, 2.0f}, offset, quad));
    assert(quad[0].x == 161 && quad[0].y == 122);
    assert(!TryBuildSpriteQuad({0.0f, 0.0f}, {0.0f, 2.0f}, {1.0f, 1.0f}, 0.0f,
                               {0.0f, 0.0f, 1.0f, 1.0f}, {2.0f, 2.0f}, full, quad));

    assert(TryBuildSpriteQuad({10.0f, 10.0f}, {2.0f, 2.0f}, {1.0f, 1.0f}, 1.57079632679f,
                              {0.0f, 0.0f, 1.0f, 1.0f}, {2.0f, 2.0f}, full, quad));
    assert(quad[0].x == 10 && quad[0].y == 10);
    assert(quad[1].x == 10 && quad[1].y == 12);
    assert(quad[2].x == 8 && quad[2].y == 10);
    // Parent center (640,360), child local (-768,-768), rotated 90 degrees.
    assert(TryBuildSpriteQuad({1408.0f, -408.0f}, {1536.0f, 1536.0f}, {1.0f, 1.0f}, 1.57079632679f,
                              {0.0f, 0.0f, 1.0f, 1.0f}, {256.0f, 256.0f}, full, quad));
    assert((quad[0].x + quad[3].x) / 2 == 640);
    assert((quad[0].y + quad[3].y) / 2 == 360);
    assert(TryBuildGlyphQuadTexels({10, 20}, {10, 10}, {40, 50, 20, 20}, 256, 256, full, quad));
    assert(ClipPs1GlyphQuad(quad, {12, 22, 6, 6}));
    assert(quad[0].x == 12 && quad[0].y == 22 && quad[0].u == 44 && quad[0].v == 54);
    assert(quad[3].x == 18 && quad[3].y == 28 && quad[3].u == 56 && quad[3].v == 66);
    assert(!ClipPs1GlyphQuad(quad, {0, 0, 5, 5}));

    // The font's L occupies texels (41..45, 33..41). At 1:1 size, each
    // destination pixel must sample its matching texel, including the last row
    // and column. The GPU starts UV interpolation at a half-texel and truncates.
    assert(TryBuildGlyphQuad({10.0f, 20.0f}, {5.0f, 9.0f},
                             {41.0f / 256.0f, 33.0f / 128.0f, 5.0f / 256.0f, 9.0f / 128.0f},
                             {256.0f, 128.0f}, full, quad));
    assert(quad[0].x == 10 && quad[0].y == 20 && quad[3].x == 15 && quad[3].y == 29);
    for (int pixel = 0; pixel < 5; ++pixel) {
        const int sampledU = static_cast<int>(quad[0].u + 0.5f +
            (quad[1].u - quad[0].u) * static_cast<float>(pixel) / 5.0f);
        assert(sampledU == 41 + pixel);
    }
    for (int pixel = 0; pixel < 9; ++pixel) {
        const int sampledV = static_cast<int>(quad[0].v + 0.5f +
            (quad[2].v - quad[0].v) * static_cast<float>(pixel) / 9.0f);
        assert(sampledV == 33 + pixel);
    }

    // Cached texel bounds must produce the same destination and UV vertices as normalized metrics.
    Ps1GlyphTexelRect cachedGlyph{};
    assert(TryResolveGlyphTexels({41.0f / 256.0f, 33.0f / 128.0f, 5.0f / 256.0f, 9.0f / 128.0f},
                                 {256.0f, 128.0f}, cachedGlyph));
    Ps1UiVertex cachedQuad[4]{};
    assert(TryBuildGlyphQuadTexels({10.0f, 20.0f}, {5.0f, 9.0f}, cachedGlyph, 256, 128, full, cachedQuad));
    for (unsigned i = 0; i < 4; ++i) {
        assert(cachedQuad[i].x == quad[i].x && cachedQuad[i].y == quad[i].y);
        assert(cachedQuad[i].u == quad[i].u && cachedQuad[i].v == quad[i].v);
    }

    // UV 256 wraps to zero on the GPU; a one-texel edge glyph must stay on 255.
    assert(TryBuildGlyphQuad({0.0f, 0.0f}, {1.0f, 1.0f},
                             {255.0f / 256.0f, 127.0f / 128.0f, 1.0f / 256.0f, 1.0f / 128.0f},
                             {256.0f, 128.0f}, full, quad));
    assert(quad[0].u == 255 && quad[1].u == 255 && quad[0].v == 127 && quad[2].v == 128);
    assert(TryResolveGlyphTexels({255.0f / 256.0f, 127.0f / 128.0f, 1.0f / 256.0f, 1.0f / 128.0f},
                                 {256.0f, 128.0f}, cachedGlyph));
    assert(TryBuildGlyphQuadTexels({0.0f, 0.0f}, {1.0f, 1.0f}, cachedGlyph, 256, 128, full, cachedQuad));
    for (unsigned i = 0; i < 4; ++i) {
        assert(cachedQuad[i].x == quad[i].x && cachedQuad[i].y == quad[i].y);
        assert(cachedQuad[i].u == quad[i].u && cachedQuad[i].v == quad[i].v);
    }
    Ps1UiTriangle triangles[64]{};
    std::uint16_t count = 0;
    std::uint16_t fillCount = 0;
    assert(TryBuildRectTriangles({10.0f, 10.0f}, {20.0f, 12.0f}, {1.0f, 1.0f}, 0.0f, 0.0f,
                                 full, triangles, 64, count, fillCount));
    assert(count == 2 && fillCount == 2);
    assert(triangles[0].a.x == 10 && triangles[0].a.y == 10);
    assert(triangles[0].b.x == 30 && triangles[0].b.y == 10);
    assert(triangles[0].c.x == 30 && triangles[0].c.y == 22);
    assert(triangles[1].c.x == 10 && triangles[1].c.y == 22);
    assert(TryBuildRectTriangles({10.0f, 10.0f}, {20.0f, 12.0f}, {1.0f, 1.0f}, 0.0f, 2.0f,
                                 full, triangles, 64, count, fillCount));
    assert(count == 10 && fillCount == 2);
    assert(triangles[0].a.x == 12 && triangles[0].a.y == 12);
    assert(triangles[0].b.x == 28 && triangles[0].b.y == 12);
    assert(triangles[0].c.x == 28 && triangles[0].c.y == 20);
    assert(triangles[2].a.x == 10 && triangles[2].a.y == 10);
    assert(triangles[2].b.x == 30 && triangles[2].b.y == 10);
    assert(TryBuildRectTriangles({10.0f, 10.0f}, {20.0f, 12.0f}, {2.0f, 0.5f}, 0.0f, 0.0f,
                                 offset, triangles, 64, count, fillCount));
    assert(triangles[0].a.x == 170 && triangles[0].a.y == 130);
    assert(triangles[0].b.x == 210 && triangles[0].b.y == 130);
    assert(triangles[0].c.x == 210 && triangles[0].c.y == 136);
    assert(TryBuildRectTriangles({10.0f, 10.0f}, {20.0f, 12.0f}, {1.0f, 1.0f}, 1.57079632679f, 0.0f,
                                 full, triangles, 64, count, fillCount));
    assert(std::abs(triangles[0].a.x - 26) <= 1 && std::abs(triangles[0].a.y - 6) <= 1);
    assert(std::abs(triangles[0].b.x - 26) <= 1 && std::abs(triangles[0].b.y - 26) <= 1);
    assert(TryBuildRectTriangles({10.0f, 10.0f}, {0.0f, 12.0f}, {1.0f, 1.0f}, 0.0f, 0.0f,
                                 full, triangles, 64, count, fillCount));
    assert(count == 0 && fillCount == 0);
    // The persistent loading fill starts empty, then reaches one and two pixels with a
    // visible one-pixel border. Every intermediate progress value is valid geometry.
    for (int progressWidth = 0; progressWidth <= 256; ++progressWidth) {
        assert(TryBuildRectTriangles({32.0f, 224.0f}, {static_cast<float>(progressWidth), 7.0f},
            {1.0f, 1.0f}, 0.0f, 1.0f, full, triangles, 64, count, fillCount));
        assert(count == (progressWidth == 0 ? 0 : progressWidth <= 2 ? 2 : 10));
        assert(fillCount == (progressWidth <= 2 ? 0 : 2));
        if (progressWidth == 1 || progressWidth == 2) {
            assert(triangles[0].a.x == 32 && triangles[0].a.y == 224);
            assert(triangles[0].b.x == 32 + progressWidth && triangles[0].c.y == 231);
            assert(triangles[1].a.x == triangles[0].a.x && triangles[1].c.x == 32);
        }
    }
    assert(TryBuildRectTriangles({10, 10}, {12, 1}, {1, 1}, 0, 1,
        full, triangles, 64, count, fillCount));
    assert(count == 2 && fillCount == 0);
    assert(TryBuildRectTriangles({10, 10}, {12, 0}, {1, 1}, 0, 1,
        full, triangles, 64, count, fillCount));
    assert(count == 0 && fillCount == 0);
    // Empty shapes still reject bad parameters rather than bypassing validation.
    assert(!TryBuildRectTriangles({10, 10}, {-1, 0}, {1, 1}, 0, 1,
        full, triangles, 64, count, fillCount));
    assert(!TryBuildRectTriangles({10, 10}, {0, 12}, {0, 1}, 0, 1,
        full, triangles, 64, count, fillCount));
    assert(!TryBuildRectTriangles({10, 10}, {0, 12}, {1, 1}, 0, -1,
        full, triangles, 64, count, fillCount));
    assert(!TryBuildRectTriangles({NAN, 10}, {0, 12}, {1, 1}, 0, 1,
        full, triangles, 64, count, fillCount));
    assert(!TryBuildRectTriangles({10, 10}, {0, 12}, {1, 1}, NAN, 1,
        full, triangles, 64, count, fillCount));
    assert(!TryBuildRectTriangles({10, 10}, {0, 12}, {1, 1}, 0, 1,
        {0, 0, 0, 240}, triangles, 64, count, fillCount));
    assert(!TryBuildRectTriangles({10, 10}, {1, 12}, {1, 1}, 0, 1,
        full, triangles, 1, count, fillCount));
    assert(count == 0 && fillCount == 0);
    assert(TryBuildRoundedRectTriangles({10.0f, 10.0f}, {20.0f, 12.0f}, {1.0f, 1.0f}, 0.0f, 0.0f, 0.0f, 0x0f,
                                        full, triangles, 64, count, fillCount));
    assert(count == 2);
    assert(fillCount == count);
    assert(triangles[0].a.x == 10 && triangles[0].a.y == 10);
    assert(TryBuildRoundedRectTriangles({10.0f, 10.0f}, {20.0f, 12.0f}, {1.0f, 1.0f}, 0.0f, 100.0f, 0.0f, 0x0f,
                                        full, triangles, 64, count, fillCount));
    assert(count > 2);
    assert(TryBuildRoundedRectTriangles({10.0f, 10.0f}, {20.0f, 12.0f}, {1.0f, 1.0f}, 0.0f, 4.0f, 0.0f, 0x01,
                                        full, triangles, 64, count, fillCount));
    assert(count > 2);
    assert(TryBuildRoundedRectTriangles({10.0f, 10.0f}, {20.0f, 12.0f}, {1.0f, 1.0f}, 0.0f, 6.0f, 2.0f, 0x0f,
                                        full, triangles, 64, count, fillCount));
    assert(count == 46 && fillCount == 14);
    assert(TryBuildRoundedRectTriangles({10.0f, 10.0f}, {20.0f, 12.0f}, {1.0f, 1.0f}, 0.0f, 6.0f, 0.0f, 0x0f,
                                        full, triangles, 64, count, fillCount));
    assert(count == 14 && triangles[0].a.x == 10 && triangles[0].a.y == 16);
    assert(triangles[0].b.x == 11 && triangles[0].b.y == 13);
    assert(triangles[0].c.x == 13 && triangles[0].c.y == 11);
    assert(!TryBuildRoundedRectTriangles({10.0f, 10.0f}, {0.0f, 12.0f}, {1.0f, 1.0f}, 0.0f, 0.0f, 0.0f, 0x0f,
                                         full, triangles, 64, count, fillCount));

    Ps1RoundedRectGeometryCache shapeCache;
    const Ps1UiTriangle* cachedTriangles = nullptr;
    bool reused = true;
    assert(shapeCache.TryGet({10.0f, 10.0f}, {20.0f, 12.0f}, {1.0f, 1.0f}, 0.0f, 6.0f, 2.0f,
                             0x0f, full, cachedTriangles, count, fillCount, reused));
    assert(!reused && count == 46 && fillCount == 14);
    const Ps1UiTriangle* firstShape = cachedTriangles;
    assert(shapeCache.TryGet({10.0f, 10.0f}, {20.0f, 12.0f}, {1.0f, 1.0f}, 0.0f, 6.0f, 2.0f,
                             0x0f, full, cachedTriangles, count, fillCount, reused));
    assert(reused && cachedTriangles == firstShape);
    assert(shapeCache.TryGet({12.0f, 10.0f}, {20.0f, 12.0f}, {1.0f, 1.0f}, 0.0f, 6.0f, 2.0f,
                             0x0f, full, cachedTriangles, count, fillCount, reused));
    assert(!reused && cachedTriangles[0].a.x == firstShape[0].a.x + 2);
    assert(shapeCache.TryGet({10.0f, 10.0f}, {20.0f, 12.0f}, {1.0f, 1.0f}, 0.0f, 6.0f, 2.0f,
                             0x0f, offset, cachedTriangles, count, fillCount, reused));
    assert(!reused && cachedTriangles[0].a.x == firstShape[0].a.x + offset.x);

    std::uint16_t first = 0;
    std::uint16_t second = 0;
    assert(TryMapRenderOrder(1, first));
    assert(TryMapRenderOrder(2, second));
    assert(first > second);
    bool semiTransparent = true;
    assert(TryMapAlphaToBlend(0, semiTransparent) && !semiTransparent);
    assert(TryMapAlphaToBlend(1, semiTransparent) && semiTransparent);
    assert(TryMapAlphaToBlend(128, semiTransparent) && semiTransparent);
    assert(TryMapAlphaToBlend(254, semiTransparent) && semiTransparent);
    assert(TryMapAlphaToBlend(255, semiTransparent) && !semiTransparent);

    Ps1SpriteGeometryCache spriteCache;
    const Ps1SpriteGeometryKey spriteKey{
        reinterpret_cast<const void*>(1), reinterpret_cast<const void*>(2),
        {1.0f, 0.0f, 0.0f, 1.0f, 10.0f, 20.0f}, {0.5f, 0.5f}, 0.0f,
        26, 27, {0.0f, 0.0f, 1.0f, 1.0f}, 14, 27, full
    };
    Ps1UiVertex spriteQuad[4]{};
    assert(TryBuildSpriteQuad({10.0f, 20.0f}, {26.0f, 27.0f}, {1.0f, 1.0f}, 0.0f,
                              spriteKey.Source, {14.0f, 27.0f}, full, spriteQuad));
    Ps1UiVertex reusedSprite[4]{};
    assert(!spriteCache.TryGet(spriteKey, reusedSprite));
    spriteCache.Remember(spriteKey, spriteQuad);
    assert(spriteCache.TryGet(spriteKey, reusedSprite));
    for (unsigned i = 0; i < 4; ++i) {
        assert(reusedSprite[i].x == spriteQuad[i].x && reusedSprite[i].y == spriteQuad[i].y);
        assert(reusedSprite[i].u == spriteQuad[i].u && reusedSprite[i].v == spriteQuad[i].v);
    }
    Ps1SpriteGeometryKey changed = spriteKey;
    // Every affine coefficient participates, including ancestor shear and mirrored axes.
    for (unsigned index = 0; index < 6; ++index) {
        changed = spriteKey;
        changed.Affine[index] += 0.25f;
        assert(!spriteCache.TryGet(changed, reusedSprite));
    }
    for (unsigned index = 0; index < 2; ++index) {
        changed = spriteKey;
        changed.Pivot[index] += 0.25f;
        assert(!spriteCache.TryGet(changed, reusedSprite));
    }
    changed = spriteKey;
    changed.RotationRadians = 0.5f;
    assert(!spriteCache.TryGet(changed, reusedSprite));
    changed = spriteKey;
    changed.Source.x = 0.25f;
    assert(!spriteCache.TryGet(changed, reusedSprite));
    changed = spriteKey;
    changed.SizeX = 25;
    assert(!spriteCache.TryGet(changed, reusedSprite));
    changed = spriteKey;
    changed.SizeY = 28;
    assert(!spriteCache.TryGet(changed, reusedSprite));
    changed = spriteKey;
    changed.Viewport.x = 160;
    assert(!spriteCache.TryGet(changed, reusedSprite));
    changed = spriteKey;
    changed.TextureWidth = 28;
    assert(!spriteCache.TryGet(changed, reusedSprite));
    assert(spriteCache.TryGet(spriteKey, reusedSprite));
    spriteCache.Remember(changed, spriteQuad);
    assert(!spriteCache.TryGet(spriteKey, reusedSprite));
    assert(spriteCache.TryGet(changed, reusedSprite));
    return 0;
}
