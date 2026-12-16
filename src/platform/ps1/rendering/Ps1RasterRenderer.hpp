#pragma once

#include "platform/ps1/rendering/Ps1AuthoredLighting.hpp"
#include "platform/ps1/rendering/Ps1AuthoredProjection.hpp"
#include "platform/ps1/rendering/Ps1CameraClip.hpp"
#include "platform/ps1/rendering/Ps1AuthoredUiGeometry.hpp"
#include "platform/ps1/rendering/Ps1CubeMesh.hpp"
#include "platform/ps1/rendering/Ps1FrameContext.hpp"
#include "platform/ps1/rendering/Ps1TexturedMesh.hpp"
#include "psyqo/gpu.hh"
#include "psyqo/primitives/common.hh"
#include "psyqo/trigonometry.hh"

#include <cstdint>

namespace helengine::ps1 {

enum class Ps1RenderFailure : std::uint8_t {
    None,
    NotInitialized,
    Ownership,
    Projection,
    Depth,
    Capacity,
    Guard,
    Submission,
};

/** Per-frame evidence kept in target RAM for low-frequency startup diagnostics. */
struct Ps1RenderStats {
    std::uint16_t phaseX = 0;
    std::uint16_t phaseY = 0;
    std::uint32_t sceneSequence = 0;
    std::uint32_t lastSubmissionSequence = 0;
#if defined(PS1_CPU_PROFILE)
    // Counts are input triangles, before culling, fan expansion or packet allocation.
    std::uint32_t meshInputs = 0, sideRejected = 0, sideClipped = 0, generalClipped = 0;
#endif
    std::uint16_t submittedTriangles = 0;
    std::uint16_t backfaceRejected = 0;
    std::uint16_t degenerate = 0;
    std::uint16_t invalid = 0;
    std::uint16_t capacityFailures = 0;
    std::uint16_t uiSprites = 0;
    std::uint16_t uiTriangles = 0;
    std::uint16_t ownershipFailures = 0;
    std::uint16_t guardFailures = 0;
    std::uint32_t projectionFlags = 0;
    std::uint32_t packetCount = 0;
    std::uint32_t highWaterBytes = 0;
    std::uint32_t peakPacketCount = 0;
    std::uint32_t peakHighWaterBytes = 0;
    std::uint32_t capacityLimit = 0;
    std::uint32_t overflowBytes = 0;
    std::uint32_t peakOverflowBytes = 0;
    /// Latest parity payload, both parity heap reservations and peak since last configuration.
    std::uint32_t bufferUsedBytes = 0;
    std::uint32_t bufferReservedBytes = 0;
    std::uint32_t bufferPeakBytes = 0;
    std::uint32_t bufferLimitPerParity = 0;
    /// <summary>Packed per-vertex colors the GTE produced for the frame's first lit triangle.</summary>
    std::uint32_t litVertexColors[3] = {0, 0, 0};
    /// <summary>True once litVertexColors holds a sample from this frame.</summary>
    bool litSampled = false;
    Ps1RenderFailure failure = Ps1RenderFailure::None;
    bool reverseInsertion = false;
    bool guardsIntact = true;
};

/**
 * Fixed-pose unlit renderer.  It owns two frame contexts and emits only flat,
 * opaque triangles; PSYQo retains ownership of presentation and VBlank.
 */
class Ps1RasterRenderer final {
  public:
    void Initialize();
#if defined(PS1_HVID) && defined(PS1_SCENE_MODULES)
    /** Borrows the scene-owned fullscreen backend for copy commands inside each frame DMA chain. */
    void SetVideoBackend(Ps1HvidBackend* backend) { m_videoBackend = backend; }
#endif
    /** Fence/free authored overflow before Core updates, loading, or scene retirement. */
    bool ReclaimCompletedPackets(psyqo::GPU& gpu);
    /** Advances parity ownership when a nonblocking module fence deliberately queues no DMA chain. */
    void AdvanceUnsubmittedFrame();
    bool QueueClear(psyqo::GPU& gpu);
    bool QueueCube(psyqo::GPU& gpu, std::uint16_t phaseX, std::uint16_t phaseY);
    bool QueueInvalidPose(psyqo::GPU& gpu);
    bool QueueDepthDiagnostic(psyqo::GPU& gpu, bool reverseInsertion);
    bool QueueCapacityDiagnostic(psyqo::GPU& gpu);
    bool QueueCompletionStress(psyqo::GPU& gpu);

    /**
     * Authored frame path used by the Core render manager: begin one frame context, queue each
     * drawable's triangles through the GTE with its own pose, then submit with the camera's clear
     * color. Any failure cancels the context and records the failure kind in the stats.
     */
    bool BeginAuthoredFrame(psyqo::GPU& gpu);
    /** Separates camera buckets and applies the authored clear policy within one frame. */
    bool BeginAuthoredCamera(bool clearEnabled, psyqo::Color clearColor, float nearPlane, float farPlane);
    /// <summary>Queues authored geometry; normalScale supplies inverse-scale normalization before NCCT.</summary>
    bool QueueAuthoredMesh(const Ps1GtePose& pose, const std::int16_t* vertices, std::uint32_t vertexCount,
                           const std::uint16_t* indices, std::uint32_t indexCount, psyqo::Color color, bool doubleSided,
                           const std::int16_t* normals = nullptr, const Ps1GteLighting* lighting = nullptr,
                           const Ps1MeshUv* uvs = nullptr, const Ps1MeshTexture* texture = nullptr,
                           Ps1Vector3 normalScale = {1.0f, 1.0f, 1.0f});
    // A pending UI entry has room for a quad. Flat triangles use its first
    // three positions directly and never read the fourth slot or any UVs.
    bool QueueAuthoredUiTriangle(const Ps1UiVertex (&vertices)[4], psyqo::Color color, bool semiTransparent,
                                 std::uint16_t bucket);
    // The page parameters are constant across glyphs of the same atlas.
    // Resolve them lazily so a fully retained run reads no texture metadata.
    template<class Packet>
    unsigned QueueAuthoredUiSprites(const Packet* const* order, unsigned count) {
        if (m_authoredContext == nullptr) {
            ++m_stats.ownershipFailures;
            m_stats.failure = Ps1RenderFailure::Ownership;
            return 0;
        }
        const unsigned emitted = QueueAuthoredUiSprites(*m_authoredContext, order, count);
        if (emitted == 0) {
            ++m_stats.capacityFailures;
            m_stats.failure = Ps1RenderFailure::Capacity;
        }
        m_stats.uiSprites = static_cast<std::uint16_t>(m_stats.uiSprites + emitted);
        m_stats.uiTriangles = static_cast<std::uint16_t>(m_stats.uiTriangles + 2u * emitted);
        return emitted;
    }

    // Native clients can already own the open frame. Keep the packet writer,
    // texture page setup and both-parity reuse identical to the Core queue.
    static bool QueueAuthoredUiTriangle(Ps1FrameContext& frame, const Ps1UiVertex (&vertices)[4],
                                        psyqo::Color color, bool semiTransparent, std::uint16_t bucket);
    template<class Packet>
    static unsigned QueueAuthoredUiSprites(Ps1FrameContext& frame, const Packet* const* order, unsigned count) {
        const void* source = nullptr;
        UiTexturePage page;
        const auto emit = [&](psyqo::Prim::TexturedQuad& quad, const Packet& packet) {
            const auto* texture = packet.Texture;
            if (source != texture) {
                page.Set(texture->VramX, texture->VramY, texture->ClutX, texture->ClutY, texture->PixelsPerWord());
                source = texture;
            }
            WriteUiSprite(quad, packet.Vertices, page, packet.Color, packet.SemiTransparent);
            if constexpr (requires { packet.Additive; }) {
                if (packet.Additive) quad.tpage.set(psyqo::Prim::TPageAttr::FullBackAndFullFront);
            }
        };
        return frame.AppendTexturedQuads(order, count, emit);
    }

    bool SubmitAuthoredFrame(psyqo::GPU& gpu, psyqo::Color clearColor);
    void CancelAuthoredFrame();

    /// Apply between frames only. A change retires both parities together after the last DMA read.
    bool ConfigureBuffers(psyqo::GPU& gpu, const Ps1FrameProfile& profile, bool trim = false);
    const Ps1RenderStats& Stats() const { return m_stats; }

  private:
    struct UiTexturePage {
        psyqo::PrimPieces::TPageAttr Page;
        psyqo::PrimPieces::ClutIndex Clut;
        std::uint16_t BaseU, BaseV;
        void Set(std::uint16_t x, std::uint16_t y, std::uint16_t clutX,
                 std::uint16_t clutY, std::uint16_t pixelsPerWord);
    };
    static void WriteUiSprite(psyqo::Prim::TexturedQuad& quad, const Ps1UiVertex (&vertices)[4],
                              const UiTexturePage& page, psyqo::Color color, bool semiTransparent);

    static constexpr std::int32_t NormalTrz = 512;
    static constexpr std::int32_t InvalidTrz = 200;
    static constexpr std::uint32_t FullTurn = 2048;

    void ResetStats(std::uint16_t phaseX, std::uint16_t phaseY);
    Ps1FrameContext* BeginContext(psyqo::GPU& gpu, std::uint32_t capacity = Ps1FrameContext::TriangleCapacity,
                                  bool authoredOverflow = false);
    bool QueueCubeAtTrz(psyqo::GPU& gpu, std::uint16_t phaseX, std::uint16_t phaseY, std::int32_t trz);
    bool SubmitContext(psyqo::GPU& gpu, Ps1FrameContext& context,
                       psyqo::Color clearColor = Ps1FrameContext::DefaultClearColor);
    void WriteAuthoredPose(const Ps1GtePose& pose);
    void WriteAuthoredLighting(const Ps1GteLighting& lighting, psyqo::Color materialColor);

#if defined(PS1_HVID) && defined(PS1_SCENE_MODULES)
    /** Borrowed backend; installed before authored scene rendering starts. */
    Ps1HvidBackend* m_videoBackend = nullptr;
#endif
    Ps1FrameContext* m_authoredContext = nullptr;
    Ps1DepthBucket::CameraRange m_depthRange{};
    float m_nearDepth = 0.0f;
    float m_farDepth = 0.0f;
    bool ConfigureGte(std::uint16_t phaseX, std::uint16_t phaseY, std::int32_t trz);
    bool ProjectFace(const Ps1CubeMesh::Face& face, psyqo::Vertex& a, psyqo::Vertex& b, psyqo::Vertex& c,
                     std::int32_t& z0, std::int32_t& z1, std::int32_t& z2, std::int32_t& mac0);

    bool m_initialized = false;
    std::uint32_t m_sceneSequence = 0;
    Ps1PacketOverflowBudget m_overflowBudget;
    Ps1FrameContext m_contexts[2];
    psyqo::Trig<> m_trig;
    Ps1RenderStats m_stats;
};

}  // namespace helengine::ps1
