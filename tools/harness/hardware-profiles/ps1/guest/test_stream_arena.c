/* Native 64-bit unit test. Only two private host pages are accessed. */
#include "ps1_stream_arena.h"
#include <assert.h>
#include <stdio.h>
#ifdef NDEBUG
#error "Run with assertions enabled"
#endif

#if HELENGINE_PS1_STREAM_256_MIB
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#else
#include <sys/mman.h>
#endif

#define PAGE_BYTES 65536u
static unsigned char *private_page(uintptr_t address)
{
    void *where = (void *)address;
#ifdef _WIN32
    void *p = VirtualAlloc(where, PAGE_BYTES, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
#else
    /* Hint only. Never use MAP_FIXED to displace an existing mapping. */
    void *p = mmap(where, PAGE_BYTES, PROT_READ | PROT_WRITE,
                   MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
#endif
    assert(p == where);
    return (unsigned char *)p;
}

static void drop_page(void *p)
{
#ifdef _WIN32
    assert(VirtualFree(p, 0, MEM_RELEASE));
#else
    assert(munmap(p, PAGE_BYTES) == 0);
#endif
}

static void test_roundtrip(void)
{
    he_ps1_stream_arena a;
    unsigned char *scratch = private_page(0x80010000u);
    unsigned char *cache = private_page(HE_PS1_STREAM_BEGIN);
    unsigned char *sector;
    size_t i;

    cache[0] = 23;
    assert(he_ps1_stream_init(&a));
    assert(cache[0] == 23);
    sector = (unsigned char *)he_ps1_stream_alloc(&a, 2048, 64);
    assert(sector == cache && cache[0] == 23);
    for (i = 0; i < 2048; ++i) scratch[i] = (unsigned char)(i * 31u);
    scratch[4096] = 77;
    cache[2048] = 99;
    assert(he_ps1_stream_store(&a, sector, scratch, 2048));
    assert(he_ps1_stream_fetch(&a, scratch + 2048, sector, 2048));
    for (i = 0; i < 2048; ++i) {
        assert(cache[i] == scratch[i]);
        assert(scratch[i + 2048] == scratch[i]);
    }
    assert(scratch[4096] == 77 && cache[2048] == 99);
    assert(!he_ps1_stream_store(&a, sector, scratch, 2049));
    assert(!he_ps1_stream_fetch(&a, sector, scratch, 2048));
    assert(!he_ps1_stream_store(&a, sector, sector, 16));
    assert(he_ps1_stream_init(&a));
    assert(!he_ps1_stream_fetch(&a, scratch, sector, 1));
    assert(cache[1] == 31);
    drop_page(cache);
    drop_page(scratch);
}

static void test_bounds(void)
{
    he_ps1_stream_arena a;
    void *first;
    const size_t all = HE_PS1_STREAM_BYTES;
    assert(all == 240u * 1024 * 1024);
    assert(he_ps1_stream_init(&a));
    assert(he_ps1_stream_remaining(&a) == all);
    first = he_ps1_stream_alloc(&a, 1, 1);
    assert((uintptr_t)first == HE_PS1_STREAM_BEGIN);
    assert((uintptr_t)he_ps1_stream_alloc(&a, 1, 2048) == HE_PS1_STREAM_BEGIN + 2048);
    assert(!he_ps1_stream_alloc(&a, 0, 1));
    assert(!he_ps1_stream_alloc(&a, 1, 0));
    assert(!he_ps1_stream_alloc(&a, 1, 3));
    assert(!he_ps1_stream_alloc(&a, 1, SIZE_MAX));
    assert(!he_ps1_stream_alloc(&a, SIZE_MAX, 64));
    assert(!he_ps1_stream_alloc(&a, all - 2049, 64));
    assert(he_ps1_stream_remaining(&a) == all - 2049);
    assert(he_ps1_stream_alloc(&a, all - 2049, 1));
    assert(a.next == HE_PS1_STREAM_END);
    assert(!he_ps1_stream_remaining(&a) && !he_ps1_stream_alloc(&a, 1, 1));
    assert(he_ps1_stream_can_copy(&a, (void *)(a.next - 4), (void *)0xa01efffc, 4));
    assert(!he_ps1_stream_can_copy(&a, (void *)(a.next - 4), (void *)0xa0010000, 5));
    assert(!he_ps1_stream_can_copy(&a, first, (void *)0x801efffc, 5));
    assert(!he_ps1_stream_can_copy(&a, first, (void *)0x8000fffc, 4));
    assert(!he_ps1_stream_can_copy(&a, first, (void *)0x80010001, 1));
    assert(!he_ps1_stream_can_copy(&a, first, (void *)0x80010000, SIZE_MAX));
    assert(!he_ps1_stream_can_copy(&a, first, (void *)0x81010000, 4));
    assert(he_ps1_stream_init(&a) && he_ps1_stream_alloc(&a, all, 2048) == first);
    a.next = UINTPTR_MAX;
    assert(!he_ps1_stream_alloc(&a, 1, 1));
    a.next = 0;
    assert(!he_ps1_stream_alloc(&a, 1, 1));
}
#endif

int main(void)
{
    assert(!he_ps1_stream_init(NULL));
    assert(!he_ps1_stream_alloc(NULL, 1, 1));
#if HELENGINE_PS1_STREAM_256_MIB
    test_bounds();
    test_roundtrip();
    puts("PASS: high arena, 240 MiB bounds, 2048-byte round trip");
#else
    he_ps1_stream_arena a;
    assert(!he_ps1_stream_init(&a));
    assert(!he_ps1_stream_remaining(&a));
    a.next = HE_PS1_STREAM_BEGIN;
    assert(!he_ps1_stream_alloc(&a, 1, 1));
    a.next = HE_PS1_STREAM_END;
    assert(!he_ps1_stream_store(&a, (void *)HE_PS1_STREAM_BEGIN, (void *)0x80010000, 1));
    puts("PASS: ordinary build cannot use the high arena");
#endif
    return 0;
}
