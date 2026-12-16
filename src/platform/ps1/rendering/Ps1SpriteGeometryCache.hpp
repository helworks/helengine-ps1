#pragma once

#include <cstddef>
#include <cstdint>

#include "platform/ps1/rendering/Ps1AuthoredUiGeometry.hpp"

namespace helengine::ps1 {

/// <summary>Captures unresolved geometry inputs so a cache hit can avoid local rotation and corner transforms.</summary>
struct Ps1SpriteGeometryKey {
    const void* Drawable = nullptr;
    const void* Texture = nullptr;
    /// <summary>Stores M11, M12, M21, M22, M41 and M42 from the cached world matrix, including inherited shear and reflection.</summary>
    float Affine[6]{};
    /// <summary>Stores the authored local pivot before it is multiplied by sprite size.</summary>
    float Pivot[2]{};
    /// <summary>Invalidates local trigonometry when the sprite's own rotation changes.</summary>
    float RotationRadians = 0.0f;
    std::int32_t SizeX = 0;
    std::int32_t SizeY = 0;
    Ps1UiRectF Source{};
    std::uint16_t TextureWidth = 0;
    std::uint16_t TextureHeight = 0;
    Ps1ScreenRect Viewport{};
};

// A locally unrotated sprite has only two distinct X and Y values.
// Keep Core's multiply-add order even when the parent reflects or shears it.
inline bool TryProjectUnrotatedSprite(const Ps1SpriteGeometryKey& key, Ps1UiPoint (&corners)[4]) {
    if (key.RotationRadians != 0.0f || key.SizeX <= 0 || key.SizeY <= 0) return false;
    const float width = static_cast<float>(key.SizeX), height = static_cast<float>(key.SizeY);
    const float left = -key.Pivot[0] * width, top = -key.Pivot[1] * height;
    const float right = left + width, bottom = top + height;
    const float* m = key.Affine;
    const Ps1UiPoint x0{left * m[0], left * m[1]}, x1{right * m[0], right * m[1]};
    const Ps1UiPoint y0{top * m[2], top * m[3]}, y1{bottom * m[2], bottom * m[3]};
    const auto project = [&](Ps1UiPoint x, Ps1UiPoint y) {
        return Ps1UiPoint{x.x + y.x + m[4], x.y + y.y + m[5]};
    };
    corners[0] = project(x0, y0);
    corners[1] = project(x1, y0);
    corners[2] = project(x0, y1);
    corners[3] = project(x1, y1);
    return true;
}

inline bool SpriteWorldIsTranslation(const Ps1SpriteGeometryKey& key) {
    const float* m = key.Affine;
    return m[0] == 1.0f && m[1] == 0.0f && m[2] == 0.0f && m[3] == 1.0f;
}

// Keeps static sprite geometry without retaining generated-Core objects or allocating per frame.
class Ps1SpriteGeometryCache {
public:
    static constexpr std::size_t Capacity = 8;

    bool TryGet(const Ps1SpriteGeometryKey& key, Ps1UiVertex (&vertices)[4]) const {
        for (const Entry& entry : Entries) {
            if (entry.Occupied && Equal(entry.Key, key)) {
                __builtin_memcpy(vertices, entry.Vertices, sizeof(entry.Vertices));
                return true;
            }
        }
        return false;
    }

    void Remember(const Ps1SpriteGeometryKey& key, const Ps1UiVertex (&vertices)[4]) {
        Entry* slot = nullptr;
        for (Entry& entry : Entries) {
            if (entry.Occupied && entry.Key.Drawable == key.Drawable) {
                slot = &entry;
                break;
            }
            if (!entry.Occupied && slot == nullptr) slot = &entry;
        }
        if (slot == nullptr) {
            slot = &Entries[NextSlot];
            NextSlot = (NextSlot + 1u) % Capacity;
        }
        slot->Key = key;
        __builtin_memcpy(slot->Vertices, vertices, sizeof(slot->Vertices));
        slot->Occupied = true;
    }

private:
    struct Entry {
        Ps1SpriteGeometryKey Key{};
        Ps1UiVertex Vertices[4]{};
        bool Occupied = false;
    };

    static bool Equal(const Ps1SpriteGeometryKey& a, const Ps1SpriteGeometryKey& b) {
        return a.Drawable == b.Drawable && a.Texture == b.Texture
            && __builtin_memcmp(a.Affine, b.Affine, sizeof(a.Affine)) == 0
            && __builtin_memcmp(a.Pivot, b.Pivot, sizeof(a.Pivot)) == 0
            && __builtin_memcmp(&a.RotationRadians, &b.RotationRadians, sizeof(a.RotationRadians)) == 0
            && a.SizeX == b.SizeX && a.SizeY == b.SizeY
            && __builtin_memcmp(&a.Source, &b.Source, sizeof(a.Source)) == 0
            && a.TextureWidth == b.TextureWidth && a.TextureHeight == b.TextureHeight
            && a.Viewport.x == b.Viewport.x && a.Viewport.y == b.Viewport.y
            && a.Viewport.width == b.Viewport.width && a.Viewport.height == b.Viewport.height;
    }

    Entry Entries[Capacity]{};
    std::size_t NextSlot = 0;
};

} // namespace helengine::ps1
