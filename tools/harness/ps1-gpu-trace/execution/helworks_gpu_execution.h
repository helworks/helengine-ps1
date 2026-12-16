#ifndef HELWORKS_GPU_EXECUTION_H
#define HELWORKS_GPU_EXECUTION_H
// Included after the submission tracer, before gpu_common.inc's field macros.
namespace MDFN_IEN_PSX {
namespace {
struct DrawTrace : GpuTraceWriter {
    // One-based submission ids in the actual FastFIFO slots. Zero marks words
    // restored from a state or absent from the bounded submission stream.
    unsigned long long slots[32] = {}, first = 0, unlinked = 0;

    void invalidate() {
        first = 0;
        std::memset(slots, 0, sizeof(slots));
    }

    void close_draws() {
        if (!out) return;
        const int n = std::fprintf(out, "{\"type\":\"end\",\"frames\":%llu,\"seen\":%llu,"
            "\"written\":%llu,\"dropped\":%llu,\"unlinked\":%llu}\n",
            frames, seen, written, seen - written, unlinked);
        const int closed = std::fclose(out);
        out = nullptr;
        if (n < 0 || closed) fail();
    }

    void open_draws(void (*on_exit)()) {
        close_draws();
        invalidate();
        const char* path = std::getenv("HELWORKS_PS1_GPU_EXECUTION");
        if (!path || !*path) return;
        if (!gpu_trace.out || *path != '/') return fail();
        limit = gpu_trace.limit;
        frames = seen = written = unlinked = 0;
        const int fd = ::open(path, O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC, 0600);
        if (fd < 0) return fail();
        out = ::fdopen(fd, "wb");
        if (!out) { ::close(fd); return fail(); }
        const char* profile = std::getenv("EMUCAP_PSX_PROFILE");
        const char* quote = profile && *profile ? "\"" : "";
        if (std::atexit(on_exit) ||
            std::fprintf(out, "{\"type\":\"header\",\"schema\":\"helworks.ps1.gpu.dispatch.v1\","
                "\"run_id\":\"%s\",\"content_sha256\":\"%s\",\"profile\":%s%s%s,\"limit\":%u}\n",
                std::getenv("HELWORKS_PS1_GPU_RUN_ID"), std::getenv("HELWORKS_PS1_GPU_CONTENT_SHA256"),
                quote, *quote ? profile : "null", quote, limit) < 0 || std::fflush(out)) fail();
    }

    void enqueue(unsigned index) {
        if (out) slots[index] = gpu_trace.out && gpu_trace.seen == gpu_trace.written
                                ? gpu_trace.written : 0;
    }

    bool seq(unsigned long long id) {
        return id ? std::fprintf(out, "%llu", id - 1) >= 0 : std::fputs("null", out) >= 0;
    }

    static const char* flag(bool v) { return v ? "true" : "false"; }

    void draw(const PS_GPU& g, unsigned opcode, const uint32* cb, unsigned count,
              const char* part) {
        if (!out || (opcode != 2 && (opcode < 0x20 || opcode >= 0xa0))) return;
        const auto index = seen++;
        if (index >= limit) return;
        const unsigned pos = (g.BlitterFIFO.read_pos - count) & 31;
        if (!part) first = slots[pos];
        bool missing = !first;
        if (std::fprintf(out, "{\"type\":\"draw\",\"index\":%llu,\"frame\":%llu,"
            "\"seen_words\":%llu,\"opcode\":%u,\"part\":\"%s\",\"seq\":",
            index, frames, gpu_trace.seen, opcode,
            part ? part : "first") < 0 || !seq(first) || std::fputs(",\"seqs\":[", out) < 0)
            return fail();
        for (unsigned i = 0; i < count; ++i) {
            const auto id = slots[(pos + i) & 31];
            if (!id) missing = true;
            if ((i && std::fputc(',', out) < 0) || !seq(id)) return fail();
        }
        if (std::fputs("],\"words\":[", out) < 0) return fail();
        for (unsigned i = 0; i < count; ++i)
            if (std::fprintf(out, "%s%u", i ? "," : "", cb[i]) < 0) return fail();

        if (std::fprintf(out,
            "],\"state\":{\"source\":\"mednafen_dispatch\","
            "\"tpage\":{\"x\":%u,\"y\":%u,\"abr\":%u,\"texture_mode\":%u,\"texture_disabled\":%s},"
            "\"texture_disable_allowed\":%s,\"dither\":%s,\"draw_to_display\":%s,"
            "\"sprite_flip\":[%s,%s],\"texture_window\":{\"mask\":[%u,%u],\"offset\":[%u,%u]},"
            "\"clip_min\":[%d,%d],\"clip_max\":[%d,%d],\"offset\":[%d,%d],"
            "\"mask\":{\"force\":%s,\"check\":%s},\"dma_direction\":%u,\"irq_pending\":%s,"
            "\"display\":{\"disabled\":%s,\"start\":[%u,%u],\"range_x\":[%u,%u],"
            "\"range_y\":[%u,%u],\"mode\":%u}}}\n",
            g.TexPageX, g.TexPageY, g.abr, g.TexMode, flag(g.TexDisable),
            flag(g.TexDisableAllowChange), flag(g.dtd), flag(g.dfe),
            flag(g.SpriteFlip & 4096), flag(g.SpriteFlip & 8192),
            unsigned(g.tww), unsigned(g.twh), unsigned(g.twx), unsigned(g.twy),
            g.ClipX0, g.ClipY0, g.ClipX1, g.ClipY1, g.OffsX, g.OffsY,
            flag(g.MaskSetOR), flag(g.MaskEvalAND), g.DMAControl, flag(g.IRQPending),
            flag(g.DisplayOff), g.DisplayFB_XStart, g.DisplayFB_YStart, g.HorizStart,
            g.HorizEnd, g.VertStart, g.VertEnd, g.DisplayMode) < 0) return fail();
        ++written;
        if (missing) ++unlinked;
    }
};
DrawTrace draw_trace;
void finish_draw_trace() { draw_trace.close_draws(); }
}
}
#endif
