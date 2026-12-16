#pragma once

#include <cstdint>

namespace helengine::ps1 {

/** Maps the bounded signed camera depth interval into the 256-entry OT. */
class Ps1DepthBucket final {
  public:
    static constexpr std::uint16_t UiBucketCount = 256;
    static constexpr std::uint16_t SceneBucketOffset = UiBucketCount;
    static constexpr std::uint16_t CombinedBucketCount = UiBucketCount * 2u;
    /** Legacy interval retained only by the standalone fixed-pose GPU diagnostics. Authored cameras supply their own range. */
    static constexpr std::int32_t MinimumDepth = 160;
    static constexpr std::int32_t MaximumDepth = 1183;
    static constexpr std::uint16_t BucketCount = 256;

    /** Maps camera-space depth in the camera's declared near/far interval without enlarging the OT. */
    static bool TryMap(float z0, float z1, float z2, float nearDepth, float farDepth, std::uint16_t& bucket) {
        if (!__builtin_isfinite(nearDepth) || !__builtin_isfinite(farDepth) || !(nearDepth > 0) || !(farDepth > nearDepth) ||
            !__builtin_isfinite(z0) || !__builtin_isfinite(z1) || !__builtin_isfinite(z2) ||
            z0 < nearDepth || z0 > farDepth || z1 < nearDepth || z1 > farDepth || z2 < nearDepth || z2 > farDepth) return false;
        const float mean = z0 / 3.0f + z1 / 3.0f + z2 / 3.0f;
        const float mapped = (mean - nearDepth) / (farDepth - nearDepth) * BucketCount;
        bucket = mapped >= BucketCount ? BucketCount - 1u : static_cast<std::uint16_t>(mapped > 0 ? mapped : 0);
        return true;
    }

    /** Precompute the camera interval in units of 1/128 of a three-vertex depth sum. */
    struct CameraRange {
        std::uint32_t Minimum = 0, Maximum = 0, Origin = 0, Span = 0;
    };

    static CameraRange Prepare(float nearDepth, float farDepth) {
        if (!(nearDepth > 0 && nearDepth <= 32760 && farDepth > nearDepth && farDepth <= 262144)) return {};
        const auto lo = static_cast<std::uint32_t>(nearDepth);
        const auto hi = static_cast<std::uint32_t>(farDepth);
        const auto origin = static_cast<std::uint32_t>(nearDepth * 384.0f);
        return {lo + (nearDepth > static_cast<float>(lo)), hi, origin,
                static_cast<std::uint32_t>(farDepth * 384.0f) - origin};
    }

    /** Fast route for integer GTE depths. Preserve the original order at rounding boundaries. */
    static bool TryMapHardware(const CameraRange& range, std::uint32_t a, std::uint32_t b, std::uint32_t c,
                               float nearDepth, float farDepth, std::uint16_t& bucket) {
        if (range.Span && a <= 32760 && b <= 32760 && c <= 32760) {
            if (a < range.Minimum || b < range.Minimum || c < range.Minimum ||
                a > range.Maximum || b > range.Maximum || c > range.Maximum) return false;
            // 3 * 32760 * 128 * 256 fits in 32 bits. One integer division yields both quotient and remainder.
            const auto sum = (a + b + c) * 128u;
            if (sum >= range.Origin) {
                const auto numerator = (sum - range.Origin) * BucketCount;
                const auto index = numerator / range.Span;
                const auto remainder = numerator % range.Span;
                // At far <= 2^18, 1/4 depth unit covers Q7 truncation and binary32
                // rounding of the mean and interval, even at the last bucket.
                constexpr unsigned margin = 96u * BucketCount;
                if (index < BucketCount && remainder > margin && range.Span - remainder > margin) {
                    bucket = static_cast<std::uint16_t>(index);
                    return true;
                }
            }
        }
        return TryMap(static_cast<float>(a), static_cast<float>(b), static_cast<float>(c), nearDepth, farDepth, bucket);
    }

    static constexpr std::uint16_t ToCombinedSceneBucket(std::uint16_t sceneBucket) {
        return static_cast<std::uint16_t>(SceneBucketOffset + sceneBucket);
    }

    static constexpr bool TryMap(std::int32_t z0, std::int32_t z1, std::int32_t z2, std::uint16_t& bucket) {
        if (z0 < MinimumDepth || z0 > MaximumDepth || z1 < MinimumDepth || z1 > MaximumDepth ||
            z2 < MinimumDepth || z2 > MaximumDepth) {
            return false;
        }
        const std::uint32_t mean = (static_cast<std::uint32_t>(z0) + static_cast<std::uint32_t>(z1) +
                                    static_cast<std::uint32_t>(z2)) /
                                   3u;
        const std::uint32_t mapped = (mean - static_cast<std::uint32_t>(MinimumDepth)) / 4u;
        if (mapped >= BucketCount) return false;
        bucket = static_cast<std::uint16_t>(mapped);
        return true;
    }
};

}  // namespace helengine::ps1
