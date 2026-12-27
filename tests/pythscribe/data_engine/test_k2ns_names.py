"""K2NS (codex r2 on A4-R): the engine-synthesised identifiers vs user bindings, on the SHIPPED path (the release
pyths, wasmtime, pandas) against the live oracle (`df.apply(f, axis=1)` / `s.map(f)`, CPython).

The class: `engine::specialise` synthesised the K2 field variables (`__pyths_f<i>`), the hidden kind parameters
(`__pyths_k`, `__pyths_k<i>`) and the engine helpers (`__pyths_<helper>_<T>`) in the user namespace, so a user BODY
binding of that spelling rebound them (codex's witness: `df.apply(r_assign, engine=wasm)` gave 200 where CPython gives
107) and an unbound helper-spelled call resolved to a helper (a value where CPython raises NameError). The root fix
(`engine::engine_name`) moves every synthesised identifier into `$pyths_` (unspellable). The in-crate twins and the
byte-identity control are `crates/pyths_codegen_wasm/src/engine_name_controls.rs`.

* SPOTs: every binding form the engine admits equals the oracle.
* Loud forms: a binding form the engine does not admit (walrus, comprehension, `except ... as`, `with ... as`, a
  nested `def`, `global`) and an unbound helper-spelled call are REFUSED (never a silent value).
* Paired controls, ONE PER CLASS (codex r1 SF-2): the test-faults compiler mutants `engine_<class>_names_in_user_ns`
  (`engine::NameClass::fault`; the pre-fix spelling of the field variables / the kind parameters / the helpers) each
  turn every SPOT of their own class RED (a wrong value or a refusal); the helper mutant also lets the unbound call
  compile. RED / GREEN is judged by the suite's ONE equivalence rule (`m4_frames.same_series`: value, per-element
  type, dtype, index, NaN / None / pd.NA aware), and the same comparator first reports every FIXED SPOT GREEN (codex
  r1 SF-1: plain `.tolist()` equality called `[12.0, nan]` RED with no mutant, a vacuous control).
"""
from __future__ import annotations

import warnings

import pytest

from conftest import gate_import

pd = gate_import("pandas")

import k2ns_kernels as K  # noqa: E402
from m3_common import engine_apply_rows, engine_map, assert_same_series, compiler_fault, engine_env  # noqa: E402,F401
from m4_frames import same_series  # noqa: E402
from pythscribe import wasm  # noqa: E402
from pythscribe.decorators import WasmEngineRefusal  # noqa: E402

warnings.filterwarnings("ignore", category=RuntimeWarning)


def ROWS():
    return pd.DataFrame({"a": [7, 3], "b": [1, 2]})


def SLOT_ROWS():
    return pd.DataFrame({"x": pd.Series([7, None, 3], dtype=object)})


def SLOT_ELEMS():
    return pd.Series([7, None, 3], dtype=object)


def ELEMS():
    return pd.Series([7, -1])


# (kernel, input factory, apply kind, the class of the synthesised name its user binding collides with)
SPOTS = [
    (K.r_assign, ROWS, "row", "field"),
    (K.r_assign_second, ROWS, "row", "field"),
    (K.r_augassign, ROWS, "row", "field"),
    (K.r_annassign, ROWS, "row", "field"),
    (K.r_for_target, ROWS, "row", "field"),
    (K.r_while_rebind, ROWS, "row", "field"),
    (K.r_branch, ROWS, "row", "field"),
    (K.r_alias_named, ROWS, "row", "field"),
    (K.r_kind_slot, SLOT_ROWS, "row", "kind"),
    (K.e_kind, SLOT_ELEMS, "elem", "kind"),
    (K.r_helper_local, SLOT_ROWS, "row", "helper"),
    (K.e_helper_local, SLOT_ELEMS, "elem", "helper"),
    (K.e_none_ret_local, ELEMS, "elem", "helper"),
]

# the per-class compiler mutants (`engine::NameClass::fault`)
CLASS_FAULTS = {"field": "engine_field_names_in_user_ns", "kind": "engine_kind_names_in_user_ns",
                "helper": "engine_helper_names_in_user_ns"}

# the binding forms the engine does not admit: refused either way (the namespace move must keep them loud)
LOUD = [K.r_walrus, K.r_comprehension, K.r_except_target, K.r_with_target, K.r_nested_def, K.r_global]

UNBOUND = [(K.r_helper_call, ROWS, "row"), (K.e_helper_call, ELEMS, "elem")]


STRICT = wasm(fallback="raise")  # E3: the compiled path or its refusal, never the default CPython fallback


def engine_apply(f, make, kind):
    data = make()
    return engine_apply_rows(data, f, engine=STRICT) if kind == "row" else engine_map(data, f, engine=STRICT)


def oracle_apply(f, make, kind):
    data = make()
    return data.apply(f, axis=1) if kind == "row" else data.map(f)


@pytest.mark.parametrize("f,make,kind,cls", SPOTS, ids=[s[0].__name__ for s in SPOTS])
def test_every_admitted_binding_form_equals_cpython(engine_env, f, make, kind, cls):
    assert_same_series(engine_apply(f, make, kind), oracle_apply(f, make, kind))


def test_codex_r2_witness_value(engine_env):
    """The pinned value of codex's witness (CPython 107 / 103; the pre-fix engine gave 200 / 200)."""
    assert engine_apply(K.r_assign, ROWS, "row").tolist() == [107, 103]


@pytest.mark.parametrize("f", LOUD, ids=[f.__name__ for f in LOUD])
def test_an_unadmitted_binding_form_is_refused_never_a_value(engine_env, f):
    with pytest.raises(WasmEngineRefusal):
        engine_apply_rows(ROWS(), f, engine=STRICT)


@pytest.mark.parametrize("f,make,kind", UNBOUND, ids=[u[0].__name__ for u in UNBOUND])
def test_an_unbound_helper_spelled_call_is_refused(engine_env, f, make, kind):
    with pytest.raises(NameError):
        oracle_apply(f, make, kind)
    with pytest.raises(WasmEngineRefusal):
        engine_apply(f, make, kind)


# ------------------------------------------------------------------------------------------ the paired controls
def _difference(f, make, kind):
    """None when the engine's result equals the oracle's by the suite's ONE equivalence rule (`same_series`: NaN ==
    NaN, None / pd.NA by identity, per-element type, dtype, index); otherwise what differs (a refusal included)."""
    try:
        got = engine_apply(f, make, kind)
    except WasmEngineRefusal as e:
        return f"refused [{e.reason}]"
    return same_series(got, oracle_apply(f, make, kind))


def test_the_control_comparator_reports_every_fixed_spot_green(engine_env):
    """The premise of the mutant controls below: with NO mutant, the comparator they use calls every SPOT green
    (incl. `e_none_ret_local`, whose result holds a NaN)."""
    red = {f.__name__: why for f, make, kind, _ in SPOTS if (why := _difference(f, make, kind)) is not None}
    assert red == {}, f"the comparator calls these FIXED SPOTs red (a vacuous control): {red}"


@pytest.mark.parametrize("cls", sorted(CLASS_FAULTS))
def test_each_class_mutant_turns_every_spot_of_its_class_red(compiler_fault, cls):
    compiler_fault(CLASS_FAULTS[cls])
    mine = [s for s in SPOTS if s[3] == cls]
    assert mine, f"the {cls} class has no SPOT of its own"
    green = [f.__name__ for f, make, kind, _ in mine if _difference(f, make, kind) is None]
    assert green == [], f"the {cls} mutant left these SPOTs green (vacuous witnesses): {green}"
    if cls == "helper":
        refused = []
        for f, make, kind in UNBOUND:
            try:
                engine_apply(f, make, kind)
            except WasmEngineRefusal:
                refused.append(f.__name__)
        assert refused == [], f"the helper mutant must let the unbound helper call compile: {refused}"
