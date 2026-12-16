#include "platform/ps1/rendering/Ps1FrameContext.hpp"
#if defined(PS1_HVID) && defined(PS1_SCENE_MODULES)
#include "platform/ps1/video/Ps1HvidBackend.hpp"
#endif
#include "platform/ps1/rendering/Ps1DepthBucket.hpp"

#include "psyqo/kernel.hh"

#include <cstdint>
#include <new>

namespace helengine::ps1 {

void Ps1FrameContext::AssertState(bool condition, const char* message) const {
    psyqo::Kernel::assert(condition, message);
}

bool Ps1FrameContext::ReclaimCompletedPackets(psyqo::GPU& gpu) {
    if (OverflowBytes() == 0u) return true;
    if (m_state != State::Queued || !GuardsIntact()) return false;
    // DMA completion includes the SDK OTC transfers. The GPU has consumed the
    // packet data; its rasterizer does not retain CPU packet addresses.
    gpu.waitChainIdle();
    m_extraTriangles.Release();
    m_extraGouraud.Release();
    return true;
}

bool Ps1FrameContext::Begin(std::uint32_t sceneSequence, std::uint32_t triangleCapacity,
                            Ps1PacketOverflowBudget* overflow) {
    if (!GuardsIntact()) {
        AssertState(false, "PS1_FRAME_GUARD_CORRUPTED");
        return false;
    }
    if (m_state == State::Building) {
        AssertState(false, "PS1_FRAME_BEGIN_WHILE_BUILDING");
        return false;
    }
    if (m_state == State::Queued) {
        const std::uint32_t distance = sceneSequence - m_lastSubmissionSequence;
        if (distance < 2u) return false;
    }

    // Queued overflow must be fenced and reclaimed at native frame entry,
    // before Core can allocate a newly requested scene. Never free it here.
    if (OverflowBytes() != 0u) return false;
    m_overflowBudget = overflow;
    m_table.clear();
    m_cameraCount = 1;
    m_cameraIndex = 0;
    m_explicitCameras = false;
    m_cameraClearEnabled[0] = true;
    m_budgetCapacity = triangleCapacity < TriangleCapacity ? triangleCapacity : TriangleCapacity;
    m_budget.Reset(m_budgetCapacity);
    m_reservedCount = 0;
    m_insertedCount = 0;
    for (unsigned i = 0; i < TriangleCapacity; ++i) m_inserted[i] = 0;
    m_gouraudReservedCount = 0;
    m_gouraudInsertedCount = 0;
    for (unsigned i = 0; i < GouraudCapacity; ++i) m_gouraudInserted[i] = 0;
    m_uiReservedCount = 0;
    m_uiInsertedCount = 0;
    for (unsigned i = 0; i < UiTriangleCapacity; ++i) m_uiInserted[i] = 0;
    m_texturedReservedCount = 0;
    m_texturedInsertedCount = 0;
    for (unsigned i = 0; i < TexturedQuadCapacity; ++i) m_texturedInserted[i] = 0;
    m_buildSequence = sceneSequence;
    m_state = State::Building;
    return true;
}

bool Ps1FrameContext::BeginCamera(bool clearEnabled, psyqo::Color clearColor) {
    if (m_state != State::Building) return false;
    if (m_explicitCameras) {
        if (m_cameraCount >= CameraCapacity) return false;
        m_cameraIndex = m_cameraCount++;
        CameraTable().clear();
    } else {
        m_explicitCameras = true;
    }
    m_cameraClearEnabled[m_cameraIndex] = clearEnabled;
    m_cameraColors[m_cameraIndex] = clearColor;
    return true;
}

Ps1FrameContext::TriangleFragment* Ps1FrameContext::TryReserveTriangle() {
    if (m_state != State::Building) {
        AssertState(false, "PS1_TRIANGLE_RESERVE_WRONG_STATE");
        return nullptr;
    }
    std::uint32_t slot = 0;
    TriangleFragment* fragment = nullptr;
    if (m_budget.TryReserve(slot)) fragment = &m_triangles[slot];
    else if (m_overflowBudget != nullptr) fragment = m_extraTriangles.Reserve(*m_overflowBudget);
    if (fragment != nullptr) ++m_reservedCount;
    return fragment;
}

bool Ps1FrameContext::Insert(TriangleFragment& fragment, std::uint16_t bucket) {
    if (m_state != State::Building) {
        AssertState(false, "PS1_TRIANGLE_INSERT_WRONG_STATE");
        return false;
    }
    if (bucket >= 256u) return false;

    const auto first = reinterpret_cast<std::uintptr_t>(&m_triangles[0]);
    const auto last = reinterpret_cast<std::uintptr_t>(&m_triangles[TriangleCapacity]);
    const auto address = reinterpret_cast<std::uintptr_t>(&fragment);
    std::uint8_t* inserted = nullptr;
    if (address >= first && address < last && (address - first) % sizeof(TriangleFragment) == 0) {
        const unsigned index = static_cast<unsigned>((address - first) / sizeof(TriangleFragment));
        if (index < m_reservedCount) inserted = &m_inserted[index];
    } else inserted = m_extraTriangles.InsertionFlag(fragment);
    if (inserted == nullptr || *inserted != 0) return false;

    CameraTable().insert(fragment, Ps1DepthBucket::ToCombinedSceneBucket(bucket));
    *inserted = 1;
    ++m_insertedCount;
    return true;
}

Ps1FrameContext::GouraudFragment* Ps1FrameContext::TryReserveGouraud() {
    if (m_state != State::Building) {
        AssertState(false, "PS1_GOURAUD_RESERVE_WRONG_STATE");
        return nullptr;
    }
    GouraudFragment* fragment = nullptr;
    if (m_gouraudReservedCount < GouraudCapacity) fragment = &m_gouraud[m_gouraudReservedCount];
    else if (m_overflowBudget != nullptr) fragment = m_extraGouraud.Reserve(*m_overflowBudget);
    if (fragment != nullptr) ++m_gouraudReservedCount;
    return fragment;
}

bool Ps1FrameContext::Insert(GouraudFragment& fragment, std::uint16_t bucket) {
    if (m_state != State::Building) {
        AssertState(false, "PS1_GOURAUD_INSERT_WRONG_STATE");
        return false;
    }
    if (bucket >= 256u) return false;

    const auto first = reinterpret_cast<std::uintptr_t>(&m_gouraud[0]);
    const auto last = reinterpret_cast<std::uintptr_t>(&m_gouraud[GouraudCapacity]);
    const auto address = reinterpret_cast<std::uintptr_t>(&fragment);
    std::uint8_t* inserted = nullptr;
    if (address >= first && address < last && (address - first) % sizeof(GouraudFragment) == 0) {
        const unsigned index = static_cast<unsigned>((address - first) / sizeof(GouraudFragment));
        if (index < m_gouraudReservedCount) inserted = &m_gouraudInserted[index];
    } else inserted = m_extraGouraud.InsertionFlag(fragment);
    if (inserted == nullptr || *inserted != 0) return false;

    CameraTable().insert(fragment, Ps1DepthBucket::ToCombinedSceneBucket(bucket));
    *inserted = 1;
    ++m_gouraudInsertedCount;
    return true;
}

Ps1FrameContext::UiTriangleFragment* Ps1FrameContext::TryReserveUiTriangle() {
    if (m_state != State::Building) {
        AssertState(false, "PS1_UI_TRIANGLE_RESERVE_WRONG_STATE");
        return nullptr;
    }
    if (m_uiReservedCount >= UiTriangleCapacity) return nullptr;
    return &m_uiTriangles[m_uiReservedCount++];
}

bool Ps1FrameContext::InsertUiTriangle(UiTriangleFragment& fragment, std::uint16_t bucket) {
    if (m_state != State::Building) {
        AssertState(false, "PS1_UI_TRIANGLE_INSERT_WRONG_STATE");
        return false;
    }
    if (bucket >= 256u) return false;
    const auto first = reinterpret_cast<std::uintptr_t>(&m_uiTriangles[0]);
    const auto last = reinterpret_cast<std::uintptr_t>(&m_uiTriangles[UiTriangleCapacity]);
    const auto address = reinterpret_cast<std::uintptr_t>(&fragment);
    if (address < first || address >= last || ((address - first) % sizeof(UiTriangleFragment)) != 0) return false;
    const unsigned index = static_cast<unsigned>((address - first) / sizeof(UiTriangleFragment));
    if (index >= m_uiReservedCount || m_uiInserted[index] != 0) return false;
    CameraTable().insert(fragment, bucket);
    m_uiInserted[index] = 1;
    ++m_uiInsertedCount;
    return true;
}

Ps1FrameContext::UiTriangleFragment* Ps1FrameContext::TryAppendUiTriangle(std::uint16_t bucket) {
    if (m_state != State::Building) {
        AssertState(false, "PS1_UI_TRIANGLE_RESERVE_WRONG_STATE");
        return nullptr;
    }
    if (bucket >= 256u || m_uiReservedCount >= UiTriangleCapacity) return nullptr;
    const unsigned index = m_uiReservedCount++;
    UiTriangleFragment* fragment = &m_uiTriangles[index];
    CameraTable().insert(*fragment, bucket);
    m_uiInserted[index] = 1;
    ++m_uiInsertedCount;
    return fragment;
}

Ps1FrameContext::TexturedQuadFragment* Ps1FrameContext::TryReserveTexturedQuad() {
    if (m_state != State::Building) {
        AssertState(false, "PS1_TEXTURED_TRIANGLE_RESERVE_WRONG_STATE");
        return nullptr;
    }
    if (m_texturedReservedCount >= TexturedQuadCapacity) return nullptr;
    const unsigned index = m_texturedReservedCount++;
    if (m_texturedTriangleKind[index]) {
        new (&m_texturedSlots[index].Quad) TexturedQuadFragment();
        m_texturedTriangleKind[index] = false;
        m_texturedCacheSources[index] = nullptr;
        m_texturedCacheRevisions[index] = 0;
    }
    return &m_texturedSlots[index].Quad;
}

Ps1FrameContext::TexturedTriangleFragment* Ps1FrameContext::TryReserveTexturedTriangle() {
    if (m_state != State::Building || m_texturedReservedCount >= TexturedTriangleCapacity) return nullptr;
    const unsigned index = m_texturedReservedCount++;
    if (!m_texturedTriangleKind[index]) new (&m_texturedSlots[index].Triangle) TexturedTriangleFragment();
    m_texturedTriangleKind[index] = true;
    m_texturedCacheSources[index] = nullptr;
    m_texturedCacheRevisions[index] = 0;
    return &m_texturedSlots[index].Triangle;
}

bool Ps1FrameContext::Insert(TexturedTriangleFragment& fragment, std::uint16_t bucket) {
    if (m_state != State::Building || bucket >= 256u) return false;
    const auto first = reinterpret_cast<std::uintptr_t>(&m_texturedSlots[0]);
    const auto address = reinterpret_cast<std::uintptr_t>(&fragment);
    if (address < first || address >= reinterpret_cast<std::uintptr_t>(&m_texturedSlots[TexturedQuadCapacity]) ||
        (address - first) % sizeof(TexturedSlot) != 0) return false;
    const unsigned index = static_cast<unsigned>((address - first) / sizeof(TexturedSlot));
    if (index >= m_texturedReservedCount || !m_texturedTriangleKind[index] || m_texturedInserted[index] != 0) return false;
    CameraTable().insert(fragment, Ps1DepthBucket::ToCombinedSceneBucket(bucket));
    m_texturedInserted[index] = 1;
    ++m_texturedInsertedCount;
    return true;
}

Ps1FrameContext::TexturedQuadFragment* Ps1FrameContext::TryAppendTexturedQuad(std::uint16_t bucket) {
    if (m_state != State::Building) {
        AssertState(false, "PS1_TEXTURED_TRIANGLE_RESERVE_WRONG_STATE");
        return nullptr;
    }
    if (bucket >= 256u || m_texturedReservedCount >= TexturedQuadCapacity) return nullptr;
    const unsigned index = m_texturedReservedCount;
    TexturedQuadFragment* fragment = TryReserveTexturedQuad();
    CameraTable().insert(*fragment, bucket);
    m_texturedInserted[index] = 1;
    ++m_texturedInsertedCount;
    return fragment;
}

bool Ps1FrameContext::ReuseTexturedQuad(const TexturedQuadFragment& fragment, const void* source,
                                        std::uint32_t revision) const {
    if (source == nullptr || revision == 0 || m_state != State::Building || m_texturedReservedCount == 0) return false;
    const unsigned index = m_texturedReservedCount - 1u;
    return !m_texturedTriangleKind[index] && &m_texturedSlots[index].Quad == &fragment && m_texturedCacheSources[index] == source &&
           m_texturedCacheRevisions[index] == revision;
}

void Ps1FrameContext::RememberTexturedQuad(const TexturedQuadFragment& fragment, const void* source,
                                           std::uint32_t revision) {
    if (m_state != State::Building || m_texturedReservedCount == 0) {
        AssertState(false, "PS1_TEXTURED_QUAD_CACHE_WRONG_STATE");
        return;
    }
    const unsigned index = m_texturedReservedCount - 1u;
    if (m_texturedTriangleKind[index] || &m_texturedSlots[index].Quad != &fragment) {
        AssertState(false, "PS1_TEXTURED_QUAD_CACHE_NOT_LAST_RESERVED");
        return;
    }
    m_texturedCacheSources[index] = source;
    m_texturedCacheRevisions[index] = source == nullptr ? 0u : revision;
}

bool Ps1FrameContext::Insert(TexturedQuadFragment& fragment, std::uint16_t bucket) {
    if (m_state != State::Building) {
        AssertState(false, "PS1_TEXTURED_TRIANGLE_INSERT_WRONG_STATE");
        return false;
    }
    if (bucket >= 256u) return false;
    unsigned index = 0;
    // The authored UI path inserts the slot it just reserved. Avoid per-packet address division
    // there, while retaining the full ownership check for other insertion orders.
    if (m_texturedReservedCount != 0u && &m_texturedSlots[m_texturedReservedCount - 1u].Quad == &fragment) {
        index = m_texturedReservedCount - 1u;
    } else {
        const auto first = reinterpret_cast<std::uintptr_t>(&m_texturedSlots[0]);
        const auto last = reinterpret_cast<std::uintptr_t>(&m_texturedSlots[TexturedQuadCapacity]);
        const auto address = reinterpret_cast<std::uintptr_t>(&fragment);
        if (address < first || address >= last || ((address - first) % sizeof(TexturedSlot)) != 0) return false;
        index = static_cast<unsigned>((address - first) / sizeof(TexturedSlot));
    }
    if (index >= m_texturedReservedCount || m_texturedTriangleKind[index] || m_texturedInserted[index] != 0) return false;
    CameraTable().insert(fragment, bucket);
    m_texturedInserted[index] = 1;
    ++m_texturedInsertedCount;
    return true;
}

bool Ps1FrameContext::Submit(psyqo::GPU& gpu, psyqo::Color clearColor
#if defined(PS1_HVID) && defined(PS1_SCENE_MODULES)
                             , Ps1HvidBackend* video
#endif
                             ) {
    if (m_state != State::Building) {
        AssertState(false, "PS1_FRAME_SUBMIT_WRONG_STATE");
        return false;
    }
    if (!GuardsIntact()) {
        AssertState(false, "PS1_FRAME_GUARD_CORRUPTED");
        return false;
    }
    if (!m_explicitCameras) m_cameraColors[0] = clearColor;
    for (unsigned camera = 0; camera < m_cameraCount; ++camera) {
        ClearFragment& clear = camera == 0 ? m_clear : m_extraClears[camera - 1];
        if (m_cameraClearEnabled[camera]) {
            gpu.getNextClear(clear.primitive, m_cameraColors[camera]);
            gpu.chain(clear);
        }
#if defined(PS1_HVID) && defined(PS1_SCENE_MODULES)
        // The first camera clear precedes the video; later camera and UI passes remain overlays.
        if (camera == 0 && video != nullptr && video->FillPresentationCopy(m_hvidCopy.primitive.data())) {
            gpu.chain(m_hvidCopy);
        }
#endif
        gpu.chain(camera == 0 ? m_table : m_extraTables[camera - 1]);
    }
    m_lastSubmissionSequence = m_buildSequence;
    m_state = State::Queued;
    return true;
}

void Ps1FrameContext::Cancel() {
    if (m_state != State::Building) {
        AssertState(false, "PS1_FRAME_CANCEL_WRONG_STATE");
        return;
    }
    m_table.clear();
    m_extraTriangles.Release();
    m_extraGouraud.Release();
    m_budget.Reset(TriangleCapacity);
    m_budgetCapacity = TriangleCapacity;
    m_reservedCount = 0;
    m_insertedCount = 0;
    m_gouraudReservedCount = 0;
    m_gouraudInsertedCount = 0;
    m_uiReservedCount = 0;
    m_uiInsertedCount = 0;
    m_texturedReservedCount = 0;
    m_texturedInsertedCount = 0;
    m_state = State::Available;
}

}  // namespace helengine::ps1
