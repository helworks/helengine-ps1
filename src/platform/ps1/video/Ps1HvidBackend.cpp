#include "platform/ps1/video/Ps1HvidBackend.hpp"

#if defined(PS1_HVID) && defined(PS1_SCENE_MODULES)
#include "VideoPlaybackState.hpp"

namespace helengine::ps1 {

Ps1HvidBackend::Ps1HvidBackend(psyqo::GPU& gpu, psyqo::CDRomDevice& device, Ps1SdkDiscSectorReader& reader)
    : Player(gpu, device, reader) {}

Ps1HvidBackend::~Ps1HvidBackend() {
    Player.Close();
    // The PSYQo action stores the address of its receiver until the PAUSE completion callback.
    while (!Player.Idle()) Player.Update();
}

::VideoPlaybackState Ps1HvidBackend::get_State() {
    switch (Player.State) {
        case Ps1HvidPlayer::Status::Ready: return ::VideoPlaybackState::Ready;
        case Ps1HvidPlayer::Status::Playing: return ::VideoPlaybackState::Playing;
        case Ps1HvidPlayer::Status::Paused: return ::VideoPlaybackState::Paused;
        case Ps1HvidPlayer::Status::Stopped: return ::VideoPlaybackState::Stopped;
        case Ps1HvidPlayer::Status::Finished: return ::VideoPlaybackState::Finished;
        case Ps1HvidPlayer::Status::Faulted: return ::VideoPlaybackState::Faulted;
        case Ps1HvidPlayer::Status::Closed: return ::VideoPlaybackState::Closed;
    }
    return ::VideoPlaybackState::Faulted;
}

float Ps1HvidBackend::get_CurrentTime() {
    return Player.State == Ps1HvidPlayer::Status::Closed || Player.Rate == 0
        ? 0.0f : static_cast<float>(Player.Current) / Player.Rate;
}

float Ps1HvidBackend::get_Duration() {
    return Player.State == Ps1HvidPlayer::Status::Closed || Player.Rate == 0
        ? 0.0f : static_cast<float>(Player.Duration) / Player.Rate;
}

HeCppString Ps1HvidBackend::get_Error() {
    return HeCppString(Player.State == Ps1HvidPlayer::Status::Faulted && Player.Error != nullptr ? Player.Error : "");
}

::VideoPlaybackTelemetry* Ps1HvidBackend::get_Telemetry() {
    return &Measurements;
}

void Ps1HvidBackend::Open(HeCppString path) {
    Player.Open(path.c_str());
}

void Ps1HvidBackend::Play() { Player.Play(); }
void Ps1HvidBackend::Pause() { Player.Pause(); }
void Ps1HvidBackend::Resume() { Player.Resume(); }
void Ps1HvidBackend::Stop() { Player.Stop(); }

void Ps1HvidBackend::Seek(float seconds) {
    if (!(seconds >= 0.0f)) seconds = 0.0f;
    const float duration = get_Duration();
    if (seconds > duration) seconds = duration;
    const unsigned sample = seconds >= duration ? Player.Duration
        : static_cast<unsigned>(seconds * Player.Rate);
    Player.Seek(sample);
}

void Ps1HvidBackend::SetLoop(bool loop) { Player.SetLoop(loop); }

void Ps1HvidBackend::SetVolume(float volume) {
    if (!(volume >= 0.0f)) volume = 0.0f;
    if (volume > 1.0f) volume = 1.0f;
    Player.SetVolume(static_cast<unsigned>(volume * 16383.0f + 0.5f));
}

void Ps1HvidBackend::Update() {
    Player.Update();
    Measurements.set_CurrentFrame(Player.HasImage() ? static_cast<int>(Player.Frames) : -1);
    Measurements.set_VideoFramesPerSecond(static_cast<float>(Player.VideoFps));
    Measurements.set_DecodeMilliseconds(static_cast<float>(Player.DecodeUs) / 1000.0f);
    Measurements.set_DmaMilliseconds(static_cast<float>(Player.DmaUs) / 1000.0f);
    Measurements.set_ReadBufferUsed(static_cast<int>(Player.Buffered));
    Measurements.set_ReadBufferCapacity(static_cast<int>(Player.ReadCapacity()));
    Measurements.set_AudioBufferUsed(static_cast<int>(Player.AudioBuffered));
    Measurements.set_AudioBufferCapacity(32256);
    Measurements.set_RamBytes(static_cast<int>(sizeof(*this) + Player.WorkspaceBytes()));
    Measurements.set_VramBytes(320 * 240 * 2);
    Measurements.set_ReadBytesPerSecond(static_cast<float>(Player.BytesPerSecond));
    Measurements.set_DroppedFrames(static_cast<int>(Player.Dropped));
    Measurements.set_AudioUnderruns(static_cast<int>(Player.Underruns));
    Measurements.set_AvDriftMilliseconds(static_cast<float>(Player.DriftMs));
}

bool Ps1HvidBackend::FillPresentationCopy(unsigned* words) const {
    if (!Player.HasImage()) return false;
    Player.FillCopy(words);
    // FillCopy targets the current buffer for immediate presentation. A chained
    // copy executes after flip(), matching PSYQo getNextClear's opposite page.
    words[2] ^= 256u << 16;
    return true;
}

} // namespace helengine::ps1
#endif
