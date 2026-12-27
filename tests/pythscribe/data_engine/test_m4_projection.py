"""Spine M4 D-M4-2 (plans/PLAN_spine_M4.md): the K2 projection is the COMPILER's (`pyths compile --engine-project`),
and the field spelling the module writes is the one the host reads.

* The pinned `pandas.Series` attribute list (`crates/pyths_codegen_wasm/src/series_attrs.txt`, which the compiler
  refuses STATICALLY as `row.<attr>`) holds only names that are attributes of the LIVE pandas (on every leg, so the
  names common to every supported minor): a name that is not would be refused where pandas reads the column. Every
  live attribute the list does not hold is reported by the projection and refused by the host against the live
  class (`engine.row_attribute_collision`): together they refuse every live public attribute (a missing one would
  compile `row.<attr>` as a column where the oracle reads the attribute: a silent wrong value). Controls: a list
  with a non-live name is RED; the host decision skipped leaves a live attribute unrefused (RED).
* `project_kernel` returns the compiler's fields in first-occurrence order, with the constant count.
* The canonical key spelling is ONE contract on both sides: Python `json.dumps(key, ensure_ascii=False)`
  (`runtime.abi.row_field_spelling`) == the compiler's `abi::json_string` re-spelling in the module row (SPOTs over
  the escape classes + a PBT over generated keys, each through a real compile).
"""
from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from conftest import gate_import

pd = gate_import("pandas")

import m4_kernels as K  # noqa: E402
from m3_common import engine_env  # noqa: E402,F401
from pythscribe.runtime import abi as rabi  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
ATTRS = REPO / "crates" / "pyths_codegen_wasm" / "src" / "series_attrs.txt"


def pinned_attrs(text: str | None = None) -> set[str]:
    text = ATTRS.read_text(encoding="utf-8") if text is None else text
    return {ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")}


def uncovered(pinned: set[str]) -> set[str]:
    """The live public `pandas.Series` attributes the pinned list misses (each a silent-wrong `row.<attr>`)."""
    return {n for n in dir(pd.Series) if not n.startswith("_")} - pinned


def over_refused(pinned: set[str]) -> set[str]:
    """The pinned names the LIVE pandas.Series lacks (each a static refusal where pandas reads the column)."""
    return pinned - {n for n in dir(pd.Series) if not n.startswith("_")}


def host_unrefused(names: set[str]) -> set[str]:
    """The live attribute names the host decision admits as a column (each a silent-wrong `row.<attr>`)."""
    from pythscribe.data import engine as E

    return {n for n in names if E.row_attribute_collision("k", [n]) is None}


def test_the_series_attribute_list_covers_the_live_pandas(monkeypatch):
    assert not over_refused(pinned_attrs()), sorted(over_refused(pinned_attrs()))
    # control: a list holding a name the live Series lacks is RED
    assert over_refused(pinned_attrs() | {"no_such_series_attribute"}) == {"no_such_series_attribute"}
    # every live public attribute is refused: statically by the list, or by the host against the live class
    assert not host_unrefused(uncovered(pinned_attrs())), sorted(host_unrefused(uncovered(pinned_attrs())))
    assert not host_unrefused(set(pinned_attrs()))
    # control: the host decision skipped leaves every live attribute the list does not hold unrefused (RED)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "row_attr_host_unchecked")
    assert host_unrefused(uncovered(pinned_attrs())) == uncovered(pinned_attrs()) != set()


def test_the_projection_query_is_the_compilers(engine_env):
    from pythscribe.data import engine as E

    assert E.project_kernel(*E.udf_for(K.clean_row)._unit()) == (["price", "qty"], 0)
    assert E.project_kernel(*E.udf_for(K.gt_k)._unit()) == (["a"], 1)
    assert E.project_kernel(*E.udf_for(K.int_key)._unit()) == ([0], 0)
    assert E.project_kernel(*E.udf_for(K.one)._unit()) == ([], 0)
    from pythscribe.decorators import WasmEngineRefusal

    for f, reason in ((K.attr_name, "row-attribute-collision"), (K.escapes, "row-access-not-projected")):
        with pytest.raises(WasmEngineRefusal) as ei:
            E.project_kernel(*E.udf_for(f)._unit())
        assert ei.value.reason == reason


def _module_row_params(tmp_path, key) -> list[str]:
    """Compile `def f(row) -> int: return row[<key>]` for the Python-spelled field and read the module's row."""
    import subprocess

    from m3_common import release_pyths
    from pythscribe.data import engine as E

    src = f"def f(row) -> int:\n    return row[{key!r}]\n"
    spelled = rabi.row_field_spelling(key, ("int", ""))
    ps = tmp_path / "k.ps"
    ps.write_bytes(src.encode("utf-8"))
    pyths = release_pyths()
    proc = subprocess.run([str(pyths), "compile", str(ps), "--target", "wasm", "--engine", f"f@row:{spelled}",
                           "-o", str(tmp_path / "k.js"), "--quiet", "--force"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    assert proc.returncode == 0, (key, spelled, proc.stderr)
    row = rabi.exports_table(rabi.read_abi_section((tmp_path / "k.wasm").read_bytes()))["__pyths_batch_f"]
    assert E.project_kernel("f", src)[0] == [key]  # the projection reads the same key back
    return row["params"]


@pytest.mark.parametrize("key", ["a", 'q"t', "back\\slash", "new\nline", "tab\there", "é", "\x7f", " ",
                                 "semi;colon", "brack]: et", "\U0001f600", "", 0, -1, 2 ** 62])
def test_the_key_spelling_is_one_contract(engine_env, tmp_path, key):
    spelled = rabi.row_field_spelling(key, ("int", ""))
    assert _module_row_params(tmp_path, key) == [spelled]
    assert rabi.parse_row_field(spelled) == (key, ("int", ""))


KEYS = st.one_of(st.text(st.characters(blacklist_categories=("Cs",)), max_size=6), st.integers(-(2 ** 63), 2 ** 63 - 1))


@settings(max_examples=40, derandomize=True, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(KEYS)
def test_the_key_spelling_pbt(engine_env, tmp_path_factory, key):
    tmp = tmp_path_factory.mktemp("key")
    assert _module_row_params(tmp, key) == [rabi.row_field_spelling(key, ("int", ""))]


@pytest.mark.parametrize("bad", ['row["a"]:int', "row['a']: int", 'row["\\u00e9"]: int', "row[01]: int",
                                 "row[1.5]: int", "row[true]: int", 'row["a"]: float | nan', "row[]: int"])
def test_a_non_canonical_field_spelling_is_refused(bad):
    assert rabi.parse_row_field(bad) is None
