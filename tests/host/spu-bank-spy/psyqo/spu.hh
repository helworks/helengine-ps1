#pragma once
#include <cstdint>
namespace psyqo {
struct SPU {
    struct ChannelPlaybackConfig {
        struct { std::uint16_t value; } sampleRate;
        std::uint16_t volumeLeft, volumeRight;
        std::uint32_t adsr;
    };
    static inline unsigned Transfers, Base, Bytes, Starts, Address[24];
    static inline ChannelPlaybackConfig Config[24];
    static void dmaWrite(unsigned base, const void*, unsigned bytes) {
        ++Transfers;
        Base = base;
        Bytes = bytes;
    }
    static void playADPCM(unsigned id, unsigned address, ChannelPlaybackConfig cfg, bool) {
        ++Starts;
        Address[id] = address;
        Config[id] = cfg;
    }
};
}
