"""The property test of strict mode and run records: random calls over every entry the package has, compared with the
row outcome model.

For each call: how the recorded call ended is the model's; the calls recorded are the calls made; the runs of the body,
counted by the interpreter's own hook, are the model's `fallback` rows plus the recorded diagnostic runs; the compiled
module was entered when the call ended compiled or left a discarded attempt; every run of the body came through the one
place that may start one; and the result (value and type, or exception and message) is CPython's wherever the call
returned or raised the rule's exception.

`python tests/pythscribe/checks/strict/test_strict_property.py [--cases N] [--seed S]` prints the counts, and the places
of the engine that name the user's function (advice for a reader, not a check)."""
from __future__ import annotations

import collections
import hashlib
import random
import re
import sys
import tempfile
from itertools import product
from pathlib import Path

import pytest

import strict_harness as H
import strict_entries as S
import strict_contract
from strict_contract import KINDS, end_of, expected_host

from m3_common import engine_env  # noqa: F401 -- fixture

SEED, CASES = 791, 1500
Case = collections.namedtuple("Case", "entry rule policy skip kinds times")
POLICIES = ("raise", "python")
OWN_WARNINGS = {"WasmEngineFallbackWarning", "WasmGranularityWarning"}


def kinds_for(driver, rule, skip):
    kinds = [k for k in rule.values if k not in driver.without]
    if skip:  # the null rule skips a missing value; without it the rule is handed one
        kinds = [k for k in kinds if k != "unrep"] + ["null"]
    return kinds


def all_drivers():
    return {**S.drivers(), S.DECORATOR: S.DECORATED}


def random_cases(seed, n, drivers):
    rng = random.Random(seed)
    for _ in range(n):
        entry = rng.choice(sorted(drivers))
        d = drivers[entry]
        rule, skip, policy = rng.choice(d.rules), rng.choice(d.nulls), rng.choice(POLICIES)
        if entry == S.DECORATOR and not rule.compiles:
            policy = "python"
        kinds = kinds_for(d, rule, skip)
        length = 1 if d.one_value else rng.randint(1, 5)
        yield Case(entry, rule, policy, skip, tuple(rng.choice(kinds) for _ in range(length)), rng.randint(1, 2))


def check(case, driver, mods) -> list[str]:
    """What the build did that the model does not say, or CPython does not do."""
    fn = getattr(mods[case.entry == S.DECORATOR and case.policy == "raise"], case.rule.name)
    values = [case.rule.values.get(k) for k in case.kinds]
    one = driver.one_value
    typed = one or any(v is not None for v in values)
    bound = not (one and case.rule.name == "text_rule")
    want = expected_host(case.kinds, case.policy == "raise", case.rule.compiles, one, bound, typed)
    end = end_of(want, typed)

    def call():
        for _ in range(case.times - 1):
            try:
                driver.call(fn, values, case.policy, case.skip)
            except Exception:  # noqa: BLE001 -- judged on the last call
                pass
        return driver.call(fn, values, case.policy, case.skip)

    seen = H.observe(fn, call)
    wrong = []
    ends = {(r["entry"], r["ended"]) for r in seen.records}
    if ends != {(case.entry, end)}:
        wrong.append(f"recorded {sorted(ends)}, the model says {(case.entry, end)}")
    if any((r["key"] is None) != (r["ended"] not in ("refused", "fallback")) for r in seen.records):
        wrong.append("a key where there is none, or none where there is one")
    if sum(r["calls"] for r in seen.records) != case.times:
        wrong.append(f"{sum(r['calls'] for r in seen.records)} calls recorded, {case.times} made")
    rows = want.count("fallback") * case.times
    diagnostic = sum(r["diagnostic_runs"] for r in seen.records)
    if seen.body != rows + diagnostic:
        wrong.append(f"{seen.body} body runs observed, {rows} fallback rows and {diagnostic} diagnostic runs")
    if seen.outside:
        wrong.append(f"{seen.outside} body runs that did not come through `run_body`")
    discarded = sum(r["discarded_attempts"] for r in seen.records)
    if end in ("value", "raised", "fallback") and (seen.crossings > 0) != (end != "fallback" or discarded > 0):
        wrong.append(f"{seen.crossings} crossings for a call that ended {end} with {discarded} discarded attempts")
    if OWN_WARNINGS & set(seen.warned) and case.policy == "raise":  # (pandas and polars may warn on their own account)
        wrong.append(f"warned under strict: {seen.warned}")
    if end in ("value", "raised", "fallback"):
        plain = H.observe(fn, lambda: driver.plain(fn, values, case.skip)).out
        if not same(seen.out, plain):
            wrong.append(f"answered {seen.out!r}, CPython {plain!r}")
    elif seen.out[0] != "raise":
        wrong.append(f"a {end} call returned {seen.out!r}")
    return wrong


def same(a, b) -> bool:
    if a[0] != b[0]:
        return False
    if a[0] == "raise":
        return (a[1], a[3]) == (b[1], b[3])
    a, b = a[1], b[1]
    if type(a) is not type(b):
        return False
    if hasattr(a, "dtype"):
        return a.dtype == b.dtype and a.name == b.name and a.equals(b)
    return a == b


def run(seed, n, mods):
    drivers = all_drivers()
    wrong, per = [], collections.Counter()
    for case in random_cases(seed, n, drivers):
        per[case.entry] += 1
        for w in check(case, drivers[case.entry], mods):
            wrong.append(f"{case.entry} {case.rule.name} {case.policy} skip={case.skip} {case.kinds}: {w}")
    return wrong, per


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    return tmp_path_factory.mktemp("strict")


@pytest.fixture
def mods(engine_env, folder):  # noqa: F811
    """(the rules, the strict decorated rules)"""
    return H.load_rules(folder), H.load_rules(folder, H.STRICT_RULES, build=True)


def test_the_build_agrees_with_the_model(mods, allow_fallback):
    wrong, per = run(SEED, CASES, mods)
    assert set(per) == set(all_drivers()), "an entry was never drawn"
    assert not wrong, f"{len(wrong)} disagreements:\n" + "\n".join(wrong[:10])


def every_combination(mods):
    """Not drawn: every entry x rule x policy x null rule x one or two rows of every kind."""
    wrong, n = [], 0
    for entry, d in all_drivers().items():
        for rule, skip, policy in product(d.rules, d.nulls, POLICIES):
            if entry == S.DECORATOR and not rule.compiles and policy == "raise":
                continue
            for length in (1,) if d.one_value else (1, 2):
                for kinds in product(kinds_for(d, rule, skip), repeat=length):
                    n += 1
                    wrong += check(Case(entry, rule, policy, skip, kinds, 1), d, mods)
    return wrong, n


def test_every_combination_of_two_rows(mods, allow_fallback):
    wrong, n = every_combination(mods)
    assert n > 400 and not wrong, wrong[:10]


def test_control_one_fallback_recorded_as_compiled(mods, allow_fallback, monkeypatch):
    """The fault this test exists for: one fallback call recorded as compiled breaks the body-run equality."""
    from pythscribe import decorators as D

    real, turned = D._run_record, []

    def faulty(function, entry, ended, key=None, **kw):
        if ended == "fallback" and not turned:
            turned.append(function)
            ended, key = "value", None
        return real(function, entry, ended, key, **kw)

    monkeypatch.setattr(D, "_run_record", faulty)
    wrong, _ = run(SEED, 200, mods)
    assert turned and len(wrong) >= 1 and "the model says" in wrong[0], wrong[:3]


# ---------------------------------------------------------------- an exact `int` where the rule says `float`
def whole_for_float(seed, n, mods) -> list[str]:
    """Columns and single values of exact `int` handed to rules over `float`: the engine compiles the rule for the type it
    is given, so the answer is CPython's and the body does not run; a decorated kernel is compiled for the declared type
    alone, so there the value is not exact."""
    rng = random.Random(seed)
    edges = [0, 1, -1, 3, 10**6, 2**31, 2**52 + 1, 2**53 - 1, 2**53, 2**53 + 1, 2**62 + 1, 2**63 - 1, -2**63]
    drivers, wrong = all_drivers(), []
    entries = sorted(set(drivers) - {"engine.apply"})
    for _ in range(n):
        entry, policy = rng.choice(entries), rng.choice(POLICIES)
        d = drivers[entry]
        rule = {"engine.apply.rows": "row_inverse", "udf.polars.rows": "row_inverse", S.DECORATOR: "twice"}.get(entry, "float_rule")
        fn = getattr(mods[entry == S.DECORATOR and policy == "raise"], rule)
        values = [rng.choice([*edges, rng.randint(-2**63, 2**63 - 1), rng.randint(-1000, 1000)])
                  for _ in range(1 if d.one_value else rng.randint(1, 4))]
        if rule == "row_inverse":
            values = [v or 1 for v in values]
        seen = H.observe(fn, lambda: d.call(fn, values, policy, False))
        end = "value" if entry != S.DECORATOR else "refused" if policy == "raise" else "fallback"
        got = [(r["entry"], r["ended"]) for r in seen.records]
        ok = got == [(entry, end)] and seen.body == (end == "fallback") and seen.outside == 0
        ok = ok and (seen.out[2] == "argument-not-exact" if end == "refused" else
                     same(seen.out, H.observe(fn, lambda: d.plain(fn, values, False)).out))
        if not ok:
            wrong.append(f"{entry} {policy} {values}: {got}, {seen.body} body runs, {seen.out!r}")
    return wrong


WHOLE_CASES = 400


def test_an_exact_int_for_a_float(mods, allow_fallback):
    wrong = whole_for_float(SEED, WHOLE_CASES, mods)
    assert not wrong, f"{len(wrong)} of {WHOLE_CASES}:\n" + "\n".join(wrong[:10])


def test_control_an_exact_int_is_run_by_the_body(mods, allow_fallback, monkeypatch):
    from pythscribe.data import engine as E

    monkeypatch.setattr(E.WasmUdf, "_scalar", lambda self, data, args, kwargs: self._uncompiled("argument-not-exact", (data, *args), kwargs))
    wrong = whole_for_float(SEED, 60, mods)
    assert wrong and all(w.startswith("udf.scalar") for w in wrong)


# ---------------------------------------------------------------- the list of entries is the package's
def test_every_entry_of_the_package_is_driven():
    assert set(S.drivers()) == S.entries_of_the_package()


def test_control_an_entry_nobody_drives(monkeypatch):
    from pythscribe.data import engine as E

    monkeypatch.setitem(E.FALLBACK_ORACLE, "udf.list", lambda *a: None)
    assert set(S.drivers()) != S.entries_of_the_package()


def test_the_copy_is_the_model():
    """The contract these checks use is the model's text: pinned by digest, and compared with the model where it is."""
    text = Path(strict_contract.__file__).read_text(encoding="utf-8")
    cut = lambda s: s[s.index("KINDS = {"):s.index("}\n", s.index("KINDS = {")) + 2] + re.search(  # noqa: E731
        r"def expected_host\(.*?\n    return tuple\(out\)\n", s, re.S).group(0)
    assert hashlib.sha256(cut(text).encode()).hexdigest() == \
        "439c7eaa91f1cf636950f9c9a7ae14c75f7800376c2a79b3ab3ed1b029c418af"
    model = Path(__file__).resolve().parents[4] / "plans" / "p0spec" / "model" / "row_model.py"
    if model.exists():
        assert cut(model.read_text(encoding="utf-8")) == cut(text)
    assert set(KINDS) == {"ok", "null", "raise", "overflow", "unrep", "inexact", "badraise", "trap", "loop"}


if __name__ == "__main__":
    arg = lambda name, default: int(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default  # noqa: E731
    n_, seed_ = arg("--cases", CASES), arg("--seed", SEED)
    with tempfile.TemporaryDirectory() as tmp:
        both = H.load_rules(Path(tmp)), H.load_rules(Path(tmp), H.STRICT_RULES, build=True)
        wrong_, per_ = run(seed_, n_, both)
        more_, all_ = every_combination(both)
        whole_ = whole_for_float(seed_, WHOLE_CASES, both)
    print(f"seed {seed_}, cases {n_}: " + ", ".join(f"{e} {c}" for e, c in sorted(per_.items())))
    print(f"every combination of one or two rows: {all_}")
    print(f"an exact int where the rule says float: {WHOLE_CASES}, disagreements {len(whole_)}")
    wrong_ += more_ + whole_
    print(f"disagreements {len(wrong_)}")
    print("\n".join(wrong_[:20]))
    print("places that name the user's function: " + ", ".join(sorted(S.body_runners(S.engine_source()))))
    sys.exit(bool(wrong_))
