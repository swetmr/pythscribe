"""Spine M3.2 (V-A2-6b; plans/PLAN_spine_M3.md §1.2): the `arrow_layout` field and its ledger, the batch-row rule.

  * `ARROW_HISTORY` (abi.rs) == `runtime.abi.ARROW_HISTORY` == the committed golden key; its last row is the
    current label, equal in abi.rs, `runtime/abi.py` and `data/layout.py`; `ABI_HISTORY` is untouched.
  * a batch module with the field loads; one with the field MISSING or DIFFERENT is refused
    `AbiMismatchError(field="arrow_layout")` before any call; a scalar (0.2.9-shape) module without it loads.
    Control: a deleted check loads both forged modules (RED).
  * the batch row rule: a forged row (a `str` lane, a write-back set, a non-batch name) is refused.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from m3_common import REPO, engine_env  # noqa: F401
from pythscribe.runtime import ServerKernel
from pythscribe.runtime import abi as rabi

ABI_RS = REPO / "crates/pyths_codegen_wasm/src/abi.rs"
GOLDEN = REPO / "tests/pythscribe/abi_golden.json"


def _rs_arrow_history() -> list:
    m = re.search(r"pub const ARROW_HISTORY: &\[\(u32, &str\)\] = &\[(.*?)\];", ABI_RS.read_text(encoding="utf-8"), re.S)
    assert m, "abi.rs ARROW_HISTORY not found"
    return [[int(a), b] for a, b in re.findall(r'\((\d+),\s*"([^"]+)"\)', m.group(1))]


def test_arrow_history_ledger_is_one_value_everywhere():
    from pythscribe.data import layout as L

    rs = _rs_arrow_history()
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert rs == [list(r) for r in rabi.ARROW_HISTORY] == golden["arrow_history"]
    assert rs[-1][1] == rabi.ARROW_LAYOUT_VERSION == L.ARROW_LAYOUT_VERSION
    assert golden["history"] == [[1, "pyths-0.2.4-list-v1", "pyths-0.2.5-array-v2"]]  # ABI_HISTORY untouched
    # control: an edited golden row is a mismatch (the comparison is by value, not by count)
    assert [[1, "pyths-0.2.10-arrow-batch-v2"]] != rs


def _engine_module(name="dbl", lanes=("float",)) -> bytes:
    import m3_kernels as K
    from pythscribe.data import engine as E

    _, src = E.bound_source(getattr(K, name))
    data, _ = E.compile_engine(name, src, list(lanes))
    return data


def _rewrite_section(data: bytes, edit) -> bytes:
    """Replace the module's `pyths.abi` payload by `edit(section_dict)` (re-encoded canonically)."""
    sec = rabi.read_abi_section(data)
    new = edit(dict(sec))
    payload = json.dumps(new, separators=(",", ":")).encode()
    out = bytearray(data[:8])
    for sid, ps, end in rabi._iter_sections(data):
        if sid == 0:
            nlen, p = rabi._read_leb128_u32(data, ps)
            if data[p:p + nlen] == rabi.ABI_SECTION_NAME.encode():
                out += rabi.encode_custom_section(rabi.ABI_SECTION_NAME, payload)
                continue
        out += bytes([sid]) + rabi._encode_leb128_u32(end - ps) + data[ps:end]  # every other section verbatim
    return bytes(out)


def test_a_batch_module_with_its_field_loads(engine_env):
    k = ServerKernel(_engine_module())
    assert k.abi["arrow_layout"] == rabi.ARROW_LAYOUT_VERSION
    assert k.exports_table["__pyths_batch_dbl"]["kind"] == "batch"


@pytest.mark.parametrize("edit", [lambda s: {k: v for k, v in s.items() if k != "arrow_layout"},
                                  lambda s: {**s, "arrow_layout": "pyths-0.2.10-arrow-batch-v0"}],
                         ids=["missing", "different"])
def test_a_batch_module_missing_or_mismatching_the_field_is_refused(engine_env, edit):
    bad = _rewrite_section(_engine_module(), edit)
    with pytest.raises(rabi.AbiMismatchError) as ei:
        ServerKernel(bad, name="forged")
    assert ei.value.field == "arrow_layout"


def test_control_a_deleted_check_loads_the_forged_module(engine_env, monkeypatch):
    bad = _rewrite_section(_engine_module(), lambda s: {k: v for k, v in s.items() if k != "arrow_layout"})
    monkeypatch.setattr(rabi, "check_arrow_layout", lambda *a, **k: None)
    ServerKernel(bad, name="forged")  # constructs: the refusal above is what the check buys (RED without it)


def test_a_scalar_module_without_the_field_still_loads():
    """A 0.2.9-shape (scalar, no batch entry) committed artifact: no `arrow_layout`, loads unchanged."""
    wasm = next(REPO.glob("examples/**/__pythscribe__/**/*.wasm"))
    k = ServerKernel(wasm.read_bytes(), name=wasm.name)
    assert "arrow_layout" not in k.abi


def test_a_scalar_module_carrying_the_field_is_refused():
    wasm = next(REPO.glob("examples/**/__pythscribe__/**/*.wasm")).read_bytes()
    bad = _rewrite_section(wasm, lambda s: {**s, "arrow_layout": rabi.ARROW_LAYOUT_VERSION})
    with pytest.raises(rabi.AbiMismatchError) as ei:
        ServerKernel(bad, name="forged")
    assert ei.value.field == "arrow_layout"


# A.4 A4-E: `str` IS a batch lane now (R-A4-20); the unknown-spelling forgery is `float | nan` (`| nan` is a str
# lane's slot only) and a bare `str` constant after a str lane carrying a slot
FORGED_ROWS = [("params", ["float | nan"], "not a K1 batch signature"),
               ("params", ["str", "str | None"], "not a K1 batch signature"),
               ("params", ["float", "int | None"], "not a K1 batch signature"),
               ("returns", "bool | NA", "not a K1 return lane"),
               # spine M4: K2 batch rows exist (test_m4_spots.py pins their grammar); an unknown kernel kind is still
               # refused
               ("kernel", "K3", "unknown `kernel`")]


def _forged(field, value, *, with_str_layout=True) -> bytes:
    """The engine module with its batch row's `field` forged to `value`. A forged `str` lane is written as a
    CONSISTENT module by default: the `str_layout` a str row requires (A.4 R-A4-13) is declared too, so the layout
    check is satisfied and the batch-row rule is the only check that can refuse it."""
    def edit(s):
        rows = [dict(r, **{field: value}) if r["kind"] == "batch" else r for r in s["exports"]]
        stringy = field == "params" and "str" in value
        layout = {"str_layout": rabi.STR_LAYOUT_VERSION} if stringy and with_str_layout else {}
        return {**s, "exports": rows, **layout}

    return _rewrite_section(_engine_module(), edit)


@pytest.mark.parametrize("field,value,why", FORGED_ROWS)
def test_a_forged_batch_row_is_refused(engine_env, field, value, why):
    """The ROOT authority on what a batch row may be is the row grammar (`abi.batch_row_problem`, and the row-shape
    reader `_row_problem` for the kernel kind): an unknown lane spelling (`float | nan`) or a slot constant is not
    a batch signature whatever else the module declares (A4-E made `str` a lane). A4-R added a module-level check (`check_str_layout`: a str row needs `str_layout`) that
    runs FIRST, so a bare `str` forgery was refused by the layout field and never reached the row rule. The forgery
    is now consistent (`_forged` declares the layout), so the refusal pinned here can only be the row rule's."""
    with pytest.raises(rabi.AbiMismatchError, match=why) as ei:
        ServerKernel(_forged(field, value), name="forged")
    assert ei.value.field == "exports"


def test_a_bare_str_forgery_is_refused_by_the_layout_check(engine_env):
    """The same `str` row WITHOUT the layout field: refused at construction by `check_str_layout` (A4-R's check
    runs before the per-row rule); the test above is what shows the row rule still refuses it once the field is
    forged too."""
    with pytest.raises(rabi.AbiMismatchError, match="take or return a `str`") as ei:
        ServerKernel(_forged("params", ["str"], with_str_layout=False), name="forged")
    assert ei.value.field == "str_layout"


@pytest.mark.parametrize("field,value,why", FORGED_ROWS[:3])
def test_control_a_deleted_row_rule_loads_the_forged_module(engine_env, monkeypatch, field, value, why):
    """Paired control: with the batch-row rule deleted, each consistent forgery the rule refuses above CONSTRUCTS
    (RED without the rule), so that refusal is the rule's and not another check's. (`kernel: K3` is refused by the
    row-shape reader `_row_problem`, before `batch_row_problem`.)"""
    monkeypatch.setattr(rabi, "batch_row_problem", lambda row: None)
    ServerKernel(_forged(field, value), name="forged")
