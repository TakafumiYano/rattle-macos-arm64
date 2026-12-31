#!/usr/bin/env python3
"""Exercise the public verifier. It must never run any candidate in this test."""
from __future__ import annotations

import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compiler"))
from emit import CLANG
from ir import BuildError, require
from prove import audit


def verify(src, binary, *flags, error=None):
    r = subprocess.run([ROOT / "rtmac", "verify", src, binary, *flags],
                       capture_output=True, text=True, timeout=300)
    msg = r.stdout + r.stderr
    if error is None:
        require(r.returncode == 0 and "Verified without executing" in msg, msg[-1000:])
    else:
        require(r.returncode != 0 and error in msg, f"expected {error}: {msg[-1000:]}")
    print("PASS", binary.name, error or "accepted", flush=True)


def mutate(original, path, offset, value, sign=False):
    raw = bytearray(original.read_bytes())
    struct.pack_into("<I", raw, offset, value)
    path.write_bytes(raw)
    path.chmod(0o755)
    if sign:
        # A valid ad-hoc signature must not be enough to pass the theorem.
        subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", path], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", path], check=True)
    return path


def audit_tests():
    # Exercise the gate using a real report. No edits to the installation,
    # proof library or its original reports are needed.
    with tempfile.TemporaryDirectory(prefix="rtmac-audit-") as temp:
        root = Path(temp)
        subprocess.run([ROOT / "rtmac", "prove", "--work", root / "theory"], check=True)
        data = (root / "theory/proof/audit.json").read_bytes()
        result = audit(json.loads(data), "Theorems")
        require(result["proof_assumptions"] == result["holes"] == result["cached_dependencies"] == 0,
                "expected complete theory")
        for case in ("dependency", "reused", "hole", "assumption", "missing", "trusted"):
            report = json.loads(data)
            module = next(m for m in report["modules"] if m["name"] == "RattleReference.Darwin")
            if case == "dependency":
                other = root / "other.antt"
                other.write_bytes(Path(module["file"]).read_bytes() + b"\n")
                module["file"] = str(other)
            elif case == "reused":
                module["reused_declarations"] = 1
            elif case == "hole":
                module["holes"]["goals"] = 1
            elif case == "assumption":
                report["trust"]["assumed"] = ["unproved_lemma"]
            elif case == "missing":
                report["modules"] = [m for m in report["modules"] if m["name"] != "Build.Publication"]
            else:
                report["trust"]["on_trust"] = ["forged"]
            try:
                audit(report, "Theorems")
            except BuildError:
                print("PASS audit", case, "refused", flush=True)
            else:
                raise BuildError("audit accepted altered input: " + case)


def main():
    audit_tests()
    for name in ("answer", "abi"):
        example = ROOT / "examples" / name
        verify(example / "src/main.rt", example / name, "--certificate",
               example / (name + ".proof.antt"))

    example = ROOT / "examples/answer"
    exe, src = example / "answer", example / "src/main.rt"
    with tempfile.TemporaryDirectory(prefix="Rattle 検証 ") as t:
        folder = Path(t)
        # A legitimate re-signed A64 image with a different immediate (8 -> 9).
        # The hint is taken from that image. Only the MIR comparison can reject it.
        data = exe.read_bytes()
        old = struct.pack("<I", 0xd2800109)
        require(data.count(old) == 1, "the example changed, revisit the mutation")
        new = mutate(exe, folder / "changed", data.index(old), 0xd2800129, sign=True)
        verify(src, new, error="proof rejected")
        changed = folder / "changed.rt"
        changed.write_text(src.read_text().replace("through(8)", "through(9)").replace("≡ 42", "≡ 51"))
        verify(changed, exe, error="proof rejected")
        verify(changed, new)
        # A second producer can have a different instruction count. It
        # still needs to establish the same closed-program observation.
        asm, alternate = folder / "other.s", folder / "other"
        asm.write_text(".text\n.globl _main\n.p2align 2\n_main:\n movz x0, #42\n ret\n")
        subprocess.run([*CLANG, asm, "-o", alternate], check=True)
        verify(src, alternate, "--arm-steps", "2")
        verify(changed, alternate, "--arm-steps", "2", error="proof rejected")
        # A wrong certificate is never imported as code.
        forged = folder / "forged.antt"
        forged.write_bytes((example / "answer.proof.antt").read_bytes() + b"\n-- tampered\n")
        verify(src, exe, "--certificate", forged, error="certificate differs")
        # Demonstrate fail-closed behavior on bounds, an invalid header, a
        # trap, an uninitialized read and an actual infinite control flow.
        verify(src, exe, "--mir-steps", "1", error="proof rejected")
        verify(src, exe, "--arm-steps", "1", error="did not reach a valid return")
        # Read the load-command locations instead of hard-coding the
        # offsets from one version of Apple's linker.
        def u32(i):
            return struct.unpack_from("<I", data, i)[0]

        commands = {}
        pos = 32
        for _ in range(u32(16)):
            commands[u32(pos)] = pos
            pos += u32(pos + 4)
        start = u32(224)
        main = commands[0x80000028]
        fixups = u32(commands[0x80000034] + 8)
        for name, offset, op in (
                ("bad-cpu", 4, 0x1000007),
                ("entry-in-metadata", main + 8, 32),
                ("unaligned-entry", main + 8, start + 1),
                ("duplicate-entry", commands[0x1b], 0x80000028),
                ("text-write", 164, 7),
                ("bad-symbol-range", commands[2] + 8, start),
                ("fixup-present", fixups + u32(fixups + 4) + 8, 1),
                ("trap", start, 0xd4200000),
                ("reserved-x18", start, 0xd2800012),
                ("unpreserved-x19", start, 0xd2800013),
                ("unknown-instruction", start, 0xffffffff),
                ("read-above-sp", start, 0xf94003e9),
                ("undefined-x9", start, 0x8b090129),
                ("forever", start, 0x14000000)):
            bad = mutate(exe, folder / name, offset, op)
            verify(src, bad, "--arm-steps", "3000", error="did not reach a valid return")
        # These programs also put 42 in x0. Their extra instructions
        # violate the stack, initialization or return-value discipline.
        for name, extra in (
                ("frame-leak", "sub sp, sp, #16"),
                ("misaligned", "sub sp, sp, #8\n add sp, sp, #8"),
                ("undefined-part", "sub sp, sp, #16\n strb w0, [sp]\n ldr x1, [sp]\n add sp, sp, #16"),
                ("non-byte", "movz x0, #298")):
            test = folder / name
            asm.write_text(".text\n.globl _main\n.p2align 2\n_main:\n movz x0, #42\n " + extra + "\n ret\n")
            subprocess.run([*CLANG, asm, "-o", test], check=True)
            verify(src, test, error="did not reach a valid return")
    print("PASS: valid pairs accepted, mismatches and invalid inputs rejected.")


if __name__ == "__main__":
    main()
