"""Emit a source-only private patch. Never edit an emulator checkout or ROM."""
from difflib import unified_diff
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
PINS = {
    "src/psx/cpu.cpp": "fd2d8617a03604f7a9732c0279647c2f9700bf2790227561fc4dae76b0ded2e0",
    "src/psx/cpu.h": "eedc077d70d3195e11dda24d157eab393c6b421b10b27aec08869930e56d2207",
    "src/psx/psx.h": "a58f26ebe5061ba1daedec1a84ae24ee89f498ab6628afd7b9e7ffc41feb30e8",
    "src/psx/psx.cpp": "67e7988a02f0a97949abbbeb59dd030263be664b0bff9684b7a7acc13773c7bb",
    "src/psx/debug.cpp": "13247286b6f4141f3936f5909fe0d9709532b69137878526dc6e18498fe11213",
    "src/hash/sha256.h": "d86b82d30aae9f6152801ce89e9a53f9685dcff3b20d220e720b9c6d1710c95d",
}

SIGNATURE = """helworks_r5::Result HelworksR5PresentCode(const helworks_r5::Stop& expected,
 const helworks_r5::Stop& live, bool target_b, bool finish)"""
METHOD = SIGNATURE.replace(" Helworks", " PS_CPU::Helworks") + """
{
 using namespace helworks_r5;
 if(!RunActive || ActiveStateReplaced || !CPUHook || BACKED_PC != entry ||
    BACKED_new_PC != entry + 4 || BDBT || GPR[31] == 0x8004d18cu || (CP0.SR & 0x10000u))
  return Result::wrong_hook;
 const auto read_word = [this](word addr) { return PeekMem32(addr); };
 const auto image_matches = [this](bool is_b)
 {
  std::array<uint8, length> bytes;
  for(unsigned i = 0; i < length; ++i)
   bytes[i] = PeekMem8(entry + i);
  using Mednafen::operator "" _sha256;
  const auto digest = Mednafen::sha256(bytes.data(), bytes.size());
  return digest == (is_b ?
   "0178ad233f138711b74a3e60490d139e5c195053ff6e4d59d2a7a57b9cb0f79a"_sha256 :
   "5694fb4bb34e3edf597c3f87bb372cb5845587320a207879fb70cc81a35a1f2c"_sha256);
 };
 return helworks_r5::check(this, ICache, expected, live, target_b, finish, GPR[4], read_word, image_matches);
}
"""

HOOK = """#ifdef HELWORKS_PS1_R5_ICACHE
    if(PC == helworks_r5::entry)
    {
     helworks_r5::Window window(this);
     CPUHook(timestamp, PC);
    }
    else
#endif
     CPUHook(timestamp, PC);
"""


def once(text, marker, replacement):
    if text.count(marker) != 1:
        raise ValueError("unexpected source anchor " + marker)
    return text.replace(marker, replacement)


def transform(header, source):
    """Keep ABI and save-state layout unchanged. Guard all additions at compile time."""
    marker = '#include "gte.h"\n'
    header = once(header, marker, marker + '#ifdef HELWORKS_PS1_R5_ICACHE\n#include "helworks_r5.h"\n#endif\n')
    marker = " bool PeekCheckICache(uint32 PC, uint32 *iw);\n"
    header = once(header, marker, marker + "#ifdef HELWORKS_PS1_R5_ICACHE\n " + SIGNATURE + ";\n#endif\n")
    marker = '#include "cpu.h"\n'
    source = once(source, marker, marker + '#ifdef HELWORKS_PS1_R5_ICACHE\n#include "../hash/sha256.h"\n#endif\n')
    source = once(source, "    CPUHook(timestamp, PC);\n", HOOK)
    marker = "bool PS_CPU::PeekCheckICache(uint32 PC, uint32 *iw)\n"
    source = once(source, marker, "#ifdef HELWORKS_PS1_R5_ICACHE\n" + METHOD + "#endif\n\n" + marker)
    return header, source


def generate(root):
    """Reject source drift, including changes to the FastMap and debugger contracts."""
    files = {}
    for name, expected in PINS.items():
        data = (root / name).read_bytes()
        if sha256(data).hexdigest() != expected:
            raise ValueError("Mednafen pin " + name)
        files[name] = data.decode("utf8")
    h, cpp, added = "src/psx/cpu.h", "src/psx/cpu.cpp", "src/psx/helworks_r5.h"
    if (root / added).exists():
        raise ValueError("candidate already present")
    header, source = transform(files[h], files[cpp])
    changes = {h: header, cpp: source, added: (HERE / "helworks_r5.h").read_text(encoding="utf8")}
    return "".join(line for name, text in changes.items() for line in unified_diff(
        files.get(name, "").splitlines(True), text.splitlines(True),
        "/dev/null" if name == added else "a/" + name, "b/" + name))


if __name__ == "__main__":
    sys.stdout.buffer.write(generate(Path(sys.argv[1])).encode("utf8"))
