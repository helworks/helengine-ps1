#include "platform/ps1/modules/Ps1StreamPages.hpp"
#include <algorithm>
#include <array>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>

using Pages = helengine::ps1::Ps1StreamPages;
using Result = Pages::Result;
using Byte = std::uint8_t;
using Data = std::vector<Byte>;
constexpr auto Size = Pages::PageBytes;
static_assert(sizeof(Pages) <= 48);

struct Fragmented {
    const Data& Bytes;
    unsigned Ready = 0, ReadBytes = 0;
    bool Error = false;
    bool Failed() const { return Error; }
    unsigned Available() const { return Ready - ReadBytes; }
    bool Read(void* out, unsigned n) {
        assert(n && n <= Available() && ReadBytes+n <= Bytes.size());
        std::memcpy(out, Bytes.data()+ReadBytes, n);
        ReadBytes += n;
        return true;
    }
};

struct Sample {
    Data Wire, Source;
    unsigned Digest = 0, Count = 0;
    void Add(const Data& raw, const Data& packed) {
        const auto sum = Pages::Checksum(raw.data(), unsigned(raw.size()), ++Count);
        Pages::Header h{std::uint16_t(packed.size()), std::uint16_t(raw.size()), sum};
        const auto* p = reinterpret_cast<const Byte*>(&h);
        Wire.insert(Wire.end(), p, p+sizeof(h));
        Wire.insert(Wire.end(), packed.begin(), packed.end());
        Source.insert(Source.end(), raw.begin(), raw.end());
        Digest = Digest * 33u + sum;
    }
};

int main() {
    Data raw(Size), runs;
    for (unsigned i=0; i<Size; ++i) raw[i] = Byte(i*23u);
    for (unsigned i=0; i<Size/128; ++i) {
        runs.push_back(255);
        runs.push_back(67);
    }
    Sample sample;
    sample.Add(raw, raw);
    sample.Add(Data(Size, 67), runs);
    sample.Add({3,3,3,3}, {131,3});
    Data output(sample.Source.size()+8, 0xcd);
    std::array<Byte, Size> scratch{};
    Pages reader;
    assert(!reader.Begin(0,4,0) && !reader.Begin(10,0,0) && !reader.Begin(14,5,0));
    assert(!reader.Begin(13,4,0) && !reader.Begin(8,4,0));
    auto check = [&](const Data& wire, unsigned digest, unsigned step, bool valid) {
        assert(reader.Begin(unsigned(wire.size()), unsigned(sample.Source.size()), digest));
        Fragmented f{wire};
        std::fill(output.begin(), output.end(), 0xcd);
        Result state = Result::Pending;
        for (unsigned i=0; i<wire.size()+10; ++i) {
            f.Ready = std::min(f.Ready+step, unsigned(wire.size()));
            state = reader.Poll(f, output.data(), scratch.data());
            if (state == Result::Complete || state == Result::Invalid) break;
        }
        assert(state == (valid ? Result::Complete : Result::Invalid));
        assert(reader.Poll(f, output.data(), scratch.data()) == state);
        assert(std::all_of(output.end()-8, output.end(), [](auto v){ return v==0xcd; }));
        if (valid) {
            assert(f.ReadBytes == wire.size() && reader.Checksum() == sample.Digest);
            assert(reader.PageCount() == 3 && reader.PackedCount() == 2);
            assert(reader.OutputBytes() == sample.Source.size());
            assert(std::equal(sample.Source.begin(), sample.Source.end(), output.begin()));
        }
    };
    for (auto step : {1u,2u,7u,8u,33u,2048u,8191u,8200u,16384u}) check(sample.Wire,sample.Digest,step,true);
    for (auto index : {0u,1u,2u,3u,4u,12u,Size+8u,Size+16u,unsigned(sample.Wire.size()-1)}) {
        auto corrupted = sample.Wire;
        corrupted[index] ^= 1;
        check(corrupted,sample.Digest,257,false);
    }
    auto truncated = sample.Wire;
    truncated.pop_back();
    check(truncated,sample.Digest,8,false);
    auto extra = sample.Wire;
    extra.push_back(1);
    check(extra,sample.Digest,512,false);
    check(sample.Wire,sample.Digest+1,2048,false);
    Fragmented f{sample.Wire,8};
    assert(reader.Begin(unsigned(sample.Wire.size()),unsigned(sample.Source.size()),sample.Digest));
    assert(reader.Poll(f,output.data(),scratch.data())==Result::Pending && f.ReadBytes==8);
    f.Error = true;
    assert(reader.Poll(f,output.data(),scratch.data())==Result::Invalid);
    const Byte token[]{129,0x25,0xa6};
    assert(Pages::Expand<2>(token,3,output.data()+1,4,128));
    assert(output[1]==0x25 && output[2]==0xa6 && output[3]==0x25 && output[4]==0xa6);
    assert(!Pages::Expand<2>(token,2,output.data()+1,4,128));
    assert(!Pages::Expand<1>(runs.data(),unsigned(runs.size()),scratch.data(),Size,32));
    const unsigned length = unsigned(sample.Source.size());
    assert(!reader.BeginDirect(0, length, 0));
    assert(!reader.BeginDirect(length-1, length, 0));
    assert(!reader.BeginDirect(length, length-1, 0));
    Fragmented direct{sample.Source};
    assert(reader.BeginDirect(length, length, sample.Digest));
    for (unsigned i=0; i<length; ++i) {
        direct.Ready = i;
        const auto rc = reader.PollDirect(direct,sample.Source.data());
        assert(rc == (i && i % Size == 0 ? Result::Page : Result::Pending));
        assert(!direct.ReadBytes);
    }
    direct.Ready=length;
    assert(reader.PollDirect(direct,sample.Source.data())==Result::Complete);
    assert(reader.OutputBytes()==length && reader.PageCount()==3 && !reader.PackedCount());
    assert(reader.Checksum()==sample.Digest && !direct.ReadBytes);
    assert(reader.BeginDirect(4,4,0));
    assert(reader.PollDirect(direct,sample.Source.data())==Result::Invalid);
    assert(reader.BeginDirect(length,length,sample.Digest+1));
    assert(reader.PollDirect(direct,sample.Source.data())==Result::Page);
    assert(reader.PollDirect(direct,sample.Source.data())==Result::Page);
    assert(reader.PollDirect(direct,sample.Source.data())==Result::Invalid);
    assert(reader.BeginDirect(length,length,sample.Digest));
    assert(reader.Poll(direct,output.data(),scratch.data())==Result::Invalid);
    assert(reader.BeginDirect(length,length,sample.Digest));
    direct.Error=true;
    assert(reader.PollDirect(direct,sample.Source.data())==Result::Invalid);
    assert(reader.Begin(12,4,0));
    assert(reader.PollDirect(direct,sample.Source.data())==Result::Invalid);
    std::puts("STREAM_PAGES_OK split=9 corrupt=12 io=1 direct=1");
}
