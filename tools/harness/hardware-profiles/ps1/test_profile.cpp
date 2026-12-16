#include "emucap_profile.h"
#include "emucap_psx.h"
#include <cassert>
#include <iostream>
#include <limits>

#ifdef NDEBUG
#error "Compile without NDEBUG to run these tests"
#endif

int main()
{
    MDFN_IEN_PSX::PSXProfile p;
    assert(p.Configure(nullptr) && !p.enabled && p.IssueTicks() == 1);
    assert(p.Configure("") && !p.enabled && p.Bytes() == 0x200000);
    for (const char* bad : {"9", "99:2", "099:2", "201:8", "100:0", "100:4",
                            "125:08", "100:8x", "100:8 ", "100:", "200", "x00:8"})
        assert(!p.Configure(bad));

    for (unsigned rate = 100; rate <= 200; ++rate) {
        for (unsigned mib : {2, 8}) {
            const auto token = std::to_string(rate) + ":" + std::to_string(mib);
            assert(p.Configure(token.c_str()) && p.enabled && p.percent == rate);
            const unsigned bytes = mib << 20;
            assert(p.Bytes() == bytes);
            unsigned ticks = 0;
            for (unsigned i = 0; i < rate * 97; i++) {
                ticks += p.IssueTicks();
                assert(ticks == ((i + 1) * 100 + rate - 100) / rate);
                assert(p.phase < rate);
            }
            assert(ticks == 9700);
            p.ResetPhase();
            assert(p.IssueTicks() == 1);
            for (unsigned base : {0U, 0x80000000U, 0xA0000000U})
                for (unsigned offset = 0; offset < 0x800000; offset += 65536)
                    assert(((base + offset) & p.mask) == offset % bytes);

            auto windows = emucap_psx_batch_windows(0, bytes);
            unsigned found = 0;
            for (const auto& w : windows)
                if (w.memory_type == "ram") {
                    ++found;
                    assert(!w.address && w.length == bytes);
                }
            assert(found == 1);
            assert(emucap_psx_batch_range("ram", 0, bytes, 0, bytes));
            assert(emucap_psx_batch_range("ram", bytes - 1, 1, 0, bytes));
            assert(!emucap_psx_batch_range("ram", bytes - 1, 2, 0, bytes));
            assert(!emucap_psx_batch_range("ram", bytes, 1, 0, bytes));
            assert(!emucap_psx_batch_range("ram", 0, 0, 0, bytes));
            assert(!emucap_psx_batch_range("ram", 1, UINT64_MAX, 0, bytes));
            assert(!emucap_psx_batch_range("cpu", 0x1f000000, 1, 0, bytes));
            assert(!emucap_psx_batch_range("gpu", 0x100000, 1, 0, bytes));
            assert(!emucap_psx_batch_range("spu", 0x80000, 1, 0, bytes));
        }
    }
    assert(!emucap_psx_batch_range("ram", 0, 1, 0, 0x400000));
    assert(!emucap_psx_batch_range("ram", 0x200000, 1, 0));
    assert(p.Configure(nullptr) && !p.enabled && p.Bytes() == 0x200000);
    assert(!p.has_io && !p.IOIdentity() && p.SectorTicks(true, true) == 225792);
    for (const char* bad : {"100:2:", "100:2:1:1:1", "100:2:01:1:1:1",
                            "100:2:17:1:1:1", "100:2:2:0:1:1", "100:2:1:1:1:2x",
                            "100:2:1:2:3:4:1", "100:2:1:1:100:1", "100:2:1:1:1:-1"})
        assert(!p.Configure(bad) && !p.enabled && !p.IOIdentity());
    for (unsigned i = 0; i < 65536; ++i) {
        std::string token = "125:8";
        for (unsigned shift = 0; shift < 16; shift += 4)
            token += ":" + std::to_string(1 + ((i >> shift) & 15));
        assert(p.Configure(token.c_str()) && p.has_io && p.IOIdentity() == (65536u | i));
        assert(p.card_read == 1 + ((i >> 8) & 15) && p.card_write == 1 + (i >> 12));
        assert(p.SectorTicks(true, false) == 225792 && p.SectorTicks(false, false) == 451584);
        assert(p.SeekTicks(99999, false) == 99999 && p.SeekTicks(0, true) == 0);
        assert(p.SeekTicks(99999, true) == 1 + 99998 / int(1 + ((i >> 4) & 15)));
        for (bool fast : {true, false}) {
            unsigned interval = p.SectorTicks(fast, true);
            unsigned base = fast ? 225792 : 451584;
            assert(interval * (1 + (i & 15)) >= base);
            assert((interval - 1) * (1 + (i & 15)) < base);
        }
    }
    assert(p.Configure("100:2") && !p.IOIdentity() && p.cd_read == 1 && p.card_write == 1);
    std::cout << "202 CPU/RAM profiles and 65536 I/O profiles passed\n";
}
