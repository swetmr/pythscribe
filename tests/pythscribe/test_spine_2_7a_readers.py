"""Spine 2.7a M-D (`plans/PLAN_spine_2_7a.md` §1.8-§1.11, §5 M-D; validation V-GW-3 (ii)(iii)(iv)(vi)(vii)):
the pip readers of the module's `exports` row -- THE one writer of lane truth.

Every host derives the write-back set W, the descriptors and the `frozen` arm from the row the compiler wrote
into the bytes the manifest's sha256 covers (`runtime.abi.exports_rows`, `ServerKernel.exports_table`,
`runtime.effective_write_back`, the decorator's bind, the Gradio clients, the three `list_buffer.mjs` shims).
The caller's set is an INPUT, never W.

SPOTs run through the SHIPPED path (the fresh release `pyths`, the shipped runtime / shim), values against the
`py -3.14` oracle. Each gate's paired NEGATIVE CONTROL is a named fault that turns its leg RED:
  pip (`PYTHSCRIBE_TEST_FAULT`): skip_write_back, caller_declared_lanes, table_less_batch,
    table_less_descriptors_trusted, valtype_map_unbound, aliasing_guard_caller_set,
    readonly_writeback_post_invoke (#493b Mb1a deleted the frozen-arm levers with the arm);
  compiler (`pyths --test-fault`, the test-faults binary): mutates_narrow_trusted (k), mutates_misses_augassign
    (h), abi_rows_dropped (the pre-2.7a table-less emission);
  shim (harness-served, the V-EH-M pattern): shim_readback_caller_model.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from _dev_tree import present
from conftest import REPO, gate, gate_node, oracle_314
from _abi_helpers import rewrite_abi_section, rewrite_artifact, stamped_probe_from_wat

from pythscribe import binding_of
from pythscribe.build import BuildError, build_module, find_pyths
from pythscribe.runtime import abi as rabi

wt = pytest.importorskip("wasmtime")
import pythscribe.runtime as rt  # noqa: E402

ORACLE = REPO / "tests" / "fixtures" / "spine_2_7a" / "list_param_oracle.json"
SHIMS = [REPO / "pythscribe" / "ffi" / "list_buffer.mjs",
         REPO / "pythscribe" / "gradio" / "wasm_function" / "frontend" / "list_buffer.mjs",
         REPO / "pythscribe" / "streamlit" / "wasm_component" / "list_buffer.mjs"]


# ------------------------------------------------------------------------------------------------ helpers
def _spot(name: str) -> dict:
    doc = json.loads(ORACLE.read_text(encoding="utf-8"))
    assert doc["oracle"] == "CPython 3.14"
    return {k["id"].split(":", 1)[1]: k for k in doc["kernels"] if k["kind"] == "spot"}[name]


def _pyths() -> Path:
    try:
        return find_pyths()
    except BuildError as e:
        gate(False, str(e))
        raise


def _tf_pyths() -> Path:
    cand = os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS") or str(
        REPO / "target" / "test-faults" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    gate(Path(cand).is_file(), f"the test-faults pyths is a REQUIRED oracle for the RED controls: {cand}")
    return Path(cand)


def _compile(src: str, work: Path, stem: str, *, pyths: Path | None = None, fault: str | None = None) -> bytes:
    work.mkdir(parents=True, exist_ok=True)
    p = work / f"{stem}.ps"
    p.write_text(src, encoding="utf-8")
    out = work / f"{stem}.wasm"
    cmd = [str(pyths or _pyths())] + (["--test-fault", fault] if fault else []) + ["compile", str(p), "--target", "wasm", "-o", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, f"{stem} (fault={fault}): {r.stderr[-800:]}"
    return out.read_bytes()


def _cpython(src: str, fn: str, args: list) -> dict:
    """The `py -3.14` oracle: the kernel's return value (or exception type) and every argument after the call."""
    prog = (src + "\nimport json, sys\nargs = json.loads(sys.argv[1])\n"
            f"try:\n    v = {{'ok': True, 'value': {fn}(*args)}}\n"
            "except Exception as e:\n    v = {'ok': False, 'exc': type(e).__name__}\n"
            "v['args'] = args\nprint(json.dumps(v))\n")
    r = subprocess.run([*oracle_314(), "-c", prog, json.dumps(args)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _raw(k, fn: str, args: list, **kw) -> dict:
    try:
        v = {"ok": True, "value": k.call(fn, None, args, **kw).value}
    except rt.ServerFfiError:
        raise  # a refusal is never a CPython outcome
    except Exception as e:  # noqa: BLE001 -- a mapped Python-level raise (status channel)
        v = {"ok": False, "exc": type(e).__name__}
    v["args"] = args
    return v


def _module(tmp_path: Path, body: str, stem: str):
    """Build `body` (top-level @wasm kernels) with the shipped build and import it (artifacts beside it)."""
    d = tmp_path / stem
    d.mkdir(parents=True, exist_ok=True)
    src = d / f"{stem}.py"
    src.write_text("from __future__ import annotations\nfrom typing import List\nfrom pythscribe import wasm\n\n" + body, encoding="utf-8")
    _pyths()
    build_module(src, quiet=True)
    from conftest import import_module_from
    return src, import_module_from(src, f"{stem}_{abs(hash(str(tmp_path))) % 10**8}")


def _verify(adir: Path):
    """`artifacts.verify` with the manifest's own source sha (integrity only; the test observes the lanes)."""
    from pythscribe.artifacts import verify
    m = json.loads((adir / "manifest.json").read_text(encoding="utf-8"))
    return verify(adir, function=m["function"], expected_source_sha256=m["source_sha256"])


def _decorated(src_text: str, fn: str) -> str:
    """Decorate the kernel `fn` of a single-function oracle source with `@wasm` (the build compiles ONLY the
    decorated def, so a SPOT with helpers is driven through the raw API instead)."""
    assert src_text.count("\ndef ") == 0 and src_text.startswith(f"def {fn}("), f"{fn}: not a single-function SPOT"
    return "@wasm\n" + src_text


# ======================================================================== §1.8 pure readers (no compile)
def _row(**kw):
    base = {"name": "f", "kind": "scalar", "kernel": "K1", "params": ["list[int]", "int"], "returns": "int",
            "mutates": [0], "mutates_reason": None, "frozen": False, "numrepr": None}
    base.update(kw)
    return base


def _section(*rows, **extra):
    return {**rabi.expected_contract(), "compiler": "x", "history": [], **extra, "exports": list(rows)}


def test_exports_rows_accepts_a_wellformed_table_and_none_for_table_less():
    assert rabi.exports_rows(_section(_row()))[0]["mutates"] == [0]
    assert rabi.exports_rows({**rabi.expected_contract()}) is None  # v0.2.9: no `exports` field


@pytest.mark.parametrize("bad,why", [
    (dict(mutates=[1]), "non-list/Array param"),
    (dict(params=["list[int]", "list[int]"], mutates=[1, 0]), "not sorted"),
    (dict(mutates=[True]), "list of ints"),
    (dict(params=["list[int]", "list[int]"], mutates=[0], mutates_reason="Alias: x"), "conservative"),  # §1.3 edited section
    (dict(frozen=True), "the `frozen` column must be `false`"),  # #493b Mb1a TO-B6: the column is a constant `False` (NC-B56; relprep0210a dropped the id from the text)
    (dict(params=["Array[float64, 1]"], mutates=[], frozen=True), "the `frozen` column must be `false`"),
    (dict(kind="vector"), "unknown `kind`"),
    (dict(frozen=1), "must be a bool"),  # the TYPE check fires first (an int is not the constant `false`)
])
def test_exports_rows_refuses_an_invariant_violating_row(bad, why):
    with pytest.raises(rabi.AbiMismatchError, match=why) as ei:
        rabi.exports_rows(_section(_row(**bad)))
    assert ei.value.field == "exports"


def test_exports_rows_refuses_duplicates_extra_fields_and_tabled_only_fields_on_a_table_less_section():
    with pytest.raises(rabi.AbiMismatchError, match="duplicate"):
        rabi.exports_rows(_section(_row(), _row()))
    with pytest.raises(rabi.AbiMismatchError, match="expected exactly"):
        rabi.exports_rows(_section({**_row(), "lane": "wasm"}))
    with pytest.raises(rabi.AbiMismatchError, match="arrow_layout"):
        rabi.exports_rows({**rabi.expected_contract(), "arrow_layout": "a1"})


@pytest.mark.parametrize("row,read_back,want", [
    (None, [1], {1}),                                   # table-less: the caller's set (v0.2.9)
    (None, None, set()),
    (_row(params=["Array[float64, 1]", "int"], mutates=[0]), None, {0}),  # B1: an Array row = the same rule
    (_row(params=["Array[float64, 1]", "int"], mutates=[0]), [0], {0}),
    (_row(), None, {0}),                                # None -> the row
    (_row(), [0], {0}),
    (_row(params=["list[int]", "list[int]"], mutates=[]), [0], {0}),   # [0] vs [] -> admitted, union
    (_row(params=["list[int]", "list[int]"], mutates=[0]), [0, 1], {0, 1}),
])
def test_effective_write_back_spots(row, read_back, want):
    assert rt.effective_write_back(row, read_back) == frozenset(want)


@pytest.mark.parametrize("row,read_back", [
    (_row(), []),                                       # [] vs [0]: drops 0
    (_row(params=["Array[float64, 1]", "int"], mutates=[0]), []),  # B1: an Array row too
    (_row(params=["list[int]", "list[int]"], mutates=[0]), [1]),  # [1] vs [0]: drops 0
    (_row(params=["list[int]", "list[int]"], mutates=[0, 1], mutates_reason="Alias: x"), [0]),
])
def test_effective_write_back_refuses_a_set_that_drops_a_row_index(row, read_back):
    f = rt.effective_write_back(row, read_back)
    assert isinstance(f, rt.Finding) and f.finding == "read-back-mismatch", f


# ======================================================================== shipped modules: the call lanes
KSRC = textwrap.dedent("""\
    def half(x: int) -> float:
        return x / 2

    def flag(b: bool) -> int:
        return 1 if b else 0

    def bump(xs: list[int]) -> int:
        xs[0] = 9
        return 0

    def ro2(xs: list[int], ys: list[int]) -> int:
        return xs[0] + ys[0]

    def nothing(x: int) -> None:
        y = x

    def arr(a: Array[float64, 1], s: float) -> float:
        return a[0] * s

    def scale(a: Array[float64, 1], out: Array[float64, 1]) -> int:
        out[0] = a[0] * 2.0
        return 0
""")


@pytest.fixture(scope="module")
def kmod(tmp_path_factory):
    work = tmp_path_factory.mktemp("spine_2_7a_md")
    data = _compile(KSRC, work, "k")
    return work, data


def test_ii_read_back_legs_through_the_shipped_call(kmod):
    _, data = kmod
    k = rt.ServerKernel(data, name="k")
    for rb, want in ((None, [9, 2]), ([0], [9, 2])):
        xs = [1, 2]
        k.call("bump", None, [xs], read_back=rb)
        assert xs == want, rb
    with pytest.raises(rt.BoundaryFinding, match="read-back-mismatch"):
        k.call("bump", None, [[1, 2]], read_back=[])      # `()` on a mutating row is refused, never a no-write call
    xs, ys = [1], [2]
    assert k.call("ro2", None, [xs, ys], read_back=[0]).value == 3  # a superset of `[]` is admitted (union)
    assert k.call("ro2", None, [[1], [2]], read_back=()).value == 3  # `()` stays legal on a non-mutating row


def test_ii_descriptor_legs_are_checked_against_the_row(kmod):
    _, data = kmod
    k = rt.ServerKernel(data, name="k")
    assert k.call("half", None, [3]).value == 1.5 and k.call("half", ["int"], [3], return_type="float").value == 1.5
    with pytest.raises(rt.BoundaryFinding, match="return-type-mismatch"):
        k.call("half", ["int"], [3], return_type="int")
    with pytest.raises(rt.BoundaryFinding, match="param-types-mismatch"):
        k.call("half", ["float"], [3.0])
    with pytest.raises(rt.BoundaryFinding, match="frozen-bit-mismatch"):
        k.call("half", None, [3], frozen=True)
    import numpy as np
    assert k.call("arr", ["Array[float64]", "float"], [np.array([3.0]), 2.0]).value == 6.0  # `Array[float64]` == `, 1]`


def test_control_b_caller_declared_lanes_admits_what_the_row_refuses(kmod, monkeypatch):
    _, data = kmod
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "caller_declared_lanes")
    k = rt.ServerKernel(data, name="k")
    xs = [1, 2]
    k.call("bump", None, [xs], read_back=[])  # RED: the dropping set is trusted -> the write is LOST
    assert xs == [1, 2]
    assert k.call("half", ["int"], [3], return_type="int").value == 1  # RED: int(1.5) at a float row


FROZEN_SRC = "def scale(a: Array[float64, 1], out: Array[float64, 1]) -> int:\n    out[0] = a[0] * 2.0\n    return 0\n"
FROZEN_ORACLE = "def scale(a, out):\n    out[0] = a[0] * 2.0\n    return 0\n"


def test_b1_array_mutating_row_writes_back_its_declared_set_by_default(kmod):
    """Review r1 B1 (#493b Mb1a: the row's `frozen` column is a constant False): on an ARRAY row with
    `mutates = [1]`, `read_back=None` (the default) writes back the row's set -- CPython's `out = [4.0]` -- and a
    dropping set (`()`) is refused, exactly as on a scalar/list row. RED on be76e8a0."""
    np = pytest.importorskip("numpy")
    _, data = kmod
    k = rt.ServerKernel(data, name="k")
    row = k.exports_table["scale"]
    assert row["frozen"] is False and row["mutates"] == [1]
    want = _cpython(FROZEN_ORACLE, "scale", [[2.0], [0.0]])["args"][1]  # [4.0]
    out = np.zeros(1)
    k.call("scale", None, [np.array([2.0]), out])
    assert out.tolist() == want
    with pytest.raises(rt.BoundaryFinding, match="read-back-mismatch"):
        k.call("scale", None, [np.array([2.0]), np.zeros(1)], read_back=())
    out = np.zeros(1)
    k.call("scale", None, [np.array([2.0]), out], read_back=[1])  # an explicit superset: BASE's own call shape
    assert out.tolist() == want


CONS2D_SRC = ("def t2(a: Array[float64, 2], out: Array[float64, 2]) -> int:" + chr(10) + "    tmp = a" + chr(10)
              + "    for i in range(a.shape[0]):" + chr(10)
              + "        out[i][0] = tmp[i][0] + 1.0" + chr(10) + "    return 0" + chr(10))
SHAPE2D_SRC = ("def s2(a: Array[float64, 2], out: Array[float64, 2]) -> int:" + chr(10) + "    for i in range(a.shape[0]):" + chr(10)
               + "        out[i][0] = a[i][0] + 1.0" + chr(10) + "    return 0" + chr(10))


def test_b1_conservative_array_row_follows_the_one_rule(tmp_path):
    """#493b Mb1a (TO-B6): a 2-D kernel that ALIASES its input (`tmp = a`, a D.28 TRANSFER the admission keeps)
    is an `Alias` escape of the write-back analysis, so its row is conservative (every Array param). With no
    frozen arm the ONE rule applies: `read_back=None` writes back the whole row (the over-copy of `a` is
    value-neutral, equal to CPython) and an EXPLICIT caller set that DROPS a row index (`[1]` drops 0) is
    `read-back-mismatch`, refused before the call (the former frozen BASE exception is gone)."""
    np = pytest.importorskip("numpy")
    k = rt.ServerKernel(_compile(CONS2D_SRC, tmp_path, "t2"), name="t2")
    row = k.exports_table["t2"]
    assert not row["frozen"] and row["mutates"] == [0, 1] and row["mutates_reason"].startswith("Alias")
    a, out = np.array([[1.0], [2.0]]), np.zeros((2, 1))
    k.call("t2", None, [a, out])
    assert out.tolist() == [[2.0], [3.0]] and a.tolist() == [[1.0], [2.0]]
    with pytest.raises(rt.BoundaryFinding, match="read-back-mismatch"):
        k.call("t2", None, [np.array([[1.0], [2.0]]), np.zeros((2, 1))], read_back=[1])


def test_b1_shape_read_is_a_header_read_not_an_escape(tmp_path):
    """#493b Mb1a (the spine 2.7a M-D exception retired): `a.shape[k]` on an Array param is a HEADER read (the
    D.28 FORM), not an `Attribute` escape -- the row is EXACT (`mutates=[1]`), so the explicit caller set
    `read_back=[1]` that v0.2.9's frozen BASE arm accepted is accepted by the ONE rule too. Paired with the
    alias row above (the conservative class is still produced where a real alias exists)."""
    np = pytest.importorskip("numpy")
    k = rt.ServerKernel(_compile(SHAPE2D_SRC, tmp_path, "s2"), name="s2")
    row = k.exports_table["s2"]
    assert not row["frozen"] and row["mutates"] == [1] and row["mutates_reason"] is None, row
    a, out = np.array([[1.0], [2.0]]), np.zeros((2, 1))
    k.call("s2", None, [a, out], read_back=[1])
    assert out.tolist() == [[2.0], [3.0]] and a.tolist() == [[1.0], [2.0]]


def test_b1_array_wrapper_binds_the_row(tmp_path):
    """#493b Mb1a: the wrapper on an ARRAY row binds W = the row (the ONE rule; the row is the authority); the
    bind-time guard requires the row to COVER Python's set, and a wider row is admitted like any other row (the
    former frozen "must EQUAL BASE" exception is gone with the arm)."""
    np = pytest.importorskip("numpy")
    src, mod = _module(tmp_path, "@wasm\n" + FROZEN_SRC, "b1w")
    b = binding_of(mod.scale)
    assert b.mode == "server" and b.row["frozen"] is False and list(b._wb) == [1] == b.row["mutates"]
    out = np.zeros(1)
    mod.scale(np.array([2.0]), out)
    assert out.tolist() == [4.0] and b.server_runs() == 1
    from pythscribe.decorators import _list_use_verdict
    b.row = {**b.row, "mutates": [0, 1]}  # a row wider than Python's set: covered, admitted
    assert _list_use_verdict(b) is None


def test_control_skip_write_back_loses_the_rows_write(kmod, monkeypatch):
    _, data = kmod
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "skip_write_back")
    xs = [1, 2]
    rt.ServerKernel(data, name="k").call("bump", None, [xs])
    assert xs == [1, 2]  # RED vs CPython [9, 2]


# -------------------------------------------------------------------------------- the valtype-map binding (n)
VALTYPE_SRC = textwrap.dedent("""\
    def p_int(x: int) -> int:
        return x

    def p_float(x: float) -> float:
        return x

    def p_bool(x: bool) -> bool:
        return x

    def p_list(xs: list[int]) -> int:
        return xs[0]

    def p_arr(a: Array[float64, 1]) -> float:
        return a[0]

    def p_none(x: int) -> None:
        y = x
""")


def _valtype_problems(data: bytes) -> list[str]:
    m = wt.Module(wt.Engine(), data)
    rows = rabi.exports_table(rabi.read_abi_section(data))
    bad = []
    for e in m.exports:
        if not isinstance(e.type, wt.FuncType) or e.name not in rows:
            continue
        row = rows[e.name]
        got = ([str(p) for p in e.type.params], [str(r) for r in e.type.results])
        want = ([rabi.descriptor_valtype(p) for p in row["params"]], rabi.return_valtypes(row["returns"]))
        if got != want:
            bad.append(f"{e.name}: {row['params']} -> {row['returns']} maps to {want}, FuncType {got}")
    return bad


def test_n_valtype_map_equals_every_descriptors_functype(tmp_path):
    data = _compile(VALTYPE_SRC, tmp_path, "vt")
    rows = rabi.exports_table(rabi.read_abi_section(data))
    assert {r["params"][0] for r in rows.values()} == {"int", "float", "bool", "list[int]", "Array[float64, 1]"}
    assert rows["p_none"]["returns"] == "None"
    assert _valtype_problems(data) == []


def test_control_n_valtype_map_unbound_is_red_on_bool(tmp_path, monkeypatch):
    data = _compile(VALTYPE_SRC, tmp_path, "vt")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "valtype_map_unbound")
    assert any(p.startswith("p_bool") for p in _valtype_problems(data))
    with pytest.raises(rabi.AbiMismatchError, match="FuncType"):
        rt.ServerKernel(data, name="vt")  # the construction cross-check goes RED through the same map


@pytest.mark.xfail(strict=True, reason="`str` params are not WASM-admitted yet (the full-Unicode host `str` lane); "
                                       "the map says i32 -- this leg turns GREEN when the lane lands")
def test_n_valtype_str_lane(tmp_path):
    data = _compile("def s(t: str) -> int:\n    return 1\n", tmp_path, "s")
    assert "s" in rabi.exports_table(rabi.read_abi_section(data))


# ------------------------------------------------------------------- (iii) the table-less (v0.2.9) contract
def _tableless(data: bytes) -> bytes:
    return rewrite_abi_section(data, exports=None)


def test_iii_table_less_form_is_the_pre_2_7a_emission(tmp_path):
    """The table-less fixture IS what a pre-2.7a compiler emits: the test-faults `abi_rows_dropped` compiler
    (the M-B lever that writes the rows-less `abi_section_json()`) gives the same section payload."""
    src = "def half(x: int) -> float:\n    return x / 2\n"
    ours = rabi.find_custom_sections(_tableless(_compile(src, tmp_path, "h")), rabi.ABI_SECTION_NAME)
    old = rabi.find_custom_sections(_compile(src, tmp_path / "tf", "h", pyths=_tf_pyths(), fault="abi_rows_dropped"),
                                    rabi.ABI_SECTION_NAME)
    assert json.loads(ours[0]) == json.loads(old[0]) and "exports" not in json.loads(old[0])


def test_iii_table_less_artifact_keeps_the_v029_contract(tmp_path):
    src, mod = _module(tmp_path, "@wasm\ndef half(x: int) -> float:\n    return x / 2\n\n"
                                 "@wasm\ndef flag(b: bool) -> int:\n    return 1 if b else 0\n", "v029")
    from pythscribe.artifacts import verify
    adirs = {n: src.parent / "__pythscribe__" / n for n in ("half", "flag")}
    for n, d in adirs.items():
        rewrite_artifact(d, wasm_bytes=_tableless((d / f"{n}.wasm").read_bytes()))
    info = _verify(adirs["half"])  # integrity unchanged
    k = rt.ServerKernel.from_artifact(info)
    assert k.exports_table is None
    assert k.call("half", ["int"], [3], return_type="float").value == 1.5
    for args, kw, finding in ((["int"], {"return_type": "int"}, "return-type-mismatch"),
                              (["float"], {"return_type": "float"}, "param-types-mismatch"),
                              (["int", "int"], {"return_type": "float"}, "param-types-mismatch"),
                              (None, {"return_type": "float"}, "table-missing"),
                              (["int"], {}, "table-missing")):
        with pytest.raises(rt.BoundaryFinding, match=finding) as ei:
            k.call("half", args, [3] if args is None or len(args) == 1 else [3, 4], **kw)
        if args == ["int"] and not kw:
            assert "return_type=" in str(ei.value)
    kf = rt.ServerKernel.from_artifact(_verify(adirs["flag"]))
    assert kf.call("flag", ["bool"], [True], return_type="int").value == 1
    with pytest.raises(rt.BoundaryFinding, match="param-types-mismatch"):
        kf.call("flag", ["int"], [1], return_type="int")


def test_control_i_table_less_descriptors_trusted(tmp_path, monkeypatch):
    data = _tableless(_compile("def half(x: int) -> float:\n    return x / 2\n", tmp_path, "h"))
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "table_less_descriptors_trusted")
    assert rt.ServerKernel(data, name="h").call("half", ["int"], [3], return_type="int").value == 1  # RED: int(1.5)


BATCH_WAT = '(module (memory (export "memory") 1) (func (export "__pyths_batch_f") (param i32 i32) (result i32) (i32.const 0))'


def test_iii_table_less_batch_export_is_refused_at_construction(monkeypatch):
    data = stamped_probe_from_wat(BATCH_WAT + ")")
    with pytest.raises(rabi.AbiMismatchError, match="batch") as ei:
        rt.ServerKernel(data, name="batch")
    assert ei.value.field == "exports"
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "table_less_batch")
    rt.ServerKernel(data, name="batch")  # control (e): RED -- the batch export constructs on the caller's guess


# ------------------------------------------------------------------------- (iv) four constructors, edited rows
def test_iv_every_constructor_binds_the_same_table(kmod, tmp_path):
    work, data = kmod
    p = work / "k.wasm"
    src, _ = _module(tmp_path, "@wasm\ndef bump(xs: list[int]) -> int:\n    xs[0] = 9\n    return 0\n", "iv")
    from pythscribe.artifacts import verify
    info = _verify(src.parent / "__pythscribe__" / "bump")
    tables = [rt.ServerKernel(data).exports_table, rt.ServerKernel.from_wasm(p).exports_table,
              rt.ServerKernel.from_wasm(data).exports_table]
    assert tables[0] == tables[1] == tables[2] and set(tables[0]) >= {"bump", "half", "arr"}
    assert rt.ServerKernel.from_artifact(info).exports_table["bump"] == tables[0]["bump"]


def _edit_row(data: bytes, name: str, **kw) -> bytes:
    rows = rabi.read_abi_section(data)["exports"]
    return rewrite_abi_section(data, exports=[{**r, **kw} if r["name"] == name else r for r in rows])


def test_iv_an_edited_section_is_refused_before_any_call(kmod, monkeypatch):
    _, data = kmod
    calls = []
    real = rt._status.settle
    monkeypatch.setattr(rt._status, "settle", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    for edit, why in ((dict(params=["int", "int"]), "FuncType"),
                      (dict(mutates_reason="Alias: forged", mutates=[]), "conservative"),
                      (dict(mutates=[]), None),          # a narrowed row is self-consistent: constructs ...
                      # spine M3 replaced 2.7a's fail-closed batch arm by the batch-row rule: a scalar export
                      # edited to `kind: batch` is refused by it (wrong name / FuncType)
                      (dict(kind="batch"), r"not `__pyths_batch_\*`")):
        bad = _edit_row(data, "half" if "params" in edit or "kind" in edit else "bump", **edit)
        if why is None:
            rt.ServerKernel(bad, name="edited")  # (§1.3 binds only reasoned rows; an unreasoned narrowing is (G))
            continue
        with pytest.raises(rabi.AbiMismatchError, match=why) as ei:
            rt.ServerKernel(bad, name="edited")
        assert ei.value.field == "exports"
    rows = rabi.read_abi_section(data)["exports"]
    for missing in (rows[1:], rows + [{**rows[0], "name": "ghost"}]):
        with pytest.raises(rabi.AbiMismatchError, match="does not match the module's exports"):
            rt.ServerKernel(rewrite_abi_section(data, exports=missing), name="rows")
    assert calls == []


# -------------------------------------------------------------------------------------- CG-1 aliasing, ONE W
ALIAS_SRC = "def k(xs: list[int], ys: list[int]) -> int:\n    xs[0] = ys[0] + 1\n    return ys[0]\n"


def test_cg1_aliasing_guard_reads_the_rows_w(tmp_path, monkeypatch):
    data = _compile(ALIAS_SRC, tmp_path, "al")
    a = [1]
    with pytest.raises(rt.PythscribeAliasingError):
        rt.ServerKernel(data, name="al").call("k", None, [a, a])  # read_back omitted: W = the row {0}
    assert _cpython(ALIAS_SRC, "k", [[1]]) is not None
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "aliasing_guard_caller_set")
    a = [1]
    got = rt.ServerKernel(data, name="al").call("k", None, [a, a]).value
    oracle_src = ALIAS_SRC + "a = [1]\nprint(k(a, a), a)\n"
    want = subprocess.run([*oracle_314(), "-c", oracle_src], capture_output=True, text=True, timeout=60).stdout.split()
    assert (str(got), str(a).replace(" ", "")) != (want[0], want[1])  # RED: silent last-writer-wins vs CPython


# ----------------------------------------------------------------------------- CG-5 writability before invoke
def test_cg5_read_only_out_buffer_refused_before_the_invoke(kmod, monkeypatch):
    np = pytest.importorskip("numpy")
    _, data = kmod
    calls = []
    real = rt._status.settle
    monkeypatch.setattr(rt._status, "settle", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    out = np.zeros(1)
    out.flags.writeable = False
    k = rt.ServerKernel(data, name="k")
    with pytest.raises(rt._ab.ArrayMarshalError, match="before the call"):
        k.call("scale", None, [np.array([2.0]), out], read_back=[1])
    assert calls == []  # invokes +0
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "readonly_writeback_post_invoke")
    with pytest.raises(rt._ab.ArrayMarshalError):
        rt.ServerKernel(data, name="k").call("scale", None, [np.array([2.0]), out], read_back=[1])
    assert calls == [1]  # RED: discovered only after the kernel ran


# ------------------------------------------------------------- TO-3 / TO-5 + the escape SPOTs, raw API vs CPython
@pytest.mark.parametrize("spot,args", [
    ("dot", [[2.0, 1.0], [3.0, 1.0]]),            # TO-3: CallArg -> [0, 1]
    ("call_w_raise", [[1, 2], [3, 4]]),           # TO-5: raises after a partial write
    ("alias_w", [[1, 2]]),
    ("box_w", [[1, 2], 5]),
    ("call_w", None),
    ("bump_aug", [[1, 2]]),
    ("reverse_list", [[1, 2, 3], [0, 0, 0], 3]),
    ("alias_List_int", [[1, 2]]),
    ("shadow_len", [[1, 2]]),
])
def test_raw_call_read_back_none_equals_cpython(spot, args, tmp_path):
    k = _spot(spot)
    if args is None:
        args = [[1, 2]]
    data = _compile(k["source"], tmp_path, spot)
    srv = rt.ServerKernel(data, name=spot)
    row = srv.exports_table[k["fn"]]
    want = _cpython(k["source"].replace("List[int]", "list[int]"), k["fn"], json.loads(json.dumps(args)))
    got = _raw(srv, k["fn"], json.loads(json.dumps(args)))
    assert got == want, (spot, row, got, want)
    if spot in ("dot", "call_w_raise"):
        assert row["mutates"] == [0, 1] and row["mutates_reason"].startswith("CallArg")
    if row["mutates_reason"] is not None:  # an escaping (incl. RS-declared) row: the raw W is EVERY list param
        all_idx = [i for i, t in enumerate(row["params"]) if t.startswith(("list[", "Array["))]
        assert srv._resolve_lanes(k["fn"], None, None, None, None)[2] == all_idx


@pytest.mark.parametrize("fault,spot,args", [("mutates_narrow_trusted", "alias_w", [[1, 2]]),
                                             ("mutates_misses_augassign", "bump_aug", [[1, 2]])])
def test_control_k_h_compiler_narrowing_is_red_on_the_raw_value(fault, spot, args, tmp_path):
    k = _spot(spot)
    data = _compile(k["source"], tmp_path, spot, pyths=_tf_pyths(), fault=fault)
    got = _raw(rt.ServerKernel(data, name=spot), k["fn"], json.loads(json.dumps(args)))
    assert got != _cpython(k["source"], k["fn"], json.loads(json.dumps(args)))  # RED: the stale list (k)/(h)


# ============================================================ (vi) the wrapper: row-keyed mode + the drift guard
ESCAPE_FREE = ("reverse_list", "edit_distance", "bump", "bump_aug", "dot2", "iter_ok")
# the RS-declared kernel the compiler ADMITS as a single decorated def (rs_declaration.json); the shipped
# `shadow_len` needs its module-level helper, which a decorated kernel's source does not carry -- it is driven
# through the raw API below (`test_raw_call_read_back_none_equals_cpython`)
DECLARED_RS = ("alias_List_int",)


@pytest.mark.parametrize("spot", ESCAPE_FREE)
def test_vi_guard_green_on_every_escape_free_kernel(spot, tmp_path):
    k = _spot(spot)
    _, mod = _module(tmp_path, _decorated(k["source"], k["fn"]), spot)
    b = binding_of(getattr(mod, k["fn"]))
    assert b.mode == "server", (spot, b.mode_reason)
    assert b.tabled and b.row["mutates_reason"] is None and list(b._wb) == b.row["mutates"] == sorted(k["PY"])


@pytest.mark.parametrize("spot", DECLARED_RS)
def test_vi_declared_rs_kernel_is_refused_server_mode_and_runs_python(spot, tmp_path):
    k = _spot(spot)
    _, mod = _module(tmp_path, _decorated(k["source"], k["fn"]), spot)
    fn = getattr(mod, k["fn"])
    b = binding_of(fn)
    assert k["py"] and b.list_use_problem is None  # Python admits it ...
    assert b.mode != "server" and "exports row names an escape" in b.mode_reason, b.mode_reason  # ... the row does not
    with pytest.raises(Exception, match="server path not bound"):
        b.run_server([1, 2])
    xs = [1, 2]
    fn(xs)
    want = _cpython(k["source"].replace("List[int]", "list[int]"), k["fn"], [[1, 2]])
    assert xs == want["args"][0] and b.server_runs() == 0  # the Python body ran: CPython's value
    src2 = '@wasm(mode="server")' + chr(10) + k["source"]
    with pytest.raises(Exception, match="exports row names an escape"):
        _module(tmp_path / "srv", src2, spot + "_srv")


@pytest.mark.parametrize("fault,spot", [("mutates_narrow_trusted", "alias_w"), ("mutates_misses_augassign", "bump_aug")])
def test_vi_drift_guard_refuses_a_narrowing_compiler_at_bind(fault, spot, tmp_path):
    """The bind-time (G) guard: `not py and Ok` (k) / `Ok and mutates does not cover PY` (h) is a LOUD
    `read-back-mismatch` at bind -- the Python body runs, never a silently stale list. The compiler faults
    are the guard's levers; the clean build of the same kernel binds (paired positive)."""
    k = _spot(spot)
    src, _ = _module(tmp_path, _decorated(k["source"], k["fn"]), spot)
    adir = src.parent / "__pythscribe__" / k["fn"]
    ps = (adir / f"{k['fn']}.ps").read_text(encoding="utf-8")
    rewrite_artifact(adir, wasm_bytes=_compile(ps, tmp_path / "tf", k["fn"], pyths=_tf_pyths(), fault=fault))
    from conftest import import_module_from
    mod = import_module_from(src, f"{spot}_drift")
    b = binding_of(getattr(mod, k["fn"]))
    assert b.mode != "server" and "read-back-mismatch" in b.mode_reason, b.mode_reason
    xs = [1, 2]
    getattr(mod, k["fn"])(xs)
    assert xs == _cpython(k["source"], k["fn"], [[1, 2]])["args"][0]


def test_vi_table_less_array_kernel_is_frozen_bit_missing(tmp_path):
    src, _ = _module(tmp_path, "@wasm\ndef arr(a: Array[float64, 1], s: float) -> float:\n    return a[0] * s\n", "tla")
    adir = src.parent / "__pythscribe__" / "arr"
    rewrite_artifact(adir, wasm_bytes=_tableless((adir / "arr.wasm").read_bytes()))
    from conftest import import_module_from
    b = binding_of(import_module_from(src, "tla_reload").arr)
    assert b.mode != "server" and "frozen-bit-missing" in b.mode_reason and b.fallback_reason == "artifact-unusable"
    from pythscribe.build import artifact_is_current
    from pythscribe.build.optimizer import resolve_wasm_opt
    from pythscribe.artifacts import verify
    assert not artifact_is_current(_verify(adir), resolve_wasm_opt())  # the build rebuilds it


# ------------------------------------------------------------------------------------------ (vii) spellings
def test_vii_alias_spelling_runs_through_the_row(tmp_path):
    src, mod = _module(tmp_path, "@wasm\ndef first(xs: List[int]) -> int:\n    return xs[0]\n", "vii")
    b = binding_of(mod.first)
    assert b.mode == "server" and b.row["params"] == ["list[int]"] and b._call_types is None
    assert mod.first([4, 5]) == 4 and b.server_runs() == 1
    data = (src.parent / "__pythscribe__" / "first" / "first.wasm").read_bytes()
    with pytest.raises(rt.ServerFfiError, match="unsupported param type"):
        rt.ServerKernel(_tableless(data)).call("first", ["List[int]"], [[4]], return_type="int")
    assert rt.array_param_spec("Array[np.float64, 1]") is None


@pytest.mark.xfail(strict=True, reason="`-> Optional[int]` is not WASM-admitted before the engine's tagged return slot (M3/M4)")
def test_vii_optional_return_spelling(tmp_path):
    data = _compile("from typing import Optional\n\ndef k(x: float) -> Optional[int]:\n    return None\n", tmp_path, "o")
    assert rabi.exports_table(rabi.read_abi_section(data))["k"]["returns"] == "int | None"


@pytest.mark.xfail(strict=True, reason="CG-6 liststr-writeback-lossy: the full-Unicode `list[str]` write-back lane is not "
                                       "admitted yet; turns GREEN (and must equal CPython) when it lands")
def test_cg6_liststr_writeback(tmp_path):
    src = "def w(xs: list[str]) -> int:\n    xs[0] = 'é'\n    return 0\n"
    data = _compile(src, tmp_path, "w")
    xs = ["a"]
    rt.ServerKernel(data).call("w", None, [xs])
    assert xs == ["é"]


# ============================================================================= Gradio clients keyed on the row
def test_gradio_scalar_client_refuses_an_escaping_row(tmp_path):
    from pythscribe.gradio.browser import scalar_kernel_spec
    src, mod = _module(tmp_path, "@wasm\ndef s(xs: list[float]) -> float:\n    t = xs\n    return t[0]\n", "gsc")
    b = binding_of(mod.s)
    assert not b.mutated_params and b.row["mutates"] == [0]  # Python: no write; the row: an escape (conservative)
    with pytest.raises(TypeError, match=r"writes into \['xs'\]"):
        scalar_kernel_spec(mod.s)
    adir = src.parent / "__pythscribe__" / "s"
    rewrite_artifact(adir, wasm_bytes=_tableless((adir / "s.wasm").read_bytes()))
    from conftest import import_module_from
    assert scalar_kernel_spec(import_module_from(src, "gsc_tl").s)["fn"] == "s"  # table-less: Python's set (v0.2.9)


def test_gradio_image_client_checks_the_rows_out_index(tmp_path):
    from pythscribe.gradio.browser import image_kernel_spec
    src, mod = _module(tmp_path, textwrap.dedent("""\
        @wasm
        def k(img: Array[uint8, 2], h: int, w: int, out: Array[uint8, 2]) -> int:
            for y in range(h):
                for x in range(w):
                    out[y][x] = img[y][x]
            return h * w
    """), "gim")
    b = binding_of(mod.k)
    assert b.row["mutates"] == [3]
    assert image_kernel_spec(mod.k)["roles"]["out"] == 3
    b.row = {**b.row, "mutates": [0, 3]}  # a row that writes `img` (as an escaping kernel's conservative row does)
    with pytest.raises(TypeError, match="mutates `img`"):
        image_kernel_spec(mod.k)
    b.row = {**b.row, "mutates": []}
    with pytest.raises(TypeError, match="never writes `out`"):
        image_kernel_spec(mod.k)


# ================================================================================= CG-8: the three shim copies
SHIM_RUNNER = r"""
import { readFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";
const spec = JSON.parse(await readFile(process.argv[2], "utf8"));
const out = [];
for (const c of spec.cases) {
  const mod = await import(pathToFileURL(c.shim).href);
  const k = await mod.instantiate(c.wasm);
  const args = c.args.map((a) => Array.isArray(a) ? a.slice() : (a && a.f64) ? Float64Array.from(a.f64) : a);
  try {
    const r = mod.call(k, c.fn, c.param_types, args, c.opts || {});
    out.push({ ok: true, value: typeof r.value === "bigint" ? Number(r.value) : r.value, args: args.map((a) => (Array.isArray(a) || ArrayBuffer.isView(a)) ? Array.from(a, Number) : a) });
  } catch (e) { out.push({ ok: false, message: String(e && e.message) }); }
}
process.stdout.write(JSON.stringify(out));
"""


def _run_shims(tmp_path: Path, cases: list[dict]) -> list[dict]:
    node = gate_node()
    runner = tmp_path / "_md_shim_runner.mjs"
    runner.write_text(SHIM_RUNNER, encoding="utf-8")
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"cases": cases}), encoding="utf-8")
    r = subprocess.run([node, str(runner), str(spec)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _served_shim(tmp_path: Path, shim: Path, fault: str | None) -> Path:
    """The shim copy as served: unchanged, or with its `shimWriteBack` region replaced by the caller-model
    body (the harness-served `shim_readback_caller_model` fault -- the pre-2.7a `opts.readBack ?? []`)."""
    text = shim.read_text(encoding="utf-8")
    if fault == "shim_readback_caller_model":
        a, b = text.index("// <shimWriteBack:begin>"), text.index("// <shimWriteBack:end>")
        text = text[:a] + ("export function effectiveReadBack(kernel, fn, paramTypes, opts) {\n"
                           "  return { readBack: new Set(opts.readBack ?? []), frozen: opts.frozen };\n}\n") + text[b:]
    elif fault is not None:
        raise ValueError(f"unknown shim fault {fault!r}")
    d = tmp_path / f"shim_{abs(hash((str(shim), fault))) % 10**8}"
    d.mkdir(parents=True, exist_ok=True)
    out = d / "list_buffer.mjs"
    out.write_text(text, encoding="utf-8")
    return out


def test_shim_copies_are_byte_identical():
    assert len({p.read_bytes() for p in SHIMS}) == 1


@pytest.mark.parametrize("fault", [None, "shim_readback_caller_model"])
def test_cg8_every_shim_copy_writes_back_the_rows_set(fault, tmp_path):
    k = _spot("alias_w")
    wasm = tmp_path / "alias_w.wasm"
    wasm.write_bytes(_compile(k["source"], tmp_path, "alias_w_src"))
    want = _cpython(k["source"], "alias_w", [[1, 2]])["args"][0]  # [7, 2]
    cases = [{"shim": str(_served_shim(tmp_path, s, fault)), "wasm": str(wasm), "fn": "alias_w",
              "param_types": ["list[int]"], "args": [[1, 2]], "opts": {"returnType": "int"}} for s in SHIMS]
    res = _run_shims(tmp_path, cases)
    if fault is None:
        assert [r["args"][0] for r in res] == [want] * 3, res
    else:
        assert all(r["args"][0] == [1, 2] for r in res), res  # RED: the caller model loses the write


def test_shim_fails_closed_on_a_tabled_module_without_the_row(tmp_path):
    k = _spot("bump")
    data = _compile(k["source"], tmp_path, "b")
    rows = rabi.read_abi_section(data)["exports"]
    (tmp_path / "missing.wasm").write_bytes(rewrite_abi_section(data, exports=[{**rows[0], "name": "other"}]))
    (tmp_path / "malformed.wasm").write_bytes(rewrite_abi_section(data, exports=[{**rows[0], "mutates": [5]}]))
    (tmp_path / "tableless.wasm").write_bytes(_tableless(data))
    cases = []
    for s in SHIMS:
        for w in ("missing", "malformed", "tableless"):
            cases.append({"shim": str(s), "wasm": str(tmp_path / f"{w}.wasm"), "fn": "bump", "param_types": ["list[int]"],
                          "args": [[1, 2]], "opts": {"returnType": "int", "readBack": [0]} if w == "tableless" else {"returnType": "int"}})
    res = _run_shims(tmp_path, cases)
    for i in range(0, len(res), 3):
        missing, malformed, tableless = res[i:i + 3]
        assert not missing["ok"] and "has no row" in missing["message"], missing
        assert not malformed["ok"] and "malformed" in malformed["message"], malformed
        assert tableless["ok"] and tableless["args"][0] == [9, 2], tableless  # v0.2.9: the caller's readBack


@pytest.mark.parametrize("fault", [None, "shim_readback_caller_model"])
def test_b1_every_shim_copy_writes_back_an_array_rows_set(fault, tmp_path):
    """B1 on the shims: an array row's `mutates` is unioned like any row's (readBack omitted -> CPython's
    `[4.0]`); an explicit `opts.frozen` that disagrees with the row (`true` vs the constant `false`) throws (S6)."""
    wasm = tmp_path / "scale.wasm"
    wasm.write_bytes(_compile(FROZEN_SRC, tmp_path, "scale_src"))
    want = _cpython(FROZEN_ORACLE, "scale", [[2.0], [0.0]])["args"][1]
    pt = ["Array[float64, 1]", "Array[float64, 1]"]
    cases = []
    for s in SHIMS:
        served = str(_served_shim(tmp_path, s, fault))
        cases.append({"shim": served, "wasm": str(wasm), "fn": "scale", "param_types": pt,
                      "args": [{"f64": [2.0]}, {"f64": [0.0]}], "opts": {"returnType": "int"}})
        cases.append({"shim": served, "wasm": str(wasm), "fn": "scale", "param_types": pt,
                      "args": [{"f64": [2.0]}, {"f64": [0.0]}], "opts": {"returnType": "int", "frozen": True, "readBack": [1]}})
    res = _run_shims(tmp_path, cases)
    for i in range(0, len(res), 2):
        default, mismatch = res[i:i + 2]
        if fault is None:
            assert default["ok"] and default["args"][1] == want, default
            assert not mismatch["ok"] and "frozen-bit-mismatch" in mismatch["message"], mismatch
        else:
            assert default["ok"] and default["args"][1] == [0.0], default  # RED: the caller model loses the write


# ===================================================================== §1.9: the closure of the W readers
READER_TOKENS = r"mutated_params|readBack|read_back|mutated_list_params"
# every file under pythscribe/ examples/ tests/ benchmarks/ carrying a W token (review logs, notebooks, built
# bundles and frozen pre-M1 fixtures excluded): a reader of W is one of the four authorities, everything else
# is an INPUT to one of them or prose (plan §1.9 table). A NEW file with a token is RED until the table and
# this list are extended in the same PR (with its disposition).
READER_SITES = frozenset({
    "benchmarks/spine_2_7a_writeback/run.py",
    "examples/gradio-image-preprocess/typed_array_nn.html", "examples/wasm-use-cases/browser_image_filters_app.py",
    "examples/wasm-use-cases/features_lib.py", "examples/wasm-use-cases/wasm_full_features.py",
    "pythscribe/decorators.py", "pythscribe/ffi/__init__.py", "pythscribe/ffi/_node_runner.mjs",
    "pythscribe/ffi/list_buffer.mjs", "pythscribe/gradio/browser.py", "pythscribe/gradio/browser_image.js",
    "pythscribe/gradio/wasm_function/frontend/Index.svelte", "pythscribe/gradio/wasm_function/frontend/list_buffer.mjs",
    "pythscribe/runtime/__init__.py", "pythscribe/runtime/array_buffer.py",
    "pythscribe/runtime/status.py", "tests/pythscribe/test_spine_2_7a_oracle.py",
    "pythscribe/streamlit/wasm_component/list_buffer.mjs",
    "tests/pythscribe/_array_shim_runner.mjs", "tests/pythscribe/_spine_2_7a_oracle.py",
    "tests/pythscribe/operability/bench_a7a_b1_wrapper.py", "tests/pythscribe/operability/test_a7a_o1_kn.py",
    "tests/pythscribe/test_array_decorator_server.py", "tests/pythscribe/test_array_isomorphic.py",
    "tests/pythscribe/test_array_marshalling.py", "tests/pythscribe/test_array_server_e2e.py",
    "tests/pythscribe/test_artifact_committed.py", "tests/pythscribe/test_buffer_aliasing_494.py",
    "tests/pythscribe/test_client_side.py", "tests/pythscribe/test_err_propagation_515.py",
    "tests/pythscribe/test_g3_m1_spots.py", "tests/pythscribe/test_image_kernel.py",
    "tests/pythscribe/test_numeric_repr_493_m2.py", "tests/pythscribe/test_runtime.py",
    "tests/pythscribe/test_settle_call_m1.py", "tests/pythscribe/test_spine_2_7a_readers.py",
    "tests/pythscribe/test_spine_2_7a_rebuilt_artifacts.py",
    "tests/pythscribe/test_wasm_loud_497_488_445.py", "tests/pythscribe/test_writeback_length_drift_573.py",
    # #493a A-M3b (0e67b4a4): `run_direct`'s `k.call(..., read_back=rb)`, rb = EVERY list-typed param index
    # (⊇ any row's `mutates`) -- an explicit caller set, an INPUT to `effective_write_back` (raw API), never a W
    "tests/pythscribe/numrepr_lanes.py",
    # W1 r8/r9 (the host-ABI axis): the edge sweep passes `opts.readBack` to the shim's `call` as an explicit caller set
    # (`readBack` on a scalar param, refused by the contract), an INPUT to `effectiveReadBack`, never a W reader; its
    # pins file records that refusal's message text
    "tests/pythscribe/_w1_sweep.py", "tests/pythscribe/w1_sweep_pins.json",
    # the forced-growth differentials and their bench: `readBack` / `read_back` passed to the shim's `call` / the pip
    # `ServerKernel.call` as an explicit caller set (the read-back rows), an INPUT to `effectiveReadBack`, never a W reader
    "benchmarks/e29d_shim_marshal/bench.mjs", "tests/pythscribe/data_engine/test_e29d_engine_growth.py",
    "tests/pythscribe/test_e29d_growth.py", "benchmarks/e29d_shim_marshal/gate_worker.mjs",
    "tests/pythscribe/test_e29d8_boundary.py",
    # #645 r2: the replaced-intrinsic witness passes `readBack` to the shim's `call` as an explicit caller set (its
    # read-back cases), an INPUT to `effectiveReadBack`, never a W reader
    "tests/pythscribe/n645b_intrinsics_core.js", "tests/pythscribe/test_n645b_intrinsics.py",
    # sweep18b A56 (per-row review of the sites main added after this table): none is a W reader.
    # n645c: the rows and witnesses pass `readBack` to the shim's `call` as an explicit caller set (an INPUT to
    # `effectiveReadBack`); the scan names `opts.readBack` in its row labels and mutant anchors (text, not a read)
    # (the two modules read the development history: the published tree strips them, `present` keeps what it has)
    "tests/pythscribe/n645c_rows_core.mjs", *present(["tests/pythscribe/test_n645c_witnesses.py"]),
    "tests/pythscribe/n645c_marshal_scan.mjs", *present(["tests/pythscribe/test_n645c_scan.py"]),
    # #601: the test asks the authority (`mutated_list_params`) and checks the compiler against it, as test_runtime does
    "tests/pythscribe/test_list_element_601.py",
    # #634: prose (a test NAME: "record is read back")
    "tests/pythscribe/data_engine/test_scope_differential_634.py",
    # sweep18b A94 (the same review for the error-channel work main added): each passes `read_back` / `readBack` to
    # `call` as an explicit caller set, an INPUT to `effective_write_back`, never a W reader
    "tests/differential/gen_565_raise_rows.py", "tests/pythscribe/test_custom_exc_585.py",
    "tests/pythscribe/test_custom_exc_585_r5.py", "tests/pythscribe/test_custom_exc_585_r7.py",
    # strict mode: calls `array_buffer.read_back_element_bytes` on hand-made payloads (the header check of an array the
    # module returned); the token is that function's name, and no W is read
    "tests/pythscribe/checks/strict/test_strict_ends.py",
})
_EXCLUDED = (":!pythscribe/review", ":!*.ipynb", ":!**/templates/**", ":!tests/pythscribe/fixtures/**")


def reader_sites() -> set[str]:
    r = subprocess.run(["git", "grep", "--untracked", "-l", "-E", READER_TOKENS, "--", "pythscribe", "examples", "tests", "benchmarks", *_EXCLUDED],
                       cwd=REPO, capture_output=True, text=True, timeout=60)
    assert r.returncode in (0, 1), r.stderr
    return {ln.strip() for ln in r.stdout.splitlines() if ln.strip()}


def closure_problems(found: set[str]) -> list[str]:
    return ([f"a new W-token site outside the §1.9 table: {p}" for p in sorted(found - READER_SITES)]
            + [f"a listed site lost its token (update the table): {p}" for p in sorted(READER_SITES - found)])


def test_s19_reader_closure():
    assert closure_problems(reader_sites()) == []


def test_s19_reader_closure_control_a_new_site_is_red():
    """Review r1 S2: plant a REAL untracked file carrying a token inside the pathspec (exercises `git grep
    --untracked`, the pathspec and the exclusions), and one inside an EXCLUDED path (must stay invisible)."""
    planted = REPO / "pythscribe" / "_s19_planted_host.py"
    excluded = REPO / "pythscribe" / "review" / "_s19_planted_note.md"
    assert not planted.exists() and not excluded.exists()
    made = not excluded.parent.exists()  # a published tree has no pythscribe/review/
    try:
        excluded.parent.mkdir(exist_ok=True)
        planted.write_text("def f(read_back=None):\n    return read_back\n", encoding="utf-8")
        excluded.write_text("read_back\n", encoding="utf-8")
        found = reader_sites()
        assert "pythscribe/_s19_planted_host.py" in found
        assert "pythscribe/review/_s19_planted_note.md" not in found
        assert closure_problems(found) == ["a new W-token site outside the §1.9 table: pythscribe/_s19_planted_host.py"]
    finally:
        planted.unlink(missing_ok=True)
        excluded.unlink(missing_ok=True)
        if made:
            excluded.parent.rmdir()
