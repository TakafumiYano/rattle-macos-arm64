"""Link real Mach-O via the Apple toolchain, and check every executable."""
from __future__ import annotations
import os
import struct
import subprocess
import tempfile
from pathlib import Path

from arm64 import Writer
from ir import reachable, require, scan
from targets import digest

CLANG = ["/usr/bin/xcrun", "--sdk", "macosx", "clang", "-arch", "arm64", "-mmacosx-version-min=13.0"]


def output(*cmd):
    return subprocess.check_output(cmd, text=True, encoding="utf-8", stderr=subprocess.STDOUT).strip()


def apple_check(path, obj=False):
    raw = path.read_bytes()
    require(len(raw) >= 32, "truncated Mach-O")
    magic, cpu, _, kind = struct.unpack_from("<IIII", raw)
    require((magic, cpu, kind) == (0xfeedfacf, 0x0100000c, 1 if obj else 2),
            f"{path}: expected thin ARM64 Mach-O")
    require(output("/usr/bin/lipo", "-archs", path) == "arm64", "wrong CPU slice")
    info = {"sha256": digest(raw), "bytes": len(raw), "cpu": "arm64",
            "format": "MH_OBJECT" if obj else "MH_EXECUTE"}
    if not obj:
        output("/usr/bin/codesign", "--verify", "--strict", path)
        libs = [s.strip().split(" (")[0] for s in output("/usr/bin/otool", "-L", path).splitlines()[1:]]
        require(libs == ["/usr/lib/libSystem.B.dylib"], f"unexpected dependency: {libs}")
        info["libraries"] = libs
        info["signature_checked"] = True
    return info


def direct(path, code, repeats=2):
    results = []
    with tempfile.TemporaryDirectory(prefix="mac-run-") as td:
        for _ in range(repeats):
            p = subprocess.run([str(path.resolve())], env={"PATH": "/nonexistent"},
                               cwd=td, stdin=subprocess.DEVNULL, capture_output=True, timeout=45)
            require(p.returncode == code and not (p.stdout or p.stderr),
                    f"{path}: expected silent status {code}, got {p.returncode}, {p.stderr[:220]!r}")
            results.append(p.returncode)
    return results


def emit(parts, path, entry=None, exports=None, expected=None, asm_dir=None):
    selected = reachable(parts, [entry] if entry is not None else exports.values())
    writer = Writer(selected)
    code = writer.assembly(entry, exports)
    asm_dir = asm_dir or path.parent
    asm_dir.mkdir(parents=True, exist_ok=True)
    asm = asm_dir / (path.name + ".s")
    path.parent.mkdir(parents=True, exist_ok=True)
    require(path.resolve() != asm.resolve(), "assembly and output paths overlap")
    # Keep a failed link or self-test from replacing a working executable.
    with tempfile.TemporaryDirectory(prefix=".link-", dir=path.parent) as temp:
        result = Path(temp) / path.name
        pending_asm = Path(temp) / asm.name
        pending_asm.write_text(code)
        obj = entry is None
        subprocess.run([*CLANG, *(["-c"] if obj else []), str(pending_asm), "-o", str(result)], check=True)
        rec = apple_check(result, obj)
        rec.update(assembly_sha256=digest(pending_asm.read_bytes()),
                   procedures=sum(not key.data for key in selected),
                   statics=sum(key.data for key in selected),
                   calls=sum(t[0] == "invoke" for body in selected.values() for t in scan(body)))
        if entry is not None:
            rec["main"] = entry.id
        if expected is not None:
            rec["expected_exit"] = expected
            rec["direct_exits"] = direct(result, expected)
        os.replace(pending_asm, asm)
        os.replace(result, path)
    print(f"  {path.name}: arm64, {rec['procedures']} functions, {rec['statics']} statics"
          + (f", exits {rec['direct_exits']}" if expected is not None else ""), flush=True)
    return rec
