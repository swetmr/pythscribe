"""A.4 milestone A4-E EXIT (specs/22-10-26-lib-a4-string-subset plan §A4-E; validation §S, V-A4-21; spine V-A2-5b
SPOTs 1, 2, 5): the structural flagship twin `clean_phone_s` and `mask_s` through every engine entry --
`Series.map(..., engine=wasm)`, `df.apply(<row twin>, axis=1, engine=wasm)`, `wasm(f)(Series)`, polars
`map_batches(wasm(f))` and `wasm(f)(pl.Series)` -- equal `engine="python"` (values, per-element type, dtype, the
missing objects) on the pinned non-ASCII corpus with `None`, `nan` and `pd.NA` rows. One crossing per batch.

S-2 (the byte-index control): `mask_s` compiled with the byte-semantics mutant (`__strFinish` writes flag 1 and
`cplen = len`: byte `len`, byte slices) DIVERGES on the non-ASCII rows and matches on the ASCII subset; shrinking the
corpus to ASCII makes the divergence disappear (the `ascii-corpus` control).

The no-pyarrow / no-node leg is `test_a4e_no_pyarrow.py`.
"""
from __future__ import annotations

import math

import pytest

import a4e_kernels as K
from m3_common import engine_apply_rows, engine_map, assert_same_series, compiler_fault, engine_env  # noqa: F401 -- fixtures

pd = pytest.importorskip("pandas")

# validation §S: the pinned corpus (the full-width and Arabic-Indic digits are NOT in "0123456789")
CORPUS = ["(555) 123-4567", None, " 555.987.6543 ", "bad",
          "５５５１２３４５６７",
          "٥٥٥١٢٣٤٥٦٧",
          "\xa0(555)　123-4567\xa0", "555-123-456\xe97", ""]
NON_ASCII_ROWS = [4, 5, 6, 7]  # the rows whose byte length differs from their code-point length


def series(dtype: str, values=CORPUS):
    miss = {"str": math.nan, "object": None, "string": pd.NA}[dtype]
    vals = [miss if v is None else v for v in values]
    return pd.Series(vals, dtype={"str": "str", "object": object, "string": "string[python]"}[dtype],
                     index=[f"r{i}" for i in range(len(values))], name="phone")


DTYPES = ["str", "object", "string"]


def _udf(f):
    from pythscribe.data import engine as E

    return E.udf_for(f)


def test_corpus_pin_is_the_validation_corpus():
    """The pinned corpus (anti-shrink): 9 rows, one missing, four non-ASCII rows, the flagship-vs-twin rows."""
    assert len(CORPUS) == 9 and CORPUS.count(None) == 1
    assert [i for i, v in enumerate(CORPUS) if v is not None and len(v.encode()) != len(v)] == NON_ASCII_ROWS
    assert CORPUS[4] == "５５５１２３４５６７"
    assert CORPUS[5] == "٥٥٥١٢٣٤٥٦٧"
    # measured on 3.14.7 (validation §S): the twin gives None for both digit scripts
    assert K.clean_phone_s(CORPUS[4]) is None and K.clean_phone_s(CORPUS[5]) is None


@pytest.mark.parametrize("dtype", DTYPES)
@pytest.mark.parametrize("skip", [False, True], ids=["na_action=None", "na_action=ignore"])
@pytest.mark.parametrize("f", [K.clean_phone_s, K.mask_s], ids=lambda f: f.__name__)
def test_series_map_engine_equals_python(engine_env, f, dtype, skip):
    s = series(dtype)
    na = "ignore" if skip else None
    want = s.map(f, na_action=na)
    u = _udf(f)
    c0 = u.batch_crossings
    got = s.map(f, engine=__import__("pythscribe").wasm, na_action=na)
    assert_same_series(got, want)
    assert u.batch_crossings - c0 == 1, "one crossing per batch (the compiled kernel ran: no fallback)"


@pytest.mark.parametrize("dtype", DTYPES)
@pytest.mark.parametrize("f", [K.clean_phone_s, K.mask_s], ids=lambda f: f.__name__)
def test_wasm_wrapper_on_a_series_equals_python(engine_env, f, dtype):
    from pythscribe import wasm

    s = series(dtype)
    assert_same_series(wasm(f)(s), s.map(f))


@pytest.mark.parametrize("dtype", DTYPES)
@pytest.mark.parametrize("f", [K.clean_row_s, K.mask_row_s], ids=lambda f: f.__name__)
def test_dataframe_apply_rows_engine_equals_python(engine_env, f, dtype):
    from pythscribe import wasm

    df = pd.DataFrame({"phone": series(dtype), "n": range(len(CORPUS))}, index=series(dtype).index)
    want = df.apply(f, axis=1)
    u = _udf(f)
    c0 = u.batch_crossings
    got = engine_apply_rows(df, f, engine=wasm)
    assert_same_series(got, want)
    assert u.batch_crossings - c0 == 1


def test_dataframe_apply_str_only_frame(engine_env):
    """A frame whose only column is the str column (the common row dtype is the column's own)."""
    from pythscribe import wasm

    df = pd.DataFrame({"phone": series("str")})
    assert_same_series(engine_apply_rows(df, K.clean_row_s, engine=wasm), df.apply(K.clean_row_s, axis=1))


@pytest.mark.parametrize("skip", [True, False])
@pytest.mark.parametrize("f", [K.clean_phone_s, K.mask_s, K.none_always], ids=lambda f: f.__name__)
def test_polars_map_batches_and_wrapper_equal_map_elements(engine_env, f, skip):
    pl = pytest.importorskip("polars")
    from pythscribe import wasm

    s = pl.Series("phone", CORPUS, dtype=pl.String)
    want = s.map_elements(f, return_dtype=pl.String, skip_nulls=skip)
    u = wasm(f, skip_nulls=skip)
    got_b = s.to_frame().select(pl.col("phone").map_batches(u, return_dtype=pl.String)).to_series()
    got_d = u(s)
    for got in (got_b, got_d):
        assert got.dtype == want.dtype == pl.String
        assert got.to_list() == want.to_list()


# ---- spine V-A2-5b SPOTs 1, 2 and 5 on their structural twins: "refused or equal" -> "equal" -------------------
def test_v_a2_5b_spot1_twin_nan(engine_env):
    from pythscribe import wasm

    s = pd.Series(["(555) 123-4567", math.nan, " 555.987.6543 ", "bad"], dtype="str")
    assert_same_series(engine_map(s, K.clean_phone_s, engine=wasm), s.map(K.clean_phone_s))


def test_v_a2_5b_spot2_twin_none(engine_env):
    from pythscribe import wasm

    s = pd.Series(["(555) 123-4567", None, "bad"], dtype=object)
    assert_same_series(engine_map(s, K.clean_phone_s, engine=wasm), s.map(K.clean_phone_s))


def test_v_a2_5b_spot5_truthiness_first(engine_env):
    from pythscribe import wasm

    assert engine_map(pd.Series(["ab ", math.nan, ""], dtype="str"), K.n_s, engine=wasm).tolist() == [2, -1, -2]
    assert engine_map(pd.Series(["ab ", None, ""], dtype=object), K.n_s, engine=wasm).tolist() == [2, -2, -2]
    s = pd.Series(["ab ", pd.NA, ""], dtype="string[python]")
    with pytest.raises(TypeError) as want:
        s.map(K.n_s)
    with pytest.raises(TypeError) as got:
        engine_map(s, K.n_s, engine=wasm)
    assert str(got.value) == str(want.value)  # CPython's own message (D-M3-3)


# ---- S-2: the byte-index control on `mask_s` --------------------------------------------------------------------
def _row_outcomes(values):
    """Per row (a one-row Series each, so a raising row hides no other): ('ok', value) or ('err', type name)."""
    from pythscribe import wasm

    out = []
    for v in values:
        # a second str row types the object column (an all-None object column observes no element type)
        s = pd.Series([v, "zz"], dtype=object)
        try:
            out.append(("ok", engine_map(s, K.mask_s, engine=wasm).tolist()[0]))
        except Exception as e:  # noqa: BLE001 -- an exception is a divergence too (a strict decode refusal)
            out.append(("err", type(e).__name__))
    return out


def _diverged(values):
    want = [("ok", K.mask_s(v)) for v in values]
    got = _row_outcomes(values)
    return [i for i, (a, b) in enumerate(zip(got, want)) if a != b], got


def test_s2_mask_s_equals_the_oracle_on_the_shipped_build(engine_env):
    assert _diverged(CORPUS)[0] == []


def test_s2_byte_index_mutant_diverges_on_the_non_ascii_rows(compiler_fault):
    compiler_fault("str_lying_flag+str_lying_cplen")
    diverged, got = _diverged(CORPUS)
    assert diverged == NON_ASCII_ROWS, (diverged, got)


def test_s2_control_ascii_corpus_shows_no_divergence(compiler_fault):
    """The `ascii-corpus` control: on the ASCII subset the byte mutant equals the oracle, so a gate run on a corpus
    shrunk to ASCII would pass vacuously -- the S-2 gate pins the full corpus (`test_corpus_pin_...`)."""
    compiler_fault("str_lying_flag+str_lying_cplen")
    ascii_rows = [v for v in CORPUS if v is None or v.isascii()]
    assert _diverged(ascii_rows)[0] == []
