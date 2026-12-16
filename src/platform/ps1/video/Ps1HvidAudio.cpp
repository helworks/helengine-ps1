#include "platform/ps1/video/Ps1HvidAudio.hpp"

#include "platform/ps1/video/Ps1HvidInterrupts.hpp"
#include "psyqo/hardware/cpu.hh"
#include "common/hardware/dma.h"
#include "common/hardware/spu.h"
#include "common/kernel/events.h"
#include "common/syscalls/syscalls.h"
#include "psyqo/kernel.hh"
#include "psyqo/spu.hh"

namespace helengine::ps1 {

Ps1HvidAudio* volatile Ps1HvidAudio::Owner = nullptr;
bool Ps1HvidAudio::TakeoverHandlerInstalled = false;

Ps1HvidAudio::~Ps1HvidAudio() { Close(); }

unsigned Ps1HvidAudio::DisableInterrupts() {
    return HvidDisableInterrupts();
}

void Ps1HvidAudio::RestoreInterrupts(unsigned status) {
    HvidRestoreInterrupts(status);
}

bool Ps1HvidAudio::Open() {
    if (Opened) return true;
    using namespace psyqo::Hardware::CPU;
    if (Owner || IMask.isSet(IRQ::SPU) || SPU_VOICES[Voice].currentVolume ||
        (DMA_CTRL[DMA_SPU].CHCR & (1u << 24)) || (SPU_CTRL & 0xc000) != 0xc000 ||
        (static_cast<unsigned>(SPU_REVERB_ADDR) * 8 < RamBase + RingBytes)) return false;
    for (unsigned voice = 0; voice < 24; ++voice) {
        if (voice == Voice) continue;
        unsigned start = SPU_VOICES[voice].sampleStartAddr * 8u;
        unsigned repeat = SPU_VOICES[voice].sampleRepeatAddr * 8u;
        if ((start >= RamBase && start < RamBase + RingBytes) ||
            (repeat >= RamBase && repeat < RamBase + RingBytes)) return false;
    }
    if (psyqo::Kernel::isKernelTakenOver()) {
        if (!TakeoverHandlerInstalled) {
            psyqo::Kernel::queueIRQHandler(psyqo::Kernel::IRQ::SPU, []() { Interrupt(); });
            TakeoverHandlerInstalled = true;
        }
    } else {
        Event = syscall_openEvent(EVENT_SPU, 0x1000, EVENT_MODE_CALLBACK, Interrupt);
        if (!Event || Event == 0xffffffffu) { Event = 0; return false; }
        if (!syscall_enableEvent(Event)) { syscall_closeEvent(Event); Event = 0; return false; }
    }
    auto& voice = SPU_VOICES[Voice];
    SavedVoice[0] = voice.volumeLeft; SavedVoice[1] = voice.volumeRight;
    SavedVoice[2] = voice.sampleRate; SavedVoice[3] = voice.sampleStartAddr;
    SavedVoice[4] = voice.adsrLo; SavedVoice[5] = voice.adsrHi;
    SavedVoice[6] = voice.sampleRepeatAddr;
    SavedVoiceFlags[0] = SPU_PITCH_MOD_HIGH & 0x80;
    SavedVoiceFlags[1] = SPU_NOISE_EN_HIGH & 0x80;
    SavedVoiceFlags[2] = SPU_REVERB_EN_HIGH & 0x80;
    SavedIrqAddress = SPU_IRQ_ADDR;
    SavedIrqEnable = SPU_CTRL & 0x40;
    SPU_CTRL &= ~0x40;
    SPU_PITCH_MOD_HIGH &= ~0x80;
    SPU_NOISE_EN_HIGH &= ~0x80;
    SPU_REVERB_EN_HIGH &= ~0x80;
    voice.volumeLeft = 0; voice.volumeRight = 0;
    voice.sampleRate = 0;
    ReadBlocks = 0; WriteBlocks = 0; InterruptBlock = 0; UnderrunCount = 0;
    Running = false; Restart = true; Finished = false;
    Upload(nullptr, RingBytes / 16, 0);
    unsigned status = DisableInterrupts();
    Owner = this;
    Opened = true;
    IReg.clear(IRQ::SPU);
    IMask.set(IRQ::SPU);
    RestoreInterrupts(status);
    return true;
}

unsigned Ps1HvidAudio::FreeBytes() const {
    if (!Opened || Finished) return 0;
    unsigned used = (WriteBlocks - ReadBlocks) * 16;
    return used < CapacityBytes ? CapacityBytes - used : 0;
}

void Ps1HvidAudio::Upload(const std::uint8_t* source, unsigned blocks, unsigned firstBlock) {
    while (blocks) {
        unsigned offset = (firstBlock * 16) & (RingBytes - 1);
        unsigned count = blocks < GuardBytes / 16 ? blocks : GuardBytes / 16;
        unsigned contiguous = (RingBytes - offset) / 16;
        if (count > contiguous) count = contiguous;
        for (unsigned block = 0; block < count; ++block) {
            for (unsigned byte = 0; byte < 16; ++byte)
                Staging[block * 16 + byte] = source ? source[block * 16 + byte] : 0;
            // Loop through the reserved ring, never through an asset's flags.
            Staging[block * 16 + 1] = offset + (block + 1) * 16 == RingBytes ? 3 : 0;
        }
        unsigned control = SPU_CTRL & 0x30;
        unsigned priority = DPCR & 0xf0000;
        psyqo::SPU::dmaWrite(RamBase + offset, Staging, count * 16);
        // The synchronous SDK leaves DMA-write mode selected; return that shared
        // setting and the channel priority to their previous owners.
        SPU_CTRL = (SPU_CTRL & ~0x30) | control;
        psyqo::Kernel::waitForStatus<std::uint16_t>(0x30, control, &SPU_STATUS);
        DPCR = (DPCR & ~0xf0000u) | priority;
        if (source) source += count * 16;
        firstBlock += count;
        blocks -= count;
    }
}

bool Ps1HvidAudio::Queue(const void* adpcm, unsigned bytes) {
    if (!Opened || Finished || !adpcm || !bytes || bytes % 16 || bytes > FreeBytes() ||
        (DMA_CTRL[DMA_SPU].CHCR & (1u << 24))) return false;
    auto* source = static_cast<const std::uint8_t*>(adpcm);
    if ((source[0] >> 4) != 0) return false;
    for (unsigned offset = 0; offset < bytes; offset += 16)
        if (source[offset + 1] || (source[offset] >> 4) > 4 || (source[offset] & 15) > 12) return false;
    // DMA writes also trigger SPU IRQs. With a healthy queue the IRQ target is
    // strictly behind the write region. At low water, freeze the decoder during
    // the short upload so an IRQ on the old silence guard cannot forge progress.
    bool resume = Running && WriteBlocks - ReadBlocks <= GuardBytes / 8;
    if (resume) Pause();
    unsigned first = WriteBlocks;
    Upload(source, bytes / 16, first);
    Upload(nullptr, GuardBytes / 16, first + bytes / 16);
    unsigned status = DisableInterrupts();
    WriteBlocks = first + bytes / 16;
    RestoreInterrupts(status);
    if (resume) Resume();
    return true;
}

void Ps1HvidAudio::ArmInterrupt() {
    unsigned remaining = WriteBlocks - ReadBlocks;
    InterruptBlock = ReadBlocks + (remaining < IrqBlocks ? remaining : IrqBlocks);
    SPU_IRQ_ADDR = (RamBase + ((InterruptBlock * 16) & (RingBytes - 1))) / 8;
    SPU_CTRL |= 0x40;
}

bool Ps1HvidAudio::Play() {
    if (!Opened || ReadBlocks == WriteBlocks) return false;
    unsigned status = DisableInterrupts();
    if (!Running) {
        auto& voice = SPU_VOICES[Voice];
        if (Restart) {
            voice.sampleStartAddr = (RamBase + ((ReadBlocks * 16) & (RingBytes - 1))) / 8;
            voice.sampleRepeatAddr = RamBase / 8;
            voice.adsrLo = 0x000f; // Fast attack, full sustain level.
            voice.adsrHi = 0;      // Sustain increases to the full envelope and stays saturated.
            SPU_KEY_ON_HIGH = 0x80;
            Restart = false;
        }
        Running = true;
        ArmInterrupt();
        voice.volumeLeft = Volume; voice.volumeRight = Volume;
        voice.sampleRate = 0x0800; // 22050 source samples / 44100 DAC samples.
    }
    RestoreInterrupts(status);
    return true;
}

void Ps1HvidAudio::Pause() {
    if (!Opened) return;
    unsigned status = DisableInterrupts();
    SPU_VOICES[Voice].sampleRate = 0;
    if (SPU_STATUS & 0x40) Interrupt();
    SPU_CTRL &= ~0x40;
    psyqo::Hardware::CPU::IReg.clear(psyqo::Hardware::CPU::IRQ::SPU);
    Running = false;
    SPU_VOICES[Voice].volumeLeft = 0; SPU_VOICES[Voice].volumeRight = 0;
    RestoreInterrupts(status);
}

void Ps1HvidAudio::Resume() { (void)Play(); }

void Ps1HvidAudio::SetVolume(unsigned volume) {
    Volume = volume > 0x3fff ? 0x3fff : volume;
    if (Opened && Running) {
        SPU_VOICES[Voice].volumeLeft = Volume;
        SPU_VOICES[Voice].volumeRight = Volume;
    }
}

unsigned Ps1HvidAudio::PlayedSamples() { return ReadBlocks * 28; }
unsigned Ps1HvidAudio::Underruns() const { return UnderrunCount; }

void Ps1HvidAudio::Finish() {
    unsigned status = DisableInterrupts();
    Finished = true;
    RestoreInterrupts(status);
}

void Ps1HvidAudio::Interrupt() {
    auto* owner = Owner;
    if (!owner || !(SPU_STATUS & 0x40)) return;
    SPU_CTRL &= ~0x40;
    psyqo::Hardware::CPU::IReg.clear(psyqo::Hardware::CPU::IRQ::SPU);
    if (!owner->Running) return;
    owner->ReadBlocks = owner->InterruptBlock;
    if (owner->ReadBlocks == owner->WriteBlocks) {
        SPU_VOICES[Voice].sampleRate = 0;
        SPU_VOICES[Voice].volumeLeft = 0; SPU_VOICES[Voice].volumeRight = 0;
        owner->Running = false;
        owner->Restart = true;
        if (!owner->Finished) owner->UnderrunCount = owner->UnderrunCount + 1;
    } else {
        owner->ArmInterrupt();
    }
}

void Ps1HvidAudio::Close() {
    if (!Opened) return;
    Pause();
    unsigned status = DisableInterrupts();
    psyqo::Hardware::CPU::IMask.clear(psyqo::Hardware::CPU::IRQ::SPU);
    Owner = nullptr;
    Opened = false;
    psyqo::SPU::silenceChannels(1u << Voice);
    auto& voice = SPU_VOICES[Voice];
    voice.volumeLeft = SavedVoice[0]; voice.volumeRight = SavedVoice[1];
    voice.sampleRate = SavedVoice[2]; voice.sampleStartAddr = SavedVoice[3];
    voice.adsrLo = SavedVoice[4]; voice.adsrHi = SavedVoice[5];
    voice.sampleRepeatAddr = SavedVoice[6];
    SPU_PITCH_MOD_HIGH = (SPU_PITCH_MOD_HIGH & ~0x80) | SavedVoiceFlags[0];
    SPU_NOISE_EN_HIGH = (SPU_NOISE_EN_HIGH & ~0x80) | SavedVoiceFlags[1];
    SPU_REVERB_EN_HIGH = (SPU_REVERB_EN_HIGH & ~0x80) | SavedVoiceFlags[2];
    SPU_IRQ_ADDR = SavedIrqAddress;
    SPU_CTRL = (SPU_CTRL & ~0x40) | SavedIrqEnable;
    RestoreInterrupts(status);
    if (Event) { syscall_closeEvent(Event); Event = 0; }
    ReadBlocks = 0; WriteBlocks = 0; InterruptBlock = 0; UnderrunCount = 0;
    Finished = false; Restart = true;
}

} // namespace helengine::ps1
