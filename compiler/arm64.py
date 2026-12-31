"""Darwin AArch64 assembler writer for the structured RattleMini word IR.

Internal ABI: eight word registers, further 8-byte slots above the frame
record, aggregate arguments by address, aggregate result address in x8.
Only main and explicit scalar shims are exported. Scratch registers x9..x15
and v0 never hold values across a call. x18 is reserved on Apple platforms.
"""
from __future__ import annotations

import re
from ir import BuildError, Key, nat, require, scan, tag, unpack

MAX_FRAME = 1024 * 1024
WIDTHS = {"Bits8": 1, "Bits16": 2, "Bits32": 4, "Bits64": 8}
LOAD = {1: "ldrb", 2: "ldrh", 4: "ldr", 8: "ldr"}
STORE = {1: "strb", 2: "strh", 4: "str", 8: "str"}
OPS = {"add": "add", "subtract": "sub", "multiply": "mul", "multiply_high": "umulh",
       "and": "and", "or": "orr", "xor": "eor", "shift_left": "lslv",
       "shift_right": "lsrv", "shift_right_signed": "asrv"}
CONDS = {"is_equal": "eq", "is_below": "lo", "is_less": "lt"}


def shape(node):
    size, direct = unpack(node, "shape", 2)
    require(type(direct) is bool and (not direct or size in (0, 1, 2, 4, 8)),
            f"invalid value layout: {node}")
    return nat(size, MAX_FRAME), direct


def reg(i, size=8):
    return ("x" if size == 8 else "w") + str(i)


class Writer:
    def __init__(self, parts):
        self.lines = []
        self.parts = parts
        self.labels = {}
        self.serial = 0
        for i, key in enumerate(parts):
            name = ("D" if key.data else "F") + str(key.id)
            if key.args != "no_args":
                name += "_g" + str(i)
            self.labels[key] = "_rt_" + name

    def line(self, s):
        self.lines.append(s)

    def op(self, s):
        self.lines.append("    " + s)

    def local(self):
        self.serial += 1
        return f"Larm{self.serial}"

    def label(self, name):
        self.line(name + ":")

    def literal(self, r, n):
        n = nat(n)
        parts = [(shift, (n >> shift) & 65535) for shift in (0, 16, 32, 48)]
        nonzero = [(s, v) for s, v in parts if v] or [(0, 0)]
        for i, (shift, v) in enumerate(nonzero):
            self.op(f"{'movk' if i else 'movz'} x{r}, #{v}, lsl #{shift}")

    def address(self, r, depth, size=0):
        require(nat(depth) <= self.limit and depth >= size, f"bad stack offset {depth}/{size}")
        base = "x29"
        if depth >> 12:
            self.op(f"sub x{r}, x29, #{depth >> 12}, lsl #12")
            base = f"x{r}"
            if depth % 4096 == 0:
                return
        self.op(f"sub x{r}, {base}, #{depth % 4096}")

    def mem(self, write, r, size, where):
        require(size in LOAD, "unsupported memory width")
        self.op(f"{(STORE if write else LOAD)[size]} {reg(r, size)}, [{where}]")

    def frame_mem(self, write, r, size, depth):
        if size == 0:
            if not write:
                self.op(f"mov x{r}, xzr")
            return
        require(depth >= size and depth <= self.limit, f"frame range {depth}/{size}")
        if depth <= 256:
            mnemonic = (STORE if write else LOAD)[size]
            self.op(f"{mnemonic[:2]}u{mnemonic[2:]} {reg(r, size)}, [x29, #-{depth}]")
        else:
            self.address(15, depth, size)
            self.mem(write, r, size, "x15")

    def simple_word(self, t, r):
        k = tag(t)
        if k == "number":
            self.literal(r, t[1])
        elif k == "below":
            self.address(r, t[1])
        elif k == "load" and tag(t[2]) == "below":
            self.frame_mem(False, r, WIDTHS[t[1]], t[2][1])
        elif k == "address_of":
            sid, = unpack(t[1], "static_item", 1)
            name = self.labels[Key(sid, data=True)]
            self.op(f"adrp x{r}, {name}@PAGE")
            self.op(f"add x{r}, x{r}, {name}@PAGEOFF")
        else:
            return False
        return True

    def pair(self, a, b):
        # Results in x9,x10. All spills are allocated and aligned, no red zone.
        self.word(a)
        if not self.simple_word(b, 10):
            self.op("str x9, [sp, #-16]!")
            self.word(b)
            self.op("mov x10, x9")
            self.op("ldr x9, [sp], #16")

    def triple(self, a, b, c):
        self.pair(a, b)
        if not self.simple_word(c, 11):
            self.op("stp x9, x10, [sp, #-16]!")
            self.word(c)
            self.op("mov x11, x9")
            self.op("ldp x9, x10, [sp], #16")

    def branch(self, test, first, other, emit):
        otherwise, done = self.local(), self.local()
        self.word(test)
        # cbnz has a shorter range than b. Keep the conditional branch local.
        self.op("cbnz x9, 1f")
        self.op("b " + otherwise)
        self.label("1")
        emit(first)
        self.op("b " + done)
        self.label(otherwise)
        emit(other)
        self.label(done)

    def word(self, t):
        if self.simple_word(t, 9):
            return
        k = tag(t)
        if k == "load":
            self.word(t[2])
            self.mem(False, 9, WIDTHS[t[1]], "x9")
        elif k == "unary":
            u = t[1]
            self.word(t[2])
            if tag(u) in ("zero_extend", "sign_extend_from"):
                width = WIDTHS[u[1]] * 8
                if width < 64:
                    op = "ubfx" if tag(u) == "zero_extend" else "sbfx"
                    self.op(f"{op} x9, x9, #0, #{width}")
            elif u in ("leading_zeros", "trailing_zeros"):
                if u == "trailing_zeros":
                    self.op("rbit x9, x9")
                self.op("clz x9, x9")
            elif u == "count_ones":
                self.op("fmov d0, x9")
                self.op("cnt v0.8b, v0.8b")
                self.op("addv b0, v0.8b")
                self.op("umov w9, v0.b[0]")
            else:
                raise BuildError(f"unsupported unary op {u}")
        elif k == "binary":
            op = t[1]
            self.pair(t[2], t[3])
            if op in OPS:
                self.op(OPS[op] + " x9, x9, x10")
            elif op in CONDS:
                self.op("cmp x9, x10")
                self.op("cset x9, " + CONDS[op])
            elif op in ("divide", "remainder"):
                self.op("cbnz x10, 1f")
                self.op("brk #0x21")
                self.label("1")
                if op == "divide":
                    self.op("udiv x9, x9, x10")
                else:
                    self.op("udiv x11, x9, x10")
                    self.op("msub x9, x11, x10, x9")
            else:
                raise BuildError(f"unsupported binary op {op!r}")
        elif k == "choose":
            self.branch(t[1], t[2], t[3], self.word)
        elif k == "compare_bytes":
            self.triple(*t[1:])
            self.compare_bytes()
        else:
            raise BuildError(f"unsupported word {k!r}")

    def compare_bytes(self):
        # Keep the complete comparison in the proved instruction stream.
        loop, same, different, done = [self.local() for _ in range(4)]
        self.op("cbnz x11, " + loop)
        self.label(same)
        self.op("mov x9, xzr")
        self.op("b " + done)
        self.label(loop)
        self.op("ldrb w12, [x9], #1")
        self.op("ldrb w13, [x10], #1")
        self.op("cmp x12, x13")
        self.op("b.ne " + different)
        self.op("sub x11, x11, #1")
        self.op("cbnz x11, " + loop)
        self.op("b " + same)
        self.label(different)
        self.op("cset x9, gt")
        self.op("cset x10, lt")
        self.op("sub x9, x9, x10")
        self.label(done)

    def bulk(self, move):
        # x9 destination, x10 source/fill, x11 count. Copy high addresses
        # first if a higher destination might overlap the source.
        start, forward, reverse, done = [self.local() for _ in range(4)]
        self.op("cbnz x11, " + start)
        self.op("b " + done)
        self.label(start)
        if move:
            self.op("cmp x9, x10")
            self.op("b.eq " + done)
            self.op("b.lo " + forward)
            self.op("add x9, x9, x11")
            self.op("add x10, x10, x11")
            self.label(reverse)
            self.op("sub x10, x10, #1")
            self.op("sub x9, x9, #1")
            self.op("ldrb w12, [x10]")
            self.op("strb w12, [x9]")
            self.op("sub x11, x11, #1")
            self.op("cbnz x11, " + reverse)
            self.op("b " + done)
        self.label(forward)
        if move:
            self.op("ldrb w12, [x10], #1")
        self.op("strb w12, [x9], #1" if move else "strb w10, [x9], #1")
        self.op("sub x11, x11, #1")
        self.op("cbnz x11, " + forward)
        self.label(done)

    def copy_reg(self, n):
        """Copy fixed size from [x10] to [x9]. Equal addresses are OK."""
        nat(n, MAX_FRAME)
        if n > 64:
            self.literal(12, n // 8)
            self.label("1")
            self.op("ldr x11, [x10], #8")
            self.op("str x11, [x9], #8")
            self.op("subs x12, x12, #1")
            self.op("b.ne 1b")
            n %= 8
        off = 0
        for width in (8, 4, 2, 1):
            while n >= width:
                self.mem(False, 11, width, f"x10, #{off}")
                self.mem(True, 11, width, f"x9, #{off}")
                off += width
                n -= width

    def command(self, t):
        k = tag(t)
        if k == "skip":
            return
        if k == "then":
            self.command(t[1])
            self.command(t[2])
        elif k == "branch":
            self.branch(t[1], t[2], t[3], self.command)
        elif k == "store":
            size = WIDTHS[t[1]]
            if tag(t[2]) == "below":
                self.word(t[3])
                self.frame_mem(True, 9, size, t[2][1])
            else:
                self.pair(t[2], t[3])
                self.mem(True, 10, size, "x9")
        elif k == "store_long":
            self.triple(*t[1:])
            self.op("stp x10, x11, [x9]")
        elif k == "copy":
            n, dst, src = t[1:]
            if n == 0 or dst == src:
                return
            if n in LOAD and tag(dst) == "below" and tag(src) == "below":
                self.frame_mem(False, 9, n, src[1])
                self.frame_mem(True, 9, n, dst[1])
            else:
                self.pair(dst, src)
                self.copy_reg(n)
        elif k in ("move_bytes", "fill_bytes"):
            self.triple(*t[1:])
            self.bulk(k == "move_bytes")
        elif k == "spread":
            _, dst, n, count = t
            nat(nat(n) * nat(count), MAX_FRAME)
            if n and count > 1:
                self.word(dst)
                self.literal(10, n)
                self.op("add x10, x9, x10")
                self.literal(12, n * (count - 1))
                self.label("1")
                self.op("ldrb w11, [x9], #1")
                self.op("strb w11, [x10], #1")
                self.op("subs x12, x12, #1")
                self.op("b.ne 1b")
        else:
            raise BuildError(f"unsupported command {k!r}")

    def argument(self, r, value, info):
        n, direct = shape(info)
        k, x = value
        if k == "a_number" and direct:
            self.literal(r, nat(x, (1 << 128) - 1) & ((1 << (8 * n)) - 1))
        elif k == "word_at" and direct:
            self.frame_mem(False, r, n, x)
        elif k == "address_at" and not direct:
            self.address(r, x, n)
        else:
            raise BuildError(f"invalid argument: {value!r}, {info!r}")

    def call(self, t):
        _, fid, args, values, shapes, dst, result = t
        key = Key(fid, args)
        _, params, ret, _ = unpack(self.parts[key], "procedure", 4)
        require(len(values) == len(shapes) and [p[2] for p in params] == shapes and result == ret,
                f"call signature disagrees with procedure {key}")
        for i, (v, info) in enumerate(zip(values, shapes)):
            self.argument(i if i < 8 else 9, v, info)
            if i >= 8:
                self.op(f"str x9, [sp, #{8 * (i - 8)}]")
        n, direct = shape(result)
        if not direct:
            self.address(8, dst, n)
        self.op(f"bl {self.labels[key]}")
        if direct:
            self.frame_mem(True, 0, n, dst)

    def code(self, t):
        # A sequence can contain thousands of statements. Recurse only on
        # lexical nesting, not on a sequence's length.
        todo = [t]
        while todo:
            t = todo.pop()
            k = tag(t)
            if k == "series":
                todo.extend((t[2], t[1]))
            elif k == "end_body":
                pass
            elif k == "perform":
                self.command(t[1])
            elif k == "decide":
                self.branch(t[1], t[2], t[3], self.code)
            elif k in ("scope", "repeat_body"):
                label = self.local()
                if k == "repeat_body":
                    self.label(label)
                self.exits.append(label)
                self.code(t[1])
                self.exits.pop()
                if k == "scope":
                    self.label(label)
                else:
                    self.op(f"b {label}")
            elif k == "escape":
                depth = nat(t[1])
                require(depth < len(self.exits), "exit outside an enclosing block")
                self.op("b " + self.exits[-1 - depth])
            elif k == "invoke":
                self.call(t)
            elif k in ("finish", "finish_memory"):
                require((k == "finish") == shape(self.result)[1], "wrong return representation")
                if k == "finish":
                    self.argument(0, t[1], self.result)
                self.op("b " + self.epilogue)
            elif k == "trap":
                self.op("brk #0x22")
            else:
                raise BuildError(f"unsupported control: {k!r}")

    def procedure(self, key):
        limit, params, self.result, body = unpack(self.parts[key], "procedure", 4)
        self.limit = nat(limit, MAX_FRAME)
        self.epilogue, self.exits = self.local(), []
        largest = max([len(t[3]) for t in scan(body) if t[0] == "invoke"] + [8])
        require(64 <= limit and max(len(params), largest) <= 1024, "frame/argument limit")
        frame = nat((limit + 8 * (largest - 8) + 15) & ~15, MAX_FRAME)
        self.line(".p2align 2")
        self.label(self.labels[key])
        self.line(".cfi_startproc")
        self.op("stp x29, x30, [sp, #-16]!")
        self.op("mov x29, sp")
        self.line(".cfi_def_cfa w29, 16")
        self.line(".cfi_offset w30, -8")
        self.line(".cfi_offset w29, -16")
        # Grow in 4 KiB steps and touch each page, including for large MIRs.
        for _ in range(frame // 4096):
            self.op("sub sp, sp, #1, lsl #12")
            self.op("str xzr, [sp]")
        if frame % 4096:
            self.op(f"sub sp, sp, #{frame % 4096}")
        if not shape(self.result)[1]:
            self.frame_mem(True, 8, 8, 16)
        for i, p in enumerate(params):
            depth, info = unpack(p, "param", 2)
            size, direct = shape(info)
            if not size:
                continue
            if i >= 8:
                self.op(f"ldr x10, [x29, #{16 + 8 * (i - 8)}]")
            if direct:
                self.frame_mem(True, i if i < 8 else 10, size, depth)
            else:
                if i < 8:
                    self.op(f"mov x10, x{i}")
                self.address(9, depth, size)
                self.copy_reg(size)
        self.code(body)
        self.op("brk #0x23")  # unreachable fall-through
        self.label(self.epilogue)
        self.op("mov sp, x29")
        self.op("ldp x29, x30, [sp], #16")
        self.op("ret")
        self.line(".cfi_endproc")

    def data(self, key):
        align, writable, chunks = unpack(self.parts[key], "blob", 3)
        require(0 < nat(align, 16384) and align & (align - 1) == 0, "invalid data alignment")
        require(not writable, "mutable static data is unsupported")
        self.line(".section __TEXT,__const")
        self.line(f".p2align {align.bit_length() - 1}")
        self.label(self.labels[key])
        for t in chunks:
            if tag(t) == "literal":
                a = t[1]
                for i in range(0, len(a), 24):
                    self.line(".byte " + ",".join(str(nat(b, 255)) for b in a[i:i+24]))
            elif tag(t) == "zeros":
                if nat(t[1], 1 << 24):
                    self.line(f".space {t[1]}, 0")
            else:
                raise BuildError(f"unsupported static data chunk {tag(t)}")

    def assembly(self, entry=None, exports=None):
        self.line("// Rattle stage0 -> Mach IR -> Darwin arm64. Proofs refer to the linked image.")
        self.line(".text")
        if entry is not None:
            _, params, result, _ = unpack(self.parts[entry], "procedure", 4)
            require(not params and shape(result) == (1, True), "main must be fn() -> u8")
            self.line(".globl _main")
            self.line(".p2align 2")
            self.label("_main")
            self.op("b " + self.labels[entry])
        for name, key in (exports or {}).items():
            require(re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", name), "invalid export name")
            _, ps, ret, _ = unpack(self.parts[key], "procedure", 4)
            require(len(ps) <= 8 and all(shape(x)[1] and shape(x)[0] > 0
                    for x in [ret, *[p[2] for p in ps]]), "export requires 1-8 byte direct values")
            self.line(".globl _" + name)
            self.label("_" + name)
            self.op("b " + self.labels[key])
        for key in self.parts:
            if not key.data:
                self.procedure(key)
        for key in self.parts:
            if key.data:
                self.data(key)
        self.line(".subsections_via_symbols")
        return "\n".join(self.lines) + "\n"
