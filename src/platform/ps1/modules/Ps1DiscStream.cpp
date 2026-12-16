#include "platform/ps1/modules/Ps1DiscStream.hpp"
#include "platform/ps1/video/Ps1HvidInterrupts.hpp"

#include "common/psxlibc/string.h"

#include "common/hardware/dma.h"
#include "common/hardware/counters.h"
#include "psyqo/hardware/cdrom.hh"
#include "psyqo/hardware/sbus.hh"
#include "psyqo/kernel.hh"
#include "psyqo/alloc.h"
#include "psyqo/msf.hh"

namespace helengine::ps1 {

Ps1DiscStream::Ps1DiscStream(psyqo::CDRomDevice& device)
    : Action("Ps1DiscStream"), Device(device) {}

Ps1DiscStream::~Ps1DiscStream() {
    psyqo::Kernel::assert(!Registered, "Ps1DiscStream destroyed before asynchronous Close completed");
}

bool Ps1DiscStream::Open(unsigned firstSector, unsigned byteLength) {
    if (Registered || byteLength == 0 || !Device.isIdle()) return false;
    const unsigned sectors = ((byteLength - 1) / SectorBytes) + 1;
    if (firstSector > 0xffffffffu - sectors - 150u) return false;
    Speed = 2;
    RingBytes = 128 * 1024;
    OwnsRing = true;
    Buffer = static_cast<std::uint8_t*>(psyqo_malloc(RingBytes));
    if (!Buffer) return false;
    return BeginRange(firstSector, byteLength);
}

bool Ps1DiscStream::Open(unsigned lba, unsigned bytes, unsigned* ring, unsigned capacity, unsigned speed) {
    if (Registered || !Device.isIdle() || !bytes || !ring || (reinterpret_cast<std::uintptr_t>(ring) & 3) ||
        capacity < 2 * SectorBytes || (capacity & (capacity - 1)) || (speed != 1 && speed != 2) ||
        lba > 0xffffffffu - (bytes - 1) / SectorBytes - 151u) return false;
    OwnsRing = false;
    Buffer = reinterpret_cast<std::uint8_t*>(ring);
    RingBytes = capacity;
    Speed = speed;
    return BeginRange(lba, bytes);
}

bool Ps1DiscStream::NextRange(unsigned lba, unsigned sectors) {
    if (!Opened || SeekPending || Failure || Closing || NextOffset != ByteLength || Available() ||
        !sectors || sectors > 0xffffffffu / SectorBytes || lba > 0xffffffffu - sectors - 150u) return false;
    const auto status = HvidDisableInterrupts();
    FirstSector = lba;
    ByteLength = sectors * SectorBytes;
    FirstArrival = 0;
    SeekOffset = 0;
    SeekPending = true;
    HvidRestoreInterrupts(status);
    Pump();
    return true;
}

bool Ps1DiscStream::BeginRange(unsigned firstSector, unsigned byteLength) {
    ResumeBytes = RingBytes / 2;
    FirstArrival = 0;
    LastArrival = 0;
    Gap = 0;
    HighWater = 0;
    FullCount = 0;
    BusyTicks = 0;

    const auto interruptStatus = HvidDisableInterrupts();
    psyqo::Kernel::dmaAcquireBarrier();
    if (!Device.isIdle()) {
        psyqo::Kernel::dmaReleaseBarrier();
        HvidRestoreInterrupts(interruptStatus);
        if (OwnsRing) psyqo_free(Buffer);
        Buffer = nullptr;
        return false;
    }
    FirstSector = firstSector;
    TransferBytes = 0;
    ByteLength = byteLength;
    NextOffset = 0;
    Produced = 0;
    Consumed = 0;
    SeekPending = false;
    Failure = false;
    Closing = false;
    Opened = true;
    Registered = true;
    registerMe(&Device);
    setCallback([this](bool success) {
        // PSYQo dispatches completion on the main thread after the last sector DMA.
        if (OwnsRing) psyqo_free(Buffer);
        Buffer = nullptr;
        if (!success) Failure = true;
        Opened = false;
        Closing = false;
        SeekPending = false;
        Registered = false;
    });
    StartReading();
    psyqo::Kernel::dmaReleaseBarrier();
    HvidRestoreInterrupts(interruptStatus);
    return true;
}

unsigned Ps1DiscStream::Available() const {
    if (!Opened || Failure || SeekPending) return 0;
    const unsigned produced = Produced;
    psyqo::Kernel::dmaAcquireBarrier();
    return produced - Consumed;
}

bool Ps1DiscStream::Read(void* destination, unsigned bytes) {
    if (!Opened || Failure || SeekPending || bytes > MaximumReadBytes ||
        (destination == nullptr && bytes != 0) || Available() < bytes) return false;
    if (bytes == 0) return true;
    const unsigned consumed = Consumed;
    const unsigned start = consumed & (RingBytes - 1);
    const unsigned contiguous = RingBytes - start;
    const unsigned first = bytes < contiguous ? bytes : contiguous;
    memcpy(destination, Buffer + start, first);
    if (first != bytes) {
        memcpy(static_cast<std::uint8_t*>(destination) + first, Buffer, bytes - first);
    }
    PublishRead(consumed + bytes);
    return true;
}

void Ps1DiscStream::PublishRead(unsigned next) {
    psyqo::Kernel::dmaReleaseBarrier();
    Consumed = next;
}

bool Ps1DiscStream::Closed() const {
    return !Registered;
}

bool Ps1DiscStream::Failed() const {
    return Failure;
}

void Ps1DiscStream::Pump() {
    psyqo::Kernel::Internal::pumpCallbacks();
    if (!Registered) return;

    const auto interruptStatus = HvidDisableInterrupts();
    psyqo::Kernel::dmaAcquireBarrier();
    const auto state = getState();
    if (Closing) {
        if (state == Ps1DiscStreamState::PARKED || state == Ps1DiscStreamState::READING) PauseReading();
    } else if (SeekPending) {
        if (state == Ps1DiscStreamState::READING) {
            PauseReading();
        } else if (state == Ps1DiscStreamState::PARKED) {
            Produced = 0;
            Consumed = 0;
            NextOffset = SeekOffset;
            SeekPending = false;
            if (NextOffset < ByteLength) StartReading();
        }
    } else if (state == Ps1DiscStreamState::PARKED && NextOffset < ByteLength &&
               RingBytes - (Produced - Consumed) >= ResumeBytes) {
        StartReading();
    }
    psyqo::Kernel::dmaReleaseBarrier();
    HvidRestoreInterrupts(interruptStatus);
}

void Ps1DiscStream::Close() {
    if (!Registered) {
        Opened = false;
        return;
    }
    const auto interruptStatus = HvidDisableInterrupts();
    psyqo::Kernel::dmaAcquireBarrier();
    Opened = false;
    Closing = true;
    SeekPending = false;
    const auto state = getState();
    if (state == Ps1DiscStreamState::PARKED || state == Ps1DiscStreamState::READING) PauseReading();
    psyqo::Kernel::dmaReleaseBarrier();
    HvidRestoreInterrupts(interruptStatus);
}

bool Ps1DiscStream::Seek(unsigned byteOffset) {
    if (!Opened || Failure || Closing || byteOffset > ByteLength || byteOffset % SectorBytes != 0) return false;
    const auto interruptStatus = HvidDisableInterrupts();
    psyqo::Kernel::dmaAcquireBarrier();
    SeekOffset = byteOffset;
    SeekPending = true;
    if (getState() == Ps1DiscStreamState::READING) PauseReading();
    psyqo::Kernel::dmaReleaseBarrier();
    HvidRestoreInterrupts(interruptStatus);
    return true;
}

void Ps1DiscStream::StartReading() {
    setState(Ps1DiscStreamState::SETLOC);
    psyqo::MSF msf(FirstSector + NextOffset / SectorBytes + 150);
    std::uint8_t bcd[3];
    msf.toBCD(bcd);
    psyqo::Hardware::CDRom::Command.send(psyqo::Hardware::CDRom::CDL::SETLOC, bcd[0], bcd[1], bcd[2]);
}

void Ps1DiscStream::PauseReading() {
    setState(Ps1DiscStreamState::PAUSE);
    psyqo::Hardware::CDRom::Command.send(psyqo::Hardware::CDRom::CDL::PAUSE);
}

bool Ps1DiscStream::dataReady(const psyqo::CDRomDevice::Response&) {
    const auto state = getState();
    if (state == Ps1DiscStreamState::PAUSE || state == Ps1DiscStreamState::PAUSE_ACK) {
        // A sector can arrive after PAUSE was sent. It is refetched at NextOffset on restart.
        psyqo::Hardware::CDRom::DataRequest = 0;
        return false;
    }
    if (state != Ps1DiscStreamState::READING || NextOffset >= ByteLength ||
        RingBytes - (Produced - Consumed) < SectorBytes) return FailAction();

    const unsigned before = COUNTERS[1].value;
    psyqo::Hardware::CDRom::Ctrl.throwAway();
    psyqo::Hardware::CDRom::DataRequest = 0;
    psyqo::Hardware::CDRom::InterruptControl.throwAway();
    psyqo::Hardware::CDRom::DataRequest = 0x80;
    psyqo::Hardware::SBus::Dev5Ctrl = 0x20943;
    psyqo::Hardware::SBus::ComCtrl = 0x132c;
    DMA_CTRL[DMA_CDROM].MADR = reinterpret_cast<std::uintptr_t>(Buffer + (Produced & (RingBytes - 1)));
    DMA_CTRL[DMA_CDROM].BCR = 512 | 0x10000;
    psyqo::Kernel::dmaReleaseBarrier();
    DMA_CTRL[DMA_CDROM].CHCR = 0x11000000;
    // One 2 KiB DMA is short; waiting here publishes valid bytes without allocating an ISR callback per sector.
    unsigned timeout = 100000;
    while ((DMA_CTRL[DMA_CDROM].CHCR & 0x01000000) != 0) {
        if (!--timeout) {
            DMA_CTRL[DMA_CDROM].CHCR = 0;
            return FailAction();
        }
    }
    psyqo::Kernel::dmaAcquireBarrier();
    const unsigned remaining = ByteLength - NextOffset;
    const unsigned received = remaining < SectorBytes ? remaining : SectorBytes;
    const unsigned tick = COUNTERS[1].value;
    BusyTicks = BusyTicks + static_cast<std::uint16_t>(tick - before);
    if (!NextOffset) FirstArrival = tick;
    const unsigned gap = static_cast<std::uint16_t>(tick - LastArrival);
    if (TransferBytes && gap > Gap) Gap = gap;
    LastArrival = tick;
    const unsigned occupied = Produced - Consumed + received;
    if (occupied > HighWater) HighWater = occupied;
    NextOffset = NextOffset + received;
    if (NextOffset < ByteLength && RingBytes - occupied < SectorBytes) FullCount = FullCount + 1;
    TransferBytes = TransferBytes + SectorBytes;
    Produced = Produced + received;
    psyqo::Kernel::dmaReleaseBarrier();
    if (NextOffset == ByteLength || RingBytes - (Produced - Consumed) < SectorBytes || Closing || SeekPending) {
        PauseReading();
    }
    return false;
}

bool Ps1DiscStream::complete(const psyqo::CDRomDevice::Response&) {
    if (getState() != Ps1DiscStreamState::PAUSE_ACK) return FailAction();
    if (Closing) {
        setSuccess(!Failure);
        return true;
    }
    setState(Ps1DiscStreamState::PARKED);
    return false;
}

bool Ps1DiscStream::acknowledge(const psyqo::CDRomDevice::Response&) {
    const auto state = getState();
    if ((Closing || SeekPending) &&
        (state == Ps1DiscStreamState::SETLOC || state == Ps1DiscStreamState::SETMODE ||
         state == Ps1DiscStreamState::READ)) {
        PauseReading();
        return false;
    }
    switch (state) {
        case Ps1DiscStreamState::SETLOC:
            setState(Ps1DiscStreamState::SETMODE);
            // Bit 7 selects 2x; sector-size bits remain zero for 2048-byte DMA payloads.
            psyqo::Hardware::CDRom::Command.send(psyqo::Hardware::CDRom::CDL::SETMODE, Speed == 2 ? 0x80 : 0);
            break;
        case Ps1DiscStreamState::SETMODE:
            setState(Ps1DiscStreamState::READ);
            psyqo::Hardware::CDRom::Command.send(psyqo::Hardware::CDRom::CDL::READN);
            break;
        case Ps1DiscStreamState::READ:
            setState(Ps1DiscStreamState::READING);
            break;
        case Ps1DiscStreamState::PAUSE:
            setState(Ps1DiscStreamState::PAUSE_ACK);
            break;
        default:
            return FailAction();
    }
    return false;
}

bool Ps1DiscStream::end(const psyqo::CDRomDevice::Response&) {
    return FailAction();
}

bool Ps1DiscStream::FailAction() {
    Failure = true;
    Opened = false;
    Closing = true;
    const auto state = getState();
    if (state != Ps1DiscStreamState::PAUSE && state != Ps1DiscStreamState::PAUSE_ACK) PauseReading();
    return false;
}

} // namespace helengine::ps1
