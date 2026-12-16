// g++ -std=c++20 -Isrc tests/host/Ps1FrozenFrameTests.cpp
#include "platform/ps1/rendering/Ps1FrozenFrame.hpp"
#include <cassert>
#include <vector>
struct Gpu {
    unsigned parity;
    std::vector<unsigned> commands;
    void waitChainIdle() { commands.push_back(1); }
    unsigned getParity() const { return parity; }
    void waitReady() { commands.push_back(2); }
    void sendRaw(unsigned word) { commands.push_back(word); }
};
int main() {
    using Frame=helengine::ps1::Ps1FrozenFrame;
    for (unsigned parity: {0u,1u}) {
        Gpu gpu{parity,{}};
        Frame::Mirror(gpu);
        assert((gpu.commands==std::vector<unsigned>{1,2,0x80000000u,(1-parity)<<24,parity<<24,0x00f00140}));
        gpu.commands.clear();
        assert(Frame::Fill(gpu,0,0,0,2,0));
        assert(!Frame::Fill(gpu,319,0,2,1,0));
        assert(!Frame::Fill(gpu,0,237,1,4,0));
        assert(!Frame::Fill(gpu,~0u,0,1,1,0));
        assert(gpu.commands.empty());
        assert(Frame::Fill(gpu,94,186,132,2,0xbfae9e));
        assert((gpu.commands==std::vector<unsigned>{2,0x609eaebfu,0xba005e,0x20084}));
    }
}
