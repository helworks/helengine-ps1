#pragma once

#include <cstdint>

namespace helengine::ps1 {

/** Authored normalized UV, retained separately from the GTE's fixed-point positions. */
struct Ps1MeshUv { float U; float V; };

/** Borrowed texture-page description. Its owning material retains the VRAM allocation. */
struct Ps1MeshTexture {
    std::uint16_t Width, Height, VramX, VramY, ClutX, ClutY, PixelsPerWord;
};

/** Validates the complete image against the GPU's 256 by 256 sampling page. */
inline bool IsPs1MeshTextureValid(const Ps1MeshTexture& texture) {
    if (texture.Width == 0 || texture.Height == 0 || texture.VramX >= 1024 || texture.VramY >= 512 ||
        (texture.PixelsPerWord != 1 && texture.PixelsPerWord != 2 && texture.PixelsPerWord != 4)) return false;
    const unsigned baseU = (texture.VramX % 64u) * texture.PixelsPerWord;
    const unsigned baseV = texture.VramY % 256u;
    const unsigned widthInWords = (texture.Width + texture.PixelsPerWord - 1u) / texture.PixelsPerWord;
    const unsigned paletteEntries = texture.PixelsPerWord == 4 ? 16u : 256u;
    return baseU + texture.Width <= 256u && baseV + texture.Height <= 256u &&
           texture.VramX + widthInWords <= 1024u && texture.VramY + texture.Height <= 512u &&
           (texture.PixelsPerWord == 1 || (texture.ClutX % 16u == 0 && texture.ClutX + paletteEntries <= 1024u && texture.ClutY < 512));
}

/** Binary32 magnitude order is monotonic on [0,1]. Accept either signed zero. */
inline std::uint32_t Ps1UvBits(float value) {
    std::uint32_t bits;
    __builtin_memcpy(&bits, &value, sizeof(bits));
    return bits == 0x80000000u ? 0 : bits;
}

inline bool IsPs1MeshUvValid(const Ps1MeshUv& uv) {
    return Ps1UvBits(uv.U) <= 0x3f800000u && Ps1UvBits(uv.V) <= 0x3f800000u;
}

/** Mesh corners already address the first or last texel. Interior values keep the authored rounding. */
inline unsigned Ps1Texel(float value, unsigned size) {
    const auto bits = Ps1UvBits(value);
    if (!bits) return 0;
    if (bits == 0x3f800000u) return size - 1;
    return static_cast<unsigned>(value * (size - 1) + 0.5f);
}

inline void BuildValidatedPs1MeshUv(const Ps1MeshUv& uv, const Ps1MeshTexture& texture,
                                    std::uint8_t& u, std::uint8_t& v) {
    u = static_cast<std::uint8_t>((texture.VramX % 64u) * texture.PixelsPerWord + Ps1Texel(uv.U, texture.Width));
    v = static_cast<std::uint8_t>(texture.VramY % 256u + Ps1Texel(uv.V, texture.Height));
}

/** Maps image endpoints to valid texel centers, never wrapping UV 1 onto an adjacent allocation. */
inline bool TryBuildPs1MeshUv(const Ps1MeshUv& uv, const Ps1MeshTexture& texture,
                             std::uint8_t& u, std::uint8_t& v) {
    if (!IsPs1MeshTextureValid(texture) || !IsPs1MeshUvValid(uv)) return false;
    BuildValidatedPs1MeshUv(uv, texture, u, v);
    return true;
}

/** PS1 modulation has unity at 128, so authored/GTE 255 must be halved for textured primitives. */
inline std::uint8_t Ps1TextureModulation(std::uint8_t channel) {
    return static_cast<std::uint8_t>((static_cast<unsigned>(channel) + 1u) / 2u);
}

}  // namespace helengine::ps1
