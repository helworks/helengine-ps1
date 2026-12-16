"""Run in the pinned PS1 container. The optional generated-core input is read-only."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def exercise(work, generated=None):
    output = work / "candidates"
    header = work / "gain.hpp"
    header.write_text("#define GAIN 3\n")
    (work / "formula.cpp").write_text('#include "gain.hpp"\nint result(int tick) { return GAIN * tick + 1; }\n')
    (work / "constant.cpp").write_text("int revision() { return 1; }\n")
    sources = [work / "formula.cpp", work / "constant.cpp"]
    if generated:
        sources.extend(generated / name for name in ("AmbientLightComponent.cpp", "AliasedContentStreamSource.cpp"))
    plan = work / "plan.json"
    plan.write_text(json.dumps({"generatedCoreRoot": str(generated or work),
                                "candidates": [{"sourcePath": str(p)} for p in sources],
                                "defines": ['HELENGINE_CODE_MODULE_ID=""']}))
    command = [sys.executable, "-B", str(Path(__file__).with_name("compile-scene-module-candidates.py")),
               "--plan", str(plan), "--output", str(output), "--path-map", str(work), str(work)]
    if generated:
        command.extend(["--path-map", str(generated), str(generated)])

    def run(label):
        start = time.monotonic_ns()
        result = subprocess.run(command)
        if result.returncode:
            for log in output.glob("*.log"):
                print(log.read_text()[:400])
            raise RuntimeError("MIPS compiler failed")
        units = json.loads((output / "object-symbols.json").read_text())["units"]
        require([u["sourcePath"] for u in units] == list(map(str, sources)), "Order changed")
        snapshot = {}
        for unit in units:
            obj = Path(unit["objectPath"])
            data = obj.read_bytes()
            require(data.startswith(b"\x7fELF\x01\x01") and data[18:20] == b"\x08\0", "Not MIPS32 LE")
            require(obj.with_suffix(".cache.json").is_file(), "Cache disabled for " + unit["sourcePath"])
            snapshot[Path(unit["sourcePath"]).name] = (obj.stat().st_mtime_ns, hashlib.sha256(data).hexdigest())
        print(label, len(snapshot), "units", (time.monotonic_ns() - start) // 1000000, "ms", flush=True)
        return snapshot

    a = run("A")
    require(a == run("A repeat"), "Recompiled identical inputs")
    header.write_text("#define GAIN 5\n")
    b = run("B")
    require([name for name in a if a[name] != b[name]] == ["formula.cpp"], "Unrelated unit changed")
    require(a["formula.cpp"][1] != b["formula.cpp"][1], "Stale formula")
    header.write_text("#define GAIN 3\n")
    restored = run("A restored")
    require(all(restored[name][1] == a[name][1] for name in a), "Different object after revert")
    print("PASS incremental MIPS32 A/B/A")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        exercise(Path(root), Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None)
