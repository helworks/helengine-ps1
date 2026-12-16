#include "platform/ps1/animation/Ps1Delta16.hpp"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <vector>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

using helengine::ps1::Ps1Delta16;
using I = std::int16_t;
using U = std::uint8_t;

static void TestRows() {
    // Eight channels. Exercise -128 and +127, signed literals, a repeated
    // row, a raw escape and an odd address for the start of the track.
    const U bytes[] = {0xaa, 0,0, 0,0, 1,0, 2,0, 3,0, 4,0, 5,0, 6,0,
                       11,0, 0x84, 128,127, 0,128, 255,2,3,4, 255,127,
                       0,0, 255,255, 1,0, 2,0, 3,0, 4,0, 5,0, 6,0, 7,0, 8,0, 0,0,0};
    const I second[] = {-128,127,-32768,1,5,7,9,32767};
    I scratch[18]{};
    scratch[0]=91; scratch[17]=-45;
    Ps1Delta16 reader;
    const I *a, *b;
    assert(!reader.Read(0,false,a,b));
    assert(!reader.Open(bytes+1,sizeof(bytes)-1,8,4,scratch+1,15));
    assert(!reader.Open(bytes+1,sizeof(bytes)-1,0,4,scratch+1,16));
    assert(!reader.Open(nullptr,0,8,4,scratch+1,16));
    assert(!reader.Open(bytes,16,8,0,scratch,16));
    assert(!reader.Open(bytes,16,8,1,nullptr,16));
    assert(!reader.Open(bytes,16,Ps1Delta16::MaxWords+1,1,scratch,16));
    assert(reader.Open(bytes+1,sizeof(bytes)-1,8,4,scratch+1,16));
    assert(reader.FirstUnread()==bytes+17);
    assert(reader.Read(0,true,a,b) && a[7]==6 && std::memcmp(b,second,sizeof(second))==0);
    assert(reader.FirstUnread()==bytes+30);
    assert(reader.Read(0,true,a,b) && a[0]==0 && b[0]==-128);
    assert(reader.Read(1,true,a,b) && std::memcmp(a,b,sizeof(second))==0);
    assert(reader.Read(3,false,a,b) && a==b && a[0]==1 && a[7]==8);
    assert(!reader.Read(3,true,a,b) && !a && !b);
    assert(!reader.Read(0,false,a,b));
    assert(!reader.Read(0xffffffffu,true,a,b));
    assert(reader.Open(bytes+1,sizeof(bytes)-1,8,4,scratch+1,16));
    assert(reader.Read(2,true,a,b) && a[7]==32767 && b[7]==8);
    reader.Close();
    assert(!reader.FirstUnread());
    assert(!reader.Read(1,false,a,b));
    assert(scratch[0]==91 && scratch[17]==-45);

    for(unsigned n=0;n<sizeof(bytes)-4;++n) {
        if(reader.Open(bytes+1,n,8,4,scratch,16)) {
            assert(!reader.Read(3,false,a,b));
            assert(!reader.Read(0,false,a,b));
        }
    }
    // Truncated literals, bits beyond the last channel, invalid tails.
    for(auto invalid : std::vector<std::vector<U>>{
            {0,0, 2,0, 1,127}, {0,0, 2,0, 2,127}, {0,0, 255,255,1},
            {0,0, 0,0,1}, {0,0,0,0,0,0,0,0}, {0,0, 3,0,0,0,0},
            {0,0, 1,0xc0,0},               // no second old sample
            {0,0, 1,0x40,17},              // invalid bit width
            {0,0, 1,0x40,0x20},            // no preceding group to predict from
            {0,0, 1,0x40,0x40},            // unassigned flag
            {0,0, 2,0x40,1,0x80},          // nonzero high padding bit
            {0,0, 1,0x40,16},              // truncated bit group
            {0,0, 0,0x40}, {0,0, 1,0x80,0}}) {
        assert(reader.Open(invalid.data(),unsigned(invalid.size()),1,2,scratch,16));
        assert(!reader.Read(1,false,a,b));
    }
    // Two channels. Predict 2 and -2. A 1-bit residual (-1) on the
    // second channel gives -3. The next row repeats that prediction's
    // result. Check that an invalid request cannot advance either cache.
    const U velocity[] = {0,0,0,0, 2,0x40,2,6, 2,0xc0,1,2, 0,0};
    assert(reader.Open(velocity,sizeof(velocity),2,4,scratch,4));
    assert(!reader.Read(4,false,a,b) && !a && !b);
    assert(reader.Read(1,true,a,b));
    assert(a[0]==1 && a[1]==-1 && b[0]==2 && b[1]==-3);
    assert(reader.Read(3,false,a,b) && a[0]==2 && a[1]==-3);
    for(unsigned n=0;n<sizeof(velocity);++n) {
        if(reader.Open(velocity,n,2,4,scratch,4)) assert(!reader.Read(3,false,a,b));
    }
    // All widths, including the unaligned word path, have to end on the
    // correct byte. Corrupt the high nibble after 12 one-bit values.
    std::vector<U> invalid(48,0);
    invalid.insert(invalid.end(),{6,0x40,1,0,0xf0,1,0,0});
    std::vector<I> room(48);
    assert(reader.Open(invalid.data(),unsigned(invalid.size()),24,2,room.data(),48));
    assert(!reader.Read(1,false,a,b));
    // Two real groups, the second borrows all twelve displacements. The
    // next row is linear in the first group and linked in the second.
    std::vector<U> linked(48,0);
    linked.insert(linked.end(),{4,0x40,1,0xff,0x0f,0x20, 2,0xc0,0,0x20});
    assert(reader.Open(linked.data(),unsigned(linked.size()),24,3,room.data(),48));
    assert(reader.Read(1,true,a,b));
    for (unsigned i=0;i<24;++i) assert(a[i]==-1 && b[i]==-2);
    linked.back()=0x31;
    assert(reader.Open(linked.data(),unsigned(linked.size()),24,3,room.data(),48));
    assert(!reader.Read(2,false,a,b));
}

static void TestContinuation() {
    // Keep a velocity predictor and an interpolation pair across two
    // boundaries, even if the renderer skipped the last row of block 0.
    U start[] = {0,0,0,0, 2,0x40,2,6, 0,0};
    U next[] = {2,0xc0,1,2};
    const U end[] = {0,0, 0,0,0};
    I scratch[4]{};
    const I *a,*b;
    Ps1Delta16 reader;
    assert(!reader.Continue(next,4,0,1));
    assert(reader.Open(start,sizeof(start),2,2,scratch,4));
    assert(!reader.Continue(next,4,1,1));
    assert(!reader.Continue(next,4,2,0));
    assert(!reader.Continue(nullptr,4,2,1));
    assert(!reader.Continue(next,1,2,1));
    assert(!reader.Continue(next,4,2,65534));
    assert(reader.Continue(next,4,2,1));
    std::memset(start,0xde,sizeof(start));
    assert(reader.Read(1,true,a,b));
    assert(a[0]==1 && a[1]==-1 && b[0]==2 && b[1]==-3);
    assert(reader.Continue(end,sizeof(end),3,1));
    std::memset(next,0xde,sizeof(next));
    assert(reader.Read(2,true,a,b) && a[0]==2 && a[1]==-3 && b[0]==2 && b[1]==-3);
    reader.Close();
    assert(!reader.Continue(end,sizeof(end),4,1));
    const U broken[] = {0,0,0,0, 0,0,1};
    assert(reader.Open(broken,sizeof(broken),2,2,scratch,4));
    assert(!reader.Continue(end,sizeof(end),2,1));
    assert(!reader.FirstUnread() && !reader.Read(0,false,a,b));
}

int main(int argc, char**) {
    TestRows();
    TestContinuation();
    if(argc==1) return 0;
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    // Differential driver. Pipe in cases produced by the Python encoder.
    // Compare each pair, including repeated requests and skipped frames.
    unsigned dims[3], cases=0;
    while(std::fread(dims,sizeof(dims),1,stdin)) {
        auto [words,frames,size]=dims;
        assert(words && words<=4096 && frames && frames<=4096 && size<=32*1024*1024);
        std::vector<I> samples(words*frames), scratch(words*2);
        std::vector<U> data(size);
        assert(std::fread(samples.data(),2,samples.size(),stdin)==samples.size());
        assert(std::fread(data.data(),1,data.size(),stdin)==data.size());
        for(unsigned step : {1u,3u,7u}) {
            Ps1Delta16 decoder;
            assert(decoder.Open(data.data(),size,words,frames,scratch.data(),unsigned(scratch.size())));
            for(unsigned i=0; i<frames; i+=step) {
                const bool mix=i+1<frames;
                const I *a,*b;
                assert(decoder.Read(i,mix,a,b));
                assert(std::memcmp(a,&samples[i*words],words*2)==0);
                assert(std::memcmp(b,&samples[(i+mix)*words],words*2)==0);
            }
        }
        ++cases;
    }
    assert(cases);
    std::printf("DELTA16_OK cases=%u\n",cases);
}
