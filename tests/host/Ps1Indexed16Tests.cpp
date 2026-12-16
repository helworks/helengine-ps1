#include "platform/ps1/rendering/Ps1Indexed16.hpp"

#include <cassert>
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <vector>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

using helengine::ps1::Ps1Indexed16;
using Byte = std::uint8_t;
using Pixel = std::uint16_t;

static void Boundaries() {
    // Odd source, raw followed by indexed. STP and transparent black must survive.
    const Byte data[] = {0x42, 0,0,0,0,0,128, 2,0, 0,128, 255,255, 0,1,1,0,0};
    const Byte* cursor = data+1;
    unsigned left = sizeof(data)-1;
    Pixel out[7] = {77,0,0,0,0,0,78};
    assert(!Ps1Indexed16::Decode(cursor,left,out,0));
    assert(!Ps1Indexed16::Decode(cursor,left,nullptr,1));
    assert(!Ps1Indexed16::Decode(cursor,left,out,4097));
    assert(Ps1Indexed16::Decode(cursor,left,out+1,2));
    assert(out[1]==0 && out[2]==0x8000 && left==11 && cursor==data+7);
    assert(Ps1Indexed16::Decode(cursor,left,out+1,5));
    assert(out[1]==0x8000 && out[2]==0xffff && out[3]==0xffff && out[4]==0x8000 && out[5]==0x8000);
    assert(!left && out[0]==77 && out[6]==78);
    for(unsigned n=0;n<11;++n) {
        cursor=data+7;
        left=n;
        assert(!Ps1Indexed16::Decode(cursor,left,out+1,5));
        assert(cursor==data+7 && left==n);
    }
    const Byte invalid[]={1,0,0,128,0,0,1,0,0};
    cursor=invalid;
    left=sizeof(invalid);
    assert(!Ps1Indexed16::Decode(cursor,left,out+1,5));
    assert(cursor==invalid && left==sizeof(invalid));
    const Byte large[]={1,1};
    cursor=large;
    left=2;
    assert(!Ps1Indexed16::Decode(cursor,left,out+1,1));
    cursor=nullptr;
    assert(!Ps1Indexed16::Decode(cursor,left,out+1,1));
}

int main(int argc,char**) {
    Boundaries();
    if(argc==1)return 0;
#ifdef _WIN32
    _setmode(_fileno(stdin),_O_BINARY);
    _setmode(_fileno(stdout),_O_BINARY);
#endif
    unsigned sizes[2], cases=0;
    while(std::fread(sizes,sizeof(sizes),1,stdin)) {
        auto [pixels,bytes]=sizes;
        assert(pixels && pixels<=Ps1Indexed16::MaxPixels && bytes<=2+pixels*2);
        std::vector<Pixel> expected(pixels),decoded(pixels+2,0x5432);
        std::vector<Byte> input(bytes+1);
        assert(std::fread(expected.data(),2,pixels,stdin)==pixels);
        assert(std::fread(input.data()+1,1,bytes,stdin)==bytes);
        const Byte* current=input.data()+1;
        unsigned left=bytes;
        assert(Ps1Indexed16::Decode(current,left,decoded.data()+1,pixels));
        assert(!left && current==input.data()+1+bytes);
        assert(std::memcmp(decoded.data()+1,expected.data(),pixels*2)==0);
        assert(decoded.front()==0x5432 && decoded.back()==0x5432);
        ++cases;
    }
    assert(cases);
    std::printf("INDEXED16_OK cases=%u\n",cases);
}
