#pragma once

#include "platform/ps1/rendering/Ps1AuthoredUiGeometry.hpp"

namespace helengine::ps1 {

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
    };

    static constexpr unsigned Capacity = 18;

    /// A miss writes directly to its slot. A failed build invalidates that slot.
    /// Out-of-cache shapes use caller storage and retain the same packet limits.
    const Mesh* Resolve(unsigned index, const Key& key, Mesh& scratch) {
        Entry* slot = index < Capacity ? &Slots[index] : nullptr;
        if (slot && slot->Inputs.Viewport.width > 0 &&
            __builtin_memcmp(&key, &slot->Inputs, sizeof(Key)) == 0) return &slot->Output;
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
    struct Entry { Key Inputs; Mesh Output; };
    Entry Slots[Capacity]{};
};

}  // namespace helengine::ps1
