/* CPU-only streaming storage for the experimental Mednafen PSX 256 MiB map.
 * Keep exactly one arena owner. The caller must verify the launch profile.
 * Data in this range must never be submitted directly to any DMA channel. */
#ifndef HELENGINE_PS1_STREAM_ARENA_H
#define HELENGINE_PS1_STREAM_ARENA_H

#include <stddef.h>
#include <stdint.h>

#ifndef HELENGINE_PS1_STREAM_256_MIB
#define HELENGINE_PS1_STREAM_256_MIB 0
#endif
#if HELENGINE_PS1_STREAM_256_MIB != 0 && HELENGINE_PS1_STREAM_256_MIB != 1
#error "HELENGINE_PS1_STREAM_256_MIB must be 0 or 1"
#endif

#define HE_PS1_STREAM_BEGIN ((uintptr_t)0x81000000u)
#define HE_PS1_STREAM_END   ((uintptr_t)0x90000000u)
#define HE_PS1_STREAM_BYTES (HE_PS1_STREAM_END - HE_PS1_STREAM_BEGIN)

typedef struct he_ps1_stream_arena {
    uintptr_t next;
} he_ps1_stream_arena;

/* Initialization and reset touch only the caller's cursor. Reset invalidates
 * all earlier allocations. It neither probes nor clears the emulated RAM. */
static inline int he_ps1_stream_init(he_ps1_stream_arena *arena)
{
    if (!arena) return 0;
    arena->next = HELENGINE_PS1_STREAM_256_MIB ? HE_PS1_STREAM_BEGIN : 0;
    return HELENGINE_PS1_STREAM_256_MIB;
}

static inline size_t he_ps1_stream_remaining(const he_ps1_stream_arena *arena)
{
    if (!HELENGINE_PS1_STREAM_256_MIB || !arena ||
        arena->next < HE_PS1_STREAM_BEGIN || arena->next > HE_PS1_STREAM_END)
        return 0;
    return HE_PS1_STREAM_END - arena->next;
}

/* No allocation on zero length, invalid alignment, exhaustion or overflow. */
static inline void *he_ps1_stream_alloc(he_ps1_stream_arena *arena,
                                        size_t bytes, size_t alignment)
{
    const size_t available = he_ps1_stream_remaining(arena);
    uintptr_t padding, address;
    if (!bytes || bytes > available || !alignment ||
        alignment > HE_PS1_STREAM_BYTES || (alignment & (alignment - 1)))
        return NULL;
    padding = ((uintptr_t)0 - arena->next) & (alignment - 1);
    if (padding > available - bytes) return NULL;
    address = arena->next + padding;
    arena->next = address + bytes;
    return (void *)address;
}

/* Validate the used high extent and the caller's low staging range. The
 * caller still owns the per-allocation bounds and device synchronization. */
static inline int he_ps1_stream_can_copy(const he_ps1_stream_arena *arena,
                                         const void *high, const void *low,
                                         size_t bytes)
{
    const uintptr_t h = (uintptr_t)high, l = (uintptr_t)low;
    if (!HELENGINE_PS1_STREAM_256_MIB || !arena || !bytes ||
        arena->next > HE_PS1_STREAM_END || h < HE_PS1_STREAM_BEGIN ||
        h >= arena->next || bytes > arena->next - h || (l & 3u))
        return 0;
    if (l >= 0x80010000u && l < 0x801f0000u)
        return bytes <= 0x801f0000u - l;
    if (l >= 0xa0010000u && l < 0xa01f0000u)
        return bytes <= 0xa01f0000u - l;
    return 0;
}

/* These helpers make CPU copies only. No DMA addresses are derived here. */
static inline int he_ps1_stream_store(const he_ps1_stream_arena *arena,
                                      void *high, const void *low, size_t bytes)
{
    size_t i;
    if (!he_ps1_stream_can_copy(arena, high, low, bytes)) return 0;
    for (i = 0; i < bytes; ++i)
        ((unsigned char *)high)[i] = ((const unsigned char *)low)[i];
    return 1;
}

static inline int he_ps1_stream_fetch(const he_ps1_stream_arena *arena,
                                      void *low, const void *high, size_t bytes)
{
    size_t i;
    if (!he_ps1_stream_can_copy(arena, high, low, bytes)) return 0;
    for (i = 0; i < bytes; ++i)
        ((unsigned char *)low)[i] = ((const unsigned char *)high)[i];
    return 1;
}

#endif
