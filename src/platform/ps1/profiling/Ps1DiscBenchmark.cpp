#include "platform/ps1/profiling/Ps1DiscBenchmark.hpp"
#include "platform/ps1/Ps1RuntimeProvider.hpp"
#include "common/hardware/counters.h"
#include "common/libc/xprintf.h"
#include "common/syscalls/syscalls.h"
#include "psyqo/alloc.h"

namespace helengine::ps1 {
namespace {
constexpr unsigned Sector = 2048, Payload = 2036;
constexpr const char* Paths[] = {"CDA.DAT;1", "CDB.DAT;1", "CDZ.DAT;1"};
enum Pattern { Sequential, Distant, Interleaved };
struct Workload {
    Pattern Mode;
    unsigned Speed, Block, Capacity, Extent, Ranges, Consumer;
};
constexpr Workload Cases[] = {
    {Sequential, 1, 1, 16, 384, 1, 0},
    {Sequential, 1, 8, 64, 384, 1, 0},
    {Distant, 1, 4, 32, 32, 4, 0},
    {Interleaved, 1, 2, 16, 8, 6, 0},
    {Sequential, 2, 1, 16, 384, 1, 0},
    {Sequential, 2, 8, 64, 384, 1, 0},
    {Distant, 2, 4, 32, 32, 4, 0},
    {Interleaved, 2, 2, 16, 8, 6, 0},
    {Sequential, 2, 1, 64, 384, 1, 0},
    {Sequential, 2, 1, 64, 384, 1, 192}
};
constexpr unsigned Count = sizeof(Cases) / sizeof(Cases[0]);
constexpr const char* Modes[] = {"SEQ", "FAR", "MIX"};

unsigned PerSecond(unsigned value, unsigned us) {
    return us ? static_cast<unsigned>(static_cast<std::uint64_t>(value) * 1000000u / us) : 0;
}

bool Verified(const unsigned* words, unsigned file, unsigned sector) {
    if (words[0] != file || words[1] != sector) return false;
    unsigned expected = 0x43440000u | (file << 12) | sector;
    unsigned checksum = 0;
    for (unsigned i = 2; i != 511; ++i) {
        if (words[i] != expected) return false;
        checksum += words[i];
        expected += 0x9e3779b9u;
    }
    return checksum == words[511];
}

// The HUD distinguishes an unobserved value from a measured zero. Formatting runs only at UI refresh.
struct HudNumber {
    char Digits[11]{};
    const char* Text = "--";
    HudNumber(unsigned value, bool ready) {
        if (!ready) return;
        unsigned start = sizeof(Digits) - 1;
        do {
            Digits[--start] = static_cast<char>('0' + value % 10);
            value /= 10;
        } while (value);
        Text = Digits + start;
    }
};

HeCppString Format(const char* fmt, ...) {
    char buffer[256];
    va_list args;
    va_start(args, fmt);
    vsnprintf(buffer, sizeof(buffer), fmt, args);
    va_end(args);
    return HeCppString(buffer);
}
} // namespace

Ps1DiscBenchmark::Ps1DiscBenchmark(psyqo::CDRomDevice& device, Ps1SdkDiscSectorReader& reader)
    : Reader(reader), Stream(device) {}

Ps1DiscBenchmark::~Ps1DiscBenchmark() {
    Cancel();
    while (!get_Idle()) Step();
}

unsigned Ps1DiscBenchmark::Now() const {
    return static_cast<unsigned>(he_cpp_custom::MonotonicMicroseconds());
}

unsigned Ps1DiscBenchmark::File() const {
    if (!(Range & 1)) return 0;
    return Cases[Case].Mode == Distant ? 2 : 1;
}

unsigned Ps1DiscBenchmark::Offset() const {
    const auto& test = Cases[Case];
    return Range / 2 * test.Extent + Read % test.Extent;
}

unsigned Ps1DiscBenchmark::Lba() const {
    return Files[File()].FirstSector + Offset();
}

void Ps1DiscBenchmark::Cancel() {
    Restart = Recover = Running = Suite = false;
    if (Finding) Reader.Cancel(this);
    Finding = false;
    Stream.Close();
    Message = "Stopped";
}

void Ps1DiscBenchmark::RunAll() {
    Cancel();
    Suite = Restart = true;
    Case = Pass = Rate = Located = 0;
    Message = "ISO lookup";
}

void Ps1DiscBenchmark::Repeat(std::int32_t offset, std::int32_t consumerKiB) {
    Cancel();
    Case = (static_cast<int>(Case) + offset % static_cast<int>(Count) + Count) % Count;
    if (consumerKiB < 0 || consumerKiB > 320) return Abort("Invalid rate");
    Rate = consumerKiB;
    Pass = 0;
    Restart = true;
    Message = "Preparing";
}

void Ps1DiscBenchmark::Abort(const char* reason) {
    Cancel();
    Message = reason;
    ramsyscall_printf("CD_ERROR id=%u pass=%u read=%u retries=%u corrupt=%u reason=%s\n",
                      Case, Pass, Read, Retries, Corrupt, reason);
}

void Ps1DiscBenchmark::Locate() {
    if (!Finding) {
        Finding = Reader.BeginFind(this, Paths[Located]);
        return;
    }
    bool failed = false;
    if (!Reader.PollFind(this, Files[Located], failed)) return;
    Reader.Consume(this);
    Finding = false;
    if (failed || Files[Located].ByteLength != 512 * Sector) return Abort("ISO file error");
    ramsyscall_printf("CD_ISO file=%u lba=%u bytes=%u\n", Located + 1, Files[Located].FirstSector,
                      Files[Located].ByteLength);
    ++Located;
    if (Located == 3 && (Files[1].FirstSector != Files[0].FirstSector + 512 ||
        Files[2].FirstSector < Files[1].FirstSector + 512 + 32768)) {
        Located = 0;
        Abort("ISO layout error");
    }
}

void Ps1DiscBenchmark::Release() {
    if (Ring) psyqo_free(Ring);
    Ring = nullptr;
}

void Ps1DiscBenchmark::Start() {
    const auto& t = Cases[Case];
    if (!Recover) {
        if (Suite) Rate = t.Consumer;
        Ring = static_cast<unsigned*>(psyqo_malloc(t.Capacity * Sector));
        if (!Ring) return Abort("No buffer RAM");
        Frames = Cpu = MaxFrame = Waits = Misses = Blocked = WaitTime = Retries = Corrupt = Dma = 0;
        First = Last = Read = Range = PriorBytes = Current = Peak = PeakGap = Full = 0;
        WindowReady = false;
        for (auto& latency : Seek) latency = 0;
        ramsyscall_printf("CD_START id=%u pass=%u mode=%s speed=%u block=%u capacity=%u extent=%u ranges=%u rate=%u lba=%u\n",
                          Case, Pass, Modes[t.Mode], t.Speed, t.Block, t.Capacity, t.Extent, t.Ranges, Rate, Lba());
        Started = Window = PriorFrame = Now();
    }
    Request = Now();
    AwaitFirst = true;
    Base = 0;
    if (!Stream.Open(Lba(), (t.Extent - Read % t.Extent) * Sector, Ring, t.Capacity * Sector, t.Speed))
        return Abort("Drive busy");
    Running = true;
    Restart = Recover = false;
    Message = "Reading";
}

void Ps1DiscBenchmark::Retry() {
    if (Retries >= 2) return Abort("Retry limit");
    ++Retries;
    Dma += Stream.DmaTicks() * 64;
    Full += Stream.FullStops();
    Running = false;
    Recover = Restart = true;
    Stream.Close();
}

void Ps1DiscBenchmark::Step() {
    const unsigned before = Now();
    Stream.Pump();
    if (!Running) {
        if (!Stream.Closed()) return;
        if (!Recover) Release();
        if (!Restart) return;
        if (Located < 3) return Locate();
        return Start();
    }
    ++Frames;
    if (before - PriorFrame > MaxFrame) MaxFrame = before - PriorFrame;
    PriorFrame = before;
    if (Stream.Failed()) return Retry();
    Advance();
    if (Running) Cpu += Now() - before;
}

void Ps1DiscBenchmark::Advance() {
    const auto& t = Cases[Case];
    const unsigned now = Now();
    const unsigned ready = Stream.Available();
    if (Stream.PeakBytes() > Peak) Peak = Stream.PeakBytes();
    if (Stream.WorstGap() * 64 > PeakGap) PeakGap = Stream.WorstGap() * 64;
    if (AwaitFirst && Stream.Transferred() > Base) {
        // Convert the short age to the extended profiler clock without touching that clock from IRQ.
        const unsigned tick = Stream.FirstTick();
        const unsigned arrival = Now() - static_cast<std::uint16_t>(COUNTERS[1].value - tick) * 64u;
        if (!First) First = arrival - Started;
        Seek[Range] = arrival - Request;
        AwaitFirst = false;
    }
    if (now - Window >= 500000) {
        Current = PerSecond((Read - PriorBytes) * Payload, now - Window) / 1024;
        WindowReady = true;
        PriorBytes = Read;
        Window = now;
    }
    if (now - Request > 3800000 && AwaitFirst) return Retry();
    // An unthrottled client always asks for another block. A paced client starts on first DMA.
    unsigned due = 8;
    if (Rate) {
        const unsigned elapsed = now - Started;
        if (!First || elapsed < First) return;
        const unsigned wanted = static_cast<unsigned>(static_cast<std::uint64_t>(elapsed - First)
            * Rate * 1024 / (Payload * 1000000u));
        if (wanted <= Read) return;
        due = wanted - Read;
        if (due > 8) due = 8;
    }
    if (due < t.Block) return;
    if (ready < t.Block * Sector) {
        ++Waits;
        if (!Blocked) {
            Blocked = now;
            if (Rate) ++Misses;
        }
        if (now - Blocked > 3800000) { Blocked = 0; return Retry(); }
        return;
    }
    if (Blocked) { WaitTime += now - Blocked; Blocked = 0; }
    for (unsigned budget = due; budget >= t.Block; budget -= t.Block) {
        if (!Stream.Read(Scratch, t.Block * Sector)) break;
        for (unsigned i = 0; i < t.Block; ++i) {
            if (!Verified(Scratch + i * 512, File() + 1, Offset() + i)) {
                ++Corrupt;
                return Retry();
            }
        }
        Read += t.Block;
        if (Read % t.Extent) continue;
        const unsigned tick = Stream.LastTick();
        Last = Now() - static_cast<std::uint16_t>(COUNTERS[1].value - tick) * 64u - Started;
        if (++Range == t.Ranges) {
            Ended = Now();
            Cpu += Ended - PriorFrame;
            Finish();
            return;
        }
        Request = Now();
        Base = Stream.Transferred();
        AwaitFirst = true;
        if (!Stream.NextRange(Lba(), t.Extent)) return Abort("Range error");
        break;
    }
}

void Ps1DiscBenchmark::Finish() {
    Running = false;
    Dma += Stream.DmaTicks() * 64;
    Full += Stream.FullStops();
    Stream.Close();
    const unsigned elapsed = Ended - Started;
    if (elapsed < 500000) Current = PerSecond(Read * Payload, elapsed) / 1024;
    WindowReady = true;
    ramsyscall_printf("CD_END id=%u pass=%u us=%u first=%u last=%u sectors=%u bytes=%u frames=%u frameMax=%u\n",
                      Case, Pass, elapsed, First, Last, Read, Read * Payload, Frames, MaxFrame);
    ramsyscall_printf("CD_COST cpu=%u dma=%u ram=%u peak=%u waits=%u waitUs=%u miss=%u retries=%u corrupt=%u full=%u gap=%u\n",
                      Cpu, Dma, sizeof(*this) + Cases[Case].Capacity * Sector, Peak, Waits, WaitTime, Misses,
                      Retries, Corrupt, Full, PeakGap);
    for (unsigned i = 1; i < Range; ++i) {
        const unsigned file = (i & 1) ? (Cases[Case].Mode == Distant ? 2 : 1) : 0;
        ramsyscall_printf("CD_SEEK range=%u lba=%u us=%u\n", i,
            Files[file].FirstSector + i / 2 * Cases[Case].Extent, Seek[i]);
    }
    Message = "Done";
    if (Suite) {
        if (Pass < 2) { ++Pass; Restart = true; }
        else if (Case + 1 < Count) { ++Case; Pass = 0; Restart = true; }
        else { Suite = false; ramsyscall_printf("CD_DONE\n"); }
    }
}

HeCppString Ps1DiscBenchmark::get_Status() {
    if (Recover) return HeCppString("Retrying");
    if (Restart && Located == 3) return HeCppString("Preparing");
    return HeCppString(Message);
}

HeCppString Ps1DiscBenchmark::get_Mode() {
    const auto& t = Cases[Case];
    return Format("%s %ux", Modes[t.Mode], t.Speed);
}

std::int32_t Ps1DiscBenchmark::get_FillPercent() {
    return Stream.Available() * 100 / (Cases[Case].Capacity * Sector);
}

HeCppString Ps1DiscBenchmark::get_Throughput() {
    const auto& t = Cases[Case];
    const unsigned elapsed = Running ? Now() - Started : Ended - Started;
    const bool measured = !Restart && Read && elapsed;
    const unsigned demand = Suite ? t.Consumer : Rate;
    const HudNumber current(Current, !Restart && WindowReady);
    const HudNumber average(PerSecond(Read * Payload, elapsed) / 1024, measured);
    const HudNumber sectors(PerSecond(Read, elapsed), measured);
    const HudNumber target(demand, demand != 0);
    return Format("%02u/%02u\n%s\n%s\n%s\n%s\n%u\n%u\n%u",
        Case + 1, Count, current.Text, average.Text, sectors.Text, demand ? target.Text : "MAX",
        t.Block * Sector / 1024, t.Capacity * Sector / 1024, Stream.Available() / 1024);
}

HeCppString Ps1DiscBenchmark::get_Timing() {
    const unsigned elapsed = Running ? Now() - Started : Ended - Started;
    const HudNumber fps(PerSecond(Frames, elapsed), !Restart && Frames && elapsed);
    const HudNumber first(First / 1000, !Restart && First);
    const HudNumber gap(PeakGap / 1000, !Restart && PeakGap);
    return Format("%u\n%s\n%s\n%s\n%u\n%u\n%u\n%u",
        Pass + 1, fps.Text, first.Text, gap.Text, Restart ? 0 : Waits,
        Restart ? 0 : Misses, Restart ? 0 : Retries, Restart ? 0 : Corrupt);
}
} // namespace helengine::ps1
