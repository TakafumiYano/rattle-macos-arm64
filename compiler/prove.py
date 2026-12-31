"""Create and kernel-check an AnTT proof about the bytes to be published.

AnTT computes both the source run and the instruction trace. This module
serializes data and checks the audit report. It never executes the candidate.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess

from ir import BuildError, require
from targets import digest


THEORY = Path(__file__).resolve().parents[1] / "proof"
MODULES = ("Image", "Storage", "A64", "Access", "Machine", "Execution",
           "Mir", "Refinement", "Compiler", "Reference", "Observation",
           "Operators", "Counting", "Unary", "Bytes", "Bank", "Frame", "Stable",
           "Independence", "File", "Replay", "Publication", "Arguments", "Control", "Theorems")
# Ordered names and SHA-256 digests of stage0's normalized *library* modules.
CORE_ITEMS = 18059
CORE_CONTEXT = "1ac87faeb9618e5ec32dd81fbdbde31b3fd3c1355d86fe3f0292396f334c1b25"
# Module-name/content pairs of the exact reference sources used by
# AnTT, including the macOS overlay. Paths are installation-dependent.
REFERENCE = "4b57f67d1ae2930963ff195fb6234baf5e4dd846c9f074b7e79a859a416e8fbb"
LIBRARY_REFERENCE = "a74333daf268c526457c1dcb4946c5dab41e27103a2d6a8d303e29d0f9294800"
MIR_STEPS = 100000
ARM_STEPS = 1000000
LIMITS = ["--step-limit", "400000000000", "--memory-limit", "24GiB"]


def quote_image(raw):
    """A little-endian packet tree. Odd packet indices go to the right."""
    def tree(packets):
        if not any(packets):
            return "blank"
        if len(packets) == 1:
            return f"(packet 0x{packets[0]:x})"
        return "(split " + tree(packets[::2]) + "\n    " + tree(packets[1::2]) + ")"

    terms = tree([int.from_bytes(raw[i:i + 64], "little") for i in range(0, len(raw), 64)])
    return f"record {{ size = {len(raw)}; contents = {terms} }}"


def quote_list(items):
    return "[ " + ", ".join(str(int(i)) for i in items) + " ]" if items else "[]"


def quote_source(source):
    # Numeric literals only. Never interpolate application text into proof code.
    chunks = [quote_list(source[i:i + 48]) for i in range(0, len(source), 48)]
    return "joined [\n  " + ",\n  ".join(chunks) + " ]"


def quote_octets(raw):
    """Sequential byte literals with zero runs, independent of packet packing."""
    chunks = []
    for part in re.split(b"(\x00{16,})", raw):
        if len(part) >= 16 and not any(part):
            chunks.append(f"zeros {len(part)}")
        else:
            chunks.extend(quote_list(part[k:k + 32]) for k in range(0, len(part), 32))
    return "joined [\n  " + ",\n  ".join(chunks) + " ]"


def grammar():
    names = (THEORY / "syntax.unfold").read_text().split()
    require(names and all(re.fullmatch(r"Rattle\.syntax\.specs\.[\w.]+", s) for s in names),
            "invalid grammar unfolding list")
    return "unfolding " + "\n    ".join(" ".join(names[k:k + 3]) for k in range(0, len(names), 3))


def copy_pinned(origin, dest, names, expected):
    """Only accept the exact, versioned normal forms before invoking AnTT."""
    manifest = []
    for name in names:
        raw = (origin / (name + ".antt")).read_bytes()
        manifest.append(f"{name}:{digest(raw)}\n")
        (dest / (name + ".antt")).write_bytes(raw)
    require(digest("".join(manifest).encode()) == expected,
            "unrecognized library context. Refusing to check against changed core modules")


def import_core(work, src):
    """Only the pinned library may enter this proof project from stage0."""
    roots = sorted(int(p.stem[3:]) for p in (work / "src").glob("Mir[0-9]*.antt")
                   if p.stem[3:].isdigit() and int(p.stem[3:]) < CORE_ITEMS)
    require(len(roots) == 175 and roots[0] == 0, "incorrect library batch boundaries")
    names = ["Crate_core", *("Mir" + str(i) for i in roots)]
    copy_pinned(work / "src", src, names, CORE_CONTEXT)

    def tree(batch):
        if len(batch) == 1:
            return f"(leaf Mir{batch[0]})"
        n = len(batch) // 2
        return f"(cut {batch[n]} {tree(batch[:n])}\n    {tree(batch[n:])})"

    imports = "".join(f"from Build.{n} use value as {n}\n" for n in names)
    (src / "Pinned.antt").write_text(f"""-- Normalized core only. The app is checked from its source bytes.
from Build.Reference use Library, leaf, cut, with_core
{imports}
abbrev pub pinned : Library
pinned = with_core Crate_core {tree(roots)}
""")
    return [*names, "Pinned"]


def project_files(rt, folder, work=None):
    """A new project, independent of the assembler, object files and app MIR."""
    src = folder / "src"
    src.mkdir(parents=True)
    ref = rt / "reference"
    manifest = json.loads((ref / "antt-project.json").read_text())
    mounts = {k: str((ref / v).resolve()) for k, v in manifest["mounts"].items()}
    mounts.update({
        "RattleReference": str(ref),
        "RattleStage0": str(ref / "stage0"),
        "RattleMini": str(rt / "bootstrap/backend"),
        "RattleMiniProof": str(rt / "bootstrap/proof"),
        "Rattle.assembler": str(rt / "build/mounts/assembler"),
        "RattleLemmas": str(rt / "compiler/lemmas"),
        "RattleMachineTests": str(rt / "logic/semantics/machine/tests"),
        "RattleLanguageTests": str(rt / "logic/semantics/language/tests"),
    })
    config = {"name": "Build", "mounts": mounts, "native-extensions": ["nat", "char", "string"]}
    (folder / "antt-project.json").write_text(json.dumps(config, indent=2) + "\n")
    modules = list(MODULES)
    for name in MODULES:
        shutil.copyfile(THEORY / (name + ".antt"), src / (name + ".antt"))
    if work is not None:
        modules.extend(import_core(work, src))
    (src / "Lib.antt").write_text("".join("pub mod " + m + "\n" for m in modules + ["Certificate"]))
    return src


def theory_stamp(src, full):
    """Bind the certificate to the proof text, with no installation paths."""
    names = [*MODULES, *(["Pinned"] if full else [])]
    files = [src / (name + ".antt") for name in names] + [THEORY / "syntax.unfold"]
    records = "".join(f"{p.name}:{digest(p.read_bytes())}\n" for p in files)
    return digest(records.encode())


def hint(folder, host, image, fuel):
    """The normalizer supplies a number, never an admission. A wrong hint fails."""
    path = folder / "src/Certificate.antt"
    path.write_text(f"""from Build.Image use Image, blank, packet, split
from Build.Machine use result, returned
from Prim.Native.Nat use ℕ
from std.Option use Option, some, none
abbrev pub image : Image
image = {image}
abbrev pub status : Option ℕ
status = elim (result image {fuel}) [ returned n ↦ some n | _ ↦ none ]
""")
    p = subprocess.run([host, "nf", "--whole", "--no-cache", *LIMITS,
                        "src/Certificate.antt", "status"], cwd=folder, capture_output=True)
    value = p.stdout.decode("utf-8", "replace").strip()
    require(p.returncode == 0, "AnTT could not evaluate the machine image: " +
            p.stderr.decode("utf-8", "replace")[:450])
    require(re.fullmatch(r"some [0-9]+", value),
            "the A64 model did not reach a valid return (fault, unsupported image or step limit)")
    return int(value.split()[1])


def statement(full):
    return "PreservesIn pinned input image" if full else "Preserves input image"


def certificate(image, raw, source, code, mir_steps, arm_steps, stamp, full=False):
    """The proposal only supplies the image. Both semantic runs are checked by reduction."""
    if full:
        imports = """from Build.Pinned use pinned
from Build.Theorems use PreservesIn, compile_in, source_in_library"""
        compile_name, theorem, lib = "compile_in", "source_in_library", "pinned "
    else:
        imports = "from Build.Theorems use bare, Preserves, compile_bytes, source_to_image"
        compile_name, theorem, lib = "compile_bytes", "source_to_image", ""
    args = f"{lib}input {mir_steps} {arm_steps} (λ _. some image)"
    return f"""-- Generated by rtmac. AnTT checks the proposal, including the linked code.
-- Theory SHA-256 {stamp}
-- Reference SHA-256 {REFERENCE}
from Build.Bytes use zeros, unpack
from Build.Image use Image, blank, packet, split
from Build.Machine use result, returned
from Build.Theorems use Published, SameStatus, publish, same_status
{imports}
from Prim.Native.Nat use ℕ
from RattleStage0 use joined
from std.List use List, [], ◌∷◌
from std.Option use some
from std.Path use refl, ◌≡◌

abbrev pub input : List ℕ
input = {quote_source(source)}

abbrev pub image : Image
image = {image}

abbrev pub octets : List ℕ
octets = {quote_octets(raw)}

pub exact : unpack image ≡ octets
exact = refl

pub accepted : {compile_name} {args} ≡ some image
{grammar()}
accepted = refl

pub correct : {statement(full)}
correct = {theorem} {args} image accepted

pub exit_status : result image {arm_steps} ≡ returned {code}
exit_status = refl

pub agreement : SameStatus correct.compiled {code}
agreement = same_status correct.compiled {arm_steps} {code} exit_status

pub published : Published {lib or "bare "}input octets {code}
published = publish {lib or "bare "}input octets image {code} exact correct agreement
"""


def audit(report, root, full=False, group=None):
    require(report["module"] == "Build." + root and report["verdict"] == "accepted"
            and not report["stopped"] and not report["caught"],
            "invalid or incomplete AnTT verdict")
    modules = report["modules"]
    names = {m["name"] for m in modules}
    local = {n for n in names if n.startswith("Build.")}
    if group is not None:
        required = {"Build." + n for n in group["imports"]}
    else:
        required = {"Build." + n for n in MODULES if n != root}
        if full:
            batches = {n for n in local if re.fullmatch(r"Build\.Mir[0-9]+", n)}
            require(len(batches) == 175, "missing library modules")
            required.update({"Build.Pinned", "Build.Crate_core", *batches})
    require(local == required, "missing or unexpected local proof modules")
    require(len(names) == len(modules), "duplicate modules in AnTT audit")
    used = sorted((m["name"], m["file"]) for m in modules if m["name"] not in local)
    records = "".join(f"{name}:{digest(Path(path).read_bytes())}\n" for name, path in used)
    reference = digest(records.encode())
    require(reference == (LIBRARY_REFERENCE if group is not None else REFERENCE),
            "reference proof dependencies changed, check the pinned checkout and RTMAC_CACHE")
    for m in [*modules, report]:
        require(m["verdict"] == "accepted" and m["elaborated_this_run"]
                and not m["reused_declarations"] and not m["stopped"]
                and m["holes"] == {"goals": 0, "declarations": 0},
                "stale or incomplete dependency in proof")
    require(all(m["kernel_checked"] for m in modules), "dependency not kernel checked")
    for m in modules:
        for d in m["declaration_reports"]:
            require(d["status"] == "admitted" and not d["assumed"] and not d["goal_count"]
                    and not d["clauses_unconfirmed"] and not d["errors"] and not d["depends_on_unadmitted"],
                    "incomplete declaration in " + m["name"])
    decls = {d["name"]: d for d in report["declarations"]}
    if group is not None:
        require(set(decls) == set(group["equations"]), "missing or extra library equations")
    elif root == "Certificate":
        expected = {"input", "image", "octets", "exact", "accepted", "correct", "exit_status",
                    "agreement", "published"}
        require(set(decls) == expected, "incorrect certificate declarations")
    for d in decls.values():
        require(d["kernel_checked"] and d["status"] == "admitted" and not d["assumed"]
                and not d["reused"] and not d["clauses_unconfirmed"] and not d["errors"]
                and not d["goals"] and not d["depends_on_holes"] and not d["depends_on_unadmitted"],
                "unverified declaration " + d["name"])
    trust = report["trust"]
    require(not trust["assumed"] and not trust["on_trust"] and not trust["on_trust_elsewhere"]
            and not trust["cached_with_natives"] and not trust["native_warnings"]
            and set(trust["native_extensions"]) <= {"nat", "char", "string"},
            "unexpected proof assumptions or trusted cache entries")
    return {
        "proof_assumptions": len(trust["assumed"]),
        "trust_clean": trust["clean"],
        "kernel_build": report["antt"]["kernel_build"],
        "reference_sha256": reference,
        "native_extensions": trust["native_extensions"],
        "dependencies_checked_from_source": len(modules),
        "holes": 0,
        "cached_dependencies": 0,
    }


def check(host, folder, root, full=False, group=None):
    opts = ["--no-advice", "--process-memory", "7GiB"] if group is not None else []
    label = root if group is not None else "audit"
    p = subprocess.run([host, "report", "--no-cache", *opts, *LIMITS, f"src/{root}.antt"],
                       cwd=folder, capture_output=True)
    (folder / f"{label}.json").write_bytes(p.stdout)
    (folder / f"{label}.stderr").write_bytes(p.stderr)
    try:
        report = json.loads(p.stdout)
        if report.get("verdict") != "accepted" or p.returncode:
            failed = [d["name"] for d in report.get("declarations", [])
                      if d.get("status") != "admitted"]
            failed += [d["name"] for d in report.get("modules", [])
                       if d.get("verdict") != "accepted"]
            raise BuildError("proof rejected by AnTT (" + ", ".join(failed[:6] or ["dependency"]) +
                             f"). Use --work to inspect {folder.name}/{label}.json. No output published.")
        return audit(report, root, full, group)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise BuildError("missing or malformed AnTT report: " + str(exc) + " " +
                         p.stderr.decode("utf-8", "replace")[:400]) from exc


def prove_theorems(rt, host, folder):
    project_files(rt, folder)
    info = check(host, folder, "Theorems")
    print("Checked source_to_file, source_to_image, source_in_library, compiler_correct,")
    print("validation_sound, result independence, termination, file replay, storage,")
    print("frames, argument passing, branches, integer operations and division guards.")
    print(f"  {info['dependencies_checked_from_source']} dependencies checked without cache, "
          "no holes or assumed declarations.")
    return info


def prove(rt, host, folder, source, raw, *, work=None, expected=None,
          mir_steps=MIR_STEPS, arm_steps=ARM_STEPS, supplied=None):
    """Recreate all inputs from raw files. A supplied proof is only compared as data."""
    require(0 < mir_steps <= 2**31 and 0 < arm_steps <= 2**31, "invalid proof step budget")
    src = project_files(rt, folder, work)
    image = quote_image(raw)
    code = expected if expected is not None else hint(folder, host, image, arm_steps)
    require(0 <= code <= 255, "not a byte return")
    full = work is not None
    stamp = theory_stamp(src, full)
    body = certificate(image, raw, source, code, mir_steps, arm_steps, stamp, full).encode("utf-8")
    if supplied is not None:
        require(supplied == body, "certificate differs from the source, image, budget or proof version being checked")
    (src / "Certificate.antt").write_bytes(body)
    info = check(host, folder, "Certificate", full)
    require(theory_stamp(src, full) == stamp and (src / "Certificate.antt").read_bytes() == body,
            "proof inputs changed during verification")
    info.update(theory_sha256=stamp, publication="Build.Certificate.published",
                theorem="Build.Certificate.correct", observation="Build.Certificate.agreement",
                file_equality="Build.Certificate.exact",
                statement=statement(full), source_sha256=digest(source), exit_status=code,
                mir_steps=mir_steps, arm_steps=arm_steps, certificate_sha256=digest(body),
                image_sha256=digest(raw), core="pinned" if full else "freestanding")
    if full:
        info["core_context_sha256"] = CORE_CONTEXT
    print(f"  Proved {info['statement']}, exit {code}, "
          f"{info['dependencies_checked_from_source']} dependencies, no cache.", flush=True)
    return body, info
