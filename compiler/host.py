"""Create a versioned, private stage0 tree. Never patch the user's checkout."""
from __future__ import annotations

import fcntl
import hashlib
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile

from ir import BuildError, require
from targets import PIN, digest

ROOT = Path(__file__).resolve().parents[1]
CACHE = Path(os.environ.get("RTMAC_CACHE", ROOT / ".cache")).resolve()
FOLDERS = ("antt/lib", "antt/port", "antt/third_party", "rattle/antt", "rattle/bazel", "rattle/bootstrap", "rattle/logic", "rattle/reference",
           "rattle/compiler", "rattle/library", "rattle/third_party", "x86-model")


def check_host():
    require(platform.system() == "Darwin" and platform.machine() == "arm64",
            "Use an Apple Silicon Mac and a native arm64 Python (3.9+).")
    require(sys.version_info >= (3, 9), "Python >= 3.9 required")
    require(os.sysconf("SC_PAGESIZE") == 16384, "this port targets 16 KiB macOS pages")


def environment():
    check_host()
    installed = ROOT / ".toolchain"
    default_repo = installed / "rattle"
    default_host = installed / "antt"
    repo = Path(os.environ.get("RATTLE_DIST", default_repo)).expanduser().resolve()
    host = Path(os.environ.get("RTMAC_ANTT", default_host)).expanduser().resolve()
    require(host.is_file() and os.access(host, os.X_OK), "set RTMAC_ANTT or run tools/setup.sh")
    require("arm64" in subprocess.check_output(["/usr/bin/lipo", "-archs", host], text=True).split(),
            "RTMAC_ANTT has no arm64 slice")
    default_gnu = installed / "gnu/bin"
    gnu = os.environ.get("RTMAC_GNU", str(default_gnu) if default_gnu.is_dir() else "")
    env = os.environ.copy()
    for k in ("SKIPPED", "UNCOMPILED", "MAX_TYPE_DEPTH", "SEARCH_DEPTH", "MAX_MACRO_DEPTH",
              "TIME", "room", "BASH_ENV", "CDPATH", "ENV", "WORK"):
        env.pop(k, None)
    env.update(PATH=(gnu + ":" if gnu else "") + env.get("PATH", "/usr/bin:/bin"),
               LC_ALL="C", SOURCE_BYTES="24000", JOBS=str(int(env.get("RTMAC_JOBS", "2"))),
               JOB_MEMORY="3", RTMAC_LOCK=str(CACHE / "worker.lock"), RTMAC_HOST=str(host),
               PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    require(int(env["JOBS"]) in (1, 2, 3, 4), "RTMAC_JOBS must be 1 to 4")
    for cmd in ("bash", "awk", "find", "xargs", "sed", "grep", "realpath", "od", "sort", "cut"):
        found = shutil.which(cmd, path=env["PATH"])
        require(found, "missing GNU tool " + cmd)
        ver = subprocess.run([found, "--version"], env=env, capture_output=True)
        require(ver.returncode == 0 and b"GNU" in ver.stdout, f"GNU {cmd} required, see README")
    CACHE.mkdir(exist_ok=True, parents=True)
    script = ("#!/bin/sh\nexec " + shlex.quote(sys.executable) + " -B " +
              shlex.quote(str(ROOT / "compiler/worker.py")) + ' "$@"\n')
    runner = CACHE / ("antt-" + digest(script.encode())[:16])
    if not runner.is_file() or runner.read_text() != script:
        with tempfile.NamedTemporaryFile(mode="w", dir=CACHE, delete=False) as temp:
            temp.write(script)
        Path(temp.name).chmod(0o700)
        os.replace(temp.name, runner)
    env["ANTT"] = str(runner)
    return repo, host, env


def unpack(repo, destination):
    # Read immutable Git trees rather than files in a possibly dirty checkout.
    require(repo.is_dir(), "set RATTLE_DIST to the pinned Git checkout or run tools/setup.sh")
    for directory in FOLDERS:
        with subprocess.Popen(["/usr/bin/git", "-C", repo, "archive", "--format=tar",
                               "--prefix=" + directory + "/", PIN + ":" + directory],
                              stdout=subprocess.PIPE) as proc:
            status = subprocess.run(["/usr/bin/tar", "-x", "-f", "-", "-C", destination],
                                    stdin=proc.stdout)
            proc.stdout.close()
            require(proc.wait() == status.returncode == 0, f"unable to stage {directory} from {PIN}")


def replace(path, old, new):
    s = path.read_text()
    require(s.count(old) == 1, f"pinned source mismatch at {path.name}")
    path.write_text(s.replace(old, new))


def overlay(rt):
    ref = rt / "reference"
    backend = rt / "bootstrap/backend"
    for parent in (ref, rt / "bootstrap"):
        replace(parent / "mounts/generate.sh", "#!/bin/bash\n", "#!/usr/bin/env bash\n")
    shutil.copyfile(ROOT / "antt/Darwin.antt", ref / "src/Darwin.antt")
    shutil.copyfile(ROOT / "antt/Mach.antt", backend / "src/Mach.antt")
    for p, mod in ((ref, "Darwin"), (backend, "Mach")):
        with (p / "src/Lib.antt").open("a") as f:
            f.write(f"pub mod {mod}\n")
    for name in ("stage0/src/Lib.antt", "src/Program/Linking.antt",
                 "src/Program/Definitions.antt", "src/Encoding/Constants.antt"):
        p = ref / name
        replace(p, "from RattleLanguage.Target use x86_64",
                "from RattleReference.Darwin use apple_arm64")
        p.write_text(p.read_text().replace("x86_64", "apple_arm64"))
    # Run the reference steps through Whole. The separate x64 theorem
    # applies only to the upstream encoder/linker and is not claimed here.
    script = (ref / "stage0/stage0.sh").read_text()
    pre = script[:script.index("# The backend's proof")]
    body = script[script.index('# Writes "104'):script.index('"$here/../../bootstrap/assemble.sh" made')]
    script = pre + body
    for line in ('"$here/../mounts/generate.sh" --check', '"$here/../../bootstrap/mounts/generate.sh"'):
        require(line in script, "mount preparation changed upstream")
        script = script.replace(line + "\n", "")  # once per version, below
    (ref / "stage0/through-mir.sh").write_text(script)


def prepared(repo, host, env):
    """Use a fresh target overlay for each change to the host or AnTT modules."""
    stamp = hashlib.sha256(PIN.encode())
    for p in (Path(__file__), ROOT / "antt/Darwin.antt", ROOT / "antt/Mach.antt", host):
        stamp.update(p.read_bytes())
    directory = CACHE / ("dist-" + stamp.hexdigest()[:20])
    require(not set('|&"\\\n') & set(str(directory)), "RTMAC_CACHE path is not supported by stage0")
    with (CACHE / "prepare.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not (directory / "ready").is_file():
            print("Preparing the pinned Rattle reference sources and arm64 modules...", flush=True)
            with tempfile.TemporaryDirectory(dir=CACHE, prefix="prepare-") as tmp:
                stage = Path(tmp) / "source"
                stage.mkdir()
                unpack(repo, stage)
                rt = stage / "rattle"
                overlay(rt)
                for tree in (rt / "library/core/src", stage / "antt/lib"):
                    broken = [str(p) for p in tree.rglob("*") if p.is_symlink() and not p.exists()]
                    require(not broken, f"missing compiler dependencies: {broken[:3]}")
                for cmd in (["bash", "reference/mounts/generate.sh", "--check"],
                            ["bash", "bootstrap/mounts/generate.sh"]):
                    subprocess.run(cmd, cwd=rt, env=env, check=True)
                subprocess.run([str(host), "check", "-j", "2", "--step-limit", "400000000000",
                                "bootstrap/backend/src/Mach.antt"], cwd=rt, env=env, check=True,
                               stderr=subprocess.STDOUT)
                (stage / "ready").write_text(PIN + "\n")
                os.rename(stage, directory)
    return directory / "rattle"
