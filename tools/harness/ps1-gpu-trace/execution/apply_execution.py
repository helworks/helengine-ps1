"""Add dispatch tracing to the isolated core already patched by apply_trace.py."""
import argparse
import hashlib
from pathlib import Path

GPU_SHA256 = "7c80e79ac6df62ef47244bd3da68b0adb8f6d3c176b348564f45aef0c38d95b1"
HEADER_SHA256 = "7fcc2a1aea1c8e1804d18b31c535f82c28ececba4186403cb0f92a354bb0a077"


def instrument(core):
    source = core / "src" / "psx" / "gpu.cpp"
    if source.is_symlink() or source.stat().st_nlink != 1:
        raise ValueError("gpu.cpp must be an independent copy")
    text = source.read_text(encoding="utf-8")
    base = source.with_name("helworks_gpu_trace.h").read_text(encoding="utf-8")
    if (hashlib.sha256(text.encode()).hexdigest() != GPU_SHA256 or
            hashlib.sha256(base.encode()).hexdigest() != HEADER_SHA256):
        raise ValueError("expected pinned submission tracer")
    changes = (
        ('#include "helworks_gpu_trace.h"', '\n#include "helworks_gpu_execution.h"', 1),
        (" gpu_trace.begin(EmucapProfile, finish_gpu_trace);",
         "\n draw_trace.open_draws(finish_draw_trace);", 1),
        (" finish_gpu_trace();", "\n finish_draw_trace();", 1),
        (" gpu_trace.start_frame();", "\n draw_trace.start_frame();", 1),
        ("BlitterFIFO.Flush();", "\n draw_trace.invalidate();", 3),
        ("  BlitterFIFO.SaveStatePostLoad();", "\n  draw_trace.invalidate();", 1),
        (" gpu_trace.word(InData, false, dma, stamp, true);",
         "\n draw_trace.enqueue(BlitterFIFO.write_pos);", 1),
    )
    for old, suffix, count in changes:
        if text.count(old) != count:
            raise ValueError(f"GPU hook differs at {old!r}")
        text = text.replace(old, old + suffix)

    # Exactly the two continuation paths, then the ordinary dispatch after
    # embedded SetTPage. No event for discarded/unknown FIFO commands.
    call = "command->func[abr][TexMode | (MaskEvalAND ? 0x4 : 0x0)](CB);"
    pieces = text.split(call)
    if len(pieces) != 4:
        raise ValueError("unexpected GPU dispatch sites")
    text = pieces[0]
    for tail, args in zip(pieces[1:], ('vl, "quad"', 'vl, "pline"', 'command->len, nullptr')):
        text += f"draw_trace.draw(GPU, cc, CB, {args});\n   " + call + tail
    header = Path(__file__).with_name("helworks_gpu_execution.h").read_text(encoding="utf-8")
    with source.with_name("helworks_gpu_execution.h").open("x", encoding="utf-8", newline="\n") as f:
        f.write(header)
    source.write_bytes(text.encode())
    for name, data in (("gpu.cpp", text), ("helworks_gpu_execution.h", header)):
        print(hashlib.sha256(data.encode()).hexdigest(), name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("core", type=Path)
    instrument(parser.parse_args().core)
