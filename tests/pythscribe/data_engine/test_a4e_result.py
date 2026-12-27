"""A.4 A4-E: the `utf8` result column (V-A4-12, R-A4-24), the per-row memory bound (V-A4-13, R-A4-25), the G-A1 shadow
arm on every lane (V-A4-16, R-A4-75) and the V-X1 cross-host row (V-A4-23, strict-xfail naming spine M5b).

V-A4-12 PBT: generated frames (dtype in {pandas `str`, `object`, `string[python]`}, a missing mix, non-ASCII values,
forced chunk sizes 1..7) x entry in {`Series.map`, `DataFrame.apply(axis=1)`, polars `map_elements` /
`map_batches(wasm(f))`}: values, dtype and the object at every missing / skipped position equal the oracle.
"""
from __future__ import annotations

import math
import random

import pytest

import a4e_kernels as K
from m3_common import engine_apply_rows, engine_map, assert_same_series, compiler_fault, engine_env  # noqa: F401 -- fixtures

pd = pytest.importorskip("pandas")

ALPHABET = ["a", "b", " ", "-", "é", "ñ", "𝔸", "　", "﻿", "0", "x"]


def _values(rng: random.Random, n: int) -> list:
    out = []
    for _ in range(n):
        r = rng.random()
        if r < 0.2:
            out.append(None)
        elif r < 0.3:
            out.append("")
        else:
            out.append("".join(rng.choice(ALPHABET) for _ in range(rng.randint(1, 6))))
    return out


def _series(dtype: str, vals: list):
    miss = {"str": math.nan, "object": None, "string": pd.NA}[dtype]
    return pd.Series([miss if v is None else v for v in vals],
                     dtype={"str": "str", "object": object, "string": "string[python]"}[dtype])


EXAMPLES = 40


@pytest.mark.parametrize("dtype", ["str", "object", "string"])
def test_v_a4_12_pbt_series_map_and_apply(engine_env, monkeypatch, dtype):
    from pythscribe import wasm

    rng = random.Random(20261030 + {"str": 1, "object": 2, "string": 3}[dtype])  # replayable: never `hash(str)`
    checked = with_missing = 0
    for ex in range(EXAMPLES):
        vals = _values(rng, rng.randint(1, 12))
        if all(v is None for v in vals):
            vals[0] = "a"  # an all-None object column observes no element type (D-8 refuses it, loudly)
        monkeypatch.setenv("PYTHSCRIBE_ENGINE_CHUNK_ROWS", str(rng.randint(1, 7)))
        s = _series(dtype, vals)
        na = rng.choice([None, "ignore"])
        for f in (K.tag2, K.mask_s, K.none_always):
            want = s.map(f, na_action=na, sep="-") if f is K.tag2 else s.map(f, na_action=na)
            got = (s.map(f, engine=wasm, na_action=na, sep="-") if f is K.tag2
                   else s.map(f, engine=wasm, na_action=na))
            assert_same_series(got, want)
            checked += 1
        df = pd.DataFrame({"phone": s})
        assert_same_series(engine_apply_rows(df, K.mask_row_s, engine=wasm), df.apply(K.mask_row_s, axis=1))
        with_missing += any(v is None for v in vals)
    assert checked == 3 * EXAMPLES and with_missing >= EXAMPLES // 4  # non-vacuous: missing rows were drawn


def test_v_a4_12_pbt_polars(engine_env, monkeypatch):
    pl = pytest.importorskip("polars")
    from pythscribe import wasm

    rng = random.Random(7)
    for _ in range(EXAMPLES):
        vals = _values(rng, rng.randint(1, 12))
        monkeypatch.setenv("PYTHSCRIBE_ENGINE_CHUNK_ROWS", str(rng.randint(1, 7)))
        s = pl.Series("v", vals, dtype=pl.String)
        for f in (K.mask_s, K.none_always):
            want = s.map_elements(f, return_dtype=pl.String)
            got = s.to_frame().select(pl.col("v").map_batches(wasm(f), return_dtype=pl.String)).to_series()
            assert got.dtype == want.dtype == pl.String and got.to_list() == want.to_list()


def test_v_a4_12_polars_all_null_is_typed_string(engine_env):
    pl = pytest.importorskip("polars")
    from pythscribe import wasm

    got = wasm(K.none_always)(pl.Series("v", ["a", "b"], dtype=pl.String))
    assert got.dtype == pl.String and got.to_list() == [None, None]


# ---- V-A4-12 paired controls --------------------------------------------------------------------------------------
def test_control_always_fast_path_is_red_on_dtype(engine_env, monkeypatch):
    from pythscribe import wasm

    s = pd.Series(["a", "b"], dtype=object)
    want = s.map(K.none_always)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "always_fast_path")
    got = engine_map(s, K.none_always, engine=wasm)
    assert got.dtype != want.dtype, (got.dtype, want.dtype)


def test_control_generic_none_is_red_under_na_action_ignore(engine_env, monkeypatch):
    from pythscribe import wasm

    s = pd.Series(["ab", math.nan], dtype="str")
    want = s.map(K.mask_s, na_action="ignore")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "generic_none")
    got = s.map(K.mask_s, engine=wasm, na_action="ignore")
    assert got.tolist()[1] is None or got.dtype != want.dtype or type(got.tolist()[1]) is not type(want.tolist()[1])
    # the skipped row keeps its OWN object in the oracle (nan); the mutant writes None
    assert [type(x) for x in got.astype(object).tolist()] != [type(x) for x in want.astype(object).tolist()] \
        or got.dtype != want.dtype


def test_control_offset_unrebased_is_red_at_chunk_2(engine_env, monkeypatch):
    from pythscribe import wasm

    s = pd.Series(["ab", "cd", "ef"], dtype=object)
    monkeypatch.setenv("PYTHSCRIBE_ENGINE_CHUNK_ROWS", "2")
    assert engine_map(s, K.tag2, engine=wasm, sep="-").tolist() == s.map(K.tag2, sep="-").tolist()  # positive twin
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "utf8_offset_unrebased")
    try:
        got = engine_map(s, K.tag2, engine=wasm, sep="-").tolist()
    except Exception as e:  # noqa: BLE001 -- the concatenation's own span check refusing is RED too
        got = repr(e)
    assert got != s.map(K.tag2, sep="-").tolist(), got


def test_control_all_null_as_null_is_red(engine_env, monkeypatch):
    pl = pytest.importorskip("polars")
    from pythscribe import wasm

    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "polars_str_untyped")
    got = wasm(K.none_always)(pl.Series("v", ["a", "b"], dtype=pl.String))
    assert got.dtype != pl.String


# ---- V-A4-13: working memory resets per row; resident and persistent memory are never reclaimed -----------------
ROWS = 4000
SANDBOX = 268_435_456  # DEFAULT_MEMORY_BYTES


def _mem_frame():
    return pd.Series(["ab " * 5000] * ROWS, dtype=object)


def test_v_a4_13_one_chunk_and_every_result(engine_env):
    from pythscribe import wasm
    from pythscribe.data import engine as E

    s = _mem_frame()
    u = E.udf_for(K.t_mem)
    c0 = u.batch_crossings
    got = engine_map(s, K.t_mem, engine=wasm)
    assert u.batch_crossings - c0 == 1, "one chunk, no half-size retry"
    assert got.tolist() == ["-ab-"] * ROWS


def test_v_a4_13_witness_validity(compiler_fault, monkeypatch):
    """Anti-vacuity: on the unmutated kernel (the test-faults build with ONLY the stats writer), resident + persistent +
    the largest row's working memory fit half the sandbox, while the working memory of every row together exceeds
    1.5 x the sandbox -- else the witness is too small to prove the reset (`witness too small`)."""
    from pythscribe import wasm
    from pythscribe.data import engine as E

    compiler_fault("engine_str_row_stats")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "engine_str_row_stats")
    s = _mem_frame()
    engine_map(s, K.t_mem, engine=wasm)
    u = E.udf_for(K.t_mem)
    [(hwm, lwm)] = u.last_row_stats
    resident = sum(len(v.encode()) for v in s) + 8 * ROWS  # the data + its offsets
    persistent = 4 * ROWS + 4 * (ROWS + 1)
    assert resident + persistent + hwm <= SANDBOX // 2, ("witness too large", resident, persistent, hwm)
    assert ROWS * lwm >= 1.5 * SANDBOX, ("witness too small", lwm)


@pytest.mark.parametrize("mutant", ["engine_str_no_row_reset", "engine_str_reset_over_result"])
def test_control_row_reset_mutants_are_red(compiler_fault, mutant, monkeypatch):
    from pythscribe import wasm
    from pythscribe.data import _batch
    from pythscribe.decorators import WasmEngineRefusal, WasmInternalError

    compiler_fault(mutant)
    # without the reset a chunk reports its whole heap as its result (160 MiB a chunk), which the host would otherwise
    # hold to 2.6 GiB. An unmutated run stays far under this cap, so the control still needs the mutant.
    monkeypatch.setattr(_batch, "MAX_UTF8_RESULT_BYTES", 256 << 20)
    s = _mem_frame()
    if mutant == "engine_str_no_row_reset":
        with pytest.raises(WasmEngineRefusal, match="the str result passes") as e:
            engine_map(s, K.t_mem, engine=wasm)
        assert e.value.reason == "output-unrepresentable"
    else:
        with pytest.raises(WasmInternalError, match="is not valid UTF-8"):
            engine_map(s, K.t_mem, engine=wasm)


# ---- V-A4-16: the shadow arm through the one authority, on every lane -------------------------------------------
SHADOW_SRC = '''
from pythscribe import wasm

{binding}


@wasm
def k_dec(raw: str) -> int:
    return {use}


def k_plain(raw: str) -> int:
    return {use}


def k_row(row) -> int:
    raw = row["s"]
    return {use}
'''

SHADOWS = {
    "len": ("len = lambda s: 99", "len(raw)", 99),
    # (`raw.removeprefix(raw)` is '': no `raw[i]` / pandas.Series-attribute form that would read like a row field)
    "ord": ("def ord(c):\n    return 7", "ord(raw.removeprefix(raw) + 'a')", 7),
    "format": ("def format(x, spec=''):\n    return 'Z'", "len(format(raw, ''))", 1),
    "str": ("def str(x):\n    return 'QQ'", "len(str(raw))", 2),
    # (`repr` of a str is MU3's, so of an int: the codec's lowering, on the decorator lane)
    "repr": ("repr = lambda s: 'QQQ'", "repr(len(raw)).count('Q')", 3),
}


@pytest.mark.parametrize("name", sorted(SHADOWS))
def test_v_a4_16_a_shadow_runs_cpython_on_every_lane(engine_env, allow_fallback, import_source, name):
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal

    binding, use, want = SHADOWS[name]
    m = import_source(SHADOW_SRC.format(binding=binding, use=use), f"a4e_shadow_{name}")
    s = pd.Series(["abc", "é"], dtype=object)
    assert m.k_dec("abc") == want  # the decorator lane: CPython's (the shadow's) value
    st = wasm(fallback="raise")
    for call in (lambda: wasm(m.k_plain, fallback="raise")(s), lambda: engine_map(s, m.k_plain, engine=st),
                 lambda: engine_apply_rows(pd.DataFrame({"s": s}), m.k_row, engine=st)):
        try:
            got = call()
        except WasmEngineRefusal as e:
            # loud, never the lowering's value: the engine lane's G-A1 compile refusal (fallback="raise"), or
            # -- for a kernel whose first parameter reads like a row (`raw[0]`) once its K1 compile is refused --
            # the spine's entry derivation (D-M4-8)
            assert e.reason in ("kernel-not-compilable", "entry-unregistered"), e
            continue
        assert got.tolist() == [want, want]
    # by default (E3) the engine lane computes CPython's (the shadow's) value, with its warning
    from pythscribe.decorators import WasmEngineFallbackWarning

    with pytest.warns(WasmEngineFallbackWarning):
        assert engine_map(s, m.k_plain, engine=wasm).tolist() == [want, want]


@pytest.mark.parametrize("name", sorted(SHADOWS))
def test_control_name_dropped_is_red(engine_env, import_source, monkeypatch, name, tmp_path):
    """name-dropped: with one of R-A4-75's names removed from `_LOWERED_NAMES`, the decorator lane computes the
    LOWERING's value (a silent wrong value) where CPython computes the shadow's. Run in a subprocess (the set is
    read at import)."""
    import json
    import subprocess
    import sys

    from _jit_cache import new_jit_cache
    from m3_common import REPO, engine_child_env, release_pyths

    binding, use, want = SHADOWS[name]
    (tmp_path / f"a4e_shadow_{name}.py").write_text(SHADOW_SRC.format(binding=binding, use=use), encoding="utf-8")
    code = (f"import sys, json; sys.path.insert(0, {str(tmp_path)!r}); import a4e_shadow_{name} as m; "
            "print(json.dumps(m.k_dec('abc')))")
    out = {}
    for fault in ("", f"lowered_name_dropped_{name}"):
        env = engine_child_env(new_jit_cache(), PYTHSCRIBE_PYTHS=str(release_pyths()),
                               **({"PYTHSCRIBE_TEST_FAULT": fault} if fault else {}))
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=str(REPO),
                           timeout=600)
        assert r.returncode == 0, r.stdout + r.stderr
        out[fault] = json.loads(r.stdout.strip().splitlines()[-1])
    assert out[""] == want
    assert out[f"lowered_name_dropped_{name}"] != want, out


def test_the_all_str_assembler_path_equals_the_inference_over_every_row(engine_env):
    """The assembler asks the inference about the first row when every row is a str; the premise, pinned on this pandas:
    the inference over the whole column gives the same dtype and the same objects."""
    from pandas._libs import lib

    from pythscribe import wasm

    s = pd.Series(["ab", "é𝔸", ""], dtype=object)
    got = engine_map(s, K.c_method, engine=wasm)
    objs = pd.Series(got.tolist(), dtype=object).to_numpy()
    assert lib.maybe_convert_objects(objs) is objs
    assert_same_series(got, s.map(K.c_method))
    assert_same_series(got, pd.Series(objs))


# ---- the all-str rule on every input it reaches (review a4e r2 S2) -----------------------------------------------------
# (values, the kernel, the na_action): `fired` is whether the assembler may ask the first row alone. Each case equals
# `engine="python"` either way; the spy shows which road it took, so no case passes without reaching the rule it pins.
ALL_STR = ["ab", "é𝔸", "", "xx", "a-b"]
RULE_DTYPES = ["str", "object", "string"]


def _rule_cases(dtype: str) -> list:
    cases = [(ALL_STR, "c_method", None, True), (ALL_STR, "c_method", "ignore", True),  # no row missing, none skipped
             (["ab", None, "cd"], "mask_s", None, False),  # a `None` result
             (["ab", None, "cd"], "c_method", "ignore", False),  # a skipped row: its own object goes back
             ([None, "ab"], "c_method", "ignore", False), (["abc", "abcd"], "mask_s", "ignore", True)]
    if dtype != "string":  # `raw or "x"` on pd.NA is the na-operation refusal, not a str
        cases += [(["ab", None, ""], "u", None, True), ([None, "ab"], "u", None, True)]
    return cases


def _spied_rule(monkeypatch) -> list:
    from pythscribe.data import _assemble as A

    fired = []
    real = A._all_str_dtype
    monkeypatch.setattr(A, "_all_str_dtype", lambda objs: fired.append(len(objs)) or real(objs))
    return fired


@pytest.mark.parametrize("dtype", RULE_DTYPES)
def test_the_all_str_rule_on_series_map_every_dtype_and_na_action(engine_env, monkeypatch, dtype):
    from pythscribe import wasm

    fired = _spied_rule(monkeypatch)
    for vals, kernel, na, want_fired in _rule_cases(dtype):
        f = getattr(K, kernel)
        s = _series(dtype, vals)
        fired.clear()
        got = s.map(f, engine=wasm, na_action=na)
        assert bool(fired) == want_fired, (vals, kernel, na, fired)
        assert_same_series(got, s.map(f, na_action=na))
        if want_fired:  # the premise itself: the inference over every row gives the dtype the first row gave
            assert_same_series(got, pd.Series(got.tolist()))


@pytest.mark.parametrize("dtype", RULE_DTYPES)
def test_the_all_str_rule_on_df_apply_every_dtype(engine_env, monkeypatch, dtype):
    from pythscribe import wasm

    fired = _spied_rule(monkeypatch)
    for vals, want_fired in ((["abc", "é𝔸é", "abcd"], True), (["abc", "a", "abcd"], False)):  # `a`: a `None` result
        df = pd.DataFrame({"phone": _series(dtype, vals)})
        fired.clear()
        got = engine_apply_rows(df, K.mask_row_s, engine=wasm)
        assert bool(fired) == want_fired, (vals, fired)
        assert_same_series(got, df.apply(K.mask_row_s, axis=1))


def test_the_all_str_rule_does_not_fire_on_an_empty_column(engine_env, monkeypatch):
    from pythscribe import wasm

    fired = _spied_rule(monkeypatch)
    s = pd.Series([], dtype=object)
    assert_same_series(engine_map(s, K.c_method, engine=wasm), s.map(K.c_method))
    assert fired == []


@pytest.mark.parametrize("entry", ["map", "apply"])
def test_control_a_wrong_first_row_answer_is_red(engine_env, monkeypatch, entry):
    """Paired with the two pins above: the rule answering `object` is seen on both entries, so a lie cannot pass them."""
    from pythscribe import wasm
    from pythscribe.data import _assemble as A

    monkeypatch.setattr(A, "_all_str_dtype", lambda objs: pd.Series(objs[:1].tolist(), dtype=object).dtype)
    s = _series("object", ["abc", "abcd"])
    if entry == "map":
        got, want = engine_map(s, K.c_method, engine=wasm), s.map(K.c_method)
    else:
        df = pd.DataFrame({"phone": s})
        got, want = engine_apply_rows(df, K.mask_row_s, engine=wasm), df.apply(K.mask_row_s, axis=1)
    with pytest.raises(AssertionError):
        assert_same_series(got, want)


# ---- the named refusals of a str engine kernel (review a4e r1 S2, S3) ----------------------------------------------
def test_text_of_a_non_str_value_is_engine_text_equal_to_cpython(engine_env):
    """E2.2 (the number-to-text codec is linked into engine modules by `crm::publish`): the text of a non-str value in a
    str engine kernel -- formerly the named limit "the number-to-text codec is not linked" -- equals CPython's."""
    from pythscribe import wasm

    s = pd.Series(["ab", "c", ""], dtype=object)
    st = wasm(fallback="raise")
    assert engine_map(s, K.s_int_text, engine=st, a=3).tolist() == s.map(K.s_int_text, a=3).tolist() == ["v3"] * 3
    assert engine_map(s, K.s_len_text, engine=st).tolist() == s.map(K.s_len_text).tolist() == ["2", "1", "0"]


def test_a_kernel_that_reads_like_a_row_names_its_compile_refusal(engine_env, allow_fallback):
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineFallbackWarning, WasmEngineRefusal

    s = pd.Series(["ab"], dtype=object)
    # E3 r3 B3: on pandas' `Series.map` engine entry the ENTRY fixes the kind (pandas hands `f` one element), so the
    # compile refusal is engine="python"'s answer by default -- the row-like reading of `raw[99]` is never asked there
    with pytest.warns(WasmEngineFallbackWarning, match="entry `Series.map`"):
        got = engine_map(s, K.s_reads_like_a_row, engine=wasm)
    assert got.tolist() == s.map(K.s_reads_like_a_row).tolist() == ["I"]
    with pytest.raises(WasmEngineRefusal) as e:  # the strict mode: the compile refusal itself, naming the subscript
        engine_map(s, K.s_reads_like_a_row, engine=wasm(fallback="raise"))
    assert e.value.reason == "kernel-not-compilable" and "subscript" in str(e.value)
    # the wrapper (no entry point fixes the kind there): the named `entry-unregistered`
    with pytest.raises(WasmEngineRefusal, match="compiling it as an element kernel was refused: ") as e:
        wasm(K.s_reads_like_a_row)(s)
    assert e.value.reason == "entry-unregistered" and "subscript" in str(e.value)


# ---- V-A4-23 / V-X1 ----------------------------------------------------------------------------------------------
@pytest.mark.xfail(strict=True, reason="V-X1 cross-host rows for str kernels: no JS OutRecord / utf8 result reader "
                                       "until spine M5b (V-A4-23)")
def test_v_a4_23_v_x1_cross_host_str_rows():
    from pythscribe.data import engine as E

    assert hasattr(E, "js_read_batch_status"), "the JS OutRecord reader lands with spine M5b"


# ---- a numeric engine module keeps its bytes -----------------------------------------------------------------------
def test_numeric_engine_modules_are_byte_identical_and_the_control_is_red():
    """The 11 modules of a4e_engine_identity.py are their pins; with one byte of one module changed exactly that module
    is reported."""
    import subprocess
    import sys

    from a4e_engine_identity import MUTATED, PINS
    from conftest import gate
    from m3_common import DATA_ENGINE, release_pyths

    if sys.platform != "win32":
        pytest.skip("the pins were made on Windows and no other host's modules have been compared with them yet: this "
                    "control runs on the release machine")
    gate(release_pyths() is not None, "a release `pyths` (target/release) is required for the engine tests")
    cmd = [sys.executable, str(DATA_ENGINE / "a4e_engine_identity.py"), "--pyths", str(release_pyths())]
    ok = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=900)
    assert ok.returncode == 0 and "GREEN: 11 modules" in ok.stdout and len(PINS) == 11, ok.stdout + ok.stderr
    red = subprocess.run([*cmd, "--mutant", "one-byte"], capture_output=True, text=True, encoding="utf-8", timeout=900)
    named = [ln for ln in red.stdout.splitlines() if "RED " in ln]
    assert red.returncode == 1 and len(named) == 1, red.stdout + red.stderr
    assert f"RED {MUTATED!r}: engine module differs from its pin" in named[0], named


def test_a_pinned_digest_ignores_the_compiler_version_and_nothing_else(engine_env, tmp_path):
    """A release stamps its version into every module (`pyths.abi`): that alone may not turn a pin red. Every other byte
    may: another field of the same section, one byte of the code, and a version anywhere else."""
    import json

    from _abi_helpers import rewrite_abi_section, strip_abi_section, versionless_digest
    from a4e_engine_identity import MUTATED, PINS, SRC, compile_one, one_byte, problems
    from pythscribe.runtime import abi

    src = tmp_path / "k.ps"
    src.write_bytes(SRC.encode("utf-8"))
    module = compile_one(engine_env, src, MUTATED, tmp_path)
    got = abi.read_abi_section(module)
    assert rewrite_abi_section(module, compiler=got["compiler"]) == module      # the rewrite itself changes nothing
    # no stamped version is left over: outside the section none, inside it only in the names of the memory layouts,
    # which are literals of the format and keep the version they were introduced in
    assert got["compiler"].encode() not in strip_abi_section(module)
    assert {k for k, v in got.items() if got["compiler"] in json.dumps(v)} - {"compiler"} <= {"arrow_layout", "history"}
    pin = versionless_digest(module)
    assert {versionless_digest(rewrite_abi_section(module, compiler=v)) for v in ("0.2.9", "0.2.10", "1.0.0-rc.1")} == {pin}
    assert pin not in {versionless_digest(m) for m in (rewrite_abi_section(module, abi=got["abi"] + 1), one_byte(module),
                                                       module + abi.encode_custom_section("note", b"0.2.10"))}
    assert problems({MUTATED: None}, {MUTATED: PINS[MUTATED]}) == [f"{MUTATED!r}: did not compile"]
