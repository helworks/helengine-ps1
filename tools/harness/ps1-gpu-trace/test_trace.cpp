// Reuse the clock/device stubs from the hardware profile harness. The only
// GPU implementation linked here must be the instrumented Mednafen gpu.cpp.
#include "psx.h"
#include <string>
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wreturn-type"
#define main unused_clock_test
#include "../hardware-profiles/ps1/test_gpu_core.cpp"
#undef main
#pragma GCC diagnostic pop

int main(int argc, char** argv)
{
    assert(EmucapProfile.Configure(std::getenv("EMUCAP_PSX_PROFILE")));
    GPU_Init(false);
    GPU_Power();
    GPU_Write(0, 4, 0x04000002); // GP1 DMA direction. Preserve the command byte.
    GPU_StartFrame(nullptr);
    GPU_Write(7, 0, 0x020000ff); // GP0 fill split between CPU and DMA.
    GPU_WriteDMA(0);
    GPU_WriteDMA((16u << 16) | 64u);
    assert(GPU.GPURAM[0][0] == 31 && GPU.GPURAM[15][63] == 31);
    assert(GPU.DrawTimeAvail < 0);
    GPU_StartFrame(nullptr);
    if (argc > 1 && std::string(argv[1]) == "overflow") {
        // No clocks between submissions. Force the real WriteCB overflow path.
        for (int i = 0; i < 32; ++i) GPU_WriteDMA(0x02000000);
        assert(GPU.BlitterFIFO.CanRead() < 32);
    }
    GPU_Write(1, 4, 0x01000000); // GP1 clear command buffer
    assert(GPU.BlitterFIFO.CanRead() == 0);
    GPU_Write(2, 1, 0x1234);     // CPU byte-lane adjustment -> 0x123400
    if (argc == 1 || std::string(argv[1]) != "atexit") GPU_Kill();
}
