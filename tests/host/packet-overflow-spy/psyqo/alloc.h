#pragma once
#include <cstdlib>
namespace psyqo_allocator_spy {
inline bool FailAllocation = false;
inline unsigned Allocations = 0;
inline unsigned Frees = 0;
}
inline void* psyqo_malloc(std::size_t size) {
    if (psyqo_allocator_spy::FailAllocation) return nullptr;
    void* result = std::malloc(size);
    if (result != nullptr) ++psyqo_allocator_spy::Allocations;
    return result;
}
inline void psyqo_free(void* value) {
    ++psyqo_allocator_spy::Frees;
    std::free(value);
}
