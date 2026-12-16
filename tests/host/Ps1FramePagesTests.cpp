#include "platform/ps1/rendering/Ps1FrameContext.hpp"
#include <cstdio>

using namespace helengine::ps1;

// A page containing retained text owns non-trivial objects. Their destructors must run exactly once.
struct Tracked {
    static inline int live = 0;
    Tracked() { ++live; }
    ~Tracked() { --live; }
};

int main() {
    {
        unsigned bytes = 0;
        Ps1FramePages<Tracked, 1, 8> labels;
        assert(!labels.Ensure(1, bytes, 1024));
        assert(labels.Ensure(0, bytes, 1024));
        const auto cost = bytes;
        assert(!labels.Ensure(1, bytes, cost - 1));
        assert(labels.Ensure(1, bytes, cost));
        assert(Tracked::live == 2 && bytes == 2 * cost);
        labels.Trim(1, bytes);
        assert(Tracked::live == 1 && bytes == cost);
    }
    assert(!Tracked::live);
    psyqo::GPU gpu;
    Ps1FrameContext frame;
    Ps1PacketOverflowBudget overflow;
    Ps1FrameProfile profile;
    profile.IdleSubmissions = 1;
    profile.Flat = 33;
    profile.Gouraud = 0;
    profile.Textured = 2;
    profile.Ui = 1;
    profile.Cameras = 2;
    assert(frame.Configure(gpu, profile));
    assert(frame.Begin(1, 376, &overflow) && frame.ReservedBytes() == 0);
    assert(!frame.Configure(gpu, profile));
    assert(frame.BeginCamera(true, {}));
    psyqo_allocator_spy::FailAllocation = true;
    assert(!frame.BeginCamera(true, {}));
    assert(!frame.TryReserveTriangle() && !frame.TryAppendTexturedQuad(0));
    assert(frame.ReservedBytes() == 0 && frame.UsedBytes() == 0);
    psyqo_allocator_spy::FailAllocation = false;
    auto* first = frame.TryReserveTriangle();
    assert(first);
    const unsigned page = frame.ReservedBytes();
    for (unsigned i = 1; i < 33; ++i) {
        auto* other = frame.TryReserveTriangle();
        assert(other && frame.Insert(*other, 2));
    }
    assert(frame.Insert(*first, 0) && !frame.Insert(*first, 0));
    assert(!frame.TryReserveTriangle() && !frame.TryReserveGouraud());
    assert(frame.BeginCamera(true, {}) && !frame.BeginCamera(true, {}));
    assert(frame.TryAppendUiTriangle(1) && !frame.TryAppendUiTriangle(1));
    assert(frame.TryAppendTexturedQuad(1) && frame.TryAppendTexturedQuad(1));
    assert(!frame.TryAppendTexturedQuad(1));
    assert(frame.Submit(gpu));
    const unsigned peak = frame.ReservedBytes();
    assert(peak > 2 * page && frame.CameraSlots() == 2);
    assert(frame.ReclaimCompletedPackets(gpu) && !gpu.Waits);
    for (unsigned seq : {3u, 5u}) {
        assert(frame.Begin(seq));
        assert(frame.TryReserveTriangle() == first && frame.Insert(*first, 0));
        assert(frame.Submit(gpu));
        gpu.OnWait = [&] { assert(frame.ReservedBytes() == peak); };
        assert(frame.ReclaimCompletedPackets(gpu));
        assert(frame.ReclaimCompletedPackets(gpu));
        assert(gpu.Waits == (seq == 5 ? 1u : 0u));
    }
    assert(frame.ReservedBytes() == page && frame.CameraSlots() == 1);
    gpu.OnWait = [&] { assert(frame.ReservedBytes() == page); };
    profile.LimitBytes = page - 1;
    assert(frame.Configure(gpu, profile) && !frame.ReservedBytes() && gpu.Waits == 2);
    gpu.OnWait = {};
    assert(frame.Begin(7) && !frame.TryReserveTriangle());
    frame.Cancel();
    profile.Cameras = 0;
    assert(!frame.Configure(gpu, profile));
    profile.Cameras = 1;
    profile.LimitBytes = page;
    profile.Flat = 1024;
    assert(frame.Configure(gpu, profile) && frame.Begin(8, 1, &overflow));
    assert(frame.TryReserveTriangle() && !frame.TryReserveTriangle() && !overflow.Bytes());
    frame.Cancel();
    assert(psyqo_allocator_spy::Allocations == psyqo_allocator_spy::Frees);
    std::puts("PS1_DYNAMIC_PAGES_PASS stable=1 limits=1 trim=1 live_resize=1 dma=1 oom=1");
}
