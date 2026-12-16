#include "platform/ps1/Ps1RenderManager3D.hpp"

#include "Asset.hpp"
#include "AssetSerializer.hpp"
#include "CameraClearSettings.hpp"
#include "Core.hpp"
#include "CoreInitializationOptions.hpp"
#include "DirectionalLightComponent.hpp"
#include "Entity.hpp"
#include "ICamera.hpp"
#include "IContentStreamSource.hpp"
#include "IDrawable3D.hpp"
#include "IRenderQueue3D.hpp"
#include "LightDirectionUtility.hpp"
#include "ModelAsset.hpp"
#include "ObjectManager.hpp"
#include "PlatformMaterialAsset.hpp"
#include "RuntimeMaterial.hpp"
#include "RuntimeModel.hpp"
#include "common/syscalls/syscalls.h"
#include "float3.hpp"
#include "float4.hpp"
#include "platform/ps1/Ps1RuntimeProvider.hpp"
#if defined(PS1_CPU_PROFILE)
#include "platform/ps1/profiling/Ps1CpuProfileSink.hpp"
#endif
#include "platform/ps1/Ps1RenderManager2D.hpp"
#include "platform/ps1/rendering/Ps1AuthoredLighting.hpp"
#include "platform/ps1/rendering/Ps1AuthoredProjection.hpp"
#include "platform/ps1/rendering/Ps1RuntimeMaterial.hpp"
#include "platform/ps1/rendering/Ps1RuntimeModel.hpp"
#include "platform/ps1/rendering/Ps1RuntimeTexture.hpp"
#include "runtime/array.hpp"
#include "runtime/native_cast.hpp"
#include "runtime/native_list.hpp"
#include "system/io/stream.hpp"

namespace helengine::ps1 {
namespace {

/// <summary>Renderer family the cooked material must declare; written by the PS1 material cooker.</summary>
constexpr const char kRendererFamilyId[] = "ps1-opaque";

/// <summary>Opens and deserializes one cooked asset through Core's content source.</summary>
::Asset* Deserialize(::IContentStreamSource* source, const HeCppString& path) {
    if (source == nullptr) {
        he_cpp_custom::Fail("PS1 render manager received a null content stream source");
    }
    ::Stream* stream = source->OpenRead(path);
    if (stream == nullptr) {
        he_cpp_custom::Fail("PS1 content source returned a null stream");
    }
    ::Asset* asset = ::AssetSerializer::Deserialize(stream);
    delete stream;
    if (asset == nullptr) {
        he_cpp_custom::Fail("PS1 cooked asset deserialized to null");
    }
    return asset;
}

/// <summary>Reads an entity's world transform into the projection helper's representation.</summary>
Ps1AuthoredTransform TransformOf(::Entity* entity) {
    const ::float3 position = entity->get_Position();
    const ::float4 orientation = entity->get_Orientation();
    const ::float3 scale = entity->get_Scale();
    Ps1AuthoredTransform transform{};
    transform.Position = Ps1Vector3{position.X.ToSingle(), position.Y.ToSingle(), position.Z.ToSingle()};
    transform.Orientation = Ps1Quaternion{orientation.X.ToSingle(), orientation.Y.ToSingle(), orientation.Z.ToSingle(), orientation.W.ToSingle()};
    transform.Scale = Ps1Vector3{scale.X.ToSingle(), scale.Y.ToSingle(), scale.Z.ToSingle()};
    return transform;
}

/// <summary>Converts a 0..1 color channel to the GPU's 8-bit channel.</summary>
std::uint8_t Channel(float value) {
    if (value <= 0.0f) return 0;
    if (value >= 1.0f) return 255;
    return static_cast<std::uint8_t>(value * 255.0f + 0.5f);
}

}  // namespace

Ps1RenderManager3D::Ps1RenderManager3D(psyqo::GPU& gpu, Ps1RasterRenderer& renderer, Ps1RenderManager2D& render2D)
    : Gpu(gpu), Renderer(renderer), Render2D(render2D) {}

::RuntimeMaterial* Ps1RenderManager3D::BuildMaterialAsset(::PlatformMaterialAsset* materialAsset, ::IContentStreamSource* source) {
    if (materialAsset == nullptr) {
        he_cpp_custom::Fail("PS1 cooked material is null");
    }
    if (materialAsset->RendererFamilyId != kRendererFamilyId) {
        ramsyscall_printf("PS1_AUTHORED_MATERIAL_UNSUPPORTED family=%s lit=%u textured=%u\n", materialAsset->RendererFamilyId.c_str(),
                          materialAsset->Lit ? 1u : 0u, materialAsset->TextureRelativePath.empty() ? 0u : 1u);
        he_cpp_custom::Fail("PS1 authored scenes require the opaque ps1-opaque material family");
    }
    ramsyscall_printf("PS1_AUTHORED_MATERIAL id=%s color=%02X%02X%02X lit=%u\n", materialAsset->get_Id().c_str(),
                      static_cast<unsigned>(materialAsset->BaseColorR), static_cast<unsigned>(materialAsset->BaseColorG),
                      static_cast<unsigned>(materialAsset->BaseColorB), materialAsset->Lit ? 1u : 0u);
    auto* material = new Ps1RuntimeMaterial(materialAsset->BaseColorR, materialAsset->BaseColorG, materialAsset->BaseColorB,
                                            materialAsset->DoubleSided, materialAsset->Lit);
    if (!materialAsset->TextureRelativePath.empty()) {
        ::RuntimeTexture* uploaded = Render2D.BuildTextureFromCooked(materialAsset->TextureRelativePath, source);
        auto* texture = dynamic_cast<Ps1RuntimeTexture*>(uploaded);
        if (texture == nullptr) he_cpp_custom::Fail("PS1 material texture has an incompatible runtime type");
        material->SetTexture(Render2D, texture);
    }
    return material;
}

::RuntimeMaterial* Ps1RenderManager3D::BuildMaterialFromCooked(::PlatformMaterialAsset* materialAsset) {
    return BuildMaterialAsset(materialAsset, OwnerCore == nullptr || OwnerCore->get_InitializationOptions() == nullptr
        ? nullptr : OwnerCore->get_InitializationOptions()->ContentStreamSource);
}

::RuntimeMaterial* Ps1RenderManager3D::BuildMaterialFromCooked(HeCppString cookedAssetPath, ::IContentStreamSource* contentStreamSource) {
    ::Asset* rawAsset = Deserialize(contentStreamSource, cookedAssetPath);
    ::PlatformMaterialAsset* material = he_cpp_try_cast<::PlatformMaterialAsset>(rawAsset);
    if (material == nullptr) {
        he_cpp_custom::Fail("PS1 cooked material asset has the wrong type");
    }
    ::RuntimeMaterial* runtimeMaterial = BuildMaterialAsset(material, contentStreamSource);
    delete material;
    return runtimeMaterial;
}

::RuntimeMaterial* Ps1RenderManager3D::BuildMaterialFromRawAsset(::ContentManager*, HeCppString) {
    he_cpp_custom::Fail("PS1 authored scenes do not load raw material assets");
}

::RuntimeModel* Ps1RenderManager3D::BuildModelFromCooked(HeCppString cookedAssetPath, ::IContentStreamSource* contentStreamSource) {
    ::Asset* rawAsset = Deserialize(contentStreamSource, cookedAssetPath);
    ::ModelAsset* modelAsset = he_cpp_try_cast<::ModelAsset>(rawAsset);
    if (modelAsset == nullptr) {
        he_cpp_custom::Fail("PS1 cooked model asset has the wrong type");
    }
    Ps1RuntimeModel* runtimeModel = new Ps1RuntimeModel();
    if (!runtimeModel->Initialize(modelAsset)) {
        ramsyscall_printf("PS1_AUTHORED_MODEL_REJECTED id=%s vertices=%d indices16=%d indices32=%d normals=%d uvs=%d max_vertices=%u max_indices=%u\n",
            modelAsset->get_Id().c_str(),
            modelAsset->Positions == nullptr ? -1 : static_cast<int>(modelAsset->Positions->Length),
            modelAsset->Indices16 == nullptr ? -1 : static_cast<int>(modelAsset->Indices16->Length),
            modelAsset->Indices32 == nullptr ? -1 : static_cast<int>(modelAsset->Indices32->Length),
            modelAsset->Normals == nullptr ? -1 : static_cast<int>(modelAsset->Normals->Length),
            modelAsset->TexCoords == nullptr ? -1 : static_cast<int>(modelAsset->TexCoords->Length),
            static_cast<unsigned>(Ps1RuntimeModel::MaxVertices), static_cast<unsigned>(Ps1RuntimeModel::MaxIndices));
        he_cpp_custom::Fail("PS1 cooked model is not a bounded 16-bit triangle list in GTE range");
    }
    ramsyscall_printf("PS1_AUTHORED_MODEL id=%s vertices=%u indices=%u radius_milli=%d\n", modelAsset->get_Id().c_str(),
                      static_cast<unsigned>(runtimeModel->VertexCount()), static_cast<unsigned>(runtimeModel->IndexCount()),
                      static_cast<int>(runtimeModel->BoundingRadius() * 1000.0f));
    modelAsset->Dispose();
    delete modelAsset;
    return runtimeModel;
}

::RuntimeModel* Ps1RenderManager3D::BuildModelFromRaw(::ModelAsset*) {
    he_cpp_custom::Fail("PS1 authored scenes do not build raw model assets");
}

void Ps1RenderManager3D::Dispose() {
    VisitedDrawables = 0;
    FrameOpen = false;
    FrameSubmitted = false;
    FailureMarker = nullptr;
}

void Ps1RenderManager3D::Reject(const char* marker) {
    if (FailureMarker == nullptr) {
        FailureMarker = marker;
    }
}

bool Ps1RenderManager3D::TryBuildLighting() {
    LightingValue = Ps1GteLighting{};
    LightCountValue = 0;
    ::List<::DirectionalLightComponent*>* lights = OwnerCore->get_ObjectManager()->get_DirectionalLights();
    const std::uint32_t reported = lights == nullptr ? 0u : static_cast<std::uint32_t>(lights->get_Count());
    if (reported > Ps1AuthoredLighting::MaxLights) {
        return false;
    }
    Ps1DirectionalLight converted[Ps1AuthoredLighting::MaxLights];
    std::uint32_t count = 0;
    for (std::uint32_t index = 0; index < reported; ++index) {
        ::DirectionalLightComponent* light = lights->get_Item(static_cast<int>(index));
        if (light == nullptr || light->get_Parent() == nullptr) {
            return false;
        }
        // The engine derives a directional light's world direction from its entity's forward axis;
        // reuse that utility rather than reimplementing the convention on this platform.
        const ::float3 direction = ::LightDirectionUtility::GetLightDirection(light);
        const ::float4 color = light->get_Color();
        converted[count].Direction = Ps1Vector3{direction.X.ToSingle(), direction.Y.ToSingle(), direction.Z.ToSingle()};
        converted[count].Color = Ps1Vector3{color.X.ToSingle(), color.Y.ToSingle(), color.Z.ToSingle()};
        converted[count].Intensity = light->get_Intensity();
        ++count;
    }
    // The authored scene supplies no ambient term, so unlit faces stay black rather than being
    // lifted by a value no one authored.
    const Ps1Vector3 ambient{0.0f, 0.0f, 0.0f};
    if (!Ps1AuthoredLighting::TryBuild(CameraTransform, converted, count, ambient, LightingValue)) {
        return false;
    }
    LightCountValue = count;
    return true;
}

void Ps1RenderManager3D::Draw() {
    VisitedDrawables = 0;
    FrameOpen = false;
    FrameSubmitted = false;
    FailureMarker = nullptr;
    if (OwnerCore == nullptr || OwnerCore->get_ObjectManager() == nullptr) {
        Reject("PS1_RENDER_NO_CORE");
        return;
    }
    ::List<::ICamera*>* cameras = OwnerCore->get_ObjectManager()->get_Cameras();
    const int cameraCount = cameras == nullptr ? 0 : cameras->get_Count();
    if (!Renderer.BeginAuthoredFrame(Gpu)) {
        Reject("PS1_RENDER_FRAME_BEGIN_FAILED");
        return;
    }
    FrameOpen = true;
    // ObjectManager keeps this live list sorted by CameraDrawOrder. Each camera gets its
    // own OT segment; overlays cannot be interleaved into an earlier camera's depth buckets.
    for (int cameraIndex = 0; cameraIndex < cameraCount; ++cameraIndex) {
#if defined(PS1_CPU_PROFILE)
        const std::uint64_t cameraSetupStartUs = CpuProfile == nullptr ? 0u : CpuProfile->ReadMicroseconds();
#endif
        ::ICamera* camera = cameras->get_Item(cameraIndex);
        if (camera == nullptr || camera->get_Parent() == nullptr || camera->get_RenderQueue3D() == nullptr) {
            Reject("PS1_RENDER_CAMERA_INCOMPLETE");
            Renderer.CancelAuthoredFrame();
            FrameOpen = false;
            return;
        }
        if (camera->get_RenderTarget() != nullptr) {
            Reject("PS1_RENDER_TARGET_UNSUPPORTED");
            Renderer.CancelAuthoredFrame();
            FrameOpen = false;
            return;
        }
        CameraTransform = TransformOf(camera->get_Parent());
        // The field of view belongs to the authored camera, so one scene frames the same way on every
        // platform. TryBuildPose rejects values outside the range it can project.
        CameraFieldOfViewRadians = camera->get_FieldOfView().ToSingle();
        CameraNearPlane = camera->get_NearPlaneDistance().ToSingle();
        CameraFarPlane = camera->get_FarPlaneDistance().ToSingle();
        if (!Ps1AuthoredProjection::IsFinite(CameraTransform) ||
            !(CameraFieldOfViewRadians > 0.0f && CameraFieldOfViewRadians < 3.1f) ||
            !Ps1AuthoredProjection::ValidDepthRange(CameraNearPlane, CameraFarPlane)) {
            Reject("PS1_RENDER_CAMERA_DEPTH_REJECTED");
            Renderer.CancelAuthoredFrame();
            FrameOpen = false;
            return;
        }
        View = Ps1AuthoredProjection::PrepareCamera(CameraTransform.Orientation, CameraFieldOfViewRadians);
        const ::CameraClearSettings clearSettings = camera->get_ClearSettings();
        ClearColor = clearSettings.ClearColorEnabled
            ? psyqo::Color{{.r = Channel(clearSettings.ClearColor.X.ToSingle()), .g = Channel(clearSettings.ClearColor.Y.ToSingle()), .b = Channel(clearSettings.ClearColor.Z.ToSingle())}}
            : Ps1FrameContext::DefaultClearColor;
        if (!TryBuildLighting()) {
            Reject("PS1_RENDER_LIGHTING_REJECTED");
            Renderer.CancelAuthoredFrame();
            FrameOpen = false;
            return;
        }
        if (!Renderer.BeginAuthoredCamera(clearSettings.ClearColorEnabled, ClearColor, CameraNearPlane, CameraFarPlane)) {
            Reject("PS1_RENDER_CAMERA_CAPACITY_EXCEEDED");
            FrameOpen = false;
            return;
        }
#if defined(PS1_CPU_PROFILE)
        if (CpuProfile != nullptr) {
            const std::uint64_t cameraSetupEndUs = CpuProfile->ReadMicroseconds();
            if (cameraSetupEndUs >= cameraSetupStartUs) CpuProfile->RecordNativeStage(Ps1CpuProfileSink::CameraSetup, cameraSetupEndUs - cameraSetupStartUs);
            else CpuProfile->ClockFault();
        }
        const std::uint64_t meshStartUs = CpuProfile == nullptr ? 0u : CpuProfile->ReadMicroseconds();
#endif
        camera->get_RenderQueue3D()->VisitOrdered(this);
#if defined(PS1_CPU_PROFILE)
        if (CpuProfile != nullptr) {
            const std::uint64_t meshEndUs = CpuProfile->ReadMicroseconds();
            if (meshEndUs >= meshStartUs) CpuProfile->RecordNativeStage(Ps1CpuProfileSink::Mesh3D, meshEndUs - meshStartUs);
            else CpuProfile->ClockFault();
        }
#endif
        if (!FrameOpen) {
            return;
        }
        if (!Render2D.DrawQueue(camera, cameraIndex == cameraCount - 1)) {
            Reject(Render2D.LastFailureMarker() == nullptr ? "PS1_UI_QUEUE_REJECTED" : Render2D.LastFailureMarker());
            Renderer.CancelAuthoredFrame();
            FrameOpen = false;
            return;
        }
    }
    if (cameraCount == 0 && !Render2D.DrawDebugBuildIndicator()) {
        Reject(Render2D.LastFailureMarker());
        Renderer.CancelAuthoredFrame();
        FrameOpen = false;
        return;
    }
    FrameOpen = false;
#if defined(PS1_CPU_PROFILE)
    const std::uint64_t submitStartUs = CpuProfile == nullptr ? 0u : CpuProfile->ReadMicroseconds();
#endif
    if (!Renderer.SubmitAuthoredFrame(Gpu, ClearColor)) {
        Reject("PS1_RENDER_SUBMISSION_FAILED");
        return;
    }
#if defined(PS1_CPU_PROFILE)
    if (CpuProfile != nullptr) {
        const std::uint64_t submitEndUs = CpuProfile->ReadMicroseconds();
        if (submitEndUs >= submitStartUs) CpuProfile->RecordNativeStage(Ps1CpuProfileSink::Submit, submitEndUs - submitStartUs);
        else CpuProfile->ClockFault();
    }
#endif
    FrameSubmitted = true;
}

void Ps1RenderManager3D::Visit(::IDrawable3D* drawable) {
    if (drawable == nullptr || !FrameOpen) {
        return;
    }
    ++VisitedDrawables;
#if defined(PS1_CPU_PROFILE)
    const auto prepareStart = CpuProfile ? CpuProfile->ReadMicroseconds() : 0;
#endif
    Ps1RuntimeModel* model = dynamic_cast<Ps1RuntimeModel*>(drawable->get_Model());
    if (model == nullptr || drawable->get_Parent() == nullptr) {
        he_cpp_custom::Fail("Authored drawable has no PS1 runtime model or parent entity");
    }
    Array<::RuntimeMaterial*>* materials = drawable->get_Materials();
    Ps1RuntimeMaterial* material = materials == nullptr || materials->Length == 0 ? nullptr : dynamic_cast<Ps1RuntimeMaterial*>((*materials)[0]);
    if (material == nullptr) {
        he_cpp_custom::Fail("Authored drawable has no PS1 runtime material");
    }
    const Ps1AuthoredTransform objectTransform = TransformOf(drawable->get_Parent());
    bool visible = false;
    Ps1AuthoredProjection::ObjectView placement{};
    if (!Ps1AuthoredProjection::TryLocateVisible(View, CameraTransform.Position, objectTransform, model->BoundingRadius(),
                                                CameraNearPlane, CameraFarPlane, placement, visible)) {
        Reject("PS1_RENDER_POSE_REJECTED");
        FrameOpen = false;
        Renderer.CancelAuthoredFrame();
        return;
    }
    if (!visible) return;
    Ps1GtePose pose{};
    float basis[3][3];
    if (!Ps1AuthoredProjection::TryBuildVisiblePose(View, placement, objectTransform, model->BoundingRadius(), pose, basis)) {
        Reject("PS1_RENDER_POSE_REJECTED");
        FrameOpen = false;
        Renderer.CancelAuthoredFrame();
        return;
    }
    LastPoseValue = pose;
    const psyqo::Color color{{.r = material->Red(), .g = material->Green(), .b = material->Blue()}};
    const std::int16_t* normals = nullptr;
    const Ps1GteLighting* lighting = nullptr;
    Ps1GteLighting objectLighting{};
    if (material->Lit()) {
        // Model normals stay in local space; the object rotation folds into the light rows instead,
        // which is what the GTE's single normal-colour pass expects.
        normals = model->GteNormals();
        if (normals == nullptr) {
            Reject("PS1_RENDER_LIT_MODEL_HAS_NO_NORMALS");
            FrameOpen = false;
            Renderer.CancelAuthoredFrame();
            return;
        }
        objectLighting = LightingValue;
        if (!Ps1AuthoredLighting::TryLightFromBasis(LightingValue, objectTransform.Scale, basis, objectLighting.LightMatrix)) {
            Reject("PS1_RENDER_LIGHT_MATRIX_REJECTED");
            FrameOpen = false;
            Renderer.CancelAuthoredFrame();
            return;
        }
        lighting = &objectLighting;
    }
    ::RuntimeTexture* primaryTexture = material->ResolvePrimaryTexture();
    auto* texture = dynamic_cast<Ps1RuntimeTexture*>(primaryTexture);
    if (primaryTexture != nullptr && (texture == nullptr || texture->get_IsDisposed())) {
        he_cpp_custom::Fail("PS1 material references an incompatible or disposed texture");
    }
    Ps1MeshTexture sampling{};
    if (texture != nullptr) {
        sampling = Ps1MeshTexture{texture->get_Width(), texture->get_Height(), texture->VramX, texture->VramY,
                                  texture->ClutX, texture->ClutY, texture->PixelsPerWord()};
    }
#if defined(PS1_CPU_PROFILE)
    const auto queueStart = CpuProfile ? CpuProfile->ReadMicroseconds() : 0;
#endif
    if (!Renderer.QueueAuthoredMesh(pose, model->GteVertices(), model->VertexCount(), model->Indices(), model->IndexCount(), color,
                                    material->DoubleSided(), normals, lighting, model->TextureCoordinates(), texture == nullptr ? nullptr : &sampling,
                                    objectTransform.Scale)) {
        Reject("PS1_RENDER_MESH_REJECTED");
        FrameOpen = false;
    }
#if defined(PS1_CPU_PROFILE)
    if (CpuProfile) {
        const auto queueEnd = CpuProfile->ReadMicroseconds();
        if (queueEnd >= queueStart && queueStart >= prepareStart) {
            CpuProfile->RecordNativeStage(Ps1CpuProfileSink::MeshPrepare, queueStart - prepareStart);
            CpuProfile->RecordNativeStage(Ps1CpuProfileSink::MeshQueue, queueEnd - queueStart);
        } else CpuProfile->ClockFault();
    }
#endif
}

void Ps1RenderManager3D::ReleaseMaterial(::RuntimeMaterial* material) {
    if (material == nullptr) {
        return;
    }
    material->Dispose();
    delete material;
}

void Ps1RenderManager3D::ReleaseModel(::RuntimeModel* model) {
    if (model == nullptr) {
        return;
    }
    model->Dispose();
    delete model;
}

}  // namespace helengine::ps1
