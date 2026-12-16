#include "platform/ps1/memory/Ps1RecordPool.hpp"
#include <cassert>
#include <cstdlib>
#include <cstring>
#include <random>
#include <vector>

using helengine::ps1::Ps1RecordPool;
using Handle = helengine::ps1::Ps1RecordHandle;

struct Heap {
    static inline unsigned live = 0;
    static inline bool fail = false;
    static void* Allocate(unsigned bytes) {
        if (fail) return nullptr;
        void* p = std::malloc(bytes);
        assert(p);
        ++live;
        // Dirty memory exercises stale handles on newly obtained pages.
        return std::memset(p, 0x55, bytes);
    }
    static void Free(void* p) {
        assert(p && live);
        --live;
        std::free(p);
    }
};

static void BudgetAndFailure() {
    using Pool = Ps1RecordPool<16, 8, 3, Heap>;
    Pool pool;
    Handle handles[Pool::Capacity]{}, invalid{99, 12};
    static_assert(Pool::Capacity == 24 && Pool::PageBytes == 556);
    assert(pool.BudgetBytes() == Pool::MaximumBytes && !pool.ReservedBytes());
    assert(!pool.Resolve({0, 0}) && !pool.Resolve({~0u, 1}));
    pool.SetBudgetBytes(Pool::PageBytes - 1);
    assert(!pool.Create(invalid) && invalid.Generation == 12 && !Heap::live);
    pool.SetBudgetBytes(2 * Pool::PageBytes - 1);
    Heap::fail = true;
    assert(!pool.Create(invalid) && !pool.ReservedBytes());
    Heap::fail = false;
    auto* first = pool.Create(handles[0]);
    assert(first && !pool.Resolve({1, 0x55555555}));
    first[0] = 123;
    for (unsigned i = 1; i < 8; ++i) assert(pool.Create(handles[i]));
    assert(pool.BudgetBytes() == Pool::PageBytes && !pool.Create(invalid));
    pool.SetBudgetBytes(~0u);
    Heap::fail = true;
    assert(!pool.Create(invalid));
    Heap::fail = false;
    for (unsigned i = 8; i < 24; ++i) assert(pool.Create(handles[i]));
    assert(!pool.Create(invalid) && Heap::live == 3);
    for (unsigned i = 1; i < 24; ++i) assert(pool.Release(handles[i]));
    pool.Trim(1);
    assert(Heap::live == 2 && first == pool.Resolve(handles[0]) && first[0] == 123);
    pool.SetBudgetBytes(0);
    pool.Trim(2);
    assert(Heap::live == 1 && pool.Resolve(handles[0]) == first);
    assert(pool.Release(handles[0]) && !pool.Release(handles[0]));
    pool.Trim();
    assert(!pool.ReservedBytes() && !Heap::live && !pool.Create(invalid));
    pool.SetBudgetBytes(Pool::MaximumBytes);
    assert(pool.Create(invalid) && invalid.Index == handles[0].Index);
    assert(!pool.Resolve(handles[0]) && !pool.Release(handles[0]));
    // Destructor also returns non-empty pages.
}

template<unsigned Slots>
static void Churn() {
    using Pool = Ps1RecordPool<3, Slots, 11, Heap>;
    struct Live { Handle handle; unsigned* pointer; unsigned mark; };
    Pool pool;
    std::mt19937 rng(32 + Slots);
    std::vector<Live> active;
    for (unsigned i = 1; i <= 50000; ++i) {
        if (active.empty() || (rng() & 1)) {
            Handle h{};
            if (auto* p = pool.Create(h)) {
                p[0] = i; p[2] = ~i;
                active.push_back({h, p, i});
            } else {
                assert(active.size() == Pool::Capacity);
            }
        } else {
            auto at = rng() % active.size();
            auto h = active[at].handle;
            assert(pool.Release(h) && !pool.Release(h) && !pool.Resolve(h));
            active[at] = active.back();
            active.pop_back();
        }
        if (i % 17 == 0) pool.Trim(i % 3);
        if (i % 61 == 0) {
            for (auto& record : active) {
                auto* p = pool.Resolve(record.handle);
                assert(p == record.pointer && p[0] == record.mark && p[2] == ~record.mark);
            }
        }
        assert(Heap::live * Pool::PageBytes == pool.ReservedBytes());
    }
    for (auto& record : active) assert(pool.Release(record.handle));
    pool.Trim();
    assert(!pool.ReservedBytes() && !Heap::live);
}

template<unsigned Words>
static void CopyFromPage() {
    using Pool = Ps1RecordPool<Words, 2, 1, Heap>;
    Pool records;
    unsigned data[Words]{};
    for (unsigned j = 0; j < Words; ++j) data[j] = 101u + 11u*j;
    Handle first{22,33}, second{}, rejected{8,19};
    assert(!records.CreateCopy(first, nullptr) && !records.ReservedBytes());
    assert(first.Index==22 && first.Generation==33);
    auto* p=records.CreateCopy(first, data);
    assert(p && !std::memcmp(p,data,sizeof(data)));
    std::memset(data,0,sizeof(data));
    assert(records.CreateCopy(second,data));
    assert(!records.CreateCopy(rejected,data) && rejected.Index==8 && rejected.Generation==19);
    for (unsigned j = 0; j < Words; ++j) {
        assert(records.Resolve(first)[j]==101u+11u*j);
        assert(records.Resolve(second)[j]==0);
    }
    assert(records.Release(first) && records.Release(second));
    records.Trim();
    assert(!records.ReservedBytes() && !records.Resolve(first) && !records.Resolve(second));
}

int main() {
    CopyFromPage<1>();
    CopyFromPage<16>();
    CopyFromPage<21>();
    BudgetAndFailure();
    assert(!Heap::live);
    Churn<1>();
    Churn<7>();
    Churn<16>();
    Churn<32>();
    Churn<128>();
}
