// Exercise the shipping player with the same PSYQo startup, profiler and disc layout as the platform.
#include "platform/ps1/Ps1Video.hpp"
#include "platform/ps1/profiling/Ps1CpuProfileWindow.hpp"
#include "platform/ps1/video/Ps1HvidPlayer.hpp"
#include "common/syscalls/syscalls.h"
#include "psyqo/application.hh"
#include "psyqo/scene.hh"
#include "psyqo/alloc.h"

// Probe-only counters. The shipping allocator and the SDK remain unchanged.
static unsigned AllocationCalls = 0;
static int LiveAllocations = 0;
extern "C" void* __real_libc_malloc(size_t);
extern "C" void __real_libc_free(void*);
extern "C" void* __real_libc_realloc(void*, size_t);
extern "C" void* __wrap_libc_malloc(size_t size) {
    ++AllocationCalls;
    void* result = __real_libc_malloc(size);
    if (result) ++LiveAllocations;
    return result;
}
extern "C" void __wrap_libc_free(void* pointer) {
    if (pointer) --LiveAllocations;
    __real_libc_free(pointer);
}
extern "C" void* __wrap_libc_realloc(void* pointer, size_t size) {
    ++AllocationCalls;
    void* result = __real_libc_realloc(pointer, size);
    if (!pointer && result) ++LiveAllocations;
    return result;
}

namespace {
using namespace helengine::ps1;
using State = Ps1HvidPlayer::Status;
class ProbeScene final : public psyqo::Scene {
    psyqo::CDRomDevice Device;
    Ps1SdkDiscSectorReader Reader{Device};
    Ps1HvidPlayer* Player = nullptr;
    Ps1CpuProfileWindow Profile;
    unsigned Sequence = 0, Test = 0, At = 0, Started = 0, Samples = 0, LastDisplayed = 0;
    unsigned SumDecode = 0, SumDma = 0, MaxDrift = 0, Measured = 0;
    bool Done = false;
    unsigned AtFirstPicture = 0;
    int BeforeOpen = 0;

    void start(StartReason) override {
        Device.prepare();
        Player = new Ps1HvidPlayer(gpu(), Device, Reader);
        BeforeOpen = LiveAllocations;
        ramsyscall_printf("HVID_INIT player=%u heap=%p\n", sizeof(*Player), psyqo_heap_end());
        Player->Open("TEST.HVD");
        Player->SetLoop(true);
        Player->Play();
    }

    void frame() override {
        if (Done) return;
        auto& p = *Player;
        gpu().clear();
        ++Sequence;
        Profile.BeginFrame(Sequence, gpu().getFrameCount(), 1);
        p.Update();
        p.Present();
        if (p.State == State::Faulted) { Done = true; return; }
        if (p.Displayed != LastDisplayed) {
            if (!Started) {
                Started = gpu().getFrameCount();
                AtFirstPicture = AllocationCalls;
            }
            LastDisplayed = p.Displayed;
            ++Measured;
            SumDecode += p.DecodeUs;
            SumDma += p.DmaUs;
            const unsigned drift = p.DriftMs < 0 ? -p.DriftMs : p.DriftMs;
            if (drift > MaxDrift) MaxDrift = drift;
            Profile.AddStage(1, p.DecodeUs);
            Profile.AddStage(2, p.DmaUs);
        }
        Profile.EndFrame(Sequence, gpu().getFrameCount());
        if (Profile.IsReportReady()) {
            auto report = Profile.GetReport();
            ramsyscall_printf("HE_CPU_WINDOW_END frames=%u vblanks=%u stages=%u\n",
                              report.FrameCount, report.LastVblank - report.FirstVblank, report.StageCount);
            Profile.ClearReport();
        }
        if (Sequence % 60 == 0)
            ramsyscall_printf("HVID_STAT tick=%u vbl=%u frame=%u sample=%u fps=%u decode=%u dma=%u cd=%u spu=%u Bps=%u dropped=%u underruns=%u drift=%d\n",
                Sequence, gpu().getFrameCount(), p.Frames, p.Current, p.VideoFps, p.DecodeUs, p.DmaUs,
                p.Buffered, p.AudioBuffered, p.BytesPerSecond, p.Dropped, p.Underruns, p.DriftMs);
        if (Test == 0 && p.Loops) {
            ramsyscall_printf("HVID_ALLOC duringPlayback=%u live=%d baseline=%d\n",
                              AllocationCalls - AtFirstPicture, LiveAllocations, BeforeOpen);
            if (AllocationCalls != AtFirstPicture) {
                ramsyscall_printf("HVID_ERROR playback allocation\n"); Done = true; return;
            }
            ramsyscall_printf("HVID_LOOP displayed=%u dropped=%u underruns=%u vblanks=%u avgDecodeUs=%u avgDmaUs=%u maxDriftMs=%u\n",
                Measured, p.Dropped, p.Underruns, gpu().getFrameCount() - Started, SumDecode / Measured, SumDma / Measured, MaxDrift);
            Test = 1;
        } else if (Test == 1 && p.Current >= p.Rate && p.HasImage()) {
            p.Pause();
            Samples = p.Current;
            At = Sequence;
            Test = 2;
        } else if (Test == 2 && Sequence - At >= 18) {
            if (p.Current != Samples) { ramsyscall_printf("HVID_ERROR pause\n"); Done = true; return; }
            p.Resume();
            p.SetVolume(0x2400);
            p.Seek(p.Duration / 2);
            Test = 3;
        } else if (Test == 3 && p.HasImage() && p.Current >= p.Duration / 2 + p.Rate / 2) {
            ramsyscall_printf("HVID_SEEK sample=%u frame=%u\n", p.Current, p.Frames);
            p.Stop();
            Test = 4;
        } else if (Test == 4 && p.Idle()) {
            ramsyscall_printf("HVID_STOP heap=%p\n", psyqo_heap_end());
            p.Open("TEST.HVD");
            p.SetLoop(false);
            p.Play();
            Test = 5;
        } else if (Test == 5 && p.HasImage() && p.Current >= p.Rate / 2) {
            p.Seek(p.Duration - p.Rate);
            Test = 6;
        } else if (Test == 6 && p.State == State::Finished && p.Idle()) {
            ramsyscall_printf("HVID_RELEASE live=%d baseline=%d\n", LiveAllocations, BeforeOpen);
            if (LiveAllocations != BeforeOpen) {
                ramsyscall_printf("HVID_ERROR unbalanced allocations\n"); Done = true; return;
            }
            ramsyscall_printf("HVID_DONE sample=%u duration=%u heap=%p\n", p.Current, p.Duration, psyqo_heap_end());
            Done = true;
        }
    }
};
ProbeScene Scene;
class Probe final : public psyqo::Application {
    void prepare() override { Ps1Video::Initialize(gpu()); }
    void createScene() override { pushScene(&Scene); }
};
Probe Application;
}

int main() { return Application.run(); }
