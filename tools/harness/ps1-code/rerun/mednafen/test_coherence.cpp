// SPDX-License-Identifier: GPL-2.0-or-later
// Standalone synthetic cache. No emulator linkage, guest execution, or ROM access.
#include "helworks_r5.h"
#include <cassert>
#include <thread>
#include <cstring>
#include <map>

using namespace helworks_r5;
using uint8 = std::uint8_t;
struct Slot { word TV, Data; };

static void aliases()
{
    for (word segment : {0u, 0x80000000u, 0xa0000000u})
    for (word mirror = 0; mirror != 0x800000; mirror += 0x200000)
    for (word flags = 0; flags != 4; ++flags)
    {
        Slot cache[1024];
        for (word i = 0; i < 1024; ++i)
            cache[i] = {segment | mirror | 0x4b000u | (4*i) | flags, i};
        invalidate(cache);
        for (word i = 0; i < 1024; ++i)
        {
            const word line = (4*i) & 0xff0u;
            const bool touched = line == 0x850 || line == 0x8f0;
            const word original = segment | mirror | 0x4b000u | (4*i) | flags;
            assert(cache[i].TV == (original | (touched ? 2u : 0u)));
            assert(cache[i].Data == i);
        }
    }

    for (word base : {0x8004c000u, 0x8084b000u, 0x9fc4b000u, 0xc004b000u, 0x2004b000u})
    {
        Slot cache[1024]{};
        for (word i = 0; i != 1024; ++i) cache[i] = {base + (i*4), 33};
        invalidate(cache);
        for (word i = 0; i != 1024; ++i) assert(cache[i].TV == base + (i*4));
    }
}

// Compile the generated method against a tiny signature-compatible debugger double.
// A synthetic digest oracle checks that the whole fixture was read. Production uses Mednafen SHA-256.
namespace Mednafen
{
    static std::array<uint8, length> expected{};
    static bool variant_b;
    static const char* operator "" _sha256(const char* text, std::size_t size)
    {
        assert(size == 64);
        return text;
    }
    static std::string sha256(const void* bytes, std::size_t count)
    {
        if (count != length || std::memcmp(bytes, expected.data(), length)) return "mismatch";
        return variant_b ? "0178ad233f138711b74a3e60490d139e5c195053ff6e4d59d2a7a57b9cb0f79a"
                         : "5694fb4bb34e3edf597c3f87bb372cb5845587320a207879fb70cc81a35a1f2c";
    }
}

struct PS_CPU
{
    bool RunActive = true, ActiveStateReplaced = false, CPUHook = true;
    word BACKED_PC = entry, BACKED_new_PC = entry + 4, BDBT = 0, GPR[32]{};
    struct { word SR; } CP0{};
    Slot ICache[1024]{};
    std::map<word,word> ram;
    word PeekMem32(word key) { return ram.at(key); }
    uint8 PeekMem8(word key) { return uint8(PeekMem32(key & ~3u) >> (8 * (key & 3))); }
    Result HelworksR5PresentCode(const Stop&, const Stop&, bool, bool);

    void load(bool variant_b)
    {
        ram[sites[0]] = variant_b ? 0x00029080u : 0x00029040u;
        ram[sites[1]] = variant_b ? 5u : 3u;
        Mednafen::variant_b = variant_b;
        for (word i = 0; i != length; ++i) Mednafen::expected[i] = PeekMem8(entry+i);
    }

    PS_CPU()
    {
        GPR[4] = 0x80110000u;
        GPR[31] = 0x80012340;
        ram = {{GPR[4], 0x800dd620}, {GPR[4]+40,6}, {GPR[4]+68,0x80120000},
               {0x80120000,0x800dd68c}, {0x80120004,38}, {0x800e5558,0x48454650},
               {0x800e555c,2}, {0x800e556c,0}};
        for (word i=0; i<length; i+=4) ram[entry+i] = 0;
        for (auto& slot : ICache) slot.TV = 2;
        load(false);
    }
};

#include "r5_method.inc"

static void protocol(bool target_b)
{
    PS_CPU core;
    core.load(!target_b);
    const auto stop = Stop{"launch-own", std::string(64,'a'),
        "44acd4f95a7d8481315da0a0e998bf87157e1e5c545b9d3b4e7298ee94c0245e",
        std::string(64,'b'),"stop1","map1",31,900,true,true,true};
    auto live = stop;
    auto call = [&](bool finish){ return core.HelworksR5PresentCode(stop,live,target_b,finish); };
    assert(call(false) == Result::wrong_hook);
    for (word pc : sites)
        core.ICache[(pc & 0xffc) >> 2] = {pc, core.ram[pc]};
    {
        Window current(&core);
        assert(call(false) == Result::prepared);
        std::thread foreign([&]{ assert(call(true) == Result::wrong_hook); });
        foreign.join();
    }
    Window next(&core);
    assert(call(true) == Result::wrong_stage);
    core.ActiveStateReplaced = true;
    assert(call(false) == Result::wrong_hook);
    core.ActiveStateReplaced = false;
    core.GPR[31] = 0x8004d18c;
    assert(call(false) == Result::wrong_hook);
    core.GPR[31] = 0x80012340;
    core.BDBT = 1;
    assert(call(false) == Result::wrong_hook);
    core.BDBT = 0;
    core.ram[0x800e556c] = 1;
    assert(call(false) == Result::wrong_scene);
    core.ram[0x800e556c] = 0;
    core.ram[entry+length-4] = 7;
    assert(call(false) == Result::wrong_image);
    core.ram[entry+length-4] = 0;
    live.frozen = false;
    assert(call(false) == Result::wrong_stop);
    live = stop;
    for (std::string Stop::*field : {&Stop::cue_graph,&Stop::launch,&Stop::disc,&Stop::binary,
                                    &Stop::stop_epoch,&Stop::mapping_epoch})
    {
        assert(call(false) == Result::prepared);
        (live.*field)[0] ^= 1;
        assert(call(true) == Result::wrong_stop);
        live = stop;
        assert(call(true) == Result::wrong_stage);
    }
    assert(call(false) == Result::prepared);
    assert(call(true) == Result::wrong_image);
    core.ICache[(entry & 0xffc) >> 2] = {entry, 8};
    assert(call(false) == Result::stale_code);
    core.ICache[(entry & 0xffc) >> 2] = {entry, 0};
    assert(call(false) == Result::prepared);
    core.load(target_b);
    const auto contents = core.ram;
    for (word pc : sites)
    {
        const Slot& hit = core.ICache[(pc & 0xffc) >> 2];
        assert(hit.TV == pc && hit.Data != core.ram[pc]);
    }
    assert(call(true) == Result::refreshed);
    assert(core.ram == contents);
    for (word pc : sites) assert(core.ICache[(pc & 0xffc) >> 2].TV == (pc | 2));
    assert(core.ICache[(entry & 0xffc) >> 2].TV == entry);
    assert(call(true) == Result::wrong_stage);
}

int main()
{
    aliases();
    protocol(true);
    protocol(false);
}
