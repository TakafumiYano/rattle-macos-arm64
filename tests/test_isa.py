#!/usr/bin/env python3
"""Cross-check less common Writer instruction forms on Apple Silicon and in AnTT.

This tests the ISA model itself. No reference MIR or compiler proof is
substituted for this hardware comparison.
"""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compiler"))
from arm64 import Writer
from emit import CLANG, apple_check, output
from host import environment, prepared
from ir import Key, require
from prove import LIMITS, project_files, quote_image


def generate():
    static = Key(1, data=True)
    w = Writer({static: ("blob", 8, False, [("literal", [99, 77, 0, 255])])})
    w.limit = 8192
    w.line(".text\n.globl _main\n.p2align 2")
    w.label("_main")
    w.op("stp x29, x30, [sp, #-16]!")
    w.op("mov x29, sp")
    for _ in range(2):
        w.op("sub sp, sp, #1, lsl #12")
        w.op("str xzr, [sp]")
    failures, locations = [], []

    def words(lines):
        return sum(line.startswith("    ") for line in lines)

    def operation(label, expression, expected):
        # Measure the code for setting up x9/x10 separately. The suffix
        # must match the words of the general theorem after assembly/link.
        prefix = Writer({})
        kind, op, *args = expression
        if kind == "unary":
            prefix.word(args[0])
        else:
            prefix.pair(*args)
        start = words(w.lines) + words(prefix.lines)
        after = check(label, expression, expected)
        symbol = "(" + " ".join(op) + ")" if isinstance(op, tuple) else op
        locations.append((kind, symbol, start, after))

    def check(label, expression, expected):
        w.word(expression)
        after = words(w.lines)
        w.literal(14, expected % (1 << 64))
        good = w.local()
        w.op("cmp x9, x14")
        w.op("b.eq " + good)
        failures.append(label)
        w.literal(0, len(failures))
        w.op("b Lend")
        w.label(good)
        return after

    def num(k):
        return ("number", k)

    def addr(d):
        return ("below", d)

    def value(d, bits=64):
        return ("load", "Bits" + str(bits), addr(d))

    def write(d, n, bits=64):
        w.command(("store", "Bits" + str(bits), addr(d), num(n)))

    x = 0xe8030102a04c9127
    mask = 2**64 - 1
    for op, expected in [("leading_zeros", 10), ("trailing_zeros", 3),
                         ("count_ones", bin(x >> 10).count("1"))]:
        a = (x >> 10) if op != "trailing_zeros" else 0x12345678
        operation(op, ("unary", op, num(a)), expected)
    for width in (8, 16, 32, 64):
        operation("sx" + str(width), ("unary", ("sign_extend_from", "Bits" + str(width)),
                                 num(mask - 7)), -8)
        operation("zx" + str(width), ("unary", ("zero_extend", "Bits" + str(width)),
                                 num(mask - 7)), (1 << width) - 8)
    y = 0xf00ff000ab019991
    for op, expected in [
            ("add", x + y), ("subtract", x - y), ("multiply", x * y),
            ("multiply_high", (x * y) >> 64), ("and", x & y), ("or", x | y),
            ("xor", x ^ y), ("divide", x // y), ("remainder", x % y),
            ("shift_left", x << (y % 64)), ("shift_right", x >> (y % 64)),
            ("shift_right_signed", (x - 2**64) >> (y % 64)),
            ("is_equal", 0), ("is_less", 1), ("is_below", 1)]:
        operation(op, ("binary", op, num(x), num(y)), expected)

    check("zero clz", ("unary", "leading_zeros", num(0)), 64)
    check("zero ctz", ("unary", "trailing_zeros", num(0)), 64)
    check("all bits set", ("unary", "count_ones", num(mask)), 64)
    check("signed order", ("binary", "is_less", num(1 << 63), num(0)), 1)
    check("arithmetic shift", ("binary", "shift_right_signed", num(1 << 63), num(127)), -1)
    check("division near max", ("binary", "remainder", num(mask), num(7)), mask % 7)
    write(5000, x)
    check("large displacement", value(5000), x)
    write(5011, y)
    check("unaligned load", value(5011), y)
    write(5010, 0x7d, 8)
    check("overwrite one byte", value(5011), (y & ~0xff00) | 0x7d00)
    w.command(("store_long", addr(512), num(x), num(y)))
    check("stp low", value(512), x)
    check("stp high", value(504), y)
    w.command(("fill_bytes", addr(432), num(0xca), num(80)))
    w.command(("copy", 75, addr(320), addr(432)))
    check("copy loop", value(288), 0xcacacacacacacaca)
    check("copy tail", value(246, 8), 0xca)
    write(112, 0x0201, 16)
    w.command(("spread", addr(112), 2, 40))
    check("spread", value(40), 0x0201020102010201)
    write(608, 0x0807060504030201)
    w.command(("move_bytes", addr(607), addr(608), num(7)))
    check("overlap high", value(608), 0x0706050403020101)
    w.command(("move_bytes", addr(608), addr(607), num(7)))
    check("overlap low", value(608), 0x0707060504030201)
    w.command(("move_bytes", addr(608), addr(608), num(8)))
    w.command(("fill_bytes", addr(608), num(0), num(0)))
    check("identity", value(608), 0x0707060504030201)
    for offset, size, expected in [(112, 8, 0), (432, 8, -1), (608, 8, -1), (432, 0, 0)]:
        check("byte comparison", ("compare_bytes", addr(112), addr(offset), num(size)), expected)
    check("greater", ("compare_bytes", addr(432), addr(112), num(2)), 1)
    check("static", ("load", "Bits32", ("address_of", ("static_item", 1))), 0xff004d63)
    deep = ("binary", "add", num(17), num(3))
    w.command(("store_long", addr(912), deep, deep))
    check("spills", value(904), 20)
    w.literal(0, 0)
    w.label("Lend")
    w.op("mov sp, x29")
    w.op("ldp x29, x30, [sp], #16")
    w.op("ret")
    w.data(static)
    require(len(locations) == len(set((k, s) for k, s, _, _ in locations)) == 26,
            "word template coverage changed")
    return "\n".join(w.lines) + "\n", failures, locations


def theorems(locations):
    proof = []
    for i, (kind, op, start, end) in enumerate(locations):
        require(start <= end, "missing operand setup")
        here = f"(segment.entry + {4 * start})"
        chain = "tt"
        for _ in range(end - start):
            chain = f"(refl, {chain})"
        proof.append(f"""pub form_{i} :
    placed segment {here} ({kind}_code {op})
    × ({kind}_end {here} {op} ≡ segment.entry + {4 * end})
form_{i} = ({chain}, refl)""")
    return "\n\n".join(proof)


def main():
    repo, host, env = environment()
    rt = prepared(repo, host, env)
    with tempfile.TemporaryDirectory(prefix="rtmac-model-") as t:
        folder = Path(t)
        asm, cases, locations = generate()
        src, out = folder / "case.s", folder / "case"
        src.write_text(asm)
        subprocess.run([*CLANG, src, "-o", out], check=True)
        apple_check(out)
        require(not output("/usr/bin/nm", "-u", out), "unexpected external symbol")
        p = subprocess.run([out], timeout=10, env={"PATH": "/nonexistent"})
        if p.returncode:
            name = cases[p.returncode - 1] if 0 < p.returncode <= len(cases) else str(p.returncode)
            raise RuntimeError("native mismatch: " + name)
        project = folder / "proof"
        files = project_files(rt, project)
        (files / "Certificate.antt").write_text(f"""from Build.Image use Image, Segment, load, blank, packet, split
from Build.Operators use placed, code as binary_code, end_pc as binary_end
from Build.Unary use code as unary_code, end_pc as unary_end
from Rattle.assembler.specs.Instructions use Bits8, Bits16, Bits32, Bits64
from RattleMini.Words use
    zero_extend, sign_extend_from, leading_zeros, trailing_zeros, count_ones,
    add, subtract, multiply, multiply_high, divide, remainder, and, or, xor,
    shift_left, shift_right, shift_right_signed, is_equal, is_below, is_less
from Prim.Native.Nat use ◌+◌
from std.Option use some, none
from Build.Machine use result, returned
from std.Path use refl, ◌≡◌
abbrev file : Image
file = {quote_image(out.read_bytes())}
abbrev segment : Segment
segment = elim (load file) [
  | some s ↦ s
  | none ↦ record {{ file = file; start = 0; limit = 0; mapped = 0; entry = 0 }}
]
pub loaded : load file ≡ some segment
loaded = refl

{theorems(locations)}

pub hardware_cases : result file 100000 ≡ returned 0
hardware_cases = refl
""")
        subprocess.run([host, "check", "--no-cache", *LIMITS, "src/Certificate.antt"],
                       cwd=project, check=True)
        print(f"PASS: {len(cases)} ISA checks on hardware and in the model, "
              f"{len(locations)} exact template and PC checks.")


if __name__ == "__main__":
    main()
