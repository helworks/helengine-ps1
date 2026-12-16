#pragma once

#include "platform/ps1/rendering/Ps1PacketBudget.hpp"
#include "platform/ps1/rendering/Ps1FramePages.hpp"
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
    /// Apply a scene or live change between frames. Old packet addresses are retired only after DMA.
    bool Configure(psyqo::GPU& gpu, const Ps1FrameProfile& profile, bool forceTrim = false);
    unsigned ReservedBytes() const { return m_reservedBytes + OverflowBytes(); }
    /// Dynamic payload only. The first OT and clear commands reside in the context itself.
    unsigned UsedBytes() const {
        return HighWaterBytes() - m_cameraCount * sizeof(ClearFragment) + (m_cameraCount - 1) * sizeof(m_table);
    }
    unsigned TexturedSlots() const { return m_textured.Capacity(); }
    unsigned CameraSlots() const { return 1u + m_extraTables.Capacity(); }
    const Ps1FrameProfile& Profile() const { return m_profile; }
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
        const unsigned available = m_profile.Textured - start;
        const unsigned limit = count < available ? count : available;
        auto& table = CameraTable();
        unsigned emitted = 0;
        for (; emitted < limit; ++emitted) {
            const unsigned slot = start + emitted;
            const Packet* packet = order[count - emitted - 1];
            if (!packet || packet->Bucket >= 256u) break;
            // Reserving a triangle clears the source and revision. A matching
            // source therefore also proves that the quad member is active.
            if (!m_textured.Ensure(slot, m_reservedBytes, Remaining())) break;
            const auto revision = packet->PacketRevision;
            if (m_textured[slot].Source != packet || !revision ||
                m_textured[slot].Revision != revision) {
                if (!packet->IsTextured() || !packet->Texture) break;
                if (m_textured[slot].Triangle) {
                    new (&m_textured[slot].Packet.Quad) TexturedQuadFragment();
                    m_textured[slot].Triangle = false;
                }
                write(m_textured[slot].Packet.Quad.primitive, *packet);
                m_textured[slot].Source = revision ? packet : nullptr;
                m_textured[slot].Revision = revision;
            }
            table.insert(m_textured[slot].Packet.Quad, packet->Bucket);
            m_textured[slot].Inserted = 1;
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
        return m_flat.GuardsIntact() && m_lit.GuardsIntact() && m_ui.GuardsIntact() &&
               m_textured.GuardsIntact() && m_extraTables.GuardsIntact() &&
               m_extraTriangles.GuardsIntact() && m_extraGouraud.GuardsIntact();
    }
    bool IsBuilding() const { return m_state == State::Building; }

  private:
    enum class State : std::uint8_t { Available, Building, Queued };

    void AssertState(bool condition, const char* message) const;
    /** Selects the persistent ordering table belonging to the current camera pass. */
    psyqo::OrderingTable<512>& CameraTable() { return m_cameraIndex == 0 ? m_table : m_extraTables[m_cameraIndex - 1]; }

    template<class Fragment> struct Slot {
        Fragment Packet;
        bool Inserted = false;
    };
    struct TextureEntry {
        TexturedSlot Packet;
        bool Triangle = false;
        bool Inserted = false;
        const void* Source = nullptr;
        unsigned Revision = 0;
    };
    Ps1FrameProfile m_profile{};
    unsigned m_reservedBytes = 0;
    bool m_pendingReclaim = false;
    unsigned Remaining() const { return m_profile.LimitBytes - ReservedBytes(); }
    void ReleasePages();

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
    Ps1FramePages<psyqo::OrderingTable<512>, 1, CameraCapacity - 1> m_extraTables;
    ClearFragment m_extraClears[CameraCapacity - 1];
    psyqo::Color m_cameraColors[CameraCapacity]{};
    bool m_cameraClearEnabled[CameraCapacity]{};
    unsigned m_cameraCount = 1;
    unsigned m_cameraIndex = 0;
    bool m_explicitCameras = false;
    Ps1FramePages<Slot<TriangleFragment>, 32, TriangleCapacity> m_flat;
    Ps1FramePages<Slot<GouraudFragment>, 32, GouraudCapacity> m_lit;
    Ps1FramePages<Slot<UiTriangleFragment>, 32, UiTriangleCapacity> m_ui;
    Ps1FramePages<TextureEntry, 32, TexturedQuadCapacity> m_textured;
    std::uint16_t m_gouraudReservedCount = 0;
    std::uint16_t m_gouraudInsertedCount = 0;
    std::uint16_t m_uiReservedCount = 0;
    std::uint16_t m_uiInsertedCount = 0;
    std::uint16_t m_texturedReservedCount = 0;
    std::uint16_t m_texturedInsertedCount = 0;
};

}  // namespace helengine::ps1
