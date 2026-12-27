#!/usr/bin/env python3
"""Axiom-footprint driver for the ten-proofs-style trust artifact.

Two jobs, one extraction path (so the manifest and the CI gate can NEVER
disagree):

  emit   -> writes verification/formalization.yaml (the audit manifest):
            per-headline-claim `#print axioms` output + file/line + sorry_count,
            plus the aggregate integrity block (UNION of axioms = pinned
            footprint, total theorem+lemma count, global sorry_count).

  gate   -> the Comparator-style axiom-footprint GATE (the 80%-of-the-value
            piece that MUST land + pass even if lean4export/nanoda do not
            wire up). Mechanically enforces, over EVERY headline decl:
              * the decl exists,
              * `#print axioms` is a SUBSET of the pinned footprint
                {propext, Classical.choice, Quot.sound},
              * zero sorry/admit/native_decide/axiom in the Lean development.
            Exits nonzero on ANY sorry, extra axiom, or missing decl.

Both run `#print axioms` in the REAL Lean environment via `lake env lean`, so
this binds to the built kernel state, not to prose. Python-for-tooling per the
repo rule; shells out only to lake/lean.

SCOPE (read this before trusting the assurance it prints): this gate is
PythExpandVerify-HEADLINE-scoped — it audits the Paper-C headline claims (+ their
refuter witnesses) that live in PythExpandVerify's import closure, and it drives
the formalization.yaml manifest. It is NOT the whole-tree trust base. The
WHOLE-TREE, bypass-immune authority — every declaration across ALL
verification/*.lean (the sibling proof modules Union7/Union8/C1C3C4Outcome/
RoutingSoundness/RpcBoundary/C2TypeRepr/C8HostInterop/EffectOrder/
InternalConsistency/JsWasmMirror + the generated *Data modules + Main), asserted
from the kernel via `Lean.collectAxioms` — is `comparator/whole_tree_axiom_gate.py`
(the `axiomgate` exe, verification/AxiomGate.lean). The `scan_escape_hatches`
regex below is now only defense-in-depth: the kernel-level whole-tree gate, not a
grep, is what actually guarantees the trust base (a grep cannot see `private
axiom`, `@[simp] axiom`, tab-`axiom`, term-level `sorryAx`, `ofReduceBool`, or
`unsafe`/`partial` reliably; the whole-tree gate does, because it reads the
environment).

Usage (from verification/):
    python comparator/axiom_footprint.py gate      # CI gate (exit nonzero on violation)
    python comparator/axiom_footprint.py emit       # (re)write formalization.yaml
    python comparator/axiom_footprint.py emit --no-build   # skip the fresh lake build
    python comparator/axiom_footprint.py check --no-build  # in-sync check: regenerate to a
                                                           # temp file and diff against the
                                                           # committed manifest (exit 1 on drift;
                                                           # never touches formalization.yaml)

LEDGER COVERAGE (#589): the ledger is generated over EVERY module of the lakefile's `defaultTargets`
(each `[[lean_lib]]` there, and each `[[lean_exe]]`'s root), not a hard-coded PythExpandVerify: one
`modules:` row per target (file, theorem/lemma count, sorry count, headline-claim count), and every
headline claim names its own `module:`/`file:` (headline_claims.py `module`, default PythExpandVerify).
`ledger_problems` is the completeness authority: a default target with no ledger row, a ledger row that
is not a default target, or a claim whose module is not a default-target library is RED, in `check`
and in `gate` (both read the committed manifest).
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERIF = HERE.parent                       # verification/
LEAN_FILE = VERIF / "PythExpandVerify.lean"
MANIFEST = VERIF / "formalization.yaml"
LAKEFILE = VERIF / "lakefile.toml"
MODULE = "PythExpandVerify"               # the DEFAULT module of a headline claim (headline_claims.py `module`)

sys.path.insert(0, str(HERE))
from headline_claims import HEADLINE, PINNED_AXIOMS  # noqa: E402
from lean_lex import code_lines, paired_controls, scan_files  # noqa: E402  (the ONE comment/string-aware Lean view)
from whole_tree_axiom_gate import INFRA_MODULES  # noqa: E402  (the whole-tree gate's exclusion set, one authority)

DECL_RE = re.compile(r"^\s*(theorem|lemma|def|abbrev|structure|inductive)\s+([A-Za-z_][A-Za-z0-9_']*)")
# `decide +native` is Lean 4.31's spelling of native_decide; `sorryAx` is the term a `sorry` elaborates to.
ESCAPE_RE = re.compile(r"\bsorry\b|\badmit\b|^\s*axiom\s|native_decide|decide\s*\+\s*native|\bsorryAx\b")
AXIOM_LINE_RE = re.compile(r"^'([A-Za-z_][A-Za-z0-9_'.]*)' (?:depends on axioms: \[(.*)\]|does not depend on any axioms)")


# ---------------------------------------------------------------- the lakefile's default targets (#589)
def lake_default_modules(text: str | None = None) -> list[dict]:
    """One row per `defaultTargets` entry of verification/lakefile.toml, in lakefile order:
    {target, kind (lean_lib | lean_exe), module, file}. A lean_lib's modules are its `roots` (default: its
    name); a lean_exe's is its `root` (default: its name). A default target that is neither a lib nor an exe,
    or that names a module with no source file, raises ValueError (fail closed: it would escape the ledger)."""
    data = tomllib.loads(text if text is not None else LAKEFILE.read_text(encoding="utf-8"))
    libs = {lib["name"]: lib for lib in data.get("lean_lib", [])}
    exes = {exe["name"]: exe for exe in data.get("lean_exe", [])}
    targets = data.get("defaultTargets")
    if not isinstance(targets, list) or not targets:
        raise ValueError("lakefile.toml has no defaultTargets list")
    rows = []
    for t in targets:
        if t in libs:
            kind, mods = "lean_lib", list(libs[t].get("roots") or [t])
        elif t in exes:
            kind, mods = "lean_exe", [exes[t].get("root") or t]
        else:
            raise ValueError(f"lakefile.toml defaultTargets names {t!r}, which is no [[lean_lib]] or [[lean_exe]]")
        for m in mods:
            rel = Path(*m.split(".")).with_suffix(".lean")
            if not (VERIF / rel).is_file():
                raise ValueError(f"default target {t!r} module {m!r} has no source verification/{rel.as_posix()}")
            rows.append({"target": t, "kind": kind, "module": m, "file": f"verification/{rel.as_posix()}"})
    return rows


def claim_module(h: dict) -> str:
    return h.get("module") or MODULE


def _module_path(module: str) -> Path:
    return VERIF / Path(*module.split(".")).with_suffix(".lean")


def ledger_problems(ledger_text: str, lake_rows: list[dict], claims=None) -> list[str]:
    """The ledger-completeness authority (#589): [] iff the ledger's `modules:` rows are exactly the
    lakefile default targets' modules (no missing row, no extra row, no duplicate) and every headline claim
    (`declaration:` + `module:` in the ledger, and every entry of `claims`) names a default-target library
    module. Reads the ledger's own text, so it judges the COMMITTED manifest, not a regeneration of it."""
    want = {(r["target"], r["module"]) for r in lake_rows}
    libs = {r["module"] for r in lake_rows if r["kind"] == "lean_lib"}
    got, cur, claim_mods, section = [], {}, [], None
    for line in ledger_text.splitlines():
        if line and not line.startswith((" ", "#")):
            section = line.split(":", 1)[0]
        m = re.match(r"^  - (target|name): (.*)$", line)
        if section == "modules" and m and m.group(1) == "target":
            cur = {"target": m.group(2).strip()}
            got.append(cur)
        elif section == "modules" and (mm := re.match(r"^    module: (\S+)", line)):
            cur["module"] = mm.group(1)
        elif section == "headline_claims" and (mm := re.match(r"^    module: (\S+)", line)):
            claim_mods.append(mm.group(1))
    problems = []
    if not any(line.startswith("modules:") for line in ledger_text.splitlines()):
        problems.append("the ledger has no `modules:` section (it predates #589: regenerate with `emit`)")
    pairs = [(g.get("target"), g.get("module")) for g in got]
    for t, m in sorted(want - set(pairs)):
        problems.append(f"lakefile default target `{t}` (module {m}) has NO ledger row -- it escapes the ledger")
    for t, m in sorted(set(pairs) - want):
        problems.append(f"ledger row `{t}` (module {m}) is not a lakefile default target -- stale row")
    for p in sorted({p for p in pairs if pairs.count(p) > 1}):
        problems.append(f"ledger row `{p[0]}` (module {p[1]}) appears {pairs.count(p)} times")
    for m in sorted(set(claim_mods) | {claim_module(h) for h in (claims or [])}):
        if m not in libs:
            problems.append(f"headline claim module `{m}` is not a lakefile default-target library")
    return problems


def _code_lines(path):
    """The source's lines with every comment and string/char-literal content blanked (lean_lex.code_lines:
    numbered on `\n`, as Lean numbers them). A word in a doc comment is not a declaration, a `sorry` or a `native_decide`."""
    return code_lines(path.read_text(encoding="utf-8"))


def resolve_decls(path: Path = LEAN_FILE):
    """Map every decl NAME -> (line, kind) from the live source (first defn site; comments excluded)."""
    loc = {}
    for i, line in enumerate(_code_lines(path), 1):
        m = DECL_RE.match(line)
        if m and m.group(2) not in loc:
            loc[m.group(2)] = (i, m.group(1))
    return loc


def count_theorems_lemmas(path: Path = LEAN_FILE):
    return sum(1 for ln in _code_lines(path) if re.match(r"^\s*(theorem|lemma)\s", ln))


def scan_escape_hatches():
    """Return list of (file, lineno, text) for any sorry/admit/axiom/native_decide written as CODE in a
    `verification/*.lean` (every module, gate infrastructure included).

    Scans EVERY `verification/*.lean` (not just PythExpandVerify.lean) -- the fable F-6 fix: a sorry hidden
    in a sibling `.lean` (e.g. a generated *Data.lean or a future module) must not slip past the trust-base
    audit. Each file is read through `lean_lex.code_only`: `--` line comments, NESTED `/- -/` block comments
    (`/--` doc and `/-!` module docs included) and string/char-literal content are blanked first, so prose
    that discusses `sorry`/`native_decide` is not a hit (the old line scan only skipped lines STARTING with
    `--`, so doc-comment prose was reported as an escape hatch; it also forced an AxiomGate.lean name
    exclusion, now gone). A source that does not lex (unterminated comment/string, a `-/` outside a
    comment) is reported as a hit: fail closed. NB still a keyword scan and NOT the trust-base authority --
    the kernel-level whole-tree gate (AxiomGate) is; this is defense-in-depth."""
    return scan_files(sorted(VERIF.glob("*.lean")), ESCAPE_RE)


ESCAPE_WORDS = ("sorry", "admit", "native_decide", "decide +native", "sorryAx", "axiom")   # the words ESCAPE_RE scans for


def all_probe_names():
    """Every decl we need axioms for, FULLY QUALIFIED (`<module>.<decl>`): headline decls + their witnesses."""
    names = []
    for h in HEADLINE:
        mod = claim_module(h)
        names.append(f"{mod}.{h['decl']}")
        w = h.get("witness")
        if w:
            names.append(f"{mod}.{w}")
    # de-dup, preserve order
    seen = set()
    out = []
    for n in names:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def run_print_axioms(names, do_build=True):
    """Run `#print axioms` for each name in the real Lean env; return name->set(axioms).

    A missing decl (Lean errors 'unknown identifier') is reported as None so the
    caller can flag it."""
    if do_build:
        b = subprocess.run(["lake", "build"], cwd=VERIF, capture_output=True, text=True)
        if b.returncode != 0:
            sys.stderr.write("lake build FAILED:\n" + b.stdout + b.stderr + "\n")
            sys.exit(2)
    mods = sorted({claim_module(h) for h in HEADLINE}) or [MODULE]
    body = [f"import {m}" for m in mods]
    for n in names:
        body.append(f"#print axioms {n}")
    with tempfile.NamedTemporaryFile("w", suffix=".lean", delete=False,
                                     dir=str(VERIF), encoding="utf-8") as f:
        f.write("\n".join(body) + "\n")
        probe = f.name
    try:
        r = subprocess.run(["lake", "env", "lean", probe], cwd=VERIF,
                           capture_output=True, text=True)
    finally:
        os.unlink(probe)
    out = r.stdout + "\n" + r.stderr
    result = {n: None for n in names}   # None = not reported (missing / error)
    for line in out.splitlines():
        m = AXIOM_LINE_RE.match(line.strip())
        if not m:
            continue
        name, axioms_str = m.group(1), m.group(2)
        if axioms_str is None:
            result[name] = set()          # axiom-free
        else:
            result[name] = {a.strip() for a in axioms_str.split(",") if a.strip()}
    return result, out


# ---------------------------------------------------------------- gate mode
def cmd_gate(do_build=True):
    print("== Comparator axiom-footprint gate ==")
    print(f"pinned footprint: {{{', '.join(sorted(PINNED_AXIOMS))}}}")
    violations = []

    # In-run PAIRED NEGATIVE CONTROL of the escape-hatch scan (every gate run): a planted real use of each
    # word is a hit on its line, comment/string mentions are not, an unlexable source is a hit.
    for f in paired_controls(ESCAPE_RE, ESCAPE_WORDS):
        violations.append(f"PAIRED CONTROL FAILED (escape-hatch scan): {f}")

    hatches = scan_escape_hatches()
    if hatches:
        for fname, ln, txt in hatches:
            violations.append(f"escape hatch @ {fname}:{ln}: {txt}")

    # #589: the committed ledger covers every lakefile default target, and every claim's module is one
    try:
        lake_rows = lake_default_modules()
        ledger = MANIFEST.read_text(encoding="utf-8") if MANIFEST.exists() else ""
        violations += [f"ledger: {p}" for p in ledger_problems(ledger, lake_rows, HEADLINE)]
    except ValueError as e:
        violations.append(f"ledger: {e}")

    names = all_probe_names()
    axioms, raw = run_print_axioms(names, do_build=do_build)

    # Gate is over HEADLINE decls (+ their witnesses, which must also be clean).
    for name in names:
        ax = axioms.get(name)
        if ax is None:
            violations.append(f"decl not reported by `#print axioms` (missing/typo?): {name}")
            continue
        extra = ax - PINNED_AXIOMS
        if extra:
            violations.append(f"{name}: UNEXPECTED axioms {sorted(extra)} (not in pinned footprint)")

    if violations:
        print("\nGATE FAILED:")
        for v in violations:
            print("  - " + v)
        print(f"\n({len(violations)} violation(s))")
        return 1

    n_head = len(HEADLINE)
    n_probe = len(names)
    union = set()
    for name in names:
        union |= axioms[name]
    print(f"OK: {n_head} headline claims ({n_probe} decls incl. witnesses) checked.")
    print(f"OK: 0 sorry/admit/axiom/native_decide across all verification/*.lean "
          f"(comments + strings blanked; paired controls behaved).")
    print(f"OK: axiom footprint (union over headline+witness decls) = "
          f"{{{', '.join(sorted(union)) or '(empty)'}}} subset of pinned.")
    return 0


# ---------------------------------------------------------------- emit mode
def _yaml_str(s: str) -> str:
    # Quote + escape for a YAML double-quoted scalar.
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def cmd_emit(do_build=True, out_path=None):
    out_path = Path(out_path) if out_path else MANIFEST
    lake_rows = lake_default_modules()        # #589: the ledger's module set IS the lakefile's default targets
    claim_mods = sorted({claim_module(h) for h in HEADLINE})
    loc = {m: resolve_decls(_module_path(m)) for m in claim_mods}
    names = all_probe_names()
    axioms, raw = run_print_axioms(names, do_build=do_build)
    hatches = scan_escape_hatches()
    global_sorry = len(hatches)
    total_tl = count_theorems_lemmas()

    def axioms_yaml(ax):
        if ax is None:
            return "[UNKNOWN]"
        if not ax:
            return "[]  # axiom-free (tighter than the pinned ceiling)"
        return "[" + ", ".join(sorted(ax)) + "]"

    union = set()
    missing = []
    no_refuter = []
    over_pinned = []

    lines = []
    lines.append("# formalization.yaml — ten-proofs-style trust manifest for the PythScribe verified core.")
    lines.append("#")
    lines.append("# Adapted from github.com/openai/ten-proofs/formalization.yaml. Maps each")
    lines.append("# Paper-C headline claim -> its FINAL Lean statement -> file/line -> the ACTUAL")
    lines.append("# `#print axioms` footprint -> the `*_stub_fails`/discriminating-witness refuter")
    lines.append("# that proves the theorem has teeth.")
    lines.append("#")
    lines.append("# GENERATED by verification/comparator/axiom_footprint.py (do not hand-edit the")
    lines.append("# per-claim axioms/line fields — regenerate with `python comparator/axiom_footprint.py emit`).")
    lines.append("# The claim SELECTION + informal names + witnesses live in comparator/headline_claims.py.")
    lines.append("#")
    lines.append(f"# Toolchain: {read_toolchain()}   |   Core: dependency-free Lean 4 (NO Mathlib).")
    lines.append("")
    lines.append("project: PythScribe verified core (verification/PythExpandVerify.lean)")
    lines.append(f"module: {MODULE}")
    lines.append(f"toolchain: {read_toolchain()}")
    lines.append("mathlib: false   # dependency-free core; axiom ceiling is Lean's own {propext, Classical.choice, Quot.sound}")
    lines.append("")
    lines.append("headline_claims:")

    for h in HEADLINE:
        mod = claim_module(h)
        decl = h["decl"]
        ax = axioms.get(f"{mod}.{decl}")
        if ax is None:
            missing.append(decl)
        else:
            union |= ax
            if ax - PINNED_AXIOMS:
                over_pinned.append((decl, sorted(ax - PINNED_AXIOMS)))
        line_no, kind = loc[mod].get(decl, (None, None))
        witness = h.get("witness")
        if not witness:
            no_refuter.append(decl)
        lines.append(f"  - name: {_yaml_str(h['name'])}")
        lines.append(f"    declaration: {mod}.{decl}")
        lines.append(f"    module: {mod}")
        lines.append(f"    kind: {kind or 'UNKNOWN'}")
        lines.append(f"    file: verification/{_module_path(mod).relative_to(VERIF).as_posix()}")
        lines.append(f"    line: {line_no if line_no else 'UNKNOWN'}")
        lines.append(f"    sorry_count: 0")
        lines.append(f"    axioms: {axioms_yaml(ax)}")
        if witness:
            wax = axioms.get(f"{mod}.{witness}")
            lines.append(f"    witness: {mod}.{witness}")
            lines.append(f"    witness_axioms: {axioms_yaml(wax)}")
        else:
            lines.append(f"    witness: none")
            if h.get("witness_note"):
                lines.append(f"    witness_note: {_yaml_str(h['witness_note'])}")
        lines.append(f"    paper_claim: {_yaml_str(h['paper_claim'])}")
        lines.append("")

    # ------- #589: one row per lakefile default target (the ledger's coverage = the build's default set)
    hatch_files = {}
    for fname, _ln, _txt in hatches:
        hatch_files[Path(fname).name] = hatch_files.get(Path(fname).name, 0) + 1
    lines.append("modules:   # every lakefile.toml defaultTargets entry (comparator/axiom_footprint.py ledger_problems)")
    for r in lake_rows:
        f = VERIF / Path(r["file"]).relative_to("verification")
        n_claims = sum(1 for h in HEADLINE if claim_module(h) == r["module"])
        lines.append(f"  - target: {r['target']}")
        lines.append(f"    kind: {r['kind']}")
        lines.append(f"    module: {r['module']}")
        lines.append(f"    file: {r['file']}")
        lines.append(f"    theorems_and_lemmas: {count_theorems_lemmas(f)}")
        lines.append(f"    sorry_count: {hatch_files.get(f.name, 0)}")
        lines.append(f"    headline_claims: {n_claims}")
        if r["module"] in INFRA_MODULES:
            lines.append("    coverage: gate infrastructure (the whole-tree gate's own meta-program; excluded from "
                         "its audit as INFRA_MODULES); no headline claim")
        elif not n_claims:
            lines.append("    coverage: whole-tree axiom gate (every declaration); no headline claim selected")
    lines.append("")

    # ------- aggregate integrity block
    lines.append("aggregate_integrity:")
    lines.append(f"  total_theorems_and_lemmas: {total_tl}   # lines of PythExpandVerify.lean matching `^\\s*(theorem|lemma) `, comments and strings blanked (comparator/lean_lex.py)")
    lines.append(f"  global_sorry_count: {global_sorry}   # sorry/admit/axiom/native_decide across the whole development")
    lines.append(f"  headline_claim_count: {len(HEADLINE)}")
    lines.append(f"  pinned_axiom_footprint: [{', '.join(sorted(PINNED_AXIOMS))}]   # the CEILING (ten-proofs pins exactly this trio)")
    lines.append(f"  actual_axiom_union_over_headlines: [{', '.join(sorted(union)) if union else ''}]   # the REAL footprint used")
    lines.append(f"  footprint_within_pinned: {str(not over_pinned).lower()}")
    # honesty: report whether Classical.choice is actually used
    cc = "Classical.choice" in union
    lines.append(f"  uses_classical_choice: {str(cc).lower()}   # inherited from Lean core `String` (String.length/ofList), not our own")
    lines.append("  enforcement:")
    lines.append("    - '`python comparator/whole_tree_axiom_gate.py gate` (CI verification job) — the WHOLE-TREE kernel gate: kernel-replays (Environment.replay) every decl across ALL verification/*.lean, and asserts axiom footprint subset pinned, no user-declared axiom, no unsafe, imports subset Init-union-covered (partial/implemented_by/extern inventoried) (via Lean.collectAxioms; immune to grep bypasses)'")
    lines.append("    - '`python comparator/whole_tree_axiom_gate.py selftest` — paired negative-control mutation drill: each hard bypass form (private/@[simp] axiom, sorryAx, native_decide, unsafe) + a planted partial (inventoried) + an uncovered shipping module provably turns the gate RED/reports, clean tree PASSES'")
    lines.append("    - '`python comparator/axiom_footprint.py gate` (CI verification job) — per-HEADLINE subset gate: every PythExpandVerify headline decl (+ witness) axioms subset pinned + 0 sorry; drives this manifest'")
    lines.append("    - '`#guard_msgs`-pinned `#print axioms` assertions inside the .lean modules (per-decl, build-enforced)'")
    lines.append("    - 'comparator/run_comparator.sh — export (lean4export) + independent re-check (nanoda) of PythExpandVerify when wired; see comparator.md'")
    lines.append("")

    # newline="\n": the committed manifest is LF; without it a Windows `emit` rewrote every line as CRLF.
    out_path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print(f"wrote {out_path}")
    print(f"  headline claims: {len(HEADLINE)}")
    print(f"  total theorems+lemmas: {total_tl}   global sorry: {global_sorry}")
    print(f"  actual axiom union: {{{', '.join(sorted(union)) or '(empty)'}}}")
    print(f"  pinned footprint : {{{', '.join(sorted(PINNED_AXIOMS))}}}")
    if missing:
        print(f"  !! MISSING decls (not reported by lean): {missing}")
    if over_pinned:
        print(f"  !! OVER-PINNED decls (extra axioms): {over_pinned}")
    print(f"  headline claims WITHOUT a refuter witness (FINDING — see report): {len(no_refuter)}")
    for d in no_refuter:
        print(f"       - {d}")
    return 1 if (missing or over_pinned) else 0


# ---------------------------------------------------------------- check mode
def cmd_check(do_build=True, manifest=None):
    """Regenerate the manifest to a TEMP file via the exact same path as `emit`
    and diff it against the committed formalization.yaml. Exit 1 on drift.
    Never modifies formalization.yaml — safe for hooks and read-only CI checks."""
    import difflib

    # `--manifest PATH` (#482 drill seam): compare against a COPY, so the paired
    # negative control mutates a temp file, never the committed manifest.
    target = Path(manifest) if manifest else MANIFEST
    if not target.exists():
        print("formalization.yaml missing — run `python comparator/axiom_footprint.py emit`")
        return 1
    committed = target.read_text(encoding="utf-8")
    try:
        gaps = ledger_problems(committed, lake_default_modules(), HEADLINE)
    except ValueError as e:
        gaps = [str(e)]
    if gaps:  # #589: named before the diff, so a missing module is never just "stale"
        print("check FAILED: the ledger does not cover the lakefile's default targets:")
        for g in gaps:
            print("  - " + g)
        return 1
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False,
                                     dir=str(VERIF), encoding="utf-8") as f:
        tmp = f.name
    try:
        rc = cmd_emit(do_build=do_build, out_path=tmp)
        regenerated = Path(tmp).read_text(encoding="utf-8")
    finally:
        os.unlink(tmp)
    if rc != 0:
        print("check: emit reported integrity problems (missing/over-pinned decls) — failing")
        return 1
    if regenerated != committed:
        print("\ncheck FAILED: formalization.yaml is stale — run "
              "'python comparator/axiom_footprint.py emit' and commit. Diff:")
        sys.stdout.writelines(difflib.unified_diff(
            committed.splitlines(keepends=True), regenerated.splitlines(keepends=True),
            fromfile="formalization.yaml (committed)", tofile="formalization.yaml (regenerated)"))
        return 1
    print("check OK: formalization.yaml matches the source")
    return 0


def read_toolchain():
    tc = VERIF / "lean-toolchain"
    return tc.read_text(encoding="utf-8").strip() if tc.exists() else "unknown"


def main(argv):
    if len(argv) < 2 or argv[1] not in ("gate", "emit", "check"):
        print(__doc__)
        return 2
    do_build = "--no-build" not in argv
    if argv[1] == "gate":
        return cmd_gate(do_build=do_build)
    if argv[1] == "check":
        manifest = None
        if "--manifest" in argv:
            i = argv.index("--manifest")
            if i + 1 >= len(argv):
                print("--manifest needs a PATH")
                return 2
            manifest = argv[i + 1]
        return cmd_check(do_build=do_build, manifest=manifest)
    return cmd_emit(do_build=do_build)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
