#include "platform/ps1/rendering/Ps1AuthoredProjection.hpp"
#include "platform/ps1/rendering/Ps1CameraClip.hpp"
#include <cassert>
#include <cmath>
#include <limits>
#include <initializer_list>
#include <cstring>
#include <random>

using namespace helengine::ps1;

static void TestSideCache() {
    Ps1GtePose pose{};
    pose.Rotation[0][0] = pose.Rotation[1][1] = pose.Rotation[2][2] = 4096;
    Ps1CameraClip::SideCache cache;
    std::int16_t vertices[3 * (Ps1CameraClip::SideCache::Limit + 1)]{};
    std::mt19937 random(457);
    unsigned cuts = 0, rejected = 0, direct = 0;
    for (unsigned trial = 0; trial < 100000; ++trial) {
        const int h = pose.ProjectionDistance = 160 + random() % 353;
        Ps1ClipVertex tri[3]{};
        for (unsigned i = 0; i < 3; ++i) {
            const int z = 261 + random() % 25739;
            const int extent = (trial & 1 ? 160 : 120) * z / h;
            const int edge = (trial & 2 ? -1 : 1) * extent + static_cast<int>(random() % 201) - 100;
            const int center = static_cast<int>(random() % 71) - 35;
            vertices[3*i] = static_cast<std::int16_t>(trial & 1 ? edge : center);
            vertices[3*i+1] = static_cast<std::int16_t>(trial & 1 ? center : edge);
            vertices[3*i+2] = static_cast<std::int16_t>(z);
            tri[i] = Ps1CameraClip::Transform(pose, vertices + 3*i);
            tri[i].U = i * .5f; tri[i].V = 1 - tri[i].U;
            tri[i].R = 25; tri[i].G = i * 110.f; tri[i].B = 0;
        }
        const bool all = Ps1CameraClip::AllVerticesGteSafe(pose, vertices, 3, 12.8f, 28000.f, &cache);
        assert(cache.Valid);
        unsigned mask = 0, common = 15, nearby = 0;
        for (unsigned i = 0; i < 3; ++i) {
            const auto& v = cache.Points[i];
            assert(v.X == tri[i].X && v.Y == tri[i].Y && v.Z == tri[i].Z);
            assert((v.Outside == 0) == Ps1CameraClip::Inside(tri[i], 12.8f, 28000.f, h));
            mask |= v.Outside; common &= v.Outside; nearby |= v.Nearby;
        }
        assert(all == (mask == 0));
        Ps1ClipPolygon reference{};
        assert(Ps1CameraClip::Clip(tri, 12.8f, 28000.f, h, reference));
        if (!mask) { ++direct; assert(reference.Count == 3); continue; }
        if (nearby & (nearby - 1)) continue;
        if (common) { ++rejected; assert(reference.Count == 0); continue; }
        Ps1ClipPolygon fast{};
        assert(Ps1CameraClip::ClipSide(tri, nearby, h, fast));
        assert(fast.Count <= 4 && fast.Count == reference.Count);
        assert(std::memcmp(fast.Vertices, reference.Vertices, fast.Count * sizeof(Ps1ClipVertex)) == 0);
        assert(Ps1CameraClip::Normalization(260, 26000, h) == 1 && Ps1CameraClip::BandRatio(h) >= 100);
        ++cuts;
    }
    assert(cuts > 60000 && rejected > 5000 && direct > 5000);
    // A partial fill must never leave the cache usable for a different pose.
    vertices[5] = 0;
    assert(!Ps1CameraClip::AllVerticesGteSafe(pose, vertices, 3, 12.8f, 28000.f, &cache) && !cache.Valid);
    pose.VertexScale = 2;
    assert(!Ps1CameraClip::AllVerticesGteSafe(pose, vertices, 3, 12.8f, 28000.f, &cache) && !cache.Valid);
    pose.VertexScale = 1;
    for (unsigned i = 0; i <= Ps1CameraClip::SideCache::Limit; ++i) {
        vertices[i*3] = vertices[i*3+1] = 0; vertices[i*3+2] = 1000;
    }
    assert(Ps1CameraClip::AllVerticesGteSafe(pose, vertices, Ps1CameraClip::SideCache::Limit + 1,
                                            12.8f, 28000.f, &cache) && !cache.Valid);
}

int main() {
    TestSideCache();
    const Ps1AuthoredTransform camera{{0, 0, 18}, {0, 0, 0, 1}, {1, 1, 1}};
    const Ps1AuthoredTransform object{{0, 0, 0}, {0, 0, 0, 1}, {1, 1, 1}};
    Ps1GtePose pose{};
    // Colored Cubes' valid authored pose is independent of an ordering-table depth partition.
    assert(Ps1AuthoredProjection::TryBuildPose(camera, object, 0.8660254f,
        Ps1AuthoredProjection::TestFieldOfViewRadians, pose));
    assert(pose.Translation[2] == 2304);
    const float nearDepth = 0.1f * 128, farDepth = 96.0f * 128;
    assert(Ps1CameraClip::WhollyGteSafe(pose, nearDepth, farDepth));
    const auto range = Ps1DepthBucket::Prepare(nearDepth, farDepth);
    assert(Ps1CameraClip::WhollyGteSafe(pose, range));
    // Integer acceptance must be at least as conservative as the floating-point reference.
    std::mt19937 random(305);
    for (int i = 0; i < 100000; ++i) {
        auto sample = pose;
        sample.Translation[0] = static_cast<int>(random() % 12001) - 6000;
        sample.Translation[1] = static_cast<int>(random() % 12001) - 6000;
        sample.Translation[2] = static_cast<int>(random() % 14001) - 500;
        sample.ProjectionDistance = 1 + random() % 512;
        sample.BoundingRadiusUnits = (random() % 16000) / 8.f;
        if (Ps1CameraClip::WhollyGteSafe(sample, range))
            assert(Ps1CameraClip::WhollyGteSafe(sample, nearDepth, farDepth));
    }
    assert(!Ps1CameraClip::WhollyGteSafe(pose, 2304, farDepth));
    const std::int16_t modelVertex[3] = {64, -64, 64};
    const auto transformed = Ps1CameraClip::Transform(pose, modelVertex);
    assert(transformed.X == 64 && transformed.Y == 64 && transformed.Z == 2240);
    assert(Ps1AuthoredProjection::ValidDepthRange(0.1f, 96));
    assert(!Ps1AuthoredProjection::ValidDepthRange(0, 96));
    assert(!Ps1AuthoredProjection::ValidDepthRange(1, 1));
    assert(!Ps1AuthoredProjection::ValidDepthRange(1, std::numeric_limits<float>::infinity()));
    std::uint16_t bucket = 0;
    assert(Ps1DepthBucket::BucketCount == 256 && Ps1DepthBucket::CombinedBucketCount == 512);
    assert(Ps1DepthBucket::TryMap(nearDepth, nearDepth, nearDepth, nearDepth, farDepth, bucket) && bucket == 0);
    assert(Ps1DepthBucket::TryMap(farDepth, farDepth, farDepth, nearDepth, farDepth, bucket) && bucket == 255);
    assert(Ps1DepthBucket::TryMap(2304, 2304, 2304, nearDepth, farDepth, bucket) && bucket == 47);
    assert(Ps1DepthBucket::TryMap(2304, 2304, 2304, nearDepth, 24 * 128, bucket) && bucket == 191);
    // Binary16 scene storage rounds authored 0.1 to this exact value; it is not rounded up to a fixed GTE near plane.
    assert(Ps1DepthBucket::TryMap(2304, 2304, 2304, 0.0999755859375f * 128, farDepth, bucket) && bucket == 47);
    assert(!Ps1DepthBucket::TryMap(nearDepth - 1, 20, 20, nearDepth, farDepth, bucket));
    assert(!Ps1DepthBucket::TryMap(20, farDepth + 1, 20, nearDepth, farDepth, bucket));
    bool visible = false;
    assert(Ps1AuthoredProjection::TryDepthVisibility(camera, object, 0.8660254f, 0.1f, 96, visible) && visible);
    Ps1AuthoredTransform outside = object;
    outside.Position.Z = 30;
    assert(Ps1AuthoredProjection::TryDepthVisibility(camera, outside, 1, 0.1f, 96, visible) && !visible);
    outside.Position.Z = -200;
    assert(Ps1AuthoredProjection::TryDepthVisibility(camera, outside, 1, 0.1f, 96, visible) && !visible);
    outside.Position.X = std::numeric_limits<float>::quiet_NaN();
    assert(!Ps1AuthoredProjection::TryDepthVisibility(camera, outside, 1, 0.1f, 96, visible));
    assert(!Ps1AuthoredProjection::TryBuildPose(camera, outside, 1, 1, pose));
    outside = object; outside.Scale.X = 9;
    assert(Ps1AuthoredProjection::TryBuildPose(camera, outside, 1, 1, pose));
    assert(!Ps1CameraClip::WhollyGteSafe(pose, nearDepth, farDepth));

    // A wide, flat mesh misses the bounding-box shortcut even when every vertex fits.
    Ps1GtePose flat{};
    flat.Rotation[0][0] = flat.Rotation[1][1] = flat.Rotation[2][2] = 4096;
    flat.ProjectionDistance = 256;
    flat.Translation[2] = 800;
    flat.BoundingRadiusUnits = 501;
    const std::int16_t corners[] = {-500,0,0, 500,0,0, 0,375,0};
    assert(!Ps1CameraClip::WhollyGteSafe(flat, nearDepth, farDepth));
    assert(Ps1CameraClip::AllVerticesGteSafe(flat, corners, 3, nearDepth, farDepth));
    assert(!Ps1CameraClip::AllVerticesGteSafe(flat, corners, 3, 800.125f, farDepth));
    assert(!Ps1CameraClip::AllVerticesGteSafe(flat, corners, 3, nearDepth, 799.875f));
    flat.VertexScale = 2;
    assert(!Ps1CameraClip::AllVerticesGteSafe(flat, corners, 3, nearDepth, farDepth));
    flat.VertexScale = 1;
    flat.Translation[1] = 1;
    assert(!Ps1CameraClip::AllVerticesGteSafe(flat, corners, 3, nearDepth, farDepth));
    flat.Translation[1] = 0;
    flat.Rotation[0][1] = -137;
    flat.Rotation[2][0] = 183;
    // Compare signed 4.12 truncation and all hardware limits against the established per-vertex route.
    for (int x = -600; x <= 600; x += 13) {
        for (int y = -480; y <= 480; y += 17) {
            for (int z : {-698,-668,-650,0,300,11500,32600}) {
                const std::int16_t p[] = {static_cast<std::int16_t>(x), static_cast<std::int16_t>(y), static_cast<std::int16_t>(z)};
                const auto v = Ps1CameraClip::Transform(flat, p);
                const bool expected = Ps1CameraClip::Inside(v, nearDepth, farDepth, 256) &&
                    v.Z > 129 && v.Z <= 32760 && std::abs(v.X) <= 32760 && std::abs(v.Y) <= 32760;
                assert(Ps1CameraClip::AllVerticesGteSafe(flat, p, 1, nearDepth, farDepth) == expected);
            }
        }
    }
    const std::int16_t extreme[] = {-32768,-32768,-32768};
    flat.Rotation[0][0] = flat.Rotation[0][1] = flat.Rotation[0][2] = -32768;
    assert(!Ps1CameraClip::AllVerticesGteSafe(flat, extreme, 1, nearDepth, farDepth));

    // Near-plane intersection creates a quad, interpolating texture and lit colour along the original edge.
    const Ps1ClipVertex triangle[3] = {{-1,0,5,0,0,0,0,0},{1,0,15,1,0,200,100,50},{0,1,15,0,1,100,200,0}};
    Ps1ClipPolygon polygon{};
    assert(Ps1CameraClip::Clip(triangle, 10, 20, 208, polygon) && polygon.Count == 4);
    bool midpoint = false;
    for (unsigned i = 0; i < polygon.Count; ++i) {
        const auto& v = polygon.Vertices[i];
        assert(v.Z >= 10 && v.Z <= 20);
        if (v.X == 0 && v.Y == 0 && v.Z == 10) {
            assert(v.U == 0.5f && v.V == 0 && v.R == 100 && v.G == 50 && v.B == 25);
            midpoint = true;
        }
    }
    assert(midpoint);
    assert(Ps1CameraClip::Clip(triangle, 30, 40, 208, polygon) && polygon.Count == 0);
    assert(Ps1CameraClip::Clip(triangle, 1, 4, 208, polygon) && polygon.Count == 0);
    assert(Ps1CameraClip::Clip(triangle, 1, 10, 208, polygon) && polygon.Count == 3);
    midpoint = false;
    for (unsigned i = 0; i < polygon.Count; ++i) {
        const auto& v = polygon.Vertices[i];
        assert(v.Z >= 1 && v.Z <= 10);
        if (v.X == 0 && v.Y == 0 && v.Z == 10) {
            assert(v.U == 0.5f && v.R == 100 && v.G == 50 && v.B == 25);
            midpoint = true;
        }
    }
    assert(midpoint);
    const Ps1ClipVertex left[3] = {{-100,0,20,0,0,0,0,0},{-100,1,20,0,0,0,0,0},{-99,0,20,0,0,0,0,0}};
    assert(Ps1CameraClip::Clip(left, 1, 30, 208, polygon) && polygon.Count == 0);
    Ps1ClipVertex malformed[3] = {triangle[0],triangle[1],triangle[2]};
    malformed[1].U = std::numeric_limits<float>::quiet_NaN();
    assert(!Ps1CameraClip::Clip(malformed, 10, 20, 208, polygon));

    // A triangle spanning the entire camera range is split into bounded depth bands before RTPT.
    const Ps1ClipVertex spanning[3] = {{0,0,nearDepth,0,0,0,0,0},{8000,5000,farDepth,1,0,255,0,0},{-8000,-5000,farDepth,0,1,0,255,0}};
    assert(Ps1CameraClip::Clip(spanning, nearDepth, farDepth, 208, polygon));
    assert(polygon.Count >= 3);
    const float distances[] = {1.0f, 208.0f, 32767.0f};
    for (float h : distances) {
        Ps1ClipPolygon frustum{};
        assert(Ps1CameraClip::Clip(spanning, nearDepth, farDepth, h, frustum));
        float bandNear = nearDepth;
        unsigned count = 0;
        while (true) {
            float bandFar = bandNear * Ps1CameraClip::BandRatio(h);
            if (bandFar > farDepth) bandFar = farDepth;
            Ps1ClipPolygon band{};
            assert(Ps1CameraClip::DepthBand(frustum, bandNear, bandFar, band));
            const float scale = Ps1CameraClip::Normalization(bandNear, bandFar, h);
            for (unsigned i = 0; i < band.Count; ++i) {
                std::int16_t result[3];
                assert(Ps1CameraClip::ToGte(band.Vertices[i], scale, result));
                assert(result[2] > h * 0.5f && result[2] <= 32767);
            }
            assert(++count < 32);
            if (bandFar == farDepth) break;
            assert(bandFar > bandNear);
            bandNear = bandFar;
        }
    }
    // No normalization or projection change is needed for the legacy cube's safe camera-space interval.
    assert(Ps1CameraClip::Normalization(576, 704, 208) == 1);
    assert(sizeof(Ps1ClipPolygon) <= 400);
    // A clipped triangle always has bounded scratch, even when it crosses every side and depth plane.
    for (int x = -4; x <= 4; ++x) for (int y = -4; y <= 4; ++y) for (int z = -2; z <= 4; ++z) {
        const Ps1ClipVertex varied[3] = {{static_cast<float>(x*500),static_cast<float>(y*500),static_cast<float>(z*500),0,0,0,0,0},
            {2000,-2000,13000,1,0,255,0,0},{-2000,2000,10,0,1,0,255,0}};
        assert(Ps1CameraClip::Clip(varied, nearDepth, farDepth, 208, polygon));
        assert(polygon.Count <= 9);
        for (unsigned i = 0; i < polygon.Count; ++i) {
            assert(Ps1CameraClip::Finite(polygon.Vertices[i]));
            assert(polygon.Vertices[i].Z >= nearDepth && polygon.Vertices[i].Z <= farDepth);
        }
    }
}
