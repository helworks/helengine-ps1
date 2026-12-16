/*
 * MDEC register sequencing adapted from Nugget's mdecplayer example.
 * MIT License
 * Copyright (c) 2026 PCSX-Redux authors
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */
#include "platform/ps1/video/Ps1HvidVideo.hpp"

#include "psyqo/alloc.h"
#include "common/hardware/counters.h"
#include "common/hardware/dma.h"
#include "common/hardware/hwregs.h"
#include "common/syscalls/syscalls.h"
#include "psyqo/gpu.hh"
#include "psyqo/kernel.hh"

extern "C" {
#include "bsdec/bsdec.h"
}

namespace helengine::ps1 {
namespace {
#define HVID_MDEC0 HW_U32(0x1f801820)
#define HVID_MDEC1 HW_U32(0x1f801824)
constexpr unsigned Busy = 0x01000000;
constexpr unsigned SpinLimit = 2000000;
constexpr unsigned TimeoutHblanks = 15625; // approximately one second

unsigned Elapsed(std::uint16_t since) {
    return static_cast<std::uint16_t>(COUNTERS[1].value - since) * 64u;
}

// Standard MPEG intra quantization matrix in zigzag order, DC=2.
// Hardware parameters, shared by both luma and chroma in the BS v2 profile.
alignas(4) const std::uint8_t Quant[128] = {
    2,16,16,19,16,19,22,22,22,22,22,22,26,24,26,27,
    27,27,26,26,26,26,27,27,27,29,29,29,34,34,34,29,
    29,29,27,27,29,29,32,32,34,34,37,38,37,35,35,34,
    35,38,38,40,40,40,48,48,46,46,56,56,58,69,69,83,
    2,16,16,19,16,19,22,22,22,22,22,22,26,24,26,27,
    27,27,26,26,26,26,27,27,27,29,29,29,34,34,34,29,
    29,29,27,27,29,29,32,32,34,34,37,38,37,35,35,34,
    35,38,38,40,40,40,48,48,46,46,56,56,58,69,69,83,
};

// Canonical MDEC IDCT coefficients, also used by Nugget's roundtrip rig.
// Unsigned storage preserves the two's-complement bit patterns sent by DMA.
alignas(4) const std::uint16_t Scale[64] = {
    0x5a82,0x5a82,0x5a82,0x5a82,0x5a82,0x5a82,0x5a82,0x5a82,
    0x7d8a,0x6a6d,0x471c,0x18f8,0xe707,0xb8e3,0x9592,0x8275,
    0x7641,0x30fb,0xcf04,0x89be,0x89be,0xcf04,0x30fb,0x7641,
    0x6a6d,0xe707,0x8275,0xb8e3,0x471c,0x7d8a,0x18f8,0x9592,
    0x5a82,0xa57d,0xa57d,0x5a82,0x5a82,0xa57d,0xa57d,0x5a82,
    0x471c,0x8275,0x18f8,0x6a6d,0x9592,0xe707,0x7d8a,0xb8e3,
    0x30fb,0x89be,0x7641,0xcf04,0xcf04,0x7641,0x89be,0x30fb,
    0x18f8,0xb8e3,0x6a6d,0x8275,0x7d8a,0x9592,0x471c,0xe707,
};
}

bool Ps1HvidVideo::Open(unsigned width, unsigned height, unsigned packetLimit) {
    Close();
    if (!width || !height || width > 320 || height > 240 || (width & 15) || (height & 15)) return false;
    Width = width;
    Height = height;
    // Six blocks per macroblock, at most 64 coefficients plus EOB per block.
    // Keep the final DMA block in bounds even for the maximum-sized frame.
    // DC consumes ten bits, EOB two, and the shortest signed AC three.
    // Each DC/EOB pair leaves at least six spare bits, so three bits per
    // emitted halfword also bounds the complete stream, before DMA rounding.
    const unsigned geometryLimit = (width / 16) * (height / 16) * 6 * 65;
    const unsigned bitLimit = packetLimit * 8 / 3;
    RlCapacity = ((geometryLimit < bitLimit ? geometryLimit : bitLimit) + 63) & ~63u;
    Pixels = static_cast<std::uint16_t*>(psyqo_malloc(width * height * sizeof(std::uint16_t)));
    RunLevels = static_cast<std::uint16_t*>(psyqo_malloc(RlCapacity * sizeof(std::uint16_t)));
    if (!Pixels || !RunLevels) { Close(); return false; }
    // Borrow only channels 0 and 1; preserve GPU/CD/SPU channel control.
    if ((DMA_CTRL[DMA_MDECIN].CHCR | DMA_CTRL[DMA_MDECOUT].CHCR) & Busy) {
        Close();
        return false;
    }
    SavedDmaControl = DPCR & 0xff;
    DPCR = (DPCR & ~0xffu) | 0x88u;
    OwnsDma = true;
    return true;
}

void Ps1HvidVideo::Abort() {
    DMA_CTRL[DMA_MDECIN].CHCR = 0;
    DMA_CTRL[DMA_MDECOUT].CHCR = 0;
    HVID_MDEC1 = 0x80000000;
    psyqo::Kernel::dmaAcquireBarrier();
}

bool Ps1HvidVideo::Fail(const char* stage) {
    ramsyscall_printf("HVID_MDEC_ERROR stage=%s status=%08x dma0=%08x dma1=%08x\n", stage,
        HVID_MDEC1, DMA_CTRL[DMA_MDECIN].CHCR, DMA_CTRL[DMA_MDECOUT].CHCR);
    Abort();
    return false;
}

bool Ps1HvidVideo::WaitDma(unsigned channel) {
    const std::uint16_t begin = COUNTERS[1].value;
    for (unsigned spin = 0; spin < SpinLimit; ++spin) {
        if ((DMA_CTRL[channel].CHCR & Busy) == 0) {
            psyqo::Kernel::dmaAcquireBarrier();
            return true;
        }
        if (static_cast<std::uint16_t>(COUNTERS[1].value - begin) >= TimeoutHblanks) break;
        if ((spin & 255u) == 0) psyqo::Kernel::Internal::pumpCallbacks();
    }
    return false;
}

bool Ps1HvidVideo::ResetTables() {
    // BS carries DMA padding. Hardware can finish all pixels with DMA0 still
    // busy, so reset before every frame, in the quiet interval after GPU upload.
    Abort();
    for (volatile unsigned i = 0; i < 2000; i = i + 1) {}
    HVID_MDEC1 = 0x60000000;
    for (volatile unsigned i = 0; i < 2000; i = i + 1) {}
    HVID_MDEC0 = 0x40000001;
    DMA_CTRL[DMA_MDECIN].MADR = reinterpret_cast<std::uintptr_t>(Quant);
    DMA_CTRL[DMA_MDECIN].BCR = (32u << 16) | 1;
    psyqo::Kernel::dmaReleaseBarrier();
    DMA_CTRL[DMA_MDECIN].CHCR = 0x01000201;
    if (!WaitDma(DMA_MDECIN)) return Fail("quant");
    HVID_MDEC0 = 0x60000000;
    DMA_CTRL[DMA_MDECIN].MADR = reinterpret_cast<std::uintptr_t>(Scale);
    DMA_CTRL[DMA_MDECIN].BCR = (32u << 16) | 1;
    psyqo::Kernel::dmaReleaseBarrier();
    DMA_CTRL[DMA_MDECIN].CHCR = 0x01000201;
    if (!WaitDma(DMA_MDECIN)) return Fail("scale");
    return true;
}

bool Ps1HvidVideo::Decode(const void* bs, unsigned size, unsigned x, unsigned y) {
    DecodeUs = DmaUs = 0;
    if (!OwnsDma || !bs || size < 8 || (size & 1) || (reinterpret_cast<std::uintptr_t>(bs) & 1) ||
        x > 1024 - Width || y > 512 - Height) return false;
    const auto* bytes = static_cast<const std::uint8_t*>(bs);
    const unsigned words = bytes[0] | (static_cast<unsigned>(bytes[1]) << 8);
    if (bytes[2] != 0 || bytes[3] != 0x38 || bytes[6] != 2 || bytes[7] != 0 ||
        bytes[5] != 0 || bytes[4] > 63 || words == 0 || (words & 31) || words * 2 > RlCapacity) return false;

    const std::uint16_t cpuStart = COUNTERS[1].value;
    const BsdecResult decoded = bsdecFrame(bs, size, RunLevels, RlCapacity);
    DecodeUs = Elapsed(cpuStart);
    const unsigned expectedBlocks = (Width / 16) * (Height / 16) * 6;
    // bsdec expands until the RL budget runs out. The terminal 0x1ff can be
    // read as one more DC when all real blocks already fill that budget.
    // Never accept a complete extra block or a truncated picture.
    const bool complete = decoded.blocks == expectedBlocks &&
        (decoded.error == BSDEC_OK || decoded.error == BSDEC_OVERLONG);
    if (!complete) {
        ramsyscall_printf("HVID_BS_ERROR status=%u blocks=%u expected=%u\n",
            decoded.error, decoded.blocks, expectedBlocks);
        return false;
    }

    const std::uint16_t dmaStart = COUNTERS[1].value;
    // Uploads must not collide with the renderer's previous linked list.
    Gpu.waitChainIdle();
    if (!ResetTables()) { DmaUs = Elapsed(dmaStart); return false; }
    HVID_MDEC0 = decoded.mdecCommand;
    DMA_CTRL[DMA_MDECIN].MADR = reinterpret_cast<std::uintptr_t>(RunLevels);
    DMA_CTRL[DMA_MDECIN].BCR = (words / 32 << 16) | 32;
    psyqo::Kernel::dmaReleaseBarrier();
    DMA_CTRL[DMA_MDECIN].CHCR = 0x01000201;
    DMA_CTRL[DMA_MDECOUT].MADR = reinterpret_cast<std::uintptr_t>(Pixels);
    DMA_CTRL[DMA_MDECOUT].BCR = ((Width * Height / 2 / 32) << 16) | 32;
    psyqo::Kernel::dmaReleaseBarrier();
    DMA_CTRL[DMA_MDECOUT].CHCR = 0x01000200;
    // Arm BOTH channels before waiting: waiting for input first deadlocks on
    // silicon. Output is frame completion; input padding may remain unconsumed.
    if (!WaitDma(DMA_MDECOUT)) {
        DmaUs = Elapsed(dmaStart);
        return Fail("decode");
    }
    DMA_CTRL[DMA_MDECIN].CHCR = 0;
    psyqo::Kernel::dmaAcquireBarrier();
    // The MDEC's contiguous 16-wide columns are already GPU rects. No swizzle
    // copy, temporary vectors, per-frame allocation or callback allocation.
    for (unsigned column = 0; column < Width / 16; ++column) {
        const psyqo::Rect region{
            static_cast<std::int16_t>(x + column * 16), static_cast<std::int16_t>(y),
            16, static_cast<std::int16_t>(Height)};
        Gpu.uploadToVRAM(Pixels + column * 16 * Height, region);
    }
    DmaUs = Elapsed(dmaStart);
    return true;
}

void Ps1HvidVideo::Close() {
    if (OwnsDma) {
        Abort();
        DPCR = (DPCR & ~0xffu) | SavedDmaControl;
        OwnsDma = false;
    }
    psyqo_free(Pixels);
    psyqo_free(RunLevels);
    Pixels = RunLevels = nullptr;
    Width = Height = RlCapacity = 0;
    DecodeUs = DmaUs = 0;
}

} // namespace helengine::ps1
