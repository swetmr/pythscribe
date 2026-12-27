"""The prod_exec STABLE unit keys (`regions.KEY_SCHEME`, 2026-10-23), the function-level exclusions and the one-time
baseline migration (`tools/prod_exec/migrate_keys.py`).

Why: the 2026-10-22 corpus run reported 8571 REGRESSION + 7145 GONE units, of which 6849 differed ONLY by the Rust v0
impl-block index (`Ms1_` -> `Ms2_`: an impl block added above shifts every later block's methods), ~43 by the
whole-function ordinal of identical region text, and the rest were real.

SPOTs: the real `Ms1_`/`Ms2_` pair of that run is ONE stable name; a duplicate region inserted ABOVE in the function
keeps a later duplicate's key; the exclusion matches the excluded function and its closures only.
Paired controls (each must go RED if the mechanism is wrong): keyed on the legacy name the same pair DIFFERS (the
fixture really moves the impl index); two different traits / types / methods stay distinct; a synthetic impl-index
collision (two blocks defining the same method -- rustc rejects it, E0592, so only a fixture can make it) is NOT
collapsed, and without the fallback it would be; the legacy ordinal DOES re-key the later duplicate; `table_json_x`
and a generic instantiated with an excluded closure type are not excluded. PBT: over random functions made of
repeated region texts, the keys are always unique (no two regions ever share a key).

codex r1 (2026-10-29): B1 -- the migration transfers a pinned key only on a PROVEN identity (the function text
unchanged since the baseline's revision, or a text unique on both sides); codex's swapped-blocks scenario and the
deleted-twin scenario stay loud (GONE + REGRESSION), with the paired control that trusting the ordinal hides both.
The same weakness in the stable key itself (context-identical twins differ only by order) is closed for count
changes by the `/<n>` group size (stable-3): paired control, the same deletion without `/<n>` hands the pinned key
to the surviving twin. S2 -- `EXCLUDED_FNS` reachability: an excluded function with a positive count, and an entry
matching no function, fail (`regions.exclusion_problems`).
"""
from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path

import pytest

from _dev_tree import dev_only

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools" / "prod_exec"))

import regions as R  # noqa: E402
import migrate_keys as M  # noqa: E402

FILE = "crates/pyths_codegen_wasm/src/emit.rs"
TAB = "crates/pyths_codegen_wasm/src/numrepr_table.rs"
# the real pair of the 2026-10-22 run (GONE / REGRESSION lists): the same closure instantiation, impl index 1 vs 2
MS1 = ("_RINvMs1_NtC18pyths_codegen_wasm4emitNtNtC18pyths_codegen_wasm4emit11WasmEmitter14prescan_answerNCNvMs1_"
       "NtC18pyths_codegen_wasm4emitNtNtC18pyths_codegen_wasm4emit11WasmEmitter21prescan_for_iter_type0EC18pyths_codegen_wasm")
MS2 = MS1.replace("Ms1_", "Ms2_")
FOO_DISPLAY = "_RNvXs0_NtC1a1bNtNtC1a1b3FooNtNtC4core3fmt7Display3fmt"
FOO_DEBUG = "_RNvXs1_NtC1a1bNtNtC1a1b3FooNtNtC4core3fmt5Debug3fmt"
BAR_DISPLAY = "_RNvXs2_NtC1a1bNtNtC1a1b3BarNtNtC4core3fmt7Display3fmt"
FOO_NEW = "_RNvMs0_NtC1a1bNtNtC1a1b3Foo3new"
BAR_NEW = "_RNvMs1_NtC1a1bNtNtC1a1b3Bar3new"
FOO_NEW_2 = "_RNvMs1_NtC1a1bNtNtC1a1b3Foo3new"   # the synthetic E0592 collision partner of FOO_NEW
FOO_OLD = "_RNvMs0_NtC1a1bNtNtC1a1b3Foo3old"


def _export(funcs: list[tuple[str, str, list[tuple[int, int, int, int]]]], count: int = 1) -> dict:
    return {"data": [{"functions": [{"name": n, "filenames": [str(REPO / f)],
                                     "regions": [[*s, count, 0, 0, R.CODE_REGION] for s in spans]} for n, f, spans in funcs]}]}


def test_the_real_impl_index_pair_is_one_stable_name():
    for s in (MS1, MS2):
        R._V0(s).symbol()  # parses (a pass-through would make this vacuous)
    assert R.stable_v0(MS1) == R.stable_v0(MS2)
    assert "Ms1_" not in R.stable_v0(MS1) and R.stable_v0(R.stable_v0(MS1)) == R.stable_v0(MS1)  # idempotent


def test_control_the_legacy_name_keeps_the_impl_index():
    assert R.demangle(MS1) != R.demangle(MS2)  # the fixture really moves the impl index


@pytest.mark.parametrize("a,b", [(FOO_DISPLAY, FOO_DEBUG), (FOO_DISPLAY, BAR_DISPLAY), (FOO_NEW, BAR_NEW),
                                 (FOO_NEW, FOO_OLD)])
def test_control_different_traits_types_and_methods_stay_distinct(a, b):
    R._V0(a).symbol(), R._V0(b).symbol()
    assert R.stable_v0(a) != R.stable_v0(b)


def _collision_table():
    src = {FILE: ["fn new() { a }", "fn new() { a }"]}  # the SAME text: only the function name tells them apart
    funcs = [(FOO_NEW, FILE, [(1, 10, 1, 15)]), (FOO_NEW_2, FILE, [(2, 10, 2, 15)])]
    return R.regions_from_export(_export(funcs), {k: list(v) for k, v in src.items()})[0]


def test_an_impl_index_collision_is_not_collapsed():
    assert R.stable_v0(FOO_NEW) == R.stable_v0(FOO_NEW_2)  # the two DO collide on the stable name
    table = _collision_table()
    assert table.collisions == [R.stable_v0(FOO_NEW)]
    assert len({r.fn for r in table.regions}) == 2 and len({r.key for r in table.regions}) == 2


def test_control_without_the_fallback_two_functions_share_one_name(monkeypatch):
    monkeypatch.setattr(R, "_stable_names", lambda names: ({n: R.stable_v0(n) for n in names}, []))
    table = _collision_table()
    assert len({r.fn for r in table.regions}) == 1  # the fallback is what keeps them apart


BEFORE = ["fn f() {", "    if a {", "        Ok(())", "    }", "    if b {", "        Ok(())", "    }", "}"]
AFTER = ["fn f() {", "    if z {", "        Ok(())", "    }", "    if a {", "        Ok(())", "    }", "    if b {",
         "        Ok(())", "    }", "}"]
F = "_RNvNtC18pyths_codegen_wasm4emit1f"


def _blocks(lines):
    """The body, each `if` block and each `Ok(())` region of `lines` (1-based spans, end exclusive)."""
    spans = [(1, 9, len(lines), 2)]
    for i, ln in enumerate(lines, 1):
        if ln.strip().startswith("if "):
            spans.append((i, ln.index("{") + 1, i + 2, 6))
        if ln.strip() == "Ok(())":
            spans.append((i, 9, i, 15))
    return spans


def _key_of(lines, line_text, nth):
    table, _ = R.regions_from_export(_export([(F, FILE, _blocks(lines))]), {FILE: list(lines)})
    oks = sorted((r for r in table.regions if lines[r.ls - 1].strip() == "Ok(())"), key=lambda r: r.ls)
    return oks[nth], table


def test_a_duplicate_inserted_above_keeps_the_later_duplicate_key():
    before, tb = _key_of(BEFORE, "Ok(())", 1)  # the `Ok(())` under `if b`
    after, ta = _key_of(AFTER, "Ok(())", 2)
    assert before.key == after.key, (before.key, after.key)
    assert len({r.key for r in tb.regions}) == len(tb.regions) and len({r.key for r in ta.regions}) == len(ta.regions)


def test_control_the_legacy_ordinal_rekeys_it():
    before, _ = _key_of(BEFORE, "Ok(())", 1)
    after, _ = _key_of(AFTER, "Ok(())", 2)
    assert before.legacy != after.legacy  # the whole-function ordinal moved 1 -> 2: the old key went GONE


def test_a_unique_text_keeps_the_legacy_local_part():
    table, _ = R.regions_from_export(_export([(F, FILE, _blocks(BEFORE))]), {FILE: list(BEFORE)})
    body = next(r for r in table.regions if r.ls == 1)
    assert body.key.endswith("|0") and body.legacy.endswith("|0")


def test_pbt_keys_are_unique_over_random_functions():
    rng = random.Random(20261023)
    texts = ["Ok(())", "x", "return None;", "}", "a + b"]
    for _ in range(300):
        n = rng.randint(2, 30)
        lines = ["fn f() {"] + [("    " * rng.randint(1, 3)) + rng.choice(texts) for _ in range(n)] + ["}"]
        spans = [(1, 9, len(lines), 2)]
        for i in range(2, len(lines)):
            c = len(lines[i - 1]) - len(lines[i - 1].lstrip()) + 1
            spans.append((i, c, i, len(lines[i - 1]) + 1))
            if rng.random() < 0.3 and i + 2 < len(lines):
                spans.append((i, c, i + 2, 2))
        spans = sorted(set(spans))
        table, index = R.regions_from_export(_export([(F, FILE, spans)]), {FILE: list(lines)})
        keys = [r.key for r in table.regions]
        assert len(keys) == len(set(keys)) == len(spans), lines
        assert len(set(index.values())) == len(spans)


@pytest.mark.parametrize("name,qual", [
    ("_RNvNtC18pyths_codegen_wasm13numrepr_table10table_json", "table_json"),
    ("_RNCNvNtC18pyths_codegen_wasm13numrepr_table10table_json0B5_", "table_json"),          # a closure inside it
    ("_RNvMNtC18pyths_codegen_wasm13numrepr_tableNtB2_4Cell8channels", "Cell::channels"),    # a method
    ("_RNvNtC18pyths_codegen_wasm13numrepr_table9loud_pred", "loud_pred"),
])
def test_the_dump_helpers_are_excluded(name, qual):
    R._V0(name).symbol()
    assert R.excluded_fn(name, TAB) == qual


@pytest.mark.parametrize("name", [
    "_RNvNtC18pyths_codegen_wasm13numrepr_table12table_json_x",     # a longer name sharing the prefix
    "_RNvNtC18pyths_codegen_wasm13numrepr_table8classify",          # lowering code of the same file
    # a generic in-scope function instantiated with a CLOSURE TYPE of an excluded function stays in scope
    "_RINvNtC18pyths_codegen_wasm13numrepr_table6lookupNCNvNtC18pyths_codegen_wasm13numrepr_table10table_json0EB4_",
])
def test_control_only_the_excluded_functions_are_excluded(name):
    R._V0(name).symbol()
    assert R.excluded_fn(name, TAB) is None
    assert R.excluded_fn("_RNvNtC18pyths_codegen_wasm13numrepr_table10table_json", FILE) is None  # per FILE


# ----------------------------------------------------------------------------- the migration (B1: identity, not ordinal)

def _line_spans(lines):
    """The function envelope region plus one region per statement line (`x();`), 1-based, end exclusive."""
    spans = [(1, lines[0].index("{") + 1, len(lines), 2)]
    for i, ln in enumerate(lines, 1):
        s = ln.strip()
        if s.endswith(";"):
            c = len(ln) - len(ln.lstrip()) + 1
            spans.append((i, c, i, c + len(s)))
    return spans


def _table(name, lines):
    return R.regions_from_export(_export([(name, FILE, _line_spans(lines))]), {FILE: list(lines)})[0]


def _stmt(table, lines, text, nth=0):
    """The `nth` region (source order) whose text is the statement `text`."""
    return sorted((r for r in table.regions if r.ls == r.le and lines[r.ls - 1].strip() == text and r.cs > 1),
                  key=lambda r: r.ls)[nth]


def _report(table, evidenced=()):
    return {"key_scheme": R.KEY_SCHEME, "units": {
        r.key: {"kind": "region", "fn": r.fn, "file": r.file, "span": list(r.span()), "legacy": r.legacy,
                "evidence": "A:site" if r.key in evidenced else None} for r in table.regions}}


def _base(*regions):
    return {"unevidenced": {r.legacy: {"kind": "region", "fn": r.legacy.partition("|")[0], "file": FILE} for r in regions},
            "repins": []}


def _src(lines):
    return lambda f: "\n".join(lines) if f == FILE else None


def _migrate(base, old_lines, new_table, new_lines, evidenced=()):
    return M.migrate(base, _report(new_table, evidenced), _src(new_lines), _src(old_lines))


def _ratchet(out, new_table, evidenced):
    """(REGRESSION, STALE, GONE) of the next ratchet: the prod_exec set differences on the migrated pin set."""
    units = {r.key for r in new_table.regions}
    unev = units - set(evidenced)
    pinned = set(out["unevidenced"])
    return unev - pinned, (pinned & units) - unev, pinned - units


SWAP_OLD = ["fn f() {", "    if a {", "        tick();", "    }", "    if b {", "        tick();", "    }", "}"]
SWAP_NEW = ["fn f() {", "    if b {", "        tick();", "    }", "    if a {", "        tick();", "    }", "}"]


def _swap_world():
    """codex r1 B1: `a`'s tick() pinned (unevidenced), `b`'s covered; the blocks then SWAP and only `a` executes."""
    old, new = _table(F, SWAP_OLD), _table(F, SWAP_NEW)
    a_old, b_new, a_new = _stmt(old, SWAP_OLD, "tick();", 0), _stmt(new, SWAP_NEW, "tick();", 0), _stmt(new, SWAP_NEW, "tick();", 1)
    assert a_old.legacy == b_new.legacy  # the whole-function ordinal now names `b`'s tick: the trap
    evidenced = {r.key for r in new.regions if r is not b_new}  # only `a` executes (and the envelope)
    return old, new, a_old, a_new, b_new, evidenced


def test_b1_swapped_identical_blocks_are_not_transferred_and_stay_loud():
    old, new, a_old, a_new, b_new, evidenced = _swap_world()
    out, summary = _migrate(_base(a_old), SWAP_OLD, new, SWAP_NEW, evidenced)
    assert b_new.key not in out["unevidenced"]  # the exemption is NOT moved onto `b`
    assert summary["ambiguous_left_as_is"] == 1 and summary["ambiguous_keys"] == [a_old.legacy]
    regress, stale, gone = _ratchet(out, new, evidenced)
    assert regress == {b_new.key} and gone == {M.LEGACY_NS + a_old.legacy}  # LOUD: b lost coverage, the pin GONE
    p = summary["next_ratchet_preview_stable"]
    assert (p["regression"], p["gone"]) == (1, 1)


def test_control_b1_trusting_the_ordinal_hides_the_swap(monkeypatch):
    """The pre-fix rule (every ordinal match is an identity) moves `a`'s exemption onto `b`: 0 / 0 / 0, silent."""
    old, new, a_old, a_new, b_new, evidenced = _swap_world()
    monkeypatch.setattr(M, "proofs", lambda units, *a: {k: "ordinal" for k in units})
    out, summary = _migrate(_base(a_old), SWAP_OLD, new, SWAP_NEW, evidenced)
    assert b_new.key in out["unevidenced"]
    assert _ratchet(out, new, evidenced) == (set(), set(), set())


def test_b1_a_deleted_twin_is_not_transferred():
    """`a`'s tick() pinned, `b`'s covered; `a`'s block is DELETED: the survivor's ordinal is 0, the pinned one's."""
    new_lines = ["fn f() {", "    if b {", "        tick();", "    }", "}"]
    old, new = _table(F, SWAP_OLD), _table(F, new_lines)
    a_old, b_new = _stmt(old, SWAP_OLD, "tick();", 0), _stmt(new, new_lines, "tick();", 0)
    assert a_old.legacy == b_new.legacy  # the trap: the survivor inherits ordinal 0
    # ... and, the text now unique, the survivor's STABLE key is spelled like the pinned legacy key: a bare
    # "left as is" would land on it all the same (the `legacy:` quarantine is what makes it GONE)
    assert b_new.key == a_old.legacy
    evidenced = {r.key for r in new.regions if r is not b_new}
    out, summary = _migrate(_base(a_old), SWAP_OLD, new, new_lines, evidenced)
    assert summary["ambiguous_left_as_is"] == 1 and b_new.key not in out["unevidenced"]
    regress, _, gone = _ratchet(out, new, evidenced)
    assert regress == {b_new.key} and gone == {M.LEGACY_NS + a_old.legacy}


def test_control_b1_without_the_quarantine_the_refused_key_lands_on_the_survivor(monkeypatch):
    new_lines = ["fn f() {", "    if b {", "        tick();", "    }", "}"]
    old, new = _table(F, SWAP_OLD), _table(F, new_lines)
    a_old, b_new = _stmt(old, SWAP_OLD, "tick();", 0), _stmt(new, new_lines, "tick();", 0)
    evidenced = {r.key for r in new.regions if r is not b_new}
    monkeypatch.setattr(M, "LEGACY_NS", "")  # "left as is"
    out, summary = _migrate(_base(a_old), SWAP_OLD, new, new_lines, evidenced)
    assert summary["ambiguous_left_as_is"] == 1  # refused ...
    assert _ratchet(out, new, evidenced) == (set(), set(), set())  # ... and still silent


def test_b1_an_unchanged_function_transfers_by_body_proof():
    """The honest twin of the swap: nothing moved, `a` stays pinned under its stable key (the refusal is not blanket)."""
    old = _table(F, SWAP_OLD)
    a_old, a_new = _stmt(old, SWAP_OLD, "tick();", 0), _stmt(old, SWAP_OLD, "tick();", 0)
    evidenced = {r.key for r in old.regions if r is not a_new}
    out, summary = _migrate(_base(a_old), SWAP_OLD, old, SWAP_OLD, evidenced)
    assert set(out["unevidenced"]) == {a_new.key} and summary["proof_kinds"] == {"body": 1}
    assert _ratchet(out, old, evidenced) == (set(), set(), set())


def test_b1_a_text_unique_on_both_sides_transfers_by_unique_proof():
    old_lines = ["fn f() {", "    if a {", "        tick();", "    }", "}"]
    new_lines = ["fn f() {", "    z();", "    if a {", "        tick();", "    }", "}"]  # the function changed elsewhere
    old, new = _table(F, old_lines), _table(F, new_lines)
    t_old, t_new = _stmt(old, old_lines, "tick();"), _stmt(new, new_lines, "tick();")
    out, summary = _migrate(_base(t_old), old_lines, new, new_lines, ())
    assert set(out["unevidenced"]) == {t_new.key} and summary["proof_kinds"] == {"unique": 1}


def test_b1_migration_renames_the_impl_index_and_leaves_real_changes():
    lines = ["fn g() {", "    alpha();", "    beta();", "    beta();", "    gamma();", "}"]
    old, new = _table(MS1, lines), _table(MS2, lines)  # only the impl index moved (Ms1_ -> Ms2_)
    alpha, beta1, gamma = (_stmt(old, lines, "alpha();"), _stmt(old, lines, "beta();", 1), _stmt(old, lines, "gamma();"))
    base = _base(alpha, beta1, gamma)
    gone_key = f"{R.demangle(MS1)}|{FILE}|deadbeef0000|0"
    base["unevidenced"][gone_key] = {"kind": "region", "fn": R.demangle(MS1), "file": FILE}  # really GONE
    n = {t: _stmt(new, lines, t, k) for t, k in (("alpha();", 0), ("beta();", 0), ("gamma();", 0))}
    nb1 = _stmt(new, lines, "beta();", 1)
    evidenced = {r.key for r in new.regions if r.key not in (n["alpha();"].key, nb1.key)}  # gamma now evidenced
    out, summary = _migrate(base, lines, new, lines, evidenced)
    assert set(out["unevidenced"]) == {n["alpha();"].key, nb1.key, n["gamma();"].key, M.LEGACY_NS + gone_key}
    assert summary["transferred"] == 3 and summary["unmapped_left_as_is"] == 1 and summary["ambiguous_left_as_is"] == 0
    p = summary["next_ratchet_preview_stable"]
    assert (p["regression"], p["stale"], p["gone"]) == (0, 1, 1)  # gamma is now evidenced, the dead key is gone
    assert summary["same_report_legacy_keys"]["gone"] == 4  # without the migration every pinned key misses


def test_control_migration_refuses_a_collapse_a_second_run_and_a_wrong_source():
    lines = ["fn g() {", "    alpha();", "}"]
    old, new = _table(MS1, lines), _table(MS2, lines)
    a1 = _stmt(old, lines, "alpha();")
    base = _base(a1)
    base["unevidenced"][a1.legacy.replace("Ms1_", "Ms2_")] = {"kind": "region", "fn": "x", "file": FILE}
    with pytest.raises(SystemExit, match="collapse"):
        _migrate(base, lines, new, lines)
    with pytest.raises(SystemExit, match="already keyed"):
        M.migrate({"key_scheme": R.KEY_SCHEME, "unevidenced": {}}, _report(new), _src(lines), _src(lines))
    with pytest.raises(SystemExit, match="report is keyed"):
        M.migrate({"unevidenced": {}}, {"units": {}}, _src(lines), _src(lines))
    with pytest.raises(SystemExit, match="does not hash"):  # the report's spans read at the wrong revision
        M.migrate(_base(a1), _report(new), _src(["fn g() {", "    omega();", "}"]), _src(lines))


# ----------------------------------------------------------------------------- the key's own twins (stable-3 `/<n>`)

TWINS = ["fn f() {", "    if a {", "        g();", "        h();", "    }", "    if b {", "        g();", "        h();",
         "    }", "    if c {", "        g();", "        h();", "    }", "}"]
TWINS_DEL = TWINS[:1] + TWINS[5:]  # the `if a` block deleted


def test_stable3_a_deleted_context_identical_twin_rekeys_the_group():
    """Three `h();` with the same text, line prefix, line above and parent: they differ only by order. X (the first)
    is pinned, the others covered; X's block is deleted. The pinned key must go GONE (loud), never land on a survivor."""
    before, after = _table(F, TWINS), _table(F, TWINS_DEL)
    x = _stmt(before, TWINS, "h();", 0)
    assert x.key.endswith(".0/3")
    assert x.key not in {r.key for r in after.regions}
    assert {_stmt(after, TWINS_DEL, "h();", k).key.rsplit(".", 1)[1] for k in (0, 1)} == {"0/2", "1/2"}


def test_control_stable3_without_the_group_size_the_survivor_inherits_the_pin():
    before, after = _table(F, TWINS), _table(F, TWINS_DEL)
    strip = lambda k: re.sub(r"/\d+$", "", k)  # noqa: E731  (the stable-2 local part)
    x = strip(_stmt(before, TWINS, "h();", 0).key)
    assert x == strip(_stmt(after, TWINS_DEL, "h();", 0).key)  # stable-2: the next twin silently takes X's key


def test_stable3_an_unrelated_twin_change_keeps_the_other_groups():
    """The size only re-keys ITS group: the `g();` regions (distinct anchors: the `if` line above) keep their keys."""
    before, after = _table(F, TWINS), _table(F, TWINS_DEL)
    gb = {r.key for r in before.regions if TWINS[r.ls - 1].strip() == "g();" and r.cs > 1}
    ga = {r.key for r in after.regions if TWINS_DEL[r.ls - 1].strip() == "g();" and r.cs > 1}
    assert len(gb) == 3 and len(ga) == 2 and ga < gb


# ----------------------------------------------------------------------------- S2: EXCLUDED_FNS reachability

TJ = "_RNvNtC18pyths_codegen_wasm13numrepr_table10table_json"
LP = "_RNvNtC18pyths_codegen_wasm13numrepr_table9loud_pred"
CL = "_RNvNtC18pyths_codegen_wasm13numrepr_table8classify"
TAB_SRC = ["fn table_json() { a }", "fn loud_pred() { b }", "fn classify() { c }"]


def _excl_table(monkeypatch, counts, rules=("table_json", "loud_pred")):
    monkeypatch.setattr(R, "EXCLUDED_FNS", {TAB: {q: "test" for q in rules}})
    funcs = {"data": [{"functions": [
        {"name": n, "filenames": [str(REPO / TAB)], "regions": [[i + 1, 1, i + 1, 20, counts.get(n, 0), 0, 0, R.CODE_REGION]]}
        for i, n in enumerate((TJ, LP, CL))]}]}
    return R.regions_from_export(funcs, {TAB: list(TAB_SRC)})[0]


def test_s2_unexecuted_exclusions_are_green(monkeypatch):
    table = _excl_table(monkeypatch, {CL: 3})
    assert R.exclusion_problems(table) == []
    assert {r.ls for r in table.regions} == {3}  # the excluded functions' regions are still dropped


@pytest.mark.parametrize("count", [1, 100])
def test_s2_an_excluded_fn_that_executed_fails(monkeypatch, count):
    table = _excl_table(monkeypatch, {TJ: count, CL: 3})
    probs = R.exclusion_problems(table)
    assert len(probs) == 1 and "excluded fn now executed" in probs[0] and "::table_json" in probs[0], probs


def test_s2_an_exclusion_matching_no_function_fails(monkeypatch):
    table = _excl_table(monkeypatch, {}, rules=("table_json", "loud_pred", "ghost_dump"))
    probs = R.exclusion_problems(table)
    assert len(probs) == 1 and "matches no function" in probs[0] and "::ghost_dump" in probs[0], probs


@dev_only("tests/differential/wasm_net/evidence/prod_exec_stable_keys_dryrun_5ca7f88a.json")
def test_the_committed_dry_run_summary_matches_the_2026_10_22_profiles():
    """The committed P1 evidence (the dry run over the read-only 2026-10-22 profiles) is internally consistent."""
    p = REPO / "tests" / "differential" / "wasm_net" / "evidence" / "prod_exec_stable_keys_dryrun_5ca7f88a.json"
    s = json.loads(p.read_text(encoding="utf-8"))
    assert s["same_report_legacy_keys"]["gone"] == 7145 and s["same_report_legacy_keys"]["stale"] == 74
    assert s["pinned"] == 9911 == s["transferred"] + s["ambiguous_left_as_is"] + s["unmapped_left_as_is"]
    assert sum(s["proof_kinds"].values()) == s["transferred"]
    # every key not transferred is quarantined and goes GONE: nothing refused is hidden
    assert s["next_ratchet_preview_stable"]["gone"] == s["ambiguous_left_as_is"] + s["unmapped_left_as_is"]
