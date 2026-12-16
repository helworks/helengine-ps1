// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <array>
#include <cstdint>
#include <string>

namespace helworks_r5
{
using word = std::uint32_t;
constexpr word entry = 0x8004b81c;
constexpr word sites[] = {0x8004b858, 0x8004b8f8};
constexpr unsigned length = 840;

/// Values supplied by the trusted debugger owner, independently of the loaded scene.
struct Stop
{
    std::string launch, cue_graph, disc, binary, stop_epoch, mapping_epoch;
    word pid, frame;
    bool bound, frozen, parked_cpu_callback;
};

enum class Result
{
    wrong_hook, wrong_stop, wrong_stage, wrong_scene, wrong_image, stale_code,
    prepared, refreshed
};

/// These strings identify the two R5 MODE2/2048 discs, not a TOC or a cue file hash.
inline bool valid(const Stop& value)
{
    const auto digest = [](const std::string& s) {
        return s.size() == 64 && s.find_first_not_of("0123456789abcdef") == std::string::npos;
    };
    return value.bound && value.frozen && value.parked_cpu_callback && value.pid && value.frame &&
        !value.launch.empty() && !value.stop_epoch.empty() && !value.mapping_epoch.empty() &&
        digest(value.cue_graph) && digest(value.binary) &&
        (value.disc == "44acd4f95a7d8481315da0a0e998bf87157e1e5c545b9d3b4e7298ee94c0245e" ||
         value.disc == "cb281d05af805adc5787ca6a3f78c1edd1e161aab35ea113f4f8e2dcbba99c6a");
}

/// Reject a new generation, remapping, restore, or a resume between checks.
inline bool matches(const Stop& expected, const Stop& live)
{
    return valid(live) && valid(expected) && expected.launch == live.launch &&
        expected.cue_graph == live.cue_graph && expected.disc == live.disc &&
        expected.binary == live.binary && expected.pid == live.pid && expected.frame == live.frame &&
        expected.stop_epoch == live.stop_epoch && expected.mapping_epoch == live.mapping_epoch;
}

/// Direct-mapped cache. Bits 2..11 come from the slot, bits 12..20 identify the RAM page.
/// The only FastMap aliases of main RAM are three 8 MiB windows of four 2 MiB mirrors.
inline bool same_page(word tag, word address)
{
    const word window = tag & 0xff800000u;
    return (window == 0 || window == 0x80000000u || window == 0xa0000000u) &&
           ((tag ^ address) & 0x001ff000u) == 0;
}

/// Invalidate resident words in just the two changed lines. Preserve TV bit 0, tag and Data.
template<class Slot>
inline void invalidate(Slot (&cache)[1024])
{
    for (word pc : sites)
    {
        const unsigned first = (pc & 0xff0u) >> 2;
        for (unsigned i = first; i < first + 4; ++i)
            if (same_page(cache[i].TV, pc)) cache[i].TV |= 2u;
    }
}

/// One CPUHook invocation. The ticket cannot cross a callback return or another thread.
struct Window
{
    const void* cpu;
    Window* previous;
    Stop origin{};
    word receiver = 0;
    word state = 0;
    word tick = 0;
    bool target_b = false;
    bool armed = false;

    static Window*& active()
    {
        static thread_local Window* current = nullptr;
        return current;
    }

    explicit Window(const void* owner) : cpu(owner), previous(active()) { active() = this; }
    Window(const Window&) = delete;
    Window& operator=(const Window&) = delete;
    ~Window() { active() = previous; }
};

/// Only this protocol's two pinned changes are supported. The caller owns scene loading.
/// No guest writes, register updates, stepping, state restoration or cache fills occur here.
template<class Slot, class ReadWord, class CheckImage>
inline Result check(const void* cpu, Slot (&cache)[1024], const Stop& expected, const Stop& live,
                    bool target_b, bool finish, word receiver, ReadWord read, CheckImage image)
{
    auto* window = Window::active();
    if (!window || window->cpu != cpu) return Result::wrong_hook;
    const bool armed = window->armed;
    window->armed = false;
    if (!matches(expected, live)) return Result::wrong_stop;
    if (finish != armed || (finish && (window->target_b != target_b || !matches(window->origin, live))))
        return Result::wrong_stage;

    const auto in_ram = [](word addr, unsigned size) {
        return !(addr & 3) && addr >= 0x80000000u && addr <= 0x80200000u - size;
    };
    if (!in_ram(receiver, 72) || read(receiver) != 0x800dd620 || read(receiver + 40) != 6)
        return Result::wrong_scene;
    const word state = read(receiver + 68);
    if (!in_ram(state, 8) || read(state) != 0x800dd68c || read(0x800e5558) != 0x48454650 ||
        (read(0x800e555c) & 1) || read(0x800e556c) != 0)
        return Result::wrong_scene;
    const word tick = read(state + 4);
    if (!tick || (finish && (receiver != window->receiver || state != window->state || tick != window->tick)))
        return Result::wrong_scene;

    const bool is_b = finish ? target_b : !target_b;
    if (read(sites[0]) != (is_b ? 0x00029080u : 0x00029040u) ||
        (read(sites[1]) & 0xff) != (is_b ? 5u : 3u) || !image(is_b))
        return Result::wrong_image;

    // Reject unrelated stale words before changing even one cache tag.
    for (word pc = entry; pc < entry + length; pc += 4)
    {
        if (finish && (pc == sites[0] || pc == sites[1])) continue;
        const auto& slot = cache[(pc & 0xffcu) >> 2];
        if (!(slot.TV & 2) && same_page(slot.TV, pc) && slot.Data != read(pc))
            return Result::stale_code;
    }
    if (!finish)
    {
        window->origin = live;
        window->receiver = receiver;
        window->state = state;
        window->tick = tick;
        window->target_b = target_b;
        window->armed = true;
        return Result::prepared;
    }
    invalidate(cache);
    return Result::refreshed;
}
}
