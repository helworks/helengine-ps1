"""Instrument an isolated, hardware-profile-patched Mednafen tree before building."""
import argparse
import hashlib
from pathlib import Path

GPU_SHA256 = "a54c44c484c16c5c09aa985b0529566dd3032ce4a288dd97d54fd684b1d5f3ab"


def instrument(core):
    source = core / "src" / "psx" / "gpu.cpp"
    if source.is_symlink() or source.stat().st_nlink != 1:
        raise ValueError("gpu.cpp must be an independent copy")
    text = source.read_text(encoding="utf-8")
    if hashlib.sha256(text.encode()).hexdigest() != GPU_SHA256:
        raise ValueError("unexpected gpu.cpp, expected pinned PS1 hardware profile source")
    changes = (
        ('#include "timer.h"', '#include "timer.h"\n#include "helworks_gpu_trace.h"'),
        ("void GPU_Init(bool pal_clock_and_tv)\n{",
         "void GPU_Init(bool pal_clock_and_tv)\n{\n gpu_trace.begin(EmucapProfile, finish_gpu_trace);"),
        ("void GPU_Kill(void)\n{", "void GPU_Kill(void)\n{\n finish_gpu_trace();"),
        ("void GPU_StartFrame(EmulateSpecStruct *espec_arg)\n{",
         "void GPU_StartFrame(EmulateSpecStruct *espec_arg)\n{\n gpu_trace.start_frame();"),
        ("static void WriteCB(uint32 InData)",
         "static void WriteCB(uint32 InData, bool dma, int stamp)"),
        ('  PSX_DBG(PSX_DBG_WARNING | PSX_DBG_GPU, "[GPU] GPU FIFO overflow!!!',
         '  gpu_trace.word(InData, false, dma, stamp, false);\n'
         '  PSX_DBG(PSX_DBG_WARNING | PSX_DBG_GPU, "[GPU] GPU FIFO overflow!!!'),
        (" BlitterFIFO.Write(InData);",
         " gpu_trace.word(InData, false, dma, stamp, true);\n BlitterFIFO.Write(InData);"),
        ("  uint32 command = V >> 24;\n\n  V &= 0x00FFFFFF;",
         "  gpu_trace.word(V, true, false, timestamp, true);\n"
         "  uint32 command = V >> 24;\n\n  V &= 0x00FFFFFF;"),
        ("\n  WriteCB(V);", "\n  WriteCB(V, false, timestamp);"),
        ("\n WriteCB(V);", "\n WriteCB(V, true, 0);"),
    )
    for old, new in changes:
        if text.count(old) != 1:
            raise ValueError(f"GPU hook differs at {old!r}")
        text = text.replace(old, new)
    header = Path(__file__).with_name("helworks_gpu_trace.h").read_text(encoding="utf-8")
    with source.with_name("helworks_gpu_trace.h").open("x", encoding="utf-8", newline="\n") as f:
        f.write(header)
    source.write_bytes(text.encode())
    for name, data in (("gpu.cpp", text), ("helworks_gpu_trace.h", header)):
        print(hashlib.sha256(data.encode()).hexdigest(), name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("core", type=Path)
    instrument(parser.parse_args().core)
