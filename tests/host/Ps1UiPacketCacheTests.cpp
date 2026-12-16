#include "platform/ps1/rendering/Ps1FrameContext.hpp"
#include <cstdint>
#include <vector>

using helengine::ps1::Ps1FrameContext;

namespace {
struct Packet {
    std::uint32_t PacketRevision;
    std::uint16_t Bucket;
    bool Texture = true;
    bool Shape = false;
    bool IsTextured() const { return !Shape; }
};

struct Writer {
    std::vector<const Packet*> Written;
    void operator()(psyqo::Prim::TexturedQuad&, const Packet& packet) {
        Written.push_back(&packet);
    }
};

void TestMixedRun() {
    psyqo::GPU gpu;
    Ps1FrameContext frame;
    Packet a{1, 0}, b{1, 0}, c{1, 0}, other{1, 0};
    const Packet* order[]{&a, &b, &c};
    Writer writer;
    assert(!frame.AppendTexturedQuads(order, 3, writer));
    assert(frame.Begin(1));
    assert(!frame.AppendTexturedQuads(order, 0, writer));
    const Packet* gap[]{nullptr};
    assert(!frame.AppendTexturedQuads(gap, 1, writer));
    c.Bucket = 256;
    assert(!frame.AppendTexturedQuads(order, 3, writer));
    c.Bucket = 0;
    assert(frame.AppendTexturedQuads(order, 3, writer) == 3);
    assert((writer.Written == std::vector<const Packet*>{&c, &b, &a}));
    assert(frame.Submit(gpu));
    const auto original = gpu.Calls.back().ExecutionOrder;
    assert(original.size() == 3);
    assert(!frame.AppendTexturedQuads(order, 3, writer));
    assert(!frame.Begin(2));

    // Changing only the middle quad must not interrupt the two cache hits.
    assert(frame.Begin(3));
    assert(frame.BeginCamera(true, {}));
    writer.Written.clear();
    ++b.PacketRevision;
    assert(frame.AppendTexturedQuads(order, 3, writer) == 3);
    assert((writer.Written == std::vector<const Packet*>{&b}));
    assert(frame.UsedPackets() == 4);
    assert(frame.Submit(gpu));
    assert(gpu.Calls.back().ExecutionOrder == original);

    // Same revision with a different source must miss. A bucket change
    // affects the link only. A second camera uses its own ordering table.
    assert(frame.Begin(5));
    assert(frame.BeginCamera(true, {}));
    c.Bucket = 255;
    order[0] = &other;
    writer.Written.clear();
    assert(frame.AppendTexturedQuads(order, 3, writer) == 3);
    assert(frame.BeginCamera(false, {}));
    assert(frame.AppendTexturedQuads(order, 1, writer) == 1);
    assert((writer.Written == std::vector<const Packet*>{&other, &other}));
    assert(frame.Submit(gpu));
    const auto& first = gpu.Calls[gpu.Calls.size() - 2];
    auto* table = static_cast<const psyqo::OrderingTable<512>*>(first.Address);
    assert(table->Buckets.size() == 3 && table->Buckets[0] == 255);
    assert(gpu.Calls.back().ExecutionOrder.size() == 1);
    assert(gpu.Calls.back().ExecutionOrder[0] != original[0]);

    // A mesh triangle occupies the first slot for one parity cycle.
    assert(frame.Begin(7));
    auto* triangle = frame.TryReserveTexturedTriangle();
    assert(triangle && frame.Insert(*triangle, 1));
    writer.Written.clear();
    assert(frame.AppendTexturedQuads(order, 2, writer) == 2);
    assert(writer.Written.empty());
    assert(frame.Submit(gpu));
    assert(frame.Begin(9));
    assert(frame.AppendTexturedQuads(order, 3, writer) == 3);
    assert((writer.Written == std::vector<const Packet*>{&c}));
    assert(frame.GuardsIntact());
    frame.Cancel();
}

void TestBoundaries() {
    psyqo::GPU gpu;
    Ps1FrameContext frame;
    Packet a{3, 0}, shape{0, 0, false, true}, sprite{0, 0}, unbound{0, 0, false};
    const Packet* order[]{&unbound, &a, &shape, &sprite};
    Writer writer;
    for (unsigned seq = 1; seq <= 3; seq += 2) {
        assert(frame.Begin(seq));
        assert(frame.AppendTexturedQuads(order, 4, writer) == 1);
        assert(!frame.AppendTexturedQuads(order, 3, writer));
        assert(frame.TryAppendUiTriangle(0));
        assert(frame.AppendTexturedQuads(order, 2, writer) == 1);
        assert(!frame.AppendTexturedQuads(order, 1, writer));
        assert(frame.UsedPackets() == 4);
        assert(frame.Submit(gpu));
    }
    // Revision zero always writes, even if the same address was just used.
    assert((writer.Written == std::vector<const Packet*>{&sprite, &a, &sprite}));
}

// The authored queue has no per-packet bucket. A triangle can reuse its
// physical slot even in a cancelled frame and must invalidate the old source.
void TestFixedBucketAfterCancel() {
    struct Glyph {
        enum : std::uint16_t { Bucket = 0 };
        std::uint32_t PacketRevision = 4;
        bool Texture = true;
        bool IsTextured() const { return true; }
    };
    Glyph glyph;
    const Glyph* order[]{&glyph};
    unsigned writes = 0;
    auto emit = [&](psyqo::Prim::TexturedQuad&, const Glyph&) { ++writes; };
    Ps1FrameContext frame;
    psyqo::GPU gpu;
    assert(frame.Begin(1));
    assert(frame.AppendTexturedQuads(order, 1, emit) == 1 && writes == 1);
    assert(frame.Submit(gpu));
    assert(frame.Begin(3));
    assert(frame.TryReserveTexturedTriangle());
    frame.Cancel();
    assert(frame.Begin(4));
    assert(frame.AppendTexturedQuads(order, 1, emit) == 1 && writes == 2);
    assert(frame.Submit(gpu));
    assert(frame.Begin(6));
    assert(frame.AppendTexturedQuads(order, 1, emit) == 1 && writes == 2);
    assert(frame.Submit(gpu));
    glyph.PacketRevision = 0;
    assert(frame.Begin(8));
    assert(frame.AppendTexturedQuads(order, 1, emit) == 1 && writes == 3);
    assert(frame.Submit(gpu));
}

void TestCapacity() {
    constexpr unsigned capacity = Ps1FrameContext::TexturedQuadCapacity;
    Packet same{17, 0};
    const Packet* order[capacity + 1]{};
    for (auto& packet : order) packet = &same;
    Ps1FrameContext frame;
    Writer writer;
    assert(frame.Begin(1));
    assert(frame.AppendTexturedQuads(order, capacity + 1, writer) == capacity);
    assert(!frame.AppendTexturedQuads(order, 1, writer));
    assert(!frame.TryAppendTexturedQuad(0));
    assert(frame.UsedPackets() == capacity + 1 && frame.GuardsIntact());
    assert(writer.Written.size() == capacity);
    psyqo::GPU gpu;
    assert(frame.Submit(gpu));
    assert(frame.Begin(3));
    assert(frame.AppendTexturedQuads(order, capacity, writer) == capacity);
    assert(writer.Written.size() == capacity);
    assert(frame.Submit(gpu));
}
}  // namespace

int main() {
    TestMixedRun();
    TestBoundaries();
    TestFixedBucketAfterCancel();
    TestCapacity();
}
