#pragma once

#include <cstdint>

namespace psyqo { class GPU; }

namespace helengine::ps1 {

/** Synchronous BS v2 -> MDEC -> RGB555 VRAM adapter, independent of generated Core.
 * Input uses standard PS1 quant/IDCT tables and column-major macroblocks.
 * Open allocates bounded workspace once; Decode performs no heap allocation.
 * Caller owns display/VRAM placement and must fence its GPU chain before Decode.
 * DMA0/1 are exclusively borrowed from Open through Close. Do not call reentrantly.
 */
class Ps1HvidVideo final {
public:
    explicit Ps1HvidVideo(psyqo::GPU& gpu) : Gpu(gpu) {}
    ~Ps1HvidVideo() { Close(); }
    Ps1HvidVideo(const Ps1HvidVideo&) = delete;
    Ps1HvidVideo& operator=(const Ps1HvidVideo&) = delete;

    bool Open(unsigned width, unsigned height, unsigned packetLimit);
    bool Decode(const void* bs, unsigned size, unsigned x, unsigned y);
    void Close();
    /// Heap payload bytes occupied by the two decoder workspaces, excluding allocator headers.
    unsigned WorkspaceBytes() const { return 2 * (Width * Height + RlCapacity); }

    // Most recent call: CPU VLC, then reset/MDEC/VRAM time. Resolution is 64 us.
    // Counter 1 must remain in PSYQo's free-running HBlank mode.
    unsigned DecodeUs = 0;
    unsigned DmaUs = 0;

private:
    bool ResetTables();
    bool WaitDma(unsigned channel);
    bool Fail(const char* stage);
    void Abort();

    psyqo::GPU& Gpu;
    std::uint16_t* Pixels = nullptr;
    std::uint16_t* RunLevels = nullptr;
    unsigned Width = 0;
    unsigned Height = 0;
    unsigned RlCapacity = 0;
    std::uint32_t SavedDmaControl = 0;
    bool OwnsDma = false;
};

} // namespace helengine::ps1
