#pragma once

#include <cstdint>

#include "psyqo/simplepad.hh"
#include "psyqo/scene.hh"
#include "platform/ps1/Ps1ReferenceCapacity.hpp"
#include "platform/ps1/rendering/Ps1RasterRenderer.hpp"
#include "platform/ps1/rendering/Ps1FrameOverlayText.hpp"
#if defined(PS1_SCENE_MODULES)
#include "platform/ps1/modules/Ps1DiscSceneStartup.hpp"
#endif

class Core;
class CoreInitializationOptions;
class PlatformInfo;
class RuntimeSceneCatalog;
class IContentStreamSource;

namespace helengine::ps1 {

class Ps1ContentStreamSource;
#if defined(PS1_CPU_PROFILE)
class Ps1CpuProfileSink;
#endif
class Ps1InputBackend;
class Ps1RenderManager2D;
class Ps1RenderManager3D;
#if defined(PS1_SCENE_MODULES)
class Ps1SdkDiscSectorReader;
class Ps1DiscBenchmark;
class Ps1CodeModuleProvider;
class Ps1DiscContent;
#if defined(PS1_HVID)
class Ps1HvidBackend;
#endif
#endif

/**
 * Root PSYQo scene that owns generated Core for the authored cube_test milestone. On start it
 * binds the runtime clock, serves the embedded archive to Core, loads the startup scene from the
 * generated catalog, and verifies one camera and one drawable. Each frame it advances Core with
 * the measured GPU time, draws through the render manager, and keeps the presentation loop alive.
 */
class Ps1AuthoredScene final : public psyqo::Scene {
  public:
    /** Disposes the Core's borrowers before releasing the catalog's copied dependency metadata. */
    ~Ps1AuthoredScene() override;
  private:
    void start(StartReason reason) override;
    void frame() override;

    void InitializeCore();
    void ReportSceneState(const char* marker);

    Ps1RasterRenderer m_renderer;
    bool m_retiringSceneBuffers = false;
    Ps1ReferenceCapacity m_entities, m_meshes, m_ui, m_updates;
    psyqo::SimplePad m_pad;
    ::IContentStreamSource* m_contentSource = nullptr;
#if defined(PS1_SCENE_MODULES)
    Ps1SdkDiscSectorReader* m_discReader = nullptr;
#if defined(PS1_CD_BENCHMARK)
    Ps1DiscBenchmark* m_discBenchmark = nullptr;
#endif
#if defined(PS1_HVID)
    /** Scene-owned native player shares the permanent disc arbiter with content loading. */
    Ps1HvidBackend* m_videoBackend = nullptr;
#endif
    Ps1CodeModuleProvider* m_moduleProvider = nullptr;
    Ps1DiscContent* m_discContent = nullptr;
    Ps1DiscSceneStartup m_discStartup;
#endif
    ::RuntimeSceneCatalog* m_sceneCatalog = nullptr;
    ::CoreInitializationOptions* m_options = nullptr;
    Ps1RenderManager3D* m_render3D = nullptr;
    Ps1RenderManager2D* m_render2D = nullptr;
    Ps1InputBackend* m_input = nullptr;
    ::PlatformInfo* m_platform = nullptr;
    ::Core* m_core = nullptr;
    std::uint32_t m_lastTimestamp = 0;
    std::uint32_t m_frameSequence = 0;
    std::uint32_t m_lastVblankFrame = 0;
    std::uint32_t m_steadyStartVblank = 0;
    std::uint32_t m_missedVblanks = 0;
    std::uint32_t m_worstVblankDelta = 0;
    std::uint64_t m_lastFrameEndUs = 0;
    std::uint64_t m_updateTotalUs = 0;
    std::uint64_t m_boundaryTotalUs = 0;
    std::uint64_t m_drawTotalUs = 0;
    std::uint64_t m_betweenFramesTotalUs = 0;
    std::uint32_t m_profileFrames = 0;
    std::uint64_t m_overlayWindowStartUs = 0;
    std::uint64_t m_overlayUpdateTotalUs = 0;
    std::uint64_t m_overlayDrawTotalUs = 0;
    std::uint32_t m_overlayFrames = 0;
    Ps1FrameOverlayText m_overlayText{};
    bool m_panelDirty = true;
    bool m_panelVisible = false;
#if defined(PS1_CPU_PROFILE)
    Ps1CpuProfileSink* m_cpuProfileSink = nullptr;
#endif
    bool m_initialized = false;
};

}  // namespace helengine::ps1
