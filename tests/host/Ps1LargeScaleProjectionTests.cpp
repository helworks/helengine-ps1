#include "platform/ps1/rendering/Ps1CameraClip.hpp"

#include <cassert>
#include <cmath>
#include <cstdio>
#include <initializer_list>
#include <limits>

using namespace helengine::ps1;

int main() {
    const Ps1Quaternion identity{0, 0, 0, 1};
    const Ps1AuthoredTransform camera{{0, 0, 40}, identity, {1, 1, 1}};
    const std::int16_t corner[3] = {64, -64, 64};
    const float nearDepth = 0.1f * Ps1AuthoredProjection::UnitsPerEngineUnit;
    const float farDepth = 96.0f * Ps1AuthoredProjection::UnitsPerEngineUnit;

    // The showcase floor uses (12, 1, 12). Keep its authored extent while the
    // clipper converts camera-space triangles into bounded GTE inputs.
    for (float scale : {8.0f, 12.0f, 24.0f, -12.0f}) {
        const Ps1AuthoredTransform object{{0, 0, 0}, identity, {scale, 1, std::fabs(scale)}};
        Ps1GtePose pose{};
        if (!Ps1AuthoredProjection::TryBuildPose(camera, object, std::sqrt(0.75f),
                Ps1AuthoredProjection::TestFieldOfViewRadians, pose)) {
            std::printf("FAIL authored scale %.0f must reach camera clipping\n", scale);
            return 1;
        }
        assert(!Ps1CameraClip::WhollyGteSafe(pose, nearDepth, farDepth));
        const Ps1ClipVertex transformed = Ps1CameraClip::Transform(pose, corner);
        assert(std::fabs(transformed.X - scale * 64.0f) <= 0.2f);
        assert(std::fabs(transformed.Y - 64.0f) <= 0.2f);
        assert(std::fabs(transformed.Z - (5120.0f - std::fabs(scale) * 64.0f)) <= 0.2f);
    }

    Ps1GtePose pose{};
    const Ps1AuthoredTransform floor{{0, 0, 0}, identity, {12, 1, 12}};
    assert(Ps1AuthoredProjection::TryBuildPose(camera, floor, std::sqrt(0.75f),
        Ps1AuthoredProjection::TestFieldOfViewRadians, pose));
    const std::int16_t positions[3][3] = {{-64, 0, -64}, {64, 0, -64}, {64, 0, 64}};
    Ps1ClipVertex input[3];
    for (unsigned i = 0; i < 3; ++i) input[i] = Ps1CameraClip::Transform(pose, positions[i]);
    Ps1ClipPolygon output{};
    assert(Ps1CameraClip::Clip(input, nearDepth, farDepth, pose.ProjectionDistance, output));
    assert(output.Count == 3);
    const float normalization = Ps1CameraClip::Normalization(4352, 5888, pose.ProjectionDistance);
    for (unsigned i = 0; i < output.Count; ++i) {
        std::int16_t converted[3];
        assert(Ps1CameraClip::ToGte(output.Vertices[i], normalization, converted));
        const float projected = pose.ProjectionDistance * static_cast<float>(converted[0]) / converted[2];
        const float reference = pose.ProjectionDistance * output.Vertices[i].X / output.Vertices[i].Z;
        assert(std::fabs(projected - reference) < 0.2f);
    }
    // Independent yaw reference: scale in local space, rotate the object,
    // subtract camera position, then apply inverse camera yaw and GTE axes.
    const float cameraYaw = 0.3f, objectYaw = -0.6f;
    const Ps1AuthoredTransform rotatedCamera{{0, 0, 40},
        {0, std::sin(cameraYaw / 2), 0, std::cos(cameraYaw / 2)}, {1, 1, 1}};
    const Ps1AuthoredTransform rotatedObject{{0, 0, 0},
        {0, std::sin(objectYaw / 2), 0, std::cos(objectYaw / 2)}, {12, 2, 24}};
    assert(Ps1AuthoredProjection::TryBuildPose(rotatedCamera, rotatedObject, std::sqrt(0.75f),
        Ps1AuthoredProjection::TestFieldOfViewRadians, pose));
    const float worldX = std::cos(objectYaw) * 6 + std::sin(objectYaw) * 12;
    const float relativeZ = -std::sin(objectYaw) * 6 + std::cos(objectYaw) * 12 - 40;
    const float expectedX = (std::cos(cameraYaw) * worldX - std::sin(cameraYaw) * relativeZ) * 128;
    const float expectedZ = -(std::sin(cameraYaw) * worldX + std::cos(cameraYaw) * relativeZ) * 128;
    const auto rotated = Ps1CameraClip::Transform(pose, corner);
    assert(std::fabs(rotated.X - expectedX) < 1.2f);
    assert(std::fabs(rotated.Y - 128) < 1.2f);
    assert(std::fabs(rotated.Z - expectedZ) < 1.2f);
    Ps1AuthoredTransform invalid = floor;
    invalid.Scale.X = std::numeric_limits<float>::infinity();
    assert(!Ps1AuthoredProjection::TryBuildPose(camera, invalid, 1,
        Ps1AuthoredProjection::TestFieldOfViewRadians, pose));
    std::puts("PASS large authored scales preserve geometry through bounded camera clipping");
}
