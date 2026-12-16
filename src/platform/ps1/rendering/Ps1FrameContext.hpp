#pragma once

#include "platform/ps1/rendering/Ps1PacketBudget.hpp"
#include "platform/ps1/rendering/Ps1PacketOverflow.hpp"
#include "psyqo/fragments.hh"
#include "psyqo/gpu.hh"
#include "psyqo/ordering-table.hh"
#include "psyqo/primitives/misc.hh"
#include "psyqo/primitives/triangles.hh"
#include "psyqo/primitives/quads.hh"

#include <cstdint>
#include <new>

namespace helengine::ps1 {

#if defined(PS1_HVID) && defined(PS1_SCENE_MODULES)
class Ps1HvidBackend;
#endif

/**
 * One persistent command context for one display parity.  The clear fragment,
 * triangle fragments, and ordering table remain at stable addresses until the
 * SDK completion fence has released the context.
 */
class Ps1FrameContext final {
  public:
    using TriangleFragment = psyqo::Fragments::SimpleFragment<psyqo::Prim::Triangle>;
    using ClearFragment = psyqo::Fragments::SimpleFragment<psyqo::Prim::FastFill>;
    /** Per-vertex lit triangles used only by the authored scene path. */
    using GouraudFragment = psyqo::Fragments::SimpleFragment<psyqo::Prim::GouraudTriangle>;
    using UiTriangleFragment = TriangleFragment;
    using TexturedQuadFragment = psyqo::Fragments::SimpleFragment<psyqo::Prim::TexturedQuad>;
    using TexturedTriangleFragment = psyqo::Fragments::SimpleFragment<psyqo::Prim::GouraudTexturedTriangle>;
    /** One DMA slot shared by 3D triangles and UI quads; no second packet arena is allocated. */
    union TexturedSlot {
        TexturedQuadFragment Quad;
        TexturedTriangleFragment Triangle;
        TexturedSlot() : Quad() {}
    };

    /** Authored scenes submit far fewer triangles than the diagnostic stress modes. */
    static constexpr unsigned GouraudCapacity = Ps1FramePacketLimits::GouraudTriangles;
    static constexpr unsigned UiTriangleCapacity = Ps1FramePacketLimits::UiTriangles;
    static constexpr unsigned TexturedQuadCapacity = Ps1FramePacketLimits::UiSpriteCapacity;
    static constexpr unsigned TexturedTriangleCapacity = Ps1FramePacketLimits::TexturedQuads;
    static_assert(TexturedTriangleCapacity <= TexturedQuadCapacity);
    /** Fixed pass capacity; overflowing it rejects the frame rather than dropping cameras. */
    static constexpr unsigned CameraCapacity = 8;

    static constexpr std::uint32_t PacketBudgetBytes = Ps1FramePacketLimits::PacketBudgetBytes;
    static constexpr unsigned TriangleCapacity = Ps1FramePacketLimits::SceneTriangles;

#ifndef PS1_PC_PORT
    static_assert(sizeof(TriangleFragment) == 20);
    static_assert(sizeof(psyqo::OrderingTable<512>) == 2052);
    static_assert(sizeof(TexturedQuadFragment) == Ps1FramePacketLimits::TexturedFragmentBytes);
    static_assert(sizeof(TexturedTriangleFragment) <= sizeof(TexturedQuadFragment));
    static_assert(sizeof(TexturedSlot) == sizeof(TexturedQuadFragment));
    static_assert(sizeof(GouraudFragment) == Ps1FramePacketLimits::GouraudFragmentBytes);
    static_assert(Ps1PacketOverflow<TriangleFragment>::ChunkBytes == 2712);
    static_assert(Ps1PacketOverflow<GouraudFragment>::ChunkBytes == 3736);
    static_assert(sizeof(UiTriangleFragment) == Ps1FramePacketLimits::UiFragmentBytes);
    static_assert(sizeof(ClearFragment) == Ps1FramePacketLimits::ClearFragmentBytes);
    static_assert(TriangleCapacity == 376);
    static_assert(CameraCapacity * sizeof(ClearFragment) + TriangleCapacity * sizeof(TriangleFragment) +
                  GouraudCapacity * sizeof(GouraudFragment) + UiTriangleCapacity * sizeof(UiTriangleFragment) +
                  TexturedQuadCapacity * sizeof(TexturedQuadFragment) <= PacketBudgetBytes);
#endif

    /** Clear color used by the diagnostic scenes; authored scenes pass the camera's clear color. */
    static constexpr psyqo::Color DefaultClearColor{{.r = 16, .g = 20, .b = 32}};

    bool Begin(std::uint32_t sceneSequence, std::uint32_t triangleCapacity = TriangleCapacity,
               Ps1PacketOverflowBudget* overflow = nullptr);
    /** Called at native frame entry, after the preceding flip dispatched this chain. */
    bool ReclaimCompletedPackets(psyqo::GPU& gpu);
    std::uint32_t OverflowBytes() const { return m_extraTriangles.Bytes() + m_extraGouraud.Bytes(); }
    /** Starts the next camera segment, keeping prior packets alive until the GPU fence. */
    bool BeginCamera(bool clearEnabled, psyqo::Color clearColor);
    TriangleFragment* TryReserveTriangle();
    bool Insert(TriangleFragment& fragment, std::uint16_t bucket);
    GouraudFragment* TryReserveGouraud();
    bool Insert(GouraudFragment& fragment, std::uint16_t bucket);
    UiTriangleFragment* TryReserveUiTriangle();
    bool InsertUiTriangle(UiTriangleFragment& fragment, std::uint16_t bucket);
    UiTriangleFragment* TryAppendUiTriangle(std::uint16_t bucket);
    TexturedQuadFragment* TryReserveTexturedQuad();
    TexturedTriangleFragment* TryReserveTexturedTriangle();
    bool Insert(TexturedTriangleFragment& fragment, std::uint16_t bucket);
    TexturedQuadFragment* TryAppendTexturedQuad(std::uint16_t bucket);
    // Consume the textured suffix in reverse order because the OT prepends.
    // A miss rewrites just that primitive, then the same loop can hit again.
    // The writer must only fill the primitive, never reserve more slots.
    template<class Packet, class Writer>
    unsigned AppendTexturedQuads(const Packet* const* order, unsigned count, Writer&& write) {
        if (m_state != State::Building) return 0;
        const unsigned start = m_texturedReservedCount;
        const unsigned available = TexturedQuadCapacity - start;
        const unsigned limit = count < available ? count : available;
        auto& table = CameraTable();
        unsigned emitted = 0;
        for (; emitted < limit; ++emitted) {
            const unsigned slot = start + emitted;
            const Packet* packet = order[count - emitted - 1];
            if (!packet || packet->Bucket >= 256u) break;
            // Reserving a triangle clears the source and revision. A matching
            // source therefore also proves that the quad member is active.
            const auto revision = packet->PacketRevision;
            if (m_texturedCacheSources[slot] != packet || !revision ||
                m_texturedCacheRevisions[slot] != revision) {
                if (!packet->IsTextured() || !packet->Texture) break;
                if (m_texturedTriangleKind[slot]) {
                    new (&m_texturedSlots[slot].Quad) TexturedQuadFragment();
                    m_texturedTriangleKind[slot] = false;
                }
                write(m_texturedSlots[slot].Quad.primitive, *packet);
                m_texturedCacheSources[slot] = revision ? packet : nullptr;
                m_texturedCacheRevisions[slot] = revision;
            }
            table.insert(m_texturedSlots[slot].Quad, packet->Bucket);
            m_texturedInserted[slot] = 1;
        }
        m_texturedReservedCount = static_cast<std::uint16_t>(start + emitted);
        m_texturedInsertedCount = static_cast<std::uint16_t>(m_texturedInsertedCount + emitted);
        return emitted;
    }

    bool ReuseTexturedQuad(const TexturedQuadFragment& fragment, const void* source, std::uint32_t revision) const;
    void RememberTexturedQuad(const TexturedQuadFragment& fragment, const void* source, std::uint32_t revision);
    bool Insert(TexturedQuadFragment& fragment, std::uint16_t bucket);
    bool Submit(psyqo::GPU& gpu, psyqo::Color clearColor = DefaultClearColor
#if defined(PS1_HVID) && defined(PS1_SCENE_MODULES)
                , Ps1HvidBackend* video = nullptr
#endif
                );
    void Cancel();

    std::uint32_t UsedPackets() const {
        return m_cameraCount + m_insertedCount + m_gouraudInsertedCount + m_uiInsertedCount + m_texturedInsertedCount;
    }
    std::uint32_t HighWaterBytes() const {
        return static_cast<std::uint32_t>(m_cameraCount * sizeof(ClearFragment) + m_reservedCount * sizeof(TriangleFragment) +
                                          m_gouraudReservedCount * sizeof(GouraudFragment) +
                                          m_uiReservedCount * sizeof(UiTriangleFragment) +
                                          m_texturedReservedCount * sizeof(TexturedQuadFragment));
    }
    std::uint32_t LastSubmissionSequence() const { return m_lastSubmissionSequence; }
    std::uint32_t Capacity() const { return m_budgetCapacity; }
    bool GuardsIntact() const {
        return m_packetGuardBefore == PacketGuardValue && m_packetGuardAfter == PacketGuardValue &&
               m_gouraudGuardAfter == PacketGuardValue && m_uiGuardBefore == PacketGuardValue &&
               m_uiGuardAfter == PacketGuardValue && m_texturedGuardBefore == PacketGuardValue &&
               m_texturedGuardAfter == PacketGuardValue &&
               m_extraTriangles.GuardsIntact() && m_extraGouraud.GuardsIntact();
    }
    bool IsBuilding() const { return m_state == State::Building; }

  private:
    enum class State : std::uint8_t { Available, Building, Queued };

    void AssertState(bool condition, const char* message) const;
    /** Selects the persistent ordering table belonging to the current camera pass. */
    psyqo::OrderingTable<512>& CameraTable() { return m_cameraIndex == 0 ? m_table : m_extraTables[m_cameraIndex - 1]; }

    static constexpr std::uint32_t PacketGuardValue = 0x50534744;

    Ps1PacketOverflowBudget* m_overflowBudget = nullptr;
    Ps1PacketOverflow<TriangleFragment> m_extraTriangles;
    Ps1PacketOverflow<GouraudFragment> m_extraGouraud;
    State m_state = State::Available;
    std::uint32_t m_buildSequence = 0;
    std::uint32_t m_lastSubmissionSequence = 0;
    std::uint16_t m_reservedCount = 0;
    std::uint16_t m_insertedCount = 0;
    std::uint32_t m_budgetCapacity = TriangleCapacity;
    Ps1PacketBudget m_budget{TriangleCapacity};
    ClearFragment m_clear;
#if defined(PS1_HVID) && defined(PS1_SCENE_MODULES)
    /** Copy words stay alive with this parity context until its deferred DMA has completed. */
    psyqo::Fragments::SimpleFragment<eastl::array<unsigned, 4>> m_hvidCopy;
#endif
    psyqo::OrderingTable<512> m_table;
    /** Separate tables preserve camera order when cameras reuse depth/UI buckets. */
    psyqo::OrderingTable<512> m_extraTables[CameraCapacity - 1];
    ClearFragment m_extraClears[CameraCapacity - 1];
    psyqo::Color m_cameraColors[CameraCapacity]{};
    bool m_cameraClearEnabled[CameraCapacity]{};
    unsigned m_cameraCount = 1;
    unsigned m_cameraIndex = 0;
    bool m_explicitCameras = false;
    std::uint32_t m_packetGuardBefore = PacketGuardValue;
    TriangleFragment m_triangles[TriangleCapacity];
    std::uint32_t m_packetGuardAfter = PacketGuardValue;
    GouraudFragment m_gouraud[GouraudCapacity];
    std::uint32_t m_gouraudGuardAfter = PacketGuardValue;
    std::uint16_t m_gouraudReservedCount = 0;
    std::uint16_t m_gouraudInsertedCount = 0;
    std::uint32_t m_uiGuardBefore = PacketGuardValue;
    UiTriangleFragment m_uiTriangles[UiTriangleCapacity];
    std::uint32_t m_uiGuardAfter = PacketGuardValue;
    std::uint16_t m_uiReservedCount = 0;
    std::uint16_t m_uiInsertedCount = 0;
    std::uint32_t m_texturedGuardBefore = PacketGuardValue;
    TexturedSlot m_texturedSlots[TexturedQuadCapacity];
    bool m_texturedTriangleKind[TexturedQuadCapacity]{};
    std::uint32_t m_texturedGuardAfter = PacketGuardValue;
    std::uint16_t m_texturedReservedCount = 0;
    std::uint16_t m_texturedInsertedCount = 0;
    std::uint8_t m_inserted[TriangleCapacity]{};
    std::uint8_t m_gouraudInserted[GouraudCapacity]{};
    std::uint8_t m_uiInserted[UiTriangleCapacity]{};
    std::uint8_t m_texturedInserted[TexturedQuadCapacity]{};
    const void* m_texturedCacheSources[TexturedQuadCapacity]{};
    std::uint32_t m_texturedCacheRevisions[TexturedQuadCapacity]{};
};

}  // namespace helengine::ps1
