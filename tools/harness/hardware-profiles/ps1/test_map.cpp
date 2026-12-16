#include "psx.h"
#include "cpu.h"
#include <cassert>
#include <cstdio>
#include <memory>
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
    std::unique_ptr<PS_CPU> native(new PS_CPU());
    CPU = native.get();
    for (const char* token : { "", "100:2", "125:2", "200:8", "", "100:2" }) {
        assert(EmucapProfile.Configure(token));
        const uint32 bytes = PSX_EmucapRamBytes();
        const bool expanded = bytes == 0x800000;
        assert(expanded == (std::string(token) == "200:8"));
        if (!*token || std::string(token) == "100:2") {
            assert(PSX_EmucapIssuePercent() == 100);
            for (unsigned i = 0; i < 100000; i++) assert(EmucapProfile.IssueTicks() == 1);
        }
        for (uint32 base : {0U, 0x80000000U, 0xA0000000U})
            for (uint32 off = 0; off < 0x800000; off += bytes)
                CPU->SetFastMap(MainRAM.data8, base + off, bytes);
        assert(PSX_EmucapProfileMapped() == (*token != 0));
        for (uint32 base : {0U, 0x80000000U, 0xA0000000U})
            for (uint32 off = 0; off < 0x800000; off += PS_CPU::FAST_MAP_PSIZE)
                assert(CPU->EmucapMapped(base + off, MainRAM.data8 + (off % bytes)));
        for (uint32 offset : {0U, 4U, 0x10000U, 0x1ffffcU}) {
            for (uint32 bank = 0; bank < 4; ++bank)
                CPU->PokeMem32(0x80000000U + offset + bank * 0x200000, 0xcafe0000U + bank);
            for (uint32 bank = 0; bank < 4; ++bank)
                for (uint32 base : {0U, 0x80000000U, 0xA0000000U})
                    assert(CPU->PeekMem32(base + offset + bank * 0x200000) ==
                           0xcafe0000U + (expanded ? bank : 3));
        }
        CPU->PokeMem16(0xa03ffffe, 0xa55a);
        CPU->PokeMem16(0x801ffffe, 0x0123);
        assert(CPU->PeekMem16(0x3ffffe) == (expanded ? 0xa55a : 0x0123));
        CPU->PokeMem8(0xa07fffff, 0x77);
        CPU->PokeMem8(0x801fffff, 0x11);
        assert(CPU->PeekMem8(0x7fffff) == (expanded ? 0x77 : 0x11));
        CPU->SetFastMap(MainRAM.data8 + 65536, 0, PS_CPU::FAST_MAP_PSIZE);
        assert(!PSX_EmucapProfileMapped());
    }
    CPU = nullptr;
    puts("CPU map and alias regression passed");
}
