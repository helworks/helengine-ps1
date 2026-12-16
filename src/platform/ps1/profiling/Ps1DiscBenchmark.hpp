#pragma once
#include "IDiscBenchmark.hpp"
#include "platform/ps1/modules/Ps1DiscStream.hpp"
#include "platform/ps1/modules/Ps1SdkDiscSectorReader.hpp"

namespace helengine::ps1 {

/// Main-thread benchmark. The CD action never calls a formatter, verifier or scene object.
class Ps1DiscBenchmark final : public ::IDiscBenchmark {
public:
    Ps1DiscBenchmark(psyqo::CDRomDevice& device, Ps1SdkDiscSectorReader& reader);
    ~Ps1DiscBenchmark() override;
    void RunAll() override;
    void Repeat(std::int32_t offset, std::int32_t consumerKiB) override;
    void Cancel() override;
    void Step() override;
    bool get_Idle() override { return !Restart && !Finding && !Ring && Stream.Closed(); }
    HeCppString get_Status() override;
    HeCppString get_Mode() override;
    HeCppString get_Throughput() override;
    HeCppString get_Timing() override;
    std::int32_t get_FillPercent() override;
    std::int32_t get_ConsumerKiB() override { return Rate; }

private:
    void Locate();
    void Start();
    void Advance();
    void Finish();
    void Retry();
    void Abort(const char* reason);
    void Release();
    unsigned Lba() const;
    unsigned File() const;
    unsigned Offset() const;
    unsigned Now() const;

    Ps1SdkDiscSectorReader& Reader;
    Ps1DiscStream Stream;
    Ps1DiscFileRange Files[3]{};
    unsigned Located = 0;
    unsigned* Ring = nullptr;
    alignas(4) unsigned Scratch[8 * 512]{};
    bool Finding = false, Restart = false, Running = false, Suite = false, Recover = false;
    const char* Message = "ISO lookup";
    unsigned Case = 0, Pass = 0, Rate = 0;
    unsigned Started = 0, Ended = 0, Request = 0, First = 0, Last = 0, Window = 0;
    unsigned Frames = 0, Cpu = 0, PriorFrame = 0, MaxFrame = 0, Waits = 0, Misses = 0;
    unsigned Blocked = 0, WaitTime = 0, Retries = 0, Corrupt = 0, Dma = 0;
    unsigned Read = 0, Range = 0, PriorBytes = 0, Current = 0, Peak = 0;
    unsigned Seek[8]{}, Base = 0, PeakGap = 0, Full = 0;
    bool AwaitFirst = false, WindowReady = false;
};

} // namespace helengine::ps1
