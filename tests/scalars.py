#!/usr/bin/env python3
"""Differential ARM64 tests with inputs supplied at runtime through the C ABI."""
from __future__ import annotations

import argparse
import ctypes as C
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "compiler"))
from host import environment
from ir import closure, require, top_level
from emit import CLANG, emit

cli = argparse.ArgumentParser()
cli.add_argument("--save", type=Path)
options = cli.parse_args()
_, _, env = environment()
os.environ.update({k: env[k] for k in ("RTMAC_LOCK", "RTMAC_HOST", "PYTHONUTF8")})

with tempfile.TemporaryDirectory(prefix="rtmac-scalars-") as temp:
    td = Path(temp)
    project = td / "work"
    subprocess.run([root / "rtmac", "build", "--verified", "--freestanding",
                    root / "tests/scalars.rt", "--work", project, "-o", td / "sample",
                    "--check-exit", "118"], check=True)
    work = project / "work"
    exports = {name: top_level(work, "app", name) for name in ("mixed", "quotient", "residue")}
    parts = closure(work, env["ANTT"], exports.values())
    obj = td / "math.o"
    emit(parts, obj, exports=exports)
    lib = td / "math.dylib"
    subprocess.run([*CLANG, "-dynamiclib", obj, "-o", lib], check=True)
    dylib = C.CDLL(str(lib))
    mixed = dylib.mixed
    mixed.restype = C.c_uint64
    mixed.argtypes = [C.c_uint32, C.c_uint32, C.c_uint8, C.c_uint16, C.c_bool]
    quotient = dylib.quotient
    residue = dylib.residue
    for f in (quotient, residue):
        f.argtypes = [C.c_int32, C.c_int32]
        f.restype = C.c_int32

    seed = 164031
    rng = random.Random(seed)
    limit = 2**31
    unsigned = [0, 1, 2, 255, 256, 65535, 65536, limit - 1, limit, 2*limit - 1]
    signed = [-limit, -limit + 1, -255, -2, -1, 0, 1, 2, 255, limit - 1]
    ucount = scount = 0

    def utest(a, b, n, low, flag):
        product = a * b
        shifted = (a << (n % 32)) if flag else (b >> (n % 32))
        q, r = divmod(product, b + 1)
        expected = shifted ^ q ^ r ^ low
        actual = mixed(a, b, n, low, flag)
        require(actual == expected, f"mixed mismatch {(a, b, n, low, flag)}: {actual}/{expected}")

    def stest(a, b):
        if b == 0 or (a == -limit and b == -1):
            q, r = 0, 0
        else:
            q = (abs(a) // abs(b)) * (-1 if (a < 0) != (b < 0) else 1)
            r = a - b*q
        got = (quotient(a, b), residue(a, b))
        require(got == (q, r), f"signed mismatch {(a, b)}: {got}/{(q, r)}")

    for a in unsigned:
        for b in unsigned:
            for n in (0, 1, 31, 32, 63, 127, 255):
                for low in (0, 65535):
                    for flag in (False, True):
                        utest(a, b, n, low, flag)
                        ucount += 1
    for a in signed:
        for b in signed:
            stest(a, b)
            scount += 1
    for _ in range(50000):
        utest(rng.getrandbits(32), rng.getrandbits(32), rng.getrandbits(8),
              rng.getrandbits(16), bool(rng.getrandbits(1)))
        stest(rng.randrange(-limit, limit), rng.randrange(-limit, limit))
        ucount += 1
        scount += 1
    report = {"seed": seed, "mixed_inputs": ucount, "signed_inputs": scount,
              "native_calls": ucount + 2 * scount, "mismatches": 0}
    if options.save:
        options.save.write_text(json.dumps(report, indent=2) + "\n")
    print("PASS", report)
