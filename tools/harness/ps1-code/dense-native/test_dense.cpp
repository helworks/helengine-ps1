#include <mednafen/mednafen.h>
#include <mednafen/video/surface.h>
#include "dense.hpp"
#include "emucap_psx.h"
#include <iostream>

int main() {
    using namespace Mednafen;
    struct Pixels {
        MDFN_PixelFormat format;
        int w, h, pitchinpix;
        uint32* pixels;
        uint16* pixels16;
    };
    uint32 data[15] = {};
    data[6] = 0xff030201;
    data[7] = 0x99060504;
    data[11] = 0x33090807;
    data[12] = 0x55ffffff;
    int32 widths[] = {1, 2, 1};
    MDFN_Rect crop{1,1,2,2};
    Pixels s{MDFN_PixelFormat(MDFN_PixelFormat::ABGR32_8888),4,3,5,data,nullptr};
    auto rgb = PsxDense::image(s, crop, widths);
    if (rgb.width != 2 || rgb.height != 2) return 1;
    std::cout << PsxDense::hex(rgb.rgb) << '\n';
    widths[0] = -1;
    std::cout << PsxDense::hex(PsxDense::image(s, crop, widths).rgb) << '\n';
    uint16 packed[] = {0x7c00,0x03e0,0x001f};
    Pixels v{MDFN_PixelFormat(MDFN_PixelFormat::IRGB16_1555),3,1,3,nullptr,packed};
    std::cout << PsxDense::hex(PsxDense::image(v, MDFN_Rect{0,0,3,1}, widths).rgb) << '\n';
    widths[0] = 4;
    try { PsxDense::image(v, MDFN_Rect{0,0,3,1}, widths); return 2; }
    catch (const std::runtime_error&) {}
    PsxDense::Hash memory;
    int count = 0;
    for (auto w : emucap_psx_batch_windows(0)) {
        auto sum = PsxDense::window(memory, w, [&](uint32 addr, uint32 length, uint8* dst) {
            if (!length || length > 65536) throw std::runtime_error("bad chunk");
            ++count;
            for (uint32 i = 0; i < length; ++i) dst[i] = uint8((addr + i) >> 13);
        });
        std::cout << PsxDense::hex(sum) << '\n';
    }
    if (count != 65) return 3;
    std::cout << PsxDense::hex(memory.digest()) << '\n';
}
