#pragma once

#include <cstdint>

namespace helengine::ps1 {

// Exact, forward-only playback of little-endian signed 16-bit rows. The
// caller owns each block until Continue() succeeds or Close() is called.
// The two scratch rows stay live across block boundaries until Close().
// Seeking backwards requires another Open(). No allocations or exceptions.
class Ps1Delta16 final {
  public:
    static constexpr unsigned MaxWords = 4096;
    static constexpr unsigned ScratchWords(unsigned words) { return words * 2; }

    // The caller supplies the dimensions from the enclosing asset. Up to
    // three zero bytes at the end are allowed for a 4-byte-aligned next asset.
    bool Open(const std::uint8_t* data, unsigned size, unsigned words, unsigned frames,
              std::int16_t* scratch, unsigned capacityWords) {
        Close();
        if (!data || !scratch || !words || words > MaxWords || !frames || frames > 65535 ||
            capacityWords < ScratchWords(words) || size < 2 * words + 2 * (frames - 1)) return false;
        m_Read = data + 2 * words;
        m_End = data + size;
        m_Words = words;
        m_Frames = frames;
        m_Index = 0;
        m_Rows = scratch;
        CopyRaw(data, scratch);
        if (frames == 1 && !TailValid()) { Close(); return false; }
        return true;
    }

    // Append complete delta rows without copying the old block. A caller
    // rendering fewer frames than the simulation still needs the last pair
    // for interpolation and the linear predictor. Drain any skipped rows
    // before releasing the old input. The new block has no absolute prefix.
    bool Continue(const std::uint8_t* data, unsigned size, unsigned first, unsigned frames) {
        if (!m_Rows || !data || first != m_Frames || !frames ||
            frames > 65535 - first || size < 2 * frames) return false;
        while (m_Index + 1 < first) {
            if (!Advance()) { Close(); return false; }
        }
        m_Read = data;
        m_End = data + size;
        m_Frames += frames;
        return true;
    }

    void Close() {
        m_Rows = nullptr;
        m_Read = m_End = nullptr;
    }

    // Callers expanding into a consumed prefix must keep the output end at
    // or before this cursor. Scratch remains disjoint from both regions.
    const std::uint8_t* FirstUnread() const { return m_Read; }

    // At sub-frame positions the caller can request two consecutive rows.
    // On success both pointers remain valid until the next advancing call.
    // A malformed row invalidates the stream rather than returning partial data.
    bool Read(unsigned index, bool pair, const std::int16_t*& first, const std::int16_t*& second) {
        first = second = nullptr;
        if (!m_Rows || index >= m_Frames || index + unsigned(pair) >= m_Frames ||
            index + 1 < m_Index) return false;
        while (m_Index < index + unsigned(pair)) {
            if (!Advance()) { Close(); return false; }
        }
        first = Row(index);
        second = pair ? Row(index + 1) : first;
        return true;
    }

  private:
    const std::uint8_t* m_Read = nullptr;
    const std::uint8_t* m_End = nullptr;
    std::int16_t* m_Rows = nullptr;
    unsigned m_Words = 0, m_Frames = 0, m_Index = 0;

    std::int16_t* Row(unsigned index) const {
        return m_Rows + (index & 1u) * m_Words;
    }

    static unsigned U16(const std::uint8_t* bytes) {
        return bytes[0] | (unsigned(bytes[1]) << 8);
    }

    void CopyRaw(const std::uint8_t* data, std::int16_t* dest) const {
#if defined(__BYTE_ORDER__) && __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
        __builtin_memcpy(dest, data, m_Words * 2);
#else
        for (unsigned i = 0; i < m_Words; ++i) dest[i] = std::int16_t(U16(data + i * 2));
#endif
    }

    bool TailValid() const {
        if (m_End - m_Read > 3) return false;
        for (const auto* p = m_Read; p != m_End; ++p) if (*p) return false;
        return true;
    }

    // The destination is still the row i-2, so a constant-velocity estimate
    // needs no third row. Each group starts on a byte boundary.
    bool Unpack(const std::uint8_t* end, const std::int16_t* prev,
                std::int16_t* dest, bool linear) {
        auto* p = m_Read;
        if (linear && m_Index < 2) return false;
        unsigned left = m_Words;
        while (left) {
            if (p == end) return false;
            const unsigned tag = *p++;
            const bool linked = (tag & 0x20u) != 0;
            const unsigned width = tag & ~0x20u;
            const unsigned n = left < 12 ? left : 12;
            if ((linked && left == m_Words) || width > 16 ||
                unsigned(end - p) < (width * n + 7) / 8) return false;
            // A linked group adds the previous group's actual displacement
            // in this row. It needs no extra history or temporary row.
            const auto* from = linked ? prev - 12 : dest;
            const auto* to = linked ? dest - 12 : prev;
            const bool predict = linked || linear;
            const unsigned mask = (1u << width) - 1;
#if defined(__BYTE_ORDER__) && __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
            // On the R3000A an unaligned word load can replace the inner
            // byte-accumulation loop. Never read past a row, even for padding.
            const unsigned bytes = (width * n + 7) / 8;
            if (n == 12 && width && unsigned(end - p) >= bytes + 3) {
                unsigned bit = 0;
                for (unsigned i = 0; i < 12; ++i, bit += width) {
                    unsigned word;
                    __builtin_memcpy(&word, p + (bit >> 3), 4);
                    const unsigned code = (word >> (bit & 7)) & mask;
                    const int delta = int(code >> 1) ^ -int(code & 1);
                    const int estimate = prev[i] + (predict ? int(to[i]) - from[i] : 0);
                    dest[i] = std::int16_t(estimate + delta);
                }
                p += bytes;
                if ((bit & 7) && (p[-1] >> (bit & 7))) return false;
                dest += 12;
                prev += 12;
                left -= 12;
                continue;
            }
#endif
            unsigned buf = 0, available = 0;
            for (unsigned i = 0; i < n; ++i) {
                while (available < width) {
                    buf |= unsigned(*p++) << available;
                    available += 8;
                }
                const unsigned code = buf & mask;
                const int delta = int(code >> 1) ^ -int(code & 1);
                const int estimate = prev[i] + (predict ? int(to[i]) - from[i] : 0);
                dest[i] = std::int16_t(estimate + delta);
                buf >>= width;
                available -= width;
            }
            if (buf) return false;
            prev += n;
            dest += n;
            left -= n;
        }
        return p == end;
    }

    bool Advance() {
        if (m_End - m_Read < 2) return false;
        const unsigned size = U16(m_Read);
        m_Read += 2;
        const auto* prev = Row(m_Index);
        auto* dest = Row(++m_Index);
        if (size == 0) {
            __builtin_memcpy(dest, prev, 2 * m_Words);
        } else if (size == 0xffff) {
            if (unsigned(m_End - m_Read) < 2 * m_Words) return false;
            CopyRaw(m_Read, dest);
            m_Read += 2 * m_Words;
        } else if (size & 0x4000) {
            const unsigned bytes = size & 0x3fff;
            if (bytes > unsigned(m_End - m_Read) ||
                !Unpack(m_Read + bytes, prev, dest, (size & 0x8000) != 0)) return false;
            m_Read += bytes;
        } else {
            if ((size & 0x8000) || unsigned(m_End - m_Read) < size) return false;
            const auto* end = m_Read + size;
            const auto* p = m_Read;
            unsigned left = m_Words;
            while (left) {
                const unsigned count = left < 8 ? left : 8;
                if (unsigned(end - p) < 1 + count) return false;
                unsigned mask = *p++;
                if (!mask && count == 8) {
                    for (unsigned i = 0; i < 8; ++i)
                        dest[i] = std::int16_t(prev[i] + std::int8_t(p[i]));
                    p += 8;
                } else {
                    for (unsigned i = 0; i < count; ++i, mask >>= 1) {
                        if (mask & 1) {
                            if (end - p < 2) return false;
                            dest[i] = std::int16_t(U16(p));
                            p += 2;
                        } else {
                            if (p == end) return false;
                            dest[i] = std::int16_t(prev[i] + std::int8_t(*p++));
                        }
                    }
                    if (mask) return false;
                }
                dest += count;
                prev += count;
                left -= count;
            }
            if (p != end) return false;
            m_Read = end;
        }
        return m_Index + 1 < m_Frames || TailValid();
    }
};

} // namespace helengine::ps1
