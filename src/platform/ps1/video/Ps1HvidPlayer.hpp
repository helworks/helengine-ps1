#pragma once

#include "platform/ps1/modules/Ps1SdkDiscSectorReader.hpp"
#include "platform/ps1/video/Ps1HvidAudio.hpp"
#include "platform/ps1/video/Ps1HvidDisc.hpp"
#include "platform/ps1/video/Ps1HvidVideo.hpp"

namespace helengine::ps1 {

/// Drives a single HVID stream on the main thread. The device and ISO reader must outlive the player.
class Ps1HvidPlayer final {
public:
    enum class Status { Closed, Ready, Playing, Paused, Stopped, Finished, Faulted };
    Ps1HvidPlayer(psyqo::GPU& gpu, psyqo::CDRomDevice& device, Ps1SdkDiscSectorReader& reader);
    bool Open(const char* isoName);
    void Play();
    void Pause();
    void Resume();
    void Stop();
    void Close();
    void Seek(unsigned sample);
    void SetLoop(bool loop) { Loop = loop; }
    void SetVolume(unsigned gain);
    void Update();
    void Present();
    bool HasImage() const { return Image; }
    void FillCopy(unsigned* words) const;
    bool Idle() const { return Disc.Closed() && !Finding; }
    unsigned WorkspaceBytes() const { return Video.WorkspaceBytes() + Disc.WorkspaceBytes() + (Queue ? Capacity * MaxPacket : 0); }
    unsigned ReadCapacity() const { return Disc.WorkspaceBytes(); }

    Status State = Status::Closed;
    const char* Error = nullptr;
    unsigned Rate = 22050, Current = 0, Duration = 0, Frames = 0, Dropped = 0, Underruns = 0;
    unsigned DecodeUs = 0, DmaUs = 0, Buffered = 0, AudioBuffered = 0, BytesPerSecond = 0;
    unsigned VideoFps = 0, Width = 0, Height = 0, Loops = 0, Displayed = 0;
    int DriftMs = 0;

private:
    // The PS1 profile caps a packet at ten data sectors. Queue audio ahead while keeping video compressed.
    static constexpr unsigned Sector = 2048, Capacity = 5, MaxPacket = 10 * Sector;
    struct Packet {
        unsigned Magic, Number, Pts, AudioStart, AudioBytes, VideoBytes, Length, Crc;
        unsigned char Payload[MaxPacket - 32];
    };
    static_assert(sizeof(Packet) == MaxPacket);
    enum class Phase { Inactive, Locate, Header, Index, Stream };
    bool Header();
    void ReadIndex();
    bool ReadPacket();
    void Show();
    void Fail(const char* message);
    void ResetQueue();
    void StartStream(unsigned offset, unsigned frame);
    unsigned Pts(unsigned frame) const;
    unsigned Crc(unsigned seed, const void* data, unsigned size) const;
    psyqo::GPU& Gpu;
    Ps1SdkDiscSectorReader& Reader;
    Ps1HvidDisc Disc;
    Ps1HvidAudio Audio;
    Ps1HvidVideo Video;
    Ps1DiscFileRange File{};
    Phase Stage = Phase::Inactive;
    char Name[16]{};
    bool Loop = false, Finding = false, Image = false, Running = false, Partial = false, AudioOpen = false;
    unsigned Gain = 0x3000, Head = 0, Count = 0, Next = 0, Offset = 0, Total = 0;
    unsigned Num = 0, Den = 0, Limit = 0, Index = 0, IndexCrc = 0, IndexPos = 0;
    unsigned IndexHash = 0, SeekOffset = 0, Target = 0, Base = 0;
    unsigned Window = 0, WindowBytes = 0, WindowFrames = 0, LastUnderrun = 0;
    unsigned Table[4][256]{};
    unsigned Scratch[Sector / 4]{};
    Packet* Queue = nullptr;
};

} // namespace helengine::ps1
