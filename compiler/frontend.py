"""Drive the reference front-end through program_of, audit the inputs and skips."""
from __future__ import annotations

import re
import shutil
import subprocess

from ir import require
from targets import CORE_SKIPS, PLATFORM, digest, mac_source


def compile_inputs(rt, env, project, graph, base, *, full):
    source = project / "input"
    source.mkdir(parents=True, exist_ok=False)
    if full:
        shutil.copytree(rt / "library/core/src", source / "core")
    else:
        (source / "core").mkdir()
        # Primitive, freestanding programs do not import a standard library.
        # Stage0 always expects its first crate to be named core.
        (source / "core/lib.rt").write_bytes(PLATFORM + b"\n")
    lines = ["core input/core/lib.rt"]
    inputs = {}
    files = {}
    seen = set()
    for crate, (path, deps) in graph.items():
        require(re.fullmatch(r"[a-z][a-z0-9_]*", crate) and crate != "core", "invalid crate name")
        require(path.is_file() and path.suffix == ".rt", f"missing .rt source: {path}")
        require(set(deps) <= seen, f"{crate}: dependencies must precede users")
        seen.add(crate)
        data = mac_source(path)
        name = "main.rt" if path.name != "lib.rt" else "lib.rt"
        target = source / crate / name
        target.parent.mkdir()
        target.write_bytes(data)
        files[crate] = data
        inputs[str(path.relative_to(base))] = {"sha256": digest(data)}
        lines.append(" ".join([crate, target.relative_to(project).as_posix(), *deps]))
    (project / "crates").write_text("\n".join(lines) + "\n")
    work = project / "work"
    log = project / "stage0.log"
    cmd = ["bash", str(rt / "reference/stage0/through-mir.sh"), "--unproved", "crates", "unused"]
    with log.open("wb") as f:
        with subprocess.Popen(cmd, env=dict(env, WORK=str(work)), cwd=project,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as process:
            for line in process.stdout:
                f.write(line)
                if not line.startswith(b"skipped "):
                    print("  " + line.decode("utf-8", "replace").rstrip()[:500], flush=True)
            require(process.wait() == 0, f"stage0 failed: {log.read_bytes()[-900:].decode('utf8', 'replace')}")
    for crate, data in files.items():
        pieces = sorted((work / "pieces").glob(crate + ".*"), key=lambda p: int(p.name.rsplit(".", 1)[1]))
        require(pieces and b"".join(p.read_bytes() for p in pieces) == data,
                f"{crate}: bytes submitted to stage0 changed")
        with (work / ("Crate_" + crate)).open("rb") as f:
            require(f.read(90).startswith(b"record {failures = [];"), f"{crate}: name resolution failed")
    skipped = sorted((work / "skipped").read_bytes().splitlines(keepends=True))
    user_skips = [x for x in skipped if not re.match(rb"^skipped \d+ core::", x)]
    require(not user_skips, f"front-end skipped project items: {user_skips[:3]!r}")
    require((len(skipped) == 101 and digest(b"".join(skipped)) == CORE_SKIPS) if full else not skipped,
            "pinned core diagnostics changed, refusing to link")
    require((work / "src/Whole.antt").is_file(), "missing stage0 output")
    print(f"  MIR ready. Skipped project items: 0. Pinned core diagnostics: {len(skipped)}.",
          flush=True)
    return work, inputs, len(skipped)
