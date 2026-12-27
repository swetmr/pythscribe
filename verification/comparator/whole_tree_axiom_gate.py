#!/usr/bin/env python3
"""WHOLE-TREE axiom-enforcement gate driver for the PythScribe verified core.

This is the ROOT authority that closes the review blocker: the prior gate was a
BYPASSABLE keyword grep (`ci.yml` trust-base step + `axiom_footprint.py ESCAPE_RE`)
whose positive axiom-subset check + nanoda re-check covered ONLY
`PythExpandVerify`'s import closure — the sibling proof modules
(Union7/Union8/C1C3C4Outcome/RoutingSoundness/RpcBoundary/C2TypeRepr/
C8HostInterop/EffectOrder/InternalConsistency/JsWasmMirror + generated *Data + Main)
were never whole-tree axiom-audited.

The gate proper is the Lean meta-program `verification/AxiomGate.lean` (exe
`axiomgate`). For the module set it is given it: re-imports them into a fresh env,
RE-TYPECHECKS every declaration through the KERNEL (`Environment.replay` —
lean4checker discipline, so the elaborator is not the TCB and a `set_option
debug.skipKernelTC true` decl is rejected), asserts axiom footprint ⊆
{propext, Classical.choice, Quot.sound} (Lean.collectAxioms), no user-declared
axiom, no `unsafe` (keyed on safety, never on a name), imports ⊆ Init∪covered, and
inventories `partial`/`implemented_by`/`extern`.

This driver:
  * DERIVES THE COVERED SET FROM WHAT WAS BUILT — every project `.olean` under
    `.lake/build/lib/lean` (recursive) — and REQUIRES it to equal the recursively
    discovered project `.lean` set. Neither a subdirectory module nor an
    oddly-named one nor a `.lean` that was not built can silently escape the audit
    (the removed grep only saw flat `*.lean`; this is strictly wider AND
    fail-closed — a stray/uncovered module is RED, not skipped);
  * runs the gate over that covered set (`gate`) and requires KERNEL_REPLAY ok;
  * runs the STRENGTH-LEDGER COMPLETENESS meta-check (`completeness`);
  * runs the ANTI-VACUITY paired negative-control self-test (`selftest`): each
    bypass form + a kernel-skip decl + a real `unsafe` + a prefixed/subdir shipping
    module all provably turn the gate/coverage RED; the clean tree PASSES.

Usage (from verification/):
    python comparator/whole_tree_axiom_gate.py gate           # CI gate (build + gate + completeness + coverage)
    python comparator/whole_tree_axiom_gate.py gate --no-build
    python comparator/whole_tree_axiom_gate.py gate --emit-evidence   # + one evidence summary (0/3/4)
    python comparator/whole_tree_axiom_gate.py completeness    # completeness/coverage meta-check only
    python comparator/whole_tree_axiom_gate.py selftest        # paired negative-control mutation drill
    python comparator/whole_tree_axiom_gate.py count           # the ONE source-theorem count (no build)

M2 pin (v0.2.10): `gate` additionally REQUIRES the exe's enforced whitelist to equal the
TRUST-pinned trio (== headline_claims.PINNED_AXIOMS) and prints the launch-claim line
`LEAN_PIN theorems=<n> kernel_checked_decls=<d> sorry_decls=0 pinned=[...]` only on a full pass.
`selftest` adds N8a (a planted `sorry` ALONE -> RED), N8b (a planted stray `axiom` ALONE ->
RED on both the declared-axiom and footprint-escape arms), N8c (both, through the real
`gate` command -- the shipped path), N10 (a widened whitelist -> RED).

Exit codes: 0 = pass; 1 = a violation / coverage gap / self-test failure;
2 = usage error or a Lean/`lake` build failure.
"""
from __future__ import annotations

import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERIF = HERE.parent                       # verification/
LEAN_DIR = VERIF / ".lake" / "build" / "lib" / "lean"
sys.path.insert(0, str(HERE))
from headline_claims import PINNED_AXIOMS  # noqa: E402  (whitelist copy 2 of a 3-way drift net)
from lean_lex import LeanLexError, code_lines  # noqa: E402  (the ONE comment/string-aware Lean view)

# The TRUST.md-pinned whole-tree whitelist (M2 pin); 3 copies cross-checked as a drift net (this,
# headline_claims.PINNED_AXIOMS, AxiomGate.pinned). The gate exe prints the list it
# enforces (`pinned_footprint: [...]`); the driver REQUIRES it to equal the one
# authority (`headline_claims.PINNED_AXIOMS`) AND this trio, so a widened Lean
# `AxiomGate.pinned` (or a widened authority) turns the gate RED instead of silently
# admitting e.g. `Lean.ofReduceBool`/`sorryAx`. Widening it is a TRUST-BASE change.
TRUST_PINNED = frozenset({"propext", "Classical.choice", "Quot.sound"})

# The gate meta-program itself is infrastructure (imports `Lean`, uses the meta
# API); it is NOT a shipping proof module and is excluded from the audited set.
INFRA_MODULES = {"AxiomGate"}
# Prefix the self-test writes its temporary modules with (for cleanup only — it is
# NOT a coverage exclusion: a built module with this prefix IS audited, fail-closed).
SELFTEST_PREFIX = "_agst"                 # case-insensitive match below


# ---- module discovery: BUILT (oleans) vs SOURCE (.lean), both recursive -----
def _module_name(path: Path, root: Path) -> str:
    return ".".join(path.relative_to(root).with_suffix("").parts)


def discover_built_modules():
    """Every built PROJECT module (recursive `.olean`), minus infra. This is what
    the gate can actually import and therefore what it audits."""
    mods = {}
    if not LEAN_DIR.exists():
        return mods
    for f in LEAN_DIR.rglob("*.olean"):
        name = _module_name(f, LEAN_DIR)
        if name in INFRA_MODULES:
            continue
        mods[name] = f
    return mods


def discover_source_modules():
    """Every project source module (recursive `.lean`, excluding the build tree),
    minus infra. Returns {module_name: path}."""
    mods = {}
    for f in VERIF.rglob("*.lean"):
        rel = f.relative_to(VERIF)
        if ".lake" in rel.parts:
            continue
        name = _module_name(f, VERIF)
        if name in INFRA_MODULES:
            continue
        mods[name] = f
    return mods


def covered_modules():
    """The set the gate audits = the built project oleans."""
    return sorted(discover_built_modules().keys())


def coverage_errors():
    """Built set must EQUAL source set — either side missing is a coverage gap.
    (A source `.lean` with no `.olean` = not built/covered; a stray `.olean` with
    no source = unexpected. Both are RED — the audit can never silently skip.)"""
    built = set(discover_built_modules())
    src = set(discover_source_modules())
    errs = []
    for m in sorted(src - built):
        errs.append(f"source module `{m}` has NO built .olean — it is not built/covered "
                    f"(add it as a lakefile target, or it escapes the axiom audit)")
    for m in sorted(built - src):
        errs.append(f"built module `{m}` has NO source .lean under verification/ — stray/unexpected olean")
    return errs


# ---- run the gate exe -------------------------------------------------------
def run_gate(mods, do_build=True):
    """Run the axiomgate exe over `mods` via `lake exe`. Returns (rc, stdout, stderr)."""
    if do_build:
        b = subprocess.run(["lake", "build", "axiomgate"], cwd=VERIF,
                           capture_output=True, text=True)
        if b.returncode != 0:
            sys.stderr.write("lake build axiomgate FAILED:\n" + b.stdout + b.stderr + "\n")
            return (2, "", b.stdout + b.stderr)
    # LEAN_ABORT_ON_PANIC makes a `partial`/`!` panic in the gate/replay fail loudly
    # (nonzero) instead of panic-and-continue (nit N2 — fail-closed for free).
    env = dict(os.environ, LEAN_ABORT_ON_PANIC="1")
    r = subprocess.run(["lake", "exe", "axiomgate", *mods], cwd=VERIF,
                       capture_output=True, text=True, env=env)
    return (r.returncode, r.stdout, r.stderr)


def pinned_problems(stdout):
    """The whitelist-strength check (M2 / N10): the exe's `pinned_footprint:` line
    must be present and name EXACTLY the pinned trio, equal to the one authority."""
    lines = [l.strip() for l in stdout.splitlines() if l.strip().startswith("pinned_footprint:")]
    if len(lines) != 1:
        return [f"gate printed {len(lines)} `pinned_footprint:` line(s) (expected exactly 1) -- "
                f"the enforced whitelist is unverifiable"]
    body = lines[0].split(":", 1)[1].strip()
    if not (body.startswith("[") and body.endswith("]")):
        return [f"malformed pinned_footprint line: {lines[0]!r}"]
    got = {x.strip() for x in body[1:-1].split(",") if x.strip()}
    problems = []
    if set(PINNED_AXIOMS) != TRUST_PINNED:
        problems.append(f"headline_claims.PINNED_AXIOMS {sorted(PINNED_AXIOMS)} != the TRUST-pinned "
                        f"trio {sorted(TRUST_PINNED)} -- the whitelist authority was widened/changed")
    if got != TRUST_PINNED:
        problems.append(f"the gate enforces pinned_footprint {sorted(got)} != the TRUST-pinned trio "
                        f"{sorted(TRUST_PINNED)} -- AxiomGate.pinned was widened/changed")
    return problems


def parse_gate_output(stdout):
    """Return (modules, checked_thms, checked_decls, replay, replay_constants)."""
    modules, thms = set(), set()
    checked, replay, replay_n = 0, "unknown", -1
    for line in stdout.splitlines():
        line = line.strip()
        if line.startswith("MODULE "):
            parts = line.split()
            if len(parts) >= 2:
                modules.add(parts[1])
        elif line.startswith("CHECKED_THM "):
            thms.add(line[len("CHECKED_THM "):].strip())
        elif line.startswith("CHECKED_DECLS "):
            try:
                checked = int(line.split()[1])
            except (IndexError, ValueError):
                pass
        elif line.startswith("REPLAY_CONSTANTS "):
            try:
                replay_n = int(line.split()[1])
            except (IndexError, ValueError):
                pass
        elif line.startswith("KERNEL_REPLAY "):
            replay = line.split()[1] if len(line.split()) > 1 else "unknown"
    return modules, thms, checked, replay, replay_n


# ---- source theorem/lemma enumeration (recursive) ---------------------------
_MODIF = r"(?:@\[[^\]]*\]\s*|(?:private|protected|noncomputable|scoped|local|unsafe|partial)\s+)*"
# A statement-position theorem/lemma: at line start (after attrs/modifiers), OR
# introduced by `set_option … in` / `open … in` (the S6 case). Precise enough to
# avoid matching `theorem` inside a string literal.
_DECL = re.compile(r"^\s*" + _MODIF + r"(?:theorem|lemma)\s+([A-Za-z_][A-Za-z0-9_'.]*)")
_DECL_IN = re.compile(r"\bin\s+" + _MODIF + r"(?:theorem|lemma)\s+([A-Za-z_][A-Za-z0-9_'.]*)")


def source_theorems():
    """Map module -> list of top-level theorem/lemma SHORT names in the source.

    Read through `lean_lex.code_only` (the ONE comment/string-aware Lean view shared with
    axiom_footprint's escape-hatch scan and lean_gate.sh's sorry/admit grep): nested `/- -/` block
    comments, `--` line comments (also mid-line) and string content are blanked, so prose naming a
    `theorem` is not a source theorem. A source that does not lex raises LeanLexError naming the file
    (fail closed); `completeness_check` and `main` report it as an UNLEXABLE gate failure."""
    out = {}
    for name, path in discover_source_modules().items():
        try:
            lines = code_lines(path.read_text(encoding="utf-8"))
        except LeanLexError as e:
            raise LeanLexError(f"{path.name}: {e}") from None
        names = []
        for ln in lines:
            m = _DECL.search(ln) or _DECL_IN.search(ln)   # line-start OR `… in theorem x`
            if m:
                names.append(m.group(1).split(".")[-1])
        out[name] = names
    return out


def completeness_check(modules, thms, verbose=True):
    """Strength-ledger completeness: every discovered SOURCE module covered by the
    gate; every source theorem/lemma in the gate's checked set."""
    failures = []
    src_mods = set(discover_source_modules())
    for m in sorted(src_mods):
        if m not in modules:
            failures.append(f"module `{m}` is a shipping verification module but the gate did NOT report covering it")
    checked_short = {t.split(".")[-1] for t in thms}
    try:
        src = source_theorems()
    except LeanLexError as e:              # fail closed, as a gate failure (not a traceback)
        failures.append(f"UNLEXABLE (fail closed): {e} -- the source theorems cannot be enumerated")
        return failures
    total = 0
    for stem, names in src.items():
        for nm in names:
            total += 1
            if nm not in checked_short:
                failures.append(f"theorem/lemma `{nm}` (source module `{stem}`) is NOT in the gate's checked set — coverage gap")
    if verbose:
        print(f"completeness: {len(src_mods)} source modules, {total} source theorems/lemmas, "
              f"{len(thms)} checked theorems reported by gate.")
    return failures


# ---------------------------------------------------------------- gate mode
def cmd_gate(do_build=True):
    if do_build:
        b = subprocess.run(["lake", "build"], cwd=VERIF, capture_output=True, text=True)
        if b.returncode != 0:
            sys.stderr.write("lake build FAILED:\n" + b.stdout + b.stderr + "\n")
            return 2
    print("== whole-tree axiom gate ==")
    cov_errs = coverage_errors()
    mods = covered_modules()
    print(f"covered {len(mods)} built modules: {' '.join(mods)}")
    rc, out, err = run_gate(mods, do_build=False)
    sys.stdout.write(out)
    if rc != 0:
        sys.stderr.write(err)
        if cov_errs:                       # NS3: surface coverage gaps even on a red gate
            print("\nCOVERAGE GAPS:")
            for c in cov_errs:
                print("  - " + c)
        print("\nGATE FAILED (see violations above).")
        return 1
    modules, thms, checked, replay, replay_n = parse_gate_output(out)
    failures = list(cov_errs)
    if replay != "ok":
        failures.append(f"KERNEL_REPLAY status is `{replay}` (expected ok) — the kernel re-check did not confirm")
    if replay_n != checked:                # NS2: replay must have been fed the whole audited set
        failures.append(f"REPLAY_CONSTANTS ({replay_n}) != CHECKED_DECLS ({checked}) — the kernel re-check did not cover every audited decl")
    failures += pinned_problems(out)
    failures += completeness_check(modules, thms)
    if failures:
        print("\nGATE/COVERAGE/COMPLETENESS FAILED:")
        for f in failures:
            print("  - " + f)
        return 1
    # The launch-claim line ("N Lean theorems, zero `sorry`"): N is the SOURCE
    # theorem/lemma count by the completeness definition -- every one of which the
    # completeness check above proved is in the kernel-replayed checked set; sorry_decls=0 is IMPLIED
    # because a `sorryAx` in ANY decl's footprint is a gate violation above.
    print(f"LEAN_PIN theorems={source_theorem_count()} kernel_checked_decls={checked} sorry_decls=0 "
          f"pinned=[{', '.join(sorted(TRUST_PINNED))}] modules={len(modules)}")
    print("OK: whole-tree axiom gate (kernel-replayed) + coverage + completeness passed.")
    return 0


def source_theorem_count():
    """The ONE definition of "how many Lean theorems" (launch claim, doc numbers):
    top-level theorem/lemma declarations in every source module, as enumerated by
    the completeness check (so each counted theorem is proved kernel-checked)."""
    return sum(len(v) for v in source_theorems().values())


def cmd_count():
    print(source_theorem_count())
    return 0


def cmd_completeness(do_build=True):
    if do_build:
        b = subprocess.run(["lake", "build"], cwd=VERIF, capture_output=True, text=True)
        if b.returncode != 0:
            sys.stderr.write("lake build FAILED:\n" + b.stdout + b.stderr + "\n")
            return 2
    cov_errs = coverage_errors()
    mods = covered_modules()
    rc, out, err = run_gate(mods, do_build=False)
    if rc != 0:
        sys.stdout.write(out)
        sys.stderr.write(err)
        print("completeness: gate itself failed — cannot assess completeness")
        return 1
    modules, thms, checked, replay, replay_n = parse_gate_output(out)
    failures = list(cov_errs) + completeness_check(modules, thms) + pinned_problems(out)
    if replay != "ok":
        failures.append(f"KERNEL_REPLAY status is `{replay}` (expected ok)")
    if replay_n != checked:
        failures.append(f"REPLAY_CONSTANTS ({replay_n}) != CHECKED_DECLS ({checked})")
    if failures:
        print("COMPLETENESS/COVERAGE FAILED:")
        for f in failures:
            print("  - " + f)
        return 1
    print("completeness + coverage OK.")
    return 0


# ---------------------------------------------------------------- self-test
def _compile_module(rel_lean: str) -> tuple[bool, str]:
    """Compile a standalone project module (possibly in a subdir) to its .olean in
    the search path, with the correct module name (root = verification/)."""
    src = VERIF / rel_lean
    modname = _module_name(src, VERIF)
    olean = LEAN_DIR / (Path(*modname.split(".")).with_suffix(".olean"))
    olean.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["lake", "env", "lean", "-R", ".", str(src), "-o", str(olean)],
                       cwd=VERIF, capture_output=True, text=True)
    return (r.returncode == 0, r.stdout + r.stderr)


def _cleanup_selftest():
    """Remove every self-test temp source + olean (case-insensitive prefix), so
    discovery/coverage return to the clean tree. Fail-closed: leftovers would be RED,
    never silently skipped."""
    for f in list(VERIF.rglob("*.lean")):
        rel = f.relative_to(VERIF)
        if ".lake" in rel.parts:
            continue
        if rel.parts[0].lower().startswith(SELFTEST_PREFIX):
            try:
                shutil.rmtree(f.parent) if f.parent != VERIF else f.unlink()
            except (FileNotFoundError, OSError):
                pass
        elif f.stem.lower().startswith(SELFTEST_PREFIX):
            try:
                f.unlink()
            except FileNotFoundError:
                pass
    if LEAN_DIR.exists():
        for f in list(LEAN_DIR.rglob("*")):
            rel = f.relative_to(LEAN_DIR)
            if rel.parts and rel.parts[0].lower().startswith(SELFTEST_PREFIX):
                try:
                    (shutil.rmtree(f) if f.is_dir() else f.unlink())
                except (FileNotFoundError, OSError):
                    pass


# Every hard bypass form + a real unsafe (M1) in one standalone victim module.
VICTIM = "_agstVictim.lean"
VICTIM_SRC = """import Lean
axiom agst_plain_axiom : False
private axiom agst_private_axiom : False
@[simp] axiom agst_simp_axiom : (0 : Nat) = 0
theorem agst_sorry_thm : True := sorry
theorem agst_native_thm : (2 + 2 = 4) := by native_decide
unsafe def agst_unsafe_def : Nat := 0
-- M1: an unsafe def whose NAME ends in _unsafe_rec must NOT be exempted (safety-keyed)
unsafe def agst_forged_unsafe_rec : Nat := agst_forged_unsafe_rec
-- M1b: an unsafe opaque must NOT be laundered as a benign partial
unsafe opaque agst_unsafe_opaque : Nat := 0
-- a genuine (benign) partial def, inventoried not failed
partial def agst_partial_def (n : Nat) : Nat := agst_partial_def n
"""

# M2: a `False` theorem elaborated with the kernel type-checker DISABLED — the
# elaborator writes it, the kernel never saw it. Only `Environment.replay` catches it.
KVICTIM = "_agstKernel.lean"
KVICTIM_SRC = """unsafe def agst_kfalse_unsafe_rec : False := agst_kfalse_unsafe_rec
set_option debug.skipKernelTC true in
theorem agst_kfalse : False := agst_kfalse_unsafe_rec
theorem agst_kheadline : (1 : Nat) = 2 := agst_kfalse.elim
"""

# M9: a shipping module hidden by a name PREFIX (the old exclusion) — must be audited.
CHEAT = "_agstCheat.lean"
CHEAT_SRC = "theorem agst_cheat_false : False := sorry\n"
# M9b: a shipping module hidden in a SUBDIRECTORY — must be discovered.
SUBCHEAT = "_agstsub/Cheat.lean"
SUBCHEAT_SRC = "theorem agst_sub_false : False := sorry\n"


# M2 pin (the launch claim "N theorems, zero `sorry`"): each forbidden thing ALONE must
# turn the gate RED -- a combined victim (N1) cannot prove that each suffices by itself.
SORRY_ONLY = "_agstSorryOnly.lean"
SORRY_ONLY_SRC = "theorem agst_sorry_only : (1 : Nat) = 2 := sorry\n"
AXIOM_ONLY = "_agstAxiomOnly.lean"
AXIOM_ONLY_SRC = ("axiom agst_stray_axiom : False\n"
                  "theorem agst_uses_stray : (1 : Nat) = 2 := agst_stray_axiom.elim\n")


def _violation_lines(err):
    """The gate's VIOLATION stream (stderr `  - ...` lines) -- never its stdout
    CHECKED_THM inventory, so a control cannot be satisfied by the gate merely
    listing a planted theorem name (the S2 tautology class)."""
    return [l.strip() for l in err.splitlines() if l.strip().startswith("- ")]


def cmd_selftest(do_build=True):
    print("== whole-tree axiom gate — paired negative-control self-test ==")
    ok = True
    _cleanup_selftest()

    if do_build:
        b = subprocess.run(["lake", "build", "axiomgate"], cwd=VERIF,
                           capture_output=True, text=True)
        if b.returncode != 0:
            print("FATAL: could not build axiomgate:\n" + b.stdout + b.stderr)
            return 1

    mods = covered_modules()

    # ---- POSITIVE P0: clean tree PASSES, kernel replay ok, replay covers all -
    rc, out, err = run_gate(mods, do_build=False)
    modules, thms, checked, replay, replay_n = parse_gate_output(out)
    clean_pinned_line = next((l.strip() for l in out.splitlines()
                              if l.strip().startswith("pinned_footprint:")), "")
    if (rc == 0 and "GATE PASSED" in out and replay == "ok"
            and replay_n == checked and not coverage_errors() and not pinned_problems(out)):
        print(f"  [PASS] P0  clean tree -> gate GREEN (exit 0), KERNEL_REPLAY ok "
              f"(replayed {replay_n} == {checked} audited), coverage exact")
    else:
        ok = False
        print(f"  [FAIL] P0  clean tree not clean (rc={rc}, replay={replay}, "
              f"replay_n={replay_n} vs checked={checked}, cov_errs={coverage_errors()})\n{out}\n{err}")

    # ---- POSITIVE P1: completeness GREEN on clean tree --------------------
    p1_failures = completeness_check(modules, thms, verbose=False)
    if rc == 0 and not p1_failures:
        print(f"  [PASS] P1  completeness GREEN ({checked} decls, {len(thms)} theorems covered)")
    else:
        ok = False
        print(f"  [FAIL] P1  completeness on clean tree: {p1_failures}")

    # ---- P2: the completeness regexes are LIVE (NS1 — `_DECL_IN` not dead) --
    m_start = _DECL.search("@[simp] theorem p2_a : True := trivial")
    m_in = _DECL_IN.search("set_option debug.skipKernelTC true in theorem p2_b : True := trivial")
    m_open = _DECL_IN.search("open Nat in lemma p2_c : True := trivial")
    if (m_start and m_start.group(1) == "p2_a"
            and m_in and m_in.group(1) == "p2_b"
            and m_open and m_open.group(1) == "p2_c"):
        print("  [PASS] P2  completeness regexes match line-start AND `set_option/open … in theorem`")
    else:
        ok = False
        print(f"  [FAIL] P2  completeness regex gap (start={m_start}, in={m_in}, open={m_open})")

    # ---- NEGATIVE N1/N6: every hard bypass form + real unsafe -> RED (in the
    #      VIOLATION stream, not the CHECKED_THM stdout) ---------------------
    try:
        (VERIF / VICTIM).write_text(VICTIM_SRC, encoding="utf-8")
        compiled, clog = _compile_module(VICTIM)
        if not compiled:
            ok = False
            print(f"  [FAIL] N1  could not compile the victim module:\n{clog}")
        else:
            vmod = _module_name(VERIF / VICTIM, VERIF)
            rc, out, err = run_gate([vmod], do_build=False)
            # violations go to STDERR; match there so a token cannot be satisfied by
            # the gate's own CHECKED_THM stdout line (the S2 tautology fix).
            viol = "\n".join(l for l in err.splitlines() if l.strip().startswith("- "))
            expect_hard = {
                "plain axiom":       "agst_plain_axiom",
                "private axiom":     "agst_private_axiom",
                "@[simp] axiom":     "agst_simp_axiom",
                "sorry/sorryAx":     "sorryAx",
                "native_decide":     "native_decide",   # in the axiom NAME on a violation line
                "unsafe def":        "agst_unsafe_def",
                "forged _unsafe_rec name (M1)":  "agst_forged_unsafe_rec",
                "unsafe opaque (M1b)":           "agst_unsafe_opaque",
            }
            partial_reported = "PARTIAL" in out and "agst_partial_def" in out
            if rc == 0:
                ok = False
                print("  [FAIL] N1  victim module PASSED the gate (should be RED)")
            else:
                missing = [k for k, tok in expect_hard.items() if tok not in viol]
                if missing:
                    ok = False
                    print(f"  [FAIL] N1  gate RED but the VIOLATION stream did not flag: {missing}\n---VIOL---\n{viol}\n---")
                elif not partial_reported:
                    ok = False
                    print(f"  [FAIL] N1  gate did not INVENTORY the planted partial def\n{out}")
                else:
                    print(f"  [PASS] N1/N6  gate RED; violation stream flagged all {len(expect_hard)} hard forms "
                          f"(incl. forged `_unsafe_rec` name + unsafe opaque) and INVENTORIED the partial")
    finally:
        _cleanup_selftest()

    # ---- NEGATIVE N5: kernel-skipped `False` -> KERNEL_REPLAY FAILED -> RED
    try:
        (VERIF / KVICTIM).write_text(KVICTIM_SRC, encoding="utf-8")
        compiled, clog = _compile_module(KVICTIM)
        if not compiled:
            ok = False
            print(f"  [FAIL] N5  could not compile the skipKernelTC victim (unexpected):\n{clog}")
        else:
            kmod = _module_name(VERIF / KVICTIM, VERIF)
            rc, out, err = run_gate([kmod], do_build=False)
            blob = out + err
            # NS5: the replay failure must name the THEOREM (`agst_kfalse`), so the
            # control cannot be satisfied by a helper-only kernel rejection.
            replay_failed = "KERNEL REPLAY FAILED" in blob or "KERNEL_REPLAY FAILED" in blob
            # Quote-delimited AND matched on the VIOLATION stream only, so it matches
            # the THEOREM `'agst_kfalse'` in the replay error — not the helper
            # `'agst_kfalse_unsafe_rec'` (of which `agst_kfalse` is a prefix), and not
            # the gate's own `CHECKED_THM` stdout (the r1-S2 tautology class).
            names_theorem = "agst_kfalse'" in err
            if rc != 0 and replay_failed and names_theorem:
                print("  [PASS] N5  skipKernelTC `False` theorem -> KERNEL REPLAY FAILED "
                      "(replay names `agst_kfalse`) -> gate RED")
            else:
                ok = False
                print(f"  [FAIL] N5  kernel-unchecked `False` not caught as expected "
                      f"(rc={rc}, replay_failed={replay_failed}, names_theorem={names_theorem})\n{blob}")
    finally:
        _cleanup_selftest()

    # ---- NEGATIVE N7: a prefixed AND a subdir shipping module cannot hide ---
    #   N7a: `_agstCheat.lean` built -> discovery INCLUDES it -> gate RED (audited).
    #   N7b: `_agstsub/Cheat.lean` source (unbuilt) -> coverage_errors RED (discovered).
    try:
        (VERIF / CHEAT).write_text(CHEAT_SRC, encoding="utf-8")
        compiled, clog = _compile_module(CHEAT)
        cmod = _module_name(VERIF / CHEAT, VERIF)
        built_includes = cmod in discover_built_modules()
        rc, out, err = run_gate([cmod], do_build=False)
        n7a = compiled and built_includes and rc != 0 and "sorryAx" in (out + err)
        (VERIF / "_agstsub").mkdir(exist_ok=True)
        (VERIF / SUBCHEAT).write_text(SUBCHEAT_SRC, encoding="utf-8")
        subname = _module_name(VERIF / SUBCHEAT, VERIF)
        cov = coverage_errors()
        n7b = any(subname in c and "NO built .olean" in c for c in cov)
        if n7a and n7b:
            print(f"  [PASS] N7  prefixed built module `{cmod}` is discovered & RED; "
                  f"subdir source `{subname}` is discovered by coverage (no silent exclusion)")
        else:
            ok = False
            print(f"  [FAIL] N7  coverage exclusion hole (n7a={n7a} built_includes={built_includes} rc={rc}; n7b={n7b})\ncov={cov}")
    finally:
        _cleanup_selftest()

    # ---- NEGATIVE N8a: a planted `sorry` ALONE (nothing else wrong) -> RED ----
    #      (M2 pin: the "zero `sorry`" half of the launch claim, as a paired control)
    try:
        (VERIF / SORRY_ONLY).write_text(SORRY_ONLY_SRC, encoding="utf-8")
        compiled, clog = _compile_module(SORRY_ONLY)
        smod = _module_name(VERIF / SORRY_ONLY, VERIF)
        rc, out, err = run_gate([smod], do_build=False) if compiled else (0, "", "")
        viol = _violation_lines(err)
        if compiled and rc != 0 and any("agst_sorry_only" in l and "sorryAx" in l for l in viol):
            print("  [PASS] N8a planted `sorry` ALONE -> gate RED (violation names `agst_sorry_only` + `sorryAx`)")
        else:
            ok = False
            print(f"  [FAIL] N8a planted sorry not caught (compiled={compiled}, rc={rc})\n{clog}\n{out}\n{err}")
    finally:
        _cleanup_selftest()

    # ---- NEGATIVE N8b: a planted stray `axiom` ALONE -> RED, on BOTH arms:
    #      (B) the declaration itself, and (A) a theorem whose footprint escapes the pin
    try:
        (VERIF / AXIOM_ONLY).write_text(AXIOM_ONLY_SRC, encoding="utf-8")
        compiled, clog = _compile_module(AXIOM_ONLY)
        amod = _module_name(VERIF / AXIOM_ONLY, VERIF)
        rc, out, err = run_gate([amod], do_build=False) if compiled else (0, "", "")
        viol = _violation_lines(err)
        declared = any("agst_stray_axiom" in l and "AXIOM declared" in l for l in viol)
        escapes = any(l.lstrip("- ").startswith("agst_uses_stray") and "agst_stray_axiom" in l
                      for l in viol)
        if compiled and rc != 0 and declared and escapes:
            print("  [PASS] N8b planted stray `axiom` ALONE -> gate RED (declared-axiom arm AND "
                  "footprint-escape arm both fire)")
        else:
            ok = False
            print(f"  [FAIL] N8b stray axiom not caught on both arms (compiled={compiled}, rc={rc}, "
                  f"declared={declared}, escapes={escapes})\n{clog}\n{out}\n{err}")
    finally:
        _cleanup_selftest()

    # ---- NEGATIVE N8c: SHIPPED-PATH SPOT -- both planted as built modules, then the
    #      REAL `gate` command (discovery -> covered set -> exe -> completeness), exactly
    #      as release.sh (scripts/lean_gate.sh) and ci.yml run it -> exit 1 naming both.
    try:
        for rel, src in ((SORRY_ONLY, SORRY_ONLY_SRC), (AXIOM_ONLY, AXIOM_ONLY_SRC)):
            (VERIF / rel).write_text(src, encoding="utf-8")
        built = all(_compile_module(rel)[0] for rel in (SORRY_ONLY, AXIOM_ONLY))
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
            rc = cmd_gate(do_build=False) if built else 0
        blob = buf_out.getvalue() + buf_err.getvalue()
        viol = "\n".join(_violation_lines(buf_err.getvalue()))   # the VIOLATION stream, not CHECKED_THM
        if built and rc == 1 and "agst_sorry_only" in viol and "agst_stray_axiom" in viol \
                and "LEAN_PIN" not in blob:
            print("  [PASS] N8c planted sorry + stray axiom through the real `gate` command -> exit 1, "
                  "both named, no LEAN_PIN claim line printed")
        else:
            ok = False
            print(f"  [FAIL] N8c shipped-path gate did not go RED on the planted modules "
                  f"(built={built}, rc={rc})\n{blob[-4000:]}")
    finally:
        _cleanup_selftest()

    # ---- NEGATIVE N10 (a PARSER-level control on a synthetic line, not an edit of AxiomGate.pinned): whitelist strength -- a WIDENED pinned list is RED at the driver
    widened = clean_pinned_line.replace("Quot.sound]", "Quot.sound, Lean.ofReduceBool]")
    narrowed_missing = ""
    if (pinned_problems(clean_pinned_line) == [] and pinned_problems(widened)
            and pinned_problems(narrowed_missing)):
        print("  [PASS] N10 clean pinned_footprint GREEN; widened (+Lean.ofReduceBool) RED; missing line RED")
    else:
        ok = False
        print(f"  [FAIL] N10 whitelist-strength check not paired (clean={pinned_problems(clean_pinned_line)}, "
              f"widened={pinned_problems(widened)})")

    # ---- NEGATIVE N3/N4: completeness parser RED on a dropped thm/module,
    #      asserted GREEN-BEFORE, RED-AFTER (the S3 fix) ---------------------
    rc, clean_out, err = run_gate(mods, do_build=False)
    modules, thms, checked, replay, replay_n = parse_gate_output(clean_out)
    base_failures = completeness_check(modules, thms, verbose=False)
    src = source_theorems()
    some_thm = next((n for names in src.values() for n in names), None)
    if base_failures:
        ok = False
        print(f"  [FAIL] N3/N4  base tree is NOT green before doctoring: {base_failures[:3]}")
    elif some_thm:
        doctored = {t for t in thms if t.split(".")[-1] != some_thm}
        f3 = completeness_check(modules, doctored, verbose=False)
        if any(some_thm in x for x in f3):
            print(f"  [PASS] N3  green-before; dropping theorem `{some_thm}` -> completeness RED")
        else:
            ok = False
            print(f"  [FAIL] N3  dropping `{some_thm}` did not trip completeness")
        drop_mod = mods[0]
        f4 = completeness_check(modules - {drop_mod}, thms, verbose=False)
        if any(drop_mod in x and "did NOT report covering" in x for x in f4):
            print(f"  [PASS] N4  green-before; dropping module `{drop_mod}` -> completeness RED")
        else:
            ok = False
            print(f"  [FAIL] N4  dropping module `{drop_mod}` did not trip completeness")

    _cleanup_selftest()
    print("\nSELF-TEST " + ("PASSED — every gate is paired with a control that provably goes RED."
                            if ok else "FAILED — see [FAIL] lines above."))
    return 0 if ok else 1


# ---------------------------------------------------------------- evidence emission
# `gate --emit-evidence` (spec 25-09-26 unified-evidence-schema, plan 7.2; release.sh Phase 5b):
# on a GREEN gate, write ONE `lean-whole-tree-gate` summary about HEAD through the one validating
# writer (tools/evidence/write.py; path `lean-kernel`, subject_binding `tree`). Exit codes, which
# Phase 5b dispatches on: 0 = emitted (or an identical re-emit, a no-op); 3 = the gate is RED (no
# record; non-gating to the tag, Q2); 4 = the emit was refused (oracle identity, writer refusal).
# A crash is any other status, and Phase 5b aborts on it.
EMIT_OK, EMIT_GATE_RED, EMIT_REFUSED = 0, 3, 4
# The record's `axiom_pin` is the ONE authority `headline_claims.PINNED_AXIOMS` imported at the top of this file
# (never a second literal here: tests/assurance/test_lean_emit.py::test_pinned_axioms_have_one_source pins that no
# other module assigns PINNED_AXIOMS, and that it == AxiomGate.lean `pinned`).
LEAN_CLAIM = ("Every theorem and lemma in the Lean source tree is kernel-replayed, its axiom footprint is "
              "within the pinned axiom set, and the built module set equals the source module set.")


def lean_kernel_version():
    """req 4.1 item 7: the oracle is DERIVED from `lake env lean --version` run in verification/,
    and must agree with verification/lean-toolchain. Returns the version or raises ValueError."""
    r = subprocess.run(["lake", "env", "lean", "--version"], cwd=VERIF, capture_output=True, text=True,
                       timeout=300)
    m = re.search(r"version ([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.]+)?)", r.stdout or "")
    pin = (VERIF / "lean-toolchain").read_text(encoding="utf-8").strip().rsplit(":v", 1)[-1]
    if r.returncode != 0 or not m:
        raise ValueError(f"`lake env lean --version` did not report a version (rc {r.returncode})")
    if m.group(1) != pin:
        raise ValueError(f"lean {m.group(1)} disagrees with verification/lean-toolchain ({pin})")
    return m.group(1)


def lean_summary_record(root, head, counts_n, modules, lean_version, write_mod):
    version, release = write_mod.derive_identity(root, write_mod.cargo_version_at(root, head), head)
    return {
        "record_kind": "summary", "producer": "lean-whole-tree-gate", "producer_version": head,
        "subject": {"kind": "commit", "id": "verification",
                    "implementation": {"name": "pythscribe", "version": version},
                    "subject_commit": head, "release": release},
        "path": "lean-kernel", "claim": LEAN_CLAIM, "binding_strength": "machine-checked",
        "authorship": {"kind": "internal"}, "oracle": {"name": "lean4-kernel", "version": lean_version},
        "derivation": "oracle", "class": "deterministic",   # A5: the Lean kernel is the oracle
        "verdict": "match", "divergence": None,
        "counts": {"n": counts_n, "match": counts_n, "refused": 0, "diverges_silent": 0,
                   "diverges_loud": 0, "inconclusive": 0},
        "findings": [],
        "detail": {"axiom_pin": sorted(PINNED_AXIOMS), "modules": modules},
        "raw_ref": {"artifact": "verification/AxiomGate.lean",
                    "command": "python verification/comparator/whole_tree_axiom_gate.py gate", "ledger": None},
    }


#: The Lean model the guarantee holds over (spec 19-11-26 INV-27): a model registered in
#: assurance/policies.json `models` by id; its listed files' pins must equal HEAD's bytes, so a toolchain or
#: lake-manifest change needs a new registered model version (the emit is refused until one is registered).
LEAN_MODEL_ID = "lean-verified-core"
LEAN_CONSTRUCT_ID = "lean-whole-tree"
LEAN_SUBJECT = "verification/formalization.yaml"


def _registered_model(root, write_mod):
    """(id, version, definition) of the greatest registered model version whose file pins equal HEAD's blobs."""
    import hashlib
    import json
    pol = json.loads((Path(root) / "assurance/policies.json").read_text(encoding="utf-8"))
    best = None
    for ver, m in sorted((pol.get("models", {}).get(LEAN_MODEL_ID) or {}).items(), key=lambda kv: int(kv[0])):
        pins_ok = True
        for f in m.get("files", []):
            b = write_mod.core.show_bytes(root, "HEAD", f["path"])
            if b is None or hashlib.sha256(b).hexdigest() != f["sha256"]:
                pins_ok = False
        if pins_ok:
            best = (LEAN_MODEL_ID, int(ver), m)
    if best is None:
        raise ValueError(f"no registered {LEAN_MODEL_ID} model version pins HEAD's Lean model files (register a new "
                         f"version in assurance/policies.json `models`)")
    con = (pol.get("constructs", {}).get(LEAN_CONSTRUCT_ID) or {})
    if not con:
        raise ValueError(f"construct {LEAN_CONSTRUCT_ID} is not registered")
    cver = max(con, key=int)
    return best, (LEAN_CONSTRUCT_ID, int(cver), con[cver])


def lean_v2_draft(root, rec, lean_version):
    """Schema v2 (spec 19-11-26, P2): one FORMAL_PROOF summary over its registered model with a guarantee whose
    property is its own registered claim, supported by itself (`self`, S10). Severity, origin and the id are the
    writer's."""
    import hashlib
    import json
    import platform
    from tools.evidence import v2, write as write_mod
    (mid, mver, model), (cid, cver, con) = _registered_model(root, write_mod)
    head = rec["producer_version"]
    subj_b = write_mod.core.show_bytes(root, "HEAD", LEAN_SUBJECT)
    if subj_b is None:
        raise ValueError(f"{LEAN_SUBJECT} is not committed at HEAD")
    subj = {"path": LEAN_SUBJECT, "sha256": hashlib.sha256(subj_b).hexdigest()}
    lm = write_mod.core.show_bytes(root, "HEAD", "verification/lake-manifest.json")
    model_ident = {"digest": v2.sha256_obj(model), "id": mid, "version": mver}
    sc = {"subjects": subj, "constructs": [{"digest": v2.sha256_obj(con["definition"]), "id": cid, "version": cver}],
          "model": model_ident, "inputs": v2.NA, "space": v2.NA, "sample": v2.NA, "oracle_statement": v2.NA,
          "assumptions": [], "external": [],
          "platform": {"os": platform.system().lower() or v2.UNKNOWN, "arch": platform.machine() or v2.UNKNOWN,
                       "js_engine": "not run (the Lean kernel is the oracle)",
                       "oracle_build": f"lean4-kernel {lean_version}"},
          "versions": {"analyser": head, "dependencies": [f"lean4@{lean_version}"], "oracle": rec["oracle"],
                       "subject_build": {"implementation": rec["subject"]["implementation"],
                                         "subject_commit": rec["subject"]["subject_commit"]}}}
    d = dict(rec)
    d.update({"evidence_kind": "FORMAL_PROOF", "scope": sc,
              "repro": {"source": {"commit": head, "digest": subj["sha256"]},
                        "dependencies": hashlib.sha256(lm).hexdigest() if lm else v2.UNKNOWN,
                        "configuration": hashlib.sha256(json.dumps({"command": rec["raw_ref"]["command"],
                                                                    "axiom_pin": rec["detail"]["axiom_pin"]},
                                                                   sort_keys=True).encode()).hexdigest()},
              "provenance": [{"ref": "lean-whole-tree-gate", "source": "tool"}], "establishes": [], "establishing": [],
              "guarantee": {"assumptions": [], "model": model_ident, "property": rec["claim"],
                            "scope_digest": v2.guarantee_scope_digest(sc), "supported_by": ["self"]}})
    return d


def cmd_emit(do_build=True, root=None):
    root = Path(root) if root is not None else VERIF.parent
    g = cmd_gate(do_build=do_build)
    if g != 0:
        # both are exit 3 (Q2: no record, non-gating to the tag), but a toolchain/build breakage and a
        # RED kernel gate are different problems, so the WARN line says which (r1 N-1)
        why = ("`lake build` FAILED (toolchain/build breakage, not a kernel verdict)" if g == 2
               else "the kernel/axiom/completeness gate is RED")
        print(f"evidence: {why} -- no machine-checked record is emitted (Q2: non-gating)")
        return EMIT_GATE_RED
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from tools.evidence import write as write_mod        # the ONE validating writer
    try:
        lean_version = lean_kernel_version()
        head = write_mod.head(root)
        # req 6.2 count semantics: n = every source theorem/lemma of the completeness set; the gate
        # emits only when GREEN, so match == n and every other count is 0.
        n = sum(len(v) for v in source_theorems().values())
        rec = lean_summary_record(root, head, n, len(covered_modules()), lean_version, write_mod)
        if write_mod.cutover_at_head(root):
            rec = lean_v2_draft(root, rec, lean_version)
        appended, skipped = write_mod.append([rec], subject=None, root=root)
    except (write_mod.WriteRefused, ValueError, OSError, subprocess.TimeoutExpired) as e:
        print(f"evidence: emit REFUSED: {e}", file=sys.stderr)
        return EMIT_REFUSED
    print(f"evidence: lean-whole-tree-gate summary {'appended' if appended else 'already present'} "
          f"({n} theorems/lemmas kernel-replayed, lean4-kernel {lean_version})")
    return EMIT_OK


def main(argv):
    try:
        return _dispatch(argv)
    except LeanLexError as e:              # any other path that enumerates the source: fail closed, readably
        print(f"GATE FAILED: UNLEXABLE (fail closed): {e}")
        return 1


def _dispatch(argv):
    if len(argv) < 2 or argv[1] not in ("gate", "completeness", "selftest", "count"):
        print(__doc__)
        return 2
    if argv[1] == "count":
        return cmd_count()
    do_build = "--no-build" not in argv
    if argv[1] == "gate" and "--emit-evidence" in argv:
        return cmd_emit(do_build=do_build)
    if argv[1] == "gate":
        return cmd_gate(do_build=do_build)
    if argv[1] == "completeness":
        return cmd_completeness(do_build=do_build)
    return cmd_selftest(do_build=do_build)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
