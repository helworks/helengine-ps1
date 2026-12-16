#pragma once

#include <cstdint>

namespace helengine::ps1 {

/// <summary>
/// Streams HVID mono 22050 Hz SPU ADPCM through voice 23 and reserved sound RAM
/// 0x70000..0x77fff. Call after PSYQo startup, on the main thread. Other audio users
/// must reserve that voice/RAM and leave the SPU IRQ to this object while open.
/// IRQ progress has at most 224 source samples of granularity, independent of video.
/// </summary>
class Ps1HvidAudio {
public:
    /// <summary>Total SPU RAM reserved by an open stream, including both guards.</summary>
    static constexpr unsigned RingBytes = 32768;
    /// <summary>Constructs a closed, allocation-free stream.</summary>
    Ps1HvidAudio() = default;
    /// <summary>Releases the voice and interrupt before the object disappears.</summary>
    ~Ps1HvidAudio();
    /// <summary>A stream owns hardware and cannot be copied.</summary>
    Ps1HvidAudio(const Ps1HvidAudio&) = delete;
    /// <summary>A stream owns hardware and cannot be assigned.</summary>
    Ps1HvidAudio& operator=(const Ps1HvidAudio&) = delete;
    /// <summary>Reserves the profile's voice/RAM/IRQ; refuses active conflicts.</summary>
    bool Open();
    /// <summary>Returns immediately writable bytes, rounded to ADPCM blocks.</summary>
    unsigned FreeBytes() const;
    /// Sealing a stream blocks new writes but does not change its buffered payload.
    unsigned BufferedBytes() const { return Opened ? (WriteBlocks - ReadBlocks) * 16 : 0; }
    /// <summary>
    /// Copies whole 16-byte ADPCM blocks synchronously by DMA; accepts unaligned
    /// input, requires flags zero and predictor zero in the first block of each
    /// packet, and leaves input reusable on return. Returns false without queuing
    /// for invalid input, insufficient space, sealed streams or an occupied DMA.
    /// </summary>
    bool Queue(const void* adpcm, unsigned bytes);
    /// <summary>Starts prefilled audio, resumes a pause, or restarts after starvation.</summary>
    bool Play();
    /// <summary>Freezes the voice's pitch and its hardware sample position.</summary>
    void Pause();
    /// <summary>Resumes paused audio; an empty stream remains stopped.</summary>
    void Resume();
    /// <summary>Sets this voice's stereo output gain, clamped to 0..0x3fff.</summary>
    void SetVolume(unsigned volume);
    /// <summary>Returns source samples consumed, measured at real SPU read IRQs.</summary>
    unsigned PlayedSamples();
    /// <summary>Seals the queue; the final IRQ stops exactly at the last ADPCM block.</summary>
    void Finish();
    /// <summary>Counts queue exhaustion before Finish, once per starvation.</summary>
    unsigned Underruns() const;
    /// <summary>Stops audio and releases resources; Open resets all progress counters.</summary>
    void Close();

private:
    /// <summary>Sound RAM reserved by the first PS1 HVID profile.</summary>
    static constexpr unsigned RamBase = 0x70000;
    /// <summary>Guard space keeps DMA writes away from the decoder's prefetched blocks.</summary>
    static constexpr unsigned GuardBytes = 256;
    /// <summary>Maximum published payload, excluding guard and decoder safety space.</summary>
    static constexpr unsigned CapacityBytes = RingBytes - GuardBytes * 2;
    /// <summary>PS1 voice exclusively reserved while the stream is open.</summary>
    static constexpr unsigned Voice = 23;
    /// <summary>Maximum blocks between SPU read interrupts (224 samples).</summary>
    static constexpr unsigned IrqBlocks = 8;
    /// <summary>Live owner used by a lifetime-safe, capture-free IRQ callback.</summary>
    static Ps1HvidAudio* volatile Owner;
    /// <summary>Whether the permanent takeover-kernel dispatcher has been installed.</summary>
    static bool TakeoverHandlerInstalled;
    /// <summary>Services read IRQs without allocations, DMA or main-loop callbacks.</summary>
    static void Interrupt();
    /// <summary>Arms the next group boundary, or the exact queue end.</summary>
    void ArmInterrupt();
    /// <summary>Copies and patches ring flags using the object's aligned DMA staging.</summary>
    void Upload(const std::uint8_t* source, unsigned blocks, unsigned firstBlock);
    /// <summary>Restores the caller's COP0 interrupt state after a short critical section.</summary>
    static void RestoreInterrupts(unsigned status);
    /// <summary>Saves and disables CPU interrupts without enabling a previously disabled caller.</summary>
    static unsigned DisableInterrupts();
    /// <summary>Aligned staging avoids caller alignment and per-frame allocations.</summary>
    alignas(4) std::uint8_t Staging[GuardBytes] = {};
    /// <summary>Absolute count of completely consumed ADPCM blocks.</summary>
    volatile unsigned ReadBlocks = 0;
    /// <summary>Absolute count of fully uploaded ADPCM blocks.</summary>
    volatile unsigned WriteBlocks = 0;
    /// <summary>Absolute block boundary currently programmed in IRQA.</summary>
    volatile unsigned InterruptBlock = 0;
    /// <summary>Number of unexpected end-of-queue stops.</summary>
    volatile unsigned UnderrunCount = 0;
    /// <summary>Whether hardware ownership has been acquired.</summary>
    bool Opened = false;
    /// <summary>Whether the reserved voice is currently advancing.</summary>
    volatile bool Running = false;
    /// <summary>Whether the next start must key on a fresh packet after starvation.</summary>
    volatile bool Restart = true;
    /// <summary>Whether the caller has declared the final packet.</summary>
    volatile bool Finished = false;
    /// <summary>Requested gain, including while paused or starved.</summary>
    unsigned Volume = 0x3fff;
    /// <summary>Retail-kernel event handle; zero when using kernel takeover.</summary>
    unsigned Event = 0;
    /// <summary>IRQ address to restore without disturbing other SPU settings.</summary>
    unsigned SavedIrqAddress = 0;
    /// <summary>Original SPU IRQ enable bit.</summary>
    unsigned SavedIrqEnable = 0;
    /// <summary>Original voice pitch/noise/reverb enable bits.</summary>
    unsigned SavedVoiceFlags[3] = {};
    /// <summary>Original idle voice register values, excluding its read-only envelope.</summary>
    unsigned SavedVoice[7] = {};
};

} // namespace helengine::ps1
