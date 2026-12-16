// Link with instrumented gpu.cpp and the real polygon, sprite and line units.
// Only external clocks, display and interrupts are stubbed.
#include "psx.h"
#include "timer.h"
#include <cassert>
#include <cstdlib>
#include <initializer_list>

#ifdef NDEBUG
#error "Compile with assertions enabled"
#endif

extern "C" int trio_snprintf(char*, size_t, const char*, ...) { std::abort(); }
namespace Mednafen {
uint32 DrawText(MDFN_Surface*, int32, int32, const char*, uint32, uint32, uint32)
{ std::abort(); }
}
namespace MDFN_IEN_PSX {
PSXProfile EmucapProfile;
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
MDFN_FASTCALL void TIMER_AddDotClocks(uint32) {}
}

using namespace MDFN_IEN_PSX;

static void send(std::initializer_list<uint32> words)
{
    for (uint32 word : words) {
        GPU.DrawTimeAvail = 256;
        GPU_WriteDMA(word);
    }
    assert(!GPU.BlitterFIFO.CanRead());
}

int main()
{
    assert(EmucapProfile.Configure(std::getenv("EMUCAP_PSX_PROFILE")));
    GPU_Init(false);
    GPU_Power();
    GPU_StartFrame(nullptr);
    send({0xe4000000 | (511u << 10) | 1023, 0xe1000200});
    // Actual quad dispatcher and second triangle. GP1 may intervene.
    send({0x280000ff, 0x10001, 0x10004, 0x40001});
    assert(GPU.InCmd == PS_GPU::INCMD_QUAD);
    GPU_Write(4, 4, 0x03000000);
    send({0x40004});
    assert(!GPU.InCmd);
    send({0x4800ff00, 0x60006, 0x6000a});
    assert(GPU.InCmd == PS_GPU::INCMD_PLINE);
    GPU_StartFrame(nullptr);
    send({0xa000a, 0x50005000});
    assert(!GPU.InCmd);
    // Embedded tpage changes before dispatch, unlike the earlier draw mode.
    send({0x240000ff, 0x10001, 0, 0x10004, 0x01230000, 0x40001, 0});
    assert(GPU.TexPageX == 192 && GPU.TexMode == 2);
    // Force wrap of actual FIFO indices and queue a pixel across a frame.
    for (int i = 0; i < 35; ++i) send({0});
    GPU.DrawTimeAvail = -1;
    GPU_WriteDMA(0x680000ff);
    GPU_WriteDMA(0x100010);
    assert(GPU.BlitterFIFO.CanRead() == 2);
    GPU_Write(5, 4, 0x03000001);
    GPU_StartFrame(nullptr);
    GPU_Update(10);
    assert(!GPU.BlitterFIFO.CanRead());
    assert(GPU.GPURAM[16][16] == 31);
    // Discarded FIFO words must never be presented as a dispatched draw.
    GPU.DrawTimeAvail = -1;
    GPU_WriteDMA(0x6800ff00);
    GPU_WriteDMA(0x100010);
    GPU_Write(11, 4, 0x01000000);
    send({0x020000ff, 0, 0x00100040});
    assert(GPU.GPURAM[0][0] == 31);
    GPU_Kill();
}
