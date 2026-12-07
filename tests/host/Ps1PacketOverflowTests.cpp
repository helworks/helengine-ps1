
#include "platform/ps1/rendering/Ps1FrameContext.hpp"
#include "platform/ps1/rendering/Ps1DepthBucket.hpp"
#include <cstdio>
#include <vector>
using namespace helengine::ps1;
int main() {
    static_assert(sizeof(Ps1FrameContext::TriangleFragment)==20);
    static_assert(sizeof(Ps1FrameContext::GouraudFragment)==28);
    // An explicit opt-in is required: diagnostics and base budgets still fail at their bounds.
    Ps1FrameContext diagnostic; assert(diagnostic.Begin(1));
    for(unsigned i=0;i<64;++i) assert(diagnostic.TryReserveGouraud());
    assert(!diagnostic.TryReserveGouraud());
    for(unsigned i=0;i<376;++i) assert(diagnostic.TryReserveTriangle());
    assert(!diagnostic.TryReserveTriangle()); diagnostic.Cancel();
    Ps1PacketOverflowBudget budget; psyqo::GPU gpu; Ps1FrameContext f;
    // Failed heap allocation must restore the shared budget and permit a later retry.
    Ps1PacketOverflow<Ps1FrameContext::TriangleFragment> oom;
    psyqo_allocator_spy::FailAllocation=true;
    assert(!oom.Reserve(budget) && budget.Bytes()==0);
    psyqo_allocator_spy::FailAllocation=false;
    assert(oom.Reserve(budget)); oom.Release(); assert(budget.Bytes()==0);
    assert(f.Begin(1,376,&budget)); assert(f.BeginCamera(true,{}));
    std::vector<const void*> expected; std::vector<int> buckets;
    for(unsigned i=0;i<3817;++i) {
        auto* p=f.TryReserveGouraud(); assert(p);
        if(i==64) assert(!f.Insert(*(p+1),4)); // unreserved storage
        auto bucket=static_cast<std::uint16_t>(i%256);
        assert(f.Insert(*p,bucket)); assert(!f.Insert(*p,bucket));
        expected.push_back(p); buckets.push_back(Ps1DepthBucket::ToCombinedSceneBucket(bucket));
    }
    for(unsigned i=0;i<1673;++i) {
        auto* p=f.TryReserveTriangle(); assert(p); auto bucket=static_cast<std::uint16_t>((i*17)%256);
        assert(!f.Insert(*p,256)); assert(f.Insert(*p,bucket)); assert(!f.Insert(*p,bucket));
        expected.push_back(p); buckets.push_back(Ps1DepthBucket::ToCombinedSceneBucket(bucket));
    }
    Ps1FrameContext::GouraudFragment foreign; assert(!f.Insert(foreign,1));
    // UI capacity is independent of the 3D overflow budget.
    for(unsigned i=0;i<256;++i) assert(f.TryAppendUiTriangle(0));
    assert(!f.TryAppendUiTriangle(0));
    for(unsigned i=0;i<Ps1FramePacketLimits::UiSpriteCapacity;++i) assert(f.TryAppendTexturedQuad(0));
    assert(!f.TryAppendTexturedQuad(0));
    const unsigned charged=f.OverflowBytes(); assert(charged==budget.Bytes());
    assert(charged < Ps1PacketOverflowBudget::LimitBytes && charged>140000);
    assert(!f.ReclaimCompletedPackets(gpu)); assert(gpu.Waits==0 && budget.Bytes()==charged);
    assert(f.Submit(gpu)); assert(gpu.Calls.size()==2);
    auto* table=static_cast<const psyqo::OrderingTable<512>*>(gpu.Calls.back().Address);
    assert(table->Packets.size()==3817+1673+256+Ps1FramePacketLimits::UiSpriteCapacity);
    for(unsigned i=0;i<expected.size();++i) {
        if(table->Insertions[i]!=expected[i] || table->Buckets[i]!=buckets[i]) std::fprintf(stderr,"OT_MISMATCH i=%u ptr=%p expected=%p bucket=%d expected=%d\n",i,table->Insertions[i],expected[i],table->Buckets[i],buckets[i]);
        assert(table->Insertions[i]==expected[i]); assert(table->Buckets[i]==buckets[i]);
    }
    // No early reuse/free, including after the normal parity distance has elapsed.
    assert(!f.Begin(2,376,&budget)); assert(!f.Begin(3,376,&budget));
    gpu.OnWait=[&]{assert(budget.Bytes()==charged); assert(table->Insertions[0]==expected[0]);};
    assert(f.ReclaimCompletedPackets(gpu)); assert(gpu.Waits==1 && budget.Bytes()==0);
    gpu.OnWait={}; assert(f.ReclaimCompletedPackets(gpu)); assert(gpu.Waits==1);
    assert(f.Begin(3,376,&budget));
    // Shared cap includes both typed pools and allocator overhead; exhaustion is explicit.
    unsigned count=0; while(f.TryReserveGouraud()) ++count;
    assert(count>3817 && count<65535); const unsigned atLimit=budget.Bytes();
    assert(!f.TryReserveGouraud() && budget.Bytes()==atLimit);
    Ps1FrameContext other; assert(other.Begin(1,376,&budget));
    for(unsigned i=0;i<64;++i) assert(other.TryReserveGouraud());
    assert(!other.TryReserveGouraud() && budget.Bytes()==atLimit);
    other.Cancel(); assert(budget.Bytes()==atLimit);
    for(unsigned i=0;i<376;++i) assert(f.TryReserveTriangle());
    assert(f.TryReserveTriangle()); assert(budget.Bytes()>atLimit);
    while(f.TryReserveTriangle()) {}
    assert(budget.Bytes()<=Ps1PacketOverflowBudget::LimitBytes && !f.TryReserveGouraud());
    f.Cancel(); assert(budget.Bytes()==0 && f.OverflowBytes()==0);
    // Cancellation never queues the partial frame; a scene switch starts with the entire budget free.
    assert(f.Begin(4,376,&budget)); for(unsigned i=0;i<65;++i) assert(f.TryReserveGouraud());
    assert(f.GuardsIntact());
    auto* extra=f.TryReserveGouraud(); assert(extra);
    using Pool=Ps1PacketOverflow<Ps1FrameContext::GouraudFragment>;
    auto* chunk=reinterpret_cast<Pool::Chunk*>(reinterpret_cast<char*>(extra-1)-offsetof(Pool::Chunk,Packets));
    const auto guard=chunk->GuardAfter; chunk->GuardAfter=0;
    assert(!f.GuardsIntact()); chunk->GuardAfter=guard;
    f.Cancel(); assert(budget.Bytes()==0 && f.GuardsIntact());
    assert(psyqo_allocator_spy::Allocations==psyqo_allocator_spy::Frees);
    std::printf("PS1_PACKET_OVERFLOW_PASS gallery=5490 stable_ot=5490 ui=768 fence=1 cancel=2 shared_cap=%u gallery_charge=%u\n",Ps1PacketOverflowBudget::LimitBytes,charged);
}
