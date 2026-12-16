"""Compile authoritative generated source units and export actual MIPS symbol dependencies."""
import argparse
import hashlib
import importlib.util
import json
import os
import pathlib
import subprocess

spec = importlib.util.spec_from_file_location("scene_module_native_kernel",
                                             pathlib.Path(__file__).with_name("scene_module_native_kernel.py"))
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)
digest = helper.tools.digest
compiler_environment = helper.tools.compiler_environment
toolchain_key = helper.tools.toolchain_key
dependency_hashes = helper.tools.dependency_hashes
unit_key = helper.tools.unit_key


def workspace_path(value, workspace, path_mappings=()):
    """Translate only declared host mounts and keep traversal within each mount."""
    normalized = str(value).replace("\\", "/")
    mappings = list(path_mappings) or [("C:/dev/helworks", workspace)]
    for host, mounted in mappings:
        prefix = str(host).replace("\\", "/").rstrip("/")
        if normalized.lower() == prefix.lower() or normalized.lower().startswith(prefix.lower() + "/"):
            root = pathlib.Path(mounted).resolve()
            path = (root / normalized[len(prefix):].lstrip("/")).resolve()
            if not path.is_relative_to(root):
                raise ValueError("Source/include escapes mount: " + str(value))
            return path
    path = pathlib.Path(normalized).resolve()
    allowed = [workspace.resolve(), *(pathlib.Path(mounted).resolve() for _, mounted in mappings)]
    if not any(path.is_relative_to(root) for root in allowed):
        raise ValueError("Source/include has no declared mount: " + str(value))
    return path


def symbols(nm, obj, defined):
    result = subprocess.run([nm, "-g", "--defined-only" if defined else "-u", str(obj)],
                            check=True, capture_output=True, text=True)
    return sorted(set(line.split()[-1] for line in result.stdout.splitlines() if line.split()))


def symbol_batch(nm, objects, defined):
    """Keep GNU nm's own defined/undefined classification, including weak symbols."""
    if len(objects) == 1:
        return [symbols(nm, objects[0], defined)]
    result = subprocess.run([nm, "-g", "--defined-only" if defined else "-u", *objects],
                            check=True, capture_output=True, text=True)
    rows = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        if line.endswith(":"):
            if len(rows) >= len(objects) or line != objects[len(rows)] + ":":
                break
            rows.append(set())
        elif rows:
            rows[-1].add(line.split()[-1])
        else:
            break
    else:
        if len(rows) == len(objects):
            return [sorted(values) for values in rows]
    # Other nm dialects may spell paths differently or omit empty groups.
    return [symbols(nm, obj, defined) for obj in objects]


def read_warm_symbols(units, args):
    batches = []
    group, size = [], 0
    for unit in units:
        if "definedSymbols" in unit:
            continue
        length = len(os.fsencode(unit["objectPath"])) + 4
        if group and (len(group) == 32 or size + length > 12000):
            batches.append(group)
            group, size = [], 0
        group.append(unit)
        size += length
    if group:
        batches.append(group)

    def inspect(batch):
        paths = [unit["objectPath"] for unit in batch]
        for field, defined in (("definedSymbols", True), ("undefinedSymbols", False)):
            groups = symbol_batch(args.nm, paths, defined)
            if len(groups) != len(batch):
                raise RuntimeError("Candidate symbol group count mismatch")
            for unit, names in zip(batch, groups):
                unit[field] = names
        for unit in batch:
            source = workspace_path(unit["sourcePath"], args.workspace, args.path_map)
            if digest(source) != unit["sourceSha256"]:
                raise RuntimeError("Candidate source changed during compilation: " + str(source))

    if batches:
        helper.ordered_jobs(batches, args.jobs, inspect)


def candidate_id(candidate):
    return hashlib.sha256(str(candidate["sourcePath"]).encode()).hexdigest()[:24]


def valid_object(record, key, obj, log):
    """Check object and diagnostics before reuse. Symbols are always read from the actual object."""
    if key is None or any(path.is_symlink() for path in (record, obj, log)):
        return False
    try:
        saved = json.loads(record.read_bytes())
        return (isinstance(saved, dict) and saved.get("key") == key and obj.stat().st_size > 0
                and saved.get("object") == digest(obj) and saved.get("log") == digest(log))
    except (OSError, ValueError):
        return False


def compile_unit(candidate, args, flags, toolchain=None, shared=None):
    """Compile and inspect one isolated candidate without changing SDK invocation semantics."""
    source = workspace_path(candidate["sourcePath"], args.workspace, args.path_map)
    identity = candidate_id(candidate)
    obj = args.output / (identity + ".o")
    log = obj.with_suffix(".log")
    record = obj.with_suffix(".cache.json")
    source_hash = digest(source)
    key = unit_key(args.compiler, flags, source, obj, toolchain, shared=shared)
    hit = valid_object(record, key, obj, log)
    if not hit:
        record.unlink(missing_ok=True)
        obj.unlink(missing_ok=True)
        log.unlink(missing_ok=True)
        command = [args.compiler, *flags, "-c", str(source), "-o", str(obj)]
        result = subprocess.run(command, capture_output=True, text=True, env=compiler_environment())
        log.write_text(result.stdout + result.stderr, encoding="utf-8")
        if result.returncode:
            obj.unlink(missing_ok=True)
            raise RuntimeError("Candidate compile failed: " + str(source) + " (" + identity + ".log)")
    unit = {"sourcePath": candidate["sourcePath"], "objectPath": str(obj), "sourceSha256": source_hash}
    if hit and shared is not None:
        return unit  # Symbols and final source verification follow in read_warm_symbols.
    unit["definedSymbols"] = symbols(args.nm, obj, True)
    unit["undefinedSymbols"] = symbols(args.nm, obj, False)
    if digest(source) != source_hash:
        raise RuntimeError("Candidate source changed during compilation: " + str(source))
    if not hit and key is not None:
        if key != unit_key(args.compiler, flags, source, obj, toolchain):
            raise RuntimeError("Candidate inputs changed during compilation: " + str(source))
        pending = record.with_suffix(".pending")
        pending.unlink(missing_ok=True)
        pending.write_text(json.dumps(dict(key=key, object=digest(obj), log=digest(log))), encoding="utf-8")
        pending.replace(record)
    return unit


def compile_units(candidates, args, flags):
    """Bound in-flight work and publish ordered results only after every candidate succeeds."""
    if len({candidate_id(c) for c in candidates}) != len(candidates):
        raise ValueError("Duplicate candidate object or log")
    toolchain = toolchain_key(args.compiler, flags)
    shared = helper.tools.SharedInputs()
    units = helper.ordered_jobs(candidates, args.jobs, lambda c: compile_unit(c, args, flags, toolchain, shared))
    read_warm_symbols(units, args)
    shared.verify()
    return units


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, type=pathlib.Path)
    parser.add_argument("--output", required=True, type=pathlib.Path)
    parser.add_argument("--workspace", default="/workspace", type=pathlib.Path)
    parser.add_argument("--path-map", nargs=2, action="append", default=[], metavar=("HOST", "MOUNT"))
    parser.add_argument("--hvid", action="store_true", help="Include resident HVID backend references")
    parser.add_argument("--compiler", default="mipsel-none-elf-g++")
    parser.add_argument("--nm", default="mipsel-none-elf-nm")
    parser.add_argument("--jobs", type=int, default=os.environ.get("PS1_BUILD_JOBS", "4"))
    args = parser.parse_args()
    args.jobs = helper.job_budget(args.jobs)
    args.output = args.output.resolve()
    with helper.exclusive_outputs(args.output):
        build(args)


def build(args):
    manifest_path = args.output / "object-symbols.json"
    manifest_path.unlink(missing_ok=True)
    plan = json.loads(args.plan.read_text(encoding="utf-8-sig"))
    root = workspace_path(plan["generatedCoreRoot"], args.workspace, args.path_map)
    repo = args.workspace / "helengine-ps1"
    sdk = repo / "third_party/nugget"
    includes = [root, repo / "src", repo / "src/platform/ps1", sdk, sdk / "third_party/EASTL/include",
                sdk / "third_party/EABase/include/Common"]
    includes.extend(workspace_path(value, args.workspace, args.path_map) for value in plan.get("includePaths", []))
    flags = ["-std=c++20", "-march=mips1", "-mabi=32", "-EL", "-fno-pic", "-mno-shared", "-mlong-calls",
             "-mno-abicalls", "-mfp32", "-mno-llsc", "-msoft-float", "-fno-stack-protector",
             "-nostdlib", "-ffreestanding", "-ffunction-sections", "-fdata-sections", "-mno-gpopt",
             "-fno-builtin", "-fno-strict-aliasing", "-fno-exceptions", "-fno-use-cxa-atexit", "-frtti", "-Os", "-g"]
    flags.extend("-I" + str(value) for value in includes)
    flags.extend("-D" + str(value) for value in plan.get("defines", []))
    native = None
    if plan.get("nativeKernelPolicy") == "make-nm-v1":
        args.cd_benchmark = any(scene.get("sceneId") == "benchmark_cd" for scene in plan.get("scenes", []))
        native = helper.compile_native_kernel(args, root, repo)
    elif "nativeKernelPolicy" in plan:
        raise ValueError("Unknown native kernel policy")
    units = compile_units(plan["candidates"], args, flags)
    report = {"schemaVersion": 1, "units": units}
    if native is not None:
        report["residentNativeImportSymbols"] = native["residentNativeImportSymbols"]
        report["nativeKernelProof"] = {"policy": native["policy"], "nativeUnitCount": len(native["nativeUnits"]),
                                      "makefileSha256": native["makefileSha256"]}
    manifest_path.write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()
