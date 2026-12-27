"""Spark Tier-1 (PREVIEW): a compile unit's helper proven in its own namespaces inside a real Spark worker process.

The module (written once, importable on the driver and the workers) defines `h` with its own builtins namespace,
whose builtin is replaced, and `k` calling `h` with the interpreter's builtins; CPython's `k` reads the replacement.
Each worker binds the unit to ITS imported functions and proves every one of them: refused under fallback="raise",
CPython's value by default, on both forms (control: `remote_helper_proof_dropped` in the workers: the compiled
builtin's value).
"""
from __future__ import annotations

import os
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

from m3_common import engine_env  # noqa: F401 -- the engine's compile environment (sx requires it)
from spark_common import DATA_ENGINE, REPO, collect_by_id, obs, outcome, require_spark, spark, sx, worker_env  # noqa: F401

require_spark()

from pyspark.sql import types as T  # noqa: E402

from pythscribe.data import spark as PS  # noqa: E402

FORMS = ("pandas_udf", "map_in_arrow")
# op: (the leaf's body, the lanes, the replacement's source, the column values, the Spark SQL types)
OPS = {
    "abs_int": ("abs(x)", ("int", "int"), "lambda x: 97", [-7, 3], ("long", T.LongType())),
    "abs_float": ("abs(x)", ("float", "float"), "lambda x: 97.5", [-7.5, -0.0], ("double", T.DoubleType())),
    "round": ("round(x)", ("float", "int"), "lambda x: 42", [-7.5, 2.5], ("double", T.LongType())),
}


def module_text(op: str) -> str:
    body, (pt, rt), repl, _, _ = OPS[op]
    name = {"abs_int": "abs", "abs_float": "abs", "round": "round"}[op]
    return (f"import builtins as _b\nimport types as _t\n\n\ndef h(x: {pt}) -> {rt}:\n    return {body}\n\n\n"
            f"def k(x: {pt}) -> {rt}:\n    return h(x)\n\n\n"
            "_g = globals()\n_saved = _g['__builtins__']\n_own = dict(_b.__dict__)\n"
            f"_own[{name!r}] = {repl}\n_g['__builtins__'] = _own\n"
            "h = _t.FunctionType(h.__code__, _g, 'h')  # h's builtins: `_own` (fixed when it is made)\n"
            "_g['__builtins__'] = _saved\n")


def load(sx, op: str, fault: str = ""):
    name = f"spark_hp_{op}_{uuid.uuid4().hex[:8]}"
    root = Path(tempfile.mkdtemp(prefix="spark-hp-"))
    (root / f"{name}.py").write_text(module_text(op), encoding="utf-8")
    sys.path.insert(0, str(root))
    mod = __import__(name)
    worker_env(sx, PYTHONPATH=os.pathsep.join([str(root), str(REPO), str(DATA_ENGINE)]), PYTHSCRIBE_TEST_FAULT=fault)
    return mod


def run(sx, op, form, mode, fault=""):
    mod = load(sx, op, fault)
    _, _, _, vals, (sql, rtype) = OPS[op]
    df = sx.createDataFrame([(i, v) for i, v in enumerate(vals)], f"id long, x {sql}").coalesce(1)
    want = ("ok", [obs(mod.k(v)) for v in vals])
    if form == "pandas_udf":
        got = outcome(lambda: collect_by_id(df.select("id", PS.pandas_udf(mod.k, rtype, fallback=mode)("x").alias("r"))))
    else:
        got = outcome(lambda: collect_by_id(PS.map_in_arrow(df, mod.k, "x", keep=["id"], fallback=mode)))
    return got, want


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("op", sorted(OPS))
def test_spark_worker_proves_the_helper(sx, op, form, allow_fallback):
    got, want = run(sx, op, form, "raise")
    assert got[:2] == ("raise", "WasmEngineRefusal") and "builtins namespace (`__builtins__`)" in got[2], got
    got, want = run(sx, op, form, None)
    assert got == want, (got, want)


@pytest.mark.parametrize("form", FORMS)
def test_spark_control_helper_proof_dropped_is_red(sx, form, allow_fallback):
    got, want = run(sx, "abs_int", form, "raise", fault="remote_helper_proof_dropped")
    assert want == ("ok", [obs(97), obs(97)]) and got == ("ok", [obs(7), obs(3)]), (got, want)
