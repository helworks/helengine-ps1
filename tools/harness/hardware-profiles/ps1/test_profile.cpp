#include "emucap_profile.h"
#include "emucap_psx.h"
#include "emucap_state_file.h"
#include <cassert>
#include <iostream>
#include <memory>
#include <string>

#ifdef NDEBUG
#error "Compile without NDEBUG to run these tests"
#endif

// Exercise the real structural parser. The payload is opaque and never read.
static bool accepts_state(unsigned size, bool extended, bool damaged = false)
{
    std::unique_ptr<uint8_t[]> state(new uint8_t[size]);
    memset(state.get(), 0, 76);
    auto word = [&](unsigned offset, unsigned value) {
        for (unsigned i = 0; i < 4; ++i) state[offset + i] = uint8_t(value >> (8 * i));
    };
    memcpy(state.get(), "MDFNSVST", 8);
    word(16, 0x900);
    word(20, size);
    memcpy(state.get() + 32, "MAIN", 4);
    word(64, size - 68);
    state[68] = 3;
    memcpy(state.get() + 69, "RAM", 3);
    word(72, size - 76 + unsigned(damaged));
    try {
        EmucapStateFile::validate(state.get(), size, extended);
        return true;
    } catch (const std::runtime_error&) {
        return false;
    }
}

int main()
{
    assert(accepts_state(128u << 20, false));
    assert(!accepts_state((128u << 20) + 1, false));
    assert(!accepts_state((256u << 20) + 76, false));
    assert(accepts_state((256u << 20) + 76, true));
    assert(!accepts_state((256u << 20) + 76, true, true));
    assert(accepts_state(320u << 20, true));
    assert(!accepts_state((320u << 20) + 1, true));
    MDFN_IEN_PSX::PSXProfile p;
    assert(p.Configure(nullptr) && !p.enabled && p.IssueTicks() == 1);
    assert(p.Configure("") && !p.enabled && p.Bytes() == 0x200000);
    for (const char* bad : {"9", "99:2", "099:2", "0100:2", "8001:8", "100:0", "100:4",
                            "8000:0256", "8000:255", "8000:257", "8000:256x", "8000:256:16:16:16:17",
                            "100:16", "100:32", "100:64", "100:128", "100:512", "100:4294967552",
                            "4294967396:2", "08000:256", "8000 :2", "+100:2", "7999:-8",
                            "125:08", "100:8x", "100:8 ", "100:", "200", "x00:8"})
    {
        assert(p.Configure("8000:256:16:16:16:16"));
        assert(!p.Configure(bad) && !p.enabled && !p.has_io && !p.IOIdentity());
        assert(p.percent == 100 && p.Bytes() == 0x200000 && p.IssueTicks() == 1);
    }

    for (unsigned rate = 100; rate <= 8000; ++rate) {
        for (unsigned mib : {2, 8, 256}) {
            const auto token = std::to_string(rate) + ":" + std::to_string(mib);
            assert(p.Configure(token.c_str()) && p.enabled && p.percent == rate);
            const unsigned bytes = mib << 20;
            const unsigned bus = mib == 256 ? 0x10000000U : 0x800000U;
            assert(p.Bytes() == bytes && p.mask == bytes - 1 && p.BusBytes() == bus);
            assert(p.DmaMask() == (mib == 256 ? 0xffffffU : bytes - 1));
            assert(!p.IOIdentity() && p.phase == rate - 100);
            assert(p.ValidPhase(p.phase) && p.ValidPhase(0) && !p.ValidPhase(rate));
            if (rate % 2 == 0) assert(!p.ValidPhase(1));
            // Check every step of a full cycle, with longer runs at both ends.
            const unsigned cycles = rate <= 200 || rate >= 7999 ? 97 : 1;
            unsigned ticks = 0;
            for (unsigned i = 0; i < rate * cycles; i++) {
                ticks += p.IssueTicks();
                assert(ticks == ((i + 1) * 100 + rate - 100) / rate);
                assert(p.phase < rate);
            }
            assert(ticks == cycles * 100 && p.phase == rate - 100);
            assert(p.IssueTicks() == 1);
            p.ResetPhase();
            assert(p.IssueTicks() == 1);
            for (unsigned base : {0U, 0x80000000U, 0xA0000000U})
                for (unsigned offset = 0; offset < bus; offset += 65536)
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
            assert(!emucap_psx_batch_range("ram", UINT64_MAX, 2, 0, bytes));
            assert(!emucap_psx_batch_range("ram", 0x80000000, 1, 0, bytes));
            assert(!emucap_psx_batch_range("ram", 0xa0000000, 1, 0, bytes));
            assert(!emucap_psx_batch_range("cpu", 0x1f000000, 1, 0, bytes));
            assert(emucap_psx_batch_range("cpu", 0x1f000000, 1, 1, bytes));
            assert(!emucap_psx_batch_range("cpu", 0x1f000000, 2, 1, bytes));
            assert(emucap_psx_batch_range("cpu", 0x1f800000, 1024, 0, bytes));
            assert(emucap_psx_batch_range("cpu", 0x1fc00000, 0x80000, 0, bytes));
            assert(emucap_psx_batch_range("gpu", 0, 0x100000, 0, bytes));
            assert(emucap_psx_batch_range("spu", 0, 0x80000, 0, bytes));
            assert(!emucap_psx_batch_range("gpu", 0x100000, 1, 0, bytes));
            assert(!emucap_psx_batch_range("spu", 0x80000, 1, 0, bytes));
        }
    }
    for (unsigned bad : {0U, 0x400000U, 0x1000000U, 0x8000000U, 0xfffffffU, 0x10000001U})
        assert(!emucap_psx_batch_range("ram", 0, 1, 0, bad));
    assert(!emucap_psx_batch_range("ram", 0x200000, 1, 0));
    assert(p.Configure("8000:256:16:16:16:16") && p.IOIdentity() == 0x1ffffU);
    assert(p.IssueTicks() == 1);
    for (unsigned slot = 1; slot < 80; ++slot)
        assert(p.IssueTicks() == 0);
    assert(p.IssueTicks() == 1 && p.SectorTicks(true, true) == 14112);
    assert(p.SectorTicks(true, false) == 225792 && p.SeekTicks(99999, true) == 6250);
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
    std::cout << "23703 CPU/RAM profiles and 65536 I/O profiles passed\n";
}
