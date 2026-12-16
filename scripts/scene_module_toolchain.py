"""Shared GCC identity and input checks for PS1 symbol analysis."""
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import threading


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def compiler_environment():
    """Keep session metadata out of both the compiler process and its cache identity."""
    return {k: v for k, v in os.environ.items() if k not in (
        "HOSTNAME", "SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "INVOCATION_ID", "JOURNAL_STREAM", "PS1_BUILD_JOBS")}


def toolchain_key(compiler, flags):
    """Fingerprint the actual GCC driver, C++ frontend, assembler and specs once per batch."""
    try:
        driver = shutil.which(compiler)
        if not driver:
            return None
        env = compiler_environment()
        parts = [driver]
        for program in ("cc1plus", "as"):
            name = subprocess.check_output([compiler, "-print-prog-name=" + program],
                                           stderr=subprocess.PIPE, text=True, env=env).strip()
            path = shutil.which(name)
            if not path:
                return None
            parts.append(path)
        specs = subprocess.check_output([compiler, "-dumpspecs"], stderr=subprocess.PIPE, env=env)
        extra = subprocess.check_output([compiler, "-print-file-name=specs"],
                                        stderr=subprocess.PIPE, text=True, env=env).strip()
        if extra != "specs":
            parts.append(extra)
        tools = [(name, digest(pathlib.Path(name))) for name in parts]
        identity = [1, str(compiler), tools, hashlib.sha256(specs).hexdigest(), flags, os.getcwd(), env]
        return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    except (OSError, subprocess.CalledProcessError, UnicodeError):
        return None


def file_digest(path):
    if not path.is_file():
        raise ValueError("Unsupported dependency path")
    return digest(path)


class SharedInputs:
    """Share hashes only within one parallel probe pass, never between builds."""
    def __init__(self):
        self.values = {}
        self.reused = set()
        self.locks = [threading.Lock() for _ in range(32)]

    def read(self, path):
        # Keep the original spelling, including case and symlink traversal.
        name = str(path)
        with self.locks[hash(name) % len(self.locks)]:
            if name in self.values:
                self.reused.add(name)
            else:
                self.values[name] = file_digest(path)
            return self.values[name]

    def verify(self):
        # Called after workers drain. Neither size nor mtime proves content identity.
        for name in sorted(self.reused):
            if file_digest(pathlib.Path(name)) != self.values[name]:
                raise RuntimeError("Shared input changed during compilation: " + name)


def dependency_hashes(depfile, cwd=None, shared=None):
    """Read GCC -MD including system headers. Refuse ambiguous make escaping."""
    text = depfile.read_text(encoding="utf-8").replace("\\\n", " ").strip()
    if not text.startswith("unit: ") or "\n" in text:
        raise ValueError("Unsupported GCC dependency rule")
    result = {}
    for entry in re.split(r"(?<!\\)\s+", text[6:].strip()):
        name = entry.replace("\\ ", " ").replace("\\#", "#").replace("$$", "$")
        path = pathlib.Path(cwd or ".") / name
        if "\\" in name and os.name != "nt":
            raise ValueError("Unsupported dependency path")
        result[name] = shared.read(path) if shared is not None else file_digest(path)
    return result


def unit_key(compiler, flags, source, obj, toolchain, cwd=None, shared=None):
    """Re-resolve headers on every lookup, including shadowing and __has_include changes."""
    if toolchain is None:
        return None
    with tempfile.TemporaryDirectory(dir=obj.parent, prefix=obj.stem + "-") as tmp:
        deps = pathlib.Path(tmp) / "unit.d"
        command = [compiler, *flags, "-E", "-MD", "-MF", str(deps), "-MT", "unit",
                   "-fpch-preprocess", "-Werror=date-time", str(source)]
        result = subprocess.run(command, cwd=cwd, capture_output=True, env=compiler_environment())
        if result.returncode or result.stderr:
            # Diagnostics (including volatile macros) must go through the normal compiler.
            return None
        if any(pattern in result.stdout for pattern in (b"#pragma GCC pch_preprocess", b".incbin", b".include")):
            return None
        try:
            inputs = dependency_hashes(deps, cwd, shared)
        except (OSError, ValueError):
            return None
        if not any(pathlib.Path(cwd or ".") / name == source for name in inputs):
            return None
        identity = [toolchain, str(source), str(obj), hashlib.sha256(result.stdout).hexdigest(), inputs]
        return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
