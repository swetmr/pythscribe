#!/usr/bin/env python3
"""LINC: the paired negative controls of the generated sweep (plans/PLAN_LINC.md §5.2). Each control plants ONE fault in
the tree's runtime (a text mutation, restored byte for byte), runs the small shard of the sweep that owns the faulted
property through DIFFKIT, and requires the named cells to turn RED with the named verdict. The unfaulted shard is
required GREEN first.

    PYTHS_ORACLE_PYTHON="py -3.14" py -3.14 tests/linc/controls.py            every control (exit 1 if one stays green)
    PYTHS_ORACLE_PYTHON="py -3.14" py -3.14 tests/linc/controls.py --h5       print the proposed H5 pairing rows

The runtime faults are seen by the `compile` lane (it loads the tree's runtime); the `run` lane's runtime is inside
the binary, so its cells are not required to move.
Not planted here (they need a faulted BINARY; listed in plans/LINC_V1_status.md): `linc_lower_offtable`,
`linc_star_tableonly`. `linc_overrefuse` is planted in the generated runtime twin (restored byte for byte). `linc_facade_leak` is G3's control N3 (tests/linc/test_gen_linc.py): the gate at the attribute
authority answers a leaked name ABSENT, so the sweep alone cannot see a facade leak.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import verdicts  # noqa: E402
from diffkit import core  # noqa: E402  (verdicts put tests/differential on sys.path)

RT = REPO / "runtime" / "src" / "runtime.js"
CLS = REPO / "runtime" / "src" / "classes.js"
LT = REPO / "runtime" / "src" / "linc_table.js"
SHARD = {"LINC_CELLS": "dyn",
         "LINC_OWNERS": r"^A\.(math|sys)$|^T\.(list|dict|function|instance:itertools\.chain)$|^K\.collections\.deque$"}

# (id, file, anchor (unique), replacement, the property it breaks, id-substring of the cells that must turn RED,
#  the verdicts that count as RED)
CONTROLS = [
    # (anchors below follow #621 I19 / excm46h: pyPrivateAttr takes the gate too, and host calls go through __pyFnCall)
    ("linc_guard_off", RT,
     "    // THE admission decision of a dynamic read, before any lookup arm (host pre-arms included).\n"
     "    const g = __lincGate(obj, name, strict);\n",
     "    // THE admission decision of a dynamic read, before any lookup arm (host pre-arms included).\n"
     "    const g = __LINC_GO; // FAULT linc_guard_off\n",
     "R1b: every dynamic read consults the table", "A:sys:getsizeof:P", ("THIRD-ANSWER",)),
    ("linc_host_fallthrough", RT,
     "        && !Object.prototype.hasOwnProperty.call(obj, name) && __lincStored(obj.__pyboundfunc__, name)) return __LINC_GO;\n"
     "    return __lincAbsent(obj, owner, name, strict);\n",
     "        && !Object.prototype.hasOwnProperty.call(obj, name) && __lincStored(obj.__pyboundfunc__, name)) return __LINC_GO;\n"
     "    return __LINC_GO; // FAULT linc_host_fallthrough\n",
     "R1b: a JS host member of a builtin value is ABSENT", "T:list:entries:host:", ("THIRD-ANSWER",)),
    # the per-object attribute dictionary rule: an own HOST member of a function (`length`, `name`: own, not
    # enumerable) is not an attribute the program stored
    ("linc_dict_rule_any_own", RT,
     "    return d !== undefined && d.enumerable === true && !__pyFnCall(__pyExcHost(name.startsWith), name, \"__py\");\n",
     "    return d !== undefined; // FAULT linc_dict_rule_any_own\n",
     "R1b: only an attribute the program stored is read from the object's own dictionary", "T:function:length:host:",
     ("THIRD-ANSWER",)),
    # ... and the rule itself: a stored attribute of a function is read back (never ABSENT)
    ("linc_dict_rule_off", RT,
     "    if (__lincHasDict(owner) && __lincStored(obj, name)) return __LINC_GO;\n",
     "    // FAULT linc_dict_rule_off\n",
     "R1b: an attribute the program stored on a function / class object is read back", "T:function:linc_tag:stored:",
     ("THIRD-ANSWER", "EVICT")),
    # R3 is decided at BOTH class-creation authorities a `class` statement reaches (`__pySolidBase` before the host
    # `extends`, `__pyClassOpen` after it): the fault is planted at both (a list of (file, anchor, replacement))
    ("linc_base_before_resolve", [(CLS, "    __lincCheckBases(bases); // on the RESOLVED bases",
                                   "    __lincCheckBases(bases0); // FAULT linc_base_before_resolve"),
                                  (RT, "    __lincCheckBases(bases); // before the host `extends`",
                                   "    __lincCheckBases(bases0); // FAULT linc_base_before_resolve: before the host `extends`")],
     None, None,
     # (the faulted class statement builds the subclass, whose `__name__` EQUALS CPython's: the verdict of a
     # complement cell that answers instead of refusing is EXACT, DIFFKIT's XPASS)
     # (lincint: the witness is a base that is OFF axis K; `Counter` is admitted since lincint K1)
     "R3: the base decision runs on the RESOLVED bases", "K:-:collections.deque:P10",
     ("THIRD-ANSWER", "NOT-EXECUTED", "EXACT")),
    ("linc_presence_tableonly_dir", RT,
     "        if (o !== null && __pyFnCall(__pyExcHost(o.startsWith), o, \"module:\")) return __lincRefuse(\"A\", __pyFnCall(__pyExcHost(o.slice), o, 7), \"__dir__\");\n",
     "        if (o !== null && __pyFnCall(__pyExcHost(o.startsWith), o, \"module:\")) return Object.keys(x); // FAULT: the table's view\n",
     "R2: dir() of a module is never the table's names", "A:math:__dir__:P5", ("THIRD-ANSWER",)),
    ("linc_presence_tableonly_hasattr", RT,
     "            if (d === 0) return __lincRefuse(\"A\", mr[0], name);\n",
     "            if (d === 0) return __lincAbsent(obj, \"module:\" + mr[0], name); // FAULT: hasattr answers False\n",
     "R1b: hasattr of a complement name propagates the refusal", "A:sys:getsizeof:P4", ("THIRD-ANSWER",)),
    ("linc_presence_tableonly_vars", RT,
     "        if (o !== null && __pyFnCall(__pyExcHost(o.startsWith), o, \"module:\")) return __lincRefuse(\"A\", __pyFnCall(__pyExcHost(o.slice), o, 7), \"__dict__\");\n",
     "        if (o !== null && __pyFnCall(__pyExcHost(o.startsWith), o, \"module:\")) return __pyNewDict(); // FAULT: a table-only mapping\n",
     "R4: vars() of a module refuses", "A:math:__dict__:P13", ("THIRD-ANSWER",)),
    ("linc_overrefuse", LT, "        __LINC_BUILT[key] = r;\n    }\n    return r;\n",
     "        if (key === \"A:math\") r.pi = 0; // FAULT linc_overrefuse\n        __LINC_BUILT[key] = r;\n    }\n    return r;\n",
     "the table and the shipped decision agree: an ADMITTED name is not refused", "A:math:pi:P", ("EVICT",)),
    ("linc_stdlib_iterator_as_generator", RT,
     "        return lg === undefined ? \"generator\" : \"instance:\" + lg[1] + \".\" + lg[2];\n",
     "        return \"generator\"; // FAULT: a stdlib iterator instance answers as a generator\n",
     "R1b: a standard-library iterator instance is not CPython's `generator`", "T:instance_itertools.chain:send:host", ("THIRD-ANSWER", "EVICT")),
    ("linc_refusal_catchable", RT,
     "        Object.setPrototypeOf(PythscribeRefused, BaseException);\n"
     "        Object.setPrototypeOf(PythscribeRefused.prototype, BaseException.prototype);\n",
     "        Object.setPrototypeOf(PythscribeRefused, Exception); // FAULT linc_refusal_catchable\n"
     "        Object.setPrototypeOf(PythscribeRefused.prototype, Exception.prototype);\n",
     "§3.4: `except Exception` does not catch the refusal", ":E1", ("THIRD-ANSWER",)),
]


# the run-time arity check at the facade, on the CALL cells of `math` / `heapq`
# (`CA.dyn.*`: the callable as a value; `CA.star.*`: a `*` operand). Judged by `verdicts.call_verdict`.
# (operator: entries with a refused LOW bound whose in-range call RETURNS -- `eq`, `contains`, `not_`, `truth` -- the
# cells the in-range mutant must turn ARITY-WRONG; since linc4 the math / heapq low bounds raise CPython's own TypeError)
CALL_SHARD = {"LINC_CELLS": "call", "LINC_OWNERS": r"^A\.(math|heapq|operator)$", "LINC_CALL_OWNERS": r"^A\.(math|heapq|operator)$"}
CALL_CONTROLS = [
    ("linc_arity_facade_off", LT, "        if (n < min || (max !== null && n > max)) {\n",
     "        if (false) { // FAULT linc_arity_facade_off\n",
     "Q1: a call whose argument count CPython rejects is refused at the facade", ":CA.dyn.hi",
     ("ERR-SILENT", "ERR-DIFFERS", "VAL-SILENT")),
    ("linc_arity_facade_max_only", LT, "        if (n < min || (max !== null && n > max)) {\n",
     "        if (max !== null && n > max) { // FAULT linc_arity_facade_max_only\n",
     "Q1: the minimum is checked, not only the maximum", ":CA.star.lo", ("ERR-SILENT", "ERR-DIFFERS", "VAL-SILENT")),
    ("linc_arity_facade_refuses_in_range", LT, "        if (n < min || (max !== null && n > max)) {\n",
     "        if (n <= min || (max !== null && n > max)) { // FAULT linc_arity_facade_refuses_in_range\n",
     "Q1: a call in range is never refused for its count", ":CA.dyn.ok", ("ARITY-WRONG",)),
]


def call_key(cid: str) -> str:
    axis, owner, name, _pid = verdicts.entry(cid)
    return f"LINC:{axis}:{owner}.{name}"


def run_shard(out: Path, shard=None) -> dict:
    env = dict(os.environ, **(shard or SHARD))
    subprocess.run([sys.executable, str(REPO / "tests" / "differential" / "diffkit"), "run", "--gen",
                    str(REPO / "tests" / "differential" / "generators" / "linc.py"), "--out", str(out)],
                   env=env, capture_output=True, text=True, cwd=REPO)
    return core.load_results(out)


def reds(res: dict, needle: str, kinds) -> list[str]:
    return sorted(f"{cid} [{lane}] {verdicts.verdict(r)}" for (cid, lane), r in res.items()
                  if lane == "compile" and needle in cid and verdicts.verdict(r) in kinds)


def main(argv=None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if "--h5" in argv:
        for cid, f, _a, _r, prop, needle, kinds in CONTROLS:
            fn = "+".join(pf.name for pf, _x, _y in f) if isinstance(f, list) else f.name
            print(f"linc-binding | paired fault {cid} ({fn}) | {prop} | RED cells *{needle}* ({'/'.join(kinds)})")
        return 0
    bad = 0
    with tempfile.TemporaryDirectory(prefix="linc-controls-") as td:
        td = Path(td)
        base = run_shard(td / "base.json")
        allv = [verdicts.verdict(r) for (cid, _l), r in base.items() if not cid.endswith(core.STDOUT_SUFFIX)]
        red0 = [v for v in allv if v in ("THIRD-ANSWER", "NOT-EXECUTED", "ORACLE-ERROR", "EVICT")]
        print(f"[linc-controls] unfaulted shard: {len(allv)} case-lanes, red={len(red0)}")
        if red0 or not allv:
            print("[linc-controls] RED: the unfaulted shard is not green (or empty)")
            return 1
        for cid, f, anchor, repl, prop, needle, kinds in CONTROLS:
            plants = f if isinstance(f, list) else [(f, anchor, repl)]
            texts = {pf: pf.read_text(encoding="utf-8") for pf, _a, _r in plants}
            miss = [(pf.name, texts[pf].count(a)) for pf, a, _r in plants if texts[pf].count(a) != 1]
            if miss:
                print(f"[linc-controls] RED {cid}: an anchor does not occur exactly once: {miss}")
                bad += 1
                continue
            try:
                new = dict(texts)
                for pf, a, r in plants:
                    new[pf] = new[pf].replace(a, r)
                for pf, t in new.items():
                    pf.write_text(t, encoding="utf-8", newline="\n")
                got = reds(run_shard(td / f"{cid}.json"), needle, kinds)
            finally:
                for pf, t in texts.items():
                    pf.write_text(t, encoding="utf-8", newline="\n")
            if got:
                print(f"[linc-controls] {cid}: RED as required ({len(got)} cells), e.g. {got[0]}")
            else:
                print(f"[linc-controls] {cid}: STAYED GREEN -- the sweep does not see `{prop}`")
                bad += 1
        cbase = run_shard(td / "cbase.json", CALL_SHARD)
        cv = [verdicts.call_verdict(r, call_key(cid)) for (cid, _l), r in cbase.items()
              if not cid.endswith(core.STDOUT_SUFFIX)]
        cred = [v for v in cv if v in ("NOT-EXECUTED", "ORACLE-ERROR", "ARITY-WRONG", "VAL-SILENT", "VAL-HANG")]
        # (a side the runtime rejects loudly itself is not refused; a SILENT out-of-range cell must not exist here)
        left = [cid for (cid, _l), r in cbase.items() if ":CA." in cid and cid.endswith((".lo", ".hi"))
                and verdicts.call_verdict(r, call_key(cid)) == "ERR-SILENT"]
        print(f"[linc-controls] unfaulted call shard: {len(cv)} case-lanes, red={len(cred)}, "
              f"REFUSED-ARITY={cv.count('REFUSED-ARITY')}, silent arity cells={len(left)}")
        if cred or left or not cv or not cv.count("REFUSED-ARITY"):
            print("[linc-controls] RED: the unfaulted call shard is not green (or has no arity refusal)")
            return 1
        for cid, pf, anchor, repl, prop, needle, kinds in CALL_CONTROLS:
            text = pf.read_text(encoding="utf-8")
            if text.count(anchor) != 1:
                print(f"[linc-controls] RED {cid}: the anchor does not occur exactly once: {text.count(anchor)}")
                bad += 1
                continue
            try:
                pf.write_text(text.replace(anchor, repl), encoding="utf-8", newline="\n")
                res = run_shard(td / f"{cid}.json", CALL_SHARD)
                got = sorted(f"{c} [{lane}] {verdicts.call_verdict(r, call_key(c))}" for (c, lane), r in res.items()
                             if lane == "compile" and needle in c and verdicts.call_verdict(r, call_key(c)) in kinds)
            finally:
                pf.write_text(text, encoding="utf-8", newline="\n")
            if got:
                print(f"[linc-controls] {cid}: RED as required ({len(got)} cells), e.g. {got[0]}")
            else:
                print(f"[linc-controls] {cid}: STAYED GREEN -- the sweep does not see `{prop}`")
                bad += 1
        bad += l8_real_sweep(td)
        # #543: the dict-view escape sweep and its paired controls (tests/linc/view_escape.py)
        import view_escape  # noqa: E402
        bad += view_escape.gate()
        # `dir()` (CPython type_dir / merge_class_dict): the generated sweep and its paired controls (tests/linc/dir_sweep.py)
        import dir_sweep  # noqa: E402
        bad += dir_sweep.gate()
        # iterator lifetime across an early loop exit (CPython's FOR_LOOP exit pops the iterator only), and dict
        # membership judged by hook call count (dictitems_contains: one lookup): tests/linc/iter_lifetime.py,
        # tests/linc/hook_count.py
        import iter_lifetime  # noqa: E402
        bad += iter_lifetime.gate()
        import hook_count  # noqa: E402
        bad += hook_count.gate()
        # hash-index histories judged by hook call count (CPython's table: dummies, resizes, probe order), and the
        # iterator-close scan (no loop exit changes an iterator the program holds): tests/linc/hash_history.py,
        # tests/linc/iter_close_scan.py
        import hash_history  # noqa: E402
        bad += hash_history.gate()
        import iter_close_scan  # noqa: E402
        bad += iter_close_scan.gate()
        # stateful histories judged by the exact hook sequence (CPython's dict / set entry points ported as units),
        # with their mutants, and the operation-local state scan: tests/linc/hash_history_r5.py,
        # tests/linc/core_state_scan.py
        import hash_history_r5  # noqa: E402
        bad += hash_history_r5.gate()
        import core_state_scan  # noqa: E402
        bad += core_state_scan.gate()
        # the lookup restart's key identity and the set's table identity over replacement histories (delete / re-insert
        # of the same or an equal key, popitem, clear, raising and stateful comparisons), and sum's acquisition order,
        # each with its mutants: tests/linc/replacement_history.py, tests/linc/sum_order.py
        import replacement_history  # noqa: E402
        bad += replacement_history.gate()
        import sum_order  # noqa: E402
        bad += sum_order.gate()
    print("[linc-controls] " + ("FAIL" if bad else f"OK: {len(CONTROLS) + len(CALL_CONTROLS) + len(L8_CONTROLS)} "
                                 f"planted faults, {len(view_escape.FAULTS)} view-escape faults, "
                                 f"{len(dir_sweep.FAULTS)} dir() faults, {len(iter_lifetime.FAULTS)} iterator-lifetime "
                                 f"faults, {len(hook_count.FAULTS)} hook-count faults, {len(hash_history.FAULTS)} "
                                 f"hash-history faults, {len(iter_close_scan.PLANTS)} iterator-close plants, "
                                 f"{len(hash_history_r5.FAULTS)} history mutants, {len(core_state_scan.PLANTS)} "
                                 f"core-state plants, {len(replacement_history.FAULTS)} replacement-history mutants and "
                                 f"{len(sum_order.FAULTS)} sum-order mutants, each RED; "
                                 "L8 holds on the real sweep (the Lean kernel)"))
    return 1 if bad else 0


# ---- L8 on the REAL sweep (owner 2026-11-12: "require Lean real-sweep green") --------------------------------------
# THE authority is scripts/gen_linc_call_lean.py::gate: the cells it demands are the committed canonical manifest
# (tests/linc/call_manifest.json, pinned by count and sha256); a generator filter is refused; the generator's
# enumeration must equal the manifest key by key; the `call` + `ports` shards run on the shipped binary; every manifest
# key must be judged; and `lake env lean` decides L8 (verification/LincCall.lean) with a kernel-checked tally of 0
# rejected AND the manifest's per-entry coverage (`ManifestCovered` / `ManifestOnly`).
# Its paired controls: a planted WRONG OBSERVATION in the real cells (the kernel must reject it), and a planted fault in
# the shipped runtime that the sweep then observes (the math float-to-int conversion off: `math.floor(nan)` returns).
L8_SHARD = {"LINC_OWNERS": r"^A\.math$", "LINC_CALL_OWNERS": r"^A\.math$"}
MATH = REPO / "runtime" / "src" / "stdlib" / "math.js"
L8_CONTROLS = [
    ("l8_planted_wrong_value", "a returning cell's observation replaced by another value"),
    ("l8_planted_silent_accept", "a cell where CPython raises observed as a returned value"),
    ("l8_runtime_math_to_int_off", "the shipped runtime's float-to-int conversion of math.floor/ceil/trunc is off"),
    # the manifest's own controls (linc5): the coverage is not taken from what is judged
    ("l8_filter_refused", "the gate is run with a generator filter in its environment"),
    ("l8_generator_narrowed", "the generator enumerates fewer cells than the manifest"),
    ("l8_manifest_edited", "a key is removed from the manifest file (its pin no longer matches)"),
    ("l8_observation_deleted", "one observed cell is deleted from the results"),
    ("l8_entry_deleted", "every observed cell of one callable is deleted from the results"),
    ("l8_cell_replaced", "one observed cell is replaced by a cell with another id"),
]
L8_FILTER = {"LINC_ENTRIES": "^(?!abs$).*"}  # (the review's witness: 620 `abs` cells gone, above the old count floor)
L8_FAULT = ("function __mathToInt(v) {\n",
            "function __mathToInt(v) {\n    return v; // FAULT l8_runtime_math_to_int_off\n")


def l8_real_sweep(td: Path) -> int:
    sys.path.insert(0, str(REPO / "scripts"))
    import gen_linc_call_lean as L8  # noqa: E402
    bad = 0
    keep = {}
    if L8.gate(None, 12, keep):
        print("[linc-controls] RED: L8 does not hold on the real sweep (above)")
        bad += 1
    doc = keep.get("doc")
    if doc is None or not doc["cells"]:
        print("[linc-controls] RED: the real sweep produced no call cells")
        return bad + 1
    for cid, fault in (("l8_planted_wrong_value", "wrong_value"), ("l8_planted_silent_accept", "silent_accept")):
        planted = L8.plant(doc, fault)
        mirror = sum(v for k, v in L8.tally(L8.fold(planted)).items() if k.startswith("rejected"))
        ok, _out = L8.kernel_judge(planted, td, name=f"LincCallPlanted_{fault}")
        if mirror and not ok:
            print(f"[linc-controls] {cid}: RED as required (the mirror rejects {mirror} cell(s), the kernel refuses)")
        else:
            print(f"[linc-controls] {cid}: STAYED GREEN -- mirror rejected {mirror}, kernel accepted={ok}")
            bad += 1
    bad += l8_manifest_controls(L8, doc, td)
    text = MATH.read_text(encoding="utf-8")
    if text.count(L8_FAULT[0]) != 1:
        print("[linc-controls] RED l8_runtime_math_to_int_off: the anchor does not occur exactly once")
        return bad + 1
    try:
        MATH.write_text(text.replace(*L8_FAULT), encoding="utf-8", newline="\n")
        paths = L8.run_shards(td / "l8fault", ("call",), L8_SHARD) if (td / "l8fault").mkdir() is None else []
    finally:
        MATH.write_text(text, encoding="utf-8", newline="\n")
    fdoc = L8.from_results(paths)
    rej = {k: v for k, v in L8.tally(L8.fold(fdoc)).items() if k.startswith("rejected")}
    ok, _out = L8.kernel_judge(fdoc, td, name="LincCallRuntimeFault")
    if rej and not ok:
        print(f"[linc-controls] l8_runtime_math_to_int_off: RED as required ({rej}; the kernel refuses)")
    else:
        print(f"[linc-controls] l8_runtime_math_to_int_off: STAYED GREEN -- rejected {rej}, kernel accepted={ok}")
        bad += 1
    return bad


def l8_manifest_controls(L8, doc: dict, td: Path) -> int:
    """The paired controls of the canonical manifest: each must be RED."""
    import contextlib
    import io
    bad = 0

    def report(cid, red, what):
        nonlocal bad
        print(f"[linc-controls] {cid}: " + (f"RED as required ({what})" if red else f"STAYED GREEN -- {what}"))
        bad += 0 if red else 1

    # the gate under a filter: refused before anything is enumerated, run or judged
    old = dict(os.environ)
    out = io.StringIO()
    try:
        os.environ.update(L8_FILTER)
        with contextlib.redirect_stdout(out):
            rc = L8.gate(None, 0)
    finally:
        os.environ.clear()
        os.environ.update(old)
    report("l8_filter_refused", rc == 1 and "refuses a narrowed sweep" in out.getvalue(),
           out.getvalue().strip().split("\n")[0][:160])
    man, problems = L8.load_manifest()
    gaps = L8.manifest_vs_generator(man, L8.expected_cells(env_extra=L8_FILTER))
    report("l8_generator_narrowed", bool(gaps) and not problems, (gaps or ["no difference seen"])[0][:160])
    edited = td / "call_manifest_edited.json"
    edited.write_text(L8.manifest_text(set(sorted(man)[1:])), encoding="utf-8", newline="\n")
    _keys, problems = L8.load_manifest(edited)
    report("l8_manifest_edited", len(problems) == 2, "; ".join(problems)[:200] or "the pins accepted it")
    for cid, fault in (("l8_observation_deleted", "cell_deleted"), ("l8_entry_deleted", "entry_deleted"),
                       ("l8_cell_replaced", "cell_replaced")):
        planted = L8.plant(doc, fault)
        f = L8.fold(planted)
        gaps = L8.manifest_gaps(f)
        rejected = sum(v for k, v in L8.tally(f).items() if k.startswith("rejected"))
        ok, _out = L8.kernel_judge(planted, td, name=f"LincCallPlanted_{fault}")
        # (the cells that remain satisfy L8: the manifest's coverage alone must refuse the module)
        report(cid, bool(gaps) and not rejected and not ok,
               f"L8 rejects {rejected} cell(s); the manifest: {(gaps or ['covered'])[0][:100]}; kernel accepted={ok}")
    return bad


if __name__ == "__main__":
    raise SystemExit(main())
