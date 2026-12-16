#pragma once

#include "platform/ps1/rendering/Ps1AuthoredUiGeometry.hpp"

namespace helengine::ps1 {

// Solid GPU packets consume XY only. Keep the UI entry's unused UVs and
// fourth vertex untouched, including when reusing a textured queue slot.
inline void CopyPs1FlatPositions(const Ps1UiTriangle& src, Ps1UiVertex (&dst)[4]) {
    dst[0].x = src.a.x;
    dst[0].y = src.a.y;
    dst[1].x = src.b.x;
    dst[1].y = src.b.y;
    dst[2].x = src.c.x;
    dst[2].y = src.c.y;
}

/// A slot belongs to a draw position, never to the lifetime of a scene object.
/// All inputs used by TryBuildRectTriangles are compared before reusing geometry.
class Ps1RectGeometryCache {
public:
    struct Key {
        Ps1UiPoint Position;
        Ps1UiPoint Scale;
        std::int32_t Width, Height;
        float Rotation, Border;
        Ps1ScreenRect Viewport;
    };

    struct Mesh {
        Ps1UiTriangle Triangles[10];
        std::uint16_t Count, FillCount;

        // TryBuildRectTriangles emits a pair covering four corners first.
        // A visible ring also includes those inner corners and the four
        // outer ones, even if its fill is transparent. Empty meshes are skipped.
        void VerticalBounds(bool drawBorder, std::int16_t& low, std::int16_t& high) const {
            low = high = Triangles[0].a.y;
            const auto include = [&](std::int16_t y) {
                if (y < low) low = y;
                if (y > high) high = y;
            };
            include(Triangles[0].b.y);
            include(Triangles[0].c.y);
            include(Triangles[1].c.y);
            if (drawBorder && Count > 2u) {
                for (unsigned i = 2; i < Count; i += 2) include(Triangles[i].a.y);
            }
        }
    };

    static constexpr unsigned Capacity = 18;

    /// A miss writes directly to its slot. A failed build invalidates that slot.
    /// Out-of-cache shapes use caller storage and retain the same packet limits.
    const Mesh* Resolve(unsigned index, const Key& key, Mesh& scratch) {
        Entry* slot = index < Capacity ? &Slots[index] : nullptr;
        if (slot && slot->Inputs.Viewport.width > 0 &&
            SameKey(key, slot->Inputs)) return &slot->Output;
        Mesh& mesh = slot ? slot->Output : scratch;
        if (slot) slot->Inputs.Viewport.width = 0;
        if (!TryBuildRectTriangles(key.Position, {static_cast<float>(key.Width), static_cast<float>(key.Height)},
                                   key.Scale, key.Rotation, key.Border, key.Viewport,
                                   mesh.Triangles, 10, mesh.Count, mesh.FillCount)) return nullptr;
        if (slot) slot->Inputs = key;
        return &mesh;
    }

private:
    static_assert(sizeof(Key) == 40, "Geometry keys must not contain padding");
    // The PS1 libc memcmp walks one byte at a time. Compare aligned words,
    // preserving the bit pattern of floats without aliasing through a cast.
    static bool SameKey(const Key& a, const Key& b) {
        static_assert(alignof(Key) >= alignof(std::uint32_t));
        const auto* left = reinterpret_cast<const unsigned char*>(&a);
        const auto* right = reinterpret_cast<const unsigned char*>(&b);
        static_assert(sizeof(Key) % 8 == 0);
        // Both objects are aligned and every offset is a multiple of four.
        // Keep that fact across pointer arithmetic so MIPS can use lw.
        const auto word = [](const unsigned char* bytes) {
            std::uint32_t value;
            __builtin_memcpy(&value, __builtin_assume_aligned(bytes, alignof(Key)), sizeof(value));
            return value;
        };
        for (unsigned i = 0; i < sizeof(Key); i += 8) {
            const auto first = word(left + i) ^ word(right + i);
            const auto second = word(left + i + 4) ^ word(right + i + 4);
            if ((first | second) != 0) return false;
        }
        return true;
    }

    struct Entry { Key Inputs; Mesh Output; };
    Entry Slots[Capacity]{};
};

}  // namespace helengine::ps1
