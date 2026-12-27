"""The prod_exec ENGINE family (spine M3 review r1, gate item 7): every program of
`tests/differential/wasm_net/engine_corpus.py` compiles on the shipped engine driver and every call reaches the
OutRecord status it names, through the engine direct lane (`run_engine_direct.py`) the reach run uses -- so the family
keeps exercising the batch entry, the Optional slots and the op-table guards it exists for.

Paired control: the same lane with a WRONG expectation (an `int //` by zero declared `ok`) reports `expect_ok: False`,
which `prod_exec.process_engine_module` turns into a RED module (the check is not vacuous).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
WN = REPO / "tests" / "differential" / "wasm_net"
sys.path.insert(0, str(WN))

import engine_corpus as EC  # noqa: E402

pytest.importorskip("wasmtime")


def _pyths() -> Path:
    import os

    p = Path(os.environ.get("PYTHSCRIBE_PYTHS") or REPO / "target" / "release" / ("pyths.exe" if sys.platform == "win32" else "pyths"))
    if not p.exists():
        pytest.skip("a release pyths is required")
    return p


def _run(mod, tmp_path, calls=None) -> list:
    src = tmp_path / f"{mod.name}.ps"
    src.write_text(mod.source.lstrip("\n"), encoding="utf-8")
    r = subprocess.run([str(_pyths()), "compile", str(src), "--target", "wasm", "--engine", mod.spec,
                        "-o", str(tmp_path / f"{mod.name}.js"), "--force"], capture_output=True, text=True)
    assert r.returncode == 0, f"{mod.name}: {r.stderr[-400:]}"
    cj = tmp_path / f"{mod.name}.calls.json"
    cj.write_text(json.dumps({"fn": mod.fn, "calls": calls or mod.calls}), encoding="utf-8")
    o = subprocess.run([sys.executable, str(WN / "run_engine_direct.py"), str(tmp_path / f"{mod.name}.wasm"), str(cj)],
                       capture_output=True, text=True)
    assert o.returncode == 0, o.stderr[-400:]
    return json.loads(o.stdout)[mod.fn]


@pytest.mark.parametrize("mod", EC.MODULES, ids=[m.name for m in EC.MODULES])
def test_every_engine_program_reaches_its_named_statuses(mod, tmp_path):
    got = _run(mod, tmp_path)
    assert [g["status"] for g in got if not g["expect_ok"]] == [], (mod.name, got)
    assert all(g["kind"] in ("ok", "err", "trap") for g in got)


def test_the_family_covers_every_outcome_class():
    expects = {c["expect"] for m in EC.MODULES for c in m.calls}
    assert {"ok", "raised", "refused-output", "refused-op"} <= expects, expects
    lanes = " ".join(m.spec for m in EC.MODULES)
    assert all(x in lanes for x in ("int | None", "float | None", "bool | NA", "bool", "float", "int;int")), lanes


_RAISE_ARG_LEAVES = '''
def f(x: int) -> int:
    if x < 0:
        raise ValueError(x)
    return x
'''


def test_a_raise_argument_that_leaves_the_function_is_refused(tmp_path):
    """`raise ValueError(x)` that leaves the function: the error channel cannot carry `x`, so the engine driver
    refuses the kernel with the key `[raise-args]` and writes no module. (Admitted, the host would see a
    `ValueError` whose `args` differ from CPython's.) The caught-and-unread form is `engine_raise_arg` in the corpus."""
    src = tmp_path / "raise_arg_leaves.ps"
    src.write_text(_RAISE_ARG_LEAVES.lstrip("\n"), encoding="utf-8")
    out = tmp_path / "raise_arg_leaves.js"
    r = subprocess.run([str(_pyths()), "compile", str(src), "--target", "wasm", "--engine", "f:int", "-o", str(out),
                        "--force"], capture_output=True, text=True)
    assert r.returncode != 0, r.stdout[-300:]
    assert "[raise-args]" in r.stderr, r.stderr[-400:]
    assert not (tmp_path / "raise_arg_leaves.wasm").exists()


def test_control_a_wrong_expectation_is_red(tmp_path):
    mod = next(m for m in EC.MODULES if m.name == "engine_int_arith")
    wrong = [dict(mod.calls[1], expect="ok")]  # the int // by zero call claims `ok`
    got = _run(mod, tmp_path, calls=wrong)
    assert got[0]["status"] == "raised" and got[0]["expect_ok"] is False, got
