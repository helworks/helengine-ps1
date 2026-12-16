#include "platform/ps1/rendering/Ps1RasterRenderer.hpp"
#include "platform/ps1/rendering/Ps1TexturedPrimitive.hpp"
#include "platform/ps1/rendering/Ps1CubeMesh.hpp"
#include "platform/ps1/rendering/Ps1DepthBucket.hpp"
#include "platform/ps1/rendering/Ps1UntexturedTrianglePacket.hpp"
#include "psyqo/fixed-point.hh"
#include "psyqo/gte-kernels.hh"
#include "psyqo/gte-registers.hh"
#include "psyqo/soft-math.hh"

#include <cstdint>

namespace helengine::ps1 {

namespace {

constexpr unsigned CompletionStressTriangleCount = 64;

constexpr std::uint32_t PackXY(std::int16_t x, std::int16_t y) {
    return static_cast<std::uint32_t>(static_cast<std::uint16_t>(x)) |
           (static_cast<std::uint32_t>(static_cast<std::uint16_t>(y)) << 16);
}

void WriteVertex0(const Ps1CubeMesh::Position& p) {
    psyqo::GTE::write<psyqo::GTE::Register::VXY0, psyqo::GTE::Safe>(PackXY(p.X, p.Y));
    psyqo::GTE::write<psyqo::GTE::Register::VZ0, psyqo::GTE::Safe>(static_cast<std::uint32_t>(
        static_cast<std::uint16_t>(p.Z)));
}

void WriteVertex1(const Ps1CubeMesh::Position& p) {
    psyqo::GTE::write<psyqo::GTE::Register::VXY1, psyqo::GTE::Safe>(PackXY(p.X, p.Y));
    psyqo::GTE::write<psyqo::GTE::Register::VZ1, psyqo::GTE::Safe>(static_cast<std::uint32_t>(
        static_cast<std::uint16_t>(p.Z)));
}

void WriteVertex2(const Ps1CubeMesh::Position& p) {
    psyqo::GTE::write<psyqo::GTE::Register::VXY2, psyqo::GTE::Safe>(PackXY(p.X, p.Y));
    psyqo::GTE::write<psyqo::GTE::Register::VZ2, psyqo::GTE::Safe>(static_cast<std::uint32_t>(
        static_cast<std::uint16_t>(p.Z)));
}

std::int32_t ReadDepth(std::uint32_t raw) { return static_cast<std::int32_t>(static_cast<std::uint16_t>(raw)); }

}  // namespace

bool Ps1RasterRenderer::ReclaimCompletedPackets(psyqo::GPU& gpu) {
    for (auto& context : m_contexts)
        if (!context.ReclaimCompletedPackets(gpu)) return false;
    return m_overflowBudget.Bytes() == 0u;
}

void Ps1RasterRenderer::Initialize() {
    m_initialized = true;
    m_sceneSequence = 0;
    m_stats = {};
}

void Ps1RasterRenderer::ResetStats(std::uint16_t phaseX, std::uint16_t phaseY) {
    const std::uint32_t peakPacketCount = m_stats.peakPacketCount;
    const std::uint32_t peakHighWaterBytes = m_stats.peakHighWaterBytes;
    const std::uint32_t peakOverflowBytes = m_stats.peakOverflowBytes;
    m_stats = {};
    m_stats.phaseX = static_cast<std::uint16_t>(phaseX & (FullTurn - 1u));
    m_stats.phaseY = static_cast<std::uint16_t>(phaseY & (FullTurn - 1u));
    m_stats.sceneSequence = ++m_sceneSequence;
    m_stats.peakPacketCount = peakPacketCount;
    m_stats.peakHighWaterBytes = peakHighWaterBytes;
    m_stats.peakOverflowBytes = peakOverflowBytes;
}

Ps1FrameContext* Ps1RasterRenderer::BeginContext(psyqo::GPU& gpu, std::uint32_t capacity, bool authoredOverflow) {
    Ps1FrameContext& context = m_contexts[gpu.getParity() & 1u];
    if (!context.Begin(m_stats.sceneSequence, capacity, authoredOverflow ? &m_overflowBudget : nullptr)) {
        if (!context.GuardsIntact()) {
            ++m_stats.guardFailures;
            m_stats.guardsIntact = false;
            m_stats.failure = Ps1RenderFailure::Guard;
        }
        ++m_stats.ownershipFailures;
        if (m_stats.failure == Ps1RenderFailure::None) m_stats.failure = Ps1RenderFailure::Ownership;
        return nullptr;
    }
    m_stats.capacityLimit = context.Capacity();
    return &context;
}

bool Ps1RasterRenderer::SubmitContext(psyqo::GPU& gpu, Ps1FrameContext& context, psyqo::Color clearColor) {
    m_stats.packetCount = context.UsedPackets();
    m_stats.highWaterBytes = context.HighWaterBytes();
    m_stats.overflowBytes = context.OverflowBytes();
    if (m_stats.overflowBytes > m_stats.peakOverflowBytes) m_stats.peakOverflowBytes = m_stats.overflowBytes;
    if (m_stats.packetCount > m_stats.peakPacketCount) m_stats.peakPacketCount = m_stats.packetCount;
    if (m_stats.highWaterBytes > m_stats.peakHighWaterBytes) m_stats.peakHighWaterBytes = m_stats.highWaterBytes;
    m_stats.capacityLimit = context.Capacity();
    m_stats.guardsIntact = context.GuardsIntact();
    if (!m_stats.guardsIntact) {
        ++m_stats.guardFailures;
        m_stats.failure = Ps1RenderFailure::Guard;
        return false;
    }
    if (!context.Submit(gpu, clearColor
#if defined(PS1_HVID) && defined(PS1_SCENE_MODULES)
                        , m_videoBackend
#endif
                        )) {
        ++m_stats.ownershipFailures;
        m_stats.failure = Ps1RenderFailure::Submission;
        context.Cancel();
        return false;
    }
    m_stats.lastSubmissionSequence = context.LastSubmissionSequence();
    return true;
}

bool Ps1RasterRenderer::ConfigureGte(std::uint16_t phaseX, std::uint16_t phaseY, std::int32_t trz) {
    if (trz - 112 < Ps1DepthBucket::MinimumDepth || trz + 112 > Ps1DepthBucket::MaximumDepth) {
        ++m_stats.invalid;
        m_stats.failure = Ps1RenderFailure::Projection;
        return false;
    }

    const auto angleX = psyqo::Angle(static_cast<std::int32_t>(phaseX & (FullTurn - 1u)), psyqo::Angle::RAW);
    const auto angleY = psyqo::Angle(static_cast<std::int32_t>(phaseY & (FullTurn - 1u)), psyqo::Angle::RAW);
    const auto rotationX = psyqo::SoftMath::generateRotationMatrix33(angleX, psyqo::SoftMath::Axis::X, m_trig);
    const auto rotationY = psyqo::SoftMath::generateRotationMatrix33(angleY, psyqo::SoftMath::Axis::Y, m_trig);
    psyqo::Matrix33 transform;
    psyqo::SoftMath::multiplyMatrix33(rotationX, rotationY, &transform);

    psyqo::GTE::writeSafe<psyqo::GTE::PseudoRegister::Rotation>(transform);
    psyqo::GTE::write<psyqo::GTE::Register::TRX, psyqo::GTE::Safe>(static_cast<std::uint32_t>(0));
    psyqo::GTE::write<psyqo::GTE::Register::TRY, psyqo::GTE::Safe>(static_cast<std::uint32_t>(0));
    psyqo::GTE::write<psyqo::GTE::Register::TRZ, psyqo::GTE::Safe>(static_cast<std::uint32_t>(trz));
    psyqo::GTE::write<psyqo::GTE::Register::H, psyqo::GTE::Safe>(256);
    // RTPT also evaluates depth cueing state; keep the unlit path independent
    // of whatever values a prior BIOS/GTE user left in DQA and DQB.
    psyqo::GTE::write<psyqo::GTE::Register::DQA, psyqo::GTE::Safe>(static_cast<std::uint32_t>(0));
    psyqo::GTE::write<psyqo::GTE::Register::DQB, psyqo::GTE::Safe>(static_cast<std::uint32_t>(0));
    psyqo::GTE::write<psyqo::GTE::Register::OFX, psyqo::GTE::Safe>(
        static_cast<std::uint32_t>(psyqo::FixedPoint<16>(160.0).raw()));
    psyqo::GTE::write<psyqo::GTE::Register::OFY, psyqo::GTE::Safe>(
        static_cast<std::uint32_t>(psyqo::FixedPoint<16>(120.0).raw()));
    return true;
}

bool Ps1RasterRenderer::ProjectFace(const Ps1CubeMesh::Face& face, psyqo::Vertex& a, psyqo::Vertex& b,
                                     psyqo::Vertex& c, std::int32_t& z0, std::int32_t& z1, std::int32_t& z2,
                                     std::int32_t& mac0) {
    const auto& p0 = Ps1CubeMesh::Positions[face.A];
    const auto& p1 = Ps1CubeMesh::Positions[face.B];
    const auto& p2 = Ps1CubeMesh::Positions[face.C];
    WriteVertex0(p0);
    WriteVertex1(p1);
    WriteVertex2(p2);
    psyqo::GTE::Kernels::rtpt();

    // FLAG is captured before any other GTE operation can overwrite it.
    m_stats.projectionFlags = psyqo::GTE::readRaw<psyqo::GTE::Register::FLAG, psyqo::GTE::Safe>();
    if (m_stats.projectionFlags != 0) {
        ++m_stats.invalid;
        m_stats.failure = Ps1RenderFailure::Projection;
        return false;
    }

    psyqo::GTE::read<psyqo::GTE::Register::SXY0>(&a.packed);
    psyqo::GTE::read<psyqo::GTE::Register::SXY1>(&b.packed);
    psyqo::GTE::read<psyqo::GTE::Register::SXY2>(&c.packed);
    std::uint32_t rawZ0 = 0;
    std::uint32_t rawZ1 = 0;
    std::uint32_t rawZ2 = 0;
    psyqo::GTE::read<psyqo::GTE::Register::SZ1>(&rawZ0);
    psyqo::GTE::read<psyqo::GTE::Register::SZ2>(&rawZ1);
    psyqo::GTE::read<psyqo::GTE::Register::SZ3>(&rawZ2);
    z0 = ReadDepth(rawZ0);
    z1 = ReadDepth(rawZ1);
    z2 = ReadDepth(rawZ2);

    psyqo::GTE::write<psyqo::GTE::Register::SXY0, psyqo::GTE::Unsafe>(a.packed);
    psyqo::GTE::write<psyqo::GTE::Register::SXY1, psyqo::GTE::Unsafe>(b.packed);
    psyqo::GTE::write<psyqo::GTE::Register::SXY2, psyqo::GTE::Safe>(c.packed);
    psyqo::GTE::Kernels::nclip();
    mac0 = static_cast<std::int32_t>(psyqo::GTE::readRaw<psyqo::GTE::Register::MAC0, psyqo::GTE::Safe>());
    return true;
}

bool Ps1RasterRenderer::QueueClear(psyqo::GPU& gpu) {
    ResetStats(0, 0);
    if (!m_initialized) {
        m_stats.failure = Ps1RenderFailure::NotInitialized;
        return false;
    }
    Ps1FrameContext* context = BeginContext(gpu);
    if (context == nullptr) return false;
    return SubmitContext(gpu, *context);
}

bool Ps1RasterRenderer::QueueCube(psyqo::GPU& gpu, std::uint16_t phaseX, std::uint16_t phaseY) {
    return QueueCubeAtTrz(gpu, phaseX, phaseY, NormalTrz);
}

bool Ps1RasterRenderer::QueueInvalidPose(psyqo::GPU& gpu) {
    return QueueCubeAtTrz(gpu, 0, 0, InvalidTrz);
}

bool Ps1RasterRenderer::QueueCubeAtTrz(psyqo::GPU& gpu, std::uint16_t phaseX, std::uint16_t phaseY,
                                       std::int32_t trz) {
    ResetStats(phaseX, phaseY);
    if (!m_initialized) {
        m_stats.failure = Ps1RenderFailure::NotInitialized;
        return false;
    }
    if (!ConfigureGte(m_stats.phaseX, m_stats.phaseY, trz)) return false;

    Ps1FrameContext* context = BeginContext(gpu);
    if (context == nullptr) return false;

    for (const auto& face : Ps1CubeMesh::Faces) {
        psyqo::Vertex a{};
        psyqo::Vertex b{};
        psyqo::Vertex c{};
        std::int32_t z0 = 0;
        std::int32_t z1 = 0;
        std::int32_t z2 = 0;
        std::int32_t mac0 = 0;
        if (!ProjectFace(face, a, b, c, z0, z1, z2, mac0)) {
            context->Cancel();
            return false;
        }
        if (mac0 == 0) {
            ++m_stats.degenerate;
            continue;
        }
        if (mac0 > 0) {
            ++m_stats.backfaceRejected;
            continue;
        }

        std::uint16_t bucket = 0;
        if (!Ps1DepthBucket::TryMap(z0, z1, z2, bucket)) {
            ++m_stats.invalid;
            m_stats.failure = Ps1RenderFailure::Depth;
            context->Cancel();
            return false;
        }
        auto* fragment = context->TryReserveTriangle();
        if (fragment == nullptr) {
            ++m_stats.capacityFailures;
            m_stats.failure = Ps1RenderFailure::Capacity;
            context->Cancel();
            return false;
        }
        fragment->primitive.setOpaque().setColor(psyqo::Color{.packed = face.Rgb});
        fragment->primitive.setPointA(a).setPointB(b).setPointC(c);
        if (!context->Insert(*fragment, bucket)) {
            ++m_stats.capacityFailures;
            m_stats.failure = Ps1RenderFailure::Capacity;
            context->Cancel();
            return false;
        }
        ++m_stats.submittedTriangles;
    }

    return SubmitContext(gpu, *context);
}

bool Ps1RasterRenderer::QueueDepthDiagnostic(psyqo::GPU& gpu, bool reverseInsertion) {
    ResetStats(0, 0);
    m_stats.reverseInsertion = reverseInsertion;
    if (!m_initialized) {
        m_stats.failure = Ps1RenderFailure::NotInitialized;
        return false;
    }
    Ps1FrameContext* context = BeginContext(gpu);
    if (context == nullptr) return false;

    auto* near = context->TryReserveTriangle();
    auto* far = context->TryReserveTriangle();
    if (near == nullptr || far == nullptr) {
        ++m_stats.capacityFailures;
        m_stats.failure = Ps1RenderFailure::Capacity;
        context->Cancel();
        return false;
    }
    const psyqo::Vertex a{{.x = 100, .y = 80}};
    const psyqo::Vertex b{{.x = 220, .y = 80}};
    const psyqo::Vertex c{{.x = 160, .y = 180}};
    near->primitive.setOpaque().setColor({{.r = 240, .g = 64, .b = 64}}).setPointA(a).setPointB(b).setPointC(c);
    far->primitive.setOpaque().setColor({{.r = 64, .g = 220, .b = 96}}).setPointA(a).setPointB(b).setPointC(c);
    std::uint16_t nearBucket = 0;
    std::uint16_t farBucket = 0;
    if (!Ps1DepthBucket::TryMap(400, 400, 400, nearBucket) || !Ps1DepthBucket::TryMap(600, 600, 600, farBucket)) {
        ++m_stats.invalid;
        m_stats.failure = Ps1RenderFailure::Depth;
        context->Cancel();
        return false;
    }
    const bool firstNear = !reverseInsertion;
    const bool firstInserted = firstNear ? context->Insert(*near, nearBucket) : context->Insert(*far, farBucket);
    const bool secondInserted = firstNear ? context->Insert(*far, farBucket) : context->Insert(*near, nearBucket);
    if (!firstInserted || !secondInserted) {
        ++m_stats.ownershipFailures;
        m_stats.failure = Ps1RenderFailure::Ownership;
        context->Cancel();
        return false;
    }
    m_stats.submittedTriangles = 2;
    return SubmitContext(gpu, *context);
}

bool Ps1RasterRenderer::QueueCapacityDiagnostic(psyqo::GPU& gpu) {
    ResetStats(0, 0);
    Ps1FrameContext* context = BeginContext(gpu, 1);
    if (context == nullptr) return false;

    auto* first = context->TryReserveTriangle();
    if (first == nullptr) {
        ++m_stats.capacityFailures;
        m_stats.failure = Ps1RenderFailure::Capacity;
        context->Cancel();
        return false;
    }
    const psyqo::Vertex a{{.x = 32, .y = 32}};
    const psyqo::Vertex b{{.x = 288, .y = 32}};
    const psyqo::Vertex c{{.x = 160, .y = 224}};
    first->primitive.setOpaque().setColor({{.r = 240, .g = 160, .b = 48}}).setPointA(a).setPointB(b).setPointC(c);
    const std::uint16_t bucket = 128;
    if (!context->Insert(*first, bucket)) {
        ++m_stats.capacityFailures;
        m_stats.failure = Ps1RenderFailure::Capacity;
        context->Cancel();
        return false;
    }

    // The second visible packet must fail at reservation, before any packet
    // storage is written. This is the intentional capacity fault.
    auto* second = context->TryReserveTriangle();
    if (second != nullptr) {
        ++m_stats.capacityFailures;
        m_stats.failure = Ps1RenderFailure::Capacity;
        context->Cancel();
        return false;
    }
    ++m_stats.capacityFailures;
    m_stats.submittedTriangles = 1;
    m_stats.guardsIntact = context->GuardsIntact();
    if (!m_stats.guardsIntact) ++m_stats.guardFailures;
    m_stats.failure = Ps1RenderFailure::Capacity;
    context->Cancel();
    return false;
}

bool Ps1RasterRenderer::QueueCompletionStress(psyqo::GPU& gpu) {
    ResetStats(0, 0);
    Ps1FrameContext* context = BeginContext(gpu);
    if (context == nullptr) return false;

    for (unsigned i = 0; i < CompletionStressTriangleCount; ++i) {
        auto* fragment = context->TryReserveTriangle();
        if (fragment == nullptr) {
            ++m_stats.capacityFailures;
            m_stats.failure = Ps1RenderFailure::Capacity;
            context->Cancel();
            return false;
        }
        const psyqo::Vertex a{{.x = 24, .y = 24}};
        const psyqo::Vertex b{{.x = 296, .y = 24}};
        const psyqo::Vertex c{{.x = static_cast<std::int16_t>(160 + (i & 7u) * 4),
                               .y = static_cast<std::int16_t>(216 - (i & 3u) * 3)}};
        fragment->primitive.setOpaque().setColor({{.r = static_cast<std::uint8_t>(32u + (i & 31u)),
                                                    .g = static_cast<std::uint8_t>(80u + (i & 63u)),
                                                    .b = 160}})
            .setPointA(a)
            .setPointB(b)
            .setPointC(c);
        if (!context->Insert(*fragment, static_cast<std::uint16_t>(i & 255u))) {
            ++m_stats.capacityFailures;
            m_stats.failure = Ps1RenderFailure::Capacity;
            context->Cancel();
            return false;
        }
        ++m_stats.submittedTriangles;
    }
    return SubmitContext(gpu, *context);
}

bool Ps1RasterRenderer::BeginAuthoredFrame(psyqo::GPU& gpu) {
    ResetStats(0, 0);
    m_authoredContext = nullptr;
    m_nearDepth = m_farDepth = 0.0f;
    if (!m_initialized) {
        m_stats.failure = Ps1RenderFailure::NotInitialized;
        return false;
    }
    m_authoredContext = BeginContext(gpu, Ps1FrameContext::TriangleCapacity, true);
    return m_authoredContext != nullptr;
}

bool Ps1RasterRenderer::BeginAuthoredCamera(bool clearEnabled, psyqo::Color clearColor, float nearPlane, float farPlane) {
    if (!Ps1AuthoredProjection::ValidDepthRange(nearPlane, farPlane)) {
        ++m_stats.invalid; m_stats.failure = Ps1RenderFailure::Projection;
        CancelAuthoredFrame(); return false;
    }
    m_nearDepth = nearPlane * Ps1AuthoredProjection::UnitsPerEngineUnit;
    m_farDepth = farPlane * Ps1AuthoredProjection::UnitsPerEngineUnit;
    m_depthRange = Ps1DepthBucket::Prepare(m_nearDepth, m_farDepth);
    if (m_authoredContext != nullptr && m_authoredContext->BeginCamera(clearEnabled, clearColor)) return true;
    ++m_stats.capacityFailures;
    m_stats.failure = Ps1RenderFailure::Capacity;
    CancelAuthoredFrame();
    return false;
}

void Ps1RasterRenderer::AdvanceUnsubmittedFrame() {
    // GPU::flip still changes parity. Advancing this sequence prevents the next reuse of a
    // queued context from being mistaken for the immediately following submitted frame.
    ResetStats(0, 0);
}

void Ps1RasterRenderer::WriteAuthoredPose(const Ps1GtePose& pose) {
    psyqo::Matrix33 rotation;
    for (unsigned row = 0; row < 3; ++row) {
        rotation.vs[row].x = psyqo::FixedPoint<12>(static_cast<std::int32_t>(pose.Rotation[row][0]), psyqo::FixedPoint<12>::RAW);
        rotation.vs[row].y = psyqo::FixedPoint<12>(static_cast<std::int32_t>(pose.Rotation[row][1]), psyqo::FixedPoint<12>::RAW);
        rotation.vs[row].z = psyqo::FixedPoint<12>(static_cast<std::int32_t>(pose.Rotation[row][2]), psyqo::FixedPoint<12>::RAW);
    }
    psyqo::GTE::writeSafe<psyqo::GTE::PseudoRegister::Rotation>(rotation);
    psyqo::GTE::write<psyqo::GTE::Register::TRX, psyqo::GTE::Safe>(static_cast<std::uint32_t>(pose.Translation[0]));
    psyqo::GTE::write<psyqo::GTE::Register::TRY, psyqo::GTE::Safe>(static_cast<std::uint32_t>(pose.Translation[1]));
    psyqo::GTE::write<psyqo::GTE::Register::TRZ, psyqo::GTE::Safe>(static_cast<std::uint32_t>(pose.Translation[2]));
    psyqo::GTE::write<psyqo::GTE::Register::H, psyqo::GTE::Safe>(static_cast<std::uint32_t>(pose.ProjectionDistance));
    psyqo::GTE::write<psyqo::GTE::Register::DQA, psyqo::GTE::Safe>(static_cast<std::uint32_t>(0));
    psyqo::GTE::write<psyqo::GTE::Register::DQB, psyqo::GTE::Safe>(static_cast<std::uint32_t>(0));
    psyqo::GTE::write<psyqo::GTE::Register::OFX, psyqo::GTE::Safe>(
        static_cast<std::uint32_t>(psyqo::FixedPoint<16>(160.0).raw()));
    psyqo::GTE::write<psyqo::GTE::Register::OFY, psyqo::GTE::Safe>(
        static_cast<std::uint32_t>(psyqo::FixedPoint<16>(120.0).raw()));
}

void Ps1RasterRenderer::WriteAuthoredLighting(const Ps1GteLighting& lighting, psyqo::Color materialColor) {
    psyqo::Matrix33 lightMatrix;
    psyqo::Matrix33 colorMatrix;
    for (unsigned row = 0; row < 3; ++row) {
        lightMatrix.vs[row].x = psyqo::FixedPoint<12>(static_cast<std::int32_t>(lighting.LightMatrix[row][0]), psyqo::FixedPoint<12>::RAW);
        lightMatrix.vs[row].y = psyqo::FixedPoint<12>(static_cast<std::int32_t>(lighting.LightMatrix[row][1]), psyqo::FixedPoint<12>::RAW);
        lightMatrix.vs[row].z = psyqo::FixedPoint<12>(static_cast<std::int32_t>(lighting.LightMatrix[row][2]), psyqo::FixedPoint<12>::RAW);
        colorMatrix.vs[row].x = psyqo::FixedPoint<12>(static_cast<std::int32_t>(lighting.ColorMatrix[row][0]), psyqo::FixedPoint<12>::RAW);
        colorMatrix.vs[row].y = psyqo::FixedPoint<12>(static_cast<std::int32_t>(lighting.ColorMatrix[row][1]), psyqo::FixedPoint<12>::RAW);
        colorMatrix.vs[row].z = psyqo::FixedPoint<12>(static_cast<std::int32_t>(lighting.ColorMatrix[row][2]), psyqo::FixedPoint<12>::RAW);
    }
    psyqo::GTE::writeSafe<psyqo::GTE::PseudoRegister::Light>(lightMatrix);
    psyqo::GTE::writeSafe<psyqo::GTE::PseudoRegister::Color>(colorMatrix);
    psyqo::GTE::write<psyqo::GTE::Register::RBK, psyqo::GTE::Safe>(static_cast<std::uint32_t>(lighting.BackgroundColor[0]));
    psyqo::GTE::write<psyqo::GTE::Register::GBK, psyqo::GTE::Safe>(static_cast<std::uint32_t>(lighting.BackgroundColor[1]));
    psyqo::GTE::write<psyqo::GTE::Register::BBK, psyqo::GTE::Safe>(static_cast<std::uint32_t>(lighting.BackgroundColor[2]));
    // ncct multiplies its result by the material colour held in RGB, and copies RGB's
    // high byte (the CODE field) into every colour it emits.  Preloading the opaque
    // gouraud-triangle command word there means RGB0 reads back as a finished first word.
    const std::uint32_t code = psyqo::Prim::GouraudTriangle().setOpaque().getCommandWord();
    psyqo::GTE::write<psyqo::GTE::Register::RGB, psyqo::GTE::Safe>(code | (materialColor.packed & 0x00ffffffu));
}

bool Ps1RasterRenderer::QueueAuthoredMesh(const Ps1GtePose& pose, const std::int16_t* vertices, std::uint32_t vertexCount,
                                          const std::uint16_t* indices, std::uint32_t indexCount, psyqo::Color color,
                                          bool doubleSided, const std::int16_t* normals, const Ps1GteLighting* lighting,
                                          const Ps1MeshUv* uvs, const Ps1MeshTexture* texture, Ps1Vector3 normalScale) {
    Ps1FrameContext* context = m_authoredContext;
    if (context == nullptr) {
        ++m_stats.ownershipFailures;
        m_stats.failure = Ps1RenderFailure::Ownership;
        return false;
    }
    if (!(m_nearDepth > 0 && m_farDepth > m_nearDepth) ||
        vertices == nullptr || indices == nullptr || vertexCount == 0 || indexCount == 0 || indexCount % 3u != 0 ||
        (texture != nullptr && (uvs == nullptr || !IsPs1MeshTextureValid(*texture)))) {
        ++m_stats.invalid;
        m_stats.failure = Ps1RenderFailure::Projection;
        context->Cancel();
        m_authoredContext = nullptr;
        return false;
    }
    const bool lit = normals != nullptr && lighting != nullptr;
#if defined(PS1_CPU_PROFILE)
    m_stats.meshInputs += indexCount / 3;
#endif
    Ps1CameraClip::SideCache sides;
    const bool objectSafe = Ps1CameraClip::WhollyGteSafe(pose, m_depthRange) ||
        (vertexCount <= indexCount && Ps1CameraClip::AllVerticesGteSafe(
            pose, vertices, vertexCount, m_nearDepth, m_farDepth, &sides));
    const bool directNormals = !lit || (normalScale.X > 0 && normalScale.X == normalScale.Y && normalScale.X == normalScale.Z);
    const auto reject = [&]() {
        ++m_stats.invalid; m_stats.failure = Ps1RenderFailure::Projection;
        context->Cancel(); m_authoredContext = nullptr; return false;
    };
    WriteAuthoredPose(pose);
    if (lit) WriteAuthoredLighting(*lighting, color);
    // Attribute colours are already lit by NCCT. Intersections interpolate those colours, not normals.
    const auto packedColor = [](const Ps1ClipVertex& v) {
        const auto channel = [](float value) { return static_cast<std::uint32_t>(Ps1AuthoredProjection::RoundBounded(value)); };
        return channel(v.R) | (channel(v.G) << 8) | (channel(v.B) << 16);
    };
    const auto shade = [&](const std::int16_t (&n)[3][3], std::uint32_t (&rgb)[3]) {
        WriteVertex0({n[0][0], n[0][1], n[0][2]});
        WriteVertex1({n[1][0], n[1][1], n[1][2]});
        WriteVertex2({n[2][0], n[2][1], n[2][2]});
        psyqo::GTE::Kernels::ncct();
        psyqo::GTE::read<psyqo::GTE::Register::RGB0>(&rgb[0]);
        psyqo::GTE::read<psyqo::GTE::Register::RGB1>(&rgb[1]);
        psyqo::GTE::read<psyqo::GTE::Register::RGB2>(&rgb[2]);
        for (unsigned i = 0; i < 3; ++i) {
            rgb[i] &= 0x00ffffffu;
            if (!m_stats.litSampled) m_stats.litVertexColors[i] = rgb[i];
        }
        m_stats.litSampled = true;
    };
    const auto emit = [&](const Ps1CubeMesh::Position& p0, const Ps1CubeMesh::Position& p1,
                          const Ps1CubeMesh::Position& p2, const Ps1ClipVertex* attributes, const std::uint32_t* directRgb,
                          const std::uint16_t* directIds) -> bool {
        const bool hardwareDepths = directRgb != nullptr || directIds != nullptr;
        WriteVertex0(p0);
        WriteVertex1(p1);
        WriteVertex2(p2);
        psyqo::GTE::Kernels::rtpt();
        m_stats.projectionFlags = psyqo::GTE::readRaw<psyqo::GTE::Register::FLAG, psyqo::GTE::Safe>();
        if (m_stats.projectionFlags != 0) {
            ++m_stats.invalid;
            m_stats.failure = Ps1RenderFailure::Projection;
            context->Cancel();
            m_authoredContext = nullptr;
            return false;
        }
        // RTPT populated the SXY FIFO. NCLIP consumes it in place and leaves SZ intact.
        psyqo::GTE::Kernels::nclip();
        const std::int32_t mac0 = static_cast<std::int32_t>(psyqo::GTE::readRaw<psyqo::GTE::Register::MAC0, psyqo::GTE::Safe>());
        if (mac0 == 0) {
            ++m_stats.degenerate;
            return true;
        }
        if (mac0 > 0 && !doubleSided) {
            ++m_stats.backfaceRejected;
            return true;
        }
        psyqo::Vertex a{};
        psyqo::Vertex b{};
        psyqo::Vertex c{};
        psyqo::GTE::read<psyqo::GTE::Register::SXY0>(&a.packed);
        psyqo::GTE::read<psyqo::GTE::Register::SXY1>(&b.packed);
        psyqo::GTE::read<psyqo::GTE::Register::SXY2>(&c.packed);
        std::uint32_t depths[3]{};
        if (hardwareDepths) {
            psyqo::GTE::read<psyqo::GTE::Register::SZ1>(&depths[0]);
            psyqo::GTE::read<psyqo::GTE::Register::SZ2>(&depths[1]);
            psyqo::GTE::read<psyqo::GTE::Register::SZ3>(&depths[2]);
        }
        std::uint16_t bucket = 0;
        const bool mapped = hardwareDepths
            ? Ps1DepthBucket::TryMapHardware(m_depthRange, ReadDepth(depths[0]), ReadDepth(depths[1]),
                                             ReadDepth(depths[2]), m_nearDepth, m_farDepth, bucket)
            : Ps1DepthBucket::TryMap(attributes[0].Z, attributes[1].Z, attributes[2].Z, m_nearDepth, m_farDepth, bucket);
        if (!mapped) {
            ++m_stats.invalid;
            m_stats.failure = Ps1RenderFailure::Depth;
            context->Cancel();
            m_authoredContext = nullptr;
            return false;
        }

        std::uint32_t shaded[3];
        if (directIds) {
            if (lit) {
                std::int16_t n[3][3];
                for (unsigned i = 0; i < 3; ++i) {
                    const auto* normal = normals + directIds[i] * 3;
                    n[i][0] = normal[0]; n[i][1] = normal[1]; n[i][2] = normal[2];
                }
                shade(n, shaded);
            } else {
                shaded[0] = shaded[1] = shaded[2] = color.packed & 0xffffffu;
            }
            directRgb = shaded;
        }
        const std::uint32_t rgb0 = directRgb ? directRgb[0] : packedColor(attributes[0]);
        const std::uint32_t rgb1 = directRgb ? directRgb[1] : packedColor(attributes[1]);
        const std::uint32_t rgb2 = directRgb ? directRgb[2] : packedColor(attributes[2]);
        if (texture != nullptr) {
            auto* fragment = context->TryReserveTexturedTriangle();
            if (fragment == nullptr) {
                ++m_stats.capacityFailures;
                m_stats.failure = Ps1RenderFailure::Capacity;
                context->Cancel(); m_authoredContext = nullptr;
                return false;
            }
            const psyqo::Vertex points[3] = {a, b, c};
            Ps1MeshUv triangleUvs[3];
            for (unsigned i = 0; i < 3; ++i) {
                triangleUvs[i] = directIds ? uvs[directIds[i]] : Ps1MeshUv{attributes[i].U, attributes[i].V};
            }
            const psyqo::Color colors[3] = {{.packed = rgb0 & 0x00ffffffu}, {.packed = rgb1 & 0x00ffffffu}, {.packed = rgb2 & 0x00ffffffu}};
            if (!BuildPs1MeshTriangle(fragment->primitive, points, triangleUvs, colors, *texture, !hardwareDepths) ||
                !context->Insert(*fragment, bucket)) {
                ++m_stats.invalid;
                m_stats.failure = Ps1RenderFailure::Projection;
                context->Cancel(); m_authoredContext = nullptr;
                return false;
            }
        } else {
            // Equal final NCCT/interpolated colours need no gradient packet. Keep the
            // computed illumination, using the existing flat pool without extra RAM.
            const auto packet = Ps1UntexturedTrianglePacket::Reserve(*context, rgb0, rgb1, rgb2);
            if (packet.Flat == nullptr && packet.Gouraud == nullptr) {
                ++m_stats.capacityFailures;
                m_stats.failure = Ps1RenderFailure::Capacity;
                context->Cancel();
                m_authoredContext = nullptr;
                return false;
            }
            bool inserted;
            if (packet.Flat != nullptr) {
                packet.Flat->primitive.setOpaque().setColor(psyqo::Color{.packed = rgb0 & 0x00ffffffu});
                packet.Flat->primitive.setPointA(a).setPointB(b).setPointC(c);
                inserted = context->Insert(*packet.Flat, bucket);
            } else {
                packet.Gouraud->primitive.setColorAPacked(rgb0 | psyqo::Prim::GouraudTriangle().setOpaque().getCommandWord());
                packet.Gouraud->primitive.setColorB(psyqo::Color{.packed = rgb1 & 0x00ffffffu});
                packet.Gouraud->primitive.setColorC(psyqo::Color{.packed = rgb2 & 0x00ffffffu});
                packet.Gouraud->primitive.setPointA(a).setPointB(b).setPointC(c);
                inserted = context->Insert(*packet.Gouraud, bucket);
            }
            if (!inserted) {
                ++m_stats.capacityFailures;
                m_stats.failure = Ps1RenderFailure::Capacity;
                context->Cancel();
                m_authoredContext = nullptr;
                return false;
            }
        }
        ++m_stats.submittedTriangles;
        return true;
    };
    // Direct path: all vertices are in the GTE volume and the normal transform is
    // a rotation only. Validate referenced inputs even for faces rejected by NCLIP.
    const auto point = [&](unsigned index) {
        const auto* p = vertices + index * 3;
        return Ps1CubeMesh::Position{p[0], p[1], p[2]};
    };
    if (objectSafe && directNormals) {
        for (std::uint32_t triangle = 0; triangle < indexCount; triangle += 3) {
            const auto* ids = indices + triangle;
            for (unsigned i = 0; i < 3; ++i) {
                if (ids[i] >= vertexCount) return reject();
                if (texture && !IsPs1MeshUvValid(uvs[ids[i]])) return reject();
                if (lit && !Ps1AuthoredLighting::IsValidNormal(normals + ids[i] * 3)) return reject();
            }
            if (!emit(point(ids[0]), point(ids[1]), point(ids[2]), nullptr, nullptr, ids)) return false;
        }
        return true;
    }
    // Clip resets the output count and writes every live vertex. Reuse this buffer across triangles.
    Ps1ClipPolygon clipped{};
    for (std::uint32_t triangle = 0; triangle < indexCount; triangle += 3) {
        const std::uint16_t ids[3] = {indices[triangle], indices[triangle + 1], indices[triangle + 2]};
        unsigned side = 0;
        if (sides.Valid && !objectSafe) {
            for (auto id : ids) {
                if (id >= vertexCount || (texture && !IsPs1MeshUvValid(uvs[id]))) return reject();
            }
            const auto& a = sides.Points[ids[0]];
            const auto& b = sides.Points[ids[1]];
            const auto& c = sides.Points[ids[2]];
            const unsigned outside = a.Outside | b.Outside | c.Outside;
            if (!outside && directNormals) {
                if (lit) for (auto id : ids) {
                    if (!Ps1AuthoredLighting::IsValidNormal(normals + id * 3)) return reject();
                }
                if (!emit(point(ids[0]), point(ids[1]), point(ids[2]), nullptr, nullptr, ids)) return false;
                continue;
            }
            const unsigned nearby = a.Nearby | b.Nearby | c.Nearby;
            if (outside && !(nearby & (nearby - 1))) {
                if (a.Outside & b.Outside & c.Outside) {
#if defined(PS1_CPU_PROFILE)
                    ++m_stats.sideRejected;
#endif
                    continue;
                }
                side = nearby;
            }
        }
        Ps1ClipVertex input[3]{};
        const std::uint32_t baseRgb = color.packed & 0x00ffffffu;
        std::uint32_t rgb[3] = {baseRgb, baseRgb, baseRgb};
        for (unsigned i = 0; i < 3; ++i) {
            if (ids[i] >= vertexCount) return reject();
            if (!objectSafe) {
                if (sides.Valid) {
                    const auto& v = sides.Points[ids[i]];
                    input[i].X = v.X; input[i].Y = v.Y; input[i].Z = v.Z;
                } else input[i] = Ps1CameraClip::Transform(pose, &vertices[ids[i] * 3]);
            }
            if (texture != nullptr) {
                input[i].U = uvs[ids[i]].U; input[i].V = uvs[ids[i]].V;
                if (!IsPs1MeshUvValid(uvs[ids[i]])) return reject();
            }
        }
        if (lit) {
            std::int16_t scaledNormals[3][3];
            bool valid = true;
            for (unsigned i = 0; i < 3; ++i) {
                const auto* n = normals + ids[i]*3;
                if (directNormals) {
                    valid = valid && Ps1AuthoredLighting::IsValidNormal(n);
                    for (unsigned j = 0; j < 3; ++j) scaledNormals[i][j] = n[j];
                } else valid = valid && Ps1AuthoredLighting::TryScaleNormal(n, normalScale, scaledNormals[i]);
            }
            if (!valid) {
                // As before, invalid normals on fully clipped triangles do not cancel the frame.
                if (!objectSafe && Ps1CameraClip::Clip(input, m_nearDepth, m_farDepth,
                    static_cast<float>(pose.ProjectionDistance), clipped) && clipped.Count < 3) continue;
                return reject();
            }
            shade(scaledNormals, rgb);
        }
        bool safe = pose.VertexScale == 1.0f;
        if (!objectSafe) for (const auto& v : input) {
            safe = safe && Ps1CameraClip::Inside(v, m_nearDepth, m_farDepth, static_cast<float>(pose.ProjectionDistance)) &&
                v.Z > pose.ProjectionDistance / 2 + 1 && v.Z <= 32760 &&
                v.X >= -32760 && v.X <= 32760 && v.Y >= -32760 && v.Y <= 32760;
        }
        if (safe) {
            if (!emit(point(ids[0]), point(ids[1]), point(ids[2]), input, rgb, nullptr)) return false;
            continue;
        }
        // Clip only once, with the final vertex colours. Interior triangles above
        // used the original GTE coordinates and did not need interpolation.
        for (unsigned i = 0; i < 3; ++i) {
            input[i].R = rgb[i] & 255u; input[i].G = (rgb[i] >> 8) & 255u; input[i].B = (rgb[i] >> 16) & 255u;
        }
#if defined(PS1_CPU_PROFILE)
        if (side) ++m_stats.sideClipped;
        else ++m_stats.generalClipped;
#endif
        if (side) {
            if (!Ps1CameraClip::ClipSide(input, side, static_cast<float>(pose.ProjectionDistance), clipped)) return reject();
        } else if (!Ps1CameraClip::Clip(input, m_nearDepth, m_farDepth, static_cast<float>(pose.ProjectionDistance), clipped)) return reject();
        if (clipped.Count < 3) continue;
        // Only clipped geometry uses camera-space vertices and identity rotation; RTPT still performs projection.
        Ps1GtePose identity{};
        identity.Rotation[0][0] = identity.Rotation[1][1] = identity.Rotation[2][2] = 4096;
        identity.ProjectionDistance = pose.ProjectionDistance;
        WriteAuthoredPose(identity);
        if (side) {
            // One plane produces at most a quad. Convert the shared fan vertices once.
            Ps1CubeMesh::Position points[4];
            if (clipped.Count > 4) return reject();
            for (unsigned i = 0; i < clipped.Count; ++i) {
                std::int16_t v[3];
                if (!Ps1CameraClip::ToGte(clipped.Vertices[i], 1.0f, v)) return reject();
                points[i] = {v[0], v[1], v[2]};
            }
            if (!emit(points[0], points[1], points[2], clipped.Vertices, nullptr, nullptr)) return false;
            if (clipped.Count == 4) {
                clipped.Vertices[1] = clipped.Vertices[2];
                clipped.Vertices[2] = clipped.Vertices[3];
                if (!emit(points[0], points[2], points[3], clipped.Vertices, nullptr, nullptr)) return false;
            }
            WriteAuthoredPose(pose);
            continue;
        }
        float minimum = clipped.Vertices[0].Z, maximum = minimum;
        for (unsigned i = 1; i < clipped.Count; ++i) {
            if (clipped.Vertices[i].Z < minimum) minimum = clipped.Vertices[i].Z;
            if (clipped.Vertices[i].Z > maximum) maximum = clipped.Vertices[i].Z;
        }
        const float ratio = Ps1CameraClip::BandRatio(static_cast<float>(pose.ProjectionDistance));
        if (!(ratio > 1)) return reject();
        float bandNear = minimum;
        do {
            float bandFar = bandNear * ratio;
            if (bandFar > maximum) bandFar = maximum;
            Ps1ClipPolygon band{};
            if (bandNear == minimum && bandFar == maximum) band = clipped;
            else if (!Ps1CameraClip::DepthBand(clipped, bandNear, bandFar, band)) return reject();
            const float scale = Ps1CameraClip::Normalization(bandNear, bandFar, static_cast<float>(pose.ProjectionDistance));
            for (unsigned fan = 1; fan + 1 < band.Count; ++fan) {
                const Ps1ClipVertex attributes[3] = {band.Vertices[0], band.Vertices[fan], band.Vertices[fan+1]};
                Ps1CubeMesh::Position points[3]{};
                for (unsigned i = 0; i < 3; ++i) {
                    std::int16_t converted[3];
                    if (!Ps1CameraClip::ToGte(attributes[i], scale, converted)) return reject();
                    points[i] = {converted[0], converted[1], converted[2]};
                }
                if (!emit(points[0], points[1], points[2], attributes, nullptr, nullptr)) return false;
            }
            if (bandFar >= maximum) break;
            if (!(bandFar > bandNear)) return reject();
            bandNear = bandFar;
        } while (true);
        WriteAuthoredPose(pose);
    }
    return true;
}

bool Ps1RasterRenderer::QueueAuthoredUiTriangle(const Ps1UiTriangle& triangle, psyqo::Color color,
                                                bool semiTransparent, std::uint16_t bucket) {
    Ps1FrameContext* context = m_authoredContext;
    if (context == nullptr) {
        ++m_stats.ownershipFailures;
        m_stats.failure = Ps1RenderFailure::Ownership;
        return false;
    }
    Ps1FrameContext::UiTriangleFragment* fragment = context->TryAppendUiTriangle(bucket);
    if (fragment == nullptr) {
        ++m_stats.capacityFailures;
        m_stats.failure = Ps1RenderFailure::Capacity;
        return false;
    }
    auto vertex = [](const Ps1UiVertex& input) {
        return psyqo::Vertex{{.x = input.x, .y = input.y}};
    };
    fragment->primitive = psyqo::Prim::Triangle(color);
    if (semiTransparent) fragment->primitive.setSemiTrans();
    fragment->primitive.setPointA(vertex(triangle.a));
    fragment->primitive.setPointB(vertex(triangle.b));
    fragment->primitive.setPointC(vertex(triangle.c));
    ++m_stats.uiTriangles;
    return true;
}

bool Ps1RasterRenderer::QueueAuthoredUiSprite(const Ps1UiVertex (&vertices)[4], std::uint16_t vramX,
                                              std::uint16_t vramY, std::uint16_t clutX, std::uint16_t clutY,
                                              std::uint16_t pixelsPerWord,
                                              psyqo::Color modulation, bool semiTransparent, std::uint16_t bucket,
                                              const void* cacheSource, std::uint32_t cacheRevision) {
    Ps1FrameContext* context = m_authoredContext;
    if (context == nullptr) {
        ++m_stats.ownershipFailures;
        m_stats.failure = Ps1RenderFailure::Ownership;
        return false;
    }
    Ps1FrameContext::TexturedQuadFragment* fragment = context->TryAppendTexturedQuad(bucket);
    if (fragment == nullptr) {
        ++m_stats.capacityFailures;
        m_stats.failure = Ps1RenderFailure::Capacity;
        return false;
    }
    if (!context->ReuseTexturedQuad(*fragment, cacheSource, cacheRevision)) {
        const std::uint16_t baseU = static_cast<std::uint16_t>((vramX % 64u) * pixelsPerWord);
        const std::uint16_t baseV = static_cast<std::uint16_t>(vramY % 256u);
        const auto point = [](const Ps1UiVertex& input) {
            return psyqo::Vertex{{.x = input.x, .y = input.y}};
        };
        const auto uv = [baseU, baseV](const Ps1UiVertex& input) {
            return psyqo::PrimPieces::UVCoords{static_cast<std::uint8_t>(baseU + input.u),
                                                static_cast<std::uint8_t>(baseV + input.v)};
        };
        const auto paddedUv = [baseU, baseV](const Ps1UiVertex& input) {
            return psyqo::PrimPieces::UVCoordsPadded{static_cast<std::uint8_t>(baseU + input.u),
                                                      static_cast<std::uint8_t>(baseV + input.v), 0};
        };
        psyqo::PrimPieces::TPageAttr page;
        page.setPageX(static_cast<std::uint8_t>(vramX / 64u));
        page.setPageY(static_cast<std::uint8_t>(vramY / 256u));
        page.set(pixelsPerWord == 4u ? psyqo::Prim::TPageAttr::Tex4Bits :
                 pixelsPerWord == 2u ? psyqo::Prim::TPageAttr::Tex8Bits : psyqo::Prim::TPageAttr::Tex16Bits);
        if (semiTransparent) page.set(psyqo::Prim::TPageAttr::HalfBackAndHalfFront);
        const psyqo::PrimPieces::ClutIndex clut(static_cast<std::uint16_t>(clutX / 16u), clutY);
        fragment->primitive = psyqo::Prim::TexturedQuad(modulation);
        if (semiTransparent) fragment->primitive.setSemiTrans();
        else fragment->primitive.setOpaque();
        fragment->primitive.pointA = point(vertices[0]);
        fragment->primitive.uvA = uv(vertices[0]);
        fragment->primitive.clutIndex = clut;
        fragment->primitive.pointB = point(vertices[1]);
        fragment->primitive.uvB = uv(vertices[1]);
        fragment->primitive.tpage = page;
        fragment->primitive.pointC = point(vertices[2]);
        fragment->primitive.uvC = paddedUv(vertices[2]);
        fragment->primitive.pointD = point(vertices[3]);
        fragment->primitive.uvD = paddedUv(vertices[3]);
        context->RememberTexturedQuad(*fragment, cacheSource, cacheRevision);
    }
    ++m_stats.uiSprites;
    m_stats.uiTriangles = static_cast<std::uint16_t>(m_stats.uiTriangles + 2u);
    return true;
}

void Ps1RasterRenderer::CancelAuthoredFrame() {
    Ps1FrameContext* context = m_authoredContext;
    m_authoredContext = nullptr;
    if (context != nullptr && context->IsBuilding()) {
        context->Cancel();
    }
}

bool Ps1RasterRenderer::SubmitAuthoredFrame(psyqo::GPU& gpu, psyqo::Color clearColor) {
    Ps1FrameContext* context = m_authoredContext;
    m_authoredContext = nullptr;
    if (context == nullptr) {
        ++m_stats.ownershipFailures;
        m_stats.failure = Ps1RenderFailure::Ownership;
        return false;
    }
    return SubmitContext(gpu, *context, clearColor);
}

}  // namespace helengine::ps1
