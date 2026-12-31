#!/usr/bin/env python3
"""Cold build with core, then independent replay and negative tests."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compiler"))
from ir import require
from prove import CORE_CONTEXT, statement


def main():
    source = ROOT / "tests/core.rt"
    with tempfile.TemporaryDirectory(prefix="rtmac-core-") as temp:
        t = Path(temp)
        exe, work = t / "wrapped", t / "cold"
        subprocess.run([ROOT / "rtmac", "build", "--with-core", source,
                        "--work", work, "-o", exe, "--check-exit", "42"], check=True)
        summary = json.loads((t / "wrapped.json").read_bytes())
        require(summary["proof"]["statement"] == statement(True)
                and summary["proof"]["core_context_sha256"] == CORE_CONTEXT
                and summary["program"]["direct_exits"] == [42, 42],
                "missing evidence for the core build")

        # Replay does not load the precomputed app, emitted Mach IR or audit.
        (work / "work/src/Whole.antt").unlink()
        (work / "proof/audit.json").unlink()
        args = [ROOT / "rtmac", "verify", "--core-from", work, source, exe]
        subprocess.run([*args, "--certificate", t / "wrapped.proof.antt",
                        "--work", t / "replay"], check=True)
        replay = json.loads((t / "replay/proof/audit.json").read_bytes())
        names = {m["name"] for m in replay["modules"]}
        require("Build.Pinned" in names and "Build.Whole" not in names
                and "Build.Mir18059" not in names,
                "app MIR must be computed inside the checker")

        # Replay all steps from the library .rt files, even if the old
        # derivation and report have disappeared.
        (work / "work/src/StepSyntax100_core.antt").unlink()
        subprocess.run([ROOT / "rtmac", "prove", "--core-from", work,
                        "--work", t / "origin"], check=True)
        origin = json.loads((t / "origin/core/summary.json").read_bytes())
        require(origin["context"] == CORE_CONTEXT and origin["equations"] == 260
                and all(g["cached_dependencies"] == g["holes"] == g["proof_assumptions"] == 0
                        for g in origin["groups"].values()), "incomplete library derivation")

        # The altered file is data in our temporary copy. It must be refused
        # before it can be imported by AnTT, even for a whitespace-only change.
        with (work / "proof/src/Mir0.antt").open("ab") as f:
            f.write(b"\n")
        bad = subprocess.run(args, capture_output=True, text=True)
        require(bad.returncode != 0 and "unrecognized library context" in bad.stderr,
                "modified library passed the context check")
        print("PASS: wrapping arithmetic, independent replay, 260 core equations and context mismatch.")


if __name__ == "__main__":
    main()
