#pragma once
#include <cstdint>
#include <type_traits>

namespace helengine::ps1 {

/// Shrink only lists of borrowed pointers. Trimming the backing store leaves each object in place.
/// A short dip in occupancy never erases a reserve requested for an upcoming batch.
class Ps1ReferenceCapacity final {
  public:
    static constexpr unsigned Floor = 16;
    static constexpr unsigned LowFrames = 12;

    /// Called after the last traversal and before the next update. The allocator probe lets an
    /// optional trim yield under pressure instead of invoking the fatal new handler in EASTL.
    template<class List, class CanAllocate>
    void Observe(List& items, CanAllocate canAllocate) {
        using Element = typename List::value_type;
        static_assert(std::is_pointer_v<Element>);
        const auto target = Target(items.size(), items.capacity());
        if (target && canAllocate(target * sizeof(Element))) items.set_capacity(target);
    }

  private:
    std::uint8_t m_low = 0;

    unsigned Target(unsigned count, unsigned capacity) {
        if (capacity < 2 * Floor || count > capacity / 4) {
            m_low = 0;
            return 0;
        }
        if (++m_low < LowFrames) return 0;
        m_low = 0;
        // Keep 50% headroom, rounded up to eight pointers. The floor covers Core's initial lists.
        const auto rounded = (count + (count + 1u) / 2u + 7u) & ~7u;
        return rounded < Floor ? Floor : rounded;
    }
};

} // namespace helengine::ps1
