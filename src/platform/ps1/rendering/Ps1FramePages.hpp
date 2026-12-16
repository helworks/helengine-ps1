#pragma once
#include "psyqo/alloc.h"
#include <cstdint>
#include <new>

namespace helengine::ps1 {

/// Limits apply to each parity context, including allocator overhead and transient overflow.
/// IdleSubmissions counts uses of that parity. Zero trims immediately after the DMA fence.
struct Ps1FrameProfile {
    unsigned LimitBytes = 224u * 1024u;
    unsigned IdleSubmissions = 8;
    /// Shared CPU staging cap, separate from the two GPU chains. Cached strings are owned by Core.
    unsigned UiStagingBytes = 80u * 1024u;
    unsigned CachedLabels = 8;
    unsigned Cameras = 8;
    unsigned Flat = 65535;
    unsigned Gouraud = 65535;
    unsigned Ui = 256;
    unsigned Textured = 512;
    bool Valid() const {
        return Cameras >= 1 && Cameras <= 8 && Flat <= 65535 && Gouraud <= 65535 &&
               Ui <= 256 && Textured <= 512 && CachedLabels <= 8 && IdleSubmissions <= 65535;
    }
    bool operator==(const Ps1FrameProfile&) const = default;
};

/// Register resident game code only. The scene ID is borrowed for the duration of the call.
/// Resolve on every frame so the game can change a scene's limits without reloading it.
using Ps1FrameProfileResolver = void (*)(const char* sceneId, Ps1FrameProfile& profile);
inline Ps1FrameProfileResolver ResolvePs1FrameProfile = nullptr;

/// Stable pages. A growing pool never relocates a packet that has been linked into an OT.
/// The caller owns the byte counter and must fence queued pages before trimming them.
template<class T, unsigned Width, unsigned Limit>
class Ps1FramePages final {
    static constexpr unsigned Guard = 0x50414745u;
    struct Page {
        unsigned Before = Guard;
        T Slots[Width];
        unsigned After = Guard;
    };
    static constexpr unsigned Charge = (sizeof(Page) + 8u + 7u) & ~7u;
    static constexpr unsigned MaxPages = (Limit + Width - 1) / Width;
    Page* m_pages[MaxPages]{};
    unsigned m_count = 0;
    unsigned m_idle = 0;
  public:
    Ps1FramePages() = default;
    Ps1FramePages(const Ps1FramePages&) = delete;
    Ps1FramePages& operator=(const Ps1FramePages&) = delete;
    ~Ps1FramePages() { unsigned ignored = m_count * Charge; Trim(0, ignored); }

    T& operator[](unsigned index) { return m_pages[index / Width]->Slots[index % Width]; }
    const T& operator[](unsigned index) const { return m_pages[index / Width]->Slots[index % Width]; }
    unsigned Capacity() const { return m_count == MaxPages ? Limit : m_count * Width; }

    bool Ensure(unsigned index, unsigned& reserved, unsigned remaining) {
        const unsigned page = index / Width;
        if (page < m_count) return true;
        if (page != m_count || index >= Limit || remaining < Charge) return false;
        void* memory = psyqo_malloc(sizeof(Page));
        if (!memory) return false;
        m_pages[m_count++] = new (memory) Page();
        reserved += Charge;
        m_idle = 0;
        return true;
    }

    /// The packet is the first member of the slot. Reject foreign and interior pointers.
    unsigned Index(const void* packet, unsigned used) const {
        if (used && packet == &(*this)[used - 1]) return used - 1;
        const auto address = reinterpret_cast<std::uintptr_t>(packet);
        for (unsigned i = m_count; i > 0; --i) {
            const auto delta = address - reinterpret_cast<std::uintptr_t>(m_pages[i-1]->Slots);
            if (delta < Width * sizeof(T) && delta % sizeof(T) == 0) {
                const unsigned index = (i - 1) * Width + delta / sizeof(T);
                if (index < used) return index;
            }
        }
        return used;
    }

    bool GuardsIntact() const {
        for (unsigned i = 0; i < m_count; ++i)
            if (m_pages[i]->Before != Guard || m_pages[i]->After != Guard) return false;
        return true;
    }

    bool ShouldTrim(unsigned used, unsigned delay) {
        if (used + Width > m_count * Width) { m_idle = 0; return false; }
        return ++m_idle > delay;
    }

    void Trim(unsigned used, unsigned& reserved) {
        while (m_count && (m_count - 1) * Width >= used) {
            Page* page = m_pages[--m_count];
            page->~Page();
            psyqo_free(page);
            m_pages[m_count] = nullptr;
            reserved -= Charge;
        }
        m_idle = 0;
    }
};

} // namespace helengine::ps1
