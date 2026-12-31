"""Independent stage-by-stage replay for the pinned standard library.

The ordinary per-file theorem takes a library as a parameter. This check
also relates the pinned values of that parameter to the 394 library sources.
It imports only hash-pinned normal forms. All right-hand sides of equations
are recomputed here from source files or the preceding normal forms.
"""
from __future__ import annotations

import json
import re

from ir import require
from prove import CORE_CONTEXT, CORE_ITEMS, check, copy_pinned, grammar, project_files, quote_source
from targets import PIN, digest

CORE_FILES = "70d39efb58445faed300fda07e41774333241775ecf999496df59ff3ecb67506"
INTERMEDIATES = "e3cb038c5ba354b44524c12c615afb4eed7f6ef850fe46e18cdffa5112de4133"
PARSED = [f"Syntax{i}_core" for i in range(100, 160)]
PARTS = [f"Part{i}_core" for i in range(1, 24)]
IMPORTED = "Imported_core"
NAMES = "Crate_core"


def source_batches(rt):
    base = rt / "library/core/src"
    sources = sorted(base.rglob("*.rt"), key=lambda f: f.relative_to(base).as_posix().encode())
    manifest, batches = [], []
    size = 0
    for path in sources:
        rel = path.relative_to(base)
        data = path.read_bytes()
        manifest.append(f"{rel.as_posix()}:{digest(data)}\n")
        names = () if rel.as_posix() == "lib.rt" else rel.with_suffix("").parts
        require(all(re.fullmatch(r"[a-zA-Z_0-9]+", x) for x in names), "invalid core module path")
        if not batches or size >= 30000:
            batches.append([])
            size = 0
        module = " ∷ ".join([*(f'text "{x}"' for x in names), "[]"])
        batches[-1].append(f"({module}, {quote_source(data)})")
        size += len(data)
    require(len(batches) == len(PARSED) and len(sources) == 394
            and digest("".join(manifest).encode()) == CORE_FILES, "changed core sources")
    return batches


def inputs(names):
    return "".join(f"from Build.{n} use value as {n}\n" for n in names)


def group(src, label, dependencies, imports, expressions):
    """Require one equality per saved result, including all failure and skip lists."""
    lines = [inputs(dependencies), imports, "from std.Path use refl, ◌≡◌\n"]
    names = []
    for name, expr in expressions:
        decl = "equal_" + name
        names.append(decl)
        lines.extend([f"pub {decl} : {name} ≡ {expr}", grammar(), f"{decl} = refl\n"])
    (src / (label + ".antt")).write_text("\n".join(lines))
    return {"imports": dependencies, "equations": names}


def prepare(rt, folder, retained):
    # The MIR and resolved core are taken from the exact context used for
    # the app. Stage0's Step*, Seen*, Whole and application are never read.
    src = project_files(rt, folder, retained / "proof")
    intermediate = [*PARSED, *PARTS, IMPORTED]
    copy_pinned(retained / "work/src", src, intermediate, INTERMEDIATES)
    batches = source_batches(rt)
    groups = {}

    # Keep large byte literals in separate modules, so that each parse
    # can be checked without retaining other files' syntax on the stack.
    raw = []
    for i, batch in enumerate(batches, 100):
        name = "Source" + str(i)
        raw.append(name)
        (src / (name + ".antt")).write_text(
            "from RattleReference.Prelude use text\n"
            "from RattleStage0 use Parsed, joined, parse_pieces\n"
            "from std.List use [], ◌∷◌\n"
            "abbrev pub value : Parsed\n"
            "value = parse_pieces [\n    " + ",\n    ".join(batch) + " ]\n")
    groups["CheckSyntax"] = group(src, "CheckSyntax", [*PARSED, *raw], "", zip(PARSED, raw))

    # Exactly the reference frontend operations and default limits. Parts
    # are indexed by declaration count, not by the number of input files.
    initial = """from Rattle.limits.specs.TheConstants use
    DEFAULT_TYPE_DEPTH, DEFAULT_SEARCH_DEPTH, DEFAULT_MACRO_DEPTH
from RattleReference.Names.Items use no_items"""
    prior = ("(no_items (record { max_type_depth = DEFAULT_TYPE_DEPTH }) "
             "(record { search_depth = DEFAULT_SEARCH_DEPTH; max_macro_depth = DEFAULT_MACRO_DEPTH }))")
    crate = (prior + ' (record { name = text "core"; dependencies = []; files = [] }) '
             + "(files_of [ " + ", ".join(PARSED) + " ])")
    naming = initial + """
from RattleReference.Prelude use text
from std.List use [], ◌∷◌
"""
    groups["CheckParts"] = group(
        src, "CheckParts", PARSED + PARTS, naming + "from RattleStage0 use read_part, files_of",
        [(part, f"read_part 600 {crate} (" + " ∷ ".join(PARTS[:i] + ["[]"]) + ")")
         for i, part in enumerate(PARTS)])
    groups["CheckImports"] = group(
        src, "CheckImports", intermediate, naming + "from RattleStage0 use import_crate, files_of",
        [(IMPORTED, f"import_crate {crate} [ " + ", ".join(PARTS) + " ]")])
    groups["CheckNames"] = group(
        src, "CheckNames", [IMPORTED, NAMES], initial + "\nfrom RattleStage0 use finish_crate",
        [(NAMES, f"finish_crate {prior} {IMPORTED}")])

    # Adjacent intervals tile all of [0, CORE_ITEMS). These are precisely
    # the cut points in Build.Pinned, independent of all application items.
    starts = sorted(int(f.stem[3:]) for f in src.glob("Mir[0-9]*.antt"))
    require(len(starts) == 175 and starts[0] == 0 and starts[-1] < CORE_ITEMS, "bad intervals")
    context = f"(items_of (then_named (λ _. no_item) {NAMES}) {NAMES})"
    groups["CheckMir"] = group(
        src, "CheckMir", [NAMES, *("Mir" + str(i) for i in starts)],
        "from RattleReference.Names.Items use no_item\n"
        "from RattleStage0 use items_of, then_named, translate_batch",
        [(f"Mir{lo}", f"translate_batch {context} {lo} {hi}")
         for lo, hi in zip(starts, [*starts[1:], CORE_ITEMS])])

    with (src / "Lib.antt").open("a") as stream:
        for name in [*intermediate, *raw, *groups]:
            stream.write("pub mod " + name + "\n")
    return groups


def check_library(rt, host, folder, retained):
    groups = prepare(rt, folder, retained)
    results = {}
    for label, spec in groups.items():
        n = len(spec["equations"])
        print(f"  {label}: checking {n} equation(s)...", flush=True)
        result = check(host, folder, label, group=spec)
        results[label] = dict(result, equations=n)
    total = sum(r["equations"] for r in results.values())
    require(total == 260, "incorrect number of core equations")
    summary = dict(pin=PIN, sources=CORE_FILES, intermediates=INTERMEDIATES,
                   context=CORE_CONTEXT, equations=total, groups=results)
    (folder / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(f"  Verified {total} core equations from 394 source files, no cache.")
