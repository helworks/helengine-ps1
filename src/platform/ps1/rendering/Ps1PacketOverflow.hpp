#pragma once

#include <cstddef>
#include <cstdint>
#include <new>
#include "psyqo/alloc.h"

namespace helengine::ps1 {

/** Shared across display parities. Charge includes the retail allocator's eight-byte
 * header and eight-byte rounding, so the limit bounds heap consumption, not payload. */
class Ps1PacketOverflowBudget final {
  public:
    static constexpr std::uint32_t LimitBytes = 160u * 1024u;
    bool Acquire(std::uint32_t bytes) {
        if (bytes > LimitBytes - m_bytes) return false;
        m_bytes += bytes;
        return true;
    }
    void Release(std::uint32_t bytes) { m_bytes -= bytes; }
    std::uint32_t Bytes() const { return m_bytes; }
  private:
    std::uint32_t m_bytes = 0;
};

/** Stable DMA packets, appended to the existing ordering table. No intermediate
 * submission, sorting pass, or packet relocation occurs when a chunk is added. */
template<class Fragment> class Ps1PacketOverflow final {
  public:
    static constexpr unsigned ChunkCapacity = 128;
    struct Chunk {
        Chunk* Next = nullptr;
        std::uint16_t Used = 0;
        std::uint8_t Inserted[ChunkCapacity]{};
        std::uint32_t Guard = GuardValue;
        Fragment Packets[ChunkCapacity];
        std::uint32_t GuardAfter = GuardValue;
    };
    static constexpr std::uint32_t ChunkBytes = (sizeof(Chunk) + 8u + 7u) & ~7u;

    Fragment* Reserve(Ps1PacketOverflowBudget& budget, unsigned remaining = Ps1PacketOverflowBudget::LimitBytes) {
        if (m_tail == nullptr || m_tail->Used == ChunkCapacity) {
            if (remaining < ChunkBytes || !budget.Acquire(ChunkBytes)) return nullptr;
            void* allocation = psyqo_malloc(sizeof(Chunk));
            if (allocation == nullptr) { budget.Release(ChunkBytes); return nullptr; }
            auto* chunk = new (allocation) Chunk();
            if (m_tail != nullptr) m_tail->Next = chunk;
            else { m_head = chunk; m_budget = &budget; }
            m_tail = chunk;
            m_bytes += ChunkBytes;
        }
        return &m_tail->Packets[m_tail->Used++];
    }
    /** Returns the insertion flag only for an aligned, reserved packet we own. */
    std::uint8_t* InsertionFlag(Fragment& packet) {
        if (auto* flag = FlagIn(m_tail, packet)) return flag;
        for (Chunk* chunk = m_head; chunk != m_tail; chunk = chunk->Next)
            if (auto* flag = FlagIn(chunk, packet)) return flag;
        return nullptr;
    }
    bool GuardsIntact() const {
        for (Chunk* chunk = m_head; chunk != nullptr; chunk = chunk->Next)
            if (chunk->Guard != GuardValue || chunk->GuardAfter != GuardValue || chunk->Used > ChunkCapacity) return false;
        return true;
    }
    std::uint32_t Bytes() const { return m_bytes; }
    /** Caller must own a cancelled build, or have fenced the submitted DMA first. */
    void Release() {
        while (m_head != nullptr) {
            Chunk* chunk = m_head;
            m_head = chunk->Next;
            chunk->~Chunk();
            psyqo_free(chunk);
        }
        if (m_budget != nullptr) m_budget->Release(m_bytes);
        m_tail = nullptr; m_budget = nullptr; m_bytes = 0;
    }
  private:
    static constexpr std::uint32_t GuardValue = 0x50534f46;
    static std::uint8_t* FlagIn(Chunk* chunk, Fragment& packet) {
        if (chunk == nullptr || chunk->Guard != GuardValue || chunk->GuardAfter != GuardValue ||
            chunk->Used > ChunkCapacity) return nullptr;
        const auto first = reinterpret_cast<std::uintptr_t>(&chunk->Packets[0]);
        const auto address = reinterpret_cast<std::uintptr_t>(&packet);
        if (address < first || address >= reinterpret_cast<std::uintptr_t>(&chunk->Packets[chunk->Used]) ||
            (address - first) % sizeof(Fragment) != 0) return nullptr;
        return &chunk->Inserted[(address - first) / sizeof(Fragment)];
    }
    Chunk* m_head = nullptr;
    Chunk* m_tail = nullptr;
    Ps1PacketOverflowBudget* m_budget = nullptr;
    std::uint32_t m_bytes = 0;
};

} // namespace helengine::ps1
