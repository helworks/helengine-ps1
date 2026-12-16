# Exact animation tracks and paged records on PS1

Both facilities are opt-in. A project that includes neither header pays no static RAM cost. Neither type owns a DMA fence. The caller must wait for the last device transfer before returning its source memory.

## Forward playback of signed samples

The encoder in `C:\dev\helworks\helengine-ps1\scripts\ps1_delta16.py` accepts a buffer of little-endian signed 16-bit rows. Pass the number of values per row to `encode(rows, words)`. The asset that contains the track owns the row count, channel count, byte size, integrity check and tick rate. An unpadded byte string is returned. Up to three zero bytes can be added for alignment.

The native reader in `C:\dev\helworks\helengine-ps1\src\platform\ps1\animation\Ps1Delta16.hpp` accepts 1 to 4,096 words and 1 to 65,535 rows. The source must stay readable and disjoint from its writable workspace. Each live reader needs exactly two rows of workspace, or four bytes per word. No frame allocation occurs.

```cpp
using helengine::ps1::Ps1Delta16;
Ps1Delta16 track;
constexpr unsigned words = 12 * 60;
std::int16_t rows[Ps1Delta16::ScratchWords(words)];

// Keep the reader and rows alive for the entire clip.
if (!track.Open(bytes, size, words, frames, rows, 2 * words)) return false;
const std::int16_t *left, *right;
if (!track.Read(sample, interpolate, left, right)) return false;
// Consume left and right before advancing the reader.
track.Close();
```

Read advances through skipped rows and can return an adjacent pair for interpolation. A single-row request returns the same pointer twice. A request that needs an unavailable row fails. Reopen to restart or seek behind the two cached rows. Malformed row data invalidates the stream. The reader checks the encoding as it advances, so validate the enclosing asset before passing it to a consumer.

### Wire layout

The first row is raw. Each subsequent row starts with a little-endian unsigned 16-bit descriptor.

| Descriptor | Payload |
| --- | --- |
| 0 | Repeat the previous row |
| 0xffff | One raw row |
| 1 through 0x3fff | That many bytes of masked deltas |
| 0x4000 plus length | Bit-packed residuals relative to the previous row |
| 0xc000 plus length | Bit-packed residuals relative to twice the previous row minus the row before it |

The last mode requires two decoded rows. The high bits `10` are reserved. Payloads must consume the declared byte count exactly.

A masked group begins with one byte for up to eight values. In channel order, a set bit denotes a signed 16-bit absolute value and a clear bit denotes a signed 8-bit delta. Bit zero describes the first channel. Unused bits in the last mask must be clear.

A packed group starts with a byte whose low five bits give a width from 0 to 16. Bits 6 and 7 must be clear. The optional bit 5 borrows the displacement of the preceding group in this row. The first group cannot borrow. For channel `i`, a linked group predicts `previous[i] + current[i-12] - previous[i-12]`, including inside a linear row. It reads only reconstructed channels. The decoder still needs exactly two rows. The encoder enables this comparison only with `encode(rows, words, linked=True)`. The default continues to produce the original unlinked format. An older reader cannot consume linked groups.

Up to twelve values use each width. Subtract the estimate, wrap to signed 16 bits and apply ZigZag. Pack the results from the least significant bit onward, filling the last byte with zero high bits. A width of zero copies the estimates. The encoder picks the shortest representation for each row and falls back to raw values when the payload would not shrink.

For expansion over previously consumed input, `FirstUnread()` reports the earliest byte the reader can still access. Check that the exclusive end of each output write is at or below this address in the same allocation. Keep both scratch rows separate from that allocation. Closing the track or rejecting a malformed row invalidates the cursor.

## Lossless strips of VRAM words

`C:\dev\helworks\helengine-ps1\scripts\ps1_indexed16.py` encodes one strip of 1 to 4,096 little-endian 16-bit pixels. A little-endian count of zero introduces raw words. Counts of 1 through 256 introduce that many palette words, then one unsigned index byte per pixel. The encoder uses raw storage when the palette would not save space. Transparent zero, bit 15 and every other bit survive unchanged.

`C:\dev\helworks\helengine-ps1\src\platform\ps1\rendering\Ps1Indexed16.hpp` provides `Ps1Indexed16::Decode(cursor, remaining, destination, pixels)`. The destination must hold the complete strip and be disjoint from the input. Success advances the cursor and reduces the remaining count. On failure discard that strip and abort its upload. The container supplies the pixel count, strip count, maximum byte length and checksum. Wait for the last GPU transfer before reusing the output.

Compile `C:\dev\helworks\helengine-ps1\tests\host\Ps1Indexed16Tests.cpp` as a host C++20 executable with assertions enabled. Pass it to `C:\dev\helworks\helengine-ps1\scripts\test-ps1-indexed16.py` for raw, indexed, malformed and randomized pages.

## Paged allocation for short-lived records

`C:\dev\helworks\helengine-ps1\src\platform\ps1\memory\Ps1RecordPool.hpp` stores fixed-size records of 32-bit words. It is intended for plain data without constructors, destructors or ownership of external resources. A handle belongs to one live pool. Resolve it before access. A pointer stays at its address until release. Data is uninitialized on allocation.

```cpp
struct Heap {
    static void* Allocate(unsigned bytes) { return psyqo_malloc(bytes); }
    static void Free(void* p) { psyqo_free(p); }
};
using Pool = helengine::ps1::Ps1RecordPool<16, 16, 16, Heap>;
Pool pool;
pool.SetBudgetBytes(8 * Pool::PageBytes);
helengine::ps1::Ps1RecordHandle id{};
if (auto* data = pool.Create(id)) {
    data[0] = 42;
    // Finish every use of data, including DMA, before release.
    pool.Release(id);
}
pool.Trim();
```

The template arguments give the number of words per record, records per page, maximum pages and page allocator. The pool grows one page at a time. Each page contains a 12-byte header and four generation bytes per record beyond its payload. It initializes the free list on acquisition. A failed allocation leaves the output handle unchanged. The serial never wraps. After 4,294,967,295 successful allocations the pool refuses further creation until reconstructed. Destroying the pool invalidates all its handles.

`SetBudgetBytes` adjusts the growth limit, rounding down to whole pages. Reducing this limit preserves live records. `Trim(n)` returns empty pages, retaining up to n empty pages within the current budget. Call it between frames or at scene transitions. A single live record pins its page. `ReservedBytes()` counts page bytes. Account for the pool's own fixed table, holder-side handles and allocator overhead separately.

## Streaming a checked file

Use `C:\dev\helworks\helengine-ps1\src\platform\ps1\modules\Ps1DiscStream.hpp` with a dedicated DMA-safe sector ring. A successful open borrows that storage until a close has completed. Continue calling `Pump()` after `Close()`, including on errors. Reuse the buffer only after `Closed()` and zero `WorkspaceBytes()`. Physical transfer counters include sector padding. A consumer must use logical lengths.

`ReadContiguous(bytes, visit)` presents a contiguous ready slice to a synchronous callback. The consumer cursor advances only on success, after the last CPU read. Returning false keeps the data readable. Never keep the pointer, queue a DMA from it or reenter the same stream from the callback. For a wrapped range use `Read` into separate storage. Use a ring whose size is a multiple of the page size and start on a page boundary to avoid wraps in a fixed-size loop.

The incremental reader in `C:\dev\helworks\helengine-ps1\src\platform\ps1\modules\Ps1StreamPages.hpp` has two modes.

- `Begin(packedBytes, outputBytes, digest)` expects pages of up to 8,192 decoded bytes. Each little-endian header contains a packed and a decoded length (two unsigned 16-bit integers) and a 32-bit check. Equal lengths denote raw data. The high bit of a compressed token selects a run of one byte. Otherwise the payload contains literals. The low seven bits plus one give the byte count. Use `Poll` with a disjoint destination and a temporary page of 8,192 bytes.
- `BeginDirect(bytes, capacity, digest)` expects a raw extent with no page headers. Its final destination is the DMA ring itself. The extent must fit, have positive size and end on a 32-bit word boundary. Call `PollDirect` with the same buffer until complete. Do not read, seek or recycle that buffer during the operation.

Each poll verifies at most one page. A pending result is normal. An invalid result poisons the current extent. For each page start with its one-based number and accumulate little-endian words as `sum = sum * 33 + word` modulo 2³². The aggregate starts at zero and folds the page sums by the same rule. Checks cover decoded bytes only, including the short last page. Publish no destination until the aggregate matches and the drive has closed. These checks detect accidental damage. Use an authenticated source for untrusted content.

For a split animation, keep each track's two scratch rows live. `Continue(data, size, first, rows)` accepts the next contiguous run of encoded delta rows, without a second raw key. The first row number must equal the number previously supplied. The call finishes any skipped rows in the old segment before switching pointers. Release the old buffer only after every dependent reader has advanced or closed. On failure stop using the asset.

`Ps1RecordPool::CreateCopy` copies one record from a separate, word-aligned source. It can run inside the visitor. The record stays in its own page after the slice has been returned. Check the result of each allocation. Never retry a partly committed batch without first undoing the successful inserts.

## Two command lists with bounded overflow

`C:\dev\helworks\helengine-ps1\src\platform\ps1\rendering\Ps1FramePages.hpp` provides `Ps1InlineFramePages<T, Base, Width, Limit>`. Keep one instance per display parity in DMA-safe memory. The base is part of the object. Begin a reuse with `Begin(gpu, idleSubmissions)`, then reserve by sequential index starting at zero. A failed reservation leaves the caller's index unchanged. Test the pointer before linking a command. Extra pages never move already-linked packets.

`Reserve(index, extraBudget)` bounds new page charges per list. `ExtraBytes()` and `PeakExtraBytes()` exclude the inline object. The limit applies even to a partially used last page. Begin checks the page guards and waits for the outstanding chain before returning idle pages. The default delay counts eight uses of that parity. Fence the last chain before invoking destructors or recycling the containing storage.

## Verification

Run `C:\dev\helworks\helengine-ps1\scripts\test-stream-memory.ps1` from the PS1 checkout. It runs six native tests in the pinned offline container with address and undefined behavior sanitizers, then exercises the two encoders against the native readers. The integration and sustained record workload are described in `C:\dev\helprojs\engrenagens\tests\ps1_memory\STREAMING.md`.

Use the pinned toolchain from `C:\dev\helworks\helengine-ps1\toolchain.lock.json`. The tests under `C:\dev\helworks\helengine-ps1\tests\host\Ps1Delta16Tests.cpp` and `C:\dev\helworks\helengine-ps1\tests\host\Ps1RecordPoolTests.cpp` are host C++20 executables. Keep assertions enabled, add the platform source include directory, and run with AddressSanitizer and UndefinedBehaviorSanitizer. Run the record test directly. Pass the delta executable to `C:\dev\helworks\helengine-ps1\scripts\test-ps1-delta16.py` for the cross-language checks.

The campaign integration, replay measurements and page size sweep are documented in `C:\dev\helprojs\engrenagens\tests\ps1_memory\CAMPAIGN.md`. The campaign uses the track reader. The record pool is exercised in a separate diagnostic, so its benchmark code and test records stay out of the game.
