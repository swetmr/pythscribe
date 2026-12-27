#!/usr/bin/env python3
"""The A.4 string differential harness (spec 22-10-26-lib-a4-string-subset, plan A4-0 task 0.1; gate V-A4-0).

    python tests/pythscribe/strings/a4_harness.py [--seed N] [--rows-per-kernel N] [--mutant M] [--json FILE]

One run = generate (_a4gen) -> the generator assertions (branch counts, coverage, the pinned per-family row
counts) -> the reachability rule over every validation.md pairing (_a4reach) -> the four legs (_a4legs: CPython
3.14.7, the JS twin, the WASM kernel on wasmtime via the pip `@wasm`, the WASM kernel through the node glue) ->
INTEGRITY (rows loaded == rows run on each leg == rows compared, asserted before the verdict) -> the comparison:

  * CPython == the JS twin on every row (values; exception TYPES -- message texts are U-1.5's, V-A4-18), except the
    rows of a PINNED known-divergence class of the shipped JS runtime (KNOWN_JS_DIVERGENCES, empty today): those must
    still diverge (strict: a class that stops diverging is RED until it is unpinned);
  * every SPOT whose value validation.md states equals the live CPython value (a spec typo is a failure);
  * each WASM leg agrees with the ADMISSION expectation of this milestone (A4-0: every A.4 row REFUSED), and its
    positive control (a numeric kernel admitted today) is admitted with the right value -- a leg that cannot see an
    admission is a failure, never a vacuous "refused".

Mutants (the paired negative controls; each must turn the verdict RED with its named reason):
  ascii-only-generator | shrunk-corpus             (V-A4-0, the generator)
  unreachable-witness | cross-lowering-witness     (V-A4-0, the reachability rule; r1's M4 x 'abx'; section T 25)
  js-perturb | drop-row | blind-wasm-leg               (the comparator, integrity, a WASM leg's anti-vacuity)
  stale-pin | old-empty-needle-clamp                    (the strict known-divergence ratchet: re-pinning the FIXED
                                                         empty-needle class is an XPASS; re-judging its rows with the
                                                         old runtime's answer is a JS != CPython mismatch)
  lost-admission                                        (A4-R: an ADMITTED kernel's row reported refused is RED)
Exit: 0 GREEN, 1 RED, 2 a prerequisite is missing (named).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _a4gen as G  # noqa: E402
import _a4legs as L  # noqa: E402
import _a4reach as R  # noqa: E402

PINNED_COUNTS = HERE / "a4_pinned_counts.json"
MUTANTS = (*G.MUTANTS, *R.SELFTEST_PAIRINGS, "js-perturb", "drop-row", "blind-wasm-leg", "stale-pin",
           "old-empty-needle-clamp", "wrong-refusal-reason")
LEGS = ("cpython", "js", "wasmtime", "glue")
# The admission expectation of each WASM leg at this milestone. A4-0 admitted nothing; A4-R (plan R.7) admits, under
# an EXPLICIT request only (R-A4-70), the minimal set that exercises the representation: `str` params, `str` /
# `str | None` returns, literals, `len`, `==` / `!=`, `+`, `s[i]`, `return s`, calls between string functions. These
# are the kernels of the A4-0 corpus whose every str form is in that set (an A4-O / A4-F / MU3 form keeps its kernel
# refused, named). A helper-calling SPOT stays refused here: the legs compile its helper WITHOUT `@wasm` (automatic
# routing keeps a string helper on JS, R-A4-70), so its caller is demoted. A4-O / A4-F / A4-E extend this set.
ADMITTED_FAMILIES: frozenset = frozenset()
ADMITTED_KERNELS_A4R: frozenset = frozenset({
    # generated kernels
    "len", "getitem", "cmp_eq", "cmp_ne", "add",
    # SPOTs (V-A4-1 / V-A4-4 / V-A4-6 / V-A4-14 / V-A4-18 / V-A4-3 literals)
    "v6_getitem_e", "v6_getitem_neg", "v6_twin_getitem", "v18_index_ab", "v18_index_eb", "v1_loose_getitem",
    "v1_lying_cplen", "v3_lit_a", "v3_lit_b", "v14_len",
    "v4_identity_0", "v4_identity_1", "v4_identity_2", "v4_identity_3", "v4_identity_4",
})
# A4-F (plan F.2): the convert family -- str() / repr() / f-strings (!s, numeric !r, literal specs) / format() /
# str.format with a literal template -- and the V-A4-10 SPOTs
ADMITTED_KERNELS_A4F: frozenset = frozenset({
    "str_s", "fstr_s", "fstr_bang_s", "fspec_right", "fspec_center", "fspec_prec", "format_s", "strformat",
    "str_int", "fspec_int", "str_bool", "str_none", "str_float", "fspec_float",
    "v10_tie", "v10_2675", "v10_str01", "v10_repr1e16", "v10_repr1e5", "v10_group", "v10_pct", "v10_width_e",
    "v10_negzero",
})
# A4-O (plan O.1-O.3): every A.4 row of section 6.2 except "convert out" (A4-F), behind the ONE binder. A kernel
# that RETURNS a list[str] / tuple (`iter_list`, the split / partition kernels, `list_comp`) stays refused (D-A4: no
# list or tuple at a boundary); `iter_genexp` stays refused (`sum`); the MU3 arm `rsplit(None, 1)` and the binder's
# refusals stay refused; the helper-calling SPOTs stay refused (their helper is compiled without `@wasm`); the
# `try` / f-string flagship `clean_phone_s` is A4-E's (`ADMITTED_KERNELS_A4E`).
ADMITTED_KERNELS_A4O: frozenset = frozenset({
    # inspection
    "truth_bool", "truth_not", "truth_if", "truth_and", "truth_or", "slice2", "slice3", "slice_rev", "slice_from",
    "slice_to", "iter_loop", "isascii",
    # search
    "in", "not_in", "in_tuple", "in_list",
    *[f"{m}{k}" for m in ("find", "rfind", "index", "rindex", "count") for k in ("1", "2", "3", "_none")],
    *[f"{m}{k}" for m in ("startswith", "endswith") for k in ("1", "2", "3", "_tuple", "_tuple2")],
    # compare
    "cmp_lt", "cmp_le", "cmp_gt", "cmp_ge",
    # build
    "iadd", "mul", "rmul", "replace2", "replace3", "removeprefix", "removesuffix", "join_list", "join_tuple",
    "join_gen", "join_str", "join_empty", "strip_chars", "lstrip_chars", "rstrip_chars", "zfill",
    "ljust1", "ljust2", "rjust1", "rjust2", "center1", "center2",
    # other
    "ord", "isinstance_str", "isinstance_tuple", "list_display", "list_len_in", "split_index", "split_len",
    "split_in", "split_join", "append_grow", "list_truth", "tuple_display", "tuple_unpack", "tuple_in",
    # review r1 (B1 / OQ-A): list identity through a second holder across growth; `is None` / `is not None`
    "alias_grow_len", "alias_grow_elem", "alias_grow_back", "for_grow", "for_grow_last", "is_none", "is_not_none",
    # SPOTs
    "v6_astral_find", "v6_rev", "v6_center_fill", "v6_center_ab", "v6_center_eb", "v6_zfill", "v6_lt_e_f",
    "v6_lt_utf16", "v6_join_digits", "v6_twin_find_ax", "v6_find_e", "v6_twin_lt_ab", "v7_m4_red",
    "v7_m4_ascii_control", "v18_index_value", "v1_k_ab", "v1_k_eb", "v1_len_replace", "v1_propagated",
    "v22_split_last", "v22_append_1000", "v22_partition", "v22_in_tuple", "v22_m_a4", "v22_n_a4",
    *[f"v8_{x}_{t}" for x in ("startswith_tuple", "find_neg", "replace_count") for t in ("a", "e")],
    *[f"{x}_{t}{n}" for x in ("t3_find_empty", "t3_rfind_empty", "t3_count_empty", "t3_index_empty",
                              "t3_rindex_empty", "t4_startswith_empty", "t4_endswith_empty")
      for t, n0 in (("a", 3), ("e", 3)) for n in (n0, n0 + 1)],
    "t3_find_empty_end_a", "t3_find_empty_end_e",
    *[f"sS_mask_{i}" for i in range(8)],
})
# A4-E (plan E-3b / E-3c): try / except in a str kernel, `AttributeError` in its handler set. That admits exactly the
# flagship `clean_phone_s` of validation section S; the row values are then judged against CPython in `compare`.
ADMITTED_KERNELS_A4E: frozenset = frozenset({f"sS_clean_{i}" for i in range(8)})
ADMITTED_KERNELS: frozenset = (ADMITTED_KERNELS_A4R | ADMITTED_KERNELS_A4O | ADMITTED_KERNELS_A4F
                               | ADMITTED_KERNELS_A4E)
# A refusal counts only when it IS the admission's (`compile.rs::enforce_wasm_placement`, both WASM legs read it): a
# kernel refused by a toolchain failure, a compiler crash or a missing host is a failure of the leg, not "refused".
ADMISSION_REFUSAL = "cannot be honored"
# codex r1 S1's paired control: a SPOT whose validation.md value is None where CPython gives a value must go RED (the
# old `expect is not None` test read a stated None as "no expectation" and skipped six flagship SPOTs).
WRONG_NONE_SPOT = "sS_clean_0"
MUTANTS = (*MUTANTS, "wrong-none-spot")
# A4-R: an ADMITTED kernel's row reported refused (an admission that regressed, or a leg that lost it) is RED.
MUTANTS = (*MUTANTS, "lost-admission")


# ------------------------------------------------------------------------------------------------- known divergences
def _find_bounds(row):
    """(receiver, needle, start, end) of a find-family row, or None."""
    if row.lowering not in ("find", "rfind", "index", "rindex"):
        return None
    if row.spot is not None:
        b = getattr(row.spot, "bounds", None)
        return (row.args[0], *b) if b else None
    kid, a = row.kid, row.args
    if kid.endswith("1"):
        return a[0], a[1], None, None
    if kid.endswith("2"):
        return a[0], a[1], a[2], None
    if kid.endswith("3"):
        return a[0], a[1], a[2], a[3]
    if kid.endswith("_none"):
        return a[0], a[1], None, a[2]
    return None


def _empty_needle_past_len(row) -> bool:
    """CPython's rule (ADJUST_INDICES, then `end - start < len(sub)` -> not found): an EMPTY needle whose start lies
    beyond len(s) is not found (-1 / ValueError) even though end is clamped to len(s). The JS runtime's
    `__pyStrFind` used to clamp the start to len(s) first and answer len(s) (a silent wrong value; backlog_v0.2.11.md,
    "A4-0: str.find-family empty needle with start > len"). FIXED on fix/js-strfind-empty-needle: the class is no
    longer pinned; this selector names its rows for the `stale-pin` / `old-empty-needle-clamp` controls."""
    b = _find_bounds(row)
    if b is None:
        return False
    s, sub, start, end = b
    if sub != "":
        return False
    n = len(s)
    e = n if end is None else (min(end, n) if end >= 0 else max(end + n, 0))
    st = 0 if start is None else (start if start >= 0 else max(start + n, 0))
    return st > n and e == n


# name -> (row predicate, reason). Empty: the one class pinned at A4-0 (empty-needle-start-past-len) is fixed.
KNOWN_JS_DIVERGENCES: dict = {}
# The fixed class, kept as data for the strict-ratchet controls (re-pinning it must be an XPASS).
FIXED_JS_DIVERGENCES = {
    "empty-needle-start-past-len": (_empty_needle_past_len,
                                    "fixed: str.find/rfind/index/rindex('', start > len) answered len(s)"),
}


def _old_clamp_outcome(row):
    """The answer the pre-fix runtime gave on a row of the fixed class: the start clamped to len(s), then the empty
    needle 'found' there -- len(s) for find/rfind/index/rindex alike (index/rindex did not raise)."""
    return ("ok", ("i", str(len(row.args[0]))))


# ------------------------------------------------------------------------------------------------- comparison
def same(a, b) -> bool:
    if a[0] == "err" or b[0] == "err":
        return a[0] == b[0] == "err" and a[1] == b[1]
    return a == b


def py_outcome(v):
    """A Python value -> the decoded outcome shape the legs produce."""
    if isinstance(v, bool):
        return ("b", v)
    if v is None:
        return ("n",)
    if isinstance(v, int):
        return ("i", str(v))
    if isinstance(v, float):
        return ("f", repr(v))
    if isinstance(v, str):
        return ("s", v)
    if isinstance(v, tuple):
        return ("t", tuple(py_outcome(x) for x in v))
    if isinstance(v, list):
        return ("l", tuple(py_outcome(x) for x in v))
    raise TypeError(v)


@dataclass
class Verdict:
    problems: list = field(default_factory=list)
    pending: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    @property
    def green(self) -> bool:
        return not self.problems and not self.pending

    def as_json(self) -> dict:
        return {"green": self.green, "problems": self.problems, "pending": self.pending, "stats": self.stats}


def load_pins() -> dict:
    return json.loads(PINNED_COUNTS.read_text(encoding="utf-8"))


def generator_checks(corpus, seed, n, v: Verdict) -> None:
    v.problems += G.branch_problems(corpus)
    counts = G.family_counts(corpus)
    v.stats["family_rows"] = counts
    v.stats["rows"] = len(corpus.rows)
    v.stats["ascii_rows"] = sum(1 for r in corpus.rows if r.ascii)
    v.stats["non_ascii_rows"] = len(corpus.rows) - v.stats["ascii_rows"]
    v.stats["boundary_share"] = round(G.boundary_share(corpus), 4)
    pins = load_pins()
    if seed == pins["seed"] and n == pins["rows_per_kernel"]:
        for fam, want in pins["family_rows"].items():
            if counts.get(fam, 0) != want:
                v.problems.append(f"shrunk-corpus: family `{fam}` has {counts.get(fam, 0)} rows, pinned {want} "
                                  f"({PINNED_COUNTS.name})")
        if len(corpus.rows) != pins["rows"]:
            v.problems.append(f"row count {len(corpus.rows)} != the pinned {pins['rows']}")
    else:
        v.stats["pins"] = "not applicable (non-default seed / rows-per-kernel)"


def run(seed: int = G.SEED, n: int = G.ROWS_PER_KERNEL, mutant: str | None = None, legs=LEGS, work: Path | None = None,
        cache: dict | None = None) -> Verdict:
    """One harness run. `cache` (a dict) memoizes the legs' outcomes by (seed, n) so the comparator mutants re-judge
    the SAME executed outcomes (a mutant never re-runs the legs it does not touch)."""
    if mutant is not None and mutant not in MUTANTS:
        raise ValueError(f"unknown mutant {mutant!r} (one of {MUTANTS})")
    v = Verdict()
    corpus = G.build(seed, n, mutant if mutant in G.MUTANTS else None)
    generator_checks(corpus, seed, n, v)
    pairings = list(R.PAIRINGS)
    if mutant in R.SELFTEST_PAIRINGS:
        pairings.append(R.SELFTEST_PAIRINGS[mutant])
    v.problems += R.check(pairings)
    v.stats["pairings"] = len(pairings)
    if mutant in G.MUTANTS or mutant in R.SELFTEST_PAIRINGS:
        return v  # the generator / rule controls are judged before any leg runs
    key = (seed, n, tuple(legs))
    if cache is not None and key in cache:
        outs, pcs = cache[key]
    else:
        outs, pcs = execute(corpus, legs, work, v)
        if cache is not None and not v.pending:
            cache[key] = (outs, pcs)
    if v.pending:
        return v
    outs = {k: list(o) for k, o in outs.items()}
    pcs = dict(pcs)
    if mutant == "wrong-none-spot":  # the stated value becomes None; the executed outcomes are unchanged
        corpus.rows = [replace(r, spot=replace(r.spot, expect=None)) if r.rid == WRONG_NONE_SPOT else r
                       for r in corpus.rows]
    if mutant == "js-perturb":
        i = next(i for i, o in enumerate(outs["js"]) if o[0] == "ok" and o[1][0] == "i")
        outs["js"][i] = ("ok", ("i", str(int(outs["js"][i][1][1]) + 1)))
    if mutant == "drop-row":
        outs["js"] = outs["js"][:-1]
    if mutant == "blind-wasm-leg" and "wasmtime" in pcs:
        pcs["wasmtime"] = {"records": [{"mode": "fallback", "outcome": None, "why": "blind leg (mutant)"}]}
    if mutant == "wrong-refusal-reason" and "glue" in outs:
        outs["glue"][0] = ("refused", "compile", "error: internal compiler panic (mutant)")
    if mutant == "lost-admission" and "wasmtime" in outs:
        i = next(i for i, r in enumerate(corpus.rows) if r.kid in ADMITTED_KERNELS)
        outs["wasmtime"][i] = ("refused", "not-compilable", f"`@wasm` ... {ADMISSION_REFUSAL}: (mutant)")
    if mutant == "old-empty-needle-clamp" and "js" in outs:
        for i, r in enumerate(corpus.rows):
            if _empty_needle_past_len(r):
                outs["js"][i] = _old_clamp_outcome(r)
    compare(corpus, outs, pcs, v, known=FIXED_JS_DIVERGENCES if mutant == "stale-pin" else KNOWN_JS_DIVERGENCES)
    return v


def execute(corpus, legs, work, v: Verdict):
    rows = corpus.rows
    own = work is None
    work = Path(tempfile.mkdtemp(prefix="a4h_")) if own else Path(work)
    try:
        cmd, why = L.oracle_command()
        if cmd is None:
            v.pending.append(f"oracle: {why}")
            return {}, {}
        pyths, node = L.pyths_bin(), L.node_bin()
        if "js" in legs or "glue" in legs:
            if not pyths:
                v.pending.append("the `pyths` compiler (PYTHSCRIBE_PYTHS / target/release/pyths)")
            if not node:
                v.pending.append("node on PATH")
            if v.pending:
                return {}, {}
        outs, pcs = {}, {}
        outs["cpython"] = L.run_cpython(cmd, corpus, rows, work / "cpython")
        if "js" in legs:
            outs["js"] = L.run_js(pyths, node, corpus, rows, work / "js")
        if "wasmtime" in legs:
            outs["wasmtime"], pcs["wasmtime"] = L.run_wasmtime(corpus, rows, work / "wasmtime")
        if "glue" in legs:
            outs["glue"], pcs["glue"] = L.run_glue(pyths, node, corpus, rows, work / "glue")
        return outs, pcs
    finally:
        if own:
            shutil.rmtree(work, ignore_errors=True)


def compare(corpus, outs, pcs, v: Verdict, known: dict | None = None) -> None:
    pins = KNOWN_JS_DIVERGENCES if known is None else known
    rows = corpus.rows
    # INTEGRITY first: rows loaded == rows run on each leg == rows compared
    for leg, o in outs.items():
        if len(o) != len(rows):
            v.problems.append(f"INTEGRITY: {len(rows)} rows loaded, {len(o)} run on the {leg} leg")
        bad = [r.rid for r, x in zip(rows, o) if x[0] == "harness"]
        if bad:
            v.problems.append(f"INTEGRITY: the {leg} leg could not run {len(bad)} rows (first {bad[0]}: "
                              f"{o[[r.rid for r in rows].index(bad[0])][1][:300]})")
    if v.problems:
        return
    py = outs["cpython"]
    compared = 0
    stats = {"js_equal": 0, "js_known": {}, "spot_expect_checked": 0, "wasm_refused": {}, "wasm_admitted": {}}
    for i, r in enumerate(rows):
        compared += 1
        a = py[i]
        sp = r.spot
        if sp is not None and (sp.expect is not G._NA or sp.expect_exc):  # a stated None is checked (S1)
            stats["spot_expect_checked"] += 1
            if sp.expect_exc:
                if not (a[0] == "err" and a[1] == sp.expect_exc):
                    v.problems.append(f"SPOT {r.rid} ({sp.row}): CPython gave {a!r}, validation.md states "
                                      f"{sp.expect_exc}")
            elif a != ("ok", py_outcome(sp.expect)):
                v.problems.append(f"SPOT {r.rid} ({sp.row}): CPython gave {a!r}, validation.md states {sp.expect!r}")
        if "js" in outs:
            b = outs["js"][i]
            known = next((name for name, (pred, _) in pins.items() if pred(r)), None)
            if known is not None:
                stats["js_known"][known] = stats["js_known"].get(known, 0) + 1
                if same(a, b):
                    v.problems.append(f"JS twin XPASS {r.rid}: the pinned divergence `{known}` no longer diverges -- "
                                      f"unpin it (KNOWN_JS_DIVERGENCES)")
            elif same(a, b):
                stats["js_equal"] += 1
            else:
                v.problems.append(f"JS twin != CPython on {r.rid} [{r.family}/{r.lowering}] args="
                                  f"{_short(r.args)}: cpython={_short(a)} js={_short(b)}")
        for leg in ("wasmtime", "glue"):
            if leg not in outs:
                continue
            c = outs[leg][i]
            want_admitted = (r.family in ADMITTED_FAMILIES or r.kid in ADMITTED_KERNELS) and r.admitted
            if c[0] == "refused":
                stats["wasm_refused"][leg] = stats["wasm_refused"].get(leg, 0) + 1
                if ADMISSION_REFUSAL not in c[2] or (leg == "wasmtime" and c[1] != "not-compilable"):
                    v.problems.append(f"{leg}: {r.rid} refused for a reason that is not the admission's "
                                      f"(`{ADMISSION_REFUSAL}`): {_short(c)}")
                if want_admitted:
                    v.problems.append(f"{leg}: {r.rid} refused, but its family is admitted at this milestone ({c})")
            else:
                stats["wasm_admitted"][leg] = stats["wasm_admitted"].get(leg, 0) + 1
                if not want_admitted:
                    v.problems.append(f"{leg}: {r.rid} was ADMITTED to WASM but this milestone's admission refuses "
                                      f"it (the admission moved without the harness: {_short(c)})")
                elif not same(a, c):
                    v.problems.append(f"{leg} != CPython on {r.rid}: cpython={_short(a)} wasm={_short(c)}")
    stats["rows_compared"] = compared
    if compared != len(rows):
        v.problems.append(f"INTEGRITY: {len(rows)} rows loaded, {compared} compared")
    # the WASM legs' positive controls (anti-vacuity: a leg that refuses everything proves nothing)
    if "wasmtime" in pcs:
        recs = pcs["wasmtime"].get("records") or []
        if not recs or any(rc.get("mode") != "server" or rc.get("outcome") != L.POSITIVE_CONTROL[3] for rc in recs):
            v.problems.append(f"wasmtime: the positive control `{L.POSITIVE_CONTROL[0]}` was not admitted / wrong "
                              f"({recs}) -- the leg cannot see an admission, so its 'refused' rows prove nothing")
    if "glue" in pcs:
        if pcs["glue"].get("outcome") != L.POSITIVE_CONTROL[3]:
            v.problems.append(f"glue: the positive control `{L.POSITIVE_CONTROL[0]}` was not admitted / wrong "
                              f"({pcs['glue']}) -- the leg cannot see an admission")
    v.stats.update(stats)


def _short(x, n=240) -> str:
    s = repr(x)
    return s if len(s) <= n else s[:n] + "..."


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--seed", type=int, default=G.SEED)
    ap.add_argument("--rows-per-kernel", type=int, default=G.ROWS_PER_KERNEL)
    ap.add_argument("--mutant", choices=MUTANTS)
    ap.add_argument("--legs", default=",".join(LEGS))
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    v = run(a.seed, a.rows_per_kernel, a.mutant, tuple(x for x in a.legs.split(",") if x))
    js = v.as_json()
    if a.json:
        a.json.write_text(json.dumps(js, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    for k, val in v.stats.items():
        print(f"[a4-harness] {k}: {val}")
    for p in v.pending:
        print(f"[a4-harness] PENDING {p}")
    for p in v.problems[:60]:
        print(f"[a4-harness] RED {p}")
    print(f"[a4-harness] {'GREEN' if v.green else 'PENDING' if not v.problems else 'RED'}"
          f"{' (mutant ' + a.mutant + ')' if a.mutant else ''}: {len(v.problems)} problem(s)")
    return 0 if v.green else 2 if not v.problems else 1


if __name__ == "__main__":
    sys.exit(main())
