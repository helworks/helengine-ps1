#include "platform/ps1/rendering/Ps1FramePages.hpp"
#include <cassert>
#include <cstdio>

using namespace helengine::ps1;
struct Gpu {
    unsigned waits=0;
    void waitChainIdle() {
        assert(psyqo_allocator_spy::Allocations > psyqo_allocator_spy::Frees);
        ++waits;
    }
};
struct Packet { unsigned word=0; };

int main() {
    using List = Ps1InlineFramePages<Packet, 4, 3, 9>;
    Gpu gpu;
    {
        List a, b;
        assert(a.Begin(gpu) && b.Begin(gpu));
        auto* first = a.Reserve(0);
        first->word=17;
        assert(a.Reserve(3) && a.Capacity()==4 && !a.ExtraBytes());
        assert(!a.Reserve(5) && !a.Reserve(4,1));
        psyqo_allocator_spy::FailAllocation=true;
        assert(!a.Reserve(4) && !a.ExtraBytes());
        psyqo_allocator_spy::FailAllocation=false;
        auto* extra=a.Reserve(4);
        assert(extra);
        extra->word=92;
        const auto page=a.ExtraBytes();
        assert(a.Reserve(5) && a.Reserve(6) && !a.Reserve(7,2*page-1));
        assert(a.Reserve(7,2*page) && a.Reserve(8));
        assert(!a.Reserve(9) && a.Capacity()==9 && a.PeakExtraBytes()==2*page);
        assert(first->word==17 && extra->word==92 && b.Capacity()==4);
        assert(a.Begin(gpu,1) && !gpu.waits);
        assert(a.Reserve(4)==extra && a.Begin(gpu,1) && !gpu.waits);
        assert(a.Reserve(4)==extra && a.Begin(gpu,1) && gpu.waits==1);
        assert(a.Capacity()==7 && a.ExtraBytes()==page && a.PeakExtraBytes()==page*2);
        assert(a.Begin(gpu,0) && gpu.waits==2 && a.Capacity()==4 && !a.ExtraBytes());
        assert(!b.ExtraBytes() && first->word==17);
        assert(b.Reserve(4));
        gpu.waitChainIdle();
    }
    assert(psyqo_allocator_spy::Allocations==psyqo_allocator_spy::Frees);
    std::puts("PS1_INLINE_PAGES_PASS stable=1 dma=1 cap=1 partial=1 oom=1");
}
