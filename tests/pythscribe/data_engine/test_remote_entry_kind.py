"""The entry's kind on the remote-worker transport (`pythscribe.data.remote`, contract items 0 and 1), in-process:
every shipment crosses a real cloudpickle round trip and is called as a worker calls it.

`Shipment(fn, kind="K1")` states that the entry calls `fn` once per element. The worker's engine UDF then takes K1
as its `entry_kind`, and every refusal (no compiler, a closure, no text, no annotation, a body the projection reads as
a row) falls back to the element-wise call: `Series.map(fn)` for a pandas Series and `map_elements` for a polars
Series. By default the call warns once; with `fallback="raise"` it raises. A shipment with no kind keeps the engine's
own guard: a kind the engine cannot read has no fallback.

Cells: callable shape (no annotation, a lambda, return only, annotated argument, attribute body, closure, no text) x input
(pandas, polars) x compiler (none, release) x fallback (default, raise), against the plain call. Paired controls:
`remote_kind_dropped` (the wire drops the kind) and `engine_entry_kind_ignored` (the engine does not read it); each
turns the no-compiler cells RED."""
from __future__ import annotations

import pickle
import warnings

import pytest

from conftest import gate_import

pd = gate_import("pandas")
pl = gate_import("polars")
cloudpickle = gate_import("cloudpickle")

import spark_kind_kernels as KK  # noqa: E402
from m3_common import engine_env  # noqa: E402,F401
from pythscribe.data import engine as E  # noqa: E402
from pythscribe.data import remote as R  # noqa: E402

D = E._errors()
VALUES = [1, -3, 0, 2**62]

SHAPES = {  # name -> (factory, polars-capable: a return annotation types the polars result)
    "untyped": (lambda: KK.untyped, False),
    "lambda": (lambda: KK.LAMBDA, False),
    "ret_only": (lambda: KK.ret_only, True),
    "arg_annotated": (lambda: KK.arg_annotated, True),
    "field": (lambda: KK.field, True),
    "closure": (lambda: KK.closure(), True),
    "sourceless": (KK.sourceless, True),
}
# with the release compiler, the shapes it compiles (everything else is a compile refusal, hence the fallback)
COMPILES = {"ret_only", "arg_annotated"}


@pytest.fixture
def env(engine_env, allow_fallback):
    R.clear_cache()
    yield
    R.clear_cache()


def worker(sh):
    """`sh` as a worker receives it."""
    return cloudpickle.loads(cloudpickle.dumps(sh))


def plain(fn, inp):
    if inp == "pandas":
        return list(pd.Series(VALUES).map(fn))
    return pl.Series("x", VALUES).map_elements(fn, return_dtype=pl.Int64).to_list()


def run(udf, inp):
    """(values or the exception, the fallback warnings) of one worker call."""
    s = pd.Series(VALUES) if inp == "pandas" else pl.Series("x", VALUES)
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        try:
            out = udf(s)
            got = list(out) if inp == "pandas" else out.to_list()
        except Exception as e:  # noqa: BLE001 -- the outcome IS the observation
            got = e
    return got, [x for x in w if issubclass(x.category, D.WasmEngineFallbackWarning)]


def cells():
    for name, (_, pol) in SHAPES.items():
        for inp in ("pandas", "polars"):
            if inp == "polars" and not pol:
                continue
            for jit in ("none", "release"):
                for mode in (None, "raise"):
                    yield pytest.param(name, inp, jit, mode, id=f"{name}-{inp}-{jit}-{mode or 'default'}")


@pytest.mark.parametrize("name,inp,jit,mode", list(cells()))
def test_entry_kind_k1_every_refusal_falls_back_exactly(env, monkeypatch, name, inp, jit, mode):
    if jit == "none":
        monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    fn = SHAPES[name][0]()
    sh = worker(R.Shipment(fn, fallback=mode, kind="K1"))
    assert sh.kind == "K1" and sh.udf.entry_kind == "K1"
    got, warned = run(sh.udf, inp)
    compiled = jit == "release" and name in COMPILES
    if compiled:
        assert got == plain(fn, inp) and not warned, (got, warned)
        assert sh.udf.fallbacks == 0 and sh.udf.batch_rows == len(VALUES)  # the kernel ran
    elif mode is None:
        assert got == plain(fn, inp), got
        assert len(warned) == 1, warned  # loud: one warning per (UDF, reason)
        assert sh.udf.fallbacks == 1 and sh.udf.batch_rows == 0
        got2, warned2 = run(sh.udf, inp)
        assert got2 == got and not warned2  # warned once
    else:
        assert isinstance(got, D.WasmEngineRefusal), got
        assert "kind is undetermined" not in str(got) and "row kernel" not in str(got), got


@pytest.mark.parametrize("inp", ["pandas", "polars"])
@pytest.mark.parametrize("name", ["ret_only", "closure"])
def test_no_entry_kind_keeps_the_engine_guard(env, monkeypatch, name, inp):
    """No kind stated (a bare Shipment, a bare `wasm(f)`): no compiler means no kind, so no fallback."""
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    fn = SHAPES[name][0]()
    for udf in (worker(R.Shipment(fn)).udf, E.WasmUdf(fn)):
        assert udf.entry_kind is None
        got, warned = run(udf, inp)
        assert isinstance(got, D.WasmEngineRefusal) and "kind is undetermined" in str(got), got
        assert not warned


@pytest.mark.parametrize("inp", ["pandas", "polars"])
def test_no_entry_kind_keeps_the_row_refusal(env, inp):
    """With a compiler, the attribute body reads as a row kernel: a bare shipment refuses it (`entry-unregistered`)."""
    got, _ = run(worker(R.Shipment(KK.field)).udf, inp)
    assert isinstance(got, D.WasmEngineRefusal) and got.reason == "entry-unregistered", got


@pytest.mark.parametrize("fault", ["remote_kind_dropped", "engine_entry_kind_ignored"])
@pytest.mark.parametrize("inp", ["pandas", "polars"])
@pytest.mark.parametrize("name", ["ret_only", "closure", "sourceless"])
def test_control_kind_not_carried_is_red(env, monkeypatch, fault, name, inp):
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    fn = SHAPES[name][0]()
    sh = worker(R.Shipment(fn, kind="K1"))
    got, warned = run(sh.udf, inp)
    assert isinstance(got, D.WasmEngineRefusal) and "kind is undetermined" in str(got), got  # RED: no fallback
    assert not warned
    assert (sh.kind is None) == (fault == "remote_kind_dropped")


def test_kind_is_validated_fixed_and_carried(env):
    for bad in ("K2", "row", "k1", 1, True):
        with pytest.raises(ValueError, match="kind"):
            R.Shipment(KK.ret_only, kind=bad)
    sh = R.Shipment(KK.ret_only, kind="K1")
    with pytest.raises(AttributeError, match="fixed"):
        sh.kind = None
    with pytest.raises(AttributeError, match="fixed"):
        del sh.kind
    with pytest.raises(AttributeError):
        sh._kind = None
    state = sh.__getstate__()
    assert state["v"] == R.WIRE_VERSION == 2 and state["kind"] == "K1"
    w = worker(sh)
    assert w.kind == "K1" and pickle.loads(pickle.dumps(R.Shipment(KK.ret_only))).kind is None
    with pytest.raises(AttributeError):
        w.udf.entry_kind = None
    assert w.udf.under(fallback="raise").entry_kind == "K1"  # the strict view keeps the entry's kind
    old = dict(state, v=1)
    old.pop("kind")
    with pytest.raises(D.WasmInternalError, match="wire version"):
        R._restore_shipment(old)  # (#638: THE restore)
    with pytest.raises(ValueError, match="kind"):
        R._restore_shipment(dict(state, kind="K2"))
