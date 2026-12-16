#pragma once

#include <cstdint>
#include "psyqo/spu.hh"

namespace helengine::ps1 {

/// Resident 44.1 kHz effects. Each clip is a pair of planar SPU ADPCM
/// samples of equal length, left then right. The caller owns the voice pair
/// and the sound RAM range below the HVID ring.
template<unsigned Count>
class Ps1SpuStereoBank {
    static_assert(Count > 0);
    struct Sample { unsigned Left, Right; };
    Sample Clips[Count]{};
    unsigned Uploaded = 0;

public:
    /// Validate every one-shot boundary before the single synchronous DMA.
    /// Upload at scene startup, before opening a concurrent IRQ-driven stream.
    bool Load(unsigned base, const std::uint8_t* source, unsigned bytes) {
        if (Uploaded || !source || (reinterpret_cast<std::uintptr_t>(source) & 3) ||
            (base & 7) || base < 0x1000 || base >= 0x70000 ||
            !bytes || (bytes & 15) || bytes > 0x70000 - base) return false;
        unsigned offset = 0;
        for (auto& clip : Clips) {
            clip.Left = base + offset;
            for (unsigned channel = 0; channel < 2; ++channel) {
                if (channel) clip.Right = base + offset;
                do {
                    if (offset == bytes || source[offset + 1] > 1 ||
                        (source[offset] >> 4) > 4 || (source[offset] & 15) > 12) return false;
                    offset += 16;
                } while (!source[offset - 15]);
            }
            if (clip.Right - clip.Left != base + offset - clip.Right) return false;
        }
        if (offset != bytes) return false;
        psyqo::SPU::dmaWrite(base, source, bytes);
        Uploaded = bytes;
        return true;
    }

    /// Start both channels at native pitch. Keep voice 23 reserved for HVID.
    bool Play(unsigned index, unsigned firstVoice, unsigned gain) const {
        if (!Uploaded || index >= Count || firstVoice > 21 || gain > 0x3fff) return false;
        psyqo::SPU::ChannelPlaybackConfig cfg{};
        cfg.sampleRate.value = 4096;
        cfg.adsr = 0x000f;
        cfg.volumeLeft = gain;
        psyqo::SPU::playADPCM(firstVoice, Clips[index].Left, cfg, true);
        cfg.volumeLeft = 0;
        cfg.volumeRight = gain;
        psyqo::SPU::playADPCM(firstVoice + 1, Clips[index].Right, cfg, true);
        return true;
    }

    /// Only the planar payload occupies sound RAM. Clip addresses live in main RAM.
    unsigned ResidentBytes() const { return Uploaded; }
};

}  // namespace helengine::ps1
