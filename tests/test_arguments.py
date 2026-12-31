#!/usr/bin/env python3
"""Check all 1,016 stack argument offsets of the internal calling convention."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compiler"))
from arm64 import Writer
from emit import CLANG, apple_check, direct
from host import environment, prepared
from ir import Key, require
from prove import LIMITS, project_files, quote_image


def maximum_call():
    main, callee = Key(1), Key(2)
    word, byte = ("shape", 8, True), ("shape", 1, True)
    params = [("param", 8 * (i + 1), word) for i in range(1024)]
    values = [("a_number", i + 1) for i in range(1023)] + [("a_number", 173)]
    call = ("invoke", callee.id, callee.args, values, [word] * len(values), 8, byte)
    writer = Writer({
        main: ("procedure", 64, [], byte, ("series", call, ("finish", ("word_at", 8)))),
        callee: ("procedure", 8192, params, byte, ("finish", ("word_at", 8192))),
    })
    assembly = writer.assembly(main)
    # Locate each instruction without consulting its encoded displacement.
    # The theorem tests what the assembler actually wrote at that PC.
    ins = [line.strip() for line in writer.lines if line.startswith("    ")]
    outgoing = [4 * j for j, op in enumerate(ins) if op.startswith("str x9, [sp, #")]
    incoming = [4 * j for j, op in enumerate(ins) if op.startswith("ldr x10, [x29, #")]
    require(len(outgoing) == len(incoming) == 1016, "missing stack arguments")
    return assembly, [(i, a, b) for i, (a, b) in enumerate(zip(outgoing, incoming), 8)]


def theorem(raw, slots):
    checks = []
    for start in range(0, len(slots), 32):
        batch = ", ".join(f"({i}, {a}, {b})" for i, a, b in slots[start:start + 32])
        checks.append(f"pub group_{start} : matches [ {batch} ] ≡ true\ngroup_{start} = refl\n")
    return f"""from Build.Arguments use send, receive, frame_size
from Build.Image use Image, Segment, instruction, load, blank, packet, split
from Build.Machine use result, returned
from Prim.Native.Nat use ℕ, ◌+◌
from native.Bool use eqb
from std.Bool use Bool, true, false, ◌&&◌
from std.List use List, [], ◌∷◌
from std.Option use some, none
from std.Path use refl, ◌≡◌

abbrev file : Image
file = {quote_image(raw)}
abbrev segment : Segment
segment = elim (load file) [
  | some s ↦ s
  | none ↦ record {{ file = file; start = 0; limit = 0; mapped = 0; entry = 0 }}
]
pub loaded : load file ≡ some segment
loaded = refl

abbrev at_offset : ℕ → ℕ → Bool
at_offset offset expected = elim (instruction segment (segment.entry + offset)) [
  | some word ↦ eqb word expected
  | none ↦ false
]
abbrev matches : List (ℕ × ℕ × ℕ) → Bool
matches [] = true
matches ((i, a, b) ∷ rest) =
    at_offset a (send i) && at_offset b (receive i) && matches rest

pub frame : frame_size 64 1024 ≡ 8192
frame = refl

{chr(10).join(checks)}
pub last_parameter : result file 20000 ≡ returned 173
last_parameter = refl
"""


def main():
    repo, host, env = environment()
    rt = prepared(repo, host, env)
    with tempfile.TemporaryDirectory(prefix="rtmac-args-") as tmp:
        root = Path(tmp)
        asm, slots = maximum_call()
        src, exe = root / "args.s", root / "args"
        src.write_text(asm)
        subprocess.run([*CLANG, src, "-o", exe], check=True)
        apple_check(exe)
        project = root / "proof"
        files = project_files(rt, project)
        (files / "Certificate.antt").write_text(theorem(exe.read_bytes(), slots))
        subprocess.run([host, "check", "--no-cache", *LIMITS, "src/Certificate.antt"],
                       cwd=project, check=True)
        direct(exe, 173)
        print(f"PASS: {len(slots)} STR/LDR pairs, 1,024 arguments, model and hardware return 173.")


if __name__ == "__main__":
    main()
