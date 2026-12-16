#ifndef HELWORKS_GPU_TRACE_H
#define HELWORKS_GPU_TRACE_H

// Linux-only diagnostic build. GPU callbacks run on the emulation thread.
// Capture the value presented to the port, before GP1 removes its command byte.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <unistd.h>

namespace MDFN_IEN_PSX {
namespace {
struct GpuTraceWriter {
    FILE* out = nullptr;
    unsigned long long frames = 0, seen = 0, written = 0;
    unsigned limit = 0;

    static bool hex(const char* value, size_t size) {
        return value && std::strlen(value) == size &&
               std::strspn(value, "0123456789abcdef") == size;
    }

    void fail() {
        if (out) std::fclose(out);
        out = nullptr;
        std::fputs("HELWORKS_PS1_GPU_TRACE incomplete or unavailable\n", stderr);
    }

    void finish() {
        if (!out) return;
        const int n = std::fprintf(out, "{\"type\":\"end\",\"frames\":%llu,\"seen\":%llu,"
            "\"written\":%llu,\"dropped\":%llu}\n", frames, seen, written, seen - written);
        const int closed = std::fclose(out);
        out = nullptr;
        if (n < 0 || closed) fail();
    }

    void begin(const PSXProfile& active, void (*on_exit)()) {
        finish();
        const char* path = std::getenv("HELWORKS_PS1_GPU_TRACE");
        if (!path || !*path) return;
        const char* run = std::getenv("HELWORKS_PS1_GPU_RUN_ID");
        const char* hash = std::getenv("HELWORKS_PS1_GPU_CONTENT_SHA256");
        const char* cap = std::getenv("HELWORKS_PS1_GPU_LIMIT");
        const char* token = std::getenv("EMUCAP_PSX_PROFILE");
        PSXProfile check;
        if (*path != '/' || !hex(run, 32) || !hex(hash, 64) || !cap || *cap < '1' ||
            *cap > '9' || std::strlen(cap) > 8 || cap[std::strspn(cap, "0123456789")] ||
            !check.Configure(token) || check.enabled != active.enabled ||
            check.percent != active.percent || check.Bytes() != active.Bytes() ||
            check.IOIdentity() != active.IOIdentity() || check.GpuIdentity() != active.GpuIdentity())
            return fail();
        limit = unsigned(std::strtoul(cap, nullptr, 10));
        if (limit > 10000000) return fail();
        frames = seen = written = 0;
        const int fd = ::open(path, O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC, 0600);
        if (fd < 0) return fail();
        out = ::fdopen(fd, "wb");
        if (!out) { ::close(fd); return fail(); }
        const char* quote = active.enabled ? "\"" : "";
        if (std::atexit(on_exit) ||
            std::fprintf(out, "{\"type\":\"header\",\"schema\":\"helworks.ps1.gpu.v1\","
                "\"run_id\":\"%s\",\"content_sha256\":\"%s\",\"profile\":%s%s%s,\"limit\":%u}\n",
                run, hash, quote, active.enabled ? token : "null", quote, limit) < 0 ||
            std::fflush(out)) fail();
    }

    void start_frame() {
        if (!out) return;
        ++frames;
        if (std::fflush(out)) fail();
    }

    void word(unsigned value, bool gp1, bool dma, int stamp, bool accepted) {
        if (!out) return;
        const auto seq = seen++;
        if (seq >= limit) return;
        char ts[16];
        if (!dma) std::snprintf(ts, sizeof(ts), "%d", stamp);
        if (std::fprintf(out, "{\"type\":\"word\",\"seq\":%llu,\"frame\":%llu,"
            "\"source\":\"%s\",\"port\":\"%s\",\"word\":%u,\"timestamp\":%s,\"accepted\":%s}\n",
            seq, frames, dma ? "dma" : "cpu", gp1 ? "gp1" : "gp0", value,
            dma ? "null" : ts, accepted ? "true" : "false") < 0) return fail();
        ++written;
    }
};
GpuTraceWriter gpu_trace;
void finish_gpu_trace() { gpu_trace.finish(); }
}
}
#endif
