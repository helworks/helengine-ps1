#pragma once

#include <cstdint>

#include "platform/ps1/Ps1Math.hpp"
#include "platform/ps1/rendering/Ps1DepthBucket.hpp"

namespace helengine::ps1 {

/// <summary>Engine-space vector (right-handed, Y up, camera looks down -Z).</summary>
struct Ps1Vector3 {
    float X;
    float Y;
    float Z;
};

/// <summary>Engine-space rotation quaternion in (X, Y, Z, W) order.</summary>
struct Ps1Quaternion {
    float X;
    float Y;
    float Z;
    float W;
};

/// <summary>World transform of one authored entity as Core reports it.</summary>
struct Ps1AuthoredTransform {
    Ps1Vector3 Position;
    Ps1Quaternion Orientation;
    Ps1Vector3 Scale;
};

/// <summary>
/// GTE inputs for one drawable: object-to-camera rotation in 4.12 fixed point (row-major, applied
/// as rows times the vertex column), translation in GTE units, and the projection distance H.
/// </summary>
struct Ps1GtePose {
    std::int16_t Rotation[3][3];
    std::int32_t Translation[3];
    std::int32_t ProjectionDistance;
    /** Conservative scaled model radius; negative means no trusted mesh bound was provided. */
    float BoundingRadiusUnits = -1.0f;
    /** Uniform scale applied before CPU clipping when it cannot fit the hardware 4.12 matrix. */
    float VertexScale = 1.0f;
};

/// <summary>
/// Converts authored engine transforms into bounded GTE inputs. Conventions, all documented here:
/// engine space is right-handed with Y up and the camera looking down -Z; GTE space has X right,
/// Y down and Z into the screen, so camera space maps through (x, -y, -z), a proper rotation that
/// preserves triangle winding. One engine unit is 128 GTE units, the projection uses a 60 degree
/// vertical field of view over the 320x240 frame (H = 120 / tan(30 deg) = 208), and object scale is
/// folded into the rotation matrix; large scales retain a uniform factor for CPU clipping before
/// the resulting camera-space triangles are normalized into 16-bit GTE units.
/// </summary>
class Ps1AuthoredProjection {
public:
    /// <summary>GTE units per engine unit; a unit cube spans the same +/-64 as the diagnostic cube.</summary>
    static constexpr float UnitsPerEngineUnit = 128.0f;

    /// <summary>
    /// Vertical field of view used only by the host projection tests, so their expected screen
    /// coordinates do not move when the engine's default changes. Authored frames read the value
    /// from the camera instead; see ICamera::FieldOfView.
    /// </summary>
    static constexpr float TestFieldOfViewRadians = 1.0471976f;

    /// <summary>Half the framebuffer height, the projection plane distance reference.</summary>
    static constexpr float HalfScreenHeight = 120.0f;

    /// <summary>4.12 fixed-point scale of GTE rotation entries.</summary>
    static constexpr float FixedOne = 4096.0f;

    /// <summary>Rotates a vector by a unit quaternion (Hamilton convention, q v q*).</summary>
    static Ps1Vector3 Rotate(Ps1Vector3 value, Ps1Quaternion rotation) {
        float matrix[3][3];
        RotationMatrix(rotation, matrix);
        return Multiply(matrix, value);
    }

    /// <summary>Returns the inverse of a unit quaternion.</summary>
    static Ps1Quaternion Conjugate(Ps1Quaternion rotation) {
        return Ps1Quaternion{-rotation.X, -rotation.Y, -rotation.Z, rotation.W};
    }

    /** Per-camera constants, replaced before visiting each camera's ordered queue. */
    struct CameraView {
        float Rows[3][3];
        std::int32_t ProjectionDistance;
    };

    /** World-to-GTE translation and scale used for both visibility and pose construction. */
    struct ObjectView {
        Ps1Vector3 Translation;
        float MaxScale;
    };

    static void ViewRows(Ps1Quaternion orientation, float (&view)[3][3]) {
        float rotation[3][3];
        RotationMatrix(orientation, rotation);
        for (int column = 0; column < 3; ++column) {
            view[0][column] = rotation[column][0];
            view[1][column] = -rotation[column][1];
            view[2][column] = -rotation[column][2];
        }
    }

    /** Zero distance defers an unrepresentable FOV error until a visible mesh requires projection. */
    static CameraView PrepareCamera(Ps1Quaternion orientation, float fieldOfViewRadians) {
        CameraView view{};
        ViewRows(orientation, view.Rows);
        if (fieldOfViewRadians > 0.0f && fieldOfViewRadians < 3.1f) {
            const float distance = Round(HalfScreenHeight / tan(fieldOfViewRadians * 0.5f));
            if (distance >= 1.0f && distance <= 32767.0f) view.ProjectionDistance = static_cast<std::int32_t>(distance);
        }
        return view;
    }

    static ObjectView Locate(const float (&view)[3][3], Ps1Vector3 origin, const Ps1AuthoredTransform& object) {
        const Ps1Vector3 relative{object.Position.X - origin.X, object.Position.Y - origin.Y, object.Position.Z - origin.Z};
        float maximum = __builtin_fabsf(object.Scale.X);
        if (__builtin_fabsf(object.Scale.Y) > maximum) maximum = __builtin_fabsf(object.Scale.Y);
        if (__builtin_fabsf(object.Scale.Z) > maximum) maximum = __builtin_fabsf(object.Scale.Z);
        return {Multiply(view, relative), maximum};
    }

    /** Retain the unscaled basis for lighting, before quantizing the pose to signed 4.12. */
    static void CombineRotation(const float (&view)[3][3], Ps1Quaternion orientation, float (&combined)[3][3]) {
        // Yaw leaves the middle column unchanged, including for non-unit input.
        if (orientation.X == 0 && orientation.Z == 0) {
            const float c = 1.0f - 2.0f * (orientation.Y * orientation.Y);
            const float s = 2.0f * (orientation.W * orientation.Y);
            for (int row = 0; row < 3; ++row) {
                combined[row][0] = view[row][0] * c - view[row][2] * s;
                combined[row][1] = view[row][1];
                combined[row][2] = view[row][0] * s + view[row][2] * c;
            }
            return;
        }
        float rotation[3][3];
        RotationMatrix(orientation, rotation);
        for (int row = 0; row < 3; ++row) {
            for (int column = 0; column < 3; ++column) {
                float sum = 0.0f;
                for (int inner = 0; inner < 3; ++inner) sum += view[row][inner] * rotation[inner][column];
                combined[row][column] = sum;
            }
        }
    }

    /// <summary>
    /// Builds a pose with bounded 4.12 coefficients. Large scales defer a uniform factor to camera
    /// clipping. Malformed transforms, unrepresentable translation/projection, and invalid normalized
    /// coefficients are rejected before submission.
    /// </summary>
    /// <param name="camera">World transform of the camera entity.</param>
    /// <param name="object">World transform of the drawable entity.</param>
    /// <param name="boundingRadiusEngineUnits">Unscaled model bounding sphere radius in engine units.</param>
    /// <param name="fieldOfViewRadians">Vertical field of view.</param>
    /// <param name="pose">Receives the pose when the return value is true.</param>
    static bool TryBuildPose(const Ps1AuthoredTransform& camera, const Ps1AuthoredTransform& object,
                             float boundingRadiusEngineUnits, float fieldOfViewRadians, Ps1GtePose& pose) {
        if (!IsFinite(camera) || !IsFinite(object) || !__builtin_isfinite(boundingRadiusEngineUnits) ||
            !(fieldOfViewRadians > 0.0f) || !(fieldOfViewRadians < 3.1f) || !(boundingRadiusEngineUnits >= 0.0f)) {
            return false;
        }
        const CameraView view = PrepareCamera(camera.Orientation, fieldOfViewRadians);
        const ObjectView placement = Locate(view.Rows, camera.Position, object);
        float basis[3][3];
        return TryBuildVisiblePose(view, placement, object, boundingRadiusEngineUnits, pose, basis);
    }

    /** Inputs have already passed the transform and bounding sphere checks. */
    static bool TryBuildVisiblePose(const CameraView& view, const ObjectView& placement,
                                    const Ps1AuthoredTransform& object, float boundingRadiusEngineUnits,
                                    Ps1GtePose& pose, float (&basis)[3][3]) {
        if (!view.ProjectionDistance) return false;
        CombineRotation(view.Rows, object.Orientation, basis);
        const float maxScale = placement.MaxScale;
        const float scale[3] = {object.Scale.X, object.Scale.Y, object.Scale.Z};
        // The CPU clip path restores the deferred factor only for oversized objects.
        const bool deferred = maxScale > 32767.0f / FixedOne;
        pose.VertexScale = deferred ? maxScale : 1.0f;
        for (int row = 0; row < 3; ++row) {
            for (int column = 0; column < 3; ++column) {
                float scaled = basis[row][column] * scale[column];
                if (deferred) scaled /= maxScale;
                if (!TryRoundInt16<12>(scaled, pose.Rotation[row][column])) return false;
            }
        }

        const Ps1Vector3 translation = placement.Translation;
        const float translationUnits[3] = {translation.X * UnitsPerEngineUnit, translation.Y * UnitsPerEngineUnit,
                                           translation.Z * UnitsPerEngineUnit};
        for (int index = 0; index < 3; ++index) {
            if (!__builtin_isfinite(translationUnits[index]) || translationUnits[index] > 8388607.0f || translationUnits[index] < -8388608.0f) {
                return false;
            }
            pose.Translation[index] = RoundBounded(translationUnits[index]);
        }

        pose.ProjectionDistance = view.ProjectionDistance;
        // Bound the extra displacement from rounding all nine matrix entries to 4.12, plus per-axis GTE truncation.
        pose.BoundingRadiusUnits = boundingRadiusEngineUnits * maxScale * UnitsPerEngineUnit +
            boundingRadiusEngineUnits * UnitsPerEngineUnit * pose.VertexScale * (1.5f / FixedOne) + 2.0f;
        if (!__builtin_isfinite(pose.BoundingRadiusUnits)) return false;
        return true;
    }

    /** Validates camera planes independently from pose construction and from the fixed diagnostic depth partition. */
    static bool ValidDepthRange(float nearPlane, float farPlane) {
        return __builtin_isfinite(nearPlane) && __builtin_isfinite(farPlane) && nearPlane > 0 && farPlane > nearPlane &&
            __builtin_isfinite(farPlane * UnitsPerEngineUnit);
    }

    /** Sphere rejection is visibility, never a pose failure. Intersecting spheres proceed to triangle clipping. */
    static bool TryDepthVisibility(const Ps1AuthoredTransform& camera, const Ps1AuthoredTransform& object,
                                   float radius, float nearPlane, float farPlane, bool& visible) {
        if (!IsFinite(camera) || !ValidDepthRange(nearPlane, farPlane)) return false;
        CameraView view{};
        ViewRows(camera.Orientation, view.Rows);
        ObjectView placement{};
        return TryLocateVisible(view, camera.Position, object, radius, nearPlane, farPlane, placement, visible);
    }

    /** The camera transform and depth range are validated once by the camera pass. */
    static bool TryLocateVisible(const CameraView& view, Ps1Vector3 origin, const Ps1AuthoredTransform& object,
                                 float radius, float nearPlane, float farPlane, ObjectView& placement, bool& visible) {
        if (!IsFinite(object) || !__builtin_isfinite(radius) || radius < 0) return false;
        placement = Locate(view.Rows, origin, object);
        const float z = placement.Translation.Z;
        const float extent = radius * placement.MaxScale;
        if (!__builtin_isfinite(z) || !__builtin_isfinite(extent)) return false;
        visible = z + extent >= nearPlane && z - extent <= farPlane;
        return true;
    }

    static bool IsFinite(const Ps1AuthoredTransform& value) {
        return __builtin_isfinite(value.Position.X) && __builtin_isfinite(value.Position.Y) && __builtin_isfinite(value.Position.Z) &&
            __builtin_isfinite(value.Orientation.X) && __builtin_isfinite(value.Orientation.Y) && __builtin_isfinite(value.Orientation.Z) && __builtin_isfinite(value.Orientation.W) &&
            __builtin_isfinite(value.Scale.X) && __builtin_isfinite(value.Scale.Y) && __builtin_isfinite(value.Scale.Z);
    }

    /// <summary>Rounds half away from zero using the SDK floor/ceil, which the freestanding toolchain provides.</summary>
    static float Round(float value) {
        return value >= 0.0f ? static_cast<float>(floor(static_cast<double>(value) + 0.5)) : static_cast<float>(ceil(static_cast<double>(value) - 0.5));
    }

    /** Binary32, half away from zero. Callers bound the magnitude to at most 2^23. */
    static std::int32_t RoundBounded(float value) {
        static_assert(sizeof(float) == 4 && __FLT_MANT_DIG__ == 24 && __FLT_MAX_EXP__ == 128);
        std::uint32_t bits;
        __builtin_memcpy(&bits, &value, sizeof(bits));
        const unsigned exponent = (bits >> 23) & 255;
        if (exponent < 126) return 0;
        if (exponent >= 150) return static_cast<std::int32_t>(value);
        const unsigned shift = 150 - exponent;
        const unsigned significand = (bits & 0x7fffffu) | 0x800000u;
        const auto rounded = static_cast<std::int32_t>((significand + (1u << (shift - 1))) >> shift);
        return bits >> 31 ? -rounded : rounded;
    }

    // Encode the power-of-two scale in the exponent instead of a software
    // floating-point multiply. Subnormals round to zero for both scales.
    template<unsigned FractionBits = 0>
    static bool TryRoundInt16(float value, std::int16_t& result) {
        static_assert(FractionBits == 0 || FractionBits == 12);
        std::uint32_t bits;
        __builtin_memcpy(&bits, &value, sizeof(bits));
        // Includes the asymmetric lower endpoint -32768. Reject infinities and NaNs.
        constexpr unsigned scale = FractionBits << 23;
        if ((bits & 0x7fffffffu) >= 0x47800000u - scale) return false;
        bits += scale;
        __builtin_memcpy(&value, &bits, sizeof(value));
        const auto rounded = RoundBounded(value);
        if (rounded < -32768 || rounded > 32767) return false;
        result = static_cast<std::int16_t>(rounded);
        return true;
    }

    /// <summary>Converts a unit-scale model vertex to 16-bit GTE units; out-of-range vertices are rejected.</summary>
    static bool TryConvertVertex(Ps1Vector3 vertex, std::int16_t (&result)[3]) {
        const float components[3] = {vertex.X, vertex.Y, vertex.Z};
        for (int index = 0; index < 3; ++index) {
            if (!TryRoundInt16(components[index] * UnitsPerEngineUnit, result[index])) return false;
        }
        return true;
    }

    /// <summary>Public access to the quaternion rotation matrix, shared with the lighting helper.</summary>
    static void RotationMatrixOf(Ps1Quaternion rotation, float (&matrix)[3][3]) { RotationMatrix(rotation, matrix); }

private:

    /// <summary>Row-major rotation matrix of a unit quaternion (columns are the rotated basis vectors).</summary>
    static void RotationMatrix(Ps1Quaternion q, float (&matrix)[3][3]) {
        const float xx = q.X * q.X, yy = q.Y * q.Y, zz = q.Z * q.Z;
        const float xy = q.X * q.Y, xz = q.X * q.Z, yz = q.Y * q.Z;
        const float wx = q.W * q.X, wy = q.W * q.Y, wz = q.W * q.Z;
        matrix[0][0] = 1.0f - 2.0f * (yy + zz);
        matrix[0][1] = 2.0f * (xy - wz);
        matrix[0][2] = 2.0f * (xz + wy);
        matrix[1][0] = 2.0f * (xy + wz);
        matrix[1][1] = 1.0f - 2.0f * (xx + zz);
        matrix[1][2] = 2.0f * (yz - wx);
        matrix[2][0] = 2.0f * (xz - wy);
        matrix[2][1] = 2.0f * (yz + wx);
        matrix[2][2] = 1.0f - 2.0f * (xx + yy);
    }

    /// <summary>Multiplies a row-major matrix by a column vector.</summary>
    static Ps1Vector3 Multiply(const float (&matrix)[3][3], Ps1Vector3 value) {
        return Ps1Vector3{
            matrix[0][0] * value.X + matrix[0][1] * value.Y + matrix[0][2] * value.Z,
            matrix[1][0] * value.X + matrix[1][1] * value.Y + matrix[1][2] * value.Z,
            matrix[2][0] * value.X + matrix[2][1] * value.Y + matrix[2][2] * value.Z,
        };
    }
};

}  // namespace helengine::ps1
