// g++ -std=c++20 -Itests/host/spu-bank-spy -Isrc tests/host/Ps1SpuStereoBankTests.cpp
#include "platform/ps1/audio/Ps1SpuStereoBank.hpp"
#include <cassert>

int main() {
    using psyqo::SPU;
    helengine::ps1::Ps1SpuStereoBank<2> bank;
    alignas(4) std::uint8_t data[112]{};
    data[1] = data[17] = data[49] = data[81] = 1;
    assert(!bank.Play(0, 16, 200));
    assert(!bank.Load(0xc000, data, sizeof(data)));
    assert(!bank.Load(0xc000, data, 80));
    assert(!bank.Load(0xc000, data + 1, 96));
    assert(!bank.Load(0x6fff0, data, 96));
    assert(!bank.Load(0x800, data, 96));
    data[33] = 3;
    assert(!bank.Load(0xc000, data, 96));
    data[33] = 1;
    assert(!bank.Load(0xc000, data, 96));
    data[33] = 0;
    assert(SPU::Transfers == 0 && bank.ResidentBytes() == 0);
    assert(bank.Load(0xc000, data, 96));
    assert(!bank.Load(0xc000, data, 96));
    assert(SPU::Transfers == 1 && SPU::Base == 0xc000 && SPU::Bytes == 96);
    assert(bank.ResidentBytes() == 96);
    assert(!bank.Play(2, 16, 123));
    assert(!bank.Play(0, 22, 123));
    assert(!bank.Play(0, 16, 0x4000));
    assert(bank.Play(1, 20, 0x1800));
    assert(SPU::Starts == 2 && SPU::Address[20] == 0xc020 && SPU::Address[21] == 0xc040);
    assert(SPU::Config[20].volumeRight == 0 && SPU::Config[21].volumeLeft == 0);
    assert(SPU::Config[20].volumeLeft == 0x1800 && SPU::Config[21].volumeRight == 0x1800);
    assert(SPU::Config[20].sampleRate.value == 4096 && SPU::Config[21].sampleRate.value == 4096);
}
