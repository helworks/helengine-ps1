#pragma once

#include <cstddef>
#include <cstdint>

#include "IRuntimeCpuProfileSink.hpp"
#include "platform/ps1/profiling/Ps1CpuProfileWindow.hpp"

class SceneManager;
class LoadedSceneRecord;

namespace helengine::ps1 {

/// Bridges generated Core CPU probes to the bounded PS1 report window.
class Ps1CpuProfileSink final : public ::IRuntimeCpuProfileSink {
public:
    enum NativeStageId : std::uint32_t {
        CameraSetup = 100u,
        Mesh3D = 101u,
        UiQueueVisit = 102u,
        UiPacketFlush = 103u,
        Submit = 104u,
        UiTextDraw = 105u,
        UiSpriteDraw = 106u,
        UiShapeDraw = 107u,
        UiSpritePacket = 108u,
        UiShapePacket = 109u,
        UiSpriteGeometry = 110u,
        UiDrawQueue = 111u,
        MeshPrepare = 112u,
        UiTransform = 113u,
        UiClip = 114u,
        UiCache = 115u,
        MeshQueue = 116u,
    };

    // Detailed benchmark capture keeps this real read as the next immediate Record* end.
    // RecordNativeStage stays an aggregate and never reconstructs endpoints.
    std::uint64_t ReadMicroseconds() override;
    void RecordStage(::RuntimeCpuProfileStage stage, std::uint64_t elapsedMicroseconds) override;
    void RecordUpdateable(::IUpdateable* item, std::int32_t index, std::uint32_t typeHash,
                          std::uint32_t ownerSceneEntityId, std::uint64_t elapsedMicroseconds) override;
    void RegisterType(::IUpdateable* item, std::uint32_t typeHash, HeCppString typeName) override;
    void ClockFault() override;

    /// Samples the current loaded scene; its owned label survives unloading before report emission.
    void BeginFrame(std::uint64_t sequence, std::uint32_t vblank, ::SceneManager* sceneManager);
    void EndFrame(std::uint64_t sequence, std::uint32_t vblank);
    void RecordNativeStage(std::uint32_t stageId, std::uint64_t elapsedMicroseconds);
    /// Sum input routes for the same frames as the CPU timings, without per-triangle timer reads.
    void RecordClipRoutes(std::uint32_t inputs, std::uint32_t rejected, std::uint32_t side, std::uint32_t general);
    void RecordHostTimings(std::uint64_t updateMicroseconds, std::uint64_t boundaryMicroseconds,
                           std::uint64_t drawMicroseconds, std::uint64_t betweenMicroseconds);
    bool HasPendingReport() const { return Window.IsReportReady(); }
    void EmitPendingReport();

private:
    struct TypeRegistration {
        std::uintptr_t Identity = 0;
        std::uint32_t TypeHash = 0;
    };

    static constexpr std::size_t MaxTypeRegistrations = 128;

    static const char* CoreStageName(std::uint32_t stageId);
    static const char* CoreStageParent(std::uint32_t stageId);
    static std::uint32_t SceneHash(const char* sceneId);
    static std::uint32_t StableTypeNameHash(const char* typeName);
    static bool DecodeNativeTypeName(const char* encoded, char (&out)[48]);
    std::uint32_t ResolveRegisteredTypeHash(::IUpdateable* item, std::uint32_t fallback) const;
    const char* FindTypeName(std::uint32_t typeHash, const Ps1CpuProfileWindow::ReportView& report) const;

    Ps1CpuProfileWindow Window;
    HeCppString SceneId = "unknown";
    const ::LoadedSceneRecord* ProfiledScene = nullptr;
    std::int32_t ProfiledSceneKind = -1;
    std::uint32_t ProfiledSceneHash = 0;
    std::uint64_t HostUpdateTotalUs = 0;
    std::uint64_t HostBoundaryTotalUs = 0;
    std::uint64_t HostDrawTotalUs = 0;
    std::uint64_t HostBetweenTotalUs = 0;
    std::uint32_t HostFrameCount = 0;
    std::uint32_t ObservedResetCount = 0;
    std::uint32_t MeshInputs = 0, SideRejected = 0, SideClipped = 0, GeneralClipped = 0;
    TypeRegistration TypeRegistrations[MaxTypeRegistrations]{};
    std::size_t TypeRegistrationCount = 0;
};

} // namespace helengine::ps1
