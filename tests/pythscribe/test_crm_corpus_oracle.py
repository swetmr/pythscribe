"""#534 C2: the oracle (`cr_ref`, `cr_ref_mpfr`) and the frozen corpus (plan C2; validation V-C0, V-C1,
NC-C8, NC-C10, NC-C13, NC-C19, P-C5). The value comparisons are bitwise, no tolerance; NaN results are
the canonical pattern."""
from __future__ import annotations

import copy
import fnmatch
import gzip
import hashlib
import json
import os
import random
import struct
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import pytest

from conftest import gate

HERE = Path(__file__).resolve().parent
CRM = HERE / "crm"
sys.path.insert(0, str(CRM))
import corpus_io  # noqa: E402

try:
    import cr_ref  # noqa: E402  (mpmath)
except ImportError:  # mpmath missing on this interpreter: the oracle tests are RED under REQUIRE_ORACLE
    cr_ref = None
import cr_ref_mpfr  # noqa: E402
import gen_divergence  # noqa: E402

REPO = HERE.parents[1]
CORPUS = CRM / "corpus"
MANIFEST = json.loads((CORPUS / "MANIFEST.json").read_text(encoding="utf-8"))
FUNCS = sorted(MANIFEST["functions"])


def need_mpmath():
    gate(cr_ref is not None, "mpmath (the cr_ref oracle) is not importable on this interpreter")


@pytest.fixture(scope="module")
def corpora():
    return {f: corpus_io.read(CORPUS / f"{f}.crmc.gz") for f in FUNCS}


def test_corpus_files_are_the_pinned_bytes():
    assert set(FUNCS) == {"exp", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "pow", "powf"}
    for f, e in MANIFEST["functions"].items():
        assert hashlib.sha256((CORPUS / e["file"]).read_bytes()).hexdigest() == e["sha256"], f


def floor_problems(c: dict, wc_rows: int) -> list[str]:
    t = {k: len(v) for k, v in c["tiers"].items()}
    p = []
    if t.get("W", 0) < min(20_000, wc_rows):
        p.append(f"{c['f']}: W {t.get('W', 0)} < floor")
    if c["f"] != "powf" and t.get("R", 0) < 3000:
        p.append(f"{c['f']}: R {t.get('R', 0)} < 3000")
    if c["f"] == "powf" and t.get("F", 0) < 3000:
        p.append(f"{c['f']}: F {t.get('F', 0)} < 3000")
    if t.get("S", 0) < 60:
        p.append(f"{c['f']}: S {t.get('S', 0)} < 60")
    if c["f"] == "pow" and t.get("T", 0) == 0:
        p.append("pow: no T tier")
    return p


def test_v_c1_row_count_floors_and_nc_c13(corpora):
    for f, c in corpora.items():
        assert floor_problems(c, MANIFEST["functions"][f]["wc"]["rows"]) == [], f
    shrunk = copy.deepcopy(corpora["exp"])
    shrunk["tiers"]["R"] = shrunk["tiers"]["R"][:2999]
    assert floor_problems(shrunk, MANIFEST["functions"]["exp"]["wc"]["rows"]) == ["exp: R 2999 < 3000"]


def _sample(rows, n, seed):
    r = random.Random(seed)
    return rows if len(rows) <= n else r.sample(rows, n)


def test_committed_expectations_equal_the_live_oracle_and_nc_c8(corpora):
    """A deterministic sample of every tier recomputed by the LIVE cr_ref; NC-C8: one committed bit
    flipped is RED, through the comparison against the live oracle."""
    need_mpmath()
    for f, c in corpora.items():
        w = c["w"]
        for tier, rows in c["tiers"].items():
            for fl, args, e in _sample(rows, 150 if tier == "W" else 80, f"{f}:{tier}"):
                assert cr_ref.canonical(cr_ref.cr(f, args), w) == e, (f, tier, [hex(a) for a in args])
    fl, args, e = corpora["exp"]["tiers"]["W"][7]
    assert cr_ref.canonical(cr_ref.cr("exp", args)) != (e ^ 1), "NC-C8: a flipped committed bit must disagree with the oracle"


def test_v_c0_4_subnormal_witnesses_are_exact_and_nc_c19_b_is_red():
    need_mpmath()
    x = float.fromhex("0x1.deeea11683f49p-537")
    exact = cr_ref.round_fraction(Fraction(x) ** 2)
    assert exact == 3, "the exact-rational square rounds once to 3·2^-1074"
    b = cr_ref.float_to_bits
    assert cr_ref.cr("pow", [b(x), b(2.0)]) == 3
    x32 = cr_ref.float_to_bits(float.fromhex("0x1.2236b6p-71"), 32)
    assert cr_ref.round_fraction(Fraction(cr_ref.bits_to_float(x32, 32)) ** 2, 32) == 165
    assert cr_ref.cr("powf", [x32, cr_ref.float_to_bits(2.0, 32)]) == 165
    try:
        cr_ref.GRADUAL_UNDERFLOW = False
        assert cr_ref.cr("pow", [b(x), b(2.0)]) == 4, "NC-C19 (b): the unbounded-exponent rounding gives 4·2^-1074"
        assert cr_ref.cr("powf", [x32, cr_ref.float_to_bits(2.0, 32)]) == 164
    finally:
        cr_ref.GRADUAL_UNDERFLOW = True


def test_v_c0_2_the_ziv_loop_reports_undecided():
    need_mpmath()
    b = cr_ref.float_to_bits
    # (a) the cap forced below the first precision: no precision pair exists
    with pytest.raises(cr_ref.Undecided):
        cr_ref.ziv(lambda p: cr_ref.to_mpf(b(1.5)), precs=())
    # (b) exp.wc's first row (2^-53): the 60-bit evaluation rounds to 1.0, the 124-bit one to 1+2^-52
    row = [0x3CA0000000000000]
    from mpmath import libmp as L

    assert cr_ref.round_mpf(L.mpf_exp(cr_ref.to_mpf(row[0]), 60, "n")) == 0x3FF0000000000000
    assert cr_ref.round_mpf(L.mpf_exp(cr_ref.to_mpf(row[0]), 124, "n")) == 0x3FF0000000000001
    try:
        cr_ref.PRECS = (60,)
        with pytest.raises(cr_ref.Undecided):
            cr_ref.cr("exp", row)
    finally:
        cr_ref.PRECS = cr_ref.DEFAULT_PRECS
    assert cr_ref.cr("exp", row) == 0x3FF0000000000001, "the clean cap decides the same row"


def test_v_c0_3_midpoints_are_decided_exactly_and_a_tie_error_is_red():
    need_mpmath()
    b = cr_ref.float_to_bits
    rows = [((3.0, 34.0), 16677181699666568.0), ((134217727.0, 2.0), 18014398241046528.0),
            ((68718952449.0, 1.5), 18014192351838208.0), ((81.0, 1.25), 243.0)]
    for (x, y), want in rows:
        assert cr_ref.bits_to_float(cr_ref.cr("pow", [b(x), b(y)])) == want
    try:
        cr_ref.TIE_AWAY = True
        assert cr_ref.bits_to_float(cr_ref.cr("pow", [b(3.0), b(34.0)])) != 16677181699666568.0
    finally:
        cr_ref.TIE_AWAY = False


def test_v_c0_1_the_two_oracles_agree_on_the_committed_rows(corpora):
    """MPFR (primary for pow/powf) vs mpmath, on every committed row. RED under PYTHSCRIBE_REQUIRE_ORACLE when
    gmpy2 is missing. r1 (gmpy2 2.3.2 / MPFR 4.2.2 installed by the user, 2026-10-20): 0 disagreements on
    1,190,227 rows, and MPFR == MANIFEST on every full `.wc` file (evidence/c2/v_c0_1_*.txt)."""
    gate(cr_ref_mpfr.available(), "gmpy2 (MPFR, the second oracle) is not installed -- V-C0.1 cannot run")
    for f, c in corpora.items():
        for tier, rows in c["tiers"].items():
            for _, args, e in rows:
                assert cr_ref_mpfr.cr(f, args) == e, (f, tier, [hex(a) for a in args])


SNAN_CELLS = [  # (x, y) bits: the 6 pow.wc signalling-NaN cells + the (1, sNaN) / (sNaN, 2) rows of B2
    (0x7FF4000000000000, 0x0), (0x7FF4000000000000, 0x8000000000000000), (0x3FF0000000000000, 0x7FF4000000000000),
    (0x3FF0000000000000, 0xFFF4000000000000), (0xFFF4000000000000, 0x0), (0xFFF4000000000000, 0x8000000000000000),
    (0x7FF0000000000001, 0x0), (0x7FF0000000000001, 0x4000000000000000), (0x4000000000000000, 0x7FF0000000000001),
]


def test_r1_b2_nan_inputs_decide_by_class_in_both_oracles_and_cpython():
    """r1 B2 (F-SNAN reversed): live `cr_ref` (mpmath), `cr_ref_mpfr` (MPFR) and THIS CPython agree on every
    signalling-NaN cell, and `cr_outcome` composes to CPython's outcome for `math.pow` and `**`. Paired: the
    r0 rule (`pow(sNaN, ±0)` = NaN) disagrees with CPython on the first cell."""
    need_mpmath()
    gate(cr_ref_mpfr.available(), "gmpy2 (MPFR, the second oracle) is not installed")
    import py_outcomes

    one = 0x3FF0000000000000
    for x, y in SNAN_CELLS:
        mm = cr_ref.canonical(cr_ref.cr("pow", [x, y]))
        assert mm == cr_ref_mpfr.cr("pow", [x, y]), (hex(x), hex(y))
        for op in ("mpow", "pow"):
            cp = py_outcomes.cpython_outcome(op, 0, (x, y))
            assert py_outcomes.cr_outcome(op, (x, y), mm) == cp, (op, hex(x), hex(y), cp)
    assert cr_ref.cr("pow", [SNAN_CELLS[0][0], 0]) == one
    r0_rule = cr_ref.NAN64  # r0's F-SNAN answer
    assert ("value", r0_rule) != py_outcomes.cpython_outcome("mpow", 0, SNAN_CELLS[0]), "the r0 rule must be RED vs CPython"


def test_full_wc_digests_release_local():
    """The release-local job: every FULL `.wc` file (fetched by sha256) recomputed, digest == MANIFEST."""
    root = os.environ.get("PYTHS_CRM_WC_ROOT")
    if not root:  # opt-in by design (the release-local job sets it), never part of the pip suite
        pytest.skip("release-local job: PYTHS_CRM_WC_ROOT (the CORE-MATH clone at the pin) is not set")
    need_mpmath()
    import wc_format

    for f, e in MANIFEST["functions"].items():
        p = Path(root) / e["wc"]["path"]
        assert hashlib.sha256(p.read_bytes()).hexdigest() == e["wc"]["sha256"], f
        w = 32 if f == "powf" else 64
        rows = wc_format.parse_wc(p.read_text(), 2 if f in ("pow", "atan2", "powf") else 1, f32=(w == 32))
        if len(rows) > 60_000:
            continue  # the large files: hours of mpmath; the job runs them with --full (budgeted)
        got = corpus_io.result_digest([cr_ref.canonical(cr_ref.cr(f, r), w) for r in rows], w)
        assert got == e["wc"]["full_digest_cr_ref"], f


def test_corpus_is_a_licensed_core_math_component():
    """The W rows are CORE-MATH data: every corpus file on disk is covered by a vendored.json component
    whose notice carries the CORE-MATH LICENSE (NC-C3's corpus arm starts from the files on disk)."""
    v = json.loads((REPO / "third_party/vendored.json").read_text(encoding="utf-8"))

    def covered(vend) -> list[str]:
        bad = []
        for p in sorted(CORPUS.glob("*.crmc.gz")):
            rel = p.relative_to(REPO).as_posix()
            comps = [c for c in vend["components"] if any(fnmatch.fnmatch(rel, g) for g in c.get("paths", []))]
            if len(comps) != 1:
                bad.append(f"{rel}: covered by {len(comps)} component(s)")
                continue
            notice = (REPO / comps[0]["notice_files"][0]).read_text(encoding="utf-8")
            if (REPO / "third_party/core-math/LICENSE").read_text(encoding="utf-8") not in notice:
                bad.append(f"{rel}: its notice lacks the CORE-MATH LICENSE")
        return bad

    assert covered(v) == []
    v2 = copy.deepcopy(v)
    v2["components"] = [c for c in v2["components"] if c["name"] != "core-math-corpus"]
    assert covered(v2), "NC-C3 (corpus arm): the component removed must be RED"


# ---------------------------------------------------------------------- the CPython divergence list
ORACLE = os.environ.get("PYTHS_ORACLE_PYTHON", "py -3.14")


def _oracle(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([*ORACLE.split(), str(CRM / "gen_divergence.py"), *args], capture_output=True, text=True)


def test_p_c5_the_divergence_list_is_exact_on_this_platform():
    r = _oracle(["--check"])
    gate("no committed list" not in r.stderr or r.returncode == 0, r.stderr)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("key", ["win-ucrt-cpython3.14.7", "linux-glibc2.39-cpython3.14.7"])
def test_nc_c10_deleted_added_row_and_missing_platform_are_red(key):
    rows = gen_divergence.decode(gen_divergence.list_path(key).read_bytes())
    assert len(rows) > 1000
    deleted = rows[1:]
    assert any(x.startswith("NEW") for x in gen_divergence.check_rows(deleted, rows))
    extra = rows + [dict(rows[0], args=["3ff0000000000000"], op="math.exp", cpython="4005bf0a8b145769", cr="4005bf0a8b145769")]
    assert any(x.startswith("VANISHED") for x in gen_divergence.check_rows(extra, rows))
    assert not gen_divergence.list_path("nowhere-cpython0.0").is_file()


def test_nc_c10_another_glibc_has_no_committed_list(monkeypatch):
    """E2.3 (plan Q1 (b)): the Linux key carries the glibc version, so a different glibc finds NO committed list
    (loud: P-C5's "no committed list" -- a skip locally, a failure under REQUIRE_ORACLE), never a wrong list."""
    import platform as _pf

    monkeypatch.setattr(gen_divergence.sys, "platform", "linux")
    monkeypatch.setattr(_pf, "libc_ver", lambda *a, **k: ("glibc", "2.17"))
    assert gen_divergence.platform_key().startswith("linux-glibc2.17-")
    assert not gen_divergence.list_path().is_file()


def test_the_dev_list_holds_the_16_d5p_tie_rows():
    rows = gen_divergence.decode(gen_divergence.list_path("win-ucrt-cpython3.14.7").read_bytes())
    keys = {(r["op"], r["int_base"], tuple(r["args"])) for r in rows}
    h = lambda x: "%016x" % struct.unpack("<Q", struct.pack("<d", x))[0]  # noqa: E731
    want = []
    for x, y, ib in ((0.5, 1075.0, False), (-0.5, 1075.0, False), (2.0, -1075.0, False), (-2.0, -1075.0, False),
                     (0.25, 537.5, False), (2.0, -1075.0, True), (-2.0, -1075.0, True), (134217727.0, 2.0, False)):
        for op in ("pow", "mpow"):
            want.append((op, ib, (h(x), h(y))))
    assert all(k in keys for k in want), [k for k in want if k not in keys]
    assert len(want) == 16


def test_atan2_tiny_quotient_midpoint_is_decided_exactly():
    """Found by the C3 lanes: y/x is an EXACT subnormal midpoint and atan(t) lies t^3/3 below it, where no
    Ziv precision separates the two (both precisions round the tie half-even). The exact bounds decide it,
    and the in-WASM CORE-MATH routine agrees (0x80093968d3fb1181, rounded toward zero)."""
    need_mpmath()
    y, x = 12759386939085693699, 8142508126285856768
    t = cr_ref._exact_float(y, 64) / cr_ref._exact_float(x, 64)
    lo = cr_ref.round_fraction(t + Fraction(1, 2 ** 3000))   # t < 0: atan(t) lies just inside, toward zero
    hi = cr_ref.round_fraction(t)                              # the tie itself, half-even
    assert lo != hi, "the quotient is an exact midpoint"
    assert cr_ref.cr("atan2", [y, x]) == 0x80093968D3FB1181 == lo
