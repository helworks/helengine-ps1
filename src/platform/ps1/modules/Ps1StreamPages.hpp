#pragma once
#include <cstdint>

namespace helengine::ps1 {

/// <summary>Incrementally reads a checked run-length encoded extent from a Ps1DiscStream.
/// The caller owns the ring and a single temporary page. Keep the destination private
/// until the whole extent passes validation. Pump and close the drive separately.</summary>
class Ps1StreamPages final {
public:
    static constexpr unsigned PageBytes = 8192;
    struct Header { std::uint16_t packed, raw; std::uint32_t sum; };
    static_assert(sizeof(Header) == 8);
    enum class Result { Pending, Page, Complete, Invalid };

    /// <summary>For a raw extent that fits the caller's DMA ring. The ring
    /// is the final destination. Its contents remain private until the digest
    /// passes and the device has closed. Do not consume or seek the stream.</summary>
    bool BeginDirect(unsigned bytes, unsigned capacity, unsigned expectedDigest) {
        *this = Ps1StreamPages{};
        if (!bytes || bytes % 4 || bytes > capacity) return false;
        Length = bytes;
        Expected = expectedDigest;
        Direct = true;
        State = Result::Pending;
        return true;
    }

    template<class Stream>
    Result PollDirect(Stream& source, const std::uint8_t* ring) {
        if (State == Result::Invalid || State == Result::Complete) return State;
        if (!Direct || !ring || source.Failed()) return Fail();
        const unsigned available = source.Available();
        if (available > Length || available < Written) return Fail();
        const unsigned left = Length - Written;
        const unsigned bytes = left < PageBytes ? left : PageBytes;
        if (available - Written < bytes) return Result::Pending;
        Digest = Digest * 33u + Checksum(ring + Written, bytes, Pages + 1u);
        ++Pages;
        Written += bytes;
        if (Written < Length) return Result::Page;
        if (Digest != Expected) return Fail();
        return State = Result::Complete;
    }

    /// <summary>Start a new extent. PackedBytes includes the headers and excludes physical padding.</summary>
    bool Begin(unsigned packedBytes, unsigned outputBytes, unsigned expectedDigest) {
        *this = Ps1StreamPages{};
        if (!outputBytes || outputBytes % 4) return false;
        const unsigned pages = 1u + (outputBytes - 1u) / PageBytes;
        const unsigned headers = pages * sizeof(Header);
        if (packedBytes <= headers || packedBytes - headers > outputBytes) return false;
        Remaining = packedBytes;
        Length = outputBytes;
        Expected = expectedDigest;
        State = Result::Pending;
        return true;
    }

    /// <summary>Consume at most one page without waiting for more bytes. A split header
    /// remains pending until the payload arrives. The ring must fit one encoded page.</summary>
    template<class Stream>
    Result Poll(Stream& source, std::uint8_t* destination, std::uint8_t* scratch) {
        if (State == Result::Invalid || State == Result::Complete) return State;
        if (Direct || !destination || !scratch || source.Failed()) return Fail();
        if (!Current.packed) {
            if (Remaining < sizeof(Header)) return Fail();
            if (source.Available() < sizeof(Header)) return Result::Pending;
            if (!source.Read(&Current, sizeof(Header))) return Fail();
            Remaining -= sizeof(Header);
            const unsigned left = Length - Written;
            if (Current.raw != (left < PageBytes ? left : PageBytes) ||
                !Current.packed || Current.packed > Current.raw || Current.packed > Remaining) return Fail();
            if ((left == Current.raw) != (Current.packed == Remaining)) return Fail();
        }
        if (source.Available() < Current.packed) return Result::Pending;
        auto* out = destination + Written;
        const bool packed = Current.packed < Current.raw;
        if (!source.Read(packed ? scratch : out, Current.packed)) return Fail();
        if (packed && !Expand<1>(scratch, Current.packed, out, Current.raw, 128)) return Fail();
        if (Checksum(out, Current.raw, Pages + 1u) != Current.sum) return Fail();
        Remaining -= Current.packed;
        Written += Current.raw;
        Digest = Digest * 33u + Current.sum;
        ++Pages;
        Compressed += unsigned(packed);
        Current.packed = 0;
        if (Written < Length) return Result::Page;
        if (Remaining || Digest != Expected) return Fail();
        State = Result::Complete;
        return State;
    }

    /// <summary>Validate one disjoint page of literals and runs of 1-128 bytes or halfwords.
    /// Equal input and output lengths denote uncompressed storage.</summary>
    template<unsigned Width>
    static bool Expand(const std::uint8_t* src, unsigned bytes, std::uint8_t* out,
                       unsigned size, unsigned limit) {
        static_assert(Width == 1 || Width == 2);
        if (!src || !out || !size || !bytes || bytes > size || size > PageBytes || size % Width) return false;
        if (bytes == size) {
            __builtin_memcpy(out, src, size);
            return true;
        }
        while (bytes) {
            const unsigned token = *src++;
            --bytes;
            const unsigned n = (token & 127) + 1;
            const unsigned written = n * Width;
            const unsigned used = (token & 128) ? Width : written;
            if (n > limit || used > bytes || written > size) return false;
            if (!(token & 128)) {
                __builtin_memcpy(out, src, written);
            } else if constexpr (Width == 1) {
                __builtin_memset(out, src[0], written);
            } else {
                for (unsigned j = 0; j < n; ++j) __builtin_memcpy(out + 2 * j, src, 2);
            }
            src += used;
            bytes -= used;
            out += written;
            size -= written;
        }
        return size == 0;
    }

    /// <summary>Word checksum used by little-endian CD pages. A partial word is zero extended.</summary>
    static unsigned Checksum(const std::uint8_t* data, unsigned bytes, unsigned seed) {
        // CD destinations are word aligned. Load four words per loop on
        // R3000A while retaining unaligned and partial tails for host readers.
#if defined(__GNUC__) && defined(__mips__)
        if ((reinterpret_cast<std::uintptr_t>(data) & 3u) == 0) {
            while (bytes >= 16) {
                unsigned word[4];
                __builtin_memcpy(word, __builtin_assume_aligned(data, 4), sizeof(word));
                seed = ((seed * 33u + word[0]) * 33u + word[1]) * 33u + word[2];
                seed = seed * 33u + word[3];
                data += 16;
                bytes -= 16;
            }
        }
#endif
        while (bytes >= 4) {
            unsigned word;
            __builtin_memcpy(&word, data, 4);
            seed = seed * 33u + word;
            data += 4;
            bytes -= 4;
        }
        if (bytes) {
            unsigned tail = 0;
            __builtin_memcpy(&tail, data, bytes);
            seed = seed * 33u + tail;
        }
        return seed;
    }

    unsigned OutputBytes() const { return Written; }
    unsigned PageCount() const { return Pages; }
    unsigned PackedCount() const { return Compressed; }
    unsigned Checksum() const { return Digest; }

private:
    Result Fail() { return State = Result::Invalid; }
    Header Current{};
    bool Direct = false;
    Result State = Result::Invalid;
    unsigned Remaining = 0;
    unsigned Length = 0;
    unsigned Expected = 0;
    unsigned Written = 0;
    unsigned Digest = 0;
    unsigned Pages = 0;
    unsigned Compressed = 0;
};
} // namespace helengine::ps1
