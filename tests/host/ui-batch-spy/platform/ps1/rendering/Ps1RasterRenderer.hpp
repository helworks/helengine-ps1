#pragma once

#include "platform/ps1/rendering/Ps1AuthoredUiGeometry.hpp"
#include "psyqo/primitives/common.hh"

#include <cassert>
#include <vector>

// Observe what the native batch hands the raster renderer. The existing
// Ps1UiPacketCacheTests cover both parity buffers and the real OT insertion.
namespace psyqo {
struct GPU {
    unsigned Uploads = 0;
    Rect Last{};
    void uploadToVRAM(const std::uint16_t*, Rect region) { ++Uploads; Last = region; }
};
}

namespace helengine::ps1 {
struct Ps1FrameContext {
    struct Draw {
        Ps1UiVertex a, b, c;
        std::uint32_t revision, color;
        unsigned layer;
        bool sprite, semi, add;
    };
    std::vector<Draw> Commands;
    unsigned Limit = 512;
    bool Building = true;
    bool IsBuilding() const { return Building; }
};

struct Ps1RasterRenderer {
    static bool QueueAuthoredUiTriangle(Ps1FrameContext& frame, const Ps1UiVertex (&v)[4],
                                        psyqo::Color tint, bool semi, std::uint16_t layer) {
        if (frame.Commands.size() >= frame.Limit) return false;
        frame.Commands.push_back({v[0], v[1], v[2], 0, tint.packed, layer, false, semi, false});
        return true;
    }
    template<class T>
    static unsigned QueueAuthoredUiSprites(Ps1FrameContext& frame, const T* const* order, unsigned count) {
        unsigned n = 0;
        for (; n < count && frame.Commands.size() < frame.Limit; ++n) {
            const auto& p = *order[count - 1 - n];
            assert(p.Texture && p.IsTextured() && p.Texture->PixelsPerWord() == 1);
            frame.Commands.push_back({p.Vertices[0], p.Vertices[1], p.Vertices[2], p.PacketRevision,
                                      p.Color.packed, p.Bucket, true, p.SemiTransparent, p.Additive});
        }
        return n;
    }
};
} // namespace helengine::ps1
