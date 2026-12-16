#pragma once

#include <cstdint>

namespace helengine::ps1 {

// A handle belongs to one pool and stays valid until its record is released.
// Its generation is never reused during that pool's lifetime.
struct Ps1RecordHandle {
    unsigned Index;
    unsigned Generation;
};

// Paged storage for plain 32-bit words. A page is the minimum growth unit.
// Storage supplies static Allocate(unsigned bytes) and Free(void*) methods
// for word-aligned memory. No virtual calls, constructors per record or
// relocation of live records. Clients must finish DMA before releasing data.
template<unsigned Words, unsigned Slots, unsigned Limit, class Storage>
class Ps1RecordPool final {
    static_assert(sizeof(unsigned) == 4 && Words && Slots && Slots <= 65535 && Limit);
    static_assert(Limit <= 0xffffffffu / Slots);

    struct Slot {
        unsigned Data[Words];
        unsigned Generation;
    };
    struct Page {
        unsigned FirstFree;
        unsigned NextPage;
        unsigned Used;
        Slot Records[Slots];
    };
    static_assert(sizeof(Page) <= 0xffffffffu / Limit);

  public:
    static constexpr unsigned PageBytes = sizeof(Page);
    static constexpr unsigned Capacity = Limit * Slots;
    static constexpr unsigned MaximumBytes = Limit * PageBytes;

    Ps1RecordPool() = default;
    Ps1RecordPool(const Ps1RecordPool&) = delete;
    Ps1RecordPool& operator=(const Ps1RecordPool&) = delete;
    ~Ps1RecordPool() {
        for (auto* page : m_Pages) if (page) Storage::Free(page);
    }

    // Counts backing pages including metadata. The fixed page table is
    // sizeof(Ps1RecordPool). The underlying allocator may have bookkeeping.
    unsigned ReservedBytes() const { return m_Allocated * PageBytes; }
    unsigned BudgetBytes() const { return m_PageLimit * PageBytes; }

    // Round down to whole pages. Reducing the growth limit does not evict
    // live records. Trim at a safe point to return completely empty pages.
    void SetBudgetBytes(unsigned bytes) {
        m_PageLimit = bytes < MaximumBytes ? bytes / PageBytes : Limit;
    }

    // Record contents are uninitialized. On failure the handle is unchanged.
    unsigned* Create(Ps1RecordHandle& out) {
        if (m_Serial == 0xffffffffu || (m_Available == Limit && !Grow())) return nullptr;
        const unsigned index = m_Available;
        auto& page = *m_Pages[index];
        const unsigned n = page.FirstFree;
        page.FirstFree = page.Records[n].Data[0];
        if (++page.Used == Slots) m_Available = page.NextPage;
        auto& slot = page.Records[n];
        slot.Generation = ++m_Serial;
        out = {index * Slots + n, m_Serial};
        return slot.Data;
    }

    // Copy one word-aligned record directly from a page before releasing it.
    // The input stays separate from the pool. The handle is unchanged on failure.
    unsigned* CreateCopy(Ps1RecordHandle& out, const unsigned* data) {
        if (!data) return nullptr;
        unsigned* row = Create(out);
        if (!row) return nullptr;
        // Bound the straight-line copy to the common 64-byte case. Larger
        // records retain the compact loop even in speed-optimized builds.
        if constexpr (Words <= 16) {
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC unroll 16
#endif
            for (unsigned i = 0; i < Words; ++i) row[i] = data[i];
        } else {
            for (unsigned i = 0; i < Words; ++i) row[i] = data[i];
        }
        return row;
    }

    unsigned* Resolve(Ps1RecordHandle handle) const {
        Page* page;
        auto* slot = Find(handle, page);
        return slot ? slot->Data : nullptr;
    }

    bool Release(Ps1RecordHandle handle) {
        Page* page;
        auto* slot = Find(handle, page);
        if (!slot) return false;
        if (page->Used-- == Slots) {
            page->NextPage = m_Available;
            m_Available = handle.Index / Slots;
        }
        slot->Generation = 0;
        slot->Data[0] = page->FirstFree;
        page->FirstFree = handle.Index % Slots;
        return true;
    }

    // Rebuild the list of non-full pages outside the per-record hot path.
    // Keep a small reserve if the scene expects another imminent burst.
    void Trim(unsigned keepEmptyPages = 0) {
        m_Available = Limit;
        for (unsigned i = Limit; i--;) {
            Page* page = m_Pages[i];
            if (!page) continue;
            if (!page->Used) {
                if (!keepEmptyPages || m_Allocated > m_PageLimit) {
                    Storage::Free(page);
                    m_Pages[i] = nullptr;
                    --m_Allocated;
                    continue;
                }
                --keepEmptyPages;
            }
            if (page->Used < Slots) {
                page->NextPage = m_Available;
                m_Available = i;
            }
        }
    }

  private:
    Page* m_Pages[Limit]{};
    unsigned m_Available = Limit, m_Serial = 0, m_Allocated = 0, m_PageLimit = Limit;

    Slot* Find(Ps1RecordHandle handle, Page*& page) const {
        if (handle.Index >= Capacity || !handle.Generation) return nullptr;
        page = m_Pages[handle.Index / Slots];
        const unsigned index = handle.Index % Slots;
        if (!page) return nullptr;
        auto* slot = &page->Records[index];
        return slot->Generation == handle.Generation ? slot : nullptr;
    }

    bool Grow() {
        if (m_Allocated >= m_PageLimit) return false;
        unsigned index = 0;
        while (m_Pages[index]) ++index; // m_Allocated < m_PageLimit <= Limit
        auto* page = static_cast<Page*>(Storage::Allocate(PageBytes));
        if (!page) return false;
        // Prepare the whole free chain once. During normal frame updates
        // both newly obtained and returned records follow the same path.
        page->Used = page->FirstFree = 0;
        for (unsigned i = 0; i < Slots; ++i) {
            page->Records[i].Generation = 0;
            page->Records[i].Data[0] = i + 1;
        }
        page->NextPage = m_Available;
        m_Pages[index] = page;
        m_Available = index;
        ++m_Allocated;
        return true;
    }
};

} // namespace helengine::ps1
