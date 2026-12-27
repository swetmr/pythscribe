#!/usr/bin/env python3
"""controls — the paired NEGATIVE controls of the G1 region-evidence gate (spec 29-09-26
validation V1/V2/V7). Each control applies a MUTANT to the emitter source, rebuilds the
instrumented `pyths`, re-runs the reach run and judges the ratchet on the mutant's OWN units;
the source is restored afterwards (`git checkout` of the file).

    python tools/prod_exec/controls.py [--only NAME] [--fast] [--keep-scratch] [--honest-report PATH]

THE VERDICT (opus review B1 — the class fix). A mutant's own units are the SET DIFFERENCE

    own(mutant) = UNEVIDENCED(mutant report) - UNEVIDENCED(honest)

where `honest` is the HONEST reach run of the same corpus (`--fast`: an unmutated run made
first by this script; full mode: the committed `prod_exec_baseline.json`, which is what the
ratchet's REGRESSION line is computed against). Ratchet keys are `fn|file|sha1(text)|ordinal`,
so an unrelated pre-existing unevidenced unit that merely shifts lines is in BOTH sets and
cancels: a window of line numbers can never credit a mutant with someone else's red (the
v1c vacuity: its window landed on the pre-pinned field-write region). A control is
RED only if `own` is non-empty AND holds a unit of the mutant's STATED mechanism:

  introduced  a unit whose span / arm site lies on the lines the mutant inserted
              (P1 special-case / uncalled-arm / new-dispatch; P4 never-taken emitted arm);
  orphaned    a PRE-EXISTING unit of the named helper that LOST its evidence because the
              mutant redirected a sibling template onto it (V2 b);
  green       the NEGATIVE of the verdict: a no-op mutant must produce an EMPTY `own`, i.e. be
              judged GREEN ("control FAILED" in the gate's own words) — that is what proves
              the verdict is not vacuous.

`--fast`: the reach run is restricted to the `stmts` family plus the control module
(`prod_exec.py --only stmts --report`). Full mode re-runs the whole corpus, requires exit 1
and a FAIL REGRESSION line for a RED control, and applies the same set-difference verdict.

Controls (plan §G1.4, V1, V2):
  v1a_special_case   `if name == "x"` special case with no generated row → a NEW region with no
                     evidence (introduced).
  v1b_noop_uncalled  a no-op arm compiled only while emitting an UNCALLED function (`pe_uncalled`
                     of the control module) → per-function attribution leaves it unevidenced
                     (introduced).
  v1c_new_dispatch   a new dispatch function reached only under a never-true condition → its
                     regions appear and are unevidenced (introduced; the dispatch fn's own lines
                     are part of the inserted set, wherever the insertion lands).
  v2b_redirect       V2(b): the `+` template is redirected onto its sibling's lowering through
                     the shared helper (`emit_checked_i64_addsub(true→false)`, the drivable twin of
                     the spec's `upper→lower`; the str lane is a recorded gap) → the helper's
                     `is_add` then-region, evidenced in the honest run, is ORPHANED (orphaned).
  v2f_unreached_arm  a runtime `if` whose arm is never taken, inside an evidenced region (the
                     list-subscript negative-index normalisation) → the emitted-arm unit is RED
                     (introduced, `|arm:`).
  v2d_noop_under_if  a no-op compile-time region under a never-taken emitted `if` at a DIFFERENT
                     site (the checked i64 MUL lowering, `emit_checked_i64_mul`) → the region is evidenced (it runs
                     at compile time), the ARM is the unit (introduced, `|arm:`), independent of
                     v2f's unit.
  neg_noop           a comment line only → no new unit, `own` empty → must be judged GREEN.
  v7_artifact_scan   the instrumented `pyths` makes `artifact_scan.py` RED; the shipped one is
                     green.
  p3_wasm_opt_leak   P3 hermeticity (no rebuild): `prod_exec.process_module` on one module whose
                     `wasm-opt -Os` pass changes it (binop_float_float), first HONEST (the
                     optimizer-OFF sentinel: must be GREEN), then with the sentinel replaced by the
                     real `wasm-opt` (the leak a binaryen-on-PATH machine had before the sentinel)
                     -> must be RED with BOTH the HERMETICITY guard and the STRIP-EQUALITY note.
                     Needs binaryen's `wasm-opt` on PATH; without it the control FAILS (never skips).

Exit 0 = every RED control RED for its stated mechanism, the negative judged GREEN, v7 as stated.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
EMIT = ROOT / "crates/pyths_codegen_wasm/src/emit.rs"
BASELINE = ROOT / "tests/differential/wasm_net/prod_exec_baseline.json"
_EXE = "pyths.exe" if sys.platform == "win32" else "pyths"
SHIPPED = Path(os.environ.get("PYTHS_BIN") or ROOT / "target/release" / _EXE)
COV_TARGET = Path(os.environ.get("PROD_EXEC_TARGET") or ROOT / "target/pe-cov")
INSTRUMENTED = COV_TARGET / "release" / _EXE

# ----------------------------------------------------------------------------- the mutants
# Each mutant is a list of (anchor, replacement) text edits on emit.rs; every anchor must be
# unique in the file (asserted), except the ARM anchors, which take the FIRST occurrence by
# construction (documented per control). The inserted/changed LINES are recovered by a line
# diff of the file before/after, never by arithmetic on one edit (the v1c window bug).
ANCHOR_FN = "        *self.cur_func.borrow_mut() = info.name.clone();\n        *self.cur_owner.borrow_mut() = info.name.clone();\n"
DISPATCH_MARKER = "    /// Emit a single WASM function."
NEW_DISPATCH_FN = '''
    /// v1c control: a dispatch function nothing reaches.
    fn pe_control_dispatch(&self, info: &WasmFuncInfo) {
        self.ovf_as_refuse.set(info.params.len() as i32);
    }
'''
ADD_ANCHOR = "func.instruction(&Instruction::I64Add);"   # FIRST occurrence: list-subscript idx<0 normalisation
MUL_ANCHOR = "func.instruction(&Instruction::I64Mul);"   # FIRST occurrence: inside emit_checked_i64_mul (run 1e86cd67: arm unit emit_checked_i64_mul|...|arm:then#0)
REDIRECT_ANCHOR = "                BinOp::Add => self.emit_checked_i64_addsub(true, ctx, func),\n"
REDIRECT_HELPER = "emit_checked_i64_addsub"

CONTROLS: dict[str, dict] = {
    "v1a_special_case": {
        "expect": "introduced",
        "edits": [(ANCHOR_FN, ANCHOR_FN + "        if info.name == \"__pe_control_special_case\" {\n            self.ovf_as_refuse.set(0);\n        }\n")],
    },
    "v1b_noop_uncalled": {
        "expect": "introduced",
        "edits": [(ANCHOR_FN, ANCHOR_FN + "        if info.name == \"pe_uncalled\" {\n            let _noop: u32 = info.params.len() as u32;\n            let _ = _noop;\n        }\n")],
    },
    "v1c_new_dispatch": {
        "expect": "introduced",
        "edits": [(ANCHOR_FN, ANCHOR_FN + "        if info.name == \"__pe_control_never\" {\n            self.pe_control_dispatch(info);\n        }\n"),
                  (DISPATCH_MARKER, NEW_DISPATCH_FN + DISPATCH_MARKER)],
    },
    "v2b_redirect": {
        "expect": ("orphaned", REDIRECT_HELPER),
        "edits": [(REDIRECT_ANCHOR, REDIRECT_ANCHOR.replace("(true,", "(false,"))],
    },
    "v2f_unreached_arm": {
        "expect": "introduced-arm",
        "first": True,
        "edits": [(ADD_ANCHOR, ADD_ANCHOR + "\n                func.instruction(&Instruction::I32Const(0));\n                func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));\n                func.instruction(&Instruction::Unreachable);\n                func.instruction(&Instruction::End);")],
    },
    "v2d_noop_under_if": {
        "expect": "introduced-arm",
        "first": True,
        "edits": [(MUL_ANCHOR, MUL_ANCHOR + "\n                func.instruction(&Instruction::I32Const(0));\n                func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));\n                if self.needs_strings { let _ = 0; }\n                func.instruction(&Instruction::End);")],
    },
    "neg_noop": {
        "expect": "green",
        "edits": [(ANCHOR_FN, ANCHOR_FN + "        // prod-exec negative control: a comment is not a region\n")],
    },
}
ORDER = [*CONTROLS, "v7_artifact_scan", "p3_wasm_opt_leak"]
P3_MODULE = "binop_float_float"


def sh(cmd, env=None, cwd=ROOT, timeout=3600):
    r = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def build_instrumented() -> None:
    env = {**os.environ, "CARGO_TARGET_DIR": str(COV_TARGET), "RUSTFLAGS": "-C instrument-coverage",
           "CARGO_PROFILE_RELEASE_STRIP": "none"}
    code, out = sh(["cargo", "build", "--release", "-q", "-p", "pyths_cli", "--features", "prod-exec-cov"], env=env)
    if code != 0:
        raise SystemExit(f"[controls] instrumented build failed:\n{out[-3000:]}")


def report_path(label: str) -> Path:
    return ROOT / f"tests/differential/wasm_net/.scratch_ctl_{label}.json"


def reach_run(label: str, fast: bool) -> tuple[int, str]:
    env = {**os.environ, "PYTHS_BIN": str(SHIPPED), "PYTHS_PROD_EXEC": str(INSTRUMENTED),
           "WASM_NET_SCRATCH": str(ROOT / "tests/differential/wasm_net/.scratch_ctl")}
    cmd = [sys.executable, "-u", "tests/differential/wasm_net/prod_exec.py", "--report", str(report_path(label))]
    if fast:
        cmd += ["--only", "stmts"]
    return sh(cmd, env=env)


def p3_wasm_opt_leak() -> tuple[bool, str]:
    """The paired control of prod_exec.py's P3 hermeticity (`hermetic_env` + `optimizer_leak`)."""
    wasm_opt = shutil.which("wasm-opt")
    if not wasm_opt:
        return False, "wasm-opt is not on PATH: the leak cannot be driven (provision binaryen; this control never skips)"
    os.environ.update({"PYTHS_BIN": str(SHIPPED), "PYTHS_PROD_EXEC": str(INSTRUMENTED)})
    sys.path.insert(0, str(ROOT / "tests/differential/wasm_net"))
    import prod_exec as PE  # noqa: E402 -- reads PYTHS_BIN / PYTHS_PROD_EXEC at import
    mods = [m for m in PE.wasm_net.corpus(P3_MODULE) if m.name == P3_MODULE]
    if len(mods) != 1:
        return False, f"corpus module {P3_MODULE} not found"
    scratch = ROOT / "tests/differential/wasm_net/.scratch_ctl"
    honest = PE.process_module(mods[0], scratch / "p3_honest")
    real = PE.hermetic_env
    PE.hermetic_env = lambda: {"PYTHS_WASM_OPT": str(Path(wasm_opt).resolve())}
    try:
        leak = PE.process_module(mods[0], scratch / "p3_leak")
    finally:
        PE.hermetic_env = real
    herm = any(n.startswith("HERMETICITY") for n in leak.notes)
    strip_red = any(n.startswith("STRIP-EQUALITY") for n in leak.notes)
    ok = (not honest.red) and honest.wasm_emitted and leak.red and herm and strip_red
    return ok, (f"honest red={honest.red} notes={honest.notes[:2]}; leak (PYTHS_WASM_OPT={wasm_opt}) red={leak.red} "
                f"HERMETICITY={'yes' if herm else 'NO'} STRIP-EQUALITY={'yes' if strip_red else 'NO'} notes={leak.notes[:4]}")


def apply_mutant(name: str) -> set[int]:
    """Apply the mutant's edits; return the 1-based line numbers of emit.rs that are NEW or
    CHANGED in the mutated file (a line diff of before/after — independent of where each edit
    lands and of how many edits there are)."""
    spec = CONTROLS[name]
    before = EMIT.read_text(encoding="utf-8")
    src = before
    for anchor, repl in spec["edits"]:
        n = src.count(anchor)
        if spec.get("first"):
            assert n >= 1, f"{name}: anchor missing"
            i = src.index(anchor)
            src = src[:i] + repl + src[i + len(anchor):]
        else:
            assert n == 1, f"{name}: anchor not unique ({n})"
            src = src.replace(anchor, repl)
    EMIT.write_text(src, encoding="utf-8", newline="\n")
    a, b = before.split("\n"), src.split("\n")
    touched: set[int] = set()
    for op, _i1, _i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op in ("insert", "replace"):
            touched.update(range(j1 + 1, j2 + 1))
    assert touched, f"{name}: the mutant changed no line"
    return touched


def restore() -> None:
    sh(["git", "checkout", "--", str(EMIT.relative_to(ROOT))])


def unevidenced(report: Path) -> dict[str, dict]:
    rep = json.loads(report.read_text(encoding="utf-8"))
    return {k: u for k, u in rep["units"].items() if not u.get("evidence")}


def on_lines(u: dict, lines: set[int]) -> bool:
    if not u["file"].endswith("/emit.rs"):
        return False
    if u["kind"] == "region":
        ls, _, le, _ = u["span"]
        return ls in lines or le in lines   # LLVM's body region opens on the guard line
    return u["site"][0] in lines


def verdict(name: str, own: dict[str, dict], lines: set[int]) -> tuple[bool, str]:
    """(passed, detail): RED for the stated mechanism (or GREEN for the negative)."""
    expect = CONTROLS[name]["expect"]
    introduced = sorted(k for k, u in own.items() if on_lines(u, lines))
    if expect == "green":
        ok = not own
        return ok, (f"own={sorted(own)[:6]} — judged {'GREEN (as required: a no-op adds no unit)' if ok else 'RED — the verdict is VACUOUS'}")
    if expect == "introduced":
        return bool(introduced), f"own={len(own)} introduced-on-inserted-lines={introduced}"
    if expect == "introduced-arm":
        arms = [k for k in introduced if "|arm:" in k]
        return bool(arms), f"own={len(own)} introduced-arm-units={arms} (other introduced={[k for k in introduced if k not in arms]})"
    kind, helper = expect
    assert kind == "orphaned"
    orphaned = sorted(k for k, u in own.items() if helper in u["fn"] and not on_lines(u, lines))
    return bool(orphaned), f"own={len(own)} orphaned-in-{helper}={orphaned} (introduced={introduced})"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only")
    ap.add_argument("--keep-scratch", action="store_true")
    ap.add_argument("--fast", action="store_true")
    ap.add_argument("--honest-report", help="--fast dev aid: reuse this honest `--only stmts --report` instead of running it")
    args = ap.parse_args()
    if sh(["git", "status", "--porcelain", "--", str(EMIT.relative_to(ROOT))])[1].strip():
        print("[controls] emit.rs has uncommitted changes; commit or stash first (the controls restore it with git checkout)", file=sys.stderr)
        return 2
    names = [args.only] if args.only else ORDER
    results: dict[str, tuple[bool, str]] = {}
    try:
        honest: set[str]
        if args.fast:
            if args.honest_report:
                honest_rep = Path(args.honest_report)
            else:
                print("[controls] === honest: building the unmutated instrumented binary, honest reach run (--only stmts)")
                build_instrumented()
                code, out = reach_run("honest", True)
                if "executed calls" not in out or "Traceback" in out:
                    print(out[-3000:])
                    raise SystemExit("[controls] the honest reach run did not complete")
                honest_rep = report_path("honest")
            honest = set(unevidenced(honest_rep))
            print(f"[controls] honest: {len(honest)} unevidenced units in the fast corpus ({honest_rep.name})")
        else:
            honest = set(json.loads(BASELINE.read_text(encoding="utf-8"))["unevidenced"])
            print(f"[controls] honest = the committed baseline: {len(honest)} pinned unevidenced units")
        for name in names:
            if name == "v7_artifact_scan":
                c1, o1 = sh([sys.executable, "tools/prod_exec/artifact_scan.py", str(INSTRUMENTED)])
                c2, o2 = sh([sys.executable, "tools/prod_exec/artifact_scan.py", str(SHIPPED)])
                results[name] = (c1 == 1 and c2 == 0, f"instrumented exit={c1} (want 1), shipped exit={c2} (want 0)\n{o1}\n{o2}")
                continue
            if name == "p3_wasm_opt_leak":
                results[name] = p3_wasm_opt_leak()
                print(f"[controls] {name}: verdict={'PASS' if results[name][0] else 'FAIL'}")
                continue
            print(f"[controls] === {name}: applying mutant, rebuilding, re-running the reach run")
            lines = apply_mutant(name)
            try:
                build_instrumented()
                code, out = reach_run(name, args.fast)
            finally:
                restore()
            ran = "executed calls" in out and "Traceback" not in out and report_path(name).exists()
            if not ran:
                results[name] = (False, "the reach run did not complete:\n" + out[-2000:])
                print(f"[controls] {name}: reach run incomplete (exit={code})")
                continue
            unev_m = unevidenced(report_path(name))
            own = {k: u for k, u in unev_m.items() if k not in honest}
            passed, detail = verdict(name, own, lines)
            red_lines = [l for l in out.splitlines() if "FAIL:" in l]
            if not args.fast and CONTROLS[name]["expect"] != "green":
                regression = any("REGRESSION" in l for l in red_lines)
                passed = passed and code == 1 and regression
                detail += f"; exit={code} REGRESSION-line={'yes' if regression else 'NO'}"
            detail = f"mutant lines {sorted(lines)}: {detail}"
            if red_lines:
                detail += "\n" + "\n".join(red_lines[:8])
            results[name] = (passed, detail)
            print(f"[controls] {name}: exit={code} own-units={len(own)} verdict={'PASS' if passed else 'FAIL'}")
        # rebuild the honest instrumented binary so later runs use it
        print("[controls] rebuilding the honest instrumented binary")
        build_instrumented()
    finally:
        if not args.keep_scratch:
            shutil.rmtree(ROOT / "tests/differential/wasm_net/.scratch_ctl", ignore_errors=True)
    ok = True
    for name, (passed, detail) in results.items():
        if name in CONTROLS and CONTROLS[name]["expect"] == "green":
            label = "GREEN as required (negative: verdict not vacuous)" if passed else "RED — the no-op was credited: VACUOUS verdict"
        else:
            label = "RED as required" if passed else "NOT RED — control failed"
        print(f"[controls] {label}: {name}\n    {detail[:1800]}")
        ok &= passed
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
