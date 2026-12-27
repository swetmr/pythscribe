"""Every complex operation: every runtime copy answers the release host's CPython on every operand-bit row.

Each complex operation of the runtime is the port of the CPython function that computes it, and nothing else. Which
NaN a complex operation answers is fixed by the code CPython runs for it: the build's compiled operand order and,
where the C library is called with a NaN, that library's convention. The oracle is therefore a committed RECORD of
the release host's build (CPython 3.14.7 for Windows x86-64 with Microsoft's ucrtbase.dll):
`tests/differential/generators/complex_ops_bits.records.json.gz` (`complex_ops_rows.py`: `**`, the int-operand
`+ - * /`, the unary operations, the constructor, `sum`, every `cmath` function), next to the Windows 11 24H2 library
generation's and the Linux build's. The verdict is the same on every host.

  subject   each runtime copy AS SHIPPED, driven by Node with exact operand bits (`complex_ops_driver.py`), three
            runs in one process (the interpreter first, optimised code later)
  judged    (1) UNDER REPLAY: every host maths call (`Math.pow`, `atan2`, `exp`, `log`, `cos`, `sin`, ...) answers
            the release host's ucrtbase.dll value for the same argument bits (the committed table
            `complex_ops_libm.ucrt.json.gz`): the copy equals the record on EVERY row of every operation in every
            run, except the one documented loud refusal (a negative float to a fractional power). So no answer
            differs from the release host's by anything but a library value.
            (2) THE DIVERGENCES, pinned: on this host's maths the copy equals the record on every row, except the
            rows committed in `complex_ops_finite.expected.json.gz`, each of which answers its committed bits (the
            host maths library's digit in a port) and none of which equals the record (a stale pin is RED).

Paired controls (each RED): a record row with one NaN sign flipped; a committed divergence with one bit flipped; a
replay table that lacks a call; planted faults in the power kernel, the C-library NaN convention, the constructor, a
unary operation, a `cmath` table, the quotient (the textbook formula in Smith's place), the small integral power
(the polar form in `c_powi`'s place), `abs` (the host's hypot), the magnitude's range scaling and a mixed-mode sum.
"""
from __future__ import annotations

import gzip
import json
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "differential" / "generators"))
sys.path.insert(0, str(REPO / "tests" / "pythscribe"))
import complex_ops_driver as D  # noqa: E402
import complex_ops_route as ROUTE  # noqa: E402
import complex_ops_rows as R  # noqa: E402

LIBM = REPO / "tests/differential/generators/complex_ops_libm.ucrt.json.gz"
REFUSAL = "PythscribeRefused:complex-result:"  # float_pow's complex result: the documented channel-R refusal
REFUSED_ROWS = 20


def judge(operators_js: Path, src_dir: Path, work: Path, doc: dict, libm: Path = LIBM, build: str = R.RELEASE,
          ops: tuple | None = None, expected: dict | None = None) -> dict:
    """The differences of one runtime copy: {"port": [...], "pinned": [...], "stale": [...]} (each entry (op, run,
    row index, wanted, observed)), plus "refused", "miss" (replay calls the table lacks) and "diverge" (rows whose
    host-maths answer is not the record). `port`: a replay run that is not the record (the refusal aside); `pinned`:
    a host-maths run that is neither the record nor the row's committed divergence; `stale`: a committed divergence
    whose row answers the record. `ops`: judge these operations only."""
    expected = ROUTE.load_expected() if expected is None else expected
    table = work / "libm.json"
    work.mkdir(parents=True, exist_ok=True)
    with gzip.open(libm, "rt", encoding="utf-8") as fh:
        table.write_text(fh.read(), encoding="utf-8")
    names = R.OPS if ops is None else ops
    rows = {op: R.rows(op) for op in names}
    replay = D.observe(operators_js, src_dir, work / "replay", rows=rows, env={"COMPLEX_OPS_LIBM": str(table)})
    miss = len(json.loads(Path(str(table) + ".miss").read_text(encoding="utf-8")))
    S = D.observe(operators_js, src_dir, work / "s", rows=rows)
    out = {"port": [], "pinned": [], "stale": [], "refused": 0, "miss": miss, "diverge": 0}
    for op in names:
        want = R.recorded(doc, build, op)
        n = len(want)
        for name, got in (("port", replay), ("pinned", S)):
            g = got.get(op)
            if g is None or len(g) != 3 or any(len(r) != n for r in g):
                out[name].append((op, -1, -1, f"3 runs of {n} rows", "missing or misshapen"))
        if any(d[0] == op and d[2] == -1 for k in ("port", "pinned") for d in out[k]):
            continue
        pins = expected[op]
        for i, w in enumerate(want):
            refusable = op == "pow" and rows[op][i][0] == "ff" and len(w) == 33
            rr = [r[i] for r in replay[op]]
            if refusable and all(g.startswith(REFUSAL) for g in rr):
                out["refused"] += 1
            else:
                out["port"] += [(op, j, i, w, g) for j, g in enumerate(rr) if g != w]
            for j in range(3):
                s = S[op][j][i]
                if refusable and s.startswith(REFUSAL):
                    continue
                if j == 0 and s != w:
                    out["diverge"] += 1
                if i in pins:
                    if s not in pins[i]:
                        out["pinned"].append((op, j, i, pins[i][0], s))
                    elif s == w:
                        out["stale"].append((op, j, i, "a divergence from " + w, s))
                elif s != w:
                    out["pinned"].append((op, j, i, w, s))
    return out


def passes(v: dict) -> bool:
    return not v["port"] and not v["pinned"] and not v["stale"] and v["miss"] == 0 and v["refused"] == REFUSED_ROWS


def show(v: dict, limit: int = 10) -> str:
    lines = [f"  replay differences {len(v['port'])}, unpinned differences {len(v['pinned'])}, stale pins {len(v['stale'])}, "
             f"table misses {v['miss']}, refused {v['refused']} (documented: {REFUSED_ROWS}); host-maths divergences {v['diverge']}"]
    for name in ("port", "pinned", "stale"):
        for op, j, i, w, g in v[name][:limit]:
            lines.append(f"  {name}: {op} run {j} {R.rows(op)[i] if i >= 0 else ''}: wanted {w}  runtime {g}")
    return "\n".join(lines)


@pytest.fixture(scope="module")
def records() -> dict:
    return R.load_records()


def test_complex_ops_records_cover_every_operation_and_nan_class(records):
    """The sample is the claimed space: three builds, every operation, NaN operands of every kind, the exception
    rows, and rows on which the builds disagree (an empty or constant sample proves nothing)."""
    assert set(records["builds"]) == {"windows", "windows11_24h2", "linux"}
    w = records["builds"]["windows"]
    assert w["platform"] == "win32" and w["python"].startswith("3.14.7 ") and w["c_library"].startswith("ucrtbase 10.0.19041.")
    assert records["builds"]["windows11_24h2"]["c_library"].startswith("ucrtbase 10.0.26100.")
    assert R.total() == sum(records["ops"].values()) >= 630000 and len(R.OPS) >= 60
    for op in R.OPS:
        obs = R.recorded(records, "windows", op)
        assert len(obs) == len(R.rows(op)) > 0
        if op in ("pow3", "slot.__pow__mod"):  # a modulus is one error, whatever the operands
            assert set(obs) == {"ValueError:complex modulo"}
        elif not op.startswith("cmath.const."):
            assert len(set(obs)) > 1, f"{op}: one constant observation"
    pow_obs = R.recorded(records, "windows", "pow")
    assert any(o.startswith("ZeroDivisionError:") for o in pow_obs) and any(o.startswith("OverflowError:") for o in pow_obs)
    assert any(o[:3] == "fff" and o[3] in "89abcdef" for o in pow_obs) and any("beef" in o for o in pow_obs)
    assert any(o.startswith("ValueError:math domain error") for o in R.recorded(records, "windows", "cmath.exp"))
    # the two Windows library generations agree on every row; the Linux build does not
    assert sum(a != b for op in R.OPS for a, b in zip(R.recorded(records, "windows", op), R.recorded(records, "windows11_24h2", op))) == 0
    assert sum(a != b for op in R.OPS for a, b in zip(R.recorded(records, "windows", op), R.recorded(records, "linux", op))) > 1000


def test_complex_ops_host_is_its_record(records):
    """The interpreter running this test, when it is a recorded build: every row is what the record says."""
    if R.build_of_host() not in records["builds"] or records["builds"][R.build_of_host()]["python"] != sys.version:
        pytest.skip("this interpreter is not a recorded build")
    lines = []
    assert R.check_host(out=lines.append) == 0, "\n".join(lines)


@pytest.mark.parametrize("copy,src", D.COPIES)
def test_complex_ops_runtime_copy_equals_release_host(copy, src, records, tmp_path):
    v = judge(REPO / copy, REPO / src, tmp_path, records)
    assert passes(v), f"{copy}:\n{show(v)}"


def test_complex_ops_runtime_copies_are_identical():
    a = (REPO / "runtime/src/operators.js").read_bytes()
    assert a == (REPO / "pythscribe/_runtime/pyths-runtime/src/operators.js").read_bytes()
    assert (REPO / "runtime/src/stdlib/cmath.js").read_bytes() == (REPO / "pythscribe/_runtime/pyths-runtime/src/stdlib/cmath.js").read_bytes()
    assert b'export * from "../../../runtime/src/operators.js"' in (REPO / "crates/pyths_runtime/js/operators.js").read_bytes()


# ── paired controls ──────────────────────────────────────────────────────────────────────────────────────────────
def _scratch(tmp_path: Path, edits: dict) -> Path:
    """A scratch copy of `runtime/src` with `{relative file: (anchor, replacement)}` planted (each anchor once)."""
    dst = tmp_path / "src"
    shutil.copytree(REPO / "runtime/src", dst)
    for rel, (anchor, replacement) in edits.items():
        text = (dst / rel).read_text(encoding="utf-8")
        assert text.count(anchor) == 1, f"{rel}: the control's anchor {anchor!r} is not there exactly once"
        (dst / rel).write_text(text.replace(anchor, replacement), encoding="utf-8")
    return dst


FAULTS = {
    "pow_operand_order": ({"operators.js": ("__xMul(__mNaN1(Math.cos(phase), phase), mag)", "__xMul(mag, __mNaN1(Math.cos(phase), phase))")},
                          "the power kernel computes len * cos(phase)"),
    "pow_phase_order": ({"operators.js": ("let phase = __xMul(at, br);", "let phase = __xMul(br, at);")}, "phase = b.real * at"),
    "atan2_first_nan": ({"operators.js": ("return r === r ? r : __cNaNOp(x, y); };\nconst __mHypot", "return r === r ? r : __cNaNOp(y, x); };\nconst __mHypot")},
                        "atan2 answers its FIRST argument's NaN"),
    "libm_nan_canonical": ({"operators.js": ("const __mNaN1 = (r, x) => (r === r ? r : __cNaNOp(x, x));", "const __mNaN1 = (r, x) => (r === r ? r : __cPyNaN);")},
                           "a C-library function answers a canonical NaN"),
    "new2_order": ({"operators.js": ("ac ? __xAdd(Number(b.real), Number(a.imag)) : b.real", "ac ? __xAdd(Number(a.imag), Number(b.real)) : b.real")},
                   "complex(a, b) computes cr.imag + ci.real"),
    "neg_keeps_nan_sign": ({"operators.js": ("return new PyComplex(__xNeg(Number(a)), __xNeg(Number(b)));",
                                             "return new PyComplex(a !== a ? a : -a, b !== b ? b : -b);")},
                           "unary minus leaves a NaN's sign"),
    "bool_truthy": ({"operators.js": ("return Number(a) !== 0 || Number(b) !== 0;", "return true;")}, "bool(0j) is True"),
    "quotient_by_formula": ({"operators.js": ("            const ratio = bi / br, denom = ratio * bi + br;\n            re = (ai * ratio + ar) / denom;\n            im = (ai - ar * ratio) / denom;",
                                              "            const denom = br * br + bi * bi;\n            re = (ar * br + ai * bi) / denom;\n            im = (ai * br - ar * bi) / denom;")},
                            "a quotient by the textbook formula, not Smith's algorithm"),
    "powi_by_polar": ({"operators.js": ("    if (bi === 0 && br === Math.floor(br) && Math.abs(br) <= 100) p = __cPowi(ar, ai, br);\n    else p = __cPow(ar, ai, br, bi);",
                                        "    p = __cPow(ar, ai, br, bi);")},
                      "a small integral power by the polar form, not c_powi"),
    "abs_host_hypot": ({"operators.js": ("    return __cHypot(re, im);\n}\nconst __cAbsOver", "    return Math.hypot(re, im);\n}\nconst __cAbsOver")},
                       "abs by the host's hypot, not the release host's"),
    "hypot_unscaled": ({"operators.js": ("    if (r >= __cTwoM400 && r <= __cTwo500) return r;", "    if (r === r) return r;")},
                       "the magnitude's squares overflow and underflow"),
    "mixed_sum_coerced": ({"operators.js": ("                const re = this.real + x;\n                if (re === re) return new PyComplex(re, this.imag);",
                                            "                const re = this.real + x;\n                if (re === re) return new PyComplex(re, this.imag + 0);")},
                          "complex + real adds a +0.0 imaginary part"),
    "cmath_table_cell": ({"stdlib/cmath.js": ("    [[INF, -INF], [N, N], [N, N], [N, N], [N, N], [INF, INF], [N, N]],\n];\n// port: cmathmodule.c:cmath_sqrt_impl",
                                              "    [[INF, -INF], [N, N], [N, N], [N, N], [N, 0], [INF, INF], [N, N]],\n];\n// port: cmathmodule.c:cmath_sqrt_impl")},
                         "one cell of sqrt's special-value table"),
    "cmath_rotation_sign": ({"stdlib/cmath.js": ("return __ret(new PyComplex(s.imag, __xNeg(s.real)));", "return __ret(new PyComplex(s.imag, -s.real === -s.real ? -s.real : s.real));")},
                            "asin / atan / sin / tan leave the sign of the table's NaN"),
}


def test_complex_ops_control_flipped_record_row_is_red(records, tmp_path):
    """The gate reads the record: one NaN sign flipped in one recorded `**` row turns every copy RED."""
    doc = json.loads(json.dumps(records))
    col = doc["builds"]["windows"]["obs"]["pow"]
    i = next(k for k, t in enumerate(col) if doc["table"][t][:4] == "7ff8" and len(doc["table"][t]) == 33)
    doc["table"].append("f" + doc["table"][col[i]][1:])
    col[i] = len(doc["table"]) - 1
    v = judge(REPO / "runtime/src/operators.js", REPO / "runtime/src", tmp_path, doc, ops=("pow",))
    assert not passes(v) and {d[2] for d in v["port"]} == {i} and len(v["port"]) == 3


def test_complex_ops_control_flipped_pin_is_red(records, tmp_path):
    """The gate reads the committed divergences: one bit flipped in one committed answer turns the copy RED, and so
    does a pin on a row that answers the record."""
    exp = ROUTE.load_expected()
    op = "pow"
    i = min(exp[op])
    a = exp[op][i][0]
    exp = {k: dict(v) for k, v in exp.items()}
    exp[op][i] = [a[:-1] + ("0" if a[-1] != "0" else "1")]
    v = judge(REPO / "runtime/src/operators.js", REPO / "runtime/src", tmp_path / "a", records, ops=(op,), expected=exp)
    assert not passes(v) and {d[2] for d in v["pinned"]} == {i} and len(v["pinned"]) == 3
    want = R.recorded(records, R.RELEASE, op)
    k = next(n for n in range(len(want)) if n not in exp[op] and len(want[n]) == 33)
    exp[op] = {**ROUTE.load_expected()[op], k: [want[k]]}
    v = judge(REPO / "runtime/src/operators.js", REPO / "runtime/src", tmp_path / "b", records, ops=(op,), expected=exp)
    assert not passes(v) and {d[2] for d in v["stale"]} == {k}


def test_complex_ops_divergences_are_not_empty():
    """The committed divergences are a real set: operations whose port calls the maths library have some."""
    exp = ROUTE.load_expected()
    assert sum(len(v) for v in exp.values()) > 500 and {"pow", "cmath.acos", "cmath.sinh"} <= {k for k, v in exp.items() if v}


def test_complex_ops_control_stale_library_table_is_red(records, tmp_path):
    """A replay table that lacks a call the runtime makes is a failure, never a silent fall back to the host."""
    with gzip.open(LIBM, "rt", encoding="utf-8") as fh:
        t = json.load(fh)
    t.pop(next(k for k in t if k.startswith("atan2:")))
    short = tmp_path / "short.json.gz"
    with gzip.open(short, "wt", encoding="utf-8") as fh:
        json.dump(t, fh)
    v = judge(REPO / "runtime/src/operators.js", REPO / "runtime/src", tmp_path / "w", records, libm=short)
    assert v["miss"] >= 1 and not passes(v)


@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_complex_ops_control_planted_fault_is_red(fault, records, tmp_path):
    edits, _ = FAULTS[fault]
    dst = _scratch(tmp_path, edits)
    v = judge(dst / "operators.js", dst, tmp_path / "w", records)
    assert not passes(v) and (v["port"] or v["pinned"]), f"{fault} is not detected"
