"""complex `+ - * /`: every runtime copy answers the release host's CPython, bit for bit, on every operand-bit row,
except the committed divergences (a quotient whose long-standing digits the acceptance rule keeps:
`complex_ops_route.py`), each pinned bit for bit.

Which NaN a complex kernel answers when two NaNs meet inside it (two NaN operands, or one NaN operand and a NaN the
kernel made, such as `inf / inf`) is fixed by a CPython build's compiled operand order, and two builds of CPython
3.14.7 differ (`tests/differential/generators/complex_arith_rows.py`). The oracle here is therefore a committed RECORD
of the release host's build (CPython 3.14.7 for Windows x86-64): `complex_arith_bits.records.json.gz`, one observation
per row and operator, next to the Linux build's. The verdict is the same on every host.

  rows      per operator 73,728: complex OP complex, complex OP real, real OP complex over 16 operand bit patterns
            (zeros of each sign, six finite magnitudes, both infinities, quiet NaNs of each sign with and without a
            payload, a signalling NaN of each sign): no NaN, one, two with distinct payloads, three, four
  subject   `pyAdd` / `pySub` / `pyMul` / `pyDiv` of each runtime copy (what a compiled operator calls), driven by
            Node with exact operand bits (a compiled program cannot spell a payload or a signalling NaN), three runs
            in one process (the interpreter first, optimised code later): every run must equal the record. The
            driver checks that each operand reaches the call with exactly its bits (V8 can rewrite a NaN at rest in
            an array), and fails rather than observe a changed operand

Paired controls (each RED): a record row with one NaN sign flipped; five planted kernel faults (another build's
operand order in a quotient, a sum and a product, a new NaN of the other sign, a signalling NaN left signalling).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "differential" / "generators"))
import complex_arith_rows as R  # noqa: E402
import complex_ops_route as ROUTE  # noqa: E402

COPIES = ("runtime/src/operators.js", "crates/pyths_runtime/js/operators.js",
          "pythscribe/_runtime/pyths-runtime/src/operators.js")
DRIVER = r'''
import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const m = await import(pathToFileURL(process.argv[2]).href);
const { PyComplex, __pyF } = m;
const OPS = { add: m.pyAdd, sub: m.pySub, mul: m.pyMul, div: m.pyDiv };
const rows = JSON.parse(readFileSync(process.argv[3], "utf8"));
const dv = new DataView(new ArrayBuffer(8));
const f = (h) => { dv.setBigUint64(0, BigInt("0x" + h)); return dv.getFloat64(0); };
const h = (x) => { dv.setFloat64(0, x); return dv.getBigUint64(0).toString(16).padStart(16, "0"); };
// An operand is made AT THE CALL from the row's bit strings and never rests in a JS array: V8 may rewrite a NaN's
// bits when a number is stored into an array (its double-elements store quietens or canonicalises a NaN, sign and
// payload lost). Every operand's bits are read back before the call: a transport that changed them is an error of
// this driver (the process fails), never an observation of the runtime.
const sent = (got, want) => { if (h(Number(got)) !== want) throw new Error(`operand transport: ${want} arrived as ${h(Number(got))}`); };
// a complex operand is a PyComplex with exactly these part bits; a real one a Python float (`__pyF`)
const cplx = (p, q) => { const z = new PyComplex(f(p), f(q)); sent(z.real, p); sent(z.imag, q); return z; };
const real = (p) => { const x = __pyF(f(p)); sent(x, p); return x; };
const table = [], index = new Map(), runs = {};
const note = (o) => { let i = index.get(o); if (i === undefined) { i = table.length; index.set(o, i); table.push(o); } return i; };
function answer(op, row) {
    const k = row[0];
    const a = k === "rc" ? real(row[1]) : cplx(row[1], row[2]);
    const b = k === "cc" ? cplx(row[3], row[4]) : k === "cr" ? real(row[3]) : cplx(row[2], row[3]);
    let z;
    try { z = op(a, b); } catch (e) { return e.constructor.name + ":" + e.message; }
    return h(Number(z.real)) + "," + h(Number(z.imag));
}
for (const [name, op] of Object.entries(OPS)) {
    const run = () => { const out = new Int32Array(rows.length); for (let i = 0; i < rows.length; i++) out[i] = note(answer(op, rows[i])); return Array.from(out); };
    runs[name] = [run(), run(), run()];
}
writeFileSync(process.argv[4], JSON.stringify({ table, runs }));
'''


def observe(operators_js: Path, work: Path, rows=None) -> dict:
    """{op: [three runs, each one observation string per row]} of one runtime copy (over `rows`, default every row)."""
    node = shutil.which("node")
    assert node, "Node is required (the runtime copies are driven directly)"
    work.mkdir(parents=True, exist_ok=True)
    (work / "drive.mjs").write_text(DRIVER, encoding="utf-8")
    (work / "rows.json").write_text(json.dumps(R.rows() if rows is None else rows), encoding="utf-8")
    p = subprocess.run([node, str(work / "drive.mjs"), str(operators_js), str(work / "rows.json"),
                        str(work / "out.json")], capture_output=True, text=True)
    assert p.returncode == 0, f"the driver failed on {operators_js}:\n{p.stderr[-3000:]}"
    doc = json.loads((work / "out.json").read_text(encoding="utf-8"))
    return {op: [[doc["table"][i] for i in run] for run in runs] for op, runs in doc["runs"].items()}


def differences(doc: dict, got: dict, build: str = "windows", expected: dict | None = None) -> list:
    """Every (op, run, row index, recorded, observed) where a run does not equal the record -- or, on a row committed
    as a divergence (`complex_arith_finite.expected.json.gz`: none today, `+ - * /` call no library function), its
    committed answer; a committed divergence whose row answers the record
    is a difference too (a stale pin). A missing op, a run count other than three or a row count other than the
    record's is a difference of its own (never a pass)."""
    expected = ROUTE.load_expected(space=ROUTE.EXPECTED_ARITH) if expected is None else expected
    out, n = [], len(R.rows())
    for op in R.OPS:
        want = R.recorded(doc, build, op)
        runs = got.get(op)
        if runs is None or len(runs) != 3 or any(len(r) != n for r in runs):
            out.append((op, -1, -1, f"3 runs of {n} rows", "missing or misshapen"))
            continue
        fin = expected[op]
        out += [(op, j, i, w, g) for j, r in enumerate(runs) for i, (w, g) in enumerate(zip(want, r))
                if ((g not in fin[i] or g == w) if i in fin else w != g)]
    return out


def show(diff: list, limit: int = 12) -> str:
    rs = R.rows()
    return "\n".join(f"  {op} run {j} {rs[i] if i >= 0 else ''}: recorded {w}  runtime {g}" for op, j, i, w, g in diff[:limit])


@pytest.fixture(scope="module")
def records() -> dict:
    return R.load_records()


def test_complex_arith_records_cover_every_nan_class(records):
    """The sample is the claimed space: both builds, every operator, every NaN-operand count, signalling and payload
    NaNs, the ZeroDivisionError rows, and rows on which the two builds disagree (an empty or constant sample proves
    nothing)."""
    assert set(records["builds"]) == {"windows", "linux"}
    assert records["builds"]["windows"]["platform"] == "win32" and records["builds"]["windows"]["python"].startswith("3.14.7 ")
    rs = R.rows()
    assert len(rs) == 16 ** 4 + 2 * 16 ** 3
    by_nans = {}
    for r in rs:
        k = sum(R.is_nan(b) for b in r[1:])
        by_nans[k] = by_nans.get(k, 0) + 1
    assert set(by_nans) == {0, 1, 2, 3, 4} and all(v > 0 for v in by_nans.values())
    assert any(b[:4] in ("7ff0", "fff4") and R.is_nan(b) for b in R.BITS), "a signalling NaN is in the operand space"
    for op in R.OPS:
        win, lin = R.recorded(records, "windows", op), R.recorded(records, "linux", op)
        assert len(set(win)) > 100, op
        assert sum("ZeroDivisionError" in o for o in win) > 0 if op == "div" else True
        if op != "sub":  # (the two builds order `-` alike)
            assert sum(a != b for a, b in zip(win, lin)) > 0, f"{op}: the recorded builds disagree on some row"


@pytest.mark.parametrize("copy", COPIES)
def test_complex_arith_runtime_copy_answers_the_release_host_record(copy, records, tmp_path):
    diff = differences(records, observe(REPO / copy, tmp_path))
    assert not diff, f"{copy}: {len(diff)} row-runs differ from Windows CPython 3.14.7's record:\n{show(diff)}"


def test_complex_arith_control_a_flipped_record_row_is_red(records, tmp_path):
    """Paired planted fault of the comparison itself: flip the sign of one recorded NaN part per operator; exactly
    those rows are reported, in every run."""
    doc = json.loads(json.dumps(records))
    planted = {}
    pins = ROUTE.load_expected(space=ROUTE.EXPECTED_ARITH)
    for op in R.OPS:
        col = doc["builds"]["windows"]["obs"][op]
        i = next(k for k, t in enumerate(col) if "," in doc["table"][t] and R.is_nan(doc["table"][t].split(",")[0])
                 and k not in pins[op])
        re, im = doc["table"][col[i]].split(",")
        doc["table"].append("%016x" % (int(re, 16) ^ (1 << 63)) + "," + im)
        col[i] = len(doc["table"]) - 1
        planted[op] = i
    diff = differences(doc, observe(REPO / COPIES[0], tmp_path))
    assert sorted((op, i) for op, _, i, _, _ in diff) == sorted((op, i) for op, i in planted.items() for _ in range(3))


# (name, the exact text to replace in runtime/src/operators.js, its replacement): each is one way the kernels could
# answer another NaN than the release host's
FAULTS = (
    ("quotient_other_build_order", "re = __xDiv(__xAdd(__xMul(ai, xr), ar), xd);", "re = __xDiv(__xAdd(ar, __xMul(xr, ai)), xd);"),
    ("real_sum_other_build_order", "const __crSum = (a, b, x) => new PyComplex(__xAdd(a, x), b);",
     "const __crSum = (a, b, x) => new PyComplex(__xAdd(x, a), b);"),
    ("real_product_other_build_order", "const __rcProd = (x, c, d) => new PyComplex(__xMul(x, c), __xMul(d, x));",
     "const __rcProd = (x, c, d) => new PyComplex(__xMul(c, x), __xMul(d, x));"),
    ("new_nan_positive", "if (n === undefined) return __cDefNaN;", "if (n === undefined) return __cPyNaN;"),
    ("signalling_nan_not_quietened", "__cNaNView.setUint32(0, hi | 0x00080000);", "__cNaNView.setUint32(0, hi);"),
)


@pytest.mark.parametrize("name,old,new", FAULTS, ids=[f[0] for f in FAULTS])
def test_complex_arith_control_a_planted_kernel_fault_is_red(name, old, new, records, tmp_path):
    src = tmp_path / "src"
    shutil.copytree(REPO / "runtime" / "src", src)
    text = (src / "operators.js").read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{name}: the anchor must occur exactly once in operators.js"
    (src / "operators.js").write_text(text.replace(old, new), encoding="utf-8")
    diff = differences(records, observe(src / "operators.js", tmp_path / "work"))
    assert diff, f"{name}: the planted fault changed no row (an axis is missing from the operand space)"


def test_complex_arith_record_is_this_build_when_it_is_recorded(records):
    """The record of a build is confirmed where that build runs: when this interpreter IS a recorded build (the same
    `sys.version` and platform: the release host's python.org build, or the Linux build the record names), every row
    it answers must equal its record. Another build of CPython has no record to be held to."""
    mine = [name for name, b in records["builds"].items() if b["python"] == sys.version and b["platform"] == sys.platform]
    if mine:
        lines = []
        assert R.check_host(out=lines.append) == 0, "\n".join(lines)


# The generators' host authority (`complex_host.py`) decides from the ORACLE interpreter's own answer whether a
# recorded row is pinned to the release host's. It is exercised in a child interpreter (it imports the diffkit
# package), with this interpreter as the oracle.
_HOST_PROBE = r'''
import json, sys, tempfile
from pathlib import Path
gen = Path(sys.argv[1])
sys.path.insert(0, str(gen))
import complex_host as H
import complex_arith_rows as R
import complex_div as G
rows = H.load(gen / "complex_div.host.json")
cases = {c.id: c for c in G.cases()}
out = {"recorded": len(rows), "cases": len(cases), "unknown_ids": sorted(set(rows) - set(cases))[:5]}
# (`complex_div.finite.json` is the generator's other pin source: never a recorded row; it holds no pin today)
finite = json.loads((gen / "complex_div.finite.json").read_text(encoding="utf-8"))
out["finite_and_recorded"] = sorted(set(finite) & set(rows))[:5]
out["finite_pins"] = len(finite)
pinned = {cid: c for cid, c in cases.items() if c.pins and cid not in finite}
out["pinned_not_recorded"] = sorted(set(pinned) - set(rows))[:5]
out["pinned"] = len(pinned)
out["pin_lanes_ok"] = all(set(c.pins) == set(c.lanes) for c in pinned.values())
bad = []
for cid, c in pinned.items():
    for pin in c.pins.values():
        deep = json.loads(pin.obs["deep"])
        if deep["re"] + "," + deep["im"] != rows[cid]["windows"] or pin.obs["type"] != "builtins.complex":
            bad.append(cid)
out["pin_is_not_the_windows_record"] = bad[:5]
# the oracle's own answer of every recorded row (one oracle program), and this interpreter's (it IS the oracle here)
exprs = {cid: cases[cid].expr for cid in rows}
host = H.Host(gen / "complex_div.host.json", G.SETUP, exprs)
mine = host.answers
ns = {}
exec(compile(G.SETUP, "<setup>", "exec"), ns)
probe = sorted(rows)[:50]
vals = {cid: eval(compile(cases[cid].expr, "<case>", "eval"), ns) for cid in probe}
out["oracle_answer_is_this_interpreter"] = all(mine[c] == R.h(vals[c].real) + "," + R.h(vals[c].imag) for c in probe)
out["host_equals_windows"] = sum(mine[c] == rows[c]["windows"] for c in rows)
out["host_equals_linux"] = sum(mine[c] == rows[c]["linux"] for c in rows)
out["pinned_iff_host_differs"] = all((cid in pinned) == (mine[cid] != rows[cid]["windows"]) for cid in rows)
# a record whose Windows answer IS the oracle's answer pins nothing; one that is not pins every lane
cid = sorted(rows)[0]
one = {cid: exprs[cid]}
other = "7ff8000000000000,7ff8000000000000" if mine[cid] != "7ff8000000000000,7ff8000000000000" else "fff8000000000000,fff8000000000000"
with tempfile.TemporaryDirectory() as td:
    p = Path(td, "h.json")
    p.write_text(json.dumps({"builds": {"windows": "w", "linux": "l"}, "rows": {cid: {"windows": mine[cid], "linux": other}}}))
    out["agreeing_host_pins"] = len(H.Host(p, G.SETUP, one).pins(cid, cases[cid].lanes))
    p.write_text(json.dumps({"builds": {"windows": "w", "linux": "l"}, "rows": {cid: {"windows": other, "linux": mine[cid]}}}))
    h2 = H.Host(p, G.SETUP, one)
    out["differing_host_pins"] = sorted(h2.pins(cid, cases[cid].lanes))
    out["unrecorded_row_pins"] = len(h2.pins("cq.p0.p0.p1.p1", ("compile",)))
    try:
        H.Host(p, G.SETUP, {})
        out["stale_record_refused"] = False
    except SystemExit:
        out["stale_record_refused"] = True
    p.write_text(json.dumps({"builds": {"windows": "w", "linux": "l"}, "rows": {cid: {"windows": other, "linux": other}}}))
    try:
        H.load(p)
        out["agreeing_record_refused"] = False
    except SystemExit:
        out["agreeing_record_refused"] = True
    p.write_text(json.dumps({"builds": {"windows": "w"}, "rows": {cid: {"windows": other}}}))
    try:
        H.load(p)
        out["one_build_record_refused"] = False
    except SystemExit:
        out["one_build_record_refused"] = True
print("PROBE " + json.dumps(out))
'''


def test_complex_host_authority_pins_exactly_the_rows_the_oracle_answers_differently(records):
    """Every row the two recorded builds answer differently is in `complex_div.host.json`; a row is pinned iff the
    ORACLE interpreter's own answer is not the Windows record's, on every lane, to the Windows record's bits. (The
    pins of `complex_div.finite.json`, when it holds any, are never a recorded row.)
    Controls: a record equal to the oracle's answer pins nothing; an unrecorded row pins nothing; a record whose
    builds agree, that lacks a build, or that names a row the generator no longer yields is refused."""
    env = os.environ | dict(PYTHS_ORACLE_PYTHON=f'"{sys.executable}"')
    p = subprocess.run([sys.executable, "-c", _HOST_PROBE, str(REPO / "tests" / "differential" / "generators")],
                       capture_output=True, text=True, env=env)
    assert p.returncode == 0, p.stderr[-3000:]
    out = json.loads(next(l for l in p.stdout.splitlines() if l.startswith("PROBE "))[6:])
    assert out["recorded"] > 0 and out["cases"] > out["recorded"] and not out["unknown_ids"], out
    assert not out["pinned_not_recorded"] and not out["pin_is_not_the_windows_record"] and out["pin_lanes_ok"], out
    assert not out["finite_and_recorded"], out
    assert out["oracle_answer_is_this_interpreter"] and out["pinned_iff_host_differs"], out
    assert out["pinned"] == out["recorded"] - out["host_equals_windows"], out
    assert out["agreeing_host_pins"] == 0 and out["differing_host_pins"] == ["compile", "run"], out
    assert out["unrecorded_row_pins"] == 0 and out["stale_record_refused"], out
    assert out["agreeing_record_refused"] and out["one_build_record_refused"], out
    mine = [name for name, b in records["builds"].items() if b["python"] == sys.version and b["platform"] == sys.platform]
    if mine == ["windows"]:
        assert out["pinned"] == 0 and out["host_equals_windows"] == out["recorded"], out
    if mine == ["linux"]:
        assert out["pinned"] == out["recorded"] == out["host_equals_linux"], out
