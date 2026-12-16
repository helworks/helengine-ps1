#pragma once

#include "psyqo/cdrom-device.hh"

namespace helengine::ps1 {

/// <summary>Controller command phases; zero is reserved by the PSYQo action interface.</summary>
enum class Ps1DiscStreamState : std::uint8_t {
    IDLE, SETLOC, SETMODE, READ, READING, PAUSE, PAUSE_ACK, PARKED
};

/// <summary>Exclusively owns a PSYQo CD device while streaming an already located file through fixed RAM.</summary>
/// <remarks>Prepare/reset the device and finish ISO lookup before Open. Call Pump regularly on the main thread.
/// The ring accepts 2048-byte sectors at 1x or 2x without issuing a command per sector.
/// The object must outlive asynchronous Close; pump until the device becomes idle before destroying it.</remarks>
class Ps1DiscStream final : private psyqo::CDRomDevice::Action<Ps1DiscStreamState> {
public:
    /// <summary>Binds a prepared physical drive without allocating memory or issuing commands.</summary>
    explicit Ps1DiscStream(psyqo::CDRomDevice& device);
    /// <summary>Requires the outstanding Close callback to have completed before destroying action storage.</summary>
    ~Ps1DiscStream();
    /// <summary>Action callbacks and DMA addresses bind this object to one stable address.</summary>
    Ps1DiscStream(const Ps1DiscStream&) = delete;
    /// <summary>Action callbacks and DMA addresses cannot be reassigned to another object.</summary>
    Ps1DiscStream& operator=(const Ps1DiscStream&) = delete;

    /// <summary>Reserves an idle drive and asynchronously begins the nonempty file range, using absolute ISO LBA.</summary>
    bool Open(unsigned firstSector, unsigned byteLength);
    /// <summary>Streams at 1x or 2x into a caller-owned, aligned power-of-two ring until Close completes.</summary>
    bool Open(unsigned firstSector, unsigned byteLength, unsigned* ring, unsigned ringBytes, unsigned speed);
    /// <summary>Repositions the reserved drive to a new contiguous extent after its last sector was consumed.</summary>
    bool NextRange(unsigned lba, unsigned sectors);
    /// <summary>Raw HSync of the first completed DMA in the current range, valid after data publication.</summary>
    unsigned FirstTick() const { return FirstArrival; }
    /// <summary>Raw HSync of the last completed DMA.</summary>
    unsigned LastTick() const { return LastArrival; }
    /// <summary>Largest DMA gap within or across ranges, in HSync ticks.</summary>
    unsigned WorstGap() const { return Gap; }
    /// <summary>High water in bytes, sampled before the foreground consumer runs.</summary>
    unsigned PeakBytes() const { return HighWater; }
    /// <summary>Counts full-ring pauses independent of EOF and explicit seeks.</summary>
    unsigned FullStops() const { return FullCount; }
    /// <summary>HSync ticks spent servicing ready-sector DMA, including the hardware wait.</summary>
    unsigned DmaTicks() const { return BusyTicks; }
    /// <summary>Returns immediately readable file bytes; excludes sector padding and bytes pending a seek.</summary>
    unsigned Available() const;
    /// Monotonic physical data-sector counter, including reads performed for seeking.
    unsigned Transferred() const { return TransferBytes; }
    /// Storage held until the final controller callback has released the DMA destination.
    unsigned WorkspaceBytes() const { return Buffer ? RingBytes : 0; }
    /// <summary>Copies all requested bytes, or consumes nothing when fewer bytes are ready. Maximum request is 20480.</summary>
    bool Read(void* destination, unsigned bytes);
    /// <summary>Visit a ready, contiguous range without copying it. The bytes
    /// stay pinned until the callback succeeds. A short range, ring wrap or
    /// rejected callback consumes nothing. Use Read for ranges that wrap.
    /// The callback must not retain the pointer or reenter this stream.</summary>
    template<class Visitor>
    bool ReadContiguous(unsigned bytes, Visitor&& visit) {
        if (!bytes || bytes > MaximumReadBytes || Available() < bytes) return false;
        const unsigned cursor = Consumed;
        const unsigned start = cursor & (RingBytes - 1);
        if (bytes > RingBytes - start) return false;
        const std::uint8_t* data = Buffer + start;
        if (!visit(data) || Consumed != cursor || !Opened || Failure || SeekPending) return false;
        PublishRead(cursor + bytes);
        return true;
    }
    /// <summary>Reports that asynchronous Close has released this action and its callback storage.</summary>
    bool Closed() const;
    /// <summary>Reports controller errors or an unexpected controller state until the next successful Open.</summary>
    bool Failed() const;
    /// <summary>Dispatches PSYQo callbacks and resumes a parked stream after seeking or freeing half the ring.</summary>
    void Pump();
    /// <summary>Asynchronously pauses and releases the drive; Open fails until Pump completes this operation.</summary>
    void Close();
    /// <summary>Queues an absolute file byte offset aligned to 2048; unread bytes are discarded after the drive pauses.</summary>
    bool Seek(unsigned byteOffset);

private:
    /// <summary>Release the input range to the CD DMA producer after its last CPU read.</summary>
    void PublishRead(unsigned next);
    /// <summary>Physical sector size in 2x data mode.</summary>
    static constexpr unsigned SectorBytes = 2048;
    /// <summary>Power-of-two capacity; large batches amortize physical-drive pause and restart latency.</summary>
    unsigned RingBytes = 128 * 1024;
    unsigned Speed = 2;
    bool OwnsRing = false;
    volatile unsigned FirstArrival = 0, LastArrival = 0, Gap = 0;
    volatile unsigned HighWater = 0, FullCount = 0, BusyTicks = 0;
    /// <summary>Installs an idle device action with an already allocated ring.</summary>
    bool BeginRange(unsigned firstSector, unsigned byteLength);
    /// <summary>Free capacity required to restart after backpressure, avoiding short read/pause cycles.</summary>
    unsigned ResumeBytes = RingBytes / 2;
    /// <summary>Maximum HVID packet size accepted by one atomic consumer request.</summary>
    static constexpr unsigned MaximumReadBytes = 10 * SectorBytes;

    /// <summary>Sends a location command for NextOffset without relinquishing the action reservation.</summary>
    void StartReading();
    /// <summary>Sends one pause command after the previously issued command has been acknowledged.</summary>
    void PauseReading();
    /// <summary>DMA-transfers a ready sector and publishes it only after the transfer completes.</summary>
    bool dataReady(const psyqo::CDRomDevice::Response& response) override;
    /// <summary>Completes a pause, retaining the reservation unless Close requested release.</summary>
    bool complete(const psyqo::CDRomDevice::Response& response) override;
    /// <summary>Advances command acknowledgements without main-thread callback traffic per sector.</summary>
    bool acknowledge(const psyqo::CDRomDevice::Response& response) override;
    /// <summary>Reports a premature physical end of data as a failed action.</summary>
    bool end(const psyqo::CDRomDevice::Response& response) override;
    /// <summary>Stops the drive after an invalid controller transition before releasing the action.</summary>
    bool FailAction();

    /// <summary>Prepared drive reserved by this action until the close completion callback runs.</summary>
    psyqo::CDRomDevice& Device;
    /// <summary>DMA-aligned sector ring owned only during one open operation.</summary>
    std::uint8_t* Buffer = nullptr;
    /// <summary>Absolute first sector from ISO9660 lookup.</summary>
    unsigned FirstSector = 0;
    /// <summary>Exact byte length, excluding the last physical sector's padding.</summary>
    unsigned ByteLength = 0;
    /// <summary>Next file byte to fetch, bounded by ByteLength.</summary>
    volatile unsigned NextOffset = 0;
    /// <summary>Monotonic producer cursor published by the CD ISR after DMA completion.</summary>
    volatile unsigned Produced = 0;
    /// Sector bytes delivered by DMA since opening the file.
    volatile unsigned TransferBytes = 0;
    /// <summary>Monotonic consumer cursor published only after copying a complete request.</summary>
    volatile unsigned Consumed = 0;
    /// <summary>Pending absolute file offset applied once the controller is parked.</summary>
    unsigned SeekOffset = 0;
    /// <summary>True while PSYQo may still call this action or its completion callback.</summary>
    volatile bool Registered = false;
    /// <summary>True while callers may consume bytes from the selected range.</summary>
    volatile bool Opened = false;
    /// <summary>Requests release after any in-flight command reaches a safe boundary.</summary>
    volatile bool Closing = false;
    /// <summary>Prevents reading the old ring while an asynchronous seek is pending.</summary>
    volatile bool SeekPending = false;
    /// <summary>Sticky controller failure for the current open operation.</summary>
    volatile bool Failure = false;
};

} // namespace helengine::ps1
