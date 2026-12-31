#!/usr/bin/env python3
"""Build and run the examples, check source changes and reject bad inputs."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compiler"))
from emit import apple_check, direct
from ir import BuildError, parse, require


def run_build(source, dest, expect=None, reject=None, no_ack=False):
    args = [ROOT / "rtmac", "build", "--freestanding", source, "-o", dest]
    if not no_ack:
        args.append("--unproved")
    if expect is not None:
        args += ["--check-exit", str(expect)]
    p = subprocess.run(args, text=True, capture_output=True)
    if reject is not None:
        require(p.returncode != 0 and reject in (p.stdout + p.stderr),
                f"unexpected failure behavior: {p.stdout[-500:]} {p.stderr[-500:]}")
        return
    require(p.returncode == 0, f"build failed: {p.stdout[-500:]} {p.stderr[-500:]}")
    require(apple_check(dest)["cpu"] == "arm64", "wrong output CPU")
    direct(dest, expect, 1)


def compiler_checks():
    for bad in ("some bad", "(some bad ∷ []) )", "some 0 ∷ none", "foo @ ∷ []", "1 ∷ [] ∷"):
        try:
            parse(bad)
        except BuildError:
            continue
        raise BuildError("invalid IR accepted")
    with tempfile.TemporaryDirectory(prefix="Rattle 試験 ") as td:
        out = Path(td)
        src = ROOT / "examples/answer/src/main.rt"
        dest = out / "answer"
        run_build(src, dest, expect=42)
        before = (out / "answer.s").read_text()
        altered = out / "altered.rt"
        altered.write_text(src.read_text().replace("through(8)", "through(9)").replace("≡ 42", "≡ 51"))
        run_build(altered, dest, expect=51)
        after = (out / "answer.s").read_text()
        diff = [(a, b) for a, b in zip(before.splitlines(), after.splitlines()) if a != b]
        require(len(diff) == 1 and before.replace(*diff[0], 1) == after, "unexpected instruction change")
        run_build(ROOT / "examples/abi/src/main.rt", out / "abi", expect=117)
        failed = out / "refused"
        run_build(ROOT / "tests/rejected.rt", failed, reject="cannot lower MIR")
        require(not failed.exists(), "unsupported program generated an executable")
        run_build(src, failed, no_ack=True, reject="--unproved")
        altered.write_text(src.read_text().replace("aarch64-macos", "x86_64-linux"))
        run_build(altered, failed, reject="aarch64-macos")
        require(not failed.exists(), "invalid source generated an executable")
        trio = [dest, out / "answer.s", out / "answer.json"]
        good = [f.read_bytes() for f in trio]
        run_build(src, dest, expect=41, reject="expected silent status 41")
        require([f.read_bytes() for f in trio] == good, "bad self-test replaced a working artifact")
        return {"sample": 42, "changed": 51, "diff": diff[0], "abi": 117,
                "float_refused": True, "bad_target_refused": True, "no_ack_refused": True,
                "failed_test_preserved_binary": True}


if __name__ == "__main__":
    print(json.dumps(compiler_checks(), indent=2, sort_keys=True))
