"""V-U2, the ucd_ref leg (spec 25-09-26-lib-full-unicode-strings; plan MU0 exit "ucd_ref matches CPython on all
0x110000 cps for every section-3 operation"): the reference decoder over the COMMITTED blob equals live CPython 3.14.7
for every single-cp op of tools/ucd/ucd_check.py, one child process per op (<= 60 s each, sequential), plus the
contextual corpus. Paired controls: the ASCII-only-table, flag-bit-swap and decimal-offset mutants of V-U2, each RED
on its named witness.
"""
from __future__ import annotations

import json

import pytest

import _oracle as O

OPS = [op for fam in O.ucd_check.OP_FAMILIES.values() for op in fam]
SWEEP = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
import ucd_ref, ucd_check
u = ucd_ref.UCD.load(sys.argv[2])
w, c = ucd_check.sweep(u, [sys.argv[3]])
print(json.dumps({"count": c[sys.argv[3]], "witnesses": [ascii(x) for x in w.get(sys.argv[3], [])]}))
'''


def _child(code, *args, timeout=O.CHILD_TIMEOUT):
    r = O.run_python(O.oracle("3.14"), ["-c", code, str(O.UCD_TOOLS), *map(str, args)], timeout=timeout)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout)


@pytest.mark.parametrize("op", OPS)
def test_ucd_ref_equals_cpython_on_every_code_point(op):
    got = _child(SWEEP, O.ucd_ref.DEFAULT_BLOB, op)
    assert got["count"] == 0, f"{op}: {got['count']} cps differ; first: {got['witnesses']}"


CTX = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
import ucd_ref, ucd_check
bad = ucd_check.ctx_check(ucd_ref.UCD.load(sys.argv[2]))
print(json.dumps({op: [ascii(x) for x in v] for op, v in bad.items()}))
'''


def test_ucd_ref_equals_cpython_on_the_contextual_corpus():
    """Final_Sigma / title / capitalize / swapcase contexts, NFC/NFKC composition runs, the numeric corpus."""
    bad = _child(CTX, O.ucd_ref.DEFAULT_BLOB)
    assert bad == {}, bad


MUTANTS = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
import ucd_ref, ucd_check
blob = open(sys.argv[2], "rb").read()
a, f, d = (ucd_ref.mutant(blob, k) for k in ("ascii-only", "flag-swap", "decimal-offset"))
nondec = [cp for cp in range(0x80, 0x110000) if chr(cp).isdecimal()]
print(json.dumps({
  "ascii_isalpha_red": sum(1 for cp in range(0x110000) if chr(cp).isalpha() != a.isalpha(chr(cp))),
  "ascii_nonascii_decimals_red": sum(1 for cp in nondec if not a.isdecimal(chr(cp))),
  "n_nonascii_decimals": len(nondec),
  "flag_swap_A_islower": f.islower("A"),
  "decimal_offset_int": ucd_check.outcome(lambda s: d.int_(s), "١٢٣"),
  "clean_int": ucd_check.outcome(lambda s: ucd_ref.UCD(blob).int_(s), "١٢٣"),
}))
'''


def test_v_u2_mutants_are_red():
    """CONTROLS (V-U2): ASCII-only-table RED on >= 136,000 `isalpha` cps and on all 750 non-ASCII decimal digits;
    flag-bit-swap RED on 'A'.islower() (False -> True); decimal-offset RED on int('١٢٣') (123 -> 234). The clean
    reference gives 123 through the same harness."""
    got = _child(MUTANTS, O.ucd_ref.DEFAULT_BLOB, timeout=120)
    assert got["ascii_isalpha_red"] >= 136000, got
    assert got["n_nonascii_decimals"] == 750 and got["ascii_nonascii_decimals_red"] == 750, got
    assert got["flag_swap_A_islower"] is True and "A".islower() is False
    assert got["decimal_offset_int"] == ["ok", 234] and got["clean_int"] == ["ok", 123], got


EXPECT = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
import ucd_ref
u = ucd_ref.UCD.load(sys.argv[2])
preds = ["isalpha", "isdigit", "isdecimal", "isnumeric", "isalnum", "isspace", "isupper", "islower", "istitle",
         "isprintable", "isidentifier"]
maps = ["lower", "upper", "casefold", "title", "capitalize", "swapcase"]
P = {p: sum(1 for cp in range(0x110000) if getattr(u, p)(chr(cp))) for p in preds}
M = {m: sum(1 for cp in range(0x110000) if getattr(u, m)(chr(cp)) != chr(cp)) for m in maps}
N = {f: sum(1 for cp in range(0x110000) if u.normalize(f, chr(cp)) != chr(cp)) for f in ("NFC", "NFD", "NFKC", "NFKD")}
print(json.dumps({"preds": P, "maps": M, "norm": N}))
'''


def test_promoted_gen_expect_agrees_with_the_reference():
    """The promoted evidence generator (gen_expect.py, the input of MU1's JS decoder sweep) and ucd_ref count the same
    per-op non-default entries over all cps."""
    cmd = O.oracle("3.14")
    exp = O.cpython_expectations(cmd)
    assert exp["version"] == O.PINNED_PYTHON and exp["ucd"] == "16.0.0"
    ref = _child(EXPECT, O.ucd_ref.DEFAULT_BLOB, timeout=180)
    assert {k: exp[k] for k in ("preds", "maps", "norm")} == ref
