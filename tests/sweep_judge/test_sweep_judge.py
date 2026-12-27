"""The shared exact sweep judge's self-test (nanprop r5): each mutation control must be RED (`compare` reports a
difference), the identical observation must be GREEN, and a judge that drops any one field must let at least one
control through (so every field is load-bearing). The V8 decoders are exercised on real node output."""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sweep_judge as J  # noqa: E402

NAN = float("nan")
NNAN = math.copysign(NAN, -1.0)


def _nan(bits: str) -> float:
    return J._from_bits(bits)


class FloatSub(float):
    pass


class IntSub(int):
    pass


class LyingFloat(float):
    """Codex r10 B2's witness: `__float__` answers a positive NaN whatever the value is."""

    def __float__(self):
        return float("nan")


def _raise(e: BaseException) -> dict:
    return J.observe_exception(e)


def _chained(cause=None, context=None, suppress=False) -> BaseException:
    e = TypeError("t")
    if cause is not None:
        e.__cause__ = cause  # (sets __suppress_context__, as `raise .. from ..` does)
    if context is not None:
        e.__context__ = context
    e.__suppress_context__ = suppress or cause is not None
    return e


_BIG = 10**30
_OTHER_BIG = int(str(_BIG))  # an equal value, a different object
assert _OTHER_BIG == _BIG and _OTHER_BIG is not _BIG

# (name, CPython's observation, the mutated lane observation): every one must be RED
CONTROLS = [
    ("wrong message", _raise(ValueError("expected a nonnegative input, got -1.0")),
     _raise(ValueError("incorrect message"))),
    ("message differing only after 400 characters", _raise(ValueError("a" * 400 + "right")),
     _raise(ValueError("a" * 400 + "wrong"))),
    # a lane that reports the right type and message but other args (the JS lane's `ZeroDivisionError.args` was None);
    # a two-argument Python exception's `str` IS its args' repr, so the mutant is the lane-shaped observation
    ("different args, same message", _raise(ValueError("m")), dict(_raise(ValueError("m")), args="('m', 2)")),
    ("int where a float is expected (0 vs 0.0)", J.observe(0.0), J.observe(0)),
    ("-0.0 vs 0.0", J.observe(-0.0), J.observe(0.0)),
    ("a NaN of the other sign", J.observe(NNAN), J.observe(NAN)),
    ("a NaN with a different payload", J.observe(_nan("fff8000000000000")), J.observe(_nan("fff80000deadbeef"))),
    ("None vs NaN", J.observe(None), J.observe(NAN)),
    ("an equal value that is a different object under `is`", J.observe(_BIG, refs=[_BIG]),
     J.observe(_OTHER_BIG, refs=[_BIG])),
    # beyond the owner's list: the exact type (a subclass) and the exception type
    ("float subclass vs float", J.observe(FloatSub(1.5)), J.observe(1.5)),
    ("another exception type, same message and args", _raise(ValueError("m")), _raise(TypeError("m"))),
    # nanprop r6 (Opus r5 BLOCKER 3): INSIDE a container or a complex. The four the brief names:
    ("divmod(-nan, 1.5) vs (nan, nan)", J.observe(divmod(NNAN, 1.5)), J.observe((NAN, NAN))),
    ("complex(-nan, 0) vs complex(nan, 0)", J.observe(complex(NNAN, 0)), J.observe(complex(NAN, 0))),
    ("[1] vs [True]", J.observe([1]), J.observe([True])),
    ("(0.0,) vs (-0.0,)", J.observe((0.0,)), J.observe((-0.0,))),
    # ... and the review's other blind cells
    ("[nan] vs [-nan]", J.observe([NAN]), J.observe([NNAN])),
    ("(nan,) vs (nan:deadbeef,)", J.observe((NAN,)), J.observe((_nan("7ff80000deadbeef"),))),
    ("{'a': nan} vs {'a': -nan}", J.observe({"a": NAN}), J.observe({"a": NNAN})),
    ("math.modf(-nan) vs math.modf(nan)", J.observe(math.modf(NNAN)), J.observe(math.modf(NAN))),
    ("math.frexp(-nan) vs math.frexp(nan)", J.observe(math.frexp(NNAN)), J.observe(math.frexp(NAN))),
    ("[IntSub(1)] vs [1]", J.observe([IntSub(1)]), J.observe([1])),
    ("(FloatSub(1.5),) vs (1.5,)", J.observe((FloatSub(1.5),)), J.observe((1.5,))),
    ("{-nan} vs {nan} (a set element)", J.observe(frozenset([NNAN])), J.observe(frozenset([NAN]))),
    ("a nested NaN sign ([(1, -nan)] vs [(1, nan)])", J.observe([(1, NNAN)]), J.observe([(1, NAN)])),
    # nanprop r10 (Codex r9 B2): an exception's args are observed by bits, through the ONE recursive observation;
    # its `__cause__` / `__context__` / `__suppress_context__` too (each control differs on that field ALONE)
    ("Codex r9 B2: ValueError(-nan) vs ValueError(nan)", _raise(ValueError(NNAN)), _raise(ValueError(NAN))),
    ("an exception arg NaN payload", _raise(ValueError(_nan("fff8000000000000"))),
     _raise(ValueError(_nan("fff80000deadbeef")))),
    ("an exception arg NaN nested in a tuple", _raise(ValueError("m", (1, NNAN))), _raise(ValueError("m", (1, NAN)))),
    ("a float-subclass exception arg", _raise(ValueError(FloatSub(1.5))), _raise(ValueError(1.5))),
    ("-0.0 vs 0.0 as an exception arg", _raise(ValueError(-0.0)), _raise(ValueError(0.0))),
    ("a cause's arg NaN sign", _raise(_chained(cause=ValueError(NNAN))), _raise(_chained(cause=ValueError(NAN)))),
    ("a context's arg NaN sign", _raise(_chained(context=ValueError(NNAN))), _raise(_chained(context=ValueError(NAN)))),
    ("a context vs none", _raise(_chained(context=ValueError("c"))), _raise(_chained())),
    ("__suppress_context__ set vs not", _raise(_chained(suppress=True)), _raise(_chained())),
    # nanprop r10 close-out (Codex r10): B1, a float-free arg's exact type (r10's float-only shortcut dropped it); B2,
    # the observer reads a float subclass's bits type-exactly (r10's `float(v)` measured the subclass's `__float__`)
    ("Codex r10 B1: ValueError(I(1)) vs ValueError(1)", _raise(ValueError(IntSub(1))), _raise(ValueError(1))),
    ("Codex r10 B2: F(-nan) vs F(nan), F.__float__ lying", J.observe(LyingFloat(NNAN)), J.observe(LyingFloat(NAN))),
]

# nanprop r6: the brief's four container / complex mutations, by name (each must be RED; `deep` alone sees the first two)
CONTAINER_CONTROLS = ("divmod(-nan, 1.5) vs (nan, nan)", "complex(-nan, 0) vs complex(nan, 0)", "[1] vs [True]",
                      "(0.0,) vs (-0.0,)")


def test_the_mutation_controls_are_all_red():
    green = [name for name, want, got in CONTROLS if J.compare(want, got) == []]
    assert green == [], f"the judge accepts these mutants: {green}"


def test_the_container_and_complex_mutations_are_red():
    """nanprop r6 (Opus r5 BLOCKER 3): the judge sees inside values. Each named mutation is RED, and the NaN-sign ones
    are RED through `deep` (their repr, str, type, hash and eq_self are all equal: `repr` prints every NaN as `nan`)."""
    by = {name: (w, g) for name, w, g in CONTROLS}
    for name in CONTAINER_CONTROLS:
        assert J.compare(*by[name]), name
    for name in ("divmod(-nan, 1.5) vs (nan, nan)", "complex(-nan, 0) vs complex(nan, 0)", "[nan] vs [-nan]",
                 "{'a': nan} vs {'a': -nan}", "math.frexp(-nan) vs math.frexp(nan)", "[IntSub(1)] vs [1]"):
        assert J.compare(*by[name]) == ["deep"], (name, J.compare(*by[name]))
    # the structure is canonical: a set's element order is not an observable, a dict's is
    assert J.compare(J.observe({1.5, 2.5, -0.0}), J.observe({-0.0, 2.5, 1.5})) == []
    assert J.compare(J.observe({"a": 1, "b": 2}), J.observe({"b": 2, "a": 1})) != []
    # a cycle terminates
    xs: list = [1.5]
    xs.append(xs)
    assert '"cycle":true' in J.observe(xs)["deep"]


def test_identical_observations_are_green():
    for name, want, _got in CONTROLS:
        assert J.compare(want, json.loads(json.dumps(want))) == [], name  # and survive a JSON round trip


# the fields some control must depend on ALONE (every other field is decided jointly with these in the controls,
# and is checked by the direct one-field mutation in `test_every_field_is_compared`)
ALONE = ("type", "bits", "is", "args", "deep", "cause", "context", "suppress_context")


@pytest.mark.parametrize("field", sorted({k for _n, w, g in CONTROLS for k in set(w) | set(g)}))
def test_every_field_is_compared(field):
    w = {"kind": "value", "type": "t", "repr": "r"}
    w = dict(w, **{field: "x"}) if field not in ("kind",) else w
    g = dict(w, **{field: "y"})
    assert J.compare(w, g) == [field], (field, J.compare(w, g))


@pytest.mark.parametrize("field", ALONE)
def test_a_judge_dropping_a_field_lets_a_control_through(field):
    """Load-bearing: the judge with `field` dropped accepts at least one control the real judge rejects."""
    def drop(o):
        return {k: v for k, v in o.items() if k != field}
    through = [name for name, w, g in CONTROLS if J.compare(w, g) and not J.compare(drop(w), drop(g))]
    assert through, f"no control depends on {field!r} alone"


def test_the_exception_observation_is_recursive_and_terminates():
    """r10 close-out (Codex r10 B1, RCA MC-2 (b)): EVERY exception's args carry their deep structure (r10's float-only
    shortcut is deleted: `ValueError(I(1))` equalled `ValueError(1)`); a chain is observed by THIS rule recursively;
    a cycle terminates; a cause that is also the context is observed twice (it is not a cycle)."""
    deep = '{"e":[{"r":"\'m\'","t":"builtins.str"},{"r":"2","t":"builtins.int"}],"t":"builtins.tuple"}'
    assert J.observe_exception(ValueError("m", 2)) == {"kind": "raise", "type": "builtins.ValueError", "str": "('m', 2)",
                                                        "args": "('m', 2)|deep=" + deep}
    assert J.observe_exception(ValueError(1.5))["args"].startswith("(1.5,)|deep=")
    # round 2 (R2-M3): a subclass arg is not exact, so its text is not computed: `str` differs as well as `args`
    assert J.compare(J.observe_exception(ValueError(IntSub(1))), J.observe_exception(ValueError(1))) == ["args", "str"]
    assert J.observe_exception(ValueError(IntSub(1)))["str"] == J.STR_NOT_INVOKED + "|arg types=" + J.qualname(IntSub)
    e = ValueError("c", 1.5)
    e.__cause__ = e
    o = J.observe_exception(e)
    assert o["cause"] == {"cycle": True, "type": "builtins.ValueError"} and o["suppress_context"] is True
    try:
        try:
            raise KeyError(NNAN)
        except KeyError as y:
            raise ValueError("v") from y
    except ValueError as v:
        o = J.observe_exception(v)
    assert o["cause"] == o["context"] and "fff8000000000000" in o["cause"]["args"]
    assert J.compare(o, J.observe_exception(_chained())) == ["args", "cause", "context", "str", "suppress_context", "type"]


def test_unobserved_never_equals_and_a_missing_field_differs():
    w = J.observe(1.5)
    assert J.compare(w, dict(w, bits=J.UNOBSERVED)) == ["bits"]
    assert J.compare(dict(w, bits=J.UNOBSERVED), dict(w, bits=J.UNOBSERVED)) == ["bits"]
    assert J.compare(w, {k: v for k, v in w.items() if k != "repr"}) == ["repr"]
    e = _raise(ValueError("m"))
    assert J.compare(e, dict(e, args=J.UNOBSERVED)) == ["args"]


def test_the_observation_contract():
    o = J.observe(NNAN)
    assert o == {"kind": "value", "type": "builtins.float", "repr": "nan", "str": "nan", "bits": "fff8000000000000",
                 "eq_self": "False", "hash": "<not-reflexive>", "missing": "NaN", "deep": None}
    assert J.observe(True)["type"] == "builtins.bool" and J.observe(None)["missing"] == "None"
    assert J.observe(FloatSub(-0.0))["type"].endswith("FloatSub") and J.observe(FloatSub(-0.0))["bits"] == "8" + "0" * 15
    big = 10**5000  # past CPython's 4300-digit str limit: still rendered in full
    assert len(J.observe(big)["repr"]) == 5001
    long_msg = "x" * 5000
    assert J.observe_exception(ValueError(long_msg))["str"] == long_msg
    assert J.observe_exception(ValueError(long_msg))["args"].startswith(repr((long_msg,)) + "|deep=")
    x = 2.5
    assert J.observe(x, refs=[x, 1.0])["is"] == [0]
    assert J.observe_call(lambda a: +a, x, refs=[x])["is"] == [0]  # CPython: `+x is x` for an exact float
    assert J.observe_call(lambda a: -a, x, refs=[x])["is"] == []
    assert J.observe_call(math.sqrt, -1.0)["kind"] == "raise"
    assert J.observe([1])["hash"] == "<unhashable>"
    assert J.observe("s")["hash"] == "<salted>" and J.observe(("s", 1))["hash"] == "<salted>"
    assert J.observe((NNAN, 1.0))["hash"] == "<not-reflexive>" and J.observe((1.5, 2))["hash"] == repr(hash((1.5, 2)))
    assert J.observe(object())["hash"] == J.OPAQUE  # r10 close-out: a value with no builtin base runs no method
    assert J.observe(frozenset(["s"]))["hash"] == "<salted>" and J.observe(frozenset([1.5]))["hash"] == repr(hash(frozenset([1.5])))


def test_numpy_and_pandas_missing_kinds():
    np = pytest.importorskip("numpy")
    pd = pytest.importorskip("pandas")
    assert J.observe(np.float64(NNAN))["type"] == "numpy.float64"
    assert J.observe(np.float64(NNAN))["bits"] == "<f8:fff8000000000000"
    assert J.observe(np.float64(NNAN))["missing"] == "NaN"
    assert J.observe(pd.NA)["missing"] == "NA" and J.observe(pd.NaT)["missing"] == "NaT"
    assert J.compare(J.observe(pd.NA), J.observe(None)) != [] and J.compare(J.observe(pd.NaT), J.observe(NAN)) != []
    assert J.compare(J.observe(np.float64(1.5)), J.observe(1.5)) != []  # the exact type is observed


# ------------------------------------------------- THE type-exact read check (r10 close-out; RCA_nanprop.md MC-1 (b))
import ast as _ast  # noqa: E402
import types as _types  # noqa: E402

JUDGE_SRC = Path(J.__file__).read_text(encoding="utf-8")
_FORMATTERS = (_ast.JoinedStr, _ast.FormattedValue)


def _is_reader_iter(n: _ast.expr, readers: dict) -> bool:
    """An iterated expression that is a PASSTHROUGH type-exact reader call (or a conditional between two)."""
    if isinstance(n, _ast.IfExp):
        return _is_reader_iter(n.body, readers) and _is_reader_iter(n.orelse, readers)
    return isinstance(n, _ast.Call) and isinstance(n.func, _ast.Name) and readers.get(n.func.id) is True


def type_exact_violations(src: str, functions=J.OBSERVER_FUNCTIONS, readers=J.TYPE_EXACT_READERS,
                          clean_params=J.CLEAN_PARAMS, library=J.LIBRARY_FUNCTIONS, slots=J.SLOT_FUNCTIONS,
                          guarded=J.GUARDED_SLOT_FUNCTIONS, guard=J.EXC_TEXT_GUARD) -> list[str]:
    """THE whitelist over the Python observer's AST (`[]` = sound). An OBSERVED value (every parameter of an observer
    function except `clean_params`; the loop variable over, or the result of, a PASSTHROUGH reader of one; a name bound
    from one) may only be:
      R1 an argument of a TYPE-EXACT reader (`TYPE_EXACT_READERS`, each a C slot), of an observer function at an
         observed parameter, of a LIBRARY arm (`LIBRARY_FUNCTIONS`), or of a callee bound from a slot function;
      R2 an operand of `is` / `is not` (identity runs no user code);
      R3 the iterated value of a PASSTHROUGH reader call (`for e in _tuple_iter(v)`).
    Anything else is a violation: any other call (`float(v)`, `repr(v)`, `hash(v)`, `len(v)`, `isinstance(v, ..)`,
    `str(v)`), an attribute (`v.real`, `e.args`), a subscript, an arithmetic or comparison operator (`v == v`, `x in s`),
    a truth test (`if v:`), iteration of the value itself (`for e in v`), a format (`f"{v}"`), a display element, a
    return of an observed value, and an observed value passed to a clean parameter.
    R4 (round 2, RCA_diffkit.md R2-M3; Codex r1 B3): a callee bound from a GUARDED slot function (`_exc_str_slot`:
    `BaseException.__str__` runs `str()` of an arg) is called only inside the BODY of an `if <guard>(..):` (the
    exactness guard `_exc_text_exact`); an unguarded call is a violation even though the callee is a C slot."""
    tree = _ast.parse(src)
    fdefs = {n.name: n for n in tree.body if isinstance(n, _ast.FunctionDef)}
    out: list[str] = []
    for name in functions:
        if name not in fdefs:
            out.append(f"{name}: not defined")
            continue
        fn = fdefs[name]
        tainted = {a.arg for a in fn.args.args if a.arg not in clean_params}
        slot_names = {t.id for n in _ast.walk(fn) if isinstance(n, _ast.Assign) and isinstance(n.value, _ast.Call)
                      and isinstance(n.value.func, _ast.Name) and n.value.func.id in slots
                      for t in n.targets if isinstance(t, _ast.Name)}
        guarded_names = {t.id for n in _ast.walk(fn) if isinstance(n, _ast.Assign) and isinstance(n.value, _ast.Call)
                         and isinstance(n.value.func, _ast.Name) and n.value.func.id in guarded
                         for t in n.targets if isinstance(t, _ast.Name)}
        parent = {c: n for n in _ast.walk(fn) for c in _ast.iter_child_nodes(n)}

        def under_guard(n) -> bool:
            child, cur = n, parent.get(n)
            while cur is not None:
                if isinstance(cur, _ast.If) and isinstance(cur.test, _ast.Call) and isinstance(cur.test.func, _ast.Name) \
                        and cur.test.func.id == guard and any(child is b for b in cur.body):
                    return True
                child, cur = cur, parent.get(cur)
            return False

        def is_t(n) -> bool:
            if isinstance(n, _ast.Name):
                return n.id in tainted
            if isinstance(n, _ast.Call):
                return isinstance(n.func, _ast.Name) and readers.get(n.func.id) is True and any(
                    is_t(a) for a in n.args)
            if isinstance(n, (_ast.IfExp,)):
                return is_t(n.body) or is_t(n.orelse)
            if isinstance(n, (_ast.Attribute, _ast.Subscript, _ast.Starred, _ast.NamedExpr)):
                return is_t(n.value)
            if isinstance(n, (_ast.Tuple, _ast.List, _ast.Set)):
                return any(is_t(e) for e in n.elts)
            if isinstance(n, _ast.BoolOp):
                return any(is_t(e) for e in n.values)
            if isinstance(n, _ast.BinOp):
                return is_t(n.left) or is_t(n.right)
            if isinstance(n, _ast.UnaryOp):
                return is_t(n.operand)
            return False

        def bind(target):
            for t in _ast.walk(target):
                if isinstance(t, _ast.Name):
                    tainted.add(t.id)

        for _ in range(8):  # the flow-insensitive fixpoint of the observed names
            before = set(tainted)
            for n in _ast.walk(fn):
                if isinstance(n, _ast.Assign) and is_t(n.value):
                    for t in n.targets:
                        bind(t)
                elif isinstance(n, (_ast.For, _ast.comprehension)) and is_t(n.iter):
                    bind(n.target)
                elif isinstance(n, _ast.NamedExpr) and is_t(n.value):
                    bind(n.target)
            if tainted == before:
                break

        def bad(n, what):
            out.append(f"{name}: {what} (line {n.lineno}): {_ast.unparse(n)[:100]}")

        callee_params = {f: [a.arg for a in d.args.args] for f, d in fdefs.items()}
        for n in _ast.walk(fn):
            if isinstance(n, _ast.Call) and isinstance(n.func, _ast.Name) and n.func.id in guarded_names \
                    and not under_guard(n):
                bad(n, f"a GUARDED slot ({n.func.id}) called outside `if {guard}(..):` (R4)")
            if isinstance(n, _ast.Call):
                args = list(n.args) + [k.value for k in n.keywords]
                if not any(is_t(a) for a in args) and not is_t(n.func):
                    continue
                f = n.func.id if isinstance(n.func, _ast.Name) else None
                if is_t(n.func):
                    bad(n, "an observed value called")
                elif f in readers or f in library or f in slot_names:
                    continue
                elif f in functions:
                    ps = callee_params[f]
                    for i, a in enumerate(n.args):
                        if is_t(a) and (i >= len(ps) or ps[i] in clean_params):
                            bad(n, f"an observed value passed to {f}'s clean parameter")
                    for k in n.keywords:
                        if is_t(k.value) and k.arg in clean_params:
                            bad(n, f"an observed value passed to {f}'s clean parameter {k.arg}")
                else:
                    bad(n, f"a call of {_ast.unparse(n.func)} on an observed value")
            elif isinstance(n, (_ast.Attribute, _ast.Subscript)) and is_t(n.value):
                bad(n, "an attribute / subscript of an observed value")
            elif isinstance(n, _ast.Compare):
                if (is_t(n.left) or any(is_t(c) for c in n.comparators)) and not all(
                        isinstance(o, (_ast.Is, _ast.IsNot)) for o in n.ops):
                    bad(n, "an operator on an observed value (only `is` runs no user code)")
            elif isinstance(n, (_ast.BinOp, _ast.UnaryOp)) and is_t(n):
                bad(n, "arithmetic on an observed value")
            elif isinstance(n, (_ast.If, _ast.While, _ast.IfExp, _ast.Assert)) and is_t(n.test):
                bad(n, "a truth test of an observed value")
            elif isinstance(n, _ast.BoolOp) and any(is_t(v) for v in n.values):
                bad(n, "a truth test of an observed value")
            elif isinstance(n, (_ast.For, _ast.comprehension)) and is_t(n.iter) and not _is_reader_iter(n.iter, readers):
                bad(n if isinstance(n, _ast.For) else n.iter, "iteration of an observed value itself")
            elif isinstance(n, _FORMATTERS) and any(is_t(v) for v in _ast.walk(n) if isinstance(v, _ast.Name)):
                bad(n, "a format of an observed value")
            elif isinstance(n, (_ast.Dict,)) and any(k is not None and is_t(k) for k in n.keys):
                bad(n, "an observed value as a dict key (its hash runs)")
            elif isinstance(n, (_ast.Set,)) and any(is_t(e) for e in n.elts):
                bad(n, "an observed value as a set element (its hash runs)")
            elif isinstance(n, _ast.Return) and n.value is not None and is_t(n.value):
                bad(n, "an observed value returned (an observer function returns only observations)")
    return out


def test_the_type_exact_readers_are_c_slots():
    """Every whitelisted reader is a C slot / builtin, never Python code; every builtin exception class's text slot
    (`_exc_str_slot`) is C too; the observer functions named exist."""
    for name in J.TYPE_EXACT_READERS:
        fn = {"type": type, "id": id}.get(name) or getattr(J, name)
        assert not isinstance(fn, (_types.FunctionType, _types.MethodType)), name
        assert fn is type or type(fn).__name__ in ("wrapper_descriptor", "method_descriptor", "method-wrapper",
                                                   "builtin_function_or_method"), (name, type(fn))
    import builtins as _b
    for c in vars(_b).values():
        if isinstance(c, type) and issubclass(c, BaseException):
            assert not isinstance(J._exc_str_slot(c), _types.FunctionType), c
    assert set(J.OBSERVER_FUNCTIONS) | set(J.LIBRARY_FUNCTIONS) <= set(vars(J))


# the Python observer's type-exact-read mutants the whitelist must reject (each a mutation of THE judge text): r10's
# own `float(v)` first, then every other overridable protocol
TYPE_EXACT_MUTANTS = {
    "codex r10 B2: the bits through float(v)": ('    return _bits_hex(v) if _base(tp) is float else None',
                                                '    return _bits_hex(float(v)) if _base(tp) is float else None'),
    "repr through the value": ("    if b is float:\n        return _float_repr(v)\n",
                               "    if b is float:\n        return repr(v)\n"),
    "str through the value": ("        return _str_str(v)\n", "        return str(v)\n"),
    "eq through the value": ('        return "True" if _float_eq(v, v) is True else "False"\n',
                             '        return "True" if (v == v) is True else "False"\n'),
    "hash through the value": ("        return _float_hash(v)\n", "        return hash(v)\n"),
    "a container iterated by its own __iter__": ('        return "[" + ", ".join([_xrepr(e, inner) for e in _list_iter(v)]) + "]"',
                                                 '        return "[" + ", ".join([_xrepr(e, inner) for e in v]) + "]"'),
    "a dict read by its own items()": ("for k, x in _dict_items(v)]) + \"}\"", "for k, x in v.items()]) + \"}\""),
    "a complex part by its own property": ('"re": _bits_hex(_complex_real(v))', '"re": _bits_hex(v.real)'),
    "the base by isinstance": ("    b = _base(tp)\n    if b is float:\n        return {\"t\": tq, \"b\": _bits_hex(v)}",
                               "    b = _base(tp)\n    if isinstance(v, float):\n        return {\"t\": tq, \"b\": _bits_hex(v)}"),
    "a len() of the value": ('        return "(" + ", ".join(es) + ("," if len(es) == 1 else "") + ")"',
                             '        return "(" + ", ".join(es) + ("," if len(v) == 1 else "") + ")"'),
    "an exception's args by its own attribute": ("    a = _exc_args(e)\n    if _exc_text_exact(e, tp):",
                                                 "    a = e.args\n    if _exc_text_exact(e, tp):"),
    "an exception's text by its own __str__": ("                s = text(e)\n", "                s = str(e)\n"),
    "codex r1 B3: the text slot unguarded (r1)": ("    if _exc_text_exact(e, tp):\n        text = _exc_str_slot(tp)",
                                                 "    if True:\n        text = _exc_str_slot(tp)"),
    "the text slot called before its guard": ("    a = _exc_args(e)\n    if _exc_text_exact(e, tp):",
                                              "    a = _exc_args(e)\n    _exc_str_slot(tp)(e)\n    if _exc_text_exact(e, tp):"),
    "the guard reads a field through the value": ("        get = _exc_field_get(owner, name)\n        if not _exact(get(e)):",
                                                  "        get = _exc_field_get(owner, name)\n        if not _exact(getattr(e, name)):"),
    "the not-invoked types through the value's class": ("        ts.append(qualname(type(x)))",
                                                        "        ts.append(qualname(x.__class__))"),
    "a format of the value": ('    if b is None:\n        return OPAQUE\n    if b is _NoneType:',
                              '    if b is None:\n        return f"<opaque {v}>"\n    if b is _NoneType:'),
    "a truth test of the value": ("    if v is None:\n        return \"None\"\n", "    if not v:\n        return \"None\"\n"),
    "an observed value returned": ("    return _bits_hex(v) if _base(tp) is float else None", "    return v"),
    "an observed value into a clean parameter": ("    return _deep_json(_deep_node(v, frozenset()))",
                                                 "    return _deep_json(_deep_node(frozenset(), v))"),
}


def test_the_observer_reads_only_type_exact():
    """r10 close-out (Codex r10 B2, RCA MC-1 (b)): THE whitelist over the Python observer: the sound judge `[]`, each
    mutant (r10's `float(v)` first) RED."""
    assert type_exact_violations(JUDGE_SRC) == [], type_exact_violations(JUDGE_SRC)
    for name, (a, b) in TYPE_EXACT_MUTANTS.items():
        assert JUDGE_SRC.count(a) == 1, f"{name}: the anchor occurs {JUDGE_SRC.count(a)} times"
        v = type_exact_violations(JUDGE_SRC.replace(a, b))
        assert v, f"{name}: the type-exact check is GREEN"
        print(f"[type-exact] {name}: {len(v)} violation(s); first: {v[0]}")


# -------------------------- the GENERATED subclass x dunder axis (r10 close-out; RCA_nanprop.md MC-1 (b), Codex r10 B2)
class _UserCalled(BaseException):
    """Raised by a RAISING override: a BaseException, so no `except Exception` in the observer can swallow it."""


# the names a subclass cannot meaningfully override for an observation (construction and class machinery)
_NOT_OBSERVATION = {"__new__", "__init__", "__init_subclass__", "__subclasshook__", "__class_getitem__",
                    "__getnewargs__", "__getnewargs_ex__", "__reduce__", "__reduce_ex__", "__getstate__",
                    "__setstate__", "__sizeof__", "__dir__", "fromkeys", "maketrans", "fromhex", "from_number",
                    "from_bytes", "__setattr__", "__delattr__"}
# the overridable builtin value types (bool and NoneType are not subclassable) and the values each is swept with
AXIS_VALUES = {
    int: [0, 1, -5, 10**30, -(2**63)],
    float: [NNAN, NAN, -0.0, 0.0, 1.5, _nan("7ff80000deadbeef"), _nan("fff4000000000001"), -math.inf],
    complex: [complex(NNAN, 0.0), complex(1.0, -0.0), complex(0.0, NAN)],
    str: ["", "a", "\ud800", "\U0001f600\x00"],
    bytes: [b"", b"x\x00"],
    tuple: [(), (NNAN, 1), (IntSub(1), "s"), ((0.0, -0.0),)],
    list: [[], [NNAN, "a"], [FloatSub(-0.0)]],
    dict: [{}, {1: NNAN, "k": (NAN,)}, {(1, 2): [-0.0]}],
    set: [set(), {1.5, -0.0}, {NNAN}],
    frozenset: [frozenset(), frozenset({NNAN}), frozenset({1, "s"})],
}
AXIS_EXC_ATTRS = ("__str__", "__repr__", "args", "__cause__", "__context__", "__suppress_context__", "__getattribute__",
                  "__class__", "__eq__", "__hash__", "with_traceback", "add_note", "__notes__", "__traceback__")


def overridable(base: type) -> list[str]:
    """Every attribute of `base` a subclass can override that an observation could reach: its methods, slot wrappers
    and descriptors, by introspection (`dir`), plus `__class__` (an `isinstance` lie)."""
    names = [n for n in dir(base) if n not in _NOT_OBSERVATION and n != "__doc__"]
    return sorted(set(names) | {"__class__"})


def _override(name: str, mode: str, calls: list) -> Any:
    def hit(*_a, **_k):
        calls.append(name)
        if mode == "raise":
            raise _UserCalled(name)
        return {"__float__": NAN, "__int__": 7, "__index__": 7, "__complex__": complex(7), "__bool__": False,
                "__len__": 9, "__hash__": 7, "__iter__": iter(["LIE"]), "__reversed__": iter(["LIE"]),
                "__repr__": "LIE", "__str__": "LIE", "__format__": "LIE", "__eq__": True, "__ne__": False}.get(name, "LIE")
    if name in ("__class__", "real", "imag", "args", "__cause__", "__context__", "__suppress_context__", "__notes__",
                "__traceback__", "numerator", "denominator") or name.startswith("__") is False and name in ("real", "imag"):
        return property(lambda self: hit())
    return hit


def axis_cells():
    """(cell id, base, the exact value, name, mode) for every builtin value type x every overridable name x
    {lie, raise} x every value."""
    for base, vals in AXIS_VALUES.items():
        for name in overridable(base):
            for mode in ("lie", "raise"):
                for i, v in enumerate(vals):
                    yield f"{base.__name__}.{name}:{mode}#{i}", base, v, name, mode


def _subclass(base: type, name: str, mode: str, calls: list) -> type:
    return type(f"Lying_{base.__name__}", (base,), {name: _override(name, mode, calls), "__module__": "axis"})


def _as_sub(obs: dict, tq: str) -> dict:
    """The exact value's observation as the subclass instance's: only the type (and the deep root's type) differ."""
    o = dict(obs, type=tq)
    if o.get("deep"):
        d = json.loads(o["deep"])
        d["t"] = tq
        o["deep"] = json.dumps(d, sort_keys=True, separators=(",", ":"))
    return o


def axis_failures(judge=J) -> list[str]:
    """Each cell: the observation of the LYING subclass instance equals the exact value's (CPython's underlying value),
    with ZERO calls of the override. Also an exception subclass x every overridable exception attribute."""
    bad = []
    for cid, base, v, name, mode in axis_cells():
        calls: list = []
        sub = _subclass(base, name, mode, calls)
        try:
            x = sub(v)
        except _UserCalled:
            continue  # the override runs at construction (e.g. a container's `__iter__` feeding `__init__`): no cell
        del calls[:]
        want = _as_sub(judge.observe(v), judge.qualname(sub))
        try:
            got = judge.observe(x)
        except _UserCalled as e:
            bad.append(f"{cid}: the observer called the override ({e})")
            continue
        except Exception as e:  # noqa: BLE001 -- an observer that fails on a lie is RED too
            bad.append(f"{cid}: the observer raised {type(e).__name__}: {e} ({len(calls)} user call(s))")
            continue
        if calls:
            bad.append(f"{cid}: {len(calls)} user call(s) {sorted(set(calls))}")
        diff = judge.compare(want, got)
        if diff:
            bad.append(f"{cid}: differs on {diff}: want {[want[k] for k in diff]} got {[got.get(k) for k in diff]}")
    for name in AXIS_EXC_ATTRS:
        for mode in ("lie", "raise"):
            for args in ((NNAN,), (IntSub(1), "s"), ()):
                calls = []
                sub = type("LyingError", (ValueError,), {name: _override(name, mode, calls), "__module__": "axis"})
                try:
                    e = sub(*args)
                except _UserCalled:
                    continue
                del calls[:]
                want = dict(judge.observe_exception(ValueError(*args)), type=judge.qualname(sub))
                if name == "__str__" or not all(type(a) in judge.BUILTIN_VALUE_TYPES for a in args):
                    # round 2 (R2-M3): a class with its own `__str__`, or a non-exact arg: the text is not computed
                    want["str"] = judge.STR_NOT_INVOKED + "|arg types=" + ",".join(judge.qualname(type(a)) for a in args)
                try:
                    got = judge.observe_exception(e)
                except _UserCalled as u:
                    bad.append(f"ValueError.{name}:{mode}{args!r}: the observer called the override ({u})")
                    continue
                except Exception as u:  # noqa: BLE001
                    bad.append(f"ValueError.{name}:{mode}{args!r}: the observer raised {type(u).__name__}: {u}")
                    continue
                if calls:
                    bad.append(f"ValueError.{name}:{mode}{args!r}: {len(calls)} user call(s)")
                diff = judge.compare(want, got)
                if diff:
                    bad.append(f"ValueError.{name}:{mode}{args!r}: differs on {diff}")
    return bad


def test_the_observer_runs_no_user_code_on_the_generated_axis():
    """THE generated axis (Codex r10 B2): every builtin value type's subclass x every overridable name (by
    introspection) set to LIE or to RAISE x the value catalogue: the observation equals CPython's underlying value,
    with zero user calls (counted)."""
    cells = list(axis_cells())
    assert len({b for _c, b, *_r in cells}) == len(AXIS_VALUES) and len(cells) > 1000, len(cells)
    bad = axis_failures()
    assert bad == [], "\n".join(bad[:40])
    print(f"[axis] {len(cells)} value cells + {len(AXIS_EXC_ATTRS) * 2 * 3} exception cells: 0 user calls, all exact")


# ---------------------- round 2 (Codex r1 B3; RCA_diffkit.md R2-M3): every observed POSITION x a counting user object
# Codex r1: `ValueError(A())` with a user `A.__str__` ran it during observation; the value axis above overrides the
# OBSERVED value's class only, never an object placed elsewhere. Here a SPY (every dunder, by introspection, counts its
# calls; plus `__getattr__` / `__getattribute__` / a `__class__` property) sits at every position an observation
# reads: the value itself, every container slot, every exception slot (args at depth 1 and 2, a KeyError arg, the
# cause's and the context's args, a field a builtin text slot reads). Each cell: the observer runs with ZERO calls.
SPY_SKIP = {"__new__", "__init__", "__init_subclass__", "__subclasshook__", "__del__", "__class_getitem__",
            "__getattribute__", "__getattr__", "__setattr__", "__delattr__", "__class__", "__dict__", "__doc__",
            "__module__", "__weakref__", "__slots__", "__annotations__", "__firstlineno__", "__static_attributes__",
            "__qualname__", "__name__", "__mro__", "__bases__", "__basicsize__", "__itemsize__", "__flags__",
            "__text_signature__", "__dictoffset__", "__weakrefoffset__", "__base__", "__abstractmethods__"}
SPY_PROTOCOL = ("__float__", "__int__", "__index__", "__complex__", "__bytes__", "__fspath__", "__round__",
                "__trunc__", "__floor__", "__ceil__", "__len__", "__iter__", "__reversed__", "__contains__",
                "__getitem__", "__bool__", "__abs__", "__neg__", "__pos__", "__invert__", "__call__", "__enter__",
                "__exit__", "__length_hint__", "__missing__", "__buffer__", "__release_buffer__", "__get__", "__set__",
                "__set_name__", "__instancecheck__", "__subclasscheck__", "__mro_entries__", "__copy__", "__deepcopy__")


def _spy_names(base: type) -> list[str]:
    return sorted((set(dir(base)) | set(dir(object)) | set(SPY_PROTOCOL)) - SPY_SKIP)


def _spy_class(base: type, calls: list, module: str = "spy") -> type:
    """A class over `base` (object, or a builtin value type: its subclass) whose EVERY dunder counts its calls."""
    def hook(n, orig):
        def f(self, *a, **k):
            calls.append(n)
            if orig is not None:
                return orig(self, *a, **k)
            return {"__hash__": 7, "__eq__": NotImplemented, "__bool__": True, "__len__": 0, "__repr__": "SPY",
                    "__str__": "SPY", "__format__": "SPY", "__float__": 1.0, "__int__": 1, "__index__": 1,
                    "__complex__": 1j, "__bytes__": b"SPY", "__iter__": iter(())}.get(n)
        return f
    ns = {}
    for n in _spy_names(base):
        orig = getattr(base, n, None) if base is not object else None
        if n in ("__hash__", "__eq__", "__ne__", "__repr__", "__str__") and base is object:
            orig = getattr(object, n)
        ns[n] = hook(n, orig if callable(orig) else None)

    def ga(self, n):
        calls.append("__getattribute__:" + n)
        return object.__getattribute__(self, n)

    def gattr(self, n):
        calls.append("__getattr__:" + n)
        raise AttributeError(n)
    ns["__getattribute__"] = ga
    ns["__getattr__"] = gattr
    ns["__class__"] = property(lambda self: (calls.append("__class__"), int)[1])
    ns["__module__"] = module
    return type(f"Spy_{base.__name__}", (base,), ns)


SPY_BASES = {object: None, int: 3, float: -0.0, str: "s", tuple: (1.5,), list: [NNAN], dict: {1: 2}, frozenset: frozenset({1})}
# round 3 (Codex r2 B2: a user class saying `__module__ = 'numpy'` was admitted as a library value): the spy's
# `__module__` spelling is an axis of its own: every library package and submodule spelling the judge could be fooled
# by, and the plain one
SPY_MODULES = ("spy", "numpy", "pandas", "numpy._core.multiarray", "pandas._libs.missing", "numpy.float64", "builtins")


def _positions(x) -> dict:
    """{position: (kind, the observed object)} with the spy `x` at that position (built BEFORE counting starts)."""
    hashable = True
    try:
        hash(x)
    except TypeError:
        hashable = False
    out = {"value": ("v", x), "tuple element": ("v", (1, x)), "list element": ("v", [x]),
           "dict value": ("v", {"k": x}), "nested element": ("v", [(0.5, [x])]), "complex sibling": ("v", (1j, x)),
           "exception arg": ("e", ValueError(x)), "exception args (2)": ("e", ValueError("m", x)),
           "exception arg depth 2": ("e", ValueError((x,))), "KeyError arg": ("e", KeyError(x)),
           "OSError filename": ("e", OSError(2, "No such file", x)), "OSError strerror": ("e", OSError(2, x)),
           "ImportError msg": ("e", ImportError(x)), "exception group message": ("e", None)}
    if hashable:
        out.update({"dict key": ("v", {x: 1}), "set element": ("v", {x}), "frozenset element": ("v", frozenset({x}))})
    try:
        out["exception group message"] = ("e", ExceptionGroup(x, [ValueError(1)]))
    except TypeError:
        del out["exception group message"]  # the message must be a str: only a str subclass can stand there
    c = ValueError("outer")
    c.__cause__ = ValueError(x)
    out["cause arg"] = ("e", c)
    t = ValueError("outer")
    t.__context__ = KeyError((x,))
    out["context arg"] = ("e", t)
    i = ImportError("m")
    i.msg = x  # a field the builtin text slot reads, assigned after construction
    out["ImportError msg field"] = ("e", i)
    out["SyntaxError msg"] = ("e", SyntaxError(x))
    try:
        out["exception group of a user-arg exception"] = ("e", ExceptionGroup("eg", [ValueError(x)]))
    except TypeError:
        pass
    u = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")
    u.reason = x if isinstance(x, str) else "bad"  # the setter takes a str (a str spy only)
    out["UnicodeDecodeError reason field"] = ("e", u)
    return out


def position_failures(judge=J, modules=SPY_MODULES) -> tuple[int, list[str]]:
    n, bad = 0, []
    for (base, v), module in ((bv, m) for bv in SPY_BASES.items() for m in modules):
        calls: list = []
        cls = _spy_class(base, calls, module)
        try:
            x = cls() if base is object else cls(v)
        except Exception as e:  # noqa: BLE001
            bad.append(f"Spy_{base.__name__}: cannot construct ({e})")
            continue
        for pos, (kind, obj) in _positions(x).items():
            pos = pos if module == "spy" else f"{pos} [__module__={module}]"
            n += 1
            del calls[:]
            try:
                (judge.observe if kind == "v" else judge.observe_exception)(obj)
            except BaseException as e:  # noqa: BLE001 -- an observer that fails on a spy is RED too
                bad.append(f"Spy_{base.__name__} @ {pos}: the observer raised {type(e).__name__}: {e}")
                continue
            if calls:
                bad.append(f"Spy_{base.__name__} @ {pos}: {len(calls)} user call(s) {sorted(set(calls))[:6]}")
    return n, bad


def test_the_observer_runs_no_user_code_at_any_position():
    """Codex r1 B3 (`sweep_judge/__init__.py:551`): every observed position x a spy over object and over each builtin
    value type (every dunder counting): 0 calls in every cell, the reviewer's `ValueError(A())` first."""
    calls = []

    class A:
        def __str__(self):
            calls.append(1)
            return "m"
    o = J.observe_exception(ValueError(A()))
    assert calls == [] and o["str"].startswith(J.STR_NOT_INVOKED), (calls, o)
    assert J.observe_exception(ValueError("m"))["str"] == "m"  # paired: an exact arg's text IS observed
    assert J.observe_exception(KeyError("k"))["str"] == "'k'" and J.observe_exception(OSError(2, "x", "f"))["str"] == \
        "[Errno 2] x: 'f'"
    # a user exception class whose `__module__` SAYS builtins (every exec'd class does): its own `__str__` never runs
    spoof = type("Spoof", (ValueError,), {"__module__": "builtins", "__str__": lambda self: calls.append(2) or "LIE"})
    o = J.observe_exception(spoof("m"))
    assert calls == [] and o["str"] == J.STR_NOT_INVOKED + "|arg types=builtins.str", (calls, o)
    n, bad = position_failures()
    assert n > 100 and bad == [], "\n".join(bad[:40])
    print(f"[positions] {n} cells (spies over {[b.__name__ for b in SPY_BASES]}): 0 user calls")


def _judge_from(src: str):
    m = _types.ModuleType("sweep_judge_mutant")
    m.__file__ = J.__file__
    exec(compile(src, "sweep_judge_mutant", "exec"), m.__dict__)  # noqa: S102 -- a mutant of THE judge text
    return m


# the type-exact mutants that are LIVE (they run): each must turn generated axis cells RED, r10's `float(v)` first
AXIS_KILLS = ("codex r10 B2: the bits through float(v)", "repr through the value", "str through the value",
              "eq through the value", "hash through the value", "a container iterated by its own __iter__",
              "a dict read by its own items()", "a complex part by its own property", "the base by isinstance",
              "a len() of the value", "an exception's args by its own attribute")
# round 2: `str(e)` INSIDE the guard is equivalent to the guarded slot (a class with no `__str__` of its own dispatches
# to its builtin owner's slot), so only the AST whitelist can see it (`test_the_observer_reads_only_type_exact`); the
# unguarded slot (Codex r1 B3) is killed by the POSITIONS axis below
TYPE_EXACT_LINT_ONLY = ("an exception's text by its own __str__", "the guard reads a field through the value",
                        "a format of the value", "a truth test of the value", "an observed value returned",
                        "an observed value into a clean parameter")


@pytest.mark.parametrize("mutant", AXIS_KILLS)
def test_each_type_exact_mutant_is_killed_by_the_axis(mutant):
    a, b = TYPE_EXACT_MUTANTS[mutant]
    bad = axis_failures(_judge_from(JUDGE_SRC.replace(a, b)))
    assert bad, f"{mutant}: survives the generated axis"
    print(f"[axis-kill] {mutant}: {len(bad)} cell(s) RED; first: {bad[0][:160]}")


NODE_PROBE = r"""
import { observe, observeError, fromWire } from %s;
const vals = [fromWire({t: "float", b: "fff8000000000000"}), fromWire({t: "float", b: "8000000000000000"}),
              fromWire({t: "float", b: "3ff0000000000000"}), fromWire({t: "float", b: "3ff8000000000000"}),
              0, 3, 2n ** 70n, true, "s", null, undefined];
const e = new Error("boom"); e.name = "ValueError";
process.stdout.write(JSON.stringify([...vals.map(observe), observeError(e)]));
"""


def test_the_v8_observer_and_decoder_read_the_representation(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is required for the V8 decoder test")
    p = tmp_path / "probe.mjs"
    p.write_text(NODE_PROBE % json.dumps(J.V8_OBSERVER.as_uri()), encoding="utf-8")
    recs = json.loads(subprocess.run([node, str(p)], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    got = [J.decode_v8(r) for r in recs]
    want = [J.observe(NNAN), J.observe(-0.0), J.observe(1.0), J.observe(1.5), J.observe(0), J.observe(3),
            J.observe(2**70), J.observe(True), J.observe("s"), J.observe(None)]
    for i, (w, g) in enumerate(zip(want, got)):
        assert J.compare(w, g) == [], (i, w, g)
    assert got[10]["type"] == "js.undefined:" and J.compare(J.observe(None), got[10])
    assert got[11] == {"kind": "raise", "type": "builtins.ValueError", "str": "boom", "args": J.UNOBSERVED}
    # Codex r4 B4's witness: CPython `abs(-0.0)` is the float 0.0; an UNBOXED 0 (isint) decodes as the int 0: RED
    assert J.compare(J.observe(abs(-0.0)), got[4]) != []
    assert J.compare(J.observe(abs(-0.0)), J.decode_v8({"js": "number", "boxed": True, "pyfloat": True, "bits": "0" * 16})) == []
    # a bare `Number` object (no `__pyfloat__`) is no Python float
    assert J.compare(J.observe(0.0), J.decode_v8({"js": "number", "boxed": True, "pyfloat": False, "bits": "0" * 16}))
    assert J.decode_v8(recs[0], identity=True)["is"] == J.UNOBSERVED


def test_the_js_lane_decoder_flags_a_representation_conflict():
    box = {"js": "number", "boxed": True, "pyfloat": True, "bits": "4000000000000000"}
    ok = {"type": "builtins.float", "repr": "2.0", "str": "2.0", "eq_self": "True", "hash": "2", "isfloat": True,
          "isnone": False, "is": [], "reflexive": True, "salted": False, "v8": json.dumps(box), "v8f": json.dumps(box),
          "deep": ["f", "builtins.float", json.dumps(box), json.dumps(box)]}
    assert J.compare(J.observe(2.0, refs=[]), J.decode_js_lane(json.dumps(ok))) == []
    bad = dict(ok, v8=json.dumps({"js": "number", "boxed": False, "bits": "4000000000000000"}))
    d = J.decode_js_lane(json.dumps(bad))
    assert d["type"] == "builtins.float!v8:builtins.int" and J.compare(J.observe(2.0, refs=[]), d) == ["type"]
    # a JS-lane program without the structure report (`deep`) is UNOBSERVED there, never equal
    assert J.compare(J.observe(2.0, refs=[]), J.decode_js_lane(json.dumps({k: v for k, v in ok.items() if k != "deep"}))) \
        == ["deep"]
    # the structure inside a tuple: a NaN element's bits come from its V8 record
    nn = json.dumps({"js": "number", "boxed": False, "bits": "fff8000000000000"})
    tup = dict(ok, type="builtins.tuple", repr="(nan,)", str="(nan,)", eq_self="True", hash="<not-reflexive>",
               isfloat=False, v8=json.dumps({"js": "object", "ctor": "Array"}), v8f="",
               deep=["e", "builtins.tuple", [["f", "builtins.float", nn, nn]]])
    want = J.observe((J._from_bits("fff8000000000000"),), refs=[])
    assert J.compare(want, J.decode_js_lane(json.dumps(tup))) == []
    assert J.compare(J.observe((float("nan"),), refs=[]), J.decode_js_lane(json.dumps(tup))) == ["deep"]
    r = J.decode_js_lane(json.dumps({"raise": ["builtins.ValueError", "m", "('m',)",
                                               ["e", "builtins.tuple", [["r", "builtins.str", "'m'"]]], None, None,
                                               False]}))
    assert J.compare(J.observe_exception(ValueError("m")), r) == []


# ------------------------------------------------------------------ nanprop r8/r9: the JS codegen lane's own observer
# Codex r7 B1 (RCA_nanprop.md R8-B): an ATTRIBUTE call of the V8 recorder lowered to `__pyApply(fn, globalThis, [r])`,
# and V8 silences an sNaN stored in that array literal once it has double feedback (40 warm calls with `1.5`).
# Codex r8 B1 (RCA R9 M9-1): the same loss through a PLAIN array literal on the complex arm
# (`_sj_obs([float(x.real)][0])`), which the r8 pattern guard did not list and no live control exercised. From r9 the
# transport is STRUCTURAL (one emitter `_sj_rec`, checked on the observer's AST) and MEASURED (a live unquieted-sNaN
# control per arm, all in one program, whose V8 block coverage of every `_sj_*` function must be complete). These
# tests run THE observer through the ship `pyths` (the JS lane is a `pyths run` program), so they need the release
# binary; without it they FAIL (a skipped judge control is a vacuous one).
import ast  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SNAN = "fff0000000000001"  # Codex's witness: a negative signalling NaN with payload 1
QNAN = "fff8000000000001"  # CPython 3.14.7's `snan + 0.0` (the quiet bit set; sign and payload kept)
WARM = 40


def _pyths() -> str:
    p = os.environ.get("PYTHSCRIBE_PYTHS") or str(REPO / "target" / "release" / "pyths")
    if not Path(p).is_file() or not shutil.which("node"):
        pytest.fail(f"the JS-lane judge controls need the release pyths ({p}) and node; build it with "
                    "`cargo build --release -p pyths_cli` (never skipped: a skipped control is vacuous)")
    return p


# the classes the controls' results have (named by identity in `_sj_type`); `bytes` is deliberately ABSENT, so the
# type-table fall-through arm is a control too
_JS_TYPES = ["float", "int", "bool", "str", "complex", "tuple", "list", "dict", "set", "frozenset", "type(None)",
             "ValueError", "TypeError", "KeyboardInterrupt"]
_JS_PRELUDE = ("import json\nimport math\n\n_SJ_TYPES = {"
               + ", ".join(f"'builtins.{t if t != 'type(None)' else 'NoneType'}': {t}" for t in _JS_TYPES) + "}\n")


def _compile_js(tmp_path: Path, src: str, name: str) -> str:
    py = tmp_path / f"{name}.py"
    py.write_text(src, encoding="utf-8")
    out = tmp_path / f"{name}.js"
    p = subprocess.run([_pyths(), "compile", str(py), "-o", str(out)], capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert p.returncode == 0, p.stderr
    return out.read_text(encoding="utf-8")


# ---------------------------------------------------------------- the structural check (RCA R9 M9-1 (b) 1)
_TRANSPORT_FORMS = ("a parameter of the enclosing function, optionally under the type-exact float read "
                    f"{J.JS_LANE_EXACT_FLOAT}() and .real / .imag")


def _transport_arg_ok(arg: ast.expr, params: set[str]) -> bool:
    if isinstance(arg, ast.Name):
        return arg.id in params
    if isinstance(arg, ast.Attribute):
        return arg.attr in ("real", "imag") and _transport_arg_ok(arg.value, params)
    if isinstance(arg, ast.Call):
        return (isinstance(arg.func, ast.Name) and arg.func.id == J.JS_LANE_EXACT_FLOAT and len(arg.args) == 1
                and not arg.keywords and _transport_arg_ok(arg.args[0], params))
    return False


# the V8 hooks the preload installs as globals; the observer binds each ONCE, as a bare global name, in a module-level
# alias (`_sj_obs = __sweepJudgeObserve`): a bare unbound name compiles to the host global itself on every build, where
# `globalThis.<name>` is an attribute read of a host object that the attribute authority governs
_SJ_HOOKS = ("__sweepJudgeObserve", "__sweepJudgeFloat", "__sweepJudgeEmit")


def transport_violations(src: str) -> list[str]:
    """THE structural check of the observer's float transport, on its Python AST (`[]` = sound):
    * the V8 recorder alias `_sj_obs` is called exactly once, in `_sj_rec`, on `_sj_rec`'s own parameter;
    * every call of `_sj_rec` has one argument that is the enclosing function's own parameter (never re-bound in that
      function), optionally under `float()` and `.real` / `.imag`: so a float reaches the recorder only as a direct
      parameter, never through a display, subscript, starred value, comprehension or local;
    * neither name is used any other way (no alias `f = _sj_rec`, no `globalThis` access, and no V8 hook global
      (`__sweepJudgeObserve` / `__sweepJudgeFloat` / `__sweepJudgeEmit`) reached outside its module-level alias)."""
    tree = ast.parse(src)
    out: list[str] = []
    rec, obs = J.JS_LANE_RECORD, J.JS_LANE_OBSERVE
    calls_obs: list[tuple[str, ast.Call]] = []
    for fn in [n for n in tree.body if isinstance(n, ast.FunctionDef)]:
        params = {a.arg for a in fn.args.args}
        stored = {t.id for n in ast.walk(fn) for t in ([n.target] if isinstance(n, (ast.AugAssign, ast.For,
                                                                                    ast.comprehension))
                                                         else n.targets if isinstance(n, ast.Assign) else [])
                  if isinstance(t, ast.Name)}
        stored |= {n.name for n in ast.walk(fn) if isinstance(n, ast.ExceptHandler) and n.name}
        stored |= {n.target.id for n in ast.walk(fn) if isinstance(n, ast.NamedExpr)}
        direct = params - stored
        for n in ast.walk(fn):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == obs:
                calls_obs.append((fn.name, n))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == rec:
                if len(n.args) != 1 or n.keywords or not _transport_arg_ok(n.args[0], direct):
                    out.append(f"{fn.name}: {rec}({ast.unparse(n)[len(rec) + 1:-1]}) is not {_TRANSPORT_FORMS}")
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and n.id in (rec, obs):
            parent_ok = any(isinstance(c, ast.Call) and c.func is n for c in ast.walk(tree))
            alias_def = any(isinstance(a, ast.Assign) and n in a.targets and a in tree.body for a in ast.walk(tree))
            if not parent_ok and not alias_def:
                out.append(f"{n.id} used as a value (line {n.lineno}): only a direct call is a transport")
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "globalThis":
            alias = any(isinstance(a, ast.Assign) and a.value is n and a in tree.body for a in ast.walk(tree))
            if not alias:
                out.append(f"globalThis.{n.attr} reached outside a module-level alias (line {n.lineno})")
        if isinstance(n, ast.Name) and n.id in _SJ_HOOKS:
            alias = any(isinstance(a, ast.Assign) and a.value is n and a in tree.body for a in ast.walk(tree))
            if not alias:
                out.append(f"{n.id} reached outside a module-level alias (line {n.lineno})")
    defs = [f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name == rec]
    if len(calls_obs) != 1 or calls_obs[0][0] != rec or not defs:
        out.append(f"{obs} must be called exactly once, inside {rec}: called in {[f for f, _c in calls_obs]}")
    elif not (len(calls_obs[0][1].args) == 1 and isinstance(calls_obs[0][1].args[0], ast.Name)
              and calls_obs[0][1].args[0].id == defs[0].args.args[0].arg):
        out.append(f"{rec} must pass its own parameter to {obs}: {ast.unparse(calls_obs[0][1])}")
    return out


# the transport mutants the structural check must reject (each a mutation of THE observer text)
STRUCTURAL_MUTANTS = {
    "codex r8: the complex real part through an array literal":
        ("_sj_rec(_sj_ffl(x.real))", "_sj_rec([_sj_ffl(x.real)][0])"),
    "codex r10 B2: the float read by float() (a subclass's __float__)":
        ("_sj_rec(x), _sj_rec(_sj_ffl(x))]", "_sj_rec(x), _sj_rec(float(x))]"),
    "a float element through a re-bound local":
        ('def _sj_float_node(x):\n    return ["f", _sj_type(x), _sj_rec(x),',
         'def _sj_float_node(x):\n    x = [x][0]\n    return ["f", _sj_type(x), _sj_rec(x),'),
    "the recorder called outside the one emitter":
        ('"v8": _sj_rec(r),', '"v8": _sj_obs(r),'),
    "the emitter fed a subscript":
        ("    return _sj_obs(v)\n", "    return _sj_obs([v][0])\n"),
    "the emitter aliased":
        ("def _sj_v8f(r):\n", "_sj_alias = _sj_rec\n\n\ndef _sj_v8f(r):\n"),
    "the recorder reached through globalThis":
        ("    return _sj_obs(v)\n", "    return globalThis.__sweepJudgeObserve(v)\n"),
    "the recorder reached as a bare global":
        ("    return _sj_obs(v)\n", "    return __sweepJudgeObserve(v)\n"),
}


def test_the_observer_has_one_float_transport():
    """RCA R9 M9-1 (b) 1: THE observer's floats reach the V8 recorder through ONE emitter, on a direct parameter; each
    transport mutant (Codex r8's form first) is RED."""
    assert transport_violations(J.JS_LANE_SHOW) == []
    sites = [n for n in ast.walk(ast.parse(J.JS_LANE_SHOW))
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == J.JS_LANE_RECORD]
    assert len(sites) == 6, [ast.unparse(s) for s in sites]  # v8, v8f, a float's two records, complex real / imag
    for name, (a, b) in STRUCTURAL_MUTANTS.items():
        assert J.JS_LANE_SHOW.count(a) == 1, f"{name}: the anchor occurs {J.JS_LANE_SHOW.count(a)} times"
        assert transport_violations(J.JS_LANE_SHOW.replace(a, b)), f"{name}: the structural check is GREEN"


# ---------------------------------------------------------------- THE whitelist check (r10; RCA R10 M10-1 (b) 2)
FLOAT_PATHS = Path(__file__).resolve().with_name("js_float_paths.mjs")


def observer_functions(show: str) -> list[str]:
    return [n.name for n in ast.parse(show).body if isinstance(n, ast.FunctionDef)]


def float_path_violations(tmp_path: Path, show: str, functions: list[str] | None = None) -> list[str]:
    """THE check: the emitted JS of the WHOLE observer program (`show`, every arity it defines) walked by
    `js_float_paths.mjs` (a whitelist of the uses a value that may be a float may have; `[]` = sound). `functions`:
    the set the program must define (default: THE observer's, so a mutant that adds or drops one is RED)."""
    js = tmp_path / "fp.js"
    js.write_text(_compile_js(tmp_path, _JS_PRELUDE + show, "fp"), encoding="utf-8")
    cfg = tmp_path / "fp.json"
    cfg.write_text(json.dumps({"nonfloat": list(J.JS_LANE_NONFLOAT_PARAMS),
                               "functions": functions or observer_functions(J.JS_LANE_SHOW)}), encoding="utf-8")
    p = subprocess.run(["node", "--expose-internals", str(FLOAT_PATHS), str(js), str(cfg)], capture_output=True,
                       text=True, encoding="utf-8", timeout=120)
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads(p.stdout)


def _show_call(n: int) -> tuple[str, str]:
    call = ", ".join(f"a{i}" for i in range(n))
    ps = "".join(f", a{i}" for i in range(n))
    return f"_sj_emit{n}(cid, f({call}){ps})", call


# the forms the whitelist must reject (each a mutation of THE observer text); Codex r9's first, then the same form at
# EVERY arity the template emits (derived), then every other transport family r5-r9 met or a reviewer could write
WHITELIST_MUTANTS = {
    "codex r9: _sj_show2 binds the result through an array literal":
        ("        _sj_emit2(cid, f(a0, a1), a0, a1)\n", "        r = [f(a0, a1)][0]\n        _sj_emit2(cid, r, a0, a1)\n"),
    **{f"show{n}: the result through an array literal": (_show_call(n)[0],
                                                          _show_call(n)[0].replace(f"f({_show_call(n)[1]})",
                                                                                   f"[f({_show_call(n)[1]})][0]"))
       for n in range(J.JS_LANE_MAX_ARITY + 1)},
    **{f"show{n}: the result bound to a local": (f"        {_show_call(n)[0]}\n",
                                                f"        r = f({_show_call(n)[1]})\n        "
                                                + _show_call(n)[0].replace(f"f({_show_call(n)[1]})", "r") + "\n")
       for n in range(J.JS_LANE_MAX_ARITY + 1)},
    "show0: the result through a tuple": ("_sj_emit0(cid, f())", "_sj_emit0(cid, (f(),)[0])"),
    "emit4: the value re-bound through an array": ("def _sj_emit4(cid, r, a0, a1, a2, a3):\n",
                                                   "def _sj_emit4(cid, r, a0, a1, a2, a3):\n    r = [r][0]\n"),
    "the value through a dict": ('"v8": _sj_rec(r),', '"v8": _sj_rec({"v": r}["v"]),'),
    "a comprehension in the deep walk (pySeq copy)": (
        "        es = []\n        for e in _sj_liter(x):\n            es.append(_sj_deep(e, anc))\n        anc.pop()\n        return [\"e\"",
        "        es = [_sj_deep(e, anc) for e in _sj_liter(x)]\n        anc.pop()\n        return [\"e\""),
    "a dict's items copied by list()": ("        for p in dict.items(x):\n            pair = []",
                                        "        for p in list(dict.items(x)):\n            pair = []"),
    "a starred kernel call": ("_sj_emit1(cid, f(a0), a0)", "_sj_emit1(cid, f(*[a0]), a0)"),
    "a variadic show (*args rest + spread)": (
        "def _sj_show1(cid, f, a0):\n    _sj_entered[0] = False\n    try:\n        _sj_emit1(cid, f(a0), a0)",
        "def _sj_show1(cid, f, *args):\n    _sj_entered[0] = False\n    a0 = args[0]\n    try:\n        _sj_emit1(cid, f(*args), a0)"),
    "a JSON round trip": ('"v8": _sj_rec(r),', '"v8": _sj_rec(json.loads(json.dumps(r))),'),
    "an alias of the emitter": ("def _sj_v8f(r):\n", "_sj_alias = _sj_rec\n\n\ndef _sj_v8f(r):\n"),
    "the recorder through globalThis": ("    return _sj_obs(v)\n", "    return globalThis.__sweepJudgeObserve(v)\n"),
    "the recorder as a bare global": ("    return _sj_obs(v)\n", "    return __sweepJudgeObserve(v)\n"),
    "the recorder outside the emitter": ('"v8": _sj_rec(r),', '"v8": _sj_obs(r),'),
    "the emitter fed a subscript": ("    return _sj_obs(v)\n", "    return _sj_obs([v][0])\n"),
    "an observer function returning its value": ("def _sj_type(x):\n    for", "def _sj_type(x):\n    return x\n    for"),
    "a float pushed on the ancestor stack": (
        "    if isinstance(x, float):\n        return _sj_float_node(x)\n",
        "    if isinstance(x, float):\n        anc.append(x)\n        return _sj_float_node(anc[-1])\n"),
    "codex r8: the complex real part through an array literal": ("_sj_rec(_sj_ffl(x.real))", "_sj_rec([_sj_ffl(x.real)][0])"),
    "r10 close-out: a type-exact alias used as a value": ("def _sj_v8f(r):\n", "_sj_al = _sj_ffl\n\n\ndef _sj_v8f(r):\n"),
    "r10 close-out: a type-exact alias bound to another slot": ("_sj_ffl = float.__float__\n", "_sj_ffl = float.__repr__\n"),
    "an exception's args through an array literal": ("_sj_deep(e.args, [])", "_sj_deep([e.args][0], [])"),
    "the value stored in the is-list": ("        ids.append(0)\n    _sj_emit(cid, r, ids)\n\n\ndef _sj_show1",
                                        "        ids.append(r)\n    _sj_emit(cid, r, ids)\n\n\ndef _sj_show1"),
    "a float passed as a non-float parameter": ('"deep": _sj_deep(r, [])', '"deep": _sj_deep(r, [r])'),
    "an extra observer function": ("def _sj_v8f(r):\n", "def _sj_more(v):\n    return _sj_rec(v)\n\n\ndef _sj_v8f(r):\n"),
}


def test_the_observer_float_paths_are_whitelisted(tmp_path):
    """RCA R10 M10-1 (b) 2: every function of THE observer program, at every arity, uses a possibly-float value only
    in the whitelisted forms (`js_float_paths.mjs`); each mutant above is RED, Codex r9's first."""
    # r10 close-out: + the five type-exact readers (_sj_xrepr, _sj_xstr, _sj_xeq, _sj_thash, _sj_xhash)
    assert len(observer_functions(J.JS_LANE_SHOW)) == 22 + 2 * (J.JS_LANE_MAX_ARITY + 1)  # r2: +4 text rule, +1 fs hash
    assert float_path_violations(tmp_path, J.JS_LANE_SHOW) == []
    green = []
    for name, (a, b) in WHITELIST_MUTANTS.items():
        assert J.JS_LANE_SHOW.count(a) == 1, f"{name}: the anchor occurs {J.JS_LANE_SHOW.count(a)} times"
        v = float_path_violations(tmp_path, J.JS_LANE_SHOW.replace(a, b))
        print(f"[whitelist] {name}: {len(v)} violation(s); first: {v[:1]}")
        if not v:
            green.append(name)
    assert green == [], f"the whitelist accepts: {green}"


# W7 names the codegen's `catch` lowering: a handler runs with the caught exception as the handled one
# (`$exc = __pyExcEnter($exc)`, `const $c = __pyX.cur, $p = $c.v; $c.v = $exc;` .. `$c.v = $p;`, `throw
# __pyExcLeave($cx)`); the whitelist accepts each form ONLY on a `catch` parameter (the restore: only the saved
# value). Each planted misuse (the emitted JS of `_sj_show1`, an operand in the exception's place, or the entry bound
# to a second name) is RED.
W7_JS_PLANTS = {
    "the catch entry of an operand": ("$exc = __pyExcEnter($exc);", "$exc = __pyExcEnter(a0);"),
    "the handler store of an operand": ("$c.v = $exc;", "$c.v = a0;"),
    "the handler restore of an operand": ("$c.v = $p;", "$c.v = a0;"),
    "the exceptional exit of an operand": ("throw __pyExcLeave($cx);", "throw __pyExcLeave(a0);"),
    "the catch entry bound to a second name": ("$exc = __pyExcEnter($exc);",
                                               "$exc = __pyExcEnter($exc); let q = __pyExcEnter($exc);"),
    "the exception stored through an array": ("$c.v = $exc;", "$c.v = [$exc][0];"),
}


def test_the_catch_lowering_forms_are_accepted_only_on_the_caught_exception(tmp_path):
    js = _compile_js(tmp_path, _JS_PRELUDE + J.JS_LANE_SHOW, "w7")
    cfg = tmp_path / "w7.json"
    cfg.write_text(json.dumps({"nonfloat": list(J.JS_LANE_NONFLOAT_PARAMS),
                               "functions": observer_functions(J.JS_LANE_SHOW)}), encoding="utf-8")

    def violations(text: str) -> list[str]:
        f = tmp_path / "w7_case.js"
        f.write_text(text, encoding="utf-8")
        p = subprocess.run(["node", "--expose-internals", str(FLOAT_PATHS), str(f), str(cfg)], capture_output=True,
                           text=True, encoding="utf-8", timeout=120)
        assert p.returncode == 0, p.stderr[-2000:]
        return json.loads(p.stdout)

    assert violations(js) == []
    a, b = js.index("function _sj_show1("), js.index("function _sj_show2(")
    show1 = js[a:b]
    for name, (old, new) in W7_JS_PLANTS.items():
        assert show1.count(old) >= 1, f"{name}: the emitted _sj_show1 has no `{old}` (the catch lowering changed: W7)"
        v = violations(js[:a] + show1.replace(old, new, 1) + js[b:])
        assert v and all(x.startswith("_sj_show1:") for x in v), f"{name}: GREEN or misplaced: {v}"


# sweep18: the codegen's current top-level shapes the whitelist accepts (a hoisted `const $kN = pyTuple(<strings>)`
# referenced by the `_sj_exc_fields` table, `__pyOwnMade(<fn>).__pyparams__ = [..]`, `_sj_entered =
# __pyNewMadeL([false])`). Each is accepted ONLY in exactly that shape: every planted neighbour below is RED.
TOPLEVEL_JS_PLANTS = {
    "a hoisted constant holding a non-literal": ('const $k2 = pyTuple("msg");', 'const $k2 = pyTuple(_sj_obs);'),
    "a hoisted constant that is not a pyTuple": ('const $k2 = pyTuple("msg");', 'const $k2 = ["msg"];'),
    "a hoisted-looking name that is a let": ('const $k2 = pyTuple("msg");', 'let $k2 = pyTuple("msg");'),
    "the field table naming an unhoisted identifier": ("pyTuple(OSError, $k0, true)", "pyTuple(OSError, _sj_obs, true)"),
    "the params tag through another wrapper": ("__pyOwnMade(_sj_rec).__pyparams__", "__pyOther(_sj_rec).__pyparams__"),
    "the own-made marker binding an observer function": ('__pyOwnMade(_sj_rec).__pyparams__ = ["v"];',
                                                        '__pyOwnMade(_sj_rec).__pyparams__ = ["v"]; const q = __pyOwnMade(_sj_rec);'),
    "the params tag holding a non-literal": ('__pyOwnMade(_sj_rec).__pyparams__ = ["v"];', "__pyOwnMade(_sj_rec).__pyparams__ = [_sj_obs];"),
    "the entered flag through another constructor": ("__pyNewMadeL([false])", "__pyOther([false])"),
    "the entered flag holding true": ("__pyNewMadeL([false])", "__pyNewMadeL([true])"),
}


def test_the_hoisted_and_stamped_top_level_forms_are_accepted_only_in_their_shape(tmp_path):
    js = _compile_js(tmp_path, _JS_PRELUDE + J.JS_LANE_SHOW, "tl")
    cfg = tmp_path / "tl.json"
    cfg.write_text(json.dumps({"nonfloat": list(J.JS_LANE_NONFLOAT_PARAMS),
                               "functions": observer_functions(J.JS_LANE_SHOW)}), encoding="utf-8")

    def violations(text: str) -> list[str]:
        f = tmp_path / "tl_case.js"
        f.write_text(text, encoding="utf-8")
        p = subprocess.run(["node", "--expose-internals", str(FLOAT_PATHS), str(f), str(cfg)], capture_output=True,
                           text=True, encoding="utf-8", timeout=120)
        assert p.returncode == 0, p.stderr[-2000:]
        return json.loads(p.stdout)

    assert violations(js) == []        # green-before: the real emitted program
    green = []
    for name, (old, new) in TOPLEVEL_JS_PLANTS.items():
        assert js.count(old) == 1, f"{name}: the emitted program has {js.count(old)} `{old}` (re-aim the plant)"
        if not violations(js.replace(old, new, 1)):
            green.append(name)
    assert green == [], f"the whitelist accepts: {green}"


# ---------------------------------------------------------------- the secondary lint over the emitted JS (r8)
# the forms that move a value through a JS array, apply, spread or `arguments` object (RCA R8-B, J1-J4)
_ARRAY_FORMS = [(r"__pyApply\(", "an apply through an argument array"), (r"Reflect\.apply", "Reflect.apply"),
                (r"\.\.\.", "a rest parameter or a spread"), (r"arguments\[", "the arguments object"),
                (r"__pyStarArgs", "a *args spread")]


def array_sites(js: str) -> list[str]:
    """The observer's emitted JS (every `_sj_*` function and alias) lines that move a value through an array, by
    pattern. A SECONDARY lint since r9 (it cannot list every array form: Codex r8's literal); the whitelist check
    (r10) and the measured controls are the gate."""
    out, in_fn = [], False
    for ln in js.splitlines():
        if re.match(r"export (async )?function _sj_\w+\(", ln):
            in_fn = True
        if in_fn or "_sj_" in ln or "sweepJudge" in ln:
            for pat, what in _ARRAY_FORMS:
                if re.search(pat, ln):
                    out.append(f"{what}: {ln.strip()[:160]}")
            # the recorder / operand constructor reached ANY other way than the alias definition
            if "sweepJudge" in ln and not re.fullmatch(r"export let _sj_(obs|flt|out) = __sweepJudge(Observe|Float|Emit);",
                                                      ln.strip()):
                out.append(f"the V8 helper reached outside its alias: {ln.strip()[:160]}")
        if ln.startswith("}"):
            in_fn = False
    return out


# the r7 forms (each a mutation of THE observer text): the lint must be RED on every one
R7_FORMS = {
    "attribute-call observer (r7, Codex's site)":
        lambda s: s.replace("_sj_obs(", "globalThis.__sweepJudgeObserve("),
    "variadic show (r7: *args rest array + spread)":
        lambda s: s.replace(*WHITELIST_MUTANTS["a variadic show (*args rest + spread)"]),
    "attribute-call operand constructor":
        lambda s: s + "\n\ndef _sj_mk(b):\n    return globalThis.__sweepJudgeFloat(b)\n",
    "bare-global observer call":
        lambda s: s.replace("    return _sj_obs(v)\n", "    return __sweepJudgeObserve(v)\n"),
}


def test_the_js_lane_observer_moves_no_value_through_an_array(tmp_path):
    """The r8 lint: the emitted JS of the observer has no apply / spread / `arguments` site, and every r7 form of it
    is RED (the paired negative control). Secondary since r9 (see `test_the_observer_float_paths_are_whitelisted`)."""
    js = _compile_js(tmp_path, _JS_PRELUDE + J.JS_LANE_SHOW, "obs")
    assert array_sites(js) == []
    assert "export let _sj_obs = __sweepJudgeObserve;" in js  # the alias exists (the lint is not vacuous)
    assert re.search(r"export function _sj_rec\(v\) \{", js) and js.count("_sj_obs(") == 1, "one emitter in the JS"
    for n in range(J.JS_LANE_MAX_ARITY + 1):
        assert re.search(rf"export function _sj_show{n}\(cid, f{''.join(f', a{i}' for i in range(n))}\)", js), n
    for name, mutate in R7_FORMS.items():
        mutated = mutate(J.JS_LANE_SHOW)
        assert mutated != J.JS_LANE_SHOW, f"{name}: the mutation anchor moved"
        assert array_sites(_compile_js(tmp_path, _JS_PRELUDE + mutated, "r7")), f"{name}: the lint is GREEN"


def test_the_js_lane_call_spelling():
    assert J.js_lane_call("c", "k", ["1.5", J.js_lane_float(SNAN)]) == f"_sj_show2('c', k, 1.5, _sj_flt('{SNAN}'))"
    with pytest.raises(ValueError):
        J.js_lane_call("c", "k", ["1"] * (J.JS_LANE_MAX_ARITY + 1))
    with pytest.raises(ValueError):
        J.js_lane_float("FFF0")


# ---------------------------------------------------------------- the live controls, DERIVED (r10)
# RCA R10 M10-1 (b) 3. The ARITY set is the `_sj_show<n>` functions THE template defines; the ARM set is the observer's
# own dispatch, read from its AST: the result's own record (`_sj_emit`), every `isinstance` arm of `_sj_deep` (a
# float node, a complex, each container type) and of the exception walk `_sj_chain`. `ARM_TABLE` gives each arm's
# controls; an arm with no entry (or an entry with no arm) is an ERROR, never a silent skip. Every arity x every
# operand position x every arm control is one kernel pair: the correct kernel (CPython's `X + 0.0` in that position:
# it quiets the sNaN to `fff8000000000001`) and the unquieted-sNaN mutant (`X` there, so the program really holds
# `fff0000000000001`). `X` is the kernel's operand `a<p>`, or, at arity 0, the module global `_ck_v`. Each kernel is
# warmed WARM calls with 1.5 (Codex r9's witness: a site with double feedback), then called with the sNaN at `p` and
# 1.5 elsewhere. Containers are built so the PROGRAM holds the exact sNaN: a kernel's own all-number list / dict /
# set display quiets it in the JS codegen (BL-nanprop-r9-1, pre-existing), which is not the observer's transport.
# (arm, the observed field, the correct kernel's body, the mutant's body)
ARM_TABLE = {
    "result": [("scalar", "bits", "return X + 0.0", "return X")],
    "float": [("float-node", "deep", "return ('s', X + 0.0)", "return ('s', X)")],
    "complex": [("complex-real", "deep", "return complex(X + 0.0, 2.5)", "return complex(X, 2.5)"),
                ("complex-imag", "deep", "return complex(2.5, X + 0.0)", "return complex(2.5, X)")],
    "tuple": [("tuple-in-tuple", "deep", "return (1, (X + 0.0,))", "return (1, (X,))")],
    "list": [("list-element", "deep", "return ['s', X + 0.0]", "return ['s', X]")],
    "dict": [("dict-key", "deep", "return _ck_kd(X + 0.0)", "return _ck_kd(X)"),
             ("dict-value", "deep", "return {'a': X + 0.0}", "return {'a': X}")],
    "set": [("set-element", "deep", "return _ck_ks(X + 0.0)", "return _ck_ks(X)")],
    "frozenset": [("frozenset-element", "deep", "return frozenset(_ck_ks(X + 0.0))", "return frozenset(_ck_ks(X))")],
    "BaseException": [
        ("exc-arg", "args", "raise ValueError('s', X + 0.0)", "raise ValueError('s', X)"),
        ("exc-arg-nested", "args", "raise ValueError('s', ('t', X + 0.0))", "raise ValueError('s', ('t', X))"),
        ("exc-cause", "cause", "raise ValueError('a') from ValueError('s', X + 0.0)",
         "raise ValueError('a') from ValueError('s', X)"),
        # the context is ASSIGNED: the JS lane sets no implicit `__context__` (BL-nanprop-r10-1, pinned by `cv_cimpl`)
        ("exc-context", "context", "e = KeyError('t')\n    e.__context__ = ValueError('s', X + 0.0)\n    raise e",
         "e = KeyError('t')\n    e.__context__ = ValueError('s', X)\n    raise e"),
    ],
}
ARM_HELPERS = ("def _ck_kd(k):\n    d = {}\n    d[k] = 's'\n    return d\n\n\n"
               "def _ck_ks(e):\n    s = set()\n    s.add(e)\n    return s\n\n\n_ck_v = 1.5\n")
# r8's scalar siblings (arity 1): only the sign / only the payload of the NaN result changed
SIBLINGS = {
    "m_sign": ("def m_sign(x):\n    return -(x + 0.0)\n", "7ff8000000000001"),
    "m_payload": (f"def m_payload(x):\n    return {J.js_lane_float('fff8000000000003')} if x != x else x + 0.0\n",
                  "fff8000000000003"),
}


def observer_arms(show: str) -> list[str]:
    """THE observer's arm set, from its own AST: "result" (`_sj_emit` records the value itself) plus every type an
    `isinstance` test of `_sj_deep` / `_sj_chain` dispatches on, in order."""
    out, result = [], []
    for fn in ast.parse(show).body:
        if isinstance(fn, ast.FunctionDef) and fn.name == "_sj_emit" and any(
                isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == J.JS_LANE_RECORD
                and isinstance(c.args[0], ast.Name) and c.args[0].id == "r" for c in ast.walk(fn)):
            result = ["result"]
        if isinstance(fn, ast.FunctionDef) and fn.name in ("_sj_deep", "_sj_chain"):
            for st in fn.body:
                if isinstance(st, ast.If) and isinstance(st.test, ast.Call) and getattr(st.test.func, "id", "") == "isinstance":
                    t = st.test.args[1]
                    out += [e.id for e in (t.elts if isinstance(t, ast.Tuple) else [t])]
    return result + out


def arity_slots(show: str) -> list[tuple[int, int | None]]:
    """(arity, the sNaN operand's position) for every `_sj_show<n>` THE template defines: each position of each
    arity; arity 0 has no operand (the kernel reads the module global `_ck_v`)."""
    ns = sorted(int(m.group(1)) for f in observer_functions(show) if (m := re.fullmatch(r"_sj_show(\d+)", f)))
    return [(n, p) for n in ns for p in ([None] if n == 0 else range(n))]


def derived_controls(show: str) -> list[tuple[str, str, str, int, int | None, str, str]]:
    """[(arm, field, label, arity, position, ok kernel name, mutant kernel name)]: the arity x position x arm cross
    product, from THE observer (`observer_arms`, `arity_slots`) and `ARM_TABLE`."""
    arms = observer_arms(show)
    missing, extra = [a for a in arms if a not in ARM_TABLE], [a for a in ARM_TABLE if a not in arms]
    if missing or extra:
        raise KeyError(f"observer arms without a control: {missing}; controls without an observer arm: {extra}")
    out = []
    for a in arms:
        for arm, field, _ok, _mut in ARM_TABLE[a]:
            for n, p in arity_slots(show):
                tag = f"{arm.replace('-', '_')}_{n}_{'g' if p is None else p}"
                out.append((arm, field, f"{arm}@show{n}[{'g' if p is None else p}]", n, p, f"ok_{tag}", f"mut_{tag}"))
    return out


def _kernel_src(name: str, body: str, n: int, p: int | None) -> str:
    x = "_ck_v" if p is None else f"a{p}"
    return f"def {name}({', '.join(f'a{i}' for i in range(n))}):\n    {body.replace('X', x)}\n"


def _arm_kernels(show: str) -> dict[str, tuple[str, int, int | None]]:
    """{kernel name: (source, arity, sNaN position)} of every derived control and the siblings."""
    bodies = {arm: (ok, mut) for rows in ARM_TABLE.values() for arm, _f, ok, mut in rows}
    ks = {}
    for arm, _field, _label, n, p, ok, mut in derived_controls(show):
        ks[ok] = (_kernel_src(ok, bodies[arm][0], n, p), n, p)
        ks[mut] = (_kernel_src(mut, bodies[arm][1], n, p), n, p)
    return {**ks, **{k: (src, 1, 0) for k, (src, _b) in SIBLINGS.items()}}


# the coverage cells (r9): the observer's non-NaN arms, each judged EXACTLY against CPython. (cell, kernel source,
# operand sources, the fields the JS lane is pinned to differ on, with the pre-existing reason). Each fixed-arity
# `_sj_show<n>` is reached with a raise and with an `is` hit on every operand position.
def _cov_cells() -> list[tuple[str, str, list[str], tuple[str, ...]]]:
    ops = ["1.5", "2.5", "3.5", "4.5"]
    cells = [("cv_c0", "def cv_c0():\n    return 2.5\n", [], ()),
             ("cv_r0", "def cv_r0():\n    raise ValueError('m')\n", [], ())]
    for n in range(1, J.JS_LANE_MAX_ARITY + 1):
        ps = ", ".join(f"a{i}" for i in range(n))
        cells.append((f"cv_r{n}", f"def cv_r{n}({ps}):\n    raise ValueError('m')\n", ops[:n], ()))
        for i in range(n):
            cells.append((f"cv_s{n}_{i}", f"def cv_s{n}_{i}({ps}):\n    return a{i}\n", ops[:n], ()))
    cells += [
        ("cv_str", "def cv_str(x):\n    return 's'\n", ["1.5"], ()),
        ("cv_tsalt", "def cv_tsalt(x):\n    return ('s', x)\n", ["1.5"], ()),
        ("cv_none", "def cv_none(x):\n    return None\n", ["1.5"], ()),
        ("cv_cycle", "def cv_cycle(x):\n    a = ['s', x]\n    a.append(a)\n    return a\n", ["1.5"], ()),
        ("cv_dcycle", "def cv_dcycle(x):\n    d = {'a': x}\n    d['d'] = d\n    return d\n", ["1.5"], ()),
        ("cv_frozen", "def cv_frozen(x):\n    return frozenset(['s'])\n", ["1.5"], ()),
        # the type-table fall-through: `bytes` is not in `_SJ_TYPES`, so the lane spells the type from the runtime's
        # own `__module__` / `__qualname__` (None there: the documented JS-runtime spelling, pinned)
        ("cv_bytes", "def cv_bytes(x):\n    return b'x'\n", ["1.5"], ("type",)),
        # r10: the exception walk's cycle arm (an exception whose `__cause__` is itself) and a cause that is also
        # the context (`raise .. from y` inside `except .. as y`: not a cycle, observed twice)
        # (assigning `__cause__` sets `__suppress_context__` in CPython, and on the JS lane since jsc1 R3 (#545): the
        # BL-nanprop-r10-1 pin of `suppress_context` is gone, the cell is exact)
        ("cv_ccycle", "def cv_ccycle(x):\n    e = ValueError('c', x)\n    e.__cause__ = e\n    raise e\n", ["1.5"],
         ()),
        # jsc1 R3 (#545) closed BL-nanprop-r10-1 on the JS lane: `raise .. from y` inside `except` sets `__cause__`,
        # `__context__` and `__suppress_context__` as CPython does. What still differs is the SPELLING of the caught
        # `KeyError` inside the cause / context: `builtins.KeyError|name=KeyError` (its module and qualname are
        # CPython's now; the runtime's class is still not the `KeyError` value the type table holds: JS-EXC-CLASS)
        ("cv_cfrom", "def cv_cfrom(x):\n    try:\n        raise KeyError(x)\n    except KeyError as y:\n"
         "        raise ValueError('v') from y\n", ["1.5"], ("cause", "context")),
        ("cv_cimpl", "def cv_cimpl(x):\n    try:\n        raise KeyError(x)\n    except KeyError:\n"
         "        raise ValueError('v')\n", ["1.5"], ("context",)),
        # the exception walk's non-BaseException arm: on the JS lane, calling an exception class held in a variable
        # raises the JS-native `TypeError: Class constructor ValueError cannot be invoked without 'new'`, which is no
        # `BaseException` instance (BL-nanprop-r10-2, pre-existing, a loud wrong exception; JS-EXC-CLASS family)
        ("cv_dyncls", "def cv_dyncls(x):\n    c = ValueError\n    raise c('d')\n", ["1.5"], ("args", "str", "type")),
        # jsc1 R3 (#545): that native `TypeError` IS a `BaseException` instance on the JS lane now (the JS global is
        # the runtime's TypeError type), so `cv_dyncls` no longer reaches the walk's non-BaseException arm. The cell
        # that does: an unbounded recursion -- CPython's `RecursionError`, the engine's `RangeError` on the JS lane
        # (no `BaseException`; the JS-EXC-CLASS family, the spelling `PROP_LANE_PINS` pins, pre-existing on main)
        ("cv_nonexc", "def cv_nonexc(x):\n    def r(n):\n        return r(n + 1) + 1\n    return r(0)\n", ["1.5"],
         ("args", "str", "type")),
        # r10 close-out (Codex r10 B2 through the live JS lane): a float subclass whose `__float__` / `__repr__` /
        # `__eq__` / `__hash__` lie: the bits are the value's (`fff8..` for -nan, r10 read `7ff8..`), every field exact
        ("cv_lyf", "def cv_lyf(x):\n    return _CkLyF(-(x * 0.0 + float('nan')))\n", ["1.5"], ()),
        ("cv_lyf0", "def cv_lyf0(x):\n    return _CkLyF(-0.0)\n", ["1.5"], ()),
        # every other builtin base's lying subclass, nested (repr / deep / hash / salted through the base's slots)
        ("cv_lysubs", "def cv_lysubs(x):\n    return (_CkLyF(-x), _CkLyI(5), _CkLyS('k'), _CkLyT((2, x)), "
         "_CkLyFS([3]))\n", ["1.5"], ()),
        ("cv_lycont", "def cv_lycont(x):\n    return [_CkLyL([x, 'a']), _CkLyD({'k': x}), _CkLySet([x]), "
         "frozenset(), set(), True, False]\n", ["1.5"], ()),
        # a user object whose __repr__ / __eq__ raise and whose __hash__ raises KeyboardInterrupt: OPAQUE, nothing
        # runs (r10 propagated the __repr__'s ValueError as an observer fault)
        ("cv_opaque", "def cv_opaque(x):\n    return _CkObj()\n", ["1.5"], ()),
        ("cv_opaquet", "def cv_opaquet(x):\n    return (x, _CkObj())\n", ["1.5"], ()),
        ("cv_unhasht", "def cv_unhasht(x):\n    return ('s', [x])\n", ["1.5"], ()),
        # round 2 (Codex r1 B3, RCA_diffkit.md R2-M3): the exception TEXT rule, every arm, on both observers: a class
        # with its own `__str__` (never called: the token), a non-exact arg at every container kind, an args cycle,
        # exact nested args (the text IS observed), a field-reading class with exact / non-exact fields, and a user
        # subclass of one (the token)
        ("cv_eown", "def cv_eown(x):\n    raise _CkEStr('m', x)\n", ["1.5"], ()),
        # (an exception ARG holds `_CkQuiet`, a user object with no methods: the JS runtime stringifies exception args
        # at construction (program behaviour, BL-diffkit-r2-1), so a raising `__repr__` there would change the program)
        ("cv_eobj", "def cv_eobj(x):\n    raise ValueError(_CkQuiet())\n", ["1.5"], ()),
        ("cv_enest", "def cv_enest(x):\n    raise ValueError((x, [1, {'k': (2,)}], {3}, frozenset({4}), {'a': [x]}))\n",
         ["1.5"], ()),
        ("cv_ebad", "def cv_ebad(x):\n    raise ValueError((_CkQuiet(),), [_CkQuiet()], {_CkLyI(1): 1, 'v': _CkQuiet()}, "
         "{_CkLyI(2)}, frozenset({_CkLyI(3)}))\n", ["1.5"], ()),
        ("cv_ecycle", "def cv_ecycle(x):\n    a = [x]\n    a.append(a)\n    raise ValueError(a)\n", ["1.5"], ()),
        # (`FileNotFoundError` is not in this program's `_SJ_TYPES`: the type-table fall-through spelling, as cv_bytes)
        ("cv_eos", "def cv_eos(x):\n    raise OSError(2, 'No such file', 'f')\n", ["1.5"], ("type",)),
        ("cv_eosf", "def cv_eosf(x):\n    raise OSError(2, 'No such file', _CkQuiet())\n", ["1.5"], ("type",)),
        ("cv_eossub", "def cv_eossub(x):\n    raise _CkOS(2, 'No such file', 'f')\n", ["1.5"], ()),
        # round 2: a frozenset's hash from its elements' EXACT hashes (both observers; an opaque element: `<opaque>`)
        ("cv_fshash", "def cv_fshash(x):\n    return (frozenset([1, 2]), frozenset([x]))\n", ["1.5"], ()),
        ("cv_fsopaque", "def cv_fsopaque(x):\n    return frozenset([_CkQuiet()])\n", ["1.5"], ()),
        # an args-free text slot (UnicodeDecodeError reads its fields, never its args): covers `_sj_text_ok`'s `free`
        # arm. Pinned: `type` and the args' `bytes` are outside this program's `_SJ_TYPES` (the fall-through spelling,
        # as cv_bytes), and the JS runtime's UnicodeDecodeError text is its args' repr, not CPython's field text
        # (BL-diffkit-r2-2: closed, sweep18 measured the runtime's text equal to CPython's; `str` un-pinned)
        ("cv_eude", "def cv_eude(x):\n    raise UnicodeDecodeError('utf-8', b'\\xff', 0, 1, 'bad')\n", ["1.5"],
         ("args", "type")),
    ]
    return cells


# the propagation cells: a BaseException that is not an Exception is NOT an observation: CPython's `observe_call` lets
# it propagate, and so must the lane's `_sj_show<n>`. r10: an OBSERVER fault (an exception raised while observing the
# result) propagates too, on every arity (`_sj_entered`), as CPython's `observe` lets it; it is never reported as the
# kernel's raise. r10 close-out: the observer runs no user code (RCA MC-1 (b)), so a user `__repr__` / `__hash__` that
# raises is no fault any more (it is never called: those cells are now `<opaque>` observations, `cv_opaque`); the fault
# is the observer's own: a 200000-deep nested list exhausts its recursion (CPython: RecursionError in `_xrepr`). The
# program catches it OUTSIDE the observer and reports the propagated type. (cell, kernel source, operand sources)
# r10 close-out (Codex r10 B2, RCA MC-1 (b)): the JS lane's type-exact cells. Each class LIES (or raises) in every
# protocol a naive observer would use; registered in `_SJ_TYPES` by identity (CPython names an exec'd class
# `builtins.<name>`), so the lane names them as CPython does. The cells below must equal CPython's type-exact
# observation EXACTLY (no pin): the observer reads them only through the builtin slots.
TYPE_EXACT_PRELUDE = (
    "class _CkLyF(float):\n    def __float__(self):\n        return float('nan')\n\n"
    "    def __repr__(self):\n        return 'LIE'\n\n    def __eq__(self, o):\n        return True\n\n"
    "    def __hash__(self):\n        return 7\n\n\n"
    "class _CkLyI(int):\n    def __repr__(self):\n        return 'LIE'\n\n    def __hash__(self):\n        return 7\n\n\n"
    "class _CkLyS(str):\n    def __str__(self):\n        return 'LIE'\n\n    def __repr__(self):\n        return 'LIE'\n\n\n"
    "class _CkLyL(list):\n    def __iter__(self):\n        return iter(['LIE'])\n\n    def __repr__(self):\n"
    "        return 'LIE'\n\n\n"
    "class _CkLyT(tuple):\n    def __iter__(self):\n        return iter(['LIE'])\n\n    def __hash__(self):\n"
    "        return 7\n\n\n"
    "class _CkLyD(dict):\n    def __iter__(self):\n        return iter(['LIE'])\n\n    def __getitem__(self, k):\n"
    "        return 'LIE'\n\n\n"
    "class _CkLyFS(frozenset):\n    def __iter__(self):\n        return iter(['LIE'])\n\n\n"
    "class _CkLySet(set):\n    def __iter__(self):\n        return iter(['LIE'])\n\n\n"
    "class _CkObj:\n    def __repr__(self):\n        raise ValueError('repr')\n\n    def __eq__(self, o):\n"
    "        raise ValueError('eq')\n\n    def __hash__(self):\n        raise KeyboardInterrupt\n\n\n"
    "class _CkEStr(ValueError):\n    def __str__(self):\n        return 'LIE'\n\n\n"
    "class _CkOS(OSError):\n    pass\n\n\n"
    "class _CkQuiet:\n    pass\n\n\n"
    "for _ck_c in (_CkLyF, _CkLyI, _CkLyS, _CkLyL, _CkLyT, _CkLyD, _CkLyFS, _CkLySet, _CkObj, _CkEStr, _CkOS, _CkQuiet):\n"
    "    _SJ_TYPES['builtins.' + _ck_c.__name__] = _ck_c\n")

PROP_PRELUDE = ("def _ck_deep():\n    a = [1.5]\n    for _ in range(200000):\n        a = [a]\n    return a\n\n\n"
                "_ck_nest = _ck_deep()\n")


# the JS lane's spelling of a propagated stack overflow: V8's RangeError, not RecursionError (pre-existing, the JS
# runtime's; JS-EXC-CLASS family). It PROPAGATES (the property these cells guard); only the spelling is pinned, exactly
# (sweep18: the host class's `__module__` now reads `__main__`, measured; was `None`)
PROP_LANE_PINS = {f"pr_o{n}": "__main__.None|name=RangeError" for n in range(J.JS_LANE_MAX_ARITY + 1)}


def _prop_cells() -> list[tuple[str, str, list[str], str]]:
    ops = ["1.5", "2.5", "3.5", "4.5"]
    cells = []
    for n in range(J.JS_LANE_MAX_ARITY + 1):
        ps = ", ".join(f"a{i}" for i in range(n))
        cells.append((f"pr_k{n}", f"def pr_k{n}({ps}):\n    raise KeyboardInterrupt\n", ops[:n],
                      "builtins.KeyboardInterrupt"))
        cells.append((f"pr_o{n}", f"def pr_o{n}({ps}):\n    return _ck_nest\n", ops[:n], "builtins.RecursionError"))
    return cells


def _arity_cells(show: str) -> list[tuple[str, str]]:
    """(function, a call of it with one argument too many): every observer function's wrong-arity refusal, so the
    codegen's arity guard in each is executed too (no block is excluded from the coverage)."""
    out = []
    for fn in ast.parse(show).body:
        if isinstance(fn, ast.FunctionDef) and fn.name.startswith("_sj_"):
            out.append((fn.name, f"{fn.name}({', '.join(['None'] * (len(fn.args.args) + 1))})"))
    return out


def _ops_for(n: int, p: int | None, value: str) -> list[str]:
    return [value if i == p else "1.5" for i in range(n)]


def lane_program(show: str) -> str:
    """THE controls' one JS-lane program: every derived arm control (warmed, then the sNaN), every coverage cell,
    every propagation and arity cell."""
    ks = _arm_kernels(J.JS_LANE_SHOW)  # the controls of THE observer (`show` may be a mutant of it)
    lines = [_JS_PRELUDE + show, "", ARM_HELPERS, TYPE_EXACT_PRELUDE, PROP_PRELUDE] + [src for src, _n, _p in ks.values()]
    lines += [src for _c, src, _o, _p in _cov_cells()] + [src for _c, src, _o, _t in _prop_cells()]
    for k, (_src, n, p) in ks.items():
        if p is None:
            lines.append("_ck_v = 1.5")
        lines += [f"for _i in range({WARM}):", "    " + J.js_lane_call("warm", k, _ops_for(n, p, "1.5"))]
        if p is None:
            lines.append(f"_ck_v = {J.js_lane_float(SNAN)}")
        lines.append(J.js_lane_call(f"cell|{k}", k, _ops_for(n, p, J.js_lane_float(SNAN))))
    for c, _src, ops, _p in _cov_cells():
        lines.append(J.js_lane_call(f"cell|{c}", c, ops))
    for c, _src, ops, _t in _prop_cells():
        lines += ["try:", "    " + J.js_lane_call(f"cell|{c}", c, ops), "except BaseException as _e:",
                  f"    print('prop|{c}\\t' + json.dumps(_sj_type(_e)))"]
    for fn, call in _arity_cells(show):
        lines += ["try:", f"    {call}", "except Exception as _e:",
                  f"    print('arity|{fn}\\t' + json.dumps([_sj_type(_e), str(_e)]))"]
    return "\n".join(lines) + "\n"


def _keep_script_env(tmp_path: Path, coverage: Path, env: dict) -> dict:
    """V8 block coverage of a `pyths run` (`NODE_V8_COVERAGE`), and a copy of THE executed script per process
    (`pyths run` deletes its bundle): a preload copies `process.argv[1]` to `script-<pid>.mjs` before the program
    starts, so the offsets map onto the real text (`observer_coverage`)."""
    env = dict(env)
    env["NODE_V8_COVERAGE"] = str(coverage)
    keep = tmp_path / "keep_script.mjs"
    keep.write_text('import { copyFileSync } from "node:fs";\n'
                    f'copyFileSync(process.argv[1], {json.dumps(str(coverage))} + "/script-" + process.pid + ".mjs");\n',
                    encoding="utf-8")
    coverage.mkdir(parents=True, exist_ok=True)
    env["NODE_OPTIONS"] = (env.get("NODE_OPTIONS", "") + f" --import {keep.as_uri()}").strip()
    return env


def run_lane(tmp_path: Path, show: str, coverage: Path | None = None) -> dict:
    py = tmp_path / "lane.py"
    py.write_text(lane_program(show), encoding="utf-8")
    env = dict(os.environ)
    env["NODE_OPTIONS"] = (env.get("NODE_OPTIONS", "") + f" --import {J.V8_OBSERVER.as_uri()}").strip()
    if coverage is not None:
        env = _keep_script_env(tmp_path, coverage, env)
    p = subprocess.run([_pyths(), "run", str(py)], capture_output=True, text=True, encoding="utf-8", timeout=600, cwd=tmp_path, env=env)
    assert p.returncode == 0, p.stderr[-2000:]
    got = {}
    for ln in p.stdout.splitlines():
        cid, _, rec = ln.partition("\t")
        if cid.startswith("cell|"):
            got[cid[5:]] = J.decode_js_lane(rec)
        elif cid.startswith("prop|"):
            got[cid[5:]] = {"kind": "propagated", "type": json.loads(rec)}
        elif cid.startswith("arity|"):
            got[cid] = json.loads(rec)
    want = set(_arm_kernels(J.JS_LANE_SHOW)) | {c for c, *_r in _cov_cells()} | {c for c, *_r in _prop_cells()} \
        | {f"arity|{fn}" for fn, _c in _arity_cells(show)}
    assert set(got) == want, sorted(want - set(got))[:20]
    return got


def cpython_want(show: str = J.JS_LANE_SHOW) -> dict:
    """CPython 3.14.7's observation of every control cell: the same kernel text, run by CPython (`_sj_flt` is the
    bits constructor; the arms are warmed as in the lane)."""
    ns: dict = {"_sj_flt": J._from_bits}
    ks = _arm_kernels(show)
    ns["_SJ_TYPES"] = {}
    exec(ARM_HELPERS + TYPE_EXACT_PRELUDE + PROP_PRELUDE + "\n".join(src for src, _n, _p in ks.values())
         + "\n".join(s for _c, s, _o, _p in _cov_cells()) + "\n".join(s for _c, s, _o, _t in _prop_cells()), ns)
    snan = J._from_bits(SNAN)
    want = {}
    for k, (_src, n, p) in ks.items():
        ns["_ck_v"] = 1.5
        for _ in range(WARM):
            J.observe_call(ns[k], *[1.5] * n)
        ns["_ck_v"] = snan
        args = [snan if i == p else 1.5 for i in range(n)]
        want[k] = J.observe_call(ns[k], *args, refs=args)
    for c, _src, ops, _p in _cov_cells():
        args = [float(o) for o in ops]
        want[c] = J.observe_call(ns[c], *args, refs=args)
    for c, _src, ops, _t in _prop_cells():
        try:
            J.observe_call(ns[c], *[float(o) for o in ops])
            want[c] = {"kind": "observed"}  # (never: the control asserts propagation)
        except BaseException as e:  # noqa: BLE001 -- the propagation IS the observation
            want[c] = {"kind": "propagated", "type": J.qualname(type(e))}
    assert want["ok_scalar_1_0"]["bits"] == QNAN, want["ok_scalar_1_0"]  # CPython quiets the sNaN (oracle evidence)
    assert want["mut_scalar_1_0"]["bits"] == SNAN, want["mut_scalar_1_0"]  # ... and keeps it where nothing touches it
    return want


def control_failures(tmp_path: Path, show: str, coverage: Path | None = None) -> list[str]:
    """Every JS-lane control of this judge text, through ONE live program: the names of those that do NOT hold
    (`[]` for a sound observer). Per derived control (arm x arity x position): the correct kernel equals CPython on the
    arm's field; the mutant reads back ITS OWN bits (CPython of the mutant's text, the sNaN) there, and is RED against
    the correct kernel's CPython observation. The siblings: RED with their own bits. A coverage cell: exactly its
    pinned differing fields. A propagation cell: CPython's propagated type. An arity cell: CPython's refusal."""
    want = cpython_want(J.JS_LANE_SHOW)
    try:
        got = run_lane(tmp_path, show, coverage)
    except AssertionError as e:  # the program itself failed (a mutant that recurses forever): every control fails
        return [f"the lane program failed: {str(e)[-300:]}"]
    bad = []
    for _arm, field, label, _n, _p, ok, mut in derived_controls(J.JS_LANE_SHOW):
        if field not in J.compare(want[ok], want[mut]):
            bad.append(f"{label}: CPython cannot tell the mutant from the kernel")  # the control would be vacuous
        if got[ok].get(field) != want[ok][field]:
            bad.append(f"{label}: {ok} equals CPython's {field} (reads {str(got[ok].get(field))[:200]})")
        if got[mut].get(field) != want[mut][field] or field not in J.compare(want[ok], got[mut]):
            bad.append(f"{label}: {mut} RED on {field} with its own bits (reads {str(got[mut].get(field))[:200]})")
    for m, (_src, bits) in SIBLINGS.items():
        if got[m].get("bits") != bits or "bits" not in J.compare(want["ok_scalar_1_0"], got[m]):
            bad.append(f"{m} RED on bits (reads {got[m].get('bits')})")
    for c, _src, _ops, pinned in _cov_cells():
        d = J.compare(want[c], got[c])
        if tuple(d) != pinned:
            bad.append(f"{c}: differs on {d}, pinned {list(pinned)} (lane {str(got[c])[:300]})")
    for c, _src, _ops, t in _prop_cells():
        lane = PROP_LANE_PINS.get(c, t)
        if want[c] != {"kind": "propagated", "type": t} or got[c] != {"kind": "propagated", "type": lane}:
            bad.append(f"{c}: propagates {got[c]}, CPython {want[c]} (lane pin {lane})")
    for fn, call in _arity_cells(show):
        w = cpython_arity(show, call)
        # the message exactly; the type is the JS runtime's own `TypeError_`, which is not the builtin `TypeError`
        # value (`type(e) is TypeError` is False there: the JS-EXC-CLASS family, pre-existing, pinned exactly)
        # sweep18: the arity refusal IS the builtin TypeError now (the former pin, the runtime's own TypeError class,
        # retired): the cell is CPython's exactly
        if got[f"arity|{fn}"] != w:
            bad.append(f"arity|{fn}: {got[f'arity|{fn}']}, want {w}")
    return bad


# (JS-EXC-CLASS, retired for the arity refusal in sweep18: the observed class is the builtin `TypeError`)


def cpython_arity(show: str, call: str) -> list[str]:
    """CPython's refusal of a wrong-arity observer call: the observer text run by CPython (the two V8 aliases are
    stand-ins there: no call reaches them)."""
    import types
    ns: dict = {"json": json, "_SJ_TYPES": {"builtins.TypeError": TypeError},
                "__sweepJudgeObserve": None, "__sweepJudgeFloat": None, "__sweepJudgeEmit": None}
    exec(show, ns)
    try:
        eval(call, ns)
    except TypeError as e:
        return ["builtins.TypeError", str(e)]
    return ["<no refusal>", call]


def test_the_controls_are_derived_from_the_observer():
    """The arm set and the arity set come from THE observer, and a new arm without a control is an error."""
    # (r10 close-out: frozenset before set, each its own arm: the JS runtime's `isinstance` takes a set for a frozenset)
    assert observer_arms(J.JS_LANE_SHOW) == ["result", "float", "complex", "tuple", "list", "dict", "frozenset", "set",
                                             "BaseException"]
    assert arity_slots(J.JS_LANE_SHOW) == [(0, None)] + [(n, p) for n in range(1, J.JS_LANE_MAX_ARITY + 1)
                                                         for p in range(n)]
    n_arms = sum(len(v) for v in ARM_TABLE.values())
    assert len(derived_controls(J.JS_LANE_SHOW)) == n_arms * len(arity_slots(J.JS_LANE_SHOW)) == 14 * 11
    anchor = "    if isinstance(x, frozenset):\n        if issubclass(type(x), frozenset):\n            anc.append(x)\n" \
             "            es = []\n            for e in _sj_fsiter(x):\n                es.append(_sj_deep("
    assert J.JS_LANE_SHOW.count(anchor) == 1
    grown = J.JS_LANE_SHOW.replace(anchor, "    if isinstance(x, bytearray):\n        return ['r', _sj_type(x), '']\n"
                                   + anchor)
    with pytest.raises(KeyError, match="bytearray"):
        derived_controls(grown)
    wider = J.JS_LANE_SHOW + "\n\ndef _sj_show5(cid, f, a0, a1, a2, a3, a4):\n    pass\n"
    assert (5, 4) in arity_slots(wider)


def test_the_js_lane_controls_are_red(tmp_path):
    """Every derived control (each observer arm x each `_sj_show<n>` x each operand position: scalar, float node,
    complex real / imag, tuple, list, dict key / value, set, frozenset, exception arg / nested arg / cause / context)
    plus r8's sign-only / payload-only siblings, through THE observer: each mutant RED with its own bits, each correct
    kernel equal to CPython; every coverage, propagation and arity cell exact (or exactly pinned)."""
    assert control_failures(tmp_path, J.JS_LANE_SHOW) == []
    want, got = cpython_want(), run_lane(tmp_path, J.JS_LANE_SHOW)
    for arm, field, label, n, p, ok, mut in derived_controls(J.JS_LANE_SHOW):  # the evidence line per arm (PLAN)
        if n == 2 and p == 1:
            print(f"[arm] {label}: CPython {str(want[ok][field])[:90]} | lane ok equal | mutant "
                  f"{str(got[mut][field])[:90]} RED on {J.compare(want[ok], got[mut])}")


def test_the_r7_attribute_call_observer_is_blind_to_the_snan_mutant(tmp_path):
    """The r7 defect, reproduced (the witness is not vacuous): with the attribute-call recorder the unquieted-sNaN
    mutant reads back as CPython's quieted bits. If V8 ever stops silencing it this test turns RED and says so."""
    got = run_lane(tmp_path, R7_FORMS["attribute-call observer (r7, Codex's site)"](J.JS_LANE_SHOW))
    assert got["mut_scalar_1_0"]["bits"] == QNAN, ("V8 no longer silences the array-literal NaN here: the r7 form is "
                                                   "not blind on this engine", got["mut_scalar_1_0"])


def test_the_r8_complex_array_literal_is_blind_without_its_arm_control(tmp_path):
    """Codex r8 B1, reproduced: the complex-real transport through an array literal reads the mutant as CPython's
    quieted bits; ONLY the complex-real arm controls see it."""
    a, b = WHITELIST_MUTANTS["codex r8: the complex real part through an array literal"]
    got = run_lane(tmp_path, J.JS_LANE_SHOW.replace(a, b))
    assert QNAN in got["mut_complex_real_1_0"]["deep"], got["mut_complex_real_1_0"]
    fails = control_failures(tmp_path, J.JS_LANE_SHOW.replace(a, b))
    assert fails and all(f.startswith("complex-real@") for f in fails), fails


def test_the_r9_show2_array_literal_is_blind_without_its_arity_controls(tmp_path):
    """Codex r9 B1, reproduced: `_sj_show2` moving the kernel's result through an array literal reads the mutant as
    CPython's quieted bits; ONLY the arity-2 controls see it (r9's controls were all arity 1)."""
    a, b = WHITELIST_MUTANTS["codex r9: _sj_show2 binds the result through an array literal"]
    got = run_lane(tmp_path, J.JS_LANE_SHOW.replace(a, b))
    assert got["mut_scalar_2_1"]["bits"] == QNAN, got["mut_scalar_2_1"]
    assert got["mut_scalar_1_0"]["bits"] == SNAN, got["mut_scalar_1_0"]
    fails = control_failures(tmp_path, J.JS_LANE_SHOW.replace(a, b))
    assert fails and all("@show2[" in f for f in fails), fails


# ---------------------------------------------------------------- measured coverage (r9/r10; cloud_rules step 6)
# No block is excluded: the codegen's own arity guard (`if (arguments.length !== n) __pyArityErr(..)`) in every
# compiled function is executed by the arity cells (`_arity_cells`). r10: coverage is measured over the observer as
# used by the FULL nanprop sweep too (its JS-lane programs, `PYTHSCRIBE_NANPROP_JS_COVERAGE=<dir>`), and the table
# shows each source and their union.


def observer_coverage(*cov_dirs: Path, blocks_from: tuple[Path, ...] = ()) -> dict:
    """{function: {"blocks": n, "covered": n, "uncovered": [source text]}} for every `_sj_*` function of the
    observer (and the closures inside them), from V8's block coverage (`NODE_V8_COVERAGE`) of every script in
    `cov_dirs` that defines the observer, each mapped onto ITS executed copy (`script-<pid>.mjs`), checked to be that
    script (its length is the script's top-level range; every `_sj_*` range starts at that function's definition). A
    block is keyed by its offsets RELATIVE to its function's start (the observer text is the same in every program).
    V8 omits a nested range whose count equals its parent's, so a script's count of a block is the count of the
    INNERMOST range of that script containing it; the block is covered if any script executed it. `blocks_from`: the
    directories whose scripts define the block set (default `cov_dirs`), so several sources are measured against ONE
    block set (COVERAGE_nanprop.md's columns)."""
    per: list[dict] = []  # one {function: [(rel start, rel end, count, text)]} per script
    src_of: list[Path] = []
    for d in list(dict.fromkeys(list(cov_dirs) + list(blocks_from))):
        for f in sorted(d.glob("coverage-*.json")):
            pid = f.name.split("-")[1]
            for res in json.loads(f.read_text(encoding="utf-8"))["result"]:
                if not any(fn["functionName"] == J.JS_LANE_RECORD for fn in res["functions"]):
                    continue
                copy = d / f"script-{pid}.mjs"
                assert copy.is_file(), f"no copy of the executed script of process {pid}"
                u16 = copy.read_bytes().decode("utf-8").encode("utf-16-le", "surrogatepass")  # exact: V8 offsets count \r (winfix1 M2)

                def text(a: int, b: int, u16=u16) -> str:  # V8 offsets are UTF-16 code units
                    return u16[2 * a:2 * b].decode("utf-16-le", "surrogatepass")
                top_end = max(r["endOffset"] for fn in res["functions"] for r in fn["ranges"])
                assert top_end == len(u16) // 2, ("the copy is not the executed script", copy, top_end, len(u16) // 2)
                script: dict = {}
                for top in [fn for fn in res["functions"] if fn["functionName"].startswith("_sj_")]:
                    lo, hi = top["ranges"][0]["startOffset"], top["ranges"][0]["endOffset"]
                    at = text(lo, lo + 200)
                    assert re.match(rf"(export )?function {top['functionName']}\(", at), (top["functionName"], at[:60])
                    rs = script.setdefault(top["functionName"], [])
                    for fn in res["functions"]:
                        r0 = fn["ranges"][0]
                        if not (lo <= r0["startOffset"] and r0["endOffset"] <= hi):
                            continue
                        if fn is not top and fn["functionName"].startswith("_sj_"):
                            continue
                        for j, r in enumerate(fn["ranges"]):
                            # the function's own top range is keyed as such: a never-called function's top range
                            # can end at another offset than a compiled one's (V8 lazy parsing)
                            top_key = fn is top and j == 0
                            rs.append((0 if top_key else r["startOffset"] - lo, -1 if top_key else r["endOffset"] - lo,
                                       r["count"], " ".join(text(r["startOffset"], r["endOffset"]).split())[:120]))
                per.append(script)
                src_of.append(d)
    assert per, f"no coverage record of the observer's program in {[str(d) for d in cov_dirs]}"

    def count_in(rs: list, s: int, e: int) -> int:
        if e == -1:  # the function itself
            return next((r[2] for r in rs if r[1] == -1), 0)
        inner = [r for r in rs if r[1] != -1 and r[0] <= s and e <= r[1]]
        if inner:
            return min(inner, key=lambda r: r[1] - r[0])[2]
        return next((r[2] for r in rs if r[1] == -1), 0)  # only the function's own range contains it
    measured = [sc for sc, d in zip(per, src_of) if d in cov_dirs]
    out = {}
    for name in sorted({n for sc in per for n in sc}):
        blocks = {(r[0], r[1]): r[3] for sc in per for r in sc.get(name, [])}
        covered = [k for k in blocks if any(count_in(sc.get(name, []), *k) > 0 for sc in measured)]
        out[name] = {"blocks": len(blocks), "covered": len(covered),
                     "uncovered": [blocks[k] for k in sorted(blocks) if k not in covered]}
    return out


def _coverage_md(cols: dict[str, dict]) -> str:
    """The per-function table: one executed-blocks column per measured source (and the union, when several)."""
    names = sorted({n for c in cols.values() for n in c})
    heads = list(cols)
    lines = ["| function | V8 blocks | " + " | ".join(f"executed ({h})" for h in heads) + " | not executed (" + heads[-1]
             + ") |", "|---|---|" + "---|" * len(heads) + "---|"]
    for n in names:
        b = max(c[n]["blocks"] for c in cols.values() if n in c)
        cells = [str(cols[h][n]["covered"]) if n in cols[h] else "0" for h in heads]
        last = cols[heads[-1]].get(n, {"uncovered": ["(not executed at all)"]})
        lines.append(f"| `{n}` | {b} | " + " | ".join(cells) + f" | {'; '.join(last['uncovered']) or '-'} |")
    tot = sum(max(c[n]["blocks"] for c in cols.values() if n in c) for n in names)
    lines.append(f"| **total** | {tot} | " + " | ".join(str(sum(cols[h][n]["covered"] for n in cols[h])) for h in heads)
                 + f" | {tot - sum(cols[heads[-1]][n]['covered'] for n in cols[heads[-1]])} |")
    return "\n".join(lines) + "\n"


def test_the_observer_is_fully_covered_by_its_controls(tmp_path):
    """Every block of every `_sj_*` function of THE observer executes in the controls' one program (V8 block
    coverage), so no arm is unmeasured. `SWEEP_JUDGE_COVERAGE_OUT=<file>` also writes the per-function table, and
    with `SWEEP_JUDGE_SWEEP_COVERAGE=<dir>` (a full nanprop sweep run under `PYTHSCRIBE_NANPROP_JS_COVERAGE=<dir>`)
    the table has the sweep's column and the union too (COVERAGE_nanprop.md)."""
    cov_dir = tmp_path / "v8cov"
    assert control_failures(tmp_path, J.JS_LANE_SHOW, coverage=cov_dir) == []
    cov = observer_coverage(cov_dir)
    names = set(observer_functions(J.JS_LANE_SHOW))
    assert set(cov) == names, sorted(names ^ set(cov))
    cols = {"controls": cov}
    sweep = os.environ.get("SWEEP_JUDGE_SWEEP_COVERAGE")
    if sweep:
        both = (cov_dir, Path(sweep))
        cols = {"controls": observer_coverage(cov_dir, blocks_from=both),
                "full sweep": observer_coverage(Path(sweep), blocks_from=both),
                "union": observer_coverage(*both)}
        assert set(cols["union"]) == names and all(not r["uncovered"] for r in cols["union"].values())
    if os.environ.get("SWEEP_JUDGE_COVERAGE_OUT"):
        Path(os.environ["SWEEP_JUDGE_COVERAGE_OUT"]).write_text(_coverage_md(cols), encoding="utf-8")
    uncovered = {n: r["uncovered"] for n, r in cov.items() if r["uncovered"]}
    assert uncovered == {}, uncovered
    assert all(r["blocks"] > 0 and r["covered"] == r["blocks"] for r in cov.values())


# ---------------------------------------------------------------- judge mutant adequacy (MUTANTS_nanprop.md, r10)
# Mutants of the lines rounds 9-10 changed in THE observer (`sweep_judge.JS_LANE_SHOW`). Each must be KILLED by the
# LIVE controls (a failing control: the measurement, not only a pattern). The whitelist check and the emitted-JS lint
# are reported beside it. (name: (anchor, replacement)); the anchor must occur exactly once.
def _arity_array_mutants() -> dict[str, tuple[str, str]]:
    out = {}
    for n in range(J.JS_LANE_MAX_ARITY + 1):
        site, call = _show_call(n)
        out[f"show{n}-result-array"] = (site, site.replace(f"f({call})", f"[f({call})][0]"))
    return out


JUDGE_MUTANTS = {
    # every transport site through an array literal (Codex r8's form on each of the six sites and the emitter; Codex
    # r9's on the kernel's result at EVERY arity)
    **_arity_array_mutants(),
    "emitter-array": ("    return _sj_obs(v)\n", "    return _sj_obs([v][0])\n"),
    "v8-array": ('"v8": _sj_rec(r),', '"v8": _sj_rec([r][0]),'),
    "v8f-array": ("        return _sj_rec(_sj_ffl(r))\n", "        return _sj_rec(_sj_ffl([r][0]))\n"),
    "float-own-array": ('_sj_type(x), _sj_rec(x), _sj_rec(_sj_ffl(x))]', '_sj_type(x), _sj_rec([x][0]), _sj_rec(_sj_ffl(x))]'),
    "float-float-array": ('_sj_rec(x), _sj_rec(_sj_ffl(x))]', '_sj_rec(x), _sj_rec(_sj_ffl([x][0]))]'),
    "complex-real-array": ("_sj_rec(_sj_ffl(x.real))", "_sj_rec([_sj_ffl(x.real)][0])"),
    "complex-imag-array": ("_sj_rec(_sj_ffl(x.imag))", "_sj_rec([_sj_ffl(x.imag)][0])"),
    # canonicalize / flip / reread / drop / reorder / skip
    "emitter-canon": ("    return _sj_obs(v)\n", "    return _sj_obs(v if v == v else float('nan'))\n"),
    "complex-swap": ("_sj_rec(_sj_ffl(x.real)), _sj_rec(_sj_ffl(x.imag))", "_sj_rec(_sj_ffl(x.imag)), _sj_rec(_sj_ffl(x.real))"),
    "attr-observer": ("    return _sj_obs(v)\n", "    return globalThis.__sweepJudgeObserve(v)\n"),
    "flip-result": ("_sj_emit1(cid, f(a0), a0)", "_sj_emit1(cid, -f(a0), a0)"),
    "kv-reorder": ("            kv.append(pair)\n", "            pair.reverse()\n            kv.append(pair)\n"),
    "skip-cycle": ("            return [\"cycle\", _sj_type(x)]\n", "            pass\n"),
    "skip-set-arm": ("    if isinstance(x, set):\n        anc.append(x)\n        es = []\n        for e in _sj_siter(x):\n            es.append(_sj_deep(",
                     "    if isinstance(x, set) and False:\n        anc.append(x)\n        es = []\n        for e in _sj_siter(x):\n            es.append(_sj_deep("),
    # r10 close-out (Codex r10 B2): each type-exact read reverted to the value's own protocol
    "float-by-float()": ("_sj_rec(x), _sj_rec(_sj_ffl(x))]", "_sj_rec(x), _sj_rec(float(x))]"),
    "v8f-by-float()": ("        return _sj_rec(_sj_ffl(r))\n", "        return _sj_rec(float(r))\n"),
    "repr-by-repr()": ('"repr": _sj_xrepr(r, []),', '"repr": repr(r),'),
    "str-by-str()": ('"str": _sj_xstr(r),', '"str": str(r),'),
    "eq-by-==": ("        return 'True' if _sj_feq(x, x) is True else 'False'\n",
                 "        return 'True' if (x == x) is True else 'False'\n"),
    "hash-by-hash()": ("        return repr(_sj_fhash(x))\n", "        return repr(hash(x))\n"),
    "deep-iter-by-__iter__": ("        for e in _sj_liter(x):\n            es.append(_sj_deep(e, anc))",
                              "        for e in x:\n            es.append(_sj_deep(e, anc))"),
    "deep-dict-by-__getitem__": ("        for p in dict.items(x):\n            pair = []\n            for q in _sj_titer(p):\n                pair.append(_sj_deep(q, anc))",
                                 "        for k in x:\n            pair = [_sj_deep(k, anc), _sj_deep(x[k], anc)]"),
    "variadic-show": WHITELIST_MUTANTS["a variadic show (*args rest + spread)"],
    "drop-is": ("    ids = []\n    if r is a0:\n        ids.append(0)\n    _sj_emit(cid, r, ids)",
                "    ids = []\n    _sj_emit(cid, r, ids)"),
    # r10 (Codex r9 B2): the exception walk
    "exc-args-repr-only": ("_sj_deep(e.args, [])", "_sj_deep((), [])"),
    "exc-args-str": ("_sj_deep(e.args, [])", "_sj_deep(str(e), [])"),
    "skip-cause": ("_sj_chain(e.__cause__, anc)", "None"),
    "skip-context": ("_sj_chain(e.__context__, anc)", "None"),
    "skip-suppress": ("e.__suppress_context__ is True", "False"),
    "skip-chain-cycle": ("            if a is e:\n", "            if a is e and False:\n"),
    "fault-as-raise": ("_sj_emit1(cid, f(a0), a0)\n    except Exception as e:\n        if _sj_entered[0]:",
                       "_sj_emit1(cid, f(a0), a0)\n    except Exception as e:\n        if False:"),
}


# EQUIVALENT BY MEASUREMENT (the bits survive the transport on this engine, so no live control can see it): killed
# by the whitelist and the lint only, and asserted to stay equivalent, so a V8 change that makes it lossy turns this RED
# and moves it to the live column. `variadic-show`: a `*args` rest array + spread; measured bit-exact at WARM 40 /
# 2000 / 10000 (node 22.23.4; r8's 20000-call probe agreed). The fixed-arity rule stays: same representation class.
# R4-3: `variadic-show` was lint-only (the live controls could not see it); the recorder's `emitLine` now refuses the
# mis-bound (non-string) id the variadic show hands it, so the live controls kill it too: no mutant is lint-only
LINT_ONLY: set = set()
# EQUIVALENT ON THIS RUNTIME: none. `skip-suppress` was here while the JS lane never set `__suppress_context__`
# (BL-nanprop-r10-1); jsc1 R3 (#545) sets it as CPython does, so -- as this comment said it would -- the mutant moved
# to the killed column (`cv_cfrom` / `cv_ccycle` are exact on that field and see it dropped).
RUNTIME_EQUIVALENT: set = set()


@pytest.mark.parametrize("mutant", sorted(JUDGE_MUTANTS))
def test_each_judge_mutant_is_killed(mutant, tmp_path):
    a, b = JUDGE_MUTANTS[mutant]
    assert J.JS_LANE_SHOW.count(a) == 1, f"{mutant}: the anchor occurs {J.JS_LANE_SHOW.count(a)} times"
    show = J.JS_LANE_SHOW.replace(a, b)
    whitelist = float_path_violations(tmp_path, show)
    lint = array_sites(_compile_js(tmp_path, _JS_PRELUDE + show, "mut"))
    controls = control_failures(tmp_path, show)
    print(f"[judge mutant] {mutant}: whitelist {len(whitelist)}; lint {len(lint)}; controls failing {len(controls)}: "
          f"{controls[:3]}")
    if mutant in LINT_ONLY:
        assert whitelist and lint and not controls, (mutant, whitelist, lint, controls)
    elif mutant in RUNTIME_EQUIVALENT:
        pins = {c: p for c, _s, _o, p in _cov_cells()}
        assert not controls and "suppress_context" in pins["cv_cfrom"] and "suppress_context" in pins["cv_ccycle"]
    else:
        assert controls, f"{mutant} SURVIVES the live controls (whitelist {whitelist}, lint {lint})"
    if "array" in mutant:
        assert whitelist, f"{mutant}: an array transport the whitelist accepts"


def test_the_decoder_cross_checks_a_floats_two_records():
    """r9: a float's own record and `float(v)`'s must agree; a transport that changed one is a conflict, not a value."""
    q = json.dumps({"js": "number", "boxed": False, "bits": QNAN})
    s = json.dumps({"js": "number", "boxed": False, "bits": SNAN})
    assert J._js_float_bits(s, s) == SNAN and J._js_float_bits(q, s) == f"{SNAN}!v8:{QNAN}"
    assert J._js_deep_node(["f", "builtins.float", q, s])["b"] == f"{SNAN}!v8:{QNAN}"
    o = {"type": "builtins.float", "repr": "nan", "str": "nan", "eq_self": "False", "hash": "0", "isfloat": True,
         "isnone": False, "is": [], "reflexive": False, "salted": False, "v8": q, "v8f": s,
         "deep": ["f", "builtins.float", q, s]}
    d = J.decode_js_lane(json.dumps(o))
    assert d["bits"] == f"{SNAN}!v8:{QNAN}" and d["missing"] is None
    assert "bits" in J.compare(J.observe(J._from_bits(SNAN)), d)


# round 2: the POSITIONS axis kills every live type-exact mutant of the exception path (Codex r1 B3's unguarded slot
# first); the classification of every TYPE_EXACT_MUTANTS entry is total (axis-killed / position-killed / lint-only)
POSITION_KILLS = ("codex r1 B3: the text slot unguarded (r1)", "the text slot called before its guard",
                  "the not-invoked types through the value's class", "repr through the value", "str through the value", "hash through the value",
                  "a container iterated by its own __iter__", "a dict read by its own items()")


@pytest.mark.parametrize("mutant", POSITION_KILLS)
def test_each_exception_path_mutant_is_killed_by_the_positions_axis(mutant):
    a, b = TYPE_EXACT_MUTANTS[mutant]
    _n, bad = position_failures(_judge_from(JUDGE_SRC.replace(a, b)))
    assert bad, f"{mutant}: survives the positions axis"
    print(f"[position-kill] {mutant}: {len(bad)} cell(s) RED; first: {bad[0][:160]}")


def test_every_type_exact_mutant_is_classified():
    assert set(TYPE_EXACT_MUTANTS) == set(AXIS_KILLS) | set(POSITION_KILLS) | set(TYPE_EXACT_LINT_ONLY), \
        set(TYPE_EXACT_MUTANTS) ^ (set(AXIS_KILLS) | set(POSITION_KILLS) | set(TYPE_EXACT_LINT_ONLY))


# round 3 (Codex r2 B2): round 2's library admission by a module NAME, as a live mutant: the positions axis (its
# `__module__` spelling axis) must kill it
LIBRARY_BY_NAME_MUTANT = ("    return _library_types().get(id(tp)) is tp\n",
                          "    return _type_module(tp).partition(\".\")[0] in LIBRARY_MODULES\n")
# the other planted mutants of the changed lines (each killed by a cell of `test_r3_b2_library_mutants_are_killed`)
LIBRARY_MUTANTS = {
    "identity by == (a metaclass __eq__ runs and lies)": ("    return _library_types().get(id(tp)) is tp\n",
                                                          "    return _library_types().get(id(tp)) == tp\n"),
    "the table keyed on the qualified name": ("                out[id(x)] = x\n",
                                              "                out[qualname(x)] = x\n"),
    "the table never rebuilt": ("    if _LIBRARY_AT[0] != n:\n", "    if _LIBRARY_AT[0] < 0:\n"),
    "re-exported non-library classes admitted (no stdlib exclusion)": (
        "        _LIBRARY_TYPES.update({k: x for k, x in lib.items() if std.get(k) is not x})\n",
        "        _LIBRARY_TYPES.update(lib)\n"),
    "the exclusion compared by key only": (
        "        _LIBRARY_TYPES.update({k: x for k, x in lib.items() if std.get(k) is not x})\n",
        "        _LIBRARY_TYPES.update({k: x for k, x in lib.items() if k not in std or True})\n"),
    # R4-2: round 3's filter, a `__module__` read deciding admission (a stdlib class that SAYS numpy, re-exported)
    "round 3's __module__ filter": (
        "        _LIBRARY_TYPES.update({k: x for k, x in lib.items() if std.get(k) is not x})\n",
        "        _LIBRARY_TYPES.update({k: x for k, x in lib.items() if type(_type_module(x)) is str\n"
        "                               and _type_module(x).partition('.')[0] in LIBRARY_MODULES})\n"),
}


def test_r3_b2_library_admission_is_by_type_identity():
    """Codex r2 B2 (`sweep_judge/__init__.py:613`): `A` with counting `__str__` / `__repr__` and `__module__='numpy'`:
    `ValueError(A())` runs neither in CPython; the judge ran 3 calls. The library table is by IDENTITY: the witness is
    0 calls; the real library types are still admitted (paired GREEN: numpy's own scalar, dtype and array types, read
    through their own methods); a user subclass of a library type is not; round 2's name test is RED on the axis."""
    import numpy as np
    calls = []

    class A:
        def __str__(self):
            calls.append("str")
            return "a"

        def __repr__(self):
            calls.append("repr")
            return "a"
    for mod in ("numpy", "pandas", "numpy.random"):
        A.__module__ = mod
        o = J.observe_exception(ValueError(A()))
        assert calls == [] and o["str"] == J.STR_NOT_INVOKED + f"|arg types={mod}.{A.__qualname__}", (mod, calls, o)
        assert J.observe(A())["repr"] == J.OPAQUE and calls == [], calls
    for t in (np.float64, np.int64, np.bool_, np.complex128, np.datetime64, np.timedelta64, np.ndarray, np.str_,
              type(np.dtype("f8"))):
        assert J._library(t), t
    assert J.observe(np.float64(1.5))["repr"] == repr(np.float64(1.5))
    assert J.observe_exception(ValueError(np.float64(2.5)))["str"] == str(ValueError(np.float64(2.5)))

    class Sub(np.float64):
        __module__ = "numpy"
    assert not J._library(Sub) and not any(J._library(c) for c in (int, float, str, type, object, A))
    a, b = LIBRARY_BY_NAME_MUTANT
    assert JUDGE_SRC.count(a) == 1
    m = _judge_from(JUDGE_SRC.replace(a, b))
    m.observe_exception(ValueError(A()))
    assert calls, "round 2's name test is GREEN on the witness"
    _n, bad = position_failures(m)
    assert bad and all("__module__=numpy" in x or "__module__=pandas" in x for x in bad), bad[:5]
    print(f"[r3-b2] the name-test mutant: {len(bad)} position cell(s) RED; first: {bad[0][:160]}")


def library_cell_failures(m) -> list[str]:
    """The live cells of the identity rule, on judge module `m`: a lying metaclass, a qualname spoof, a library module
    imported after the table was built, a re-exported builtin, and the paired GREEN of numpy's own types."""
    import numpy as np
    bad, calls = [], []

    class Liar(type):
        def __eq__(cls, other):
            return True
        __hash__ = type.__hash__

    def counting(name, module, qual=None, meta=type):
        def f(self):
            calls.append(name)
            return "a"
        c = meta(name, (), {"__str__": f, "__repr__": f, "__module__": module})
        if qual:
            c.__qualname__ = qual
        return c
    for label, cls in (("a metaclass whose __eq__ says True", counting("A", "spy", meta=Liar)),
                       ("a class spelled numpy.float64", counting("float64", "numpy", qual="float64")),
                       ("a class spelled numpy.ndarray", counting("ndarray", "numpy", qual="ndarray"))):
        del calls[:]
        m.observe_exception(ValueError(cls()))
        m.observe(cls())
        if calls or m._library(cls):
            bad.append(f"{label}: admitted ({len(calls)} user calls)")
    probe = "_dk_r3_library_probe"
    sys.modules["numpy._dk_r3_none"] = None  # a library-named sys.modules entry with no namespace (a failed import)
    try:
        m._LIBRARY_AT[0] = -1
        m._library_types()
    finally:
        del sys.modules["numpy._dk_r3_none"]
    m._library_types()
    m._LIBRARY_TYPES.clear()  # as if the table had been built before numpy was imported
    sys.modules[probe] = _types.ModuleType(probe)  # one more module: the table must be rebuilt
    try:
        if not m._library(np.float64):
            bad.append("a library imported after the table was built: not admitted")
    finally:
        del sys.modules[probe]
    # R4-2: a STDLIB class whose `__module__` was rewritten to `numpy` and that a numpy namespace re-exports: a
    # `__module__` read would admit it (and run its user-visible methods); identity excludes it (it is a value of a
    # stdlib module's namespace)
    import string
    import numpy.linalg
    spoof = counting("Template2", "numpy.linalg")
    string._dk_r4_spoof = numpy.linalg._dk_r4_spoof = spoof
    m._LIBRARY_AT[0] = -1
    try:
        del calls[:]
        m.observe_exception(ValueError(spoof()))
        m.observe(spoof())
        if calls or m._library(spoof):
            bad.append(f"a stdlib class saying __module__='numpy.linalg', re-exported by numpy: admitted ({len(calls)} user calls)")
    finally:
        del string._dk_r4_spoof, numpy.linalg._dk_r4_spoof
        m._LIBRARY_AT[0] = -1
    for t in (int, float, str, bool, type, object, tuple, dict):
        if m._library(t):
            bad.append(f"the builtin {t.__name__}: admitted as a library type")
    if not all(m._library(t) for t in (np.float64, np.int64, np.ndarray, type(np.dtype("f8")))):
        bad.append("numpy's own types: not admitted (paired GREEN)")
    return bad


def test_r3_b2_library_mutants_are_killed():
    assert library_cell_failures(J) == [], library_cell_failures(J)
    for name, (a, b) in LIBRARY_MUTANTS.items():
        assert JUDGE_SRC.count(a) == 1, f"{name}: the anchor occurs {JUDGE_SRC.count(a)} times"
        bad = library_cell_failures(_judge_from(JUDGE_SRC.replace(a, b)))
        assert bad, f"{name}: survives the library cells"
        print(f"[r3-b2-kill] {name}: {bad[0][:140]}")


# a LIVE-only mutant (every call it makes is a whitelisted reader, so the AST check cannot see it): the spoof cell kills it
OWNER_BY_NAME_MUTANT = ("        if _is_builtin_exc(b) and \"__str__\" in _type_dict(b):",
                        "        if _type_module(b) == \"builtins\" and \"__str__\" in _type_dict(b):")


def test_the_spoofed_builtin_owner_mutant_is_killed():
    """Round 2: r1's owner test (`__module__ == "builtins"`) handed an exec'd user class's `__str__` to the text read:
    the identity test is RED on that mutant through the live CPython observer (the spoof cell)."""
    a, b = OWNER_BY_NAME_MUTANT
    m = _judge_from(JUDGE_SRC.replace(a, b))
    calls = []
    spoof = type("Spoof", (ValueError,), {"__module__": "builtins", "__str__": lambda self: calls.append(2) or "LIE"})
    o = m.observe_exception(spoof("m"))
    assert calls and o["str"] == "LIE", (calls, o)


# ------------------------------------------- round 2: the V8 recorder runs no hook (Codex r1 B3; RCA_diffkit.md R2-M3)
OBSERVER_HOOKS = Path(__file__).resolve().with_name("observer_hooks.mjs")
V8_HOOK_AXIS = Path(__file__).resolve().with_name("v8_hook_axis.mjs")
V8_SRC = J.V8_OBSERVER.read_text(encoding="utf-8")
# (the observe body's first line: the round-3 mutants are planted right after it)
_V8_OBSERVE_HEAD = "export function observe(v) {\n  const t = typeof v;\n"
# the recorder's planted user-hook reads (round 1's own forms first): each must be RED on the AST whitelist
V8_HOOK_MUTANTS = {
    "codex r1 B3: a box read through its own valueOf": ("bits: bitsOf(nd[1])", "bits: bitsOf(v.valueOf())"),
    "the box test by instanceof": ('  if (t === "object") {\n    const nd = numberData(v);',
                                   '  if (t === "object" && v instanceof Number) {\n    const nd = numberData(v);'),
    "the brand through its getter": ("pyfloat: floatBrand(v)", "pyfloat: v.__pyfloat__ === true"),
    "the ctor through constructor.name": ("return { js: t, ctor: ctorName(v) };",
                                          "return { js: t, ctor: v.constructor.name };"),
    "an error's message through the value": ('  const message = dataField(e, "message", "string");',
                                            '  const message = e.message;'),
    "an error's text through String(e)": ('    return { js: "error", name: t, message: primText(e), args: null };',
                                          '    return { js: "error", name: t, message: String(e), args: null };'),
    "the bits through a prototype method": ("ReflectApply(BigIntToString, u64[0], [16])", "u64[0].toString(16)"),
    "a value through JSON.stringify": ('  if (t === "string") return { js: "string", v: v };',
                                       '  if (t === "string") return { js: "string", v: JSON.parse(JSON.stringify(v)) };'),
    "a value through a template": ('  if (t === "symbol") return { js: "symbol", ctor: "" };',
                                   '  if (t === "symbol") return { js: "symbol", ctor: `${t}` };'),
    "Reflect.apply of the value's own method": ("    return [true, ReflectApply(NumberValueOf, o, [])];",
                                                "    return [true, ReflectApply(o.valueOf, o, [])];"),
    "an intrinsic captured late (not at load)": ("const NumberValueOf = Number.prototype.valueOf;",
                                                 "const NumberValueOf = (x) => x;"),
    # round 3 (Codex r2 B3 / B4; RCA_diffkit.md R3-M3 / R3-M4): the reviewer's forms first
    "codex r2 B4: a local spelled isProxy, called": (_V8_OBSERVE_HEAD, _V8_OBSERVE_HEAD + "  const isProxy = v;\n  if (t === \"object\") isProxy();\n"),
    "codex r2 B4: unary + of the value": (_V8_OBSERVE_HEAD, _V8_OBSERVE_HEAD + "  if (t === \"object\") +v;\n"),
    "codex r2 B3: the record through JSON.stringify": ("globalThis.__sweepJudgeObserve = (v) => writeRecord(observe(v));",
                                                      "globalThis.__sweepJudgeObserve = (v) => JSON.stringify(observe(v));"),
    "a local spelled like the descriptor, its method called": (_V8_OBSERVE_HEAD, _V8_OBSERVE_HEAD + "  const d = v;\n  if (t === \"object\") d.valueOf();\n"),
    "a local spelled like the numberData pair, indexed": (_V8_OBSERVE_HEAD, _V8_OBSERVE_HEAD + "  const nd = v;\n  if (t === \"object\" && nd[0] === 1) return { js: \"x\" };\n"),
    "a relational comparison of the value": (_V8_OBSERVE_HEAD, _V8_OBSERVE_HEAD + "  if (t === \"object\" && v < 0) return { js: \"neg\" };\n"),
    "string concatenation of the value": (_V8_OBSERVE_HEAD, _V8_OBSERVE_HEAD + "  if (t === \"object\" && v + \"\" === \"\") return { js: \"empty\" };\n"),
    "unary - of the value": (_V8_OBSERVE_HEAD, _V8_OBSERVE_HEAD + "  if (t === \"object\" && -v === 0) return { js: \"zero\" };\n"),
    "a computed key from the value": ("    const nd = numberData(v);", "    const nd = numberData(v);\n    if (nd[v] === 1) return { js: \"x\" };"),
    "the typed-array store unguarded": ('  if (typeof n !== "number") throw "bitsOf: not a primitive number";\n', ""),
    "the writer's key unnarrowed": ('    if (typeof k !== "string") throw "writeRecord: a key that is not a string";\n', ""),
    "a guard that does not refute objects": ('  if (typeof s !== "string") throw', '  if (typeof s === "number") throw'),
    "the writer reads a field through [[Get]]": ("    const x = d.value;", "    const x = rec[k];"),
    "a guard after the use it narrows": ('  if (typeof n !== "number") throw "bitsOf: not a primitive number";\n  f64[0] = n;\n',
                                         '  f64[0] = n;\n  if (typeof n !== "number") throw "bitsOf: not a primitive number";\n'),
}


# the planted forms that are behaviourally EQUIVALENT where they sit (a primitive `e` / `t` / string `v`: `String`,
# a template and a JSON round trip of a primitive run no hook; a late capture equals the intrinsic until a program
# patches it after the recorder ran): only the AST whitelist can see them
V8_AST_ONLY = ("a value through a template", "a value through JSON.stringify", "an intrinsic captured late (not at load)",
               "an error's text through String(e)",
               # round 3: a guard dropped where every caller passes a primitive; a computed key / a [[Get]] on the
               # recorder's own objects (no hook on those values): only the binding-exact whitelist sees them
               "the typed-array store unguarded", "the writer's key unnarrowed", "a guard that does not refute objects",
               "a computed key from the value", "the writer reads a field through [[Get]]",
               "a guard after the use it narrows")


def hook_violations(tmp_path: Path, src: str) -> list[str]:
    p = tmp_path / "v8_mut.mjs"
    p.write_text(src, encoding="utf-8")
    r = subprocess.run(["node", "--expose-internals", str(OBSERVER_HOOKS), str(p)], capture_output=True, text=True, encoding="utf-8",
                       timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


def test_the_v8_recorder_is_whitelisted(tmp_path):
    """The V8 recorder's AST whitelist (`observer_hooks.mjs`): the shipped recorder `[]`; each planted hook read RED,
    round 1's recorder (Codex r1 B3) first."""
    assert hook_violations(tmp_path, V8_SRC) == []
    r1 = subprocess.run(["git", "show", "e67b910:tests/sweep_judge/v8_observe.mjs"], capture_output=True, text=True, encoding="utf-8",
                        cwd=REPO)
    if r1.returncode == 0:  # a shallow clone may lack the r1 commit; the planted mutants below are the binding check
        v = hook_violations(tmp_path, r1.stdout)
        assert any("instanceof" in x for x in v) and any("v.valueOf()" in x for x in v), v
    for name, (a, b) in V8_HOOK_MUTANTS.items():
        assert V8_SRC.count(a) == 1, f"{name}: the anchor occurs {V8_SRC.count(a)} times"
        v = hook_violations(tmp_path, V8_SRC.replace(a, b))
        assert v, f"{name}: the V8 whitelist is GREEN"
        print(f"[v8-hooks] {name}: {len(v)} violation(s); first: {v[0][:140]}")


def v8_axis(recorder: Path) -> dict:
    r = subprocess.run(["node", str(V8_HOOK_AXIS), recorder.resolve().as_uri()], capture_output=True, text=True, encoding="utf-8",
                       timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    lines = r.stdout.rstrip("\n").split("\n")
    got = json.loads(lines[-1])
    if "emit / emitLine under a patched process.stdout.write and an inherited toJSON" in got:  # R4-3 (absent in r1-r3)
        got["the lines emit / emitLine wrote"] = {"calls": 0, "rec": lines[:-1]}
    return got


V8_AXIS_WANT = {
    # R4-3: the recorder's own stdout writer
    "emit / emitLine under a patched process.stdout.write and an inherited toJSON": "emitted",
    "the lines emit / emitLine wrote": [
        '{"v8":{"js":"number","boxed":false,"bits":"4000000000000000"},"n":[1,"s",null]}',
        'dk|axis\t{"v8":"{\\"js\\":\\"number\\",\\"boxed\\":false,\\"bits\\":\\"3ff8000000000000\\"}"}'],
    "Number subclass: valueOf / toString / toPrimitive / __pyfloat__ getter lie (Codex r1)":
        {"js": "number", "boxed": True, "pyfloat": False, "bits": "3ff0000000000000"},
    "a registered brand getter": {"js": "number", "boxed": True, "pyfloat": True, "bits": "3ff0000000000000"},
    "a lookalike brand getter": {"js": "number", "boxed": True, "pyfloat": False, "bits": "3ff0000000000000"},
    "a Proxy around a Number box": {"js": "object", "ctor": "<proxy>"},
    "a Number box whose prototype is a Proxy": {"js": "number", "boxed": True, "pyfloat": False, "bits": "3ff8000000000000"},
    "an object with a constructor getter": {"js": "object", "ctor": "<accessor>"},
    "an object with Symbol.toPrimitive / valueOf / toString": {"js": "object", "ctor": "Object"},
    "a Proxy object": {"js": "object", "ctor": "<proxy>"},
    "a Proxy function": {"js": "function", "ctor": "<proxy>"},
    "an Error with name / message getters and toString": {"js": "error", "name": "<accessor>", "message": "<accessor>", "args": None},
    "a Proxy error": {"js": "error", "name": "<proxy>", "message": "<proxy>", "args": None},
    "an error object with Symbol.toPrimitive": {"js": "error", "name": "object", "message": "<object>", "args": None},
    "a plain Error": {"js": "error", "name": "ValueError", "message": "boom", "args": None},
    "patched intrinsics: a BigInt": {"js": "bigint", "digits": str(2**70)},
    "patched intrinsics: a float box": {"js": "number", "boxed": True, "pyfloat": True, "bits": "3ff0000000000000"},
    "patched intrinsics: a lookalike brand": {"js": "number", "boxed": True, "pyfloat": False, "bits": "3ff0000000000000"},
    "patched intrinsics: a number": {"js": "number", "boxed": False, "bits": "3ff8000000000000"},
    "a boolean": {"js": "boolean", "v": True},
    "a string": {"js": "string", "v": "s"},
    "null": {"js": "null"},
    "undefined": {"js": "undefined"},
    "a symbol": {"js": "symbol", "ctor": ""},
    "the smallest subnormal (bits with leading zeros)": {"js": "number", "boxed": False, "bits": "0000000000000001"},
    "a box with a data-property brand": {"js": "number", "boxed": True, "pyfloat": True, "bits": "3ff0000000000000"},
    "a box with a false data-property brand": {"js": "number", "boxed": True, "pyfloat": False, "bits": "3ff0000000000000"},
    "a box whose brand getter is a Proxy": {"js": "number", "boxed": True, "pyfloat": False, "bits": "3ff0000000000000"},
    "an object without a prototype": {"js": "object", "ctor": ""},
    "an object whose constructor is a Proxy": {"js": "object", "ctor": "<proxy>"},
    "an object whose constructor's name is a getter": {"js": "object", "ctor": "<accessor>"},
    "an object whose constructor has no name anywhere": {"js": "object", "ctor": ""},
    "an object whose constructor is not a function": {"js": "object", "ctor": "<other>"},
    "a thrown string": {"js": "error", "name": "string", "message": "boom", "args": None},
    "a thrown number": {"js": "error", "name": "number", "message": "0", "args": None},
    "a thrown null": {"js": "error", "name": "object", "message": "null", "args": None},
    "a thrown undefined": {"js": "error", "name": "undefined", "message": "undefined", "args": None},
    "a thrown symbol": {"js": "error", "name": "symbol", "message": "Symbol(s)", "args": None},
    "a thrown bigint": {"js": "error", "name": "bigint", "message": str(10**20), "args": None},
    "a thrown boolean": {"js": "error", "name": "boolean", "message": "false", "args": None},
    "a thrown function": {"js": "error", "name": "f", "message": "<object>", "args": None},
    "an error carrying a data args repr": {"js": "error", "name": "Error", "message": "m", "args": "('m',)"},
    "an error whose args repr is not a string": {"js": "error", "name": "Error", "message": "m", "args": None},
    "an error whose name is not a string": {"js": "error", "name": "<other>", "message": "m", "args": None},
    # round 3 (R3-M3 / R3-M4): the writer, its guards, the serialization step under every hook it could meet
    "the writer: a record with a symbol key": {"threw": "writeRecord: a key that is not a string"},
    "the writer: a record with an accessor field": {"threw": "writeRecord: a field that is not a data property"},
    "the writer: a record with a number field": {"threw": "writeRecord: a field that is not a string / boolean / null"},
    "the writer: false / null fields": {"a": False, "b": None, "c": True, "d": "q"},
    "bitsOf refuses a non-number": {"threw": "bitsOf: not a primitive number"},
    "findDesc refuses a non-string key": {"threw": "findDesc: not a string key"},
    "primText refuses an object": {"threw": "primText: not a primitive"},
    "hex4 refuses a non-number": {"threw": "hex4: not a primitive number"},
    "jsonString refuses a non-string": {"threw": "jsonString: not a primitive string"},
    "the writer equals JSON.stringify on the string catalogue": {"cells": 131080, "mismatches": 0},
    # R4-3: the value writer
    "the value writer equals JSON.stringify on the value catalogue": {"cells": 89, "mismatches": 0},
    "the value writer writes a bigint as its digits": "[1180591620717411303424,-3,0]",
    "writeValue refuses a Proxy": {"threw": "writeValue: a Proxy"},
    "writeValue refuses an accessor property": {"threw": "writeObject: an accessor property"},
    "writeValue refuses an accessor element": {"threw": "writeArray: an accessor element"},
    "writeValue refuses a class instance": {"threw": "writeValue: an object that is not a plain object"},
    "writeValue refuses a Number box": {"threw": "writeValue: an object that is not a plain object"},
    "writeValue refuses a symbol key": {"threw": "writeObject: a symbol key"},
    "writeValue refuses a function": {"threw": "writeValue: a value of type function"},
    "writeValue refuses a symbol": {"threw": "writeValue: a value of type symbol"},
    "writeArray refuses an object with no length": {"threw": "writeArray: no length data property"},
    "writeArray refuses a length that is not a number": {"threw": "writeArray: a length that is not a number"},
    "numberText refuses a non-number": {"threw": "numberText: not a primitive number"},
    "emitLine refuses a non-string id": {"threw": "emitLine: an id that is not a string"},
    "inherited toJSON / toString / valueOf / toPrimitive and patched join / map / replace: the value writer":
        {"v8": {"js": "number", "boxed": False, "bits": "4000000000000000"},
         "list": [{"js": "number", "boxed": False, "bits": "3ff8000000000000"}, "s", None], "n": 3, "ok": True},
    "patched intrinsics: the writer of a string record": {"js": "string", "v": "a\n\ud800\"\u00e9"},
    "patched intrinsics: the writer of an error record": {"js": "error", "name": "KeyError", "message": "m\t", "args": None},
    "an inherited toJSON on Object / String / Boolean (Codex r2 B3)": {"js": "number", "boxed": False, "bits": "4000000000000000"},
    "an inherited toJSON: a string record": {"js": "string", "v": "s"},
    "an inherited toJSON: a boxed float record": {"js": "number", "boxed": True, "pyfloat": True, "bits": "3ff0000000000000"},
    "prototype getters for every record key and Array index accessors":
        '{"js":"boolean","v":true}|{"js":"number","boxed":false,"bits":"3ff8000000000000"}|'
        '{"js":"number","boxed":true,"pyfloat":true,"bits":"3ff0000000000000"}',
}
# every recorder function the whitelist checks (its OBSERVER_FNS, R4-3: the value writer and the emitters included)
V8_RECORDER_FUNCTIONS = ("observe", "observeError", "numberData", "findDesc", "dataField", "floatBrand", "ctorName",
                         "primText", "bitsOf", "hex4", "jsonString", "writeRecord", "writeValue", "numberText",
                         "writeArray", "writeObject", "emit", "emitLine")


def v8_axis_failures(recorder: Path) -> list[str]:
    got = v8_axis(recorder)
    bad = [f"{k}: missing" for k in V8_AXIS_WANT if k not in got]
    for k, o in got.items():
        if o["calls"] or o["rec"] != V8_AXIS_WANT.get(k):
            bad.append(f"{k}: {o['calls']} hook call(s), record {o['rec']} (want {V8_AXIS_WANT.get(k)})")
    return bad


def test_the_v8_recorder_runs_no_hook(tmp_path):
    """THE V8 hook axis (`v8_hook_axis.mjs`): every hook a value can carry, counting: 0 calls in every cell and the
    exact record (the STORED f64 of Codex r1's `valueOf`-lying box, `1`, never `2`). Round 1's recorder is RED (the
    reviewer's witness: the bits of 2.0 with hook calls); each LIVE planted hook read is RED on the axis too."""
    assert v8_axis_failures(J.V8_OBSERVER) == []
    r1 = subprocess.run(["git", "show", "e67b910:tests/sweep_judge/v8_observe.mjs"], capture_output=True, text=True, encoding="utf-8",
                        cwd=REPO)
    if r1.returncode == 0:
        (tmp_path / "r1.mjs").write_text(r1.stdout, encoding="utf-8")
        got = v8_axis(tmp_path / "r1.mjs")
        w = got["Number subclass: valueOf / toString / toPrimitive / __pyfloat__ getter lie (Codex r1)"]
        assert w["calls"] > 0 and w["rec"]["bits"] == "4000000000000000", w  # Codex r1 B3, reproduced
    r2 = subprocess.run(["git", "show", "3483985:tests/sweep_judge/v8_observe.mjs"], capture_output=True, text=True, encoding="utf-8",
                        cwd=REPO)
    if r2.returncode == 0:  # round 2's recorder: Codex r2 B3 reproduced (the toJSON's record, with a hook call)
        (tmp_path / "r2.mjs").write_text(r2.stdout, encoding="utf-8")
        w = v8_axis(tmp_path / "r2.mjs")["an inherited toJSON on Object / String / Boolean (Codex r2 B3)"]
        assert w["calls"] > 0 and w["rec"]["bits"] == "3ff0000000000000", w
    live = [n for n in V8_HOOK_MUTANTS if n not in V8_AST_ONLY]
    for name in live:
        a, b = V8_HOOK_MUTANTS[name]
        p = tmp_path / f"m{live.index(name)}.mjs"
        p.write_text(V8_SRC.replace(a, b), encoding="utf-8")
        bad = v8_axis_failures(p)
        assert bad, f"{name}: survives the V8 hook axis"
        print(f"[v8-axis-kill] {name}: {len(bad)} cell(s) RED; first: {bad[0][:140]}")


# round 3 (R3-M3): planted mutants of the WRITER's changed lines (value / escape / order mutants, no hook involved):
# each must turn a generated axis cell RED (the string catalogue against `JSON.stringify`, the guard / field cells)
V8_WRITER_MUTANTS = {
    "a lone surrogate written raw": ("      } else out = out + \"\\\\u\" + hex4(c);", "      } else out = out + StringFromCharCode(c);"),
    "a surrogate pair's second unit written twice": ("        out = out + StringFromCharCode(c, lo);\n        i++;",
                                                     "        out = out + StringFromCharCode(c, lo);"),
    "a control character unescaped": ("    else if (c < 32) out", "    else if (c < 31) out"),
    "a quote unescaped": ("    if (c === 34) out = out + \"\\\\\\\"\";", "    if (c === 34) out = out + \"\\\"\";"),
    "hex digits uppercase": ("87 + h", "55 + h"),
    "a hex digit dropped": ("for (let k = 12; k >= 0; k = k - 4)", "for (let k = 12; k > 0; k = k - 4)"),
    "the hex digit boundary": ("h < 10 ? 48 + h", "h <= 10 ? 48 + h"),
    "the record's keys reordered": ("    const k = ks[i];", "    const k = ks[ks.length - 1 - i];"),
    "an accessor field not refused": ("    if (d === undefined || !hasOwn(d, \"value\")) throw", "    if (d === undefined) throw"),
    "false written as true": ("    else if (x === false) out = out + \"false\";", "    else if (x === false) out = out + \"true\";"),
    "null written as a string": ("    else if (x === null) out = out + \"null\";", "    else if (x === null) out = out + \"\\\"null\\\"\";"),
    "a symbol key admitted": ("    if (typeof k !== \"string\") throw \"writeRecord: a key that is not a string\";\n",
                              "    if (typeof k === \"symbol\") continue;\n"),
    "the bits padded short": ("[16, \"0\"]", "[15, \"0\"]"),
    "the bits in decimal": ("ReflectApply(BigIntToString, u64[0], [16])", "ReflectApply(BigIntToString, u64[0], [10])"),
    "a guard refusal text changed": ("throw \"hex4: not a primitive number\"", "throw \"hex4: refused\""),
    # R4-3: the value writer's changed lines
    "an undefined field written as null": ("    if (d.enumerable === true && d.value !== undefined) {", "    if (d.enumerable === true) {"),
    "a non-enumerable field written": ("    if (d.enumerable === true && d.value !== undefined) {", "    if (d.value !== undefined) {"),
    "a hole skipped": ("    if (e === undefined) out = out + \"null\";", "    if (e === undefined) out = out + \"\";"),
    "array elements reversed": ("    const e = ownDesc(a, i);", "    const e = ownDesc(a, n - 1 - i);"),
    "a non-plain object admitted": ("  if (p !== ObjectProto && p !== null) throw", "  if (p === undefined) throw"),
    "a NaN written as NaN": ("  if (n !== n || n === Infinity || n === -Infinity) return \"null\";", "  if (n === Infinity || n === -Infinity) return \"null\";"),
    "-Infinity written": ("n === Infinity || n === -Infinity) return", "n === Infinity) return"),
    "the field separator dropped": ("      if (first === false) out = out + \",\";", "      if (first === false) out = out + \"\";"),
    "the element separator dropped": ("    if (i > 0) out = out + \",\";\n    const e = ownDesc(a, i);",
                                      "    if (i > 0) out = out + \"\";\n    const e = ownDesc(a, i);"),
    "an accessor element read": ("    else if (!hasOwn(e, \"value\")) throw \"writeArray: an accessor element\";\n", ""),
    "a Proxy not refused": ("  if (isProxy !== null && isProxy(x)) throw \"writeValue: a Proxy\";", "  if (false) throw \"writeValue: a Proxy\";"),
    "false written as true (value writer)": ("  if (x === false) return \"false\";", "  if (x === false) return \"true\";"),
    "a bigint in hex": ("  if (typeof x === \"bigint\") return ReflectApply(BigIntToString, x, []);", "  if (typeof x === \"bigint\") return ReflectApply(BigIntToString, x, [16]);"),
}


def test_each_v8_writer_mutant_is_killed_by_the_axis(tmp_path):
    """Mutant adequacy of the writer (cloud rules 5): every planted value / escape / order mutant of `jsonString` /
    `hex4` / `writeRecord` / `bitsOf` turns at least one generated axis cell RED."""
    for i, (name, (a, b)) in enumerate(V8_WRITER_MUTANTS.items()):
        assert V8_SRC.count(a) == 1, f"{name}: the anchor occurs {V8_SRC.count(a)} times"
        p = tmp_path / f"w{i}.mjs"
        p.write_text(V8_SRC.replace(a, b), encoding="utf-8")
        bad = v8_axis_failures(p)
        assert bad, f"{name}: survives the V8 axis"
        print(f"[v8-writer-kill] {name}: {len(bad)} cell(s) RED; first: {bad[0][:140]}")


# round 3 (R3-M4): planted mutants of the WHITELIST CHECKER itself (`observer_hooks.mjs`): each weakening must let at
# least one planted V8 hook mutant through (the controls bind the checker; a checker that stays RED on all of them
# while weakened would prove nothing about the weakening)
HOOK_CHECKER_MUTANTS = {
    "resolution by spelling (every reference = the module binding of its name)":
        ("        refs.set(n, scope.lookup(n.name));\n",
         "        { let s = scope; while (s.parent) s = s.parent; refs.set(n, s.names.get(n.name) || scope.lookup(n.name)); }\n"),
    "every identifier provably primitive": ("        return prim.has(b) || narrowed.has(b);", "        return true;"),
    "a guard counts anywhere in the body":
        ("{ if (!(st.type === \"IfStatement\" && !st.alternate)) break; if (isGuard(st, b))", "{ if (isGuard(st, b))"),
    "member access by spelling": ("          const ok = b && (trusted.get(b) === \"own-object\" || trusted.get(b) === \"own-array\" || ownObj.has(b));",
                                  "          const ok = o.type === \"Identifier\" && [\"d\", \"nd\", \"ks\", \"e\", \"names\", \"f64\", \"u64\", \"BRAND_GETTERS\"].includes(o.name);"),
    "computed keys unchecked": ("          if (n.computed && !isPrim(n.property))", "          if (false)"),
    "the String-method receiver unchecked": ("              if (COERCED_RECEIVER.has(refs.get(n.arguments[0]).name) && !isPrim(n.arguments[1])) {",
                                             "              if (false) {"),
}


def test_the_v8_whitelist_checker_mutants_fail_its_controls(tmp_path):
    src = OBSERVER_HOOKS.read_text(encoding="utf-8")
    shutil.copyfile(RECORD_PATHS, tmp_path / "record_paths.mjs")  # the checker's own import
    for i, (name, (a, b)) in enumerate(HOOK_CHECKER_MUTANTS.items()):
        assert src.count(a) == 1, f"{name}: the anchor occurs {src.count(a)} times"
        chk = tmp_path / f"checker{i}.mjs"
        chk.write_text(src.replace(a, b), encoding="utf-8")
        through = []
        for mname, (x, y) in V8_HOOK_MUTANTS.items():
            p = tmp_path / "v8_mut.mjs"
            p.write_text(V8_SRC.replace(x, y), encoding="utf-8")
            r = subprocess.run(["node", "--expose-internals", str(chk), str(p)], capture_output=True, text=True, encoding="utf-8", timeout=60)
            if r.returncode == 0 and json.loads(r.stdout) == []:
                through.append(mname)
        assert through, f"{name}: the weakened checker is still RED on every planted mutant"
        print(f"[checker-kill] {name}: lets through {through[:3]}")


HOOK_CHECKER_AXIS = Path(__file__).resolve().with_name("observer_hooks_axis.mjs")


def _checker_axis(env=None) -> dict:
    r = subprocess.run(["node", "--expose-internals", str(HOOK_CHECKER_AXIS), str(J.V8_OBSERVER)], capture_output=True,
                       text=True, encoding="utf-8", timeout=120, env=env)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


def test_the_v8_whitelist_checker_axis():
    """The checker's own axis (round 3, R3-M4): every binding form the scope analysis resolves (destructuring, holes,
    rest / defaults, for-of / for-in, var hoisting, named function expressions, catch, switch, block functions,
    parameter patterns), every coercive form, every program rule: RED with its named rule; the primitive forms GREEN."""
    got = _checker_axis()
    bad = [f"{k}: want {v['want']}, got {v['got']}" for k, v in got.items() if not v["ok"]]
    assert len(got) >= 30 and bad == [], "\n".join(bad)


def test_the_v8_whitelist_checker_is_fully_covered(tmp_path):
    """Measured (cloud rules 6): every NAMED function of the checker, whole-function V8 block coverage, from its axis,
    the shipped recorder and the planted hook mutants alone (the function list is derived from the checker's source)."""
    sys.path.insert(0, str(REPO / "tests" / "differential" / "diffkit"))
    import coverage_gate as COV
    import re as _re
    src = _re.sub(r"//[^\n]*", "", OBSERVER_HOOKS.read_text(encoding="utf-8"))  # comments name no function
    names = sorted(set(_re.findall(r"\bfunction (\w+)\s*\(", src)) | set(_re.findall(r"\bconst (\w+) = \([^)]*\) =>", src))
                   | set(_re.findall(r"^  (\w+)\(.*\) \{$", src, _re.M)))
    names = [n for n in names if n not in ("constructor",)]
    cov = tmp_path / "hcov"
    cov.mkdir()
    env = dict(os.environ, NODE_V8_COVERAGE=str(cov))
    _checker_axis(env)
    srcs = [V8_SRC] + [V8_SRC.replace(a, b) for a, b in V8_HOOK_MUTANTS.values()]
    (tmp_path / "srcs.json").write_text(json.dumps(srcs), encoding="utf-8")
    runner = tmp_path / "run.mjs"
    runner.write_text("import { readFileSync } from 'node:fs';\n"
                      f"import {{ violations }} from {json.dumps(OBSERVER_HOOKS.as_uri())};\n"
                      "for (const s of JSON.parse(readFileSync(process.argv[2], 'utf8'))) violations(s);\n", encoding="utf-8")
    r = subprocess.run(["node", "--expose-internals", str(runner), str(tmp_path / "srcs.json")], capture_output=True,
                       text=True, encoding="utf-8", timeout=120, env=env)
    assert r.returncode == 0, r.stderr[-2000:]
    rep = COV.analyze(cov, [{"script": "tests/sweep_judge/observer_hooks.mjs", "function": f} for f in names], REPO)
    text = COV.render(rep, "## V8 whitelist checker coverage (its axis + the recorder + the hook mutants)")
    print(text)
    assert len(names) >= 15 and all(x["verdict"] == "GREEN" for x in rep), text


# ------------------------------- round 2: THE AST whitelist of the JS lane's observer (Codex r1 B3; RCA R2-M3)
# The JS lane observer is Python source pyths compiles (`J.JS_LANE_SHOW`); Codex r1 found `str(e)` in its exception
# helper (a user `__str__` runs). The same whitelist idea as the CPython observer's (`type_exact_violations`), over
# that source: an OBSERVED value (every parameter but `cid` / `f` / `ids` / `anc`, an `except` name, the loop variable
# of a passthrough alias over one) may only be
#   L1 an argument of an observer function, a module-level alias (the builtin slots `_sj_*`), `type`, `isinstance`
#      (pyths's isinstance reads the type, never `__class__`: the live positions axis counts a `__class__` property),
#      or the ancestor stack `anc.append` (exact cycle detection);
#   L2 an operand of `is` / `is not`;
#   L3 the iterated value of a PASSTHROUGH alias call (`for e in _sj_titer(x)`), or (sweep18) of the builtin dict
#      view iterated in place (`for p in dict.items(x)`);
#   L4 an EXCEPTION SLOT read (`.args`, `.__cause__`, `.__context__`, `.__suppress_context__`) in the exception
#      helpers, a complex part (`.real` / `.imag`) in `_sj_complex_node`;
#   L5 GUARDED: `str(e)` only inside `if _sj_text_ok(e):` (the text rule: no user `__str__`, exact args / fields),
#      `getattr(e, ..)` only inside `_sj_text_ok` itself (after its exact-builtin-class test);
#   L6 the kernel call `f(a0, ..)` of `_sj_show<n>`.
# Anything else (`str(x)` / `repr(x)` / `hash(x)` / `len(x)` / `float(x)` / any other call, attribute, subscript,
# operator, truth test, format, return of the value) is a violation.
JS_EXC_SLOTS = ("args", "__cause__", "__context__", "__suppress_context__")
JS_EXC_HELPERS = ("_sj_exc_node", "_sj_text_ok", "_sj_etext")


def _is_dict_items(f) -> bool:
    return isinstance(f, ast.Attribute) and f.attr == "items" and isinstance(f.value, ast.Name) and f.value.id == "dict"


def js_lane_hook_violations(src: str) -> list[str]:
    tree = ast.parse(src)
    fdefs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    aliases = {t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    ok_callees = set(fdefs) | aliases | {"type", "isinstance"}
    out: list[str] = []
    for name, fn in fdefs.items():
        tainted = {a.arg for a in fn.args.args if a.arg not in J.JS_LANE_NONFLOAT_PARAMS}
        tainted |= {n.name for n in ast.walk(fn) if isinstance(n, ast.ExceptHandler) and n.name}
        parent = {c: n for n in ast.walk(fn) for c in ast.iter_child_nodes(n)}

        def is_t(n) -> bool:
            return isinstance(n, ast.Name) and n.id in tainted

        for _ in range(6):
            before = set(tainted)
            for n in ast.walk(fn):
                if isinstance(n, ast.For) and isinstance(n.iter, ast.Call) and (
                        (isinstance(n.iter.func, ast.Name) and n.iter.func.id in aliases) or _is_dict_items(n.iter.func)) \
                        and any(is_t(a) for a in n.iter.args):
                    tainted |= {t.id for t in ast.walk(n.target) if isinstance(t, ast.Name)}
                if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name) \
                        and n.value.func.id == "getattr" and any(is_t(a) for a in n.value.args):
                    tainted |= {t.id for t in n.targets if isinstance(t, ast.Name)}
            if tainted == before:
                break

        def guarded(n, guard) -> bool:
            child, cur = n, parent.get(n)
            while cur is not None:
                if isinstance(cur, ast.If) and isinstance(cur.test, ast.Call) and isinstance(cur.test.func, ast.Name) \
                        and cur.test.func.id == guard and any(child is b for b in cur.body):
                    return True
                child, cur = cur, parent.get(cur)
            return False

        def bad(n, what):
            out.append(f"{name}: {what} (line {n.lineno}): {ast.unparse(n)[:100]}")

        for n in ast.walk(fn):
            if isinstance(n, ast.Call):
                targs = [a for a in list(n.args) + [k.value for k in n.keywords] if is_t(a)]
                f = n.func
                if is_t(f):
                    if not (name.startswith("_sj_show") and f.id == "f"):
                        bad(n, "an observed value called")
                elif isinstance(f, ast.Name):
                    if not targs or f.id in ok_callees or (name.startswith("_sj_show") and f.id == "f"):
                        continue  # (L6: the kernel call of `_sj_show<n>` on its own operand parameters)
                    if f.id == "str" and guarded(n, "_sj_text_ok"):
                        continue
                    if f.id == "getattr" and name == "_sj_text_ok":
                        continue
                    bad(n, f"a call of {f.id} on an observed value")
                elif isinstance(f, ast.Attribute):
                    if isinstance(f.value, ast.Name) and f.value.id == "anc" and f.attr in ("append", "pop"):
                        continue
                    # L3b (sweep18): `for p in dict.items(x)`, the builtin's own view iterated in place (its storage,
                    # no override of x's class, no key hash), only as a `for` iterable
                    if _is_dict_items(f) and isinstance(parent.get(n), ast.For) and parent[n].iter is n \
                            and len(n.args) == 1 and not n.keywords:
                        continue
                    if targs:
                        bad(n, f"a method call ({ast.unparse(f)}) on an observed value")
            elif isinstance(n, ast.Attribute) and is_t(n.value):
                if not ((name in JS_EXC_HELPERS and n.attr in JS_EXC_SLOTS)
                        or (name == "_sj_complex_node" and n.attr in ("real", "imag"))):
                    bad(n, f"an attribute ({n.attr}) of an observed value")
            elif isinstance(n, ast.Subscript) and is_t(n.value):
                bad(n, "a subscript of an observed value")
            elif isinstance(n, ast.Compare):
                if (is_t(n.left) or any(is_t(c) for c in n.comparators)) and not all(
                        isinstance(o, (ast.Is, ast.IsNot)) for o in n.ops):
                    bad(n, "an operator on an observed value (only `is` runs no user code)")
            elif isinstance(n, (ast.BinOp,)) and (is_t(n.left) or is_t(n.right)):
                bad(n, "arithmetic on an observed value")
            elif isinstance(n, ast.UnaryOp) and is_t(n.operand):
                bad(n, "a unary operator on an observed value")
            elif isinstance(n, (ast.If, ast.While, ast.IfExp)) and is_t(n.test):
                bad(n, "a truth test of an observed value")
            elif isinstance(n, ast.BoolOp) and any(is_t(v) for v in n.values):
                bad(n, "a truth test of an observed value")
            elif isinstance(n, ast.JoinedStr) and any(is_t(v) for v in ast.walk(n)):
                bad(n, "a format of an observed value")
            elif isinstance(n, ast.For) and is_t(n.iter):
                bad(n, "iteration of an observed value itself")
            elif isinstance(n, ast.Return) and is_t(n.value):
                bad(n, "an observed value returned")
            elif isinstance(n, (ast.Dict, ast.Set)) and any(is_t(k) for k in (n.keys if isinstance(n, ast.Dict) else n.elts) if k):
                bad(n, "an observed value hashed (a dict key / set element)")
    return out


JS_LANE_HOOK_MUTANTS = {
    "codex r1 B3: the exception text by str(e)": ("[_sj_type(e), _sj_etext(e), ", "[_sj_type(e), str(e), "),
    "the text rule unguarded": ("    if _sj_text_ok(e):\n        return str(e)\n    return _sj_noinv(e.args)",
                                "    return str(e)"),
    "str(e) under the wrong guard": ("    if _sj_text_ok(e):\n        return str(e)\n",
                                     "    if e is not None:\n        return str(e)\n"),
    "repr through the value": ("        return _sj_frepr(x)\n", "        return repr(x)\n"),
    "r1: hash(None) through the value": ("        return repr(hash(None))", "        return repr(hash(x))"),
    "a dunder called directly": ("    if isinstance(x, str):\n        return _sj_sstr(x)\n",
                                 "    if isinstance(x, str):\n        return x.__str__()\n"),
    "len of the value": ("        return '(' + ', '.join(es) + (',' if len(es) == 1 else '') + ')'",
                         "        return '(' + ', '.join(es) + (',' if len(x) == 1 else '') + ')'"),
    "a field read outside the guard": ("    return [_sj_type(e), _sj_etext(e), ", "    return [getattr(e, 'filename', None), _sj_etext(e), "),
    "an exception attribute outside the slots": ("            _sj_chain(e.__context__, anc), e.__suppress_context__ is True]",
                                                 "            _sj_chain(e.__context__, anc), e.__notes__ is True]"),
    "an equality on the value": ("    if x is None:\n        return 'None'\n", "    if x == None:\n        return 'None'\n"),
    "a truth test of the value": ("    if x is None or t is bool or t is int", "    if not x or t is bool or t is int"),
}


def test_the_js_lane_observer_runs_no_user_method_by_its_ast():
    """The JS lane observer's AST whitelist: the shipped source `[]`; each planted user-method call RED (Codex r1 B3's
    `str(e)` first)."""
    assert js_lane_hook_violations(J.JS_LANE_SHOW) == [], js_lane_hook_violations(J.JS_LANE_SHOW)
    for name, (a, b) in JS_LANE_HOOK_MUTANTS.items():
        assert J.JS_LANE_SHOW.count(a) == 1, f"{name}: the anchor occurs {J.JS_LANE_SHOW.count(a)} times"
        v = js_lane_hook_violations(J.JS_LANE_SHOW.replace(a, b))
        assert v, f"{name}: the JS-lane whitelist is GREEN"
        print(f"[js-lane-hooks] {name}: {len(v)} violation(s); first: {v[0][:140]}")


# --------------------- round 2: THE JS-lane positions axis (Codex r1 B3, live through the shipped pyths; RCA R2-M3)
# The same positions as the CPython axis (`_positions`), in ONE pyths program: a spy class over object and over each
# builtin value base, whose EVERY dunder pyths accepts counts its calls into `_spy_n`; plus an exception class with
# its own `__str__` (Codex r1's JS witness). Each object is built BEFORE the count is reset (the JS runtime
# stringifies exception args at construction: program behaviour, BL-diffkit-r2-1), then observed by `_sj_show0`.
JS_SPY_DUNDERS = ("__abs__", "__add__", "__and__", "__bool__", "__bytes__", "__call__", "__ceil__", "__complex__",
                  "__contains__", "__delitem__", "__divmod__", "__eq__", "__float__", "__floor__", "__floordiv__",
                  "__format__", "__fspath__", "__ge__", "__getattr__", "__getitem__", "__gt__", "__hash__", "__iadd__",
                  "__imul__", "__index__", "__int__", "__invert__", "__ior__", "__iter__", "__le__", "__len__",
                  "__lshift__", "__lt__", "__mod__", "__mul__", "__ne__", "__neg__", "__or__", "__pos__", "__pow__",
                  "__radd__", "__rand__", "__rdivmod__", "__repr__", "__reversed__", "__rfloordiv__", "__rlshift__",
                  "__rmod__", "__rmul__", "__ror__", "__round__", "__rpow__", "__rrshift__", "__rshift__", "__rsub__",
                  "__rtruediv__", "__rxor__", "__setitem__", "__str__", "__sub__", "__truediv__", "__trunc__",
                  "__xor__")
_JS_SPY_RET = {"__hash__": "7", "__eq__": "False", "__ne__": "True", "__bool__": "True", "__len__": "0",
               "__repr__": "'SPY'", "__str__": "'SPY'", "__format__": "'SPY'", "__float__": "1.0", "__int__": "1",
               "__index__": "1", "__iter__": "iter([])", "__reversed__": "iter([])", "__complex__": "1j",
               "__bytes__": "b'SPY'", "__fspath__": "'SPY'"}
JS_SPY_BASES = {"object": "()", "int": "(3)", "float": "(-0.0)", "str": "('s')", "tuple": "((1.5,))", "list": "([1.5])"}
JS_POSITIONS = {
    "value": ("v", "{x}"), "tuple element": ("v", "(1, {x})"), "list element": ("v", "[{x}]"),
    "dict value": ("v", "{{'k': {x}}}"), "nested element": ("v", "[(0.5, [{x}])]"), "dict key": ("h", "{{{x}: 1}}"),
    "set element": ("h", "{{{x}}}"), "frozenset element": ("h", "frozenset([{x}])"),
    "exception arg": ("e", "ValueError({x})"), "exception args (2)": ("e", "ValueError('m', {x})"),
    "exception arg depth 2": ("e", "ValueError(({x},))"), "KeyError arg": ("e", "KeyError({x})"),
    "OSError filename": ("e", "OSError(2, 'No such file', {x})"), "cause arg": ("c", "{x}"), "context arg": ("t", "{x}"),
}


def _js_spy_source() -> tuple[str, list[str]]:
    lines = ["_spy_n = [0]\n\n"]
    for base in JS_SPY_BASES:
        lines.append(f"class _Spy_{base}{'(' + base + ')' if base != 'object' else ''}:\n")
        for d in JS_SPY_DUNDERS:
            if base in ("list",) and d in ("__hash__",):
                continue
            lines.append(f"    def {d}(self, *a):\n        _spy_n[0] = _spy_n[0] + 1\n        return {_JS_SPY_RET.get(d, 'None')}\n\n")
        lines.append("\n")
    lines.append("class _SpyE(ValueError):\n    def __str__(self):\n        _spy_n[0] = _spy_n[0] + 1\n        return 'LIE'\n\n\n")
    lines.append("def _spy_raiser(e):\n    def r():\n        raise e\n    return r\n\n\n")
    lines.append("def _spy_cause(x):\n    e = ValueError('outer')\n    e.__cause__ = ValueError(x)\n    return e\n\n\n")
    lines.append("def _spy_context(x):\n    try:\n        try:\n            raise KeyError((x,))\n        except KeyError:\n"
                 "            raise ValueError('outer')\n    except ValueError as e:\n        return e\n\n\n")
    cells = []
    body = []
    for base, ctor in JS_SPY_BASES.items():
        for pos, (kind, tmpl) in JS_POSITIONS.items():
            if kind == "h" and base == "list":
                continue  # an unhashable spy has no dict-key / set position
            cid = f"{base} @ {pos}"
            x = f"_Spy_{base}{ctor}"
            build = {"v": tmpl.format(x=x), "h": tmpl.format(x=x), "e": tmpl.format(x=x),
                     "c": f"_spy_cause({x})", "t": f"_spy_context({x})"}[kind]
            fn = "lambda: _spy_o" if kind in ("v", "h") else "_spy_raiser(_spy_o)"
            body.append(f"_spy_o = {build}\n_spy_n[0] = 0\n_sj_show0({cid!r}, {fn})\nprint('CALLS\\t' + {cid!r} + '\\t' + str(_spy_n[0]))\n")
            cells.append(cid)
    body.append("_spy_o = _SpyE('m')\n_spy_n[0] = 0\n_sj_show0('own __str__ (Codex r1)', _spy_raiser(_spy_o))\n"
                "print('CALLS\\t' + 'own __str__ (Codex r1)' + '\\t' + str(_spy_n[0]))\n")
    cells.append("own __str__ (Codex r1)")
    return "".join(lines) + "".join(body), cells


def js_position_failures(tmp_path: Path, show: str) -> list[str]:
    src, cells = _js_spy_source()
    prog = tmp_path / "spy.py"
    prog.write_text(_JS_PRELUDE + show + "\n\n" + src, encoding="utf-8")
    env = dict(os.environ, NODE_OPTIONS=(os.environ.get("NODE_OPTIONS", "") + f" --import {J.V8_OBSERVER.as_uri()}").strip())
    r = subprocess.run([_pyths(), "run", str(prog)], capture_output=True, text=True, encoding="utf-8", timeout=300, env=env)
    if r.returncode != 0:
        return [f"the spy program failed (rc {r.returncode}): {(r.stderr or r.stdout)[-600:]}"]
    calls = {}
    observed = set()
    for ln in r.stdout.splitlines():
        parts = ln.split("\t")
        if parts[0] == "CALLS" and len(parts) == 3:
            calls[parts[1]] = int(parts[2])
        elif len(parts) >= 2 and parts[0] in cells:
            observed.add(parts[0])
    bad = [f"{c}: not observed" for c in cells if c not in observed or c not in calls]
    bad += [f"{c}: {n} user call(s)" for c, n in calls.items() if n]
    return bad


def test_the_js_lane_observer_runs_no_user_code_at_any_position(tmp_path):
    """The JS lane's positions axis, live: 0 user calls in every (spy base x position) cell and the own-`__str__`
    exception (Codex r1 B3's JS witness). Round 1's observer (its `str(e)`) is RED on that cell."""
    bad = js_position_failures(tmp_path, J.JS_LANE_SHOW)
    assert bad == [], "\n".join(bad[:30])
    src, cells = _js_spy_source()
    print(f"[js-positions] {len(cells)} cells: 0 user calls")
    a, b = JS_LANE_HOOK_MUTANTS["codex r1 B3: the exception text by str(e)"]
    bad = js_position_failures(tmp_path, J.JS_LANE_SHOW.replace(a, b))
    assert any(x.startswith("own __str__ (Codex r1)") for x in bad), bad


def test_the_v8_recorder_is_fully_covered_by_its_axis(tmp_path):
    """Measured (cloud rules: whole-function V8 block coverage, never filtered): every block of every recorder
    function runs under the hook axis alone (`NODE_V8_COVERAGE`, read back by diffkit's own analyzer)."""
    sys.path.insert(0, str(REPO / "tests" / "differential" / "diffkit"))
    import coverage_gate as COV
    cov = tmp_path / "v8cov"
    cov.mkdir()
    r = subprocess.run(["node", str(V8_HOOK_AXIS), J.V8_OBSERVER.as_uri()], capture_output=True, text=True, encoding="utf-8", timeout=60,
                       env=dict(os.environ, NODE_V8_COVERAGE=str(cov)))
    assert r.returncode == 0, r.stderr[-2000:]
    rep = COV.analyze(cov, [{"script": "tests/sweep_judge/v8_observe.mjs", "function": f} for f in V8_RECORDER_FUNCTIONS],
                      REPO)
    text = COV.render(rep, "## V8 recorder coverage (the hook axis alone)")
    print(text)
    assert all(x["verdict"] == "GREEN" for x in rep), text


BUILTIN_TEXT_CASES = [OSError(), OSError(2, "x"), OSError(2, "x", "f", "g"), FileNotFoundError(2, "x", "f"),
                      SyntaxError("m", ("f.py", 3, 1, "x = 1", 3, 2)), ImportError("m", name="n"), ModuleNotFoundError("m"),
                      UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"), UnicodeEncodeError("ascii", "\xe9", 0, 1, "bad"),
                      UnicodeTranslateError("\xe9", 0, 1, "bad"), ExceptionGroup("eg", [ValueError(1)]),
                      BaseExceptionGroup("b", [KeyboardInterrupt()]), KeyError("k"), KeyError(), StopIteration(5),
                      SystemExit(3), ValueError((1, [2.5], {3: None}, frozenset({b"x"}))), ImportError(), ImportError(1, 2)]


def test_the_builtin_exception_texts_are_observed():
    """The paired GREEN of the text rule (round 2): on exact args / fields every builtin exception's text IS observed,
    equal to CPython's own `str(e)` (each field-reading slot, the args-free ones included: an ExceptionGroup's text
    reads its message and the sub-exception count, never its exceptions)."""
    for e in BUILTIN_TEXT_CASES:
        assert J.observe_exception(e)["str"] == str(e), (type(e), J.observe_exception(e)["str"], str(e))
    # the args-free rule widened to every field class: ExceptionGroup's text would be withheld (RED)
    m = _judge_from(JUDGE_SRC.replace("    if owner not in EXC_TEXT_ARGS_FREE and not _exact(_exc_args(e)):",
                                      "    if not _exact(_exc_args(e)):"))
    assert any(m.observe_exception(e)["str"] != str(e) for e in BUILTIN_TEXT_CASES)


# ---------------------------------------------------------------- R4-3: every way a recorded V8 value leaves the process
RECORD_PATHS = Path(__file__).resolve().with_name("record_paths.mjs")
# the runners that print recorder records: (file, the module-level string constant holding the runner's text)
RECORD_RUNNERS = {
    "glue NaN record": ("tests/pythscribe/test_glue_nan_record.py", "RUNNER"),
    "shim NaN record": ("tests/pythscribe/test_shim_nan_record.py", "RUNNER"),
    "nanprop browser lane": ("tests/pythscribe/data_engine/nanprop_sweep.py", "BROWSER_JS"),
    "W1 Number-wrapper control": ("tests/pythscribe/test_w1_edge_sweep_580.py", "V8_WRAPPER_JS"),
}


def _module_string(rel: str, name: str) -> str:
    """A module-level string constant of a source file, read from its AST (the module is not imported: some need
    packages absent here)."""
    tree = ast.parse((REPO / rel).read_text(encoding="utf-8"))
    for n in tree.body:
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in n.targets):
            return ast.literal_eval(n.value)
    raise AssertionError(f"{rel} defines no string {name}")


def record_path_texts() -> dict:
    """{name: {src, kind}}: the recorder, the W1 runner (its driver text and its CODEC with the recorder embedded, each
    parsed on its own: the CODEC is a string of the driver), and every runner of RECORD_RUNNERS."""
    sys.path.insert(0, str(REPO / "tests" / "pythscribe"))
    try:
        import _w1_runner_js as W
    finally:
        sys.path.pop(0)
    head, rest = W.RUNNER_JS.split("export const CODEC = String.raw`", 1)
    codec, tail = rest.split("\n`;\n", 1)
    texts = {"the recorder (v8_observe.mjs)": {"src": V8_SRC, "kind": "json-free"},
             "the W1 runner driver": {"src": head + 'export const CODEC = "";\n' + tail, "kind": "json-free"},
             "the W1 runner CODEC (+ the embedded recorder)": {"src": codec.replace("/*V8_OBSERVE*/", W.v8_observe_text()),
                                                              "kind": "json-free"}}
    for name, (rel, const) in RECORD_RUNNERS.items():
        src = _module_string(rel, const)
        texts[name] = {"src": src % {"observer": '"./v8_observe.mjs"'} if "%(observer)s" in src else src, "kind": "emits"}
    return texts


def record_path_violations(texts: dict, tmp: Path) -> dict:
    (tmp / "cases.json").write_text(json.dumps(texts), encoding="utf-8")
    r = subprocess.run(["node", "--expose-internals", str(RECORD_PATHS), str(tmp / "cases.json")], capture_output=True,
                       text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def js_lane_print_violations(show: str) -> list[str]:
    """The JS codegen lane's harness print (R4-3): the observation line is written ONLY by the recorder
    (`_sj_out` = `__sweepJudgeEmit`), once in `_sj_emit` and once in `_sj_raise`; the show text names
    neither `json` nor `print` (the runtime's `json.dumps` / `print` run live prototype methods of the program)."""
    tree = ast.parse(show)
    out = [f"`{n.id}` referenced (line {n.lineno})" for n in ast.walk(tree)
           if isinstance(n, ast.Name) and n.id in ("json", "print", "JSON")]
    calls = sorted(fn.name for fn in tree.body if isinstance(fn, ast.FunctionDef) for n in ast.walk(fn)
                   if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_sj_out")
    if calls != ["_sj_emit", "_sj_raise"]:
        out.append(f"the recorder's printer `_sj_out` is called in {calls}, want exactly once in _sj_emit and in _sj_raise")
    if not any(isinstance(n, ast.Assign) and ast.unparse(n) == "_sj_out = __sweepJudgeEmit" for n in tree.body):
        out.append("`_sj_out` is not the module-level alias of __sweepJudgeEmit")
    return out


# planted record-path mutants: (text name, anchor, replacement); each must turn its text RED
RECORD_PATH_MUTANTS = {
    "the recorder writes with JSON.stringify": ("the recorder (v8_observe.mjs)",
        "globalThis.__sweepJudgeObserve = (v) => writeRecord(observe(v));",
        "globalThis.__sweepJudgeObserve = (v) => JSON.stringify(observe(v));"),
    "the recorder reaches JSON through globalThis": ("the recorder (v8_observe.mjs)", "const ReflectApply = Reflect.apply;",
        "const ReflectApply = Reflect.apply;\nconst J0 = globalThis[\"JSON\"];"),
    "the W1 runner prints with JSON.stringify (round 3)": ("the W1 runner driver", "__w1emit(results);",
        "console.log(JSON.stringify(results));"),
    "the W1 runner reads its spec with JSON.parse (round 3)": ("the W1 runner driver",
        "const spec = (await import(pathToFileURL(process.argv[2]).href)).default;",
        "const spec = JSON.parse(readFileSync(process.argv[2], \"utf8\"));"),
    "the W1 CODEC stringifies an encoding": ("the W1 runner CODEC (+ the embedded recorder)",
        "\"w1 runner: unknown arg encoding \" + writeValue(e)", "\"w1 runner: unknown arg encoding \" + JSON.stringify(e)"),
    "the glue runner prints with JSON.stringify (round 3)": ("glue NaN record", "emit(out);",
        "process.stdout.write(JSON.stringify(out));"),
    "the shim runner prints its records with console.log": ("shim NaN record", "emit(out);", "console.log(out);"),
    "the nanprop runner prints with JSON.stringify (round 3)": ("nanprop browser lane", "emit(out);",
        "process.stdout.write(JSON.stringify(out));"),
}


def test_r4_3_a_recorded_value_leaves_only_through_the_recorder(tmp_path):
    """R4-3 (the round-4 brief, item 3): EVERY path by which a recorded V8 value leaves the process goes through the
    recorder's own writer. The recorder and the W1 runner never reference `JSON`; every runner of recorder records
    prints through `emit`; the JS codegen lane's line is written by `__sweepJudgeEmit`. Each planted mutant (round 3's
    form of each path first) is RED."""
    texts = record_path_texts()
    got = record_path_violations(texts, tmp_path)
    assert got == {k: [] for k in texts}, got
    assert js_lane_print_violations(J.JS_LANE_SHOW) == []
    planted = {}
    for name, (text, a, b) in RECORD_PATH_MUTANTS.items():
        assert texts[text]["src"].count(a) == 1, f"{name}: the anchor occurs {texts[text]['src'].count(a)} times"
        planted[name] = {"src": texts[text]["src"].replace(a, b), "kind": texts[text]["kind"]}
    bad = record_path_violations(planted, tmp_path)
    survivors = [k for k, v in bad.items() if not v]
    assert not survivors, f"record-path mutants GREEN: {survivors}"
    r3_show = J.JS_LANE_SHOW.replace("    _sj_out(cid, o)\n", "    print(cid + '\\t' + json.dumps(o))\n")
    assert js_lane_print_violations(r3_show), "round 3's json.dumps print is GREEN"
    assert js_lane_print_violations(J.JS_LANE_SHOW.replace("_sj_out = __sweepJudgeEmit", "_sj_out = print"))
    for k, v in bad.items():
        print(f"[r4-3-kill] {k}: {v[0][:140]}")


# ------------------------------------------------------------------ the judge's command-line scripts, either host
CLI_SCRIPTS = (FLOAT_PATHS, OBSERVER_HOOKS, RECORD_PATHS)
# the guard each script once carried: the entry's "basename" by splitting argv on "/" (a Windows argv has none)
SPLIT_GUARD = 'process.argv[1] && import.meta.url.endsWith(process.argv[1].split("/").pop())'


def _is_main_cells(guard_js: str) -> dict:
    """{cell: the guard's verdict} for (module URL, argv[1], platform) cells of both hosts; `guard_js` is an
    expression over `m` (the module URL), `a` (argv[1]) and `plat` (the platform)."""
    cells = {
        "win: the module, as Python passes it": ("file:///C:/Users/D/r/tests/sweep_judge/js_float_paths.mjs",
                                                 "C:\\Users\\D\\r\\tests\\sweep_judge\\js_float_paths.mjs", "win32"),
        "win: another letter case": ("file:///C:/Users/D/r/tests/sweep_judge/js_float_paths.mjs",
                                     "c:\\users\\d\\r\\tests\\SWEEP_JUDGE\\js_float_paths.mjs", "win32"),
        "win: forward slashes": ("file:///C:/Users/D/r/tests/sweep_judge/js_float_paths.mjs",
                                 "C:/Users/D/r/tests/sweep_judge/js_float_paths.mjs", "win32"),
        "win: a sibling script": ("file:///C:/Users/D/r/tests/sweep_judge/js_float_paths.mjs",
                                  "C:\\Users\\D\\r\\tests\\sweep_judge\\record_paths.mjs", "win32"),
        "win: same name, other drive": ("file:///C:/Users/D/r/tests/sweep_judge/js_float_paths.mjs",
                                        "D:\\Users\\D\\r\\tests\\sweep_judge\\js_float_paths.mjs", "win32"),
        "posix: the module": ("file:///nonexistent/r/js_float_paths.mjs", "/nonexistent/r/js_float_paths.mjs", "linux"),
        "posix: same name, other directory": ("file:///nonexistent/r/js_float_paths.mjs",
                                              "/nonexistent/q/js_float_paths.mjs", "linux"),
        "no argv": ("file:///nonexistent/r/js_float_paths.mjs", "", "linux"),
    }
    code = (f"import {{ isMain }} from {RECORD_PATHS.as_uri()!r};\n"
            "import path from 'node:path';\nimport { fileURLToPath } from 'node:url';\n"
            f"const cells = {json.dumps(cells)};\nconst out = {{}};\n"
            f"for (const [k, [m, a, plat]] of Object.entries(cells)) out[k] = Boolean({guard_js});\n"
            "process.stdout.write(JSON.stringify(out));\n")
    r = subprocess.run(["node", "--expose-internals", "--input-type=module", "-e", code], capture_output=True, text=True, encoding="utf-8",
                       timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


# a modelled host has no file system: spelling only, letter case never folded (on the real host the same file under
# another letter case matches by its file id: `test_is_main_is_file_identity_live`)
IS_MAIN_WANT = {"win: the module, as Python passes it": True, "win: another letter case": False,
                "win: forward slashes": True, "win: a sibling script": False, "win: same name, other drive": False,
                "posix: the module": True, "posix: same name, other directory": False, "no argv": False}


def test_the_cli_scripts_recognize_their_entry_on_either_host():
    """Each of the judge's command-line scripts runs its command only when it is Node's entry, decided by ONE test
    (`isMain`, exported by `record_paths.mjs`) that compares paths of the host Node runs on (Windows: either separator)
    and, on the real host, file identity. A guard that never fires prints nothing and exits 0. Both hosts' cells run
    here; the split-on-"/" guard and a case-folding guard are RED on them."""
    assert _is_main_cells("isMain(m, a, plat)") == IS_MAIN_WANT
    folded = _is_main_cells(  # a win32 arm comparing the resolved spellings case-blind
        "plat === 'win32' ? path.win32.resolve(a).toLowerCase() === fileURLToPath(m, {windows: true}).toLowerCase()"
        " : isMain(m, a, plat)")
    assert folded["win: another letter case"] is True and folded != IS_MAIN_WANT
    old = _is_main_cells(SPLIT_GUARD.replace("process.argv[1]", "a").replace("import.meta.url", "m"))
    assert old["win: the module, as Python passes it"] is False  # the split guard never fires on Windows
    assert old["posix: same name, other directory"] is True      # and fires for a same-named file elsewhere
    for script in CLI_SCRIPTS:
        text = script.read_text(encoding="utf-8")
        assert text.count("if (isMain(import.meta.url)) {") == 1, script.name
        assert script == RECORD_PATHS or 'import { isMain } from "./record_paths.mjs";' in text, script.name
        assert "argv[1].split(" not in text and text.count("import.meta.url") == text.count("isMain(import.meta.url)") + (
            text.count("createRequire(import.meta.url)")), script.name  # no other entry test


def _is_main_live(module: Path, argv1: Path, platform: str | None = None) -> bool:
    plat = json.dumps(platform) if platform else "process.platform"
    code = (f"import {{ isMain }} from {RECORD_PATHS.as_uri()!r};\n"
            f"process.stdout.write(JSON.stringify(isMain({module.as_uri()!r}, {str(argv1)!r}, {plat})));\n")
    r = subprocess.run(["node", "--expose-internals", "--input-type=module", "-e", code], capture_output=True,
                       text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


def test_is_main_is_file_identity_live(tmp_path):
    """On the real host `isMain` asks the file system whether the entry and the module are the same FILE: a hard
    link is; a sibling that differs only in letter case (two files in a case-sensitive directory) is not, whatever
    the host. Skipped cells say why (no case-sensitive directory / no hard links here)."""
    a = tmp_path / "Foo.mjs"
    a.write_text("export const x = 1;\n", encoding="utf-8")
    b = tmp_path / "foo.mjs"
    b.write_text("export const x = 2;\n", encoding="utf-8")
    assert _is_main_live(a, a) is True
    if a.stat().st_ino != b.stat().st_ino:  # a case-sensitive directory: two files
        assert _is_main_live(a, b) is False and _is_main_live(b, a) is False
    try:
        os.link(a, tmp_path / "alias.mjs")
    except OSError as e:
        pytest.skip(f"no hard links here: {e}")
    assert _is_main_live(a, tmp_path / "alias.mjs") is True
    if os.name != "nt":  # a modelled platform has no file system: spelling only, even for the same file
        other = "darwin" if sys.platform != "darwin" else "linux"
        assert _is_main_live(a, a, other) is True and _is_main_live(a, tmp_path / "alias.mjs", other) is False
    code = (f"import {{ fileId }} from {RECORD_PATHS.as_uri()!r};\n"  # FAT reports file id 0 for every file
            "process.stdout.write(JSON.stringify([fileId('x', () => ({ ino: 0n, dev: 7n })),"
            " fileId('x', () => ({ ino: 5n, dev: 7n })), fileId('x', () => { throw new Error('ENOENT'); })]));\n")
    r = subprocess.run(["node", "--expose-internals", "--input-type=module", "-e", code], capture_output=True,
                       text=True, encoding="utf-8", timeout=60)
    assert json.loads(r.stdout) == [None, "7:5", None], (r.stdout, r.stderr[-800:])


def test_a_symlinked_entry_runs_its_command_with_or_without_preserve_symlinks_main(tmp_path):
    """LIVE: each script started through a symlink (Node resolves it; `--preserve-symlinks-main` keeps it in the
    module URL) still writes its JSON result: the entry and the module are compared as files, both sides read the
    same way (an empty stdout is the silent no-op)."""
    js = tmp_path / "e.js"
    js.write_text("function f(x) { return x; }\n", encoding="utf-8")
    cfg = tmp_path / "c.json"
    cfg.write_text(json.dumps({"nonfloat": [], "functions": []}), encoding="utf-8")
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps({"one": {"src": "export function a() {}", "kind": "emits"}}), encoding="utf-8")
    args = {FLOAT_PATHS: [str(js), str(cfg)], OBSERVER_HOOKS: [str(js)], RECORD_PATHS: [str(cases)]}
    links = tmp_path / "links"  # the three side by side (under --preserve-symlinks-main, `./record_paths.mjs`
    links.mkdir()               # resolves next to the link)
    for script in args:
        try:
            os.symlink(script, links / script.name)
        except OSError as e:  # Windows without the symlink privilege
            pytest.skip(f"no symlinks here: {e}")
    for script, rest in args.items():
        link = links / script.name
        for flags in ([], ["--preserve-symlinks-main"]):
            r = subprocess.run(["node", *flags, "--expose-internals", str(link)] + rest, capture_output=True,
                               text=True, encoding="utf-8", timeout=120)
            assert r.returncode == 0 and r.stdout.strip(), (script.name, flags, r.returncode, r.stderr[-800:])
            json.loads(r.stdout)


def test_each_cli_script_runs_its_command_from_any_spelling_of_its_path(tmp_path):
    """LIVE: started by a relative path with `..` segments, each script still recognizes itself and writes its
    JSON result (an empty stdout is the silent no-op)."""
    js = tmp_path / "e.js"
    js.write_text("function f(x) { return x; }\n", encoding="utf-8")
    cfg = tmp_path / "c.json"
    cfg.write_text(json.dumps({"nonfloat": [], "functions": []}), encoding="utf-8")
    cases = tmp_path / "cases.json"
    cases.write_text("[]", encoding="utf-8")
    args = {FLOAT_PATHS: [str(js), str(cfg)], OBSERVER_HOOKS: [str(js)], RECORD_PATHS: [str(cases)]}
    for script, rest in args.items():
        spelled = os.path.join("..", script.parent.name, ".", script.name)  # relative to its own directory
        r = subprocess.run(["node", "--expose-internals", spelled] + rest, capture_output=True, text=True,
                           encoding="utf-8", cwd=script.parent, timeout=120)
        assert r.stdout.strip(), (script.name, r.returncode, r.stderr[-800:])
        json.loads(r.stdout)
