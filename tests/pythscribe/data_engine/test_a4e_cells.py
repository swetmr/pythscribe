"""A.4 A4-E V-A4-11 (R-A4-20..R-A4-23; the R-A2-5a string cells inherited verbatim; decision Q3): an engine `str` lane
behaves as the OBSERVED object -- the str value, pandas-3 `str`'s float `nan`, `object`'s `None`, `string`'s `pd.NA`
-- raising OR returning exactly as CPython, through the shipped path (`Series.map(engine=wasm)`, the release pyths,
wasmtime) against `engine="python"`. Every cell x kind is equal to the oracle (value + type + dtype, or the same raised
type and CPython's own message) or is one of the LOUD refusals the contract names (`CONTRACT_REFUSALS`: the
NA-propagating cells, D-3; returning a nan / NA object through a `str` result lane, plan OQ-E2) -- never a value.

Paired controls (compiler / runtime mutants, each RED on its named SPOT): annotation-trust, missing-is-falsy,
nan-as-none, operand-collapsed, over-refusal; review a4e r1 B1 / B2: both-missing-raises, cell-at-read.

The operand grid and its PBT (the review's root fix): every operator x every pair of operand kinds (str, nan, None,
pd.NA) x an operand that raises, inside and outside `try`, row by row against CPython. A row is equal to CPython, or
refused by name and only where the contract says (`CONTRACT_REFUSED`, D-3 / OQ-E2), or the kernel is refused at compile
time by name; each list carries a floor, so the grid cannot pass by refusing.
"""
from __future__ import annotations

import math
import os
import random

import pytest

import a4e_kernels as K
from m3_common import engine_apply_rows, engine_map, compiler_fault, engine_env  # noqa: F401 -- fixtures

pd = pytest.importorskip("pandas")

VALUES = ["ab", "", "é𝔸", "m", "a-b"]
KINDS = {"nan": ("str", math.nan), "None": (object, None), "NA": ("string[python]", pd.NA)}

# (cell, kind) -> the refusal reason the contract makes LOUD for the missing row (never a value)
CONTRACT_REFUSALS = {
    ("c_add", "NA"): "na-operation",  # pd.NA + "x" propagates NA (D-3)
    ("c_lt", "NA"): "na-operation",  # pd.NA < "m" propagates NA (D-3)
    ("c_eq", "NA"): "na-operation",  # pd.NA == "" propagates NA (D-3)
    ("c_ne", "NA"): "na-operation",
    ("c_self_eq", "NA"): "na-operation",
    ("c_return", "nan"): "output-unrepresentable",  # a float nan through a `str | None` result lane (OQ-E2)
    ("c_return", "NA"): "output-unrepresentable",
}


def outcome(fn):
    try:
        r = fn()
        return ("ok", str(r.dtype), [(type(x).__name__, "nan" if isinstance(x, float) and math.isnan(x) else x)
                                     for x in r.tolist()])
    except Exception as e:  # noqa: BLE001
        return ("err", type(e).__name__, str(e) if not hasattr(e, "reason") else getattr(e, "reason"))


def _case(f, dtype, v):
    from pythscribe import wasm

    s = pd.Series([v, VALUES[0]], dtype=dtype)
    # strict: the cells judge the COMPILED kernel; under the default fallback a returned missing value
    # (`output-unrepresentable`) now runs CPython instead (OQ2 (b), test_e3_fallback_contract.py)
    return outcome(lambda: engine_map(s, f, engine=wasm(fallback="raise"))), outcome(lambda: s.map(f))


@pytest.mark.parametrize("kind", list(KINDS))
@pytest.mark.parametrize("name", sorted(K.CELLS))
def test_every_cell_on_every_kind_equals_cpython_or_is_the_named_refusal(engine_env, name, kind):
    f = K.CELLS[name]
    dtype, miss = KINDS[kind]
    checked = 0
    for v in VALUES + [miss]:
        got, want = _case(f, dtype, v)
        refusal = CONTRACT_REFUSALS.get((name, kind)) if v is miss else None
        if refusal is not None:
            assert got[0] == "err" and got[1] == "WasmEngineRefusal" and got[2] == refusal, (name, kind, got, want)
        else:
            assert got == want, (name, kind, v, got, want)
        checked += 1
    assert checked == len(VALUES) + 1


def test_the_cell_table_is_not_shrunk():
    """Anti-vacuity: the table covers every R-A2-5a string row (truthiness, not, ==, ==self, is None, str(),
    f-string, container in, str in, and / or, len, a method, +, ordering) plus indexing / slicing / iteration / ord /
    isinstance / return and the T7 intermediates."""
    assert len(K.CELLS) == 32
    assert len(K.OPERAND_CELLS) == 18


# ---- review a4e r1 B1 / B2: the reproductions, each equal to CPython or a named refusal -------------------------------
# the rows of `f1` / `up` whose CPython result is not a str, on a `str` result lane (OQ-E2), and NA-propagation (D-3)
OPERAND_REFUSALS = {("f1", "nan"): "output-unrepresentable", ("up", "nan"): "output-unrepresentable",
                    ("f1", "NA"): "na-operation", ("f2", "NA"): "na-operation", ("f3", "NA"): "na-operation",
                    ("f4", "NA"): "na-operation", ("kind_arm", "NA"): "na-operation",
                    ("kind_arm_isinstance", "NA"): "na-operation"}


@pytest.mark.parametrize("kind", list(KINDS))
@pytest.mark.parametrize("name", sorted(K.OPERAND_CELLS))
def test_review_reproductions_equal_cpython_or_are_the_named_refusal(engine_env, name, kind):
    f = K.OPERAND_CELLS[name]
    dtype, miss = KINDS[kind]
    for v in VALUES + [miss]:
        got, want = _case(f, dtype, v)
        refusal = OPERAND_REFUSALS.get((name, kind)) if v is miss else None
        if refusal is not None:
            assert got[:3] == ("err", "WasmEngineRefusal", refusal), (name, kind, got, want)
        else:
            assert got == want, (name, kind, v, got, want)


@pytest.mark.parametrize("pair", [("str", "str"), ("str", "string[python]"), ("object", "str")])
def test_k2_reproductions_equal_cpython_or_are_the_named_refusal(engine_env, pair):
    miss = {"str": math.nan, "object": None, "string[python]": pd.NA}
    df = pd.DataFrame({"a": pd.Series(["ab", "m", "", miss[pair[0]]], dtype=pair[0]),
                       "b": pd.Series(["ab", "", "z", miss[pair[1]]], dtype=pair[1])})
    for f in (K.a2, K.a3):
        walk_rows(df, f)


def test_a_display_element_that_raises_is_refused_and_a_name_stays_admitted(engine_env):
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal

    for dtype, miss in KINDS.values():
        s = pd.Series([miss, "x"], dtype=dtype)
        with pytest.raises(WasmEngineRefusal, match="an element other than a literal or a name") as e:
            engine_map(s, K.in_raising, engine=wasm(fallback="raise"))
        assert e.value.reason == "binding-not-modelled"


def _reason(fn):
    try:
        return ("ok", fn())
    except Exception as e:  # noqa: BLE001
        return (type(e).__name__, getattr(e, "reason", None), str(e))


def test_control_cell_at_read_is_red(compiler_fault):
    """B2: with the cell back at the operand's read, the kernel's handler runs for an exception CPython never reaches:
    each reproduction returns the wrong handler's value."""
    compiler_fault("engine_str_cell_at_read")
    for dtype, miss in KINDS.values():
        s = pd.Series([miss, "ab"], dtype=dtype)
        for f in (K.j3, K.j4, K.j5):
            assert s.map(f).tolist()[0] == "V"
            assert _map(s, f).tolist()[0] == "T", (f.__name__, dtype)
    nan = pd.Series([math.nan, "ab"], dtype="str")
    for f in (K.j2, K.j6, K.j7):
        assert nan.map(f).tolist()[0] == "I"
        assert _map(nan, f).tolist()[0] == "T", f.__name__
    assert nan.map(K.in_raising).tolist()[0] == "I"
    assert _map(nan, K.in_raising).tolist()[0] == "n"  # the refusal is part of the same fix
    assert nan.map(K.kind_arm).tolist()[0] == "T"
    assert _map(nan, K.kind_arm).tolist()[0] == "some"  # the value of the selected arm dropped: its raise with it


def test_control_both_missing_raises_is_red(compiler_fault):
    """B1: with the (nan, nan) row of the table raising, `nan + nan` and `nan < nan` take a `TypeError` CPython does
    not raise, and the kernel's `except TypeError` returns a value."""
    compiler_fault("engine_str_both_missing_raises")
    s = pd.Series([math.nan, "ab"], dtype="str")
    for f, want in ((K.f2, "nlt"), (K.f3, "nan"), (K.f4, "nle")):
        assert s.map(f).tolist()[0] == want
        assert _map(s, f).tolist()[0] == "T", f.__name__


# ---- the operand grid + its PBT ---------------------------------------------------------------------------------------
GRID_VALUES = {"a": ["ab", "", math.nan], "b": ["ab", "m", None], "c": ["", "zz", pd.NA]}
SLOTS = list(GRID_VALUES)
HEADER = 'def {name}(row) -> str:\n    s = "ab"\n    a = row["a"]\n    b = row["b"]\n    c = row["c"]\n'
HANDLERS = ("    except TypeError:\n        return \"TE\"\n    except IndexError:\n        return \"IE\"\n"
            "    except ValueError:\n        return \"VE\"\n    except AttributeError:\n        return \"AE\"\n")
RAISES = "s[9 + len(s)]"  # IndexError when evaluated, whichever side it is on


def _frame():
    import itertools

    rows = list(itertools.product(*GRID_VALUES.values()))
    return pd.DataFrame({"a": pd.Series([r[0] for r in rows], dtype="str"),
                         "b": pd.Series([r[1] for r in rows], dtype=object),
                         "c": pd.Series([r[2] for r in rows], dtype="string[python]")})


def _kernel(name, body, in_try):
    src = HEADER.format(name=name)
    if in_try:
        return src + "    try:\n" + "".join("    " + ln + "\n" for ln in body) + HANDLERS
    return src + "".join(ln + "\n" for ln in body)


def _value_body(e):
    return [f"    x = {e}", "    return str(x)"]  # through a local: `return s[i]` in a `try` is refused (#Review D)


def _test_body(e):
    return [f"    if {e}:", '        return "y"', '    return "n"']


def grid_forms():
    """(body, in_try): each `+` / ordering / equality over every ordered pair of slots and over a slot against a
    literal, `None` and a raising operand, on both sides; every subscript form, with bounds that raise."""
    out = []
    pairs = [(x, y) for x in SLOTS for y in SLOTS]
    others = ['"m"', "None", RAISES]
    for x, y in pairs:
        for try_ in (True, False):
            out.append((_value_body(f"{x} + {y}"), try_))
            out.append((_test_body(f"{x} < {y}"), try_))
        for op in ("<=", ">", ">=", "==", "!="):
            out.append((_test_body(f"{x} {op} {y}"), True))
    for x in SLOTS:
        for o in others:
            for e in (f"{x} + {o}", f"{o} + {x}"):
                out.append((_value_body(e), True))
            for e in (f"{x} < {o}", f"{o} >= {x}"):
                out.append((_test_body(e), True))
        for sub in ("[0]", "[9]", "[-1]", "[1:]", "[:1]", "[::2]", "[::0]", "[:]", "[1:2:1]", '[s.index("z")]',
                    '[s.index("z"):]', '[:s.index("z")]', '[1:s.index("z")]', '[::s.index("z")]', f"[len({RAISES}):]"):
            out.append((_value_body(f"{x}{sub}"), True))
    return out


def _oracle_row(f, row):
    try:
        return ("ok", f(row))
    except Exception as e:  # noqa: BLE001
        return ("err", type(e).__name__)


def _contract_refused(df, f, r, reason):
    """Is `reason` at row `r` one the contract makes loud? `na-operation` needs a `pd.NA` operand in the row, D-3;
    `output-unrepresentable` needs a CPython result that a `str` lane cannot hold, OQ-E2."""
    if reason == "na-operation":
        return any(v is pd.NA for v in df.iloc[r].tolist())
    if reason == "output-unrepresentable":
        got = _oracle_row(f, df.iloc[r])
        return got[0] == "ok" and not isinstance(got[1], str)
    return False


def walk_rows(df, f):
    """The kernel over `df`, row by row: a row's raise or refusal stops a batch (the first failing row is global), so
    the row is judged and the rest run again, until every row was judged. Returns (equal rows, refused rows)."""
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal

    want = {r: _oracle_row(f, df.iloc[r]) for r in range(len(df))}
    rows = list(range(len(df)))
    equal = refused = 0
    while rows:
        try:
            # E3: strict, so a compile refusal is counted as one (the default would run CPython instead)
            got = engine_apply_rows(df.iloc[rows], f, engine=wasm(fallback="raise")).tolist()
        except WasmEngineRefusal as e:
            if e.row is None:
                raise
            r = rows[e.row]
            assert _contract_refused(df, f, r, e.reason), (f.__name__, r, e.reason, want[r], df.iloc[r].tolist())
            refused += 1
            rows.remove(r)
            continue
        except Exception as e:  # noqa: BLE001 -- the failing row is the first row CPython fails on
            r = next((x for x in rows if want[x][0] == "err"), None)
            assert r is not None and want[r] == ("err", type(e).__name__), (f.__name__, type(e), e, want)
            equal += 1
            rows.remove(r)
            continue
        for r, g in zip(rows, got):
            assert want[r] == ("ok", g), (f.__name__, r, df.iloc[r].tolist(), g, want[r])
            equal += 1
        break
    return equal, refused


def _run_forms(import_source, tag, forms):
    """(equal rows, refused rows, kernels refused at compile time): every refusal named, and the compile refusals are
    the closed world's (`binding-not-modelled`, `kernel-not-compilable`), never a value."""
    from pythscribe.decorators import WasmEngineRefusal

    names = [f"k{i}" for i in range(len(forms))]
    src = "\n\n".join(_kernel(n, body, t) for n, (body, t) in zip(names, forms)) + "\n"
    m = import_source(src, f"a4e_grid_{tag}")
    df = _frame()
    equal = refused = compile_refused = 0
    for n, (body, t) in zip(names, forms):
        try:
            e, r = walk_rows(df, getattr(m, n))
        except WasmEngineRefusal as x:
            assert x.row is None and x.reason in ("binding-not-modelled", "kernel-not-compilable"), (body, x)
            if os.environ.get("FOLDA4E_DEBUG"):
                print("REFUSED", body, t, x.reason, str(x)[:300].replace("\n", " "))
            compile_refused += 1
            continue
        equal += e
        refused += r
    return equal, refused, compile_refused


def test_operand_grid_every_operator_and_pair_of_kinds_equals_cpython(engine_env, import_source):
    forms = grid_forms()
    equal, refused, compile_refused = _run_forms(import_source, "grid", forms)
    # non-vacuous: nearly every kernel ran, and most rows compared equal rather than being refused
    assert compile_refused <= 6, compile_refused
    assert equal >= 0.8 * 27 * len(forms) and refused < equal / 3, (equal, refused, compile_refused, len(forms))


def _random_value(rng, depth):
    atoms = ["a", "b", "c", '"m"', "s"]
    if depth <= 0 or rng.random() < 0.3:
        return rng.choice(atoms)
    v = lambda: _random_value(rng, depth - 1)  # noqa: E731
    return rng.choice([
        lambda: f"({v()} + {v()})", lambda: f"({v()} or \"q\")", lambda: f"({v()} and \"q\")",
        lambda: f"({v()} if {_random_test(rng, depth - 1)} else {v()})", lambda: f"{v()}[{rng.choice(['0', '1', '-1'])}]",
        lambda: f"{v()}[{rng.choice(['1:', ':1', '::2'])}]", lambda: f"{v()}.strip(\"a\")",
        lambda: f"{v()}[len({RAISES}):]",
    ])()


def _random_test(rng, depth):
    v = lambda: _random_value(rng, depth)  # noqa: E731
    return rng.choice([
        lambda: f"{v()} < {v()}", lambda: f"{v()} >= {v()}", lambda: f"{v()} == {v()}", lambda: f"{v()} != {v()}",
        lambda: f"{v()} in (\"m\", s)", lambda: f"\"a\" in {v()}", lambda: f"{v()} is None",
        lambda: f"isinstance({v()}, str)", lambda: f"not {v()}", lambda: v(),
    ])()


def test_operand_pbt_generated_kernels_equal_cpython(engine_env, import_source):
    rng = random.Random(20261030)
    forms = []
    for _ in range(36):
        body = _value_body(_random_value(rng, 2)) if rng.random() < 0.5 else _test_body(_random_test(rng, 2))
        forms.append((body, rng.random() < 0.7))
    equal, refused, compile_refused = _run_forms(import_source, "pbt", forms)
    assert compile_refused <= len(forms) // 2, compile_refused  # the rest ran: the PBT explored admitted kernels
    assert equal >= 27 * (len(forms) - compile_refused) // 3, (equal, refused, compile_refused)


def test_no_operand_form_that_is_evaluated_twice_has_an_effect(engine_env, import_source):
    """`pair` spells a slot-valued operand in its value and in its kind, so its sub-expressions run twice. That is
    sound only while none has an effect: the typed checker admits neither form below (a test obligation of the fold)."""
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal

    m = import_source('def e1(raw: str) -> str:\n    xs = ["a"]\n    return str(xs.pop() or raw)\n\n\n'
                      'def e2(raw: str) -> str:\n    xs = ["a"]\n    return str(raw if xs.append("b") else "z")\n',
                      "a4e_effects")
    s = pd.Series([math.nan, "x"], dtype="str")
    for f in (m.e1, m.e2):
        with pytest.raises(WasmEngineRefusal) as e:
            engine_map(s, f, engine=wasm(fallback="raise"))
        assert e.value.reason == "kernel-not-compilable"


# ---- V-A4-11's named SPOTs ----------------------------------------------------------------------------------------
def _map(s, f):
    from pythscribe import wasm

    return engine_map(s, f, engine=wasm(fallback="raise"))  # E3: the compiled path or its refusal


N_S_SPOTS = [
    (pd.Series(["ab ", math.nan, ""], dtype="str"), [2, -1, -2]),
    (pd.Series(["ab ", None, ""], dtype=object), [2, -2, -2]),
]


def test_spot_n_s(engine_env):
    for s, want in N_S_SPOTS:
        assert s.map(K.n_s).tolist() == want
        assert _map(s, K.n_s).tolist() == want


def test_spot_n_s_on_pd_na_raises_cpythons_type_error(engine_env):
    s = pd.Series(["ab ", pd.NA, ""], dtype="string[python]")
    with pytest.raises(TypeError, match="boolean value of NA is ambiguous"):
        _map(s, K.n_s)


@pytest.mark.parametrize("f", [K.u, K.u2], ids=lambda f: f.__name__)
def test_spot_selected_operand_through_intermediates(engine_env, f):
    assert _map(pd.Series([math.nan], dtype="str"), f).tolist() == ["nan"]
    assert _map(pd.Series([None, "q"], dtype=object), f).tolist() == ["x", "q"]
    with pytest.raises(TypeError):
        _map(pd.Series([pd.NA], dtype="string[python]"), f)


def test_spot_isinstance_per_kind(engine_env):
    for dtype, miss, want_str, want_float in (("str", math.nan, False, True), (object, None, False, False),
                                              ("string[python]", pd.NA, False, False)):
        s = pd.Series([miss, "a"], dtype=dtype)
        assert _map(s, K.c_isinstance_str).tolist() == [want_str, True]
        assert _map(s, K.c_isinstance_float).tolist() == [want_float, False]


def test_spot_pd_na_raising_cells_are_modelled_exactly(engine_env):
    """Decision Q3: `raw.strip()` on NA -> AttributeError naming 'NAType'; `len(raw)` / `bool(raw)` / `raw or 'x'`
    -> TypeError -- the kernel raises the same type, with CPython's own message (D-M3-3)."""
    s = pd.Series([pd.NA], dtype="string[python]")
    for f, etype in ((K.c_method, AttributeError), (K.c_len, TypeError), (K.c_bool, TypeError), (K.c_or, TypeError)):
        with pytest.raises(etype) as want:
            s.map(f)
        with pytest.raises(etype) as got:
            _map(s, f)
        assert str(got.value) == str(want.value)
    with pytest.raises(AttributeError, match="'NAType' object has no attribute 'strip'"):
        _map(s, K.c_method)


# ---- the paired controls (each RED on its SPOT under its mutant) --------------------------------------------------
def test_control_annotation_trust_is_red(compiler_fault):
    compiler_fault("engine_str_missing_empty")  # the slot typed from the annotation: missing -> ''
    s = pd.Series(["ab ", math.nan, ""], dtype="str")
    got = _map(s, K.n_s)
    assert got.tolist() == [2, -2, -2], got.tolist()  # the nan row reads '' (falsy): -2 where the oracle gives -1


def test_control_missing_is_falsy_is_red(compiler_fault):
    compiler_fault("engine_str_missing_falsy")
    got = _map(pd.Series(["ab ", math.nan, ""], dtype="str"), K.n_s).tolist()
    assert got == [2, -2, -2], got  # -2 for the nan row where the oracle gives -1


def test_control_nan_as_none_is_red(engine_env, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "str_nan_as_none")
    assert _map(pd.Series([math.nan], dtype="str"), K.c_str).tolist() == ["None"]  # the oracle: 'nan'


@pytest.mark.parametrize("f", [K.u, K.u2], ids=lambda f: f.__name__)
def test_control_operand_collapsed_is_red(compiler_fault, f):
    compiler_fault("engine_str_operand_collapsed")
    assert _map(pd.Series([math.nan], dtype="str"), f).tolist() == ["x"]  # the oracle: 'nan'


def test_control_over_refusal_is_red(compiler_fault):
    from pythscribe.decorators import WasmEngineRefusal

    compiler_fault("engine_str_slot_refused")
    for s, _ in N_S_SPOTS:
        with pytest.raises(WasmEngineRefusal):
            _map(s, K.n_s)
    with pytest.raises(WasmEngineRefusal):
        _map(pd.Series(["ab ", pd.NA, ""], dtype="string[python]"), K.n_s)


def test_t23_mixed_kind_merge_keeps_each_operands_object(engine_env):
    """T-23: `w = row["a"] or row["b"]; str(w)` over a pandas-3 `str` field (nan) and an `object` field (None): the
    nan row selects the (truthy) nan -> 'nan', never 'None'; a falsy '' selects the None -> 'None'."""
    from pythscribe import wasm

    df = pd.DataFrame({"a": pd.Series([math.nan, "", "p", ""], dtype="str"),
                       "b": pd.Series([None, None, "q", "r"], dtype=object)})
    want = df.apply(K.merge_row, axis=1)
    assert want.tolist() == ["nan", "None", "p", "r"]
    assert _map_rows(df).tolist() == want.tolist()


def _map_rows(df):
    from pythscribe import wasm

    return engine_apply_rows(df, K.merge_row, engine=wasm(fallback="raise"))  # E3: the compiled path or its refusal