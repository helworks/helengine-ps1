#include "emucap_profile.h"
#include <cassert>
#include <cstdint>
#include <iostream>
#include <string>

#ifdef NDEBUG
#error "Compile without NDEBUG to run these tests"
#endif

using MDFN_IEN_PSX::PSXProfile;

static void check_original_timing(PSXProfile& p)
{
    assert(p.gpu_percent == 100 && p.gpu_phase == 0);
    assert(p.ValidGpuPhase(0) && !p.ValidGpuPhase(1));
    for (int current : {-1000, -1, 0, 253, 254, 255, 256}) {
        for (int elapsed : {0, 1, 2, 127, 128, 1000}) {
            const int budget = current + 2 * elapsed;
            assert(p.DrawBudget(current, elapsed) == (budget > 256 ? 256 : budget));
            assert(p.gpu_phase == 0);
        }
    }
}

static void check_rate(unsigned rate)
{
    PSXProfile p;
    const auto token = "375:8:gpu=" + std::to_string(rate);
    assert(p.Configure(token.c_str()) && p.enabled && p.has_gpu && !p.has_io);
    assert(p.gpu_percent == rate && p.gpu_phase == 0);
    assert(p.percent == 375 && p.Bytes() == 0x800000);
    const auto cpu_phase = p.phase;

    // Every reachable remainder occurs within 100 unit steps. Work off a
    // debt large enough that the cap cannot hide a rounding error.
    bool reachable[100] = {};
    const int debt = -20000;
    int budget = debt;
    for (unsigned t = 1; t <= 100; ++t) {
        const unsigned credits = 2 * t * rate;
        reachable[credits % 100] = true;
        budget = p.DrawBudget(budget, 1);
        assert(budget == debt + int(credits / 100));
        assert(p.gpu_phase == credits % 100 && p.phase == cpu_phase);
    }
    for (unsigned phase = 0; phase < 100; ++phase)
        assert(p.ValidGpuPhase(phase) == reachable[phase]);
    assert(!p.ValidGpuPhase(100) && !p.ValidGpuPhase(UINT32_MAX));
    assert(p.DrawBudget(debt, 100) == budget && p.gpu_phase == 0);

    // Splitting elapsed time, saving and restoring the fractional credit
    // must all produce the same result as one uninterrupted interval.
    const int first = p.DrawBudget(debt, 17);
    PSXProfile restored;
    assert(restored.Configure(token.c_str()) && restored.ValidGpuPhase(p.gpu_phase));
    restored.gpu_phase = p.gpu_phase;
    assert(restored.DrawBudget(first, 83) == budget && restored.gpu_phase == 0);
    assert(p.IssueTicks() == 1 && p.gpu_phase == (34 * rate) % 100);
    p.ResetPhase();
    assert(p.gpu_phase == 0 && p.phase == cpu_phase);

    // Whole credits above the cap are discarded. Fractional time survives.
    assert(p.DrawBudget(255, 1) == 256 && p.gpu_phase == (2 * rate) % 100);
    assert(p.DrawBudget(0, 1) == int(4 * rate / 100 - 2 * rate / 100));
    assert(p.gpu_phase == (4 * rate) % 100);
    const uint64_t wide = p.gpu_phase + 2ULL * INT32_MAX * rate;
    assert(p.DrawBudget(INT32_MIN, INT32_MAX) == 256 && p.gpu_phase == wide % 100);
}

static void check_fifo()
{
    PSXProfile p;
    for (const char* token : {"100:2", "100:2:gpu=100", "100:2:gpu=8000"}) {
        assert(p.Configure(token));
        int32_t balance = 0;
        int queued = 16, calls = 0;
        auto pending = [&]() { return queued; };
        auto draw = [&]() {
            ++calls;
            if (queued && balance >= 0) {
                --queued;
                balance -= 256;
            }
        };
        p.RunDraw(balance, 0, pending, draw);
        assert(calls == 0 && balance == 0 && queued == 16);
        p.RunDraw(balance, 128, pending, draw);
        assert(calls == (p.gpu_percent == 100 ? 1 : 16));
        assert(queued == 16 - calls);
        assert(balance == (p.gpu_percent == 100 ? 0 : 256));
    }

    // A stalled framebuffer read must not spin. An unpaid draw spanning
    // multiple updates must not release a command early.
    int32_t budget = 0;
    int calls = 0;
    p.RunDraw(budget, INT32_MAX, []() { return 1; }, [&]() { ++calls; });
    assert(calls == 1 && budget == 256);
    int queued = 1;
    budget = -1048576;
    for (int frame = 1; frame <= 51; ++frame) {
        p.RunDraw(budget, 128, [&]() { return queued; }, [&]() { if (budget >= 0) --queued; });
        assert(queued == 1 && budget == -1048576 + 20480 * frame);
    }
    p.RunDraw(budget, 128, [&]() { return queued; }, [&]() { if (budget >= 0) --queued; });
    assert(queued == 0 && budget == 256);
}

int main()
{
    check_fifo();
    PSXProfile p;
    check_original_timing(p);
    assert(p.Configure("8000:256:gpu=8000") && p.has_gpu && !p.has_io);
    assert(p.DrawBudget(-160, 1) == 0 && p.DrawBudget(0, 2) == 256);
    assert(p.Configure("100:2:4:1:1:1:gpu=125") && p.has_gpu && p.has_io);
    assert(p.IOIdentity() == 0x10003 && p.gpu_percent == 125);
    assert(p.DrawBudget(0, 1) == 2 && p.gpu_phase == 50);
    assert(p.DrawBudget(2, 1) == 5 && p.gpu_phase == 0);
    assert(p.Configure("100:2:gpu=100") && p.has_gpu);
    check_original_timing(p);
    for (const char* token : {"", "8000:256", "8000:256:4:1:1:1"}) {
        assert(p.Configure(token) && !p.has_gpu);
        check_original_timing(p);
    }
    assert(p.Configure(nullptr) && !p.has_gpu && !p.enabled);
    check_original_timing(p);

    for (const char* bad : {"gpu=125", "100:2:g", "100:2:gpu", "100:2:gpu=", "100:2:gpu=0",
                            "100:2:gpu=99", "100:2:gpu=8001", "100:2:gpu=4294967396",
                            "100:2:gpu=0100", "100:2:gpu=+100", "100:2:gpu=-100",
                            "100:2:GPU=100", "100:2:gpu= 100", "100:2:gpu=100 ",
                            "100:2:gpu=100.5", "100:2:gpu=100:", "100:2:gpu=100:gpu=100",
                            "100:2:gpu=100:1:1:1:1", "100:2:1:1:1:gpu=125",
                            "100:2:4:1:1:1:gpu=99", "100:2:17:1:1:1:gpu=125"}) {
        assert(p.Configure("375:8:4:1:1:1:gpu=125"));
        assert(p.DrawBudget(0, 1) == 2 && p.gpu_phase == 50);
        assert(!p.Configure(bad));
        assert(!p.enabled && !p.has_gpu && !p.has_io && !p.IOIdentity());
        check_original_timing(p);
    }
    for (unsigned rate = 100; rate <= 8000; ++rate)
        check_rate(rate);
    std::cout << "7901 GPU rates, phase reachability and draw budget limits passed\n";
}
