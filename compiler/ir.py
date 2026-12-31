"""Narrow interface between AnTT's typed Mach.Part and the native writer.

The pinned normalizer prints prefix constructor terms and cons lists. Accept
only that grammar and reject unbound names, truncated terms and extra output.
No source text or commands are evaluated as Python.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import subprocess


class BuildError(Exception):
    pass


def require(ok, message):
    if not ok:
        raise BuildError(message)


def tag(t):
    return t[0] if isinstance(t, tuple) else t


def unpack(t, name, n):
    require(isinstance(t, tuple) and len(t) == n + 1 and t[0] == name,
            f"expected {name} with {n} arguments, found {tag(t)}")
    return t[1:]


def nat(n, maximum=(1 << 64) - 1):
    require(type(n) is int and 0 <= n <= maximum, f"invalid natural number {n!r}")
    return n


def parse(text):
    """Nonrecursive parsing also handles very long statement sequences."""
    def group(seq):
        if "∷" in seq:
            require(seq[-1] == [] and seq[-2] == "∷", "unterminated cons list")
            parts, part = [], []
            for item in seq[:-1]:
                if item == "∷":
                    parts.append(term(part))
                    part = []
                else:
                    part.append(item)
            return parts
        return term(seq)

    def term(seq):
        require(seq, "empty AnTT term")
        if len(seq) == 1:
            return seq[0]
        require(isinstance(seq[0], str), "invalid constructor")
        return tuple(seq)

    stack, seq = [], []
    for m in re.finditer(r"\(|\)|[^\s()]+", text):
        tok = m[0]
        if tok == "(":
            stack.append(seq)
            seq = []
        elif tok == ")":
            require(stack, "unbalanced normal form")
            value = group(seq)
            seq = stack.pop()
            seq.append(value)
        elif tok == "[]":
            seq.append([])
        elif tok.isascii() and tok.isdigit():
            seq.append(int(tok))
        elif tok in ("true", "false"):
            seq.append(tok == "true")
        elif tok == "∷" or re.fullmatch(r"[A-Za-z][A-Za-z_0-9]*", tok):
            seq.append(tok)
        else:
            raise BuildError(f"unsupported or ambiguous AnTT output at {m.start()}: {tok!r}")
    require(not stack, "incomplete normal form")
    result = group(seq)
    require(isinstance(result, list), "expected list of results")
    return result


# Only the following first-order type constructors can cross into a new
# query. No unvalidated string from a crate becomes AnTT source.
TYPES = {k: 0 for k in (
    "no_args bool unit usize isize raw_pointer non_null u8 u16 u32 u64 u128 "
    "i8 i16 i32 i64 i128").split()}
TYPES.update(int=1, scalar=1, maybe_uninit_of=1, a_const=1, next_arg=2,
             array_of=2, instance_of=2, witness_of=2, simd_of=2)


def type_term(t):
    if type(t) is int:
        return str(nat(t, (1 << 128) - 1))
    k = tag(t)
    require(isinstance(k, str) and k in TYPES, f"unsupported type {k!r}")
    if TYPES[k] == 0:
        require(k == t, "unexpected type arguments")
        return k
    args = unpack(t, k, TYPES[k])
    return f"({k} {' '.join(type_term(x) for x in args)})"


@dataclass(frozen=True)
class Key:
    id: int
    args: object = "no_args"
    data: bool = False

    def query(self):
        i = nat(self.id, (1 << 256) - 1)
        return f"data_for Whole {i}" if self.data else f"lower Whole {i} {type_term(self.args)}"


def scan(node):
    """Walk a procedure's complete tree, including non-taken branches."""
    work = [node]
    while work:
        t = work.pop()
        if isinstance(t, tuple):
            yield t
            work.extend(reversed(t[1:]))
        elif isinstance(t, list):
            work.extend(reversed(t))


REASONS = {
    1: "non-direct call or unknown argument layout",
    2: "unavailable stack storage",
    3: "runtime witness",
    4: "condition is not a word",
    5: "switch operand is not an integer",
    6: "unsupported return",
    7: "statement outside RattleMini.Simple (e.g. float, atomic or syscall)",
    8: "dynamic method",
}


def dependencies(node):
    for t in scan(node):
        if t[0] == "unsupported":
            raise BuildError(f"cannot lower MIR: {REASONS.get(t[1], t[1])}")
        if t[0] == "static_item":
            yield Key(t[1], data=True)
        elif t[0] == "invoke":
            yield Key(t[1], t[2])


def query(work, antt, name, source):
    """Typecheck and normalize the query using the local, native AnTT host."""
    path = Path("src", name + ".antt")
    (work / path).write_text(source, encoding="utf-8")
    lib = work / "src/Lib.antt"
    line = f"pub mod {name}"
    if line not in lib.read_text().splitlines():
        with lib.open("a") as out:
            print(line, file=out)
    args = ["--step-limit", "400000000000", "--memory-limit", "256GiB", str(path)]
    proc = subprocess.run([str(antt), "nf", "--whole", *args, "value"],
                          cwd=work, capture_output=True, text=True, encoding="utf-8")
    (work / (name + ".log")).write_text(proc.stderr)
    if proc.returncode:
        detail = subprocess.run([str(antt), "check", *args], cwd=work, capture_output=True,
                                text=True, encoding="utf-8")
        raise BuildError(f"AnTT {name} failed\n{proc.stderr[:1400]}\n{detail.stderr[:1200]}")
    (work / (name + ".nf")).write_text(proc.stdout, encoding="utf-8")
    return parse(proc.stdout)


def closure(work, antt, roots, batch=12):
    """Resolve all reachable monomorphizations. Never substitute a stub."""
    prelude = (Path(__file__).resolve().parents[1] / "antt/export.imports").read_text()
    pending = dict.fromkeys(roots)
    parts = {}
    round_ = 0
    while pending:
        entries = list(pending)[:batch]
        terms = ",\n  ".join(k.query() for k in entries)
        print(f"  Mach IR {round_ + 1}: {len(entries)} item(s), {len(parts)} complete", flush=True)
        values = query(work, antt, f"ArmBatch{round_}", prelude + f"value = [ {terms} ]\n")
        require(len(values) == len(entries), "incomplete normalization")
        for k, v in zip(entries, values):
            require(v != "none", f"missing function or layout: {k.query()}")
            obj, = unpack(v, "some", 1)
            require(tag(obj) == ("blob" if k.data else "procedure"), f"bad part for {k}")
            parts[k] = obj
            del pending[k]
            try:
                for ref in dependencies(obj):
                    if ref not in parts:
                        pending[ref] = None
            except BuildError as e:
                raise BuildError(f"{k.query()}: {e}") from e
        round_ += 1
        require(len(parts) + len(pending) <= 10000, "monomorphization limit")
    return parts


def reachable(parts, roots):
    seen, pending = {}, list(roots)
    while pending:
        k = pending.pop()
        if k not in seen:
            require(k in parts, f"unresolved item: {k!r}")
            seen[k] = parts[k]
            pending.extend(dependencies(parts[k]))
    return seen


def main_ids(work, antt, crates):
    """Resolve each binary via stage0's own main_id on its dependency closure."""
    require(len(crates) and all(re.fullmatch(r"[a-z][a-z0-9_]*", c) for c in crates),
            "invalid crate list")
    imports = "".join(f"from Build.Seen_{c} use value as Seen_{c}\n" for c in crates)
    values = ", ".join(f"main_id Seen_{c}" for c in crates)
    ids = query(work, antt, "ArmRoots",
                "from RattleStage0 use main_id\n"
                "from RattleReference.Prelude use List, ℕ, [], ◌∷◌\n" +
                imports + f"pub value : List ℕ\nvalue = [ {values} ]\n")
    require(len(ids) == len(crates), "entry count mismatch")
    for c, ident in zip(crates, ids):
        require(type(ident) is int and ident > 0, f"{c}: main must take no arguments and return u8")
    return dict(zip(crates, map(Key, ids)))


def top_level(work, crate, name):
    """Find a distinct top-level item in stage0 Named, for explicit scalar exports."""
    require(re.fullmatch(r"[a-z][a-z0-9_]*", crate) and re.fullmatch(r"[a-z][a-z0-9_]*", name),
            "invalid export")
    raw = (work / f"Crate_{crate}").read_text()
    prefix = re.match(r"record \{failures = \[\]; count = ([0-9]+);", raw)
    require(prefix, f"bad named crate {crate}")
    root = prefix[1]
    spelling = "".join(str(ord(c)) + " ∷ " for c in name)
    hits = re.findall(r"record \{id = (\d+); name = " + spelling +
                      r"\[\]; parent = " + root + "; crate = " + root + ";", raw)
    require(len(set(hits)) == 1, f"missing or ambiguous symbol {crate}::{name}")
    return Key(int(hits[0]))
