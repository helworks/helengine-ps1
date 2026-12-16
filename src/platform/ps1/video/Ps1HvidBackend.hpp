#pragma once

#if defined(PS1_HVID) && defined(PS1_SCENE_MODULES)
#include "IVideoBackend.hpp"
#include "VideoPlaybackTelemetry.hpp"
#include "platform/ps1/video/Ps1HvidPlayer.hpp"

namespace helengine::ps1 {

/** Adapts the permanent PS1 HVID player to Core's borrowed single-stream video service. */
class Ps1HvidBackend final : public ::IVideoBackend {
public:
    /** Shares the native scene's GPU, CD device and exclusive content-disc arbiter. */
    Ps1HvidBackend(psyqo::GPU& gpu, psyqo::CDRomDevice& device, Ps1SdkDiscSectorReader& reader);
    /** Closes native decoding and streaming after Core releases its borrowed backend reference. */
    ~Ps1HvidBackend() override;

    /** Returns the current native lifecycle without inventing completion on an explicit stop. */
    ::VideoPlaybackState get_State() override;
    /** Converts the native audio sample clock to seconds. */
    float get_CurrentTime() override;
    /** Converts the opened stream's sample duration to seconds. */
    float get_Duration() override;
    /** Returns the native diagnostic only while the stream is faulted. */
    HeCppString get_Error() override;
    /** Returns one stable backend-owned live telemetry object. */
    ::VideoPlaybackTelemetry* get_Telemetry() override;
    /** Opens the supplied ISO9660 HVD or LOW filename, preserving native loop and volume settings. */
    void Open(HeCppString path) override;
    /** Starts or rewinds playback according to the native lifecycle. */
    void Play() override;
    /** Pauses the audio clock and retains the decoded image. */
    void Pause() override;
    /** Resumes the retained audio clock. */
    void Resume() override;
    /** Rewinds and begins asynchronous disc release; Update continues servicing that release. */
    void Stop() override;
    /** Clamps seconds to the stream duration and seeks on its sample clock. */
    void Seek(float seconds) override;
    /** Enables native end-of-stream looping. */
    void SetLoop(bool loop) override;
    /** Clamps unit-range volume and maps it to the SPU's 14-bit linear scale. */
    void SetVolume(float volume) override;
    /** Services native streaming even after Stop and refreshes backend-owned telemetry. */
    void Update() override;
    /** Writes one deferred VRAM copy into the renderer's parity-owned four-word fragment. */
    bool FillPresentationCopy(unsigned* words) const;

private:
    /** Native player remains resident while module scene scripts come and go. */
    Ps1HvidPlayer Player;
    /** Stable metrics returned by the interface's borrowed telemetry property. */
    ::VideoPlaybackTelemetry Measurements;
};

} // namespace helengine::ps1
#endif
