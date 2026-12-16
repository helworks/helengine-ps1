#include "platform/ps1/Ps1AuthoredScene.hpp"

#include "Core.hpp"
#include "CoreInitializationOptions.hpp"
#include "Entity.hpp"
#include "GeneratedRuntimeModuleRegistration.hpp"
#if __has_include("HelPhysicsProcessWorldIds3D.hpp")
#include "HelPhysicsProcessWorldIds3D.hpp"
#define HELENGINE_PS1_HAS_PHYSICS_PROCESS_WORLD_IDS 1
#endif
#include "ICamera.hpp"
#include "IDrawable3D.hpp"
#include "ObjectManager.hpp"
#include "LoadedSceneRecord.hpp"
#include "PlatformInfo.hpp"
#include "RuntimeSceneCatalog.hpp"
#include "SceneLoadMode.hpp"
#include "SceneManager.hpp"
#include "common/syscalls/syscalls.h"
#include "float4.hpp"
#include "platform/ps1/Ps1ContentStreamSource.hpp"
#include "platform/ps1/Ps1InputBackend.hpp"
#include "platform/ps1/Ps1RenderManager2D.hpp"
#include "platform/ps1/Ps1RenderManager3D.hpp"
#include "platform/ps1/Ps1RuntimeProvider.hpp"
#include "platform/ps1/Ps1SceneBootstrap.hpp"
#include "platform/ps1/Ps1SceneTransitionFrame.hpp"
#include "platform/ps1/Ps1SceneStartup.hpp"
#include "platform/ps1/Ps1FrameDiagnostics.hpp"
#include "runtime/runtime_startup_manifest.hpp"
#if defined(PS1_BENCHMARK_BASELINE) || defined(PS1_BENCHMARK_TRACE)
#include "platform/ps1/profiling/Ps1BenchmarkRecorder.hpp"
#endif
#if defined(PS1_CPU_PROFILE)
#include "platform/ps1/profiling/Ps1CpuProfileSink.hpp"
#include "platform/ps1/profiling/Ps1NumericPolicySelfTest.hpp"
#endif
#include "psyqo/alloc.h"
#include "psyqo/kernel.hh"
#include "runtime/native_list.hpp"
#if defined(PS1_SCENE_MODULES)
#include "ps1_scene_module_metadata.hpp"
#include "platform/ps1/modules/Ps1SdkDiscSectorReader.hpp"
#if defined(PS1_CD_BENCHMARK)
#include "platform/ps1/profiling/Ps1DiscBenchmark.hpp"
#endif
#if defined(PS1_HVID)
#include "platform/ps1/video/Ps1HvidBackend.hpp"
#endif
#include "platform/ps1/modules/Ps1ModuleGpuFence.hpp"
#include "platform/ps1/modules/Ps1ModuleFramePolicy.hpp"
#include "psyqo/cdrom-device.hh"
#endif

extern "C" char __ram_top;

#if !defined(PS1_SCENE_MODULES)
extern "C" const std::uint8_t he_ps1_authored_archive[];
extern "C" const std::uint8_t he_ps1_authored_archive_end[];
#endif

namespace helengine::ps1 {
namespace {

/// <summary>Scales a unit-range float to thousandths so it can be printed without float formatting.</summary>
int Milli(float value) {
    return static_cast<int>(value * 1000.0f);
}

/// A pointer vector uses the ordinary PSYQo heap. Probe the exact contiguous request before
/// EASTL releases its old allocation. Core is single-threaded between frames.
bool CanTrimReferences(unsigned bytes) {
    void* block = psyqo_malloc(bytes);
    if (!block) return false;
    psyqo_free(block);
    return true;
}

/// <summary>Longest update step accepted after a pause so one stalled frame cannot spin the scene.</summary>
constexpr double kMaxDeltaSeconds = 0.1;

#if defined(PS1_BENCHMARK_BASELINE) || defined(PS1_BENCHMARK_TRACE)
bool BenchmarkSceneReady(::Core* core) {
    auto* manager = core->get_SceneManager();
    if (manager == nullptr || manager->get_IsSceneTransitionActive()
        || manager->get_HasPendingSceneOperations()) return false;
    auto* scenes = manager->get_LoadedScenes();
    if (scenes == nullptr || scenes->get_Count() != 1) return false;
    auto* scene = scenes->get_Item(0);
    if (scene == nullptr || !Ps1BenchmarkTokenEqual(scene->get_SceneId().c_str(), PS1_BENCH_SCENE_GUID)) return false;
    auto* objects = core->get_ObjectManager();
    if (objects == nullptr) return false;
    auto* cameras = objects->get_Cameras();
    auto* drawables = objects->get_Drawables3D();
    return cameras != nullptr && cameras->get_Count() > 0
        && drawables != nullptr && drawables->get_Count() > 0;
}
bool EmitBenchmarkLine(void*, const char* line) {
    ramsyscall_printf("%s\n", line);
    return true;
}
#endif
}  // namespace

Ps1AuthoredScene::~Ps1AuthoredScene() {
    if (m_render2D) m_render2D->ReleasePerformancePanel();
    if (m_core != nullptr) { m_core->Dispose(); delete m_core; m_core = nullptr; }
#if defined(PS1_CD_BENCHMARK)
    delete m_discBenchmark;
#endif
    if (m_sceneCatalog != nullptr) { m_sceneCatalog->Dispose(); delete m_sceneCatalog; m_sceneCatalog = nullptr; }
#if defined(PS1_HVID) && defined(PS1_SCENE_MODULES)
    m_renderer.SetVideoBackend(nullptr);
    delete m_videoBackend;
    m_videoBackend = nullptr;
#endif
}

void Ps1AuthoredScene::start(StartReason) {
    if (m_initialized) {
        return;
    }
    m_initialized = true;
    m_renderer.Initialize();
    m_pad.initialize();
    InitializeCore();
    m_lastTimestamp = gpu().now();
    m_overlayWindowStartUs = he_cpp_custom::MonotonicMicroseconds();
}

void Ps1AuthoredScene::InitializeCore() {
    InitializeRuntimeClock(gpu());
#if defined(PS1_CPU_PROFILE)
    Ps1NumericPolicySelfTest::Run();
#endif
    ramsyscall_printf("PS1_CORE_INITIALIZING\n");
#if defined(PS1_SCENE_MODULES)
    // The permanent driver owns asynchronous callbacks; no content stream performs disc I/O.
    auto* device = new psyqo::CDRomDevice();
    device->prepare();
    m_discReader = new Ps1SdkDiscSectorReader(*device);
#if defined(PS1_HVID)
    m_videoBackend = new Ps1HvidBackend(gpu(), *device, *m_discReader);
    m_renderer.SetVideoBackend(m_videoBackend);
#endif
    std::size_t moduleCount = 0;
    const auto* bindings = Ps1GeneratedModules(&moduleCount);
    std::size_t pinCount = 0;
    auto* pins = Ps1GeneratedPins(&pinCount);
    InstallCodeModulePinTable(pins, pinCount);
    m_moduleProvider = new Ps1CodeModuleProvider(*m_discReader, *m_discReader, gpu(), bindings, moduleCount);
    std::uint32_t assetCount = 0, dependencyCount = 0;
    const auto* assets = Ps1GeneratedAssets(&assetCount);
    const auto* dependencies = Ps1GeneratedScenes(&dependencyCount);
    m_discContent = new Ps1DiscContent(*m_discReader, *m_discReader,
        assets, assetCount, dependencies, dependencyCount, Ps1GeneratedArchiveBytes(),
        Ps1GeneratedCacheBudgetBytes());
    m_contentSource = m_discContent;
#else
    const std::size_t archiveLength = static_cast<std::size_t>(he_ps1_authored_archive_end - he_ps1_authored_archive);
    m_contentSource = new Ps1ContentStreamSource(he_ps1_authored_archive, archiveLength);
#endif
    m_sceneCatalog = BuildPs1RuntimeSceneCatalog();
    if (m_sceneCatalog == nullptr) {
        he_cpp_custom::Fail("Generated scene catalog is empty");
    }
    m_options = new ::CoreInitializationOptions();
    m_options->set_ContentStreamSource(m_contentSource);
    m_options->set_SceneCatalog(m_sceneCatalog);
#if defined(PS1_SCENE_MODULES)
    m_options->set_CodeModuleManifest(Ps1GeneratedModuleManifest());
    m_options->set_CodeModuleProvider(m_moduleProvider);
    m_options->set_SceneContentProvider(m_discContent);
#endif
    m_options->set_UpdateOrderLayers(4);
    m_options->set_RenderOrderLayers3D(4);
    m_options->set_UpdateListInitialCapacity(16);
    m_options->set_RenderList2DInitialCapacity(16);
    m_options->set_RenderList3DInitialCapacity(16);
    m_options->set_CommitPendingSceneOperationsDuringDraw(false);
    m_options->set_DefaultUpdateDeltaSeconds(1.0 / 60.0);
    m_options->set_PhysicsFixedStepSeconds(1.0 / 12.0);
    m_options->set_PhysicsMaxStepsPerUpdate(1);
    m_options->set_SceneLoadingBudgetMilliseconds(he_get_runtime_scene_loading_budget_milliseconds());
#if defined(PS1_CPU_PROFILE)
    m_cpuProfileSink = new Ps1CpuProfileSink();
    m_options->set_CpuProfileSink(m_cpuProfileSink);
#endif
    m_render2D = new Ps1RenderManager2D(gpu(), m_renderer);
    m_render3D = new Ps1RenderManager3D(gpu(), m_renderer, *m_render2D);
#if defined(PS1_CPU_PROFILE)
    m_render2D->SetCpuProfileSink(m_cpuProfileSink);
    m_render3D->SetCpuProfileSink(m_cpuProfileSink);
#endif
    // Core's screen-bound ViewportComponent reads MainWindowSize to fit authored reference
    // canvases. Register the native display before the scene's first layout update.
    m_render3D->AddWindow(0, 320, 240);
    m_input = new Ps1InputBackend(m_pad);
    m_platform = new ::PlatformInfo("ps1", "authored-cube-test");
    m_core = new ::Core(m_options);
    ramsyscall_printf("PS1_CORE_CONSTRUCTED core=%p\n", m_core);
    m_core->Initialize(m_render3D, m_render2D, m_input, m_platform, m_options);
    m_core->SetPlatformOwnedPerformanceOverlayPresentation(true);
#if defined(PS1_HVID) && defined(PS1_SCENE_MODULES)
    m_core->SetVideoBackend(m_videoBackend);
#endif
#if defined(PS1_CD_BENCHMARK)
    m_discBenchmark = new Ps1DiscBenchmark(*device, *m_discReader);
    m_core->SetDiscBenchmark(m_discBenchmark);
#endif
    if (m_core->get_ObjectManager() == nullptr || m_core->get_SceneManager() == nullptr) {
        he_cpp_custom::Fail("Core initialization did not create required managers");
    }
#if defined(HELENGINE_PS1_HAS_PHYSICS_PROCESS_WORLD_IDS)
    // Keep only process world IDs resident through the native-kernel import closure.
    ::HelPhysicsProcessWorldIds3D::PrepareProcessState();
#endif
    ::RegisterGeneratedRuntimeModules(m_core);
    ramsyscall_printf("PS1_RUNTIME_MODULES_REGISTERED\n");
    ramsyscall_printf("PS1_CORE_READY core=%p\n", m_core);

    const char* startupSceneId = Ps1StartupSceneId();
    if (startupSceneId == nullptr) {
        he_cpp_custom::Fail("Generated catalog has no startup scene");
    }
    ramsyscall_printf("PS1_AUTHORED_SCENE_LOADING id=%s\n", startupSceneId);
    MarkFrameStage(Ps1FrameStage::StartupBefore);
#if defined(PS1_SCENE_MODULES)
    // A native clear/splash is asset-free. The authored loading scene is preloaded asynchronously
    // too, so boot never waits for CD inside the synchronous LoadScene path.
    m_core->get_SceneManager()->RequestSceneTransition(
        m_discStartup.Begin(startupSceneId, he_get_runtime_loading_screen_scene_id()));
    const bool asynchronousStartup = true;
#else
    const bool asynchronousStartup = StartAuthoredScenes(*m_core->get_SceneManager(), startupSceneId,
                                                         he_get_runtime_loading_screen_scene_id());
#endif
    MarkFrameStage(Ps1FrameStage::StartupAfter);
    ReportSceneState(asynchronousStartup ? "PS1_AUTHORED_TRANSITION_QUEUED" : "PS1_AUTHORED_SCENE_READY");

    ::ObjectManager* objectManager = m_core->get_ObjectManager();
    const int32_t cameraCount = objectManager->get_Cameras() == nullptr ? 0 : objectManager->get_Cameras()->get_Count();
    // A 2D authored scene may have no 3D drawables, but it still needs a camera
    // to drive its viewport and UI render queue.
    if (cameraCount == 0 && !asynchronousStartup) {
        he_cpp_custom::Fail("Authored scene registered no camera");
    }
}

void Ps1AuthoredScene::ReportSceneState(const char* marker) {
    ::ObjectManager* objectManager = m_core->get_ObjectManager();
    const int32_t cameraCount = objectManager->get_Cameras() == nullptr ? 0 : objectManager->get_Cameras()->get_Count();
    const int32_t drawableCount = objectManager->get_Drawables3D() == nullptr ? 0 : objectManager->get_Drawables3D()->get_Count();
    const int32_t updateableCount = objectManager->get_Updateables() == nullptr ? 0 : objectManager->get_Updateables()->get_Count();
    int yawX = 0, yawY = 0, yawZ = 0, yawW = 1000;
    if (drawableCount > 0 && objectManager->get_Drawables3D()->get_Item(0) != nullptr &&
        objectManager->get_Drawables3D()->get_Item(0)->get_Parent() != nullptr) {
        const ::float4 orientation = objectManager->get_Drawables3D()->get_Item(0)->get_Parent()->get_Orientation();
        yawX = Milli(orientation.X.ToSingle());
        yawY = Milli(orientation.Y.ToSingle());
        yawZ = Milli(orientation.Z.ToSingle());
        yawW = Milli(orientation.W.ToSingle());
    }
    ramsyscall_printf("%s seq=%u cameras=%d drawables=%d updateables=%d orientation_milli=%d,%d,%d,%d elapsed_ms=%d\n", marker,
                      static_cast<unsigned>(m_frameSequence), static_cast<int>(cameraCount), static_cast<int>(drawableCount),
                      static_cast<int>(updateableCount), yawX, yawY, yawZ, yawW, static_cast<int>(m_core->get_TotalElapsedSeconds() * 1000.0));
}

void Ps1AuthoredScene::frame() {
#if defined(PS1_BENCHMARK_BASELINE) || defined(PS1_BENCHMARK_TRACE)
    auto& benchmark = ActivePs1Benchmark();
    // The SDK accessor latches only in flip(). Confirm the previous service, including the
    // final/only sample, before any new measured clock read. Never derive a duration from VI.
    benchmark.ConfirmGuard(gpu().getFrameCount(), gpu().getRefreshRate());
    if (benchmark.IsDone() && !benchmark.WasExported()) benchmark.Emit(EmitBenchmarkLine, nullptr);
#endif
    const std::uint64_t frameStartUs = he_cpp_custom::MonotonicMicroseconds();
#if defined(PS1_BENCHMARK_BASELINE) || defined(PS1_BENCHMARK_TRACE)
    // No legacy/benchmark emission occurs in a measured window. Start includes packet reclamation.
    benchmark.Begin(static_cast<std::uint64_t>(m_frameSequence) + 1u, BenchmarkSceneReady(m_core),
                    frameStartUs, gpu().getFrameCount());
#endif
    // Previous flip dispatched the chain. Retire its DMA storage before Core can
    // update/load/retire scenes, so packet overflow never occupies their heap.
    psyqo::Kernel::assert(m_renderer.ReclaimCompletedPackets(gpu()), "PS1_PACKET_RECLAIM_FAILED");
    auto* bufferScenes = m_core->get_SceneManager();
    const bool retiring = bufferScenes->get_IsSceneTransitionActive() || bufferScenes->get_HasPendingSceneOperations();
    if (retiring && !m_retiringSceneBuffers) {
        psyqo::Kernel::assert(m_renderer.ConfigureBuffers(gpu(), {}, true), "PS1_BUFFER_RETIRE_FAILED");
        psyqo::Kernel::assert(m_render2D->BeginStagingFrame({}, true), "PS1_STAGING_RETIRE_FAILED");
    }
    m_retiringSceneBuffers = retiring;
    if (!retiring) {
        auto* objects = m_core->get_ObjectManager();
        m_entities.Observe(*objects->get_Entities(), CanTrimReferences);
        m_meshes.Observe(*objects->get_Drawables3D(), CanTrimReferences);
        m_ui.Observe(*objects->get_Drawables2D(), CanTrimReferences);
        m_updates.Observe(*objects->get_Updateables(), CanTrimReferences);
    }
    const std::uint64_t betweenFrameUs = m_frameSequence != 0 ? frameStartUs - m_lastFrameEndUs : 0u;
    m_betweenFramesTotalUs += betweenFrameUs;
    // Each frame() should follow exactly one VBlank; count every extra VBlank as a missed frame.
    const std::uint32_t vblankFrame = gpu().getFrameCount();
    if (m_frameSequence != 0) {
        const std::uint32_t delta = vblankFrame - m_lastVblankFrame;
        if (delta > 1u) m_missedVblanks += delta - 1u;
        if (delta > m_worstVblankDelta) m_worstVblankDelta = delta;
    }
    m_lastVblankFrame = vblankFrame;
#if defined(PS1_CPU_PROFILE) && !defined(PS1_BENCHMARK_TRACE)
    const bool hadPendingReport = m_cpuProfileSink->HasPendingReport();
    m_cpuProfileSink->EmitPendingReport();
    const bool profileCapture = m_frameSequence >= 600u && !hadPendingReport;
    if (profileCapture) {
        m_cpuProfileSink->BeginFrame(static_cast<std::uint64_t>(m_frameSequence) + 1u, vblankFrame, m_core->get_SceneManager());
    }
#endif
    const std::uint32_t now = gpu().now();
    double deltaSeconds = static_cast<double>(static_cast<std::uint32_t>(now - m_lastTimestamp)) / 1000000.0;
    m_lastTimestamp = now;
    if (deltaSeconds > kMaxDeltaSeconds) {
        deltaSeconds = kMaxDeltaSeconds;
    }
    helengine_ps1_frame_diagnostics.VBlank = vblankFrame;
    helengine_ps1_frame_diagnostics.TransitionActive = m_core->get_SceneManager()->get_IsSceneTransitionActive() ? 1u : 0u;
    auto* diagnosticCameras = m_core->get_ObjectManager()->get_Cameras();
    helengine_ps1_frame_diagnostics.CameraCount = diagnosticCameras == nullptr ? 0u : diagnosticCameras->get_Count();
    MarkFrameStage(Ps1FrameStage::UpdateBefore);
#if defined(PS1_BENCHMARK_BASELINE) || defined(PS1_BENCHMARK_TRACE)
    const std::uint64_t benchmarkUpdateStart = he_cpp_custom::MonotonicMicroseconds();
#endif
    m_core->Update(deltaSeconds);
#if defined(PS1_BENCHMARK_BASELINE) || defined(PS1_BENCHMARK_TRACE)
    const std::uint64_t benchmarkUpdateEnd = he_cpp_custom::MonotonicMicroseconds();
#endif
    MarkFrameStage(Ps1FrameStage::UpdateAfter);
    const std::uint64_t updateEndUs = he_cpp_custom::MonotonicMicroseconds();
    MarkFrameStage(Ps1FrameStage::BoundaryBefore);
#if defined(PS1_BENCHMARK_BASELINE) || defined(PS1_BENCHMARK_TRACE)
    const std::uint64_t benchmarkBoundaryStart = he_cpp_custom::MonotonicMicroseconds();
#endif
#if defined(PS1_SCENE_MODULES)
    // flip() dispatches the previous frame after frame() returns. Poll here, before queuing
    // another chain; a busy GPU delays scene mutation but not Update or presentation.
    auto* sceneManager = m_core->get_SceneManager();
    const bool boundaryDeferred = ShouldDeferModuleBoundary(sceneManager->get_IsSceneTransitionActive(),
        sceneManager->get_HasPendingSceneOperations(), IsModuleGpuIdle(gpu()));
    if (!boundaryDeferred) m_core->CompleteFrameBoundary();
    if (m_discStartup.IsWaitingForLoading()) {
        const char* target = m_discStartup.TakeTargetIfLoadingReady(
            sceneManager->IsSceneLoaded(m_discStartup.GetLoadingSceneId()),
            sceneManager->get_IsSceneTransitionActive());
        if (target != nullptr) sceneManager->RequestSceneTransition(target);
    }
#else
    const bool boundaryDeferred = false;
    m_core->CompleteFrameBoundary();
#endif
#if defined(PS1_BENCHMARK_BASELINE) || defined(PS1_BENCHMARK_TRACE)
    const std::uint64_t benchmarkBoundaryEnd = he_cpp_custom::MonotonicMicroseconds();
#endif
    MarkFrameStage(Ps1FrameStage::BoundaryAfter);
    // Last loaded scene owns the shared frame budget, including any additive passes.
    auto* bufferRecords = bufferScenes->get_LoadedScenes();
    Ps1FrameProfile profile{};
    if (ResolvePs1FrameProfile && bufferRecords && bufferRecords->get_Count() > 0) {
        auto* record = bufferRecords->get_Item(bufferRecords->get_Count() - 1);
        ResolvePs1FrameProfile(record->get_SceneId().c_str(), profile);
    }
    psyqo::Kernel::assert(m_renderer.ConfigureBuffers(gpu(), profile), "PS1_BUFFER_PROFILE_INVALID");
    psyqo::Kernel::assert(m_render2D->BeginStagingFrame(profile), "PS1_STAGING_PROFILE_INVALID");
    const std::uint64_t boundaryEndUs = he_cpp_custom::MonotonicMicroseconds();
    auto* cameras = m_core->get_ObjectManager()->get_Cameras();
    const bool waitingForTransitionCamera = boundaryDeferred || WaitForSceneTransitionCamera(
        m_core->get_SceneManager()->get_IsSceneTransitionActive(), cameras == nullptr ? 0 : cameras->get_Count());
#if defined(PS1_HVID) && defined(PS1_SCENE_MODULES)
    static int previousCameraCount = -1;
    const int currentCameraCount = cameras == nullptr ? 0 : cameras->get_Count();
    if (previousCameraCount != currentCameraCount) {
        previousCameraCount = currentCameraCount;
        ramsyscall_printf("PS1_SCENE_CAMERAS count=%d vblank=%u heap=%p\n",
                          currentCameraCount, vblankFrame, psyqo_heap_end());
    }
#endif
    helengine_ps1_frame_diagnostics.TransitionActive = m_core->get_SceneManager()->get_IsSceneTransitionActive() ? 1u : 0u;
    helengine_ps1_frame_diagnostics.CameraCount = cameras == nullptr ? 0u : cameras->get_Count();
    MarkFrameStage(Ps1FrameStage::DrawBefore);
#if defined(PS1_CPU_PROFILE) && !defined(PS1_BENCHMARK_TRACE)
    const auto priorSubmission = m_renderer.Stats().sceneSequence;
#endif
    // Core::Draw drives the render manager, which converts the loaded camera and drawable into GTE
    // poses and submits the frame through the shared renderer with the camera's clear color.
    // Keep both parity contexts' submission sequence advancing even while the old camera
    // has been unloaded. Skipping a submission would return to a queued context one renderer
    // sequence too early after the SDK flips the display parity.
#if defined(PS1_BENCHMARK_BASELINE) || defined(PS1_BENCHMARK_TRACE)
    const std::uint64_t benchmarkDrawStart = he_cpp_custom::MonotonicMicroseconds();
#endif
    if (boundaryDeferred) {
        // Do not restart DMA on this flip: the previous chain drains and the following
        // frame can retire a module. Updates and the display flip remain live throughout.
        m_renderer.AdvanceUnsubmittedFrame();
    } else if (waitingForTransitionCamera) {
        // Keep the normal retained-font indicator in the camera-free transition frame too.
        psyqo::Kernel::assert(m_renderer.BeginAuthoredFrame(gpu()) && m_render2D->DrawDebugBuildIndicator()
            && m_renderer.SubmitAuthoredFrame(gpu(), Ps1FrameContext::DefaultClearColor), "PS1_TRANSITION_CLEAR_FRAME_FAILED");
    } else {
        m_core->Draw();
    }
    // FPSComponent publishes its font on attachment and clears it on teardown.
    // Never restart a deferred chain or paint over a camera-free loading frame.
    const bool showPanel = !boundaryDeferred && !waitingForTransitionCamera &&
                           m_core->get_ResolvedPerformanceOverlayFont() != nullptr;
    if (showPanel) {
        if (!m_panelVisible) {
            m_overlayWindowStartUs = frameStartUs;
            m_overlayUpdateTotalUs = m_overlayDrawTotalUs = m_overlayFrames = 0;
            m_overlayText = {};
            m_panelDirty = true;
        }
        m_render2D->DrawPerformancePanel(m_overlayText, m_panelDirty);
        m_panelDirty = false;
    } else if (m_panelVisible) {
        m_render2D->ReleasePerformancePanel();
    }
    m_panelVisible = showPanel;
#if defined(PS1_BENCHMARK_BASELINE) || defined(PS1_BENCHMARK_TRACE)
    const std::uint64_t benchmarkDrawEnd = he_cpp_custom::MonotonicMicroseconds();
#endif
    MarkFrameStage(Ps1FrameStage::DrawAfter);
    m_lastFrameEndUs = he_cpp_custom::MonotonicMicroseconds();
#if defined(PS1_CPU_PROFILE) && !defined(PS1_BENCHMARK_TRACE)
    if (profileCapture) {
        m_cpuProfileSink->RecordHostTimings(updateEndUs - frameStartUs, boundaryEndUs - updateEndUs,
                                           m_lastFrameEndUs - boundaryEndUs, betweenFrameUs);
        const auto& routes = m_renderer.Stats();
        if (routes.sceneSequence != priorSubmission) {
            m_cpuProfileSink->RecordClipRoutes(routes.meshInputs, routes.sideRejected, routes.sideClipped, routes.generalClipped);
        }
        m_cpuProfileSink->EndFrame(static_cast<std::uint64_t>(m_frameSequence) + 1u, vblankFrame);
    }
#endif
    m_updateTotalUs += updateEndUs - frameStartUs;
    m_boundaryTotalUs += boundaryEndUs - updateEndUs;
    m_drawTotalUs += m_lastFrameEndUs - boundaryEndUs;
    if (showPanel) {
        m_overlayUpdateTotalUs += updateEndUs - frameStartUs;
        m_overlayDrawTotalUs += m_lastFrameEndUs - boundaryEndUs;
        ++m_overlayFrames;
    }
    m_core->SetHostFrameTimings(static_cast<double>(updateEndUs - frameStartUs) / 1000.0,
                                static_cast<double>(m_lastFrameEndUs - boundaryEndUs) / 1000.0);
    if (showPanel && m_lastFrameEndUs - m_overlayWindowStartUs >= 500000u) {
        // Application RAM up to the SDK heap high-water mark plus current stack.
        // Exclude the BIOS region and the unused gap between heap and stack.
        std::uintptr_t sp;
        asm volatile("move %0, $sp" : "=r"(sp));
        const auto bytes = reinterpret_cast<std::uintptr_t>(psyqo_heap_end()) - 0x80010000u +
                           (reinterpret_cast<std::uintptr_t>(&__ram_top) - sp);
        const Ps1FrameOverlaySample sample{m_overlayFrames, m_lastFrameEndUs - m_overlayWindowStartUs,
                                           m_overlayUpdateTotalUs, m_overlayDrawTotalUs, (bytes + 1023u) / 1024u};
        psyqo::Kernel::assert(TryFormatFrameOverlayText(sample, m_overlayText), "PS1_PANEL_INVALID_SAMPLE");
        m_panelDirty = true;
        m_overlayWindowStartUs = m_lastFrameEndUs;
        m_overlayUpdateTotalUs = 0;
        m_overlayDrawTotalUs = 0;
        m_overlayFrames = 0;
    }
    ++m_profileFrames;
    ++m_frameSequence;
    helengine_ps1_frame_diagnostics.CompletedFrames = m_frameSequence;
    MarkFrameStage(Ps1FrameStage::FrameCompleted);
#if !defined(PS1_BENCHMARK_BASELINE) && !defined(PS1_BENCHMARK_TRACE) && !defined(PS1_CD_BENCHMARK)
    // BIOS TTY checkpoints can stall a measured frame long enough to fill the CD ring.
    if (m_frameSequence == 1800) m_steadyStartVblank = vblankFrame;
    if (m_frameSequence == 2400) {
        ramsyscall_printf("PS1_AUTHORED_STEADY_CADENCE frames=600 vblanks=%u\n",
                          static_cast<unsigned>(vblankFrame - m_steadyStartVblank));
    }

    const Ps1RenderStats& stats = m_renderer.Stats();
    // BIOS text output costs VBlanks, so steady-state reporting is opt-in like the diagnostic
    // scenes. The default build reports the first frame and one cadence checkpoint after 600
    // updates, whose VBlank count is unaffected by earlier printing.
#if defined(PS1_PERIODIC_DIAGNOSTICS)
    const bool periodicReport = (m_frameSequence % 120u) == 0;
#else
    const bool periodicReport = m_frameSequence == 1200;
#endif
    if (m_frameSequence == 600 || m_frameSequence == 1200) {
        // Report 600-frame averages in microseconds; the between-frame phase includes VBlank/GPU waits.
        ramsyscall_printf("PS1_AUTHORED_PHASE_AVG seq=%u update_us=%u boundary_us=%u draw_us=%u between_us=%u\n",
                          static_cast<unsigned>(m_frameSequence), static_cast<unsigned>(m_updateTotalUs / m_profileFrames),
                          static_cast<unsigned>(m_boundaryTotalUs / m_profileFrames),
                          static_cast<unsigned>(m_drawTotalUs / m_profileFrames),
                          static_cast<unsigned>(m_betweenFramesTotalUs / m_profileFrames));
        m_updateTotalUs = m_boundaryTotalUs = m_drawTotalUs = m_betweenFramesTotalUs = 0;
        m_profileFrames = 0;
        // One short line per checkpoint keeps the measured interval nearly free of BIOS output.
        ramsyscall_printf("PS1_AUTHORED_CADENCE seq=%u vblank_frame=%u missed_vblanks=%u worst_delta=%u heap_end=%p\n",
                          static_cast<unsigned>(m_frameSequence), static_cast<unsigned>(vblankFrame),
                          static_cast<unsigned>(m_missedVblanks), static_cast<unsigned>(m_worstVblankDelta), psyqo_heap_end());
    }
    if (m_frameSequence == 1 || periodicReport || (!waitingForTransitionCamera && !m_render3D->LastFrameSubmitted())) {
        ReportSceneState(m_frameSequence == 1 ? "PS1_AUTHORED_FIRST_FRAME" : "PS1_AUTHORED_FRAME");
        ramsyscall_printf(
            "PS1_AUTHORED_DRAW visited=%u submitted=%u backface=%u degenerate=%u invalid=%u flags=%08x packets=%u highwater=%u "
            "guards=%u failure=%u\n",
            static_cast<unsigned>(m_render3D->LastVisitedDrawables()), static_cast<unsigned>(stats.submittedTriangles),
            static_cast<unsigned>(stats.backfaceRejected), static_cast<unsigned>(stats.degenerate), static_cast<unsigned>(stats.invalid),
            static_cast<unsigned>(stats.projectionFlags), static_cast<unsigned>(stats.packetCount),
            static_cast<unsigned>(stats.highWaterBytes), stats.guardsIntact ? 1u : 0u, static_cast<unsigned>(stats.failure));
        ramsyscall_printf("PS1_PACKET_OVERFLOW bytes=%u peak=%u limit=%u base_flat=%u base_gouraud=%u\n",
                          static_cast<unsigned>(stats.overflowBytes), static_cast<unsigned>(stats.peakOverflowBytes),
                          static_cast<unsigned>(Ps1PacketOverflowBudget::LimitBytes),
                          static_cast<unsigned>(Ps1FrameContext::TriangleCapacity),
                          static_cast<unsigned>(Ps1FrameContext::GouraudCapacity));
        ramsyscall_printf("PS1_BUFFERS used_current=%u reserved_both=%u peak_both=%u limit_each=%u context_each=%u\n",
                          stats.bufferUsedBytes, stats.bufferReservedBytes, stats.bufferPeakBytes,
                          stats.bufferLimitPerParity, unsigned(sizeof(Ps1FrameContext)));
        ramsyscall_printf("PS1_STAGING reserved=%u peak=%u slots=%u labels=%u limit=%u\n",
                          m_render2D->StagingReservedBytes(), m_render2D->StagingPeakBytes(),
                          m_render2D->StagingSlots(), m_render2D->CachedLabels(), profile.UiStagingBytes);
        const Ps1ScreenRect& viewport = m_render2D->LastViewport();
        ramsyscall_printf("PS1_AUTHORED_UI sprites=%u shapes=%u texts=%u glyph_quads=%u shape_triangles_requested=%u skipped_text=%u submitted_sprites=%u submitted_triangles=%u viewport=%d,%d,%d,%d ui_y=%d,%d sprite_y=%d,%d shape_y=%d,%d text_y=%d,%d failure=%s\n",
                          static_cast<unsigned>(m_render2D->LastVisitedSprites()),
                          static_cast<unsigned>(m_render2D->LastVisitedShapes()),
                          static_cast<unsigned>(m_render2D->LastVisitedTexts()),
                          static_cast<unsigned>(m_render2D->LastQueuedGlyphQuads()),
                          static_cast<unsigned>(m_render2D->LastRequestedShapeTriangles()),
                          static_cast<unsigned>(m_render2D->LastSkippedTexts()), static_cast<unsigned>(stats.uiSprites),
                          static_cast<unsigned>(stats.uiTriangles),
                          static_cast<int>(viewport.x), static_cast<int>(viewport.y), static_cast<int>(viewport.width),
                          static_cast<int>(viewport.height),
                          m_render2D->HasLastUiBounds() ? static_cast<int>(m_render2D->LastUiMinY()) : -1,
                          m_render2D->HasLastUiBounds() ? static_cast<int>(m_render2D->LastUiMaxY()) : -1,
                          m_render2D->HasLastSpriteBounds() ? static_cast<int>(m_render2D->LastSpriteMinY()) : -1,
                          m_render2D->HasLastSpriteBounds() ? static_cast<int>(m_render2D->LastSpriteMaxY()) : -1,
                          m_render2D->HasLastShapeBounds() ? static_cast<int>(m_render2D->LastShapeMinY()) : -1,
                          m_render2D->HasLastShapeBounds() ? static_cast<int>(m_render2D->LastShapeMaxY()) : -1,
                          m_render2D->HasLastTextBounds() ? static_cast<int>(m_render2D->LastTextMinY()) : -1,
                          m_render2D->HasLastTextBounds() ? static_cast<int>(m_render2D->LastTextMaxY()) : -1,
                          m_render2D->LastFailureMarker() == nullptr ? "none" : m_render2D->LastFailureMarker());
        // The pose proves the GTE inputs come from the loaded camera and cube transforms; the VBlank
        // frame count against the scene sequence shows cadence; the heap end shows steady-state allocation.
        const Ps1GtePose& pose = m_render3D->LastPose();
        ramsyscall_printf("PS1_AUTHORED_FOV milliradians=%d\n",
                          static_cast<int>(m_render3D->LastFieldOfViewRadians() * 1000.0f));
        ramsyscall_printf("PS1_AUTHORED_POSE trx=%d try=%d trz=%d h=%d r0=%d,%d,%d r1=%d,%d,%d r2=%d,%d,%d vblank_frame=%u heap_end=%p\n",
                          static_cast<int>(pose.Translation[0]), static_cast<int>(pose.Translation[1]), static_cast<int>(pose.Translation[2]),
                          static_cast<int>(pose.ProjectionDistance), static_cast<int>(pose.Rotation[0][0]), static_cast<int>(pose.Rotation[0][1]),
                          static_cast<int>(pose.Rotation[0][2]), static_cast<int>(pose.Rotation[1][0]), static_cast<int>(pose.Rotation[1][1]),
                          static_cast<int>(pose.Rotation[1][2]), static_cast<int>(pose.Rotation[2][0]), static_cast<int>(pose.Rotation[2][1]),
                          static_cast<int>(pose.Rotation[2][2]), static_cast<unsigned>(gpu().getFrameCount()), psyqo_heap_end());
        // The light rows and colour columns prove the authored directional light reaches the GTE
        // rather than the renderer inventing a shading term.
        const Ps1GteLighting& lighting = m_render3D->LastLighting();
        ramsyscall_printf("PS1_AUTHORED_LIGHT count=%u l0=%d,%d,%d l1=%d,%d,%d l2=%d,%d,%d c0=%d,%d,%d bg=%d,%d,%d\n",
                          static_cast<unsigned>(m_render3D->LastLightCount()), static_cast<int>(lighting.LightMatrix[0][0]),
                          static_cast<int>(lighting.LightMatrix[0][1]), static_cast<int>(lighting.LightMatrix[0][2]),
                          static_cast<int>(lighting.LightMatrix[1][0]), static_cast<int>(lighting.LightMatrix[1][1]),
                          static_cast<int>(lighting.LightMatrix[1][2]), static_cast<int>(lighting.LightMatrix[2][0]),
                          static_cast<int>(lighting.LightMatrix[2][1]), static_cast<int>(lighting.LightMatrix[2][2]),
                          static_cast<int>(lighting.ColorMatrix[0][0]), static_cast<int>(lighting.ColorMatrix[1][0]),
                          static_cast<int>(lighting.ColorMatrix[2][0]), static_cast<int>(lighting.BackgroundColor[0]),
                          static_cast<int>(lighting.BackgroundColor[1]), static_cast<int>(lighting.BackgroundColor[2]));
        ramsyscall_printf("PS1_AUTHORED_SHADE sampled=%u v0=%06x v1=%06x v2=%06x\n", stats.litSampled ? 1u : 0u,
                          static_cast<unsigned>(stats.litVertexColors[0]), static_cast<unsigned>(stats.litVertexColors[1]),
                          static_cast<unsigned>(stats.litVertexColors[2]));
    }
#endif
    if (!waitingForTransitionCamera && !m_render3D->LastFrameSubmitted()) {
        const char* marker = m_render3D->LastFailureMarker();
        psyqo::Kernel::assert(false, marker == nullptr ? "PS1_RENDER_FRAME_REJECTED" : marker);
    }
#if defined(PS1_BENCHMARK_BASELINE) || defined(PS1_BENCHMARK_TRACE)
    // Read the actual end after normal HUD/counters, before any benchmark serialization.
    const bool readyAtEnd = BenchmarkSceneReady(m_core) && !boundaryDeferred && !waitingForTransitionCamera;
    const bool submitted = m_render3D->LastFrameSubmitted();
    const std::uint64_t benchmarkEnd = he_cpp_custom::MonotonicMicroseconds();
    benchmark.End(readyAtEnd, submitted, benchmarkEnd, gpu().getFrameCount(),
                  {benchmarkUpdateStart, benchmarkUpdateEnd, benchmarkBoundaryStart,
                   benchmarkBoundaryEnd, benchmarkDrawStart, benchmarkDrawEnd});
    // Export is deferred until next frame entry confirms the flip-latched guard.
#endif
}

}  // namespace helengine::ps1
