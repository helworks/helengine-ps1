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
    if (m_state == State::Building) return OverflowBytes() == 0;
    if (!m_pendingReclaim) return true;
    if (m_state != State::Queued || !GuardsIntact()) return false;
    const auto delay = m_profile.IdleSubmissions;
    const bool flat = m_flat.ShouldTrim(m_reservedCount, delay);
    const bool lit = m_lit.ShouldTrim(m_gouraudReservedCount, delay);
    const bool ui = m_ui.ShouldTrim(m_uiReservedCount, delay);
    const bool tex = m_textured.ShouldTrim(m_texturedReservedCount, delay);
    const bool tables = m_extraTables.ShouldTrim(m_cameraCount - 1, delay);
    m_pendingReclaim = false;
    if (!OverflowBytes() && !flat && !lit && !ui && !tex && !tables) return true;
    gpu.waitChainIdle();
    m_extraTriangles.Release();
    m_extraGouraud.Release();
    if (flat) m_flat.Trim(m_reservedCount, m_reservedBytes);
    if (lit) m_lit.Trim(m_gouraudReservedCount, m_reservedBytes);
    if (ui) m_ui.Trim(m_uiReservedCount, m_reservedBytes);
    if (tex) m_textured.Trim(m_texturedReservedCount, m_reservedBytes);
    if (tables) m_extraTables.Trim(m_cameraCount - 1, m_reservedBytes);
    return true;
}

void Ps1FrameContext::ReleasePages() {
    m_flat.Trim(0, m_reservedBytes);
    m_lit.Trim(0, m_reservedBytes);
    m_ui.Trim(0, m_reservedBytes);
    m_textured.Trim(0, m_reservedBytes);
    m_extraTables.Trim(0, m_reservedBytes);
}

bool Ps1FrameContext::Configure(psyqo::GPU& gpu, const Ps1FrameProfile& profile, bool forceTrim) {
    if (!profile.Valid() || m_state == State::Building || !GuardsIntact()) return false;
    if (!forceTrim && profile == m_profile) return true;
    if (m_state == State::Queued && ReservedBytes()) gpu.waitChainIdle();
    m_extraTriangles.Release();
    m_extraGouraud.Release();
    ReleasePages();
    m_pendingReclaim = false;
    m_profile = profile;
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
    m_gouraudReservedCount = 0;
    m_gouraudInsertedCount = 0;
    m_uiReservedCount = 0;
    m_uiInsertedCount = 0;
    m_texturedReservedCount = 0;
    m_texturedInsertedCount = 0;
    m_buildSequence = sceneSequence;
    m_state = State::Building;
    return true;
}

bool Ps1FrameContext::BeginCamera(bool clearEnabled, psyqo::Color clearColor) {
    if (m_state != State::Building) return false;
    if (m_explicitCameras) {
        if (m_cameraCount >= m_profile.Cameras || !m_extraTables.Ensure(m_cameraCount - 1, m_reservedBytes, Remaining())) return false;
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
    if (m_reservedCount >= m_profile.Flat) return nullptr;
    if (m_budget.Used() < m_budgetCapacity) {
        if (!m_flat.Ensure(m_reservedCount, m_reservedBytes, Remaining()) || !m_budget.TryReserve(slot)) return nullptr;
        m_flat[slot].Inserted = false;
        fragment = &m_flat[slot].Packet;
    }
    else if (m_overflowBudget != nullptr) fragment = m_extraTriangles.Reserve(*m_overflowBudget, Remaining());
    if (fragment != nullptr) ++m_reservedCount;
    return fragment;
}

bool Ps1FrameContext::Insert(TriangleFragment& fragment, std::uint16_t bucket) {
    if (m_state != State::Building) {
        AssertState(false, "PS1_TRIANGLE_INSERT_WRONG_STATE");
        return false;
    }
    if (bucket >= 256u) return false;

    const unsigned used = m_budget.Used();
    const auto index = m_flat.Index(&fragment, used);
    if (index < used) {
        if (m_flat[index].Inserted) return false;
        m_flat[index].Inserted = true;
    } else {
        auto* inserted = m_extraTriangles.InsertionFlag(fragment);
        if (!inserted || *inserted) return false;
        *inserted = 1;
    }
    CameraTable().insert(fragment, Ps1DepthBucket::ToCombinedSceneBucket(bucket));
    ++m_insertedCount;
    return true;
}

Ps1FrameContext::GouraudFragment* Ps1FrameContext::TryReserveGouraud() {
    if (m_state != State::Building) {
        AssertState(false, "PS1_GOURAUD_RESERVE_WRONG_STATE");
        return nullptr;
    }
    GouraudFragment* fragment = nullptr;
    if (m_gouraudReservedCount >= m_profile.Gouraud) return nullptr;
    if (m_gouraudReservedCount < GouraudCapacity) {
        if (!m_lit.Ensure(m_gouraudReservedCount, m_reservedBytes, Remaining())) return nullptr;
        m_lit[m_gouraudReservedCount].Inserted = false;
        fragment = &m_lit[m_gouraudReservedCount].Packet;
    }
    else if (m_overflowBudget != nullptr) fragment = m_extraGouraud.Reserve(*m_overflowBudget, Remaining());
    if (fragment != nullptr) ++m_gouraudReservedCount;
    return fragment;
}

bool Ps1FrameContext::Insert(GouraudFragment& fragment, std::uint16_t bucket) {
    if (m_state != State::Building) {
        AssertState(false, "PS1_GOURAUD_INSERT_WRONG_STATE");
        return false;
    }
    if (bucket >= 256u) return false;

    const unsigned used = m_gouraudReservedCount < GouraudCapacity ? m_gouraudReservedCount : GouraudCapacity;
    const auto index = m_lit.Index(&fragment, used);
    if (index < used) {
        if (m_lit[index].Inserted) return false;
        m_lit[index].Inserted = true;
    } else {
        auto* inserted = m_extraGouraud.InsertionFlag(fragment);
        if (!inserted || *inserted) return false;
        *inserted = 1;
    }
    CameraTable().insert(fragment, Ps1DepthBucket::ToCombinedSceneBucket(bucket));
    ++m_gouraudInsertedCount;
    return true;
}

Ps1FrameContext::UiTriangleFragment* Ps1FrameContext::TryReserveUiTriangle() {
    if (m_state != State::Building) {
        AssertState(false, "PS1_UI_TRIANGLE_RESERVE_WRONG_STATE");
        return nullptr;
    }
    if (m_uiReservedCount >= m_profile.Ui || !m_ui.Ensure(m_uiReservedCount, m_reservedBytes, Remaining())) return nullptr;
    m_ui[m_uiReservedCount].Inserted = false;
    return &m_ui[m_uiReservedCount++].Packet;
}

bool Ps1FrameContext::InsertUiTriangle(UiTriangleFragment& fragment, std::uint16_t bucket) {
    if (m_state != State::Building) {
        AssertState(false, "PS1_UI_TRIANGLE_INSERT_WRONG_STATE");
        return false;
    }
    if (bucket >= 256u) return false;
    const auto index = m_ui.Index(&fragment, m_uiReservedCount);
    if (index >= m_uiReservedCount || m_ui[index].Inserted != 0) return false;
    CameraTable().insert(fragment, bucket);
    m_ui[index].Inserted = 1;
    ++m_uiInsertedCount;
    return true;
}

Ps1FrameContext::UiTriangleFragment* Ps1FrameContext::TryAppendUiTriangle(std::uint16_t bucket) {
    if (m_state != State::Building) {
        AssertState(false, "PS1_UI_TRIANGLE_RESERVE_WRONG_STATE");
        return nullptr;
    }
    if (bucket >= 256u) return nullptr;
    const unsigned index = m_uiReservedCount;
    auto* fragment = TryReserveUiTriangle();
    if (!fragment) return nullptr;
    CameraTable().insert(*fragment, bucket);
    m_ui[index].Inserted = 1;
    ++m_uiInsertedCount;
    return fragment;
}

Ps1FrameContext::TexturedQuadFragment* Ps1FrameContext::TryReserveTexturedQuad() {
    if (m_state != State::Building) {
        AssertState(false, "PS1_TEXTURED_TRIANGLE_RESERVE_WRONG_STATE");
        return nullptr;
    }
    if (m_texturedReservedCount >= m_profile.Textured) return nullptr;
    if (!m_textured.Ensure(m_texturedReservedCount, m_reservedBytes, Remaining())) return nullptr;
    const unsigned index = m_texturedReservedCount++;
    m_textured[index].Inserted = false;
    if (m_textured[index].Triangle) {
        new (&m_textured[index].Packet.Quad) TexturedQuadFragment();
        m_textured[index].Triangle = false;
        m_textured[index].Source = nullptr;
        m_textured[index].Revision = 0;
    }
    return &m_textured[index].Packet.Quad;
}

Ps1FrameContext::TexturedTriangleFragment* Ps1FrameContext::TryReserveTexturedTriangle() {
    if (m_state != State::Building || m_texturedReservedCount >= TexturedTriangleCapacity || m_texturedReservedCount >= m_profile.Textured) return nullptr;
    if (!m_textured.Ensure(m_texturedReservedCount, m_reservedBytes, Remaining())) return nullptr;
    const unsigned index = m_texturedReservedCount++;
    m_textured[index].Inserted = false;
    if (!m_textured[index].Triangle) new (&m_textured[index].Packet.Triangle) TexturedTriangleFragment();
    m_textured[index].Triangle = true;
    m_textured[index].Source = nullptr;
    m_textured[index].Revision = 0;
    return &m_textured[index].Packet.Triangle;
}

bool Ps1FrameContext::Insert(TexturedTriangleFragment& fragment, std::uint16_t bucket) {
    if (m_state != State::Building || bucket >= 256u) return false;
    const auto index = m_textured.Index(&fragment, m_texturedReservedCount);
    if (index >= m_texturedReservedCount || !m_textured[index].Triangle || m_textured[index].Inserted != 0) return false;
    CameraTable().insert(fragment, Ps1DepthBucket::ToCombinedSceneBucket(bucket));
    m_textured[index].Inserted = 1;
    ++m_texturedInsertedCount;
    return true;
}

Ps1FrameContext::TexturedQuadFragment* Ps1FrameContext::TryAppendTexturedQuad(std::uint16_t bucket) {
    if (m_state != State::Building) {
        AssertState(false, "PS1_TEXTURED_TRIANGLE_RESERVE_WRONG_STATE");
        return nullptr;
    }
    if (bucket >= 256u || m_texturedReservedCount >= m_profile.Textured) return nullptr;
    const unsigned index = m_texturedReservedCount;
    TexturedQuadFragment* fragment = TryReserveTexturedQuad();
    if (!fragment) return nullptr;
    CameraTable().insert(*fragment, bucket);
    m_textured[index].Inserted = 1;
    ++m_texturedInsertedCount;
    return fragment;
}

bool Ps1FrameContext::ReuseTexturedQuad(const TexturedQuadFragment& fragment, const void* source,
                                        std::uint32_t revision) const {
    if (source == nullptr || revision == 0 || m_state != State::Building || m_texturedReservedCount == 0) return false;
    const unsigned index = m_texturedReservedCount - 1u;
    return !m_textured[index].Triangle && &m_textured[index].Packet.Quad == &fragment && m_textured[index].Source == source &&
           m_textured[index].Revision == revision;
}

void Ps1FrameContext::RememberTexturedQuad(const TexturedQuadFragment& fragment, const void* source,
                                           std::uint32_t revision) {
    if (m_state != State::Building || m_texturedReservedCount == 0) {
        AssertState(false, "PS1_TEXTURED_QUAD_CACHE_WRONG_STATE");
        return;
    }
    const unsigned index = m_texturedReservedCount - 1u;
    if (m_textured[index].Triangle || &m_textured[index].Packet.Quad != &fragment) {
        AssertState(false, "PS1_TEXTURED_QUAD_CACHE_NOT_LAST_RESERVED");
        return;
    }
    m_textured[index].Source = source;
    m_textured[index].Revision = source == nullptr ? 0u : revision;
}

bool Ps1FrameContext::Insert(TexturedQuadFragment& fragment, std::uint16_t bucket) {
    if (m_state != State::Building) {
        AssertState(false, "PS1_TEXTURED_TRIANGLE_INSERT_WRONG_STATE");
        return false;
    }
    if (bucket >= 256u) return false;
    const auto index = m_textured.Index(&fragment, m_texturedReservedCount);
    if (index >= m_texturedReservedCount || m_textured[index].Triangle || m_textured[index].Inserted != 0) return false;
    CameraTable().insert(fragment, bucket);
    m_textured[index].Inserted = 1;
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
    m_pendingReclaim = true;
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
    ReleasePages();
    m_pendingReclaim = false;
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
