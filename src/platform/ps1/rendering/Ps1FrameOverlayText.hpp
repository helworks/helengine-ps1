#pragma once

#include <cstdint>

namespace helengine::ps1 {

/** Frame cadence and CPU totals from the same sampling window, excluding the scene boundary from draw. */
struct Ps1FrameOverlaySample {
    std::uint32_t frameCount;
    std::uint64_t elapsedMicroseconds;
    std::uint64_t updateTotalMicroseconds;
    std::uint64_t drawTotalMicroseconds;
    std::uint32_t ramKiB;
};

/** Fixed cells keep both decimal points, the units and the separator stationary at 320x240. */
struct Ps1FrameOverlayText {
    char fps[6] = "   --";
    char ram[9] = "---- KIB";
    char timing[16] = "   --ms|   --ms";
};

namespace frame_overlay_detail {

inline void Digits(char* end, unsigned value) {
    do {
        *--end = static_cast<char>('0' + value % 10);
        value /= 10;
    } while (value);
}

/** Values over one second retain a bounded indication instead of wrapping into the other column. */
inline void Tenths(char* field, std::uint64_t value) {
    if (value > 9999) {
        field[1] = '>';
        field[2] = field[3] = field[4] = '9';
        return;
    }
    Digits(field + 3, static_cast<unsigned>(value) / 10);
    field[3] = '.';
    field[4] = static_cast<char>('0' + static_cast<unsigned>(value) % 10);
}

}  // namespace frame_overlay_detail

inline bool TryFormatFrameOverlayText(Ps1FrameOverlaySample sample, Ps1FrameOverlayText& text) {
    if (!sample.frameCount || !sample.elapsedMicroseconds || sample.ramKiB > 9999) return false;
    text = {};
    const std::uint64_t divisor = static_cast<std::uint64_t>(sample.frameCount) * 100;
    frame_overlay_detail::Tenths(text.fps, (sample.frameCount * 10000000ull + sample.elapsedMicroseconds / 2) /
                                               sample.elapsedMicroseconds);
    frame_overlay_detail::Tenths(text.timing, (sample.updateTotalMicroseconds + divisor / 2) / divisor);
    frame_overlay_detail::Tenths(text.timing + 8, (sample.drawTotalMicroseconds + divisor / 2) / divisor);
    for (unsigned i = 0; i < 4; ++i) text.ram[i] = ' ';
    frame_overlay_detail::Digits(text.ram + 4, sample.ramKiB);
    return true;
}

}  // namespace helengine::ps1
