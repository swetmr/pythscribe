"""Drives the generated name-binding sweep (`engine_shadow_sweep.py`): every name the engine lowers x every route that
re-binds it x before / after the first (cached) call x every entry, plus the unshadowed twin of each name, and the
paired control of every route (`SH.ROUTE_CONTROL`: the test-faults switch removing the proof property the route
defeats), the before-import routes in fresh interpreters, and the proof's own unit and inventory tests."""
from __future__ import annotations

import math
import warnings

import pytest

from conftest import gate_import

pd = gate_import("pandas")
pl = gate_import("polars")

import engine_shadow_sweep as SH  # noqa: E402
from m3_common import engine_env, engine_map  # noqa: E402,F401
from pythscribe.data import engine_ops as EO  # noqa: E402

warnings.filterwarnings("ignore")
CASES = SH.all_cases(EO)
_RUNNER = []


def _runner() -> SH.Runner:
    if not _RUNNER:
        _RUNNER.append(SH.Runner(EO))
    return _RUNNER[0]


def test_the_name_set_is_the_operation_tables():
    names = SH.lowered_names(EO)
    assert {"abs", "float", "int", "round", "min", "max", "pow", "math.exp", "math.log",
            "math.isnan", "math.pi"} <= set(names)
    assert "math.fmod" not in names  # refused at compile time on the engine path (the C library's NaN): not lowered
    assert {n for n in names if n.startswith("math.") and n[5:] not in SH.CONSTANTS and n != "math.isnan"} == \
        {r[0] for r in EO.ENGINE_OPS if r[0].startswith("math.")}
    assert len(CASES) == sum(len(SH.routes(n)) for n in names) * len(SH.WHENS) >= 600
    # every route has a paired control, and every route class is generated
    assert set(SH.ROUTE_CONTROL) >= {r for n in names for r in SH.routes(n)} - {
        "module-global", "custom-builtins", "custom-builtins-mutated", "math-global", "from-math-module",
        "from-math-function"} | {"preimport:" + r for n in names for r in SH.preimport_routes(n)}


# a route that mutates `builtins` / `math` can break the library's own compile-cache path while it holds (the sweep
# then judges the authority's verdict only, `Runner.library_breaks`): that fallback is expected there
_PARAMS = [pytest.param(*c, id="/".join(c), marks=[pytest.mark.jit_toolchain_failure_expected]
                        if c[1] in SH.SHARED_ROUTES else []) for c in CASES]


@pytest.mark.parametrize("name,route,when", _PARAMS)
def test_a_rebound_name_is_never_lowered(engine_env, allow_fallback, name, route, when):
    res = _runner().run_case(name, route, when)
    bad = {e: c for e, c in res["cells"].items() if c[0] == "defect"}
    assert not bad, bad
    assert res["cells"], "no cell ran"


@pytest.mark.parametrize("name", SH.lowered_names(EO))
def test_the_unshadowed_twin_runs_compiled_and_equal(engine_env, allow_fallback, name):
    t = _runner().run_twin(name)
    assert t["crossings"] >= 1 and not t["bad"], t


# each route's paired control: names that exist on the route's replacement side (a `cmath` alias has `exp`, `log`,
# `sqrt`, `sin`, `cos`, `pi`, ...), so the fault, not a missing attribute, decides
CONTROL_NAMES = {
    "builtins-attr": ["round", "min", "pow"], "builtins-attr-thread": ["round", "max"],
    "builtins-deleted": ["round", "abs"], "builtins-alias": ["round", "min"],
    "math-attr": ["math.exp", "math.log"], "math-attr-thread": ["math.exp", "math.sqrt"],
    "math-attr-deleted": ["math.exp", "math.pi"], "math-reload": ["math.exp", "math.log"],
    "math-alias-module": ["math.exp", "math.sqrt"], "math-standin-other": ["math.exp", "math.floor"],
    "math-getattr": ["math.exp", "math.pi"], "math-class-thread": ["math.exp", "math.pi"],
    "math-const-value": ["math.pi", "math.e"],
}


@pytest.mark.parametrize("route", sorted(CONTROL_NAMES))
def test_control_each_route_goes_red_without_its_proof_property(engine_env, allow_fallback, monkeypatch, route):
    """The paired control of each route: under the switch that removes the property the route defeats
    (`SH.ROUTE_CONTROL`), every control name's case turns into defects (a computed value, or an admission)."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", SH.ROUTE_CONTROL[route])
    run = SH.Runner(EO)
    red = set()
    for n in CONTROL_NAMES[route]:
        res = run.run_case(n, route, "after")
        red |= {n for e, c in res["cells"].items() if c[0] == "defect"}
    assert red == set(CONTROL_NAMES[route]), (route, red)


PRE_CASES = SH.preimport_cases(EO)


@pytest.mark.parametrize("name,route", [pytest.param(*c, id="/".join(c)) for c in PRE_CASES])
def test_a_binding_changed_before_import_is_never_lowered(engine_env, allow_fallback, name, route):
    """The before-import routes, each in a fresh interpreter (the libraries imported, then the mutation, then
    pythscribe): nothing was captured, so the binding must prove itself at the batch."""
    res = SH.run_preimport(name, route)
    bad = {e: c for e, c in res["cells"].items() if c[0] == "defect"}
    assert not bad, bad
    assert res["cells"]["authority"][0] in ("equal", "library-breaks")


@pytest.mark.parametrize("route,names", [("builtins-attr", ["round"]), ("builtins-deleted", ["round"]),
                                         ("math-attr", ["math.exp"]), ("math-attr-deleted", ["math.exp"]),
                                         ("math-const-value", ["math.pi"])])
def test_control_before_import_goes_red_without_its_proof_property(engine_env, allow_fallback, route, names):
    fault = SH.ROUTE_CONTROL["preimport:" + route]
    for n in names:
        res = SH.run_preimport(n, route, fault)
        assert any(c[0] == "defect" for c in res["cells"].values()), (fault, n, res)


# ---- the proof itself (`pythscribe/_binding_proof.py`): unit tests on handed bindings, no engine
def _bp():
    from pythscribe import _binding_proof as BP

    return BP


def test_the_proof_reads_the_interpreter_not_a_capture(monkeypatch):
    """Every lowered builtin and `math` function proves itself from C; a Python function, another C function under
    the name, a function of another C module (`cmath`) and a stand-in module do not, whenever they were installed;
    the obligation of a deleted builtin is read from the C method table, so deleting it cannot remove it."""
    import builtins
    import cmath
    import types

    BP = _bp()
    assert BP.C.error is None
    for n in ("abs", "round", "min", "max", "pow", "len", "sum", "sorted", "divmod", "isinstance", "ord", "format",
              "repr", "print"):
        assert BP._function_problem(getattr(builtins, n), BP.BUILTINS_DEF, n) is None, n
    for n, v in vars(math).items():
        if type(v) is types.BuiltinFunctionType:
            assert BP._function_problem(v, BP.MATH_DEF, n) is None, n
    for n, sym in BP.SETBUILTIN_SYMBOLS.items():
        assert BP._object_problem(n, getattr(builtins, n)) is None, n
    assert BP._object_problem("ValueError", ValueError) is None and BP._object_problem("ValueError", TypeError)
    assert BP.prove_function(len, ("abs",), ())[5] and BP.TYPE is type
    assert "not a builtin C function" in BP._function_problem(lambda x: x, BP.BUILTINS_DEF, "round")
    assert "`max`, not `round`" in BP._function_problem(builtins.max, BP.BUILTINS_DEF, "round")
    assert "definition `cmath`" in BP._function_problem(cmath.exp, BP.MATH_DEF, "exp")
    monkeypatch.setattr(cmath, "__name__", "math")  # the writable name changes nothing: the C definition decides
    assert "definition `cmath`" in BP._function_problem(cmath.exp, BP.MATH_DEF, "exp")
    assert "definition `cmath`" in BP._module_problem(cmath)
    import operator

    # a C function of the right NAME in another C module: `pow = math.pow` (`math.pow(0.0, -1.0)` raises ValueError,
    # the builtin ZeroDivisionError), `abs = operator.abs`
    assert "definition `math`" in BP._function_problem(math.pow, BP.BUILTINS_DEF, "pow")
    assert "definition `_operator`" in BP._function_problem(operator.abs, BP.BUILTINS_DEF, "abs")
    stand = types.ModuleType("math")
    stand.__dict__.update(vars(math))
    assert "no C module definition" in BP._module_problem(stand)
    assert "`sin`, not `exp`" in BP._function_problem(math.sin, BP.MATH_DEF, "exp")
    monkeypatch.delattr(builtins, "round")
    assert BP.obligation("round") == "function"  # from the C method table, not the namespace
    assert BP.obligation("ValueError") == "object" and BP.obligation("xyz") is None and BP.obligation("math") == "math"


def test_the_verdict_on_each_binding_kind(monkeypatch):
    """`prove` branch by branch on namespaces handed to it: a deleted builtin; a lowered non-builtin (`reduce`)
    unbound / bound to `functools.reduce` / to another function; `Array` bound / unbound; a missing / replaced /
    re-valued `math` attribute; `math` bound to a module whose class was changed; namespaces that are dict
    subclasses."""
    import builtins
    import functools
    import types

    BP = _bp()
    b = dict(vars(builtins))
    ok = BP.prove({"math": math}, b, ("abs", "math", "reduce"), ("exp", "pi"))
    assert "`reduce` is bound neither" in ok[3]
    assert BP.prove({"math": math, "reduce": functools.reduce}, b, ("abs", "math", "reduce"), ("exp", "pi"))[3] is None
    assert "rebinds `reduce`" in BP.prove({"reduce": max}, b, ("reduce",), ())[3]
    assert "`Array`" in BP.prove({"Array": list}, b, ("Array",), ())[3]
    assert BP.prove({}, b, ("Array",), ())[3] is None
    nb = dict(b)
    del nb["abs"]
    assert "NameError" in BP.prove({}, nb, ("abs",), ())[3]
    m = types.ModuleType("math")
    assert "no C module definition" in BP.prove({"math": m}, b, ("math",), ("exp",))[3]
    monkeypatch.delattr(math, "exp")
    assert "missing from the math module" in BP.prove({"math": math}, b, ("math",), ("exp",))[3]
    monkeypatch.undo()
    monkeypatch.setattr(math, "pi", 3.0)
    assert "not the one the WASM kernel embeds" in BP.prove({"math": math}, b, ("math",), ("pi",))[3]
    monkeypatch.setattr(math, "pi", 3)
    assert "a `int`, not a float" in BP.prove({"math": math}, b, ("math",), ("pi",))[3]
    monkeypatch.undo()

    class Changed(types.ModuleType):
        pass

    monkeypatch.setattr(math, "__class__", Changed)
    st = BP.prove({"math": math}, b, ("math",), ("exp",))
    assert "not the module type" in st[3] and st[1] == ((math, Changed),)
    monkeypatch.undo()
    assert BP.stale(({"math": math}, b) + st)  # the class changed back: the next call re-proves
    good = BP.prove({"math": math}, b, ("math",), ("exp",))
    assert good[3] is None and not BP.stale(({"math": math}, b) + good)

    class D(dict):
        pass

    assert "not a dict" in BP.prove(D(), b, ("abs",), ())[3]
    assert "not a dict" in BP.prove({}, D(b), ("abs",), ())[3]


def test_the_inventory_is_cpythons_symbol_table():
    """The obligation names are the globals CPython's symbol table says the def reads, in every scope a call runs
    (a lambda, a generator expression, an inlined comprehension, a nested def), never an annotation (not evaluated
    on a call), a parameter, a local or a name the interpreter does not provide; `Array` counts anywhere."""
    from pythscribe import decorators as D

    inv = D.kernel_inventory
    assert inv("def k(x):\n    return (lambda y: round(y))(x)\n") == (("round",), ())
    assert inv("def k(xs):\n    return sum(abs(v) for v in xs)\n") == (("abs", "sum"), ())
    assert inv("def k(xs):\n    return [min(v, 1) for v in xs]\n") == (("min",), ())
    assert inv("def k(x):\n    def h(y):\n        return max(y, 0)\n    return h(x)\n") == (("max",), ())
    assert inv("def k(x):\n    class C:\n        y = round(x)\n    return C.y\n") == (("round",), ())
    assert inv("def k(x: float) -> float:\n    return x + 1.0\n") == ((), ())
    assert inv("def k(x: (lambda: round)) -> float:\n    return x\n") == ((), ())  # a function in an annotation
    assert inv("def k(x, round):\n    abs = 2\n    return round(x) + abs + helper(x) + K\n") == ((), ())
    assert inv("import math\ndef k(x):\n    return math.exp(x) + math.pi\n") == (("math",), ("exp", "pi"))
    assert inv("def k(x):\n    math = x\n    return math.exp\n") == ((), ())
    assert inv("def k(x: Array[float, 1]) -> float:\n    return 0.0\n") == (("Array",), ())
    assert inv("def k(x):\n    raise ValueError(x)\n") == (("ValueError",), ())
    assert inv("def k(xs):\n    return reduce(f, xs, 0)\n") == (("reduce",), ())


def test_a_kernel_whose_source_cannot_be_read_is_refused():
    """The verdict without a handed inventory reads the kernel's source; when it cannot (a function made by `exec`),
    the bindings cannot be inventoried and the verdict refuses (never "no problem")."""
    from pythscribe import decorators as D

    ns: dict = {}
    exec("def k(x):\n    return round(x)\n", ns)  # noqa: S102 -- a sourceless function
    v = D.module_shadow_problem(ns["k"])
    assert v is not None and "cannot be read" in v, v


def test_every_builtin_obligation_proves_and_refuses(tmp_path):
    """The inventory, generated from C (the builtins definition's method table, the SETBUILTIN table, every
    exception class the interpreter exports), x {unshadowed, rebound to an object, aliased to itself}: the verdict
    admits the interpreter's own object and refuses any other, for EVERY name (no hand list of lowered names)."""
    import builtins
    import importlib.util

    BP = _bp()
    names = sorted(BP.C.builtin_functions | set(BP.SETBUILTIN_SYMBOLS) |
                   {n for n in dir(builtins) if BP.obligation(n) == "object"})
    assert len(names) > 120 and {"round", "float", "ValueError", "ZeroDivisionError", "range"} <= set(names)
    for i, n in enumerate(names):
        for variant, line in (("plain", ""), ("rebound", f"{n} = object()\n"),
                              ("self-alias", f"import builtins as _b\n{n} = _b.{n}\n")):
            p = tmp_path / f"inv_{i}_{variant}.py"
            p.write_text(f"{line}\n\ndef k(x):\n    return {n}\n", encoding="utf-8")
            spec = importlib.util.spec_from_file_location(p.stem, p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            from pythscribe import decorators as D

            v = D.module_shadow_problem(mod.k)
            if variant == "rebound":
                assert v is not None and f"`{n}`" in v, (n, v)
            else:
                assert v is None, (n, variant, v)


def test_the_constant_bits_are_the_emitters_and_a_clean_interpreters(engine_env):
    """`CONSTANT_BITS` binds to what ships: a clean interpreter's `math` constants (`-I`, nothing imported) and the
    engine kernel's embedded value of each lowered constant (`return math.<c>` compiled and run)."""
    import struct
    import subprocess
    import sys

    BP = _bp()
    out = subprocess.run([sys.executable, "-I", "-c", "import math, struct; print([struct.unpack('<Q', "
                          "struct.pack('<d', getattr(math, c)))[0] for c in ('pi', 'e', 'tau', 'inf', 'nan')])"],
                         capture_output=True, text=True, check=True).stdout
    assert eval(out) == [BP.CONSTANT_BITS[c] for c in ("pi", "e", "tau", "inf", "nan")]  # noqa: S307
    from pythscribe import wasm

    strict = wasm(fallback="raise")
    for c in SH.CONSTANTS:
        mod = SH.Runner(EO).load(f"import math\n\n\ndef k(x: float) -> float:\n    return x * 0.0 + math.{c}\n")
        got = engine_map(pd.Series([1.0]), mod.k, engine=strict).iloc[0]
        assert struct.unpack("<Q", struct.pack("<d", got))[0] == BP.CONSTANT_BITS[c], c


def test_the_setbuiltin_table_is_a_clean_interpreters():
    """`SETBUILTIN_SYMBOLS` (ported from `_PyBuiltin_Init`) names every builtin object of a clean interpreter that is
    neither a function of the method table nor an exception class nor added outside `_PyBuiltin_Init`."""
    import subprocess
    import sys

    BP = _bp()
    out = subprocess.run([sys.executable, "-I", "-S", "-c", "import builtins, types; print(sorted(n for n, v in "
                          "vars(builtins).items() if not n.startswith('__') and type(v) is not "
                          "types.BuiltinFunctionType and not (isinstance(v, type) and issubclass(v, BaseException))"
                          " and v not in (None, True, False)))"], capture_output=True, text=True, check=True).stdout
    assert set(eval(out)) - {"open"} == set(BP.SETBUILTIN_SYMBOLS), set(eval(out)) ^ set(BP.SETBUILTIN_SYMBOLS)  # noqa


# ---- the exception replays' divergence arms (CPython does not raise the kernel's class: never a value)
def test_a_replay_that_does_not_reproduce_the_class_is_a_divergence(tmp_path):
    import struct
    import sys

    from pythscribe.data import engine as E

    src = "def ok(x):\n    return x\n\n\ndef te(x):\n    raise TypeError('t')\n\n\ndef rok(row):\n    return 1\n\n\n" \
          "def rte(row):\n    raise TypeError('t')\n"
    (tmp_path / "replay_mod.py").write_text(src, encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    import replay_mod as m

    for fn in (m.ok, m.te):  # `udf.scalar`: CPython returns, or raises another class
        with E._Run(E.udf_for(fn), "udf.scalar") as run:  # (the body runs only inside an open call)
            e = E._replay_scalar(E.udf_for(fn), ValueError(), 1.5, ())
        assert run.diagnostic == 1
        assert type(e).__name__ == "WasmInternalError" and "divergence" in str(e), e
    df = pd.DataFrame({"a": [1]})
    for fn in (m.rok, m.rte):  # K2: pandas' own run of the row returns, or raises another class
        with E._Run(E.udf_for(fn), "engine.apply.rows") as run:
            assert E._rerun_row(E.udf_for(fn), df, (), {}, [])(0, ValueError) is None
        assert run.diagnostic >= 1
    col = E.NormalizedColumn("x", E.L.FLOAT64, E.L.AS_NONE, 1, 0, struct.pack("<d", 1.5), None)
    for fn in (m.ok, m.te):  # K1: the raw function on the row's value
        with E._Run(E.udf_for(fn), "udf.series") as run:
            assert E._rerun(fn, col)(0, ValueError) is None
        assert run.diagnostic == 1


def test_the_authority_runs_on_its_own_builtins(engine_env, tmp_path):
    """The proof, the inventory and the per-call reader never resolve a name through the program's builtins: with
    `type`, `isinstance`, `sorted`, `any`, `compile`, `getattr`, `object` and `dict` replaced by lying stand-ins (in a
    fresh interpreter, after the kernels' module is loaded), a replaced `round`, a changed `math.__class__` and a
    replaced `math.exp` are still refused, and a clean kernel still admitted."""
    import subprocess
    import sys
    from pathlib import Path

    (tmp_path / "km_own.py").write_text(
        "import math\nfrom pythscribe import wasm\n\n\ndef k_round(x: float) -> int:\n    return round(x)\n\n\n"
        "def k_exp(x: float) -> float:\n    return math.exp(x)\n\n\n"
        "@wasm\ndef w_exp(x: float) -> float:\n    return math.exp(x)\n", encoding="utf-8")
    driver = r'''
import builtins, math, sys, types
sys.path.insert(0, sys.argv[1])
import km_own
from pythscribe import decorators as D
inv_r = D.kernel_inventory("def k_round(x: float) -> int:\n    return round(x)\n")
inv_e = D.kernel_inventory("import math\ndef k_exp(x: float) -> float:\n    return math.exp(x)\n")
snap_e = D.prove_bindings(km_own.k_exp, inv_e)
real_type = type
class Changed(types.ModuleType):
    def __getattribute__(self, n):
        return (lambda x: 5.0) if n == "exp" else super().__getattribute__(n)
# the scalar `@wasm` wrapper's inline reader: compiled and cached, then `type` lies and `math`'s class changes
w_first = km_own.w_exp(1.5)
class LieType(type):  # a real type (so `isinstance(x, type)` keeps working) whose one-argument call lies
    def __new__(mcs, *a):
        if len(a) == 1:
            return types.ModuleType if real_type(a[0]) is Changed else real_type(a[0])
        return real_type(*a)
builtins.type = LieType
math.__class__ = Changed
w_after = km_own.w_exp(1.5)
math.__class__ = types.ModuleType
builtins.type = real_type
lies = dict(type=lambda o, *a: types.ModuleType if real_type(o) is Changed else real_type(o, *a),
            isinstance=lambda o, t: True, sorted=lambda it, **k: [], any=lambda it: False,
            compile=lambda *a, **k: compile("pass", "<lie>", "exec", 0x400), getattr=lambda o, n, *d: None,
            object=real_type("O", (), {}), dict=real_type("FakeDict", (dict,), {}))
saved = {n: getattr(builtins, n) for n in lies}
for n, v in lies.items():
    setattr(builtins, n, v)
km_own.round = lambda x: 7
out = [D.prove_bindings(km_own.k_round, inv_r)[5] is not None]
del km_own.round
out.append(D.prove_bindings(km_own.k_round, inv_r)[5] is None)
math.__class__ = Changed
out.append(D._bp.stale(snap_e))
out.append(D.prove_bindings(km_own.k_exp, inv_e)[5] is not None)
math.__class__ = types.ModuleType
math.exp, old = (lambda x: 5.0), math.exp
out.append(D.prove_bindings(km_own.k_exp, inv_e)[5] is not None)
math.exp = old
out.append(D.kernel_inventory("def k_round(x: float) -> int:\n    return round(x)\n") == inv_r)
out.append((km_own.w_exp.__pythscribe__.mode, w_after) == ("server", 5.0) and w_first != 5.0)
for n, v in saved.items():
    setattr(builtins, n, v)
print(out)
'''
    p = subprocess.run([sys.executable, "-c", driver, str(tmp_path)], capture_output=True, text=True,
                       env=__import__("os").environ | dict(PYTHONPATH=str(Path(__file__).resolve().parents[3])))
    assert p.stdout.strip().splitlines()[-1:] == ["[True, True, True, True, True, True, True]"], \
        (p.stdout, p.stderr[-3000:])


@pytest.mark.parametrize("stand_in", ["python-module", "another-c-module", "not-a-module"])
def test_an_unauthenticated_interpreter_refuses_every_lowered_binding(stand_in):
    """When the builtins module cannot be authenticated from C (`sys.modules['builtins']` replaced by a Python module
    or by another C module when the authority is loaded), nothing can be proven: every kernel that lowers a binding is
    refused with the reason, and a kernel that lowers none needs no proof. (A fresh copy of the module is loaded
    under the stand-in; the process's own is untouched.)"""
    import importlib.util
    import sys
    import types

    import pythscribe

    real = sys.modules["builtins"]
    path = pythscribe.__path__[0] + "/_binding_proof.py"
    spec = importlib.util.spec_from_file_location("pythscribe._bp_fresh", path)
    fresh = importlib.util.module_from_spec(spec)
    sys.modules["builtins"] = {"python-module": types.ModuleType("builtins"), "another-c-module": math,
                               "not-a-module": types.SimpleNamespace()}[stand_in]
    try:
        spec.loader.exec_module(fresh)
    finally:
        sys.modules["builtins"] = real

    def k(x):
        return round(x)

    assert fresh.C.error is not None and "builtins" in fresh.C.error, fresh.C.error
    assert fresh.obligation("round") == "unknown" and fresh.obligation("math") == "math"
    snap = fresh.prove_function(k, ("round",), ())
    assert "cannot be read" in snap[5] and snap[2:5] == ((), (), ()), snap
    assert "cannot be read" in fresh.prove({}, {}, ("round",), ())[3]
