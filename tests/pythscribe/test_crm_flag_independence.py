"""#534 C1 gate `crm-flag-independence` (validation; requirements §3.1, §4.8, H3) with NC-C16, NC-C21 and
the C1 arm of NC-C6.

* The reader sets are DERIVED at test time (scripts/crm/fenv_readers.py: call-graph reachability over
  clang's IR), never read from PROVENANCE.md; PROVENANCE.md must MATCH the derivation.
* NC-C16: the blob rebuilt with the shim answering ALL flags set, and each single flag, gives modules
  that are byte-identical OR bit-identical on every committed corpus row; a planted flag-dependent
  routine is RED; the `fegetexceptflag` `*p = 0` write is load-bearing (a shim unit TU).
* NC-C21: the include-only non-reader is absent, a planted reachable caller present, a planted
  unreachable caller absent (a text grep would get the last one wrong).
* NC-C6 (rounding-mode reads, FE_UPWARD): PAIRED for pow (RED on its committed differentiating rows);
  INAPPLICABLE for sin/cos/tan by an asserted reachability derivation, with (i) the byte-level linkage control.
"""
from __future__ import annotations

import math
import re
import shutil
import struct
import subprocess
import sys

import pytest

from _crm_support import BLOB_DIR, CRM_UNITS, REPO, ROUTINES, bcb, build, c2_corpus, diff_rows, run_rows, unit_bytes

sys.path.insert(0, str(REPO / "scripts" / "crm"))
import fenv_readers  # noqa: E402

FIX = REPO / "tests" / "pythscribe" / "fixtures" / "crm"
PROV = REPO / "third_party" / "core-math" / "PROVENANCE.md"
SHIM = REPO / "scripts" / "crm" / "shim"


def provenance_table(text: str) -> dict[str, dict]:
    block = text.split("<!-- fenv-classification", 1)[1].split("<!-- /fenv-classification -->", 1)[0]
    out = {}
    for ln in block.splitlines():
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) == 4 and cells[0] not in ("routine", "---") and not cells[0].startswith("-"):
            out[cells[0]] = {k: ([] if v == "-" else v.split(",")) for k, v in
                             zip(("rounding_reads", "flag_reads", "flag_writes"), cells[1:])}
    return out


def match(derived: dict, table: dict) -> list[str]:
    bad = []
    for f in sorted(set(derived) | set(table)):
        if f not in table:
            bad.append(f"{f}: derived but absent from PROVENANCE.md")
        elif f not in derived:
            bad.append(f"{f}: in PROVENANCE.md but not a routine")
        elif derived[f] != table[f]:
            bad.append(f"{f}: PROVENANCE.md {table[f]} != derived {derived[f]}")
    return bad


@pytest.fixture(scope="module")
def derived():
    return fenv_readers.derive()


def test_reader_sets_are_derived_and_provenance_matches(derived):
    # the derivation covers exactly the CORE-MATH routines: every one of them, and no UCD entry (MU2 2.3)
    assert sorted(derived) == sorted(ROUTINES)
    sets = fenv_readers.reader_sets(derived)
    assert sets["rounding_reads"] == ["cos", "pow", "sin", "tan"]
    assert sets["flag_reads"] == ["atan2", "pow", "powf"]
    assert match(derived, provenance_table(PROV.read_text(encoding="utf-8"))) == []


def test_provenance_audit_entry_removed_is_red(derived):
    t = provenance_table(PROV.read_text(encoding="utf-8"))
    t2 = dict(t)
    del t2["atan2"]
    assert any("atan2" in x for x in match(derived, t2))
    # the entry AND its classification flipped to "no reader": still RED, the expectation is the derivation
    t3 = dict(t, atan2={"rounding_reads": [], "flag_reads": [], "flag_writes": []})
    assert any("atan2" in x for x in match(derived, t3))


def test_nc_c21_trio_discriminates_reachability_from_text():
    recipe = bcb.load_recipe()
    root = bcb.check_toolchain(recipe)
    g = fenv_readers.ir_graph(FIX / "nc_c21_trio.c", recipe, root)
    rd = lambda fn: bool(fenv_readers.reach(g, fn) & fenv_readers.ROUND)  # noqa: E731
    assert not rd("cr_inc"), "(i) include-only non-reader must be absent"
    assert rd("cr_reach"), "(ii) planted reachable caller must be present"
    assert not rd("cr_unreach"), "(iii) planted unreachable caller must be absent"
    text = (FIX / "nc_c21_trio.c").read_text()
    assert text.count("fegetround") >= 2, "the r3 grep derivation (the mutant) would put cr_unreach/cr_inc in the set"


def test_nc_c21_planted_caller_in_exp_joins_the_set_and_provenance_goes_red(tmp_path, derived):
    src = tmp_path / "exp.c"
    s = (REPO / "third_party/core-math/src/binary64/exp/exp.c").read_text(encoding="utf-8")
    anchor = "double cr_exp(double x){"
    assert anchor in s
    src.write_text(s.replace(anchor, anchor + " if (fegetround() == FE_UPWARD) x = -x;", 1), encoding="utf-8")
    d2 = fenv_readers.derive(src_override={"third_party/core-math/src/binary64/exp/exp.c": str(src)})
    assert d2["exp"]["rounding_reads"] == ["fegetround"]
    assert any(x.startswith("exp:") for x in match(d2, provenance_table(PROV.read_text(encoding="utf-8"))))


@pytest.fixture(scope="module")
def corpus():
    """The FULL committed C2 corpus (W, T, R, S / F), which holds the atan2 t == 0 / corr == 0 and the
    pow / powf exact-restore rows, so every flag-reading path executes under the mutant shims."""
    return c2_corpus()


def _corpus_equal(clean_dir_bytes, mut_dir, corpus) -> dict[str, list[int]]:
    diffs = {}
    for unit, u in CRM_UNITS.items():
        mb = unit_bytes(mut_dir, unit)
        if mb == clean_dir_bytes[unit]:
            continue
        for e in u["entries"]:
            rows = corpus[e]
            d = diff_rows(run_rows(clean_dir_bytes[unit], e, rows), run_rows(mb, e, rows))
            if d:
                diffs[e] = d
    return diffs


@pytest.mark.parametrize("flags", [61, 1, 4, 8, 16, 32])
def test_nc_c16_flag_mutant_shims_are_value_neutral(flags, tmp_path, corpus):
    out = tmp_path / f"f{flags}"
    build(out, units=sorted(CRM_UNITS), shim_define=[f"CRM_SHIM_FLAGS={flags}"])
    clean = {u: (BLOB_DIR / f"{u}.wasm").read_bytes() for u in CRM_UNITS}
    assert _corpus_equal(clean, out, corpus) == {}, f"a routine's VALUE depends on the exception flags ({flags})"


def _standalone(tmp, src, defines, export, include=SHIM):
    r = bcb.load_recipe()
    root = bcb.check_toolchain(r)
    o, w = tmp / f"{src.stem}.o", tmp / f"{src.stem}_{'_'.join(defines) or 'clean'}.wasm"
    subprocess.run([bcb.tool(root, "clang"), *r["cflags"], *r["sanitizer_cflags"], f"-I{include}",
                    *[f"-D{d}" for d in defines], "-c", str(src), "-o", str(o)], check=True, capture_output=True)
    subprocess.run([bcb.tool(root, "wasm-ld"), "--no-entry", f"--export={export}", str(o), "-o", str(w)],
                   check=True, capture_output=True)
    return w.read_bytes()


def _call(wasm: bytes, export: str, *args):
    import wasmtime

    e = wasmtime.Engine()
    s = wasmtime.Store(e)
    inst = wasmtime.Instance(s, wasmtime.Module(e, wasm), [])
    return inst.exports(s)[export](s, *args)


def test_nc_c16_planted_flag_dependent_routine_is_red(tmp_path):
    clean = _call(_standalone(tmp_path, FIX / "planted_flag.c", ["CRM_SHIM_FLAGS=0"], "cr_exp"), "cr_exp", 1.1)
    mut = _call(_standalone(tmp_path, FIX / "planted_flag.c", ["CRM_SHIM_FLAGS=32"], "cr_exp"), "cr_exp", 1.1)
    assert clean != mut, "the invariance gate must see a routine that branches on fetestexcept(FE_INEXACT)"


def test_fegetexceptflag_shim_writes_its_output(tmp_path):
    assert _call(_standalone(tmp_path, FIX / "fegetexceptflag_unit.c", [], "unit"), "unit") == 0
    mshim = tmp_path / "shim"
    shutil.copytree(SHIM, mshim)
    f = mshim / "fenv.h"
    t = f.read_text()
    t2 = t.replace("*p = (fexcept_t)(m & CRM_SHIM_FLAGS); return 0;", "(void)p; (void)m; return 0;")
    assert t2 != t
    f.write_text(t2)
    assert _call(_standalone(tmp_path, FIX / "fegetexceptflag_unit.c", [], "unit", include=mshim), "unit") == 7, \
        "with the *p = 0 write removed the unit returns its initial 7 (deterministic, no uninitialised read)"


# NC-C6 (H3, Q9 = (a)): the rounding-mode readers under the FE_UPWARD mutant shim. Every DERIVED rounding
# reader is either PAIRED (a test asserts >= 1 differing committed row under FE_UPWARD) or INAPPLICABLE with a
# reachability derivation that a test asserts (T7: inapplicable is not pass). A new reader that is neither is
# RED (`test_nc_c6_every_rounding_reader_is_paired_or_inapplicable`).
NC_C6_PAIRED = {"pow"}
NC_C6_INAPPLICABLE = {
    f: ("the only fegetround() is in subnormalize_dint, reached only for a SUBNORMAL accurate-path result; "
        "no binary64 input gives one (test_nc_c6_is_inapplicable_for_trig_by_reachability)")
    for f in ("sin", "cos", "tan")
}
# The smallest distance from a binary64 x to a multiple of pi/2 is the published worst case for argument
# reduction, x = 6381956970095103 * 2^797 (Muller, "Elementary Functions", the Kahan-McDonald continued-fraction
# search): 4.687e-19 ~ 2^-61. It bounds |sin x| near k*pi, |cos x| near (k+1/2)*pi and |tan x| near k*pi from
# below, ~2^961 times the largest subnormal (2^-1022); away from those points the values are larger still.
TRIG_MIN_ABS = 4.0e-19
FAST_PATH_MAX = float.fromhex("0x1.7137449123ef6p-26")


def _nc_c6_unclassified(d) -> set[str]:
    return set(fenv_readers.reader_sets(d)["rounding_reads"]) - NC_C6_PAIRED - set(NC_C6_INAPPLICABLE)


def test_nc_c6_every_rounding_reader_is_paired_or_inapplicable(derived, tmp_path):
    assert set(fenv_readers.reader_sets(derived)["rounding_reads"]) == NC_C6_PAIRED | set(NC_C6_INAPPLICABLE)
    assert not NC_C6_PAIRED & set(NC_C6_INAPPLICABLE)
    assert _nc_c6_unclassified(derived) == set()
    # paired control: a planted fegetround() caller in exp makes exp a reader that is neither -> RED
    src = tmp_path / "exp.c"
    t = (REPO / "third_party/core-math/src/binary64/exp/exp.c").read_text(encoding="utf-8")
    anchor = "double cr_exp(double x){"
    assert anchor in t
    src.write_text(t.replace(anchor, anchor + " if (fegetround() == FE_UPWARD) x = -x;", 1), encoding="utf-8")
    d2 = fenv_readers.derive(src_override={"third_party/core-math/src/binary64/exp/exp.c": str(src)})
    assert _nc_c6_unclassified(d2) == {"exp"}


def test_nc_c6_fe_upward_is_red_on_pow(tmp_path, corpus, derived):
    assert "pow" in fenv_readers.reader_sets(derived)["rounding_reads"]
    out = tmp_path / "up"
    build(out, units=["pow"], shim_define=["CRM_SHIM_ROUND=0x800"])
    d = diff_rows(run_rows((BLOB_DIR / "pow.wasm").read_bytes(), "pow", corpus["pow"]), run_rows(unit_bytes(out, "pow"), "pow", corpus["pow"]))
    assert d, "NC-C6 on pow: FE_UPWARD changed no row -- the control would be vacuous"


def _c_function_body(src: str, header: str) -> str:
    i = src.index(header)
    j = src.index("{", i)
    depth = 0
    for k in range(j, len(src)):
        depth += {"{": 1, "}": -1}.get(src[k], 0)
        if depth == 0:
            return src[j:k + 1]
    raise AssertionError(header)


def test_nc_c6_is_inapplicable_for_trig_by_reachability(corpus):
    """The derivation, asserted (S1): for sin/cos/tan the FE_UPWARD arm cannot change a value."""
    for f in ("sin", "cos", "tan"):
        src = (REPO / f"third_party/core-math/src/binary64/{f}/{f}.c").read_text(encoding="utf-8")
        # (1) exactly one fegetround() call, and it is inside subnormalize_dint
        calls = [m.start() for m in re.finditer(r"fegetround\s*\(\s*\)", src)]
        body = _c_function_body(src, "static inline void subnormalize_dint(dint64_t *a)")
        lo = src.index(body)
        assert len(calls) == 1 and lo <= calls[0] < lo + len(body), f"{f}: fegetround outside subnormalize_dint"
        # (2) subnormalize_dint returns before the switch unless the exponent is <= -1023 (a subnormal result)
        assert re.match(r"\{\s*if \(a->ex > -1023\)\s*return;", body), f"{f}: the early return changed"
        assert body.index("return;") < body.index("fegetround"), f
        # (3) it is reached only from dint_tod, the accurate path's conversion
        assert len(re.findall(r"subnormalize_dint\s*\(a\)", src)) == 1, f
    # (4) |x| <= FAST_PATH_MAX never reaches the accurate path: sin and tan return x (cos returns ~1)
    sin_src = (REPO / "third_party/core-math/src/binary64/sin/sin.c").read_text(encoding="utf-8")
    assert "if (ux <= 0x3e57137449123ef6)" in sin_src
    # (5) outside the fast path no result is subnormal: |result| >= TRIG_MIN_ABS >> 2^-1022. The committed
    #     corpus (the CORE-MATH worst cases, the huge-argument rows, the published hardest sin argument) is
    #     consistent with the bound; the bound itself is the published one above.
    assert TRIG_MIN_ABS > 2.0 ** -1022 * 2.0 ** 900
    # the bound's witness: x = 6381956970095103 * 2^797 (exact) is the double closest to a multiple of pi/2
    # (an ODD one: |cos x| = |1/tan x| = 4.687e-19, |sin x| = 1); any libm is relatively accurate here
    hard = math.ldexp(6381956970095103, 797)
    assert TRIG_MIN_ABS <= abs(math.cos(hard)) < 5e-19 and abs(math.sin(hard)) > 0.5
    assert TRIG_MIN_ABS <= 1.0 / abs(math.tan(hard)) < 5e-19
    for f in ("sin", "cos", "tan"):
        m = min(
            (abs(_f(int(e, 16))) for a, e in corpus[f] if e != "nan" and FAST_PATH_MAX < abs(_f(a[0])) < float("inf")),
            default=None,
        )
        assert m is not None and m >= TRIG_MIN_ABS, (f, m)


def test_nc_c6_i_the_fe_upward_shim_changes_the_trig_bytes(tmp_path):
    """(i) the LINKAGE control: the FE_UPWARD mutant shim must change the trig unit's bytes, which proves
    the fegetround reader is linked into the blob (it is value-neutral by the derivation above; the
    3.26M-row FE_UPWARD run over sin.wc/cos.wc/tan.wc, evidence/c1/nc_c6_fe_upward_trig_full_wc.txt, is
    EVIDENCE of that neutrality, not a paired control: it cannot go RED by construction)."""
    out = tmp_path / "up"
    build(out, units=["trig"], shim_define=["CRM_SHIM_ROUND=0x800"])
    assert unit_bytes(out, "trig") != (BLOB_DIR / "trig.wasm").read_bytes(), \
        "NC-C6 (i): the FE_UPWARD shim left the trig bytes unchanged -- the reader is not linked"


def _f(b: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", b))[0]


@pytest.fixture(autouse=True, scope="module")     # module: before `derived`, which runs the pinned clang itself
def _toolchain():
    from _crm_support import need_toolchain

    need_toolchain()

