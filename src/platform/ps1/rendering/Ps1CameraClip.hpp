#pragma once
#include "platform/ps1/rendering/Ps1AuthoredProjection.hpp"

namespace helengine::ps1 {

/** Camera-space vertex, carrying attributes through clipping before hardware perspective division. */
struct Ps1ClipVertex { float X, Y, Z, U, V, R, G, B; };

/** A triangle clipped by six convex planes has at most nine vertices. Spare slots simplify checked emission. */
struct Ps1ClipPolygon { Ps1ClipVertex Vertices[12]{}; unsigned Count = 0; };

class Ps1CameraClip final {
public:
    static constexpr unsigned Capacity = 12;
    /** Conservative enclosing box: wholly visible objects bypass all CPU vertex transforms and clipping. */
    static bool WhollyGteSafe(const Ps1GtePose& pose, float nearDepth, float farDepth) {
        if (pose.VertexScale != 1.0f) return false;
        const float radius = pose.BoundingRadiusUnits;
        if (!(radius >= 0) || !__builtin_isfinite(radius)) return false;
        const float x = static_cast<float>(fabs(pose.Translation[0]));
        const float y = static_cast<float>(fabs(pose.Translation[1]));
        const float z = static_cast<float>(pose.Translation[2]);
        const float h = static_cast<float>(pose.ProjectionDistance);
        return z - radius >= nearDepth && z + radius <= farDepth && z - radius > h * 0.5f + 2 &&
            z + radius <= 32760 && x + radius <= 32760 && y + radius <= 32760 &&
            x * h + radius * (h + 160) <= 160 * z && y * h + radius * (h + 120) <= 120 * z;
    }
    /** Round the radius outwards for a quick integer acceptance test. A miss
     * still takes the exact vertex test. Integer depth limits are per camera. */
    static bool WhollyGteSafe(const Ps1GtePose& pose, const Ps1DepthBucket::CameraRange& depth) {
        const auto h = pose.ProjectionDistance;
        if (!depth.Span || h <= 0 || h > 32767 || pose.VertexScale != 1 ||
            !(pose.BoundingRadiusUnits >= 0 && pose.BoundingRadiusUnits < 32760)) return false;
        const int r = static_cast<int>(pose.BoundingRadiusUnits) + 1;
        const int x = pose.Translation[0], y = pose.Translation[1], z = pose.Translation[2];
        const int limit = 32760 - r;
        if (x < -limit || x > limit || y < -limit || y > limit || z > limit || z <= r + h / 2 + 2) return false;
        const int nearZ = z - r;
        // Products are bounded by 32760 * 32767 following the range checks.
        return static_cast<unsigned>(nearZ) >= depth.Minimum && static_cast<unsigned>(z + r) <= depth.Maximum &&
               ((x < 0 ? -x : x) + r) * h <= 160 * nearZ &&
               ((y < 0 ? -y : y) + r) * h <= 120 * nearZ;
    }

    // Fixed per-call scratch. Retain only coordinates that can be represented by the
    // GTE and that are inside the near/far planes. No state survives the draw.
    struct SideCache {
        struct Vertex {
            std::int16_t X, Y, Z;
            std::uint8_t Outside, Nearby;
        };
        static constexpr unsigned Limit = 32;
        Vertex Points[Limit];
        bool Valid = false;
    };
    enum Side : unsigned { Left = 1, Right = 2, Top = 4, Bottom = 8 };
    /** Tight fallback for long or flat meshes whose bounding box crosses a plane.
     * Test each stored vertex once, with the same signed 4.12 truncation as Transform.
     * For a convex frustum, the result covers every indexed triangle without clipping.
     */
    static bool AllVerticesGteSafe(const Ps1GtePose& pose, const std::int16_t* vertices, std::uint32_t count,
                                   float nearDepth, float farDepth, SideCache* cache = nullptr) {
        if (cache) cache->Valid = false;
        const std::int32_t h = pose.ProjectionDistance;
        if (pose.VertexScale != 1.0f || h <= 0 || h > 32767 || vertices == nullptr || count == 0 ||
            !(nearDepth > 0 && nearDepth <= 32760 && farDepth > nearDepth) || !__builtin_isfinite(farDepth)) return false;
        const auto nearWhole = static_cast<std::int32_t>(nearDepth);
        const auto minimum = nearWhole + (nearDepth > static_cast<float>(nearWhole) ? 1 : 0);
        const auto maximum = farDepth >= 32760 ? 32760 : static_cast<std::int32_t>(farDepth);
        // Keep the general test for large meshes, wide FOV and deferred scale.
        const bool retain = cache && count <= SideCache::Limit && h >= 160 && h <= 512;
        bool inside = true;
        for (std::uint32_t i = 0; i < count; ++i, vertices += 3) {
            std::int32_t camera[3];
            for (unsigned row = 0; row < 3; ++row) {
                const auto* r = pose.Rotation[row];
                // A single 16x16 product fits in 32 bits. Accumulate in 64 bits before shifting.
                const std::int64_t dot = static_cast<std::int64_t>(r[0] * vertices[0]) +
                    r[1] * vertices[1] + r[2] * vertices[2];
                const auto value = (dot >> 12) + pose.Translation[row];
                if (value < -32760 || value > 32760) return false;
                camera[row] = static_cast<std::int32_t>(value);
            }
            const auto z = camera[2];
            if (z < minimum || z > maximum || z <= h / 2 + 1) return false;
            const auto x = camera[0] * h, y = camera[1] * h;
            const auto w = 160 * z, t = 120 * z;
            const unsigned outside = (x < -w) | ((x > w) << 1) | ((y < -t) << 2) | ((y > t) << 3);
            if (outside) {
                if (!retain) return false;
                inside = false;
            }
            if (retain) {
                // Products fit exactly in binary32. Leave 32 distance units on the
                // other planes for interpolation rounding (< 0.02 * (512 + 160)).
                // At a depth boundary or outside the unit-band range use all planes.
                const unsigned nearby = z <= minimum || z >= maximum || z < 261 || z > 25999 ? 15u :
                    (x < -w + 32) | ((x > w - 32) << 1) | ((y < -t + 32) << 2) | ((y > t - 32) << 3);
                cache->Points[i] = {static_cast<std::int16_t>(camera[0]), static_cast<std::int16_t>(camera[1]),
                                    static_cast<std::int16_t>(z), static_cast<std::uint8_t>(outside),
                                    static_cast<std::uint8_t>(nearby)};
            }
        }
        if (retain) cache->Valid = true;
        return inside;
    }

    // A single set bit in the union of Nearby guarantees that only this side
    // can cut the triangle. Its depth is in [260, 26000] and h in [160, 512].
    // BandRatio is at least 104, and Normalization therefore returns exactly 1.
    static bool ClipSide(const Ps1ClipVertex (&input)[3], unsigned side, float h, Ps1ClipPolygon& output) {
        output.Count = 3;
        for (unsigned i = 0; i < 3; ++i) output.Vertices[i] = input[i];
        switch (side) {
            case Left: return Plane(output, h, 0, 160, 0);
            case Right: return Plane(output, -h, 0, 160, 0);
            case Top: return Plane(output, 0, h, 120, 0);
            case Bottom: return Plane(output, 0, -h, 120, 0);
            default: return false;
        }
    }
    static bool Finite(const Ps1ClipVertex& v) {
        return __builtin_isfinite(v.X) && __builtin_isfinite(v.Y) && __builtin_isfinite(v.Z) &&
            __builtin_isfinite(v.U) && __builtin_isfinite(v.V) && __builtin_isfinite(v.R) &&
            __builtin_isfinite(v.G) && __builtin_isfinite(v.B);
    }

    /** Applies the bounded matrix and any deferred authored scale before clipping or perspective division. */
    static Ps1ClipVertex Transform(const Ps1GtePose& pose, const std::int16_t* p) {
        Ps1ClipVertex v{};
        float* components[3] = {&v.X, &v.Y, &v.Z};
        for (unsigned row = 0; row < 3; ++row) {
            std::int64_t rotation = 0;
            for (unsigned column = 0; column < 3; ++column) rotation += static_cast<std::int64_t>(pose.Rotation[row][column]) * p[column];
            if (pose.VertexScale == 1.0f) {
                const std::int64_t sum = static_cast<std::int64_t>(pose.Translation[row]) * 4096 + rotation;
                *components[row] = static_cast<float>(sum >> 12);
            } else {
                // Restore large authored scale before frustum clipping and per-band GTE normalization.
                *components[row] = static_cast<float>(pose.Translation[row]) +
                    static_cast<float>(rotation) * (pose.VertexScale / 4096.0f);
            }
        }
        return v;
    }

    static bool Inside(const Ps1ClipVertex& v, float nearDepth, float farDepth, float h) {
        return v.Z >= nearDepth && v.Z <= farDepth && v.X * h >= -160.0f * v.Z &&
            v.X * h <= 160.0f * v.Z && v.Y * h >= -120.0f * v.Z && v.Y * h <= 120.0f * v.Z;
    }

    /** Sutherland-Hodgman, with two fixed polygons; no mesh-sized allocation or retained entity state. */
    static bool Clip(const Ps1ClipVertex (&triangle)[3], float nearDepth, float farDepth, float h, Ps1ClipPolygon& output) {
        output.Count = 0;
        if (!(nearDepth > 0) || !(farDepth >= nearDepth) || !(h > 0) ||
            !__builtin_isfinite(nearDepth) || !__builtin_isfinite(farDepth) || !__builtin_isfinite(h)) return false;
        for (const auto& v : triangle) { if (!Finite(v)) return false; output.Vertices[output.Count++] = v; }
        return Plane(output, h, 0, 160, 0) && Plane(output, -h, 0, 160, 0) &&
            Plane(output, 0, h, 120, 0) && Plane(output, 0, -h, 120, 0) &&
            Plane(output, 0, 0, 1, -nearDepth) && Plane(output, 0, 0, -1, farDepth);
    }

    static bool DepthBand(const Ps1ClipPolygon& input, float nearDepth, float farDepth, Ps1ClipPolygon& output) {
        output = input;
        return Plane(output, 0, 0, 1, -nearDepth) && Plane(output, 0, 0, -1, farDepth);
    }

    /** Uniform normalization preserves x/z and y/z; bands keep both IR and the GTE H/SZ divider representable. */
    static float BandRatio(float h) {
        float slope = 160.0f / h;
        if (slope < 1) slope = 1;
        const float ratio = 27000.0f / slope / (h * 0.5f + 2.0f);
        return ratio < 128.0f ? ratio : 128.0f;
    }
    static float Normalization(float nearDepth, float farDepth, float h) {
        float slope = 160.0f / h;
        if (slope < 1) slope = 1;
        float scale = 1.0f;
        const float minimum = (h * 0.5f + 2.0f) / nearDepth;
        const float maximum = 30000.0f / slope / farDepth;
        if (scale < minimum) scale = minimum;
        if (scale > maximum) scale = maximum;
        return scale;
    }

    static bool ToGte(const Ps1ClipVertex& v, float scale, std::int16_t (&result)[3]) {
        const float input[3] = {v.X, v.Y, v.Z};
        for (unsigned i = 0; i < 3; ++i) {
            if (!Ps1AuthoredProjection::TryRoundInt16(input[i] * scale, result[i]) || result[i] == -32768) return false;
        }
        return true;
    }

private:
    static Ps1ClipVertex Mix(const Ps1ClipVertex& a, const Ps1ClipVertex& b, float t) {
        const auto attribute = [t](float x, float y) {
            // Flat colours and constant UVs are common. Skip software float math.
            std::uint32_t aBits, bBits;
            __builtin_memcpy(&aBits, &x, sizeof(x));
            __builtin_memcpy(&bBits, &y, sizeof(y));
            return aBits == bBits && aBits != 0x80000000u ? x : x + (y-x)*t;
        };
        return {a.X + (b.X-a.X)*t, a.Y + (b.Y-a.Y)*t, a.Z + (b.Z-a.Z)*t,
            attribute(a.U,b.U), attribute(a.V,b.V), attribute(a.R,b.R),
            attribute(a.G,b.G), attribute(a.B,b.B)};
    }
    static bool Plane(Ps1ClipPolygon& polygon, float x, float y, float z, float offset) {
        if (polygon.Count > Capacity) return false;
        if (polygon.Count == 0) return true;
        // Most planes leave the polygon untouched. Avoid copying the whole scratch
        // buffer, and omit zero coefficients from the six frustum plane equations.
        float distances[Capacity];
        unsigned inside = 0;
        for (unsigned i = 0; i < polygon.Count; ++i) {
            const auto& v = polygon.Vertices[i];
            const float d = x != 0 ? x*v.X + z*v.Z : y != 0 ? y*v.Y + z*v.Z :
                            z > 0 ? v.Z + offset : offset - v.Z;
            if (!__builtin_isfinite(d)) return false;
            distances[i] = d;
            inside += d >= 0;
        }
        if (inside == polygon.Count) return true;
        if (inside == 0) { polygon.Count = 0; return true; }
        Ps1ClipPolygon next{};
        Ps1ClipVertex previous = polygon.Vertices[polygon.Count - 1];
        float previousDistance = distances[polygon.Count - 1];
        for (unsigned i = 0; i < polygon.Count; ++i) {
            const auto& current = polygon.Vertices[i];
            const float distance = distances[i];
            if ((distance >= 0) != (previousDistance >= 0)) {
                if (next.Count >= Capacity) return false;
                Ps1ClipVertex intersection = Mix(previous, current, previousDistance / (previousDistance - distance));
                // Keep exact depth-plane endpoints so rounding cannot place a valid intersection outside its OT range.
                if (x == 0 && y == 0) intersection.Z = -offset / z;
                next.Vertices[next.Count++] = intersection;
            }
            if (distance >= 0) {
                if (next.Count >= Capacity) return false;
                next.Vertices[next.Count++] = current;
            }
            previous = current;
            previousDistance = distance;
        }
        polygon = next;
        return true;
    }
};
static_assert(sizeof(Ps1ClipPolygon) <= 400, "Clipping scratch must remain independent of mesh size");

} // namespace helengine::ps1
