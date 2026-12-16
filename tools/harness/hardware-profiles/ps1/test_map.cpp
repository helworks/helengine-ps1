#include "psx.h"
#include "cpu.h"
#include <cassert>
#include <cstdio>
#include <memory>
#include <initializer_list>
#ifdef NDEBUG
#error "Assertions must be enabled"
#endif
namespace MDFN_IEN_PSX {
bool PSX_EmucapProfileMapped(void);
uint32 PSX_EmucapIssuePercent(void);
uint32 PSX_EmucapRamBytes(void);
}

using namespace MDFN_IEN_PSX;
int main() {
    struct Case { const char* token; uint32 rate, mib; };
    const Case profiles[] = {
        {"", 100, 2}, {"100:2", 100, 2}, {"125:2", 125, 2}, {"200:8", 200, 8},
        {"201:8", 201, 8}, {"100:256", 100, 256}, {"7999:256", 7999, 256},
        {"8000:256:16:16:16:16", 8000, 256}, {"8000:8", 8000, 8}, {"8000:2", 8000, 2},
        {"", 100, 2}, {"100:2", 100, 2}
    };
    for (const auto& profile : profiles) {
        // A profile change creates a new CPU. Never carry high pages to the next profile.
        assert(EmucapProfile.Configure(profile.token));
        std::unique_ptr<PS_CPU> native(new PS_CPU());
        CPU = native.get();
        const uint32 bytes = PSX_EmucapRamBytes();
        const uint32 bus = profile.mib == 256 ? 0x10000000U : 0x800000U;
        const bool expanded = profile.mib > 2;
        assert(bytes == profile.mib << 20 && EmucapProfile.BusBytes() == bus);
        assert(PSX_EmucapIssuePercent() == profile.rate);
        unsigned ticks = 0;
        for (unsigned i = 1; i <= 100000; ++i) {
            ticks += EmucapProfile.IssueTicks();
            assert(ticks == 1 + (i - 1) * 100 / profile.rate);
        }
        for (uint32 base : {0U, 0x80000000U, 0xA0000000U})
            for (uint32 off = 0; off < bus; off += bytes)
                CPU->SetFastMap(MainRAM.data8, base + off, bytes);
        assert(PSX_EmucapProfileMapped() == (*profile.token != 0));
        for (uint32 base : {0U, 0x80000000U, 0xA0000000U}) {
            for (uint32 off = 0; off < bus; off += PS_CPU::FAST_MAP_PSIZE)
                assert(CPU->EmucapMapped(base + off, MainRAM.data8 + (off % bytes)));
            assert(!CPU->EmucapMapped(base + bus, MainRAM.data8));
        }
        const uint32 banks = bus / 0x200000;
        for (uint32 offset : {0U, 4U, 0x10000U, 0x1ffffcU}) {
            for (uint32 bank = 0; bank < banks; ++bank)
                CPU->PokeMem32(0x80000000U + offset + bank * 0x200000, 0xcafe0000U + bank);
            for (uint32 bank = 0; bank < banks; ++bank)
                for (uint32 base : {0U, 0x80000000U, 0xA0000000U})
                    assert(CPU->PeekMem32(base + offset + bank * 0x200000) ==
                           0xcafe0000U + (expanded ? bank : banks - 1));
        }
        CPU->PokeMem16(0xa03ffffe, 0xa55a);
        CPU->PokeMem16(0x801ffffe, 0x0123);
        assert(CPU->PeekMem16(0x3ffffe) == (expanded ? 0xa55a : 0x0123));
        CPU->PokeMem8(0xa07fffff, 0x77);
        CPU->PokeMem8(0x801fffff, 0x11);
        assert(CPU->PeekMem8(0x7fffff) == (expanded ? 0x77 : 0x11));
        CPU->PokeMem16(0xa0000000U + bus - 2, 0xabcd);
        assert(CPU->PeekMem16(0x80000000U + bus - 2) == 0xabcd);
        CPU->PokeMem8(bus - 1, 0x12);
        assert(CPU->PeekMem16(0xa0000000U + bytes - 2) == 0x12cd);
        assert(MainRAM.data8[bytes - 1] == 0x12);
        for (uint32 base : {0U, 0x80000000U, 0xA0000000U}) {
            uint32 last = bus - PS_CPU::FAST_MAP_PSIZE;
            CPU->SetFastMap(MainRAM.data8, base + last, PS_CPU::FAST_MAP_PSIZE);
            assert(!PSX_EmucapProfileMapped());
            CPU->SetFastMap(MainRAM.data8 + bytes - PS_CPU::FAST_MAP_PSIZE,
                            base + last, PS_CPU::FAST_MAP_PSIZE);
            assert(PSX_EmucapProfileMapped() == (*profile.token != 0));
        }
        CPU->SetFastMap(MainRAM.data8 + 65536, 0, PS_CPU::FAST_MAP_PSIZE);
        assert(!PSX_EmucapProfileMapped());
        CPU = nullptr;
    }
    puts("CPU map and alias regression passed");
}
