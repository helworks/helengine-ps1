// Exercise Mednafen's actual GP0 fill, FIFO, GPUSTAT and video clock code.
// No CPU, firmware, game or display. External devices are observation stubs.
#include "psx.h"
#include "timer.h"
#include <cassert>
#include <cstdio>
#include <cstdlib>

#ifdef NDEBUG
#error "Compile with assertions enabled"
#endif

// No host presentation is expected during this fraction of a scanline.
extern "C" int trio_snprintf(char*, size_t, const char*, ...) { std::abort(); }
namespace Mednafen {
uint32 DrawText(MDFN_Surface*, int32, int32, const char*, uint32, uint32, uint32)
{ std::abort(); }
}

namespace MDFN_IEN_PSX {
PSXProfile EmucapProfile;
namespace PS_GPU_INTERNAL {
// The test uses the built-in Commands_00_1F table only.
extern const CTEntry Commands_20_3F[32] = {};
extern const CTEntry Commands_40_5F[32] = {};
extern const CTEntry Commands_60_7F[32] = {};
}
unsigned dots;
void IRQ_Assert(int, bool) {}
void PSX_SetEventNT(int, int) {}
void PSX_RequestMLExit() { std::abort(); }
void DBG_GPUScanlineHook(unsigned) { std::abort(); }
void PSX_GPULineHook(int, int, bool, uint32*, const MDFN_PixelFormat*, unsigned, unsigned, unsigned, unsigned)
{ std::abort(); }
#if PSX_DBGPRINT_ENABLE
void PSX_DBG(uint32, const char*, ...) noexcept {}
#endif
MDFN_FASTCALL int TIMER_Update(int ts) { return ts + 128; }
MDFN_FASTCALL void TIMER_SetVBlank(bool) {}
MDFN_FASTCALL void TIMER_SetHRetrace(bool) {}
void TIMER_ClockHRetrace() { std::abort(); }
MDFN_FASTCALL void TIMER_AddDotClocks(uint32 count) { dots += count; }
}

using namespace MDFN_IEN_PSX;

struct Clock {
    unsigned dots, fraction;
    int line;
    unsigned next;
};

static void fill(bool pal, const char* token, unsigned expected, Clock* reference)
{
    assert(EmucapProfile.Configure(token));
    GPU_Init(pal);
    GPU_Power();
    dots = 0;
    GPU_Write(0, 0, 0x020000ff); // Red 64 x 16 fill at (0, 0)
    GPU_Write(0, 0, 0);
    GPU_Write(0, 0, (16u << 16) | 64u);
    assert(GPU.DrawTimeAvail == -320 && GPU.BlitterFIFO.CanRead() == 0);
    assert(GPU.GPURAM[0][0] == 31 && GPU.GPURAM[15][63] == 31);
    assert(!GPU.GPURAM[16][0] && !GPU.GPURAM[0][64]);
    unsigned idle = 0;
    for (unsigned t = 1; t <= 160; ++t) {
        unsigned next = GPU_Update(t);
        const Clock now{dots, unsigned(GPU.GPUClockCounter), GPU.LineClockCounter, next};
        if (!token) reference[t-1] = now;
        const Clock& base = reference[t-1];
        assert(now.dots == base.dots && now.fraction == base.fraction &&
               now.line == base.line && now.next == base.next);
        if (!idle && (GPU_Read(t, 4) & (1u << 26))) idle = t;
        const auto before = GPU.DrawTimeAvail;
        GPU_Update(t);
        assert(GPU.DrawTimeAvail == before);
    }
    assert(idle == expected && dots > 0);
    std::printf("%s %s idle=%u clocks, dots=%u\n", pal ? "PAL" : "NTSC",
                token ? token : "stock", idle, dots);
    GPU_Kill();
}

int main()
{
    for (bool pal : {false, true}) {
        Clock baseline[160]{};
        fill(pal, nullptr, 160, baseline);
        fill(pal, "100:2:gpu=100", 160, baseline);
        fill(pal, "100:2:gpu=125", 128, baseline);
        fill(pal, "100:2:gpu=200", 80, baseline);
        fill(pal, "8000:256:16:16:16:16:gpu=8000", 2, baseline);
    }
}
