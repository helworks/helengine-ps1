#pragma once

namespace helengine::ps1 {

/// Save and disable in a single volatile block. A nonvolatile mfc0 can move into the
/// delay slot of a call, or past the mtc0, leaving the VBlank and CD interrupts masked.
inline unsigned HvidDisableInterrupts() {
    unsigned saved;
    constexpr unsigned disabled = 0x40000000;
    asm volatile("mfc0 %0, $12 ; nop ; mtc0 %1, $12 ; nop ; nop"
                 : "=&r"(saved) : "r"(disabled) : "memory");
    return saved;
}

inline void HvidRestoreInterrupts(unsigned saved) {
    asm volatile("mtc0 %0, $12 ; nop ; nop" : : "r"(saved) : "memory");
}

} // namespace helengine::ps1
