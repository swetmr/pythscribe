"""V-U9 exhaustive leg -- code-point string order on the SHIPPED runtime (A.4-U validation V-U9, requirements 3.5).

CPython's order of every string of length 0..3 over the boundary alphabet (minus the D-S9 shape) is computed in this
process: str order is code-point order in every CPython 3 (no Unicode data is involved), so the running interpreter
is a valid reference. `cmp_exhaustive.mjs` runs the shipped `pyLt` / `pyGt` / `pyLe` / `pyGe` on every ordered pair
(12,194,064), the 200,000 direct `<` samples, `sorted()` and the `.sort(__pyStrKeyCmp)` key comparator. Unmutated:
0 mismatches. Paired controls: each V-U9 comparator mutant, applied to a COPY of the shipped `ucd.js` /
`operators.js`, is RED with the mismatch count measured in the spec evidence (`evidence/differential/r3/cmp_node.out.txt`).
"""
from __future__ import annotations

import itertools
import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

import _oracle as O

REPO = Path(__file__).resolve().parents[3]
RUNTIME = REPO / "runtime" / "src"
HARNESS = Path(__file__).resolve().parent / "cmp_exhaustive.mjs"
ALPHABET = [0x41, 0x7F, 0x80, 0xD7FF, 0xD800, 0xDBFF, 0xDC00, 0xDFFF, 0xE000, 0xFF5A, 0xFFFD, 0xFFFF, 0x10000, 0x1F600,
            0x10FFFF]
CMP_ANCHOR = "export function __ucdCmp(a, b) {\n"
FAST_PATH = "    if (x < 0xD800 && y < 0xD800) return x < y ? -1 : 1;\n"
BACKUP = ("        if (h >= 0xD800 && h <= 0xDBFF && ((x >= 0xDC00 && x <= 0xDFFF) || (y >= 0xDC00 && y <= 0xDFFF))) "
          "i--;\n")
R2_RULE = (
    "    { const n0 = Math.min(a.length, b.length); let k = 0; while (k < n0 && a.charCodeAt(k) === b.charCodeAt(k)) k++;\n"
    "      if (k === a.length || k === b.length) return Math.sign(a.length - b.length);\n"
    "      const x = a.charCodeAt(k), y = b.charCodeAt(k), sx = x >= 0xD800 && x <= 0xDFFF, sy = y >= 0xD800 && y <= 0xDFFF;\n"
    "      if (sx && !sy && y >= 0xE000) return 1; if (sy && !sx && x >= 0xE000) return -1; return Math.sign(x - y); }\n")

# (id, file, old, new, expected pyLt pair mismatches): the counts are the spec's measured ones (requirements 3.5);
# the fast-path-range mutant's count is measured here (2026-10-18, MU1) and pinned. (The shipped fast path keys on
# the first DIFFERING units both being < U+D800, not on a whole-string surrogate scan, so the spec's one-side
# whole-string mutant has no counterpart; its plausible wrong twin is the range bound taken as U+E000, which lets a
# surrogate unit through as if it were its own cp.)
MUTANTS = [
    ("native", "ucd.js", CMP_ANCHOR, CMP_ANCHOR + "    return a < b ? -1 : a > b ? 1 : 0;\n", 2434952),
    ("r2_rule", "ucd.js", CMP_ANCHOR, CMP_ANCHOR + R2_RULE, 2714584),
    ("no_backup", "ucd.js", BACKUP, "", 112896),
    ("fast_path_range_e000", "ucd.js", FAST_PATH, FAST_PATH.replace("0xD800", "0xE000"), 924920),
    ("pyLt_arm_dropped", "operators.js",
     '    if (typeof a === "string" && typeof b === "string") return __ucdCmp(a, b) < 0;\n', "", 2434952),
]


def _strings():
    hi = lambda c: 0xD800 <= c <= 0xDBFF  # noqa: E731
    lo = lambda c: 0xDC00 <= c <= 0xDFFF  # noqa: E731
    out = []
    for n in range(4):
        for t in itertools.product(ALPHABET, repeat=n):
            if any(hi(t[i]) and lo(t[i + 1]) for i in range(n - 1)):
                continue  # D-S9: a JS string cannot hold a high cp followed by a low cp
            out.append("".join(map(chr, t)))
    return out


@pytest.fixture(scope="module")
def oracle(tmp_path_factory):
    rnd = random.Random(11)
    s = _strings()
    order = sorted(s)
    samples = []
    for _ in range(200000):
        a, b = rnd.choice(s), rnd.choice(s)
        samples.append([a, b, a < b])
    p = tmp_path_factory.mktemp("cmp") / "oracle.json"
    p.write_text(json.dumps({"order": order, "samples": samples}, ensure_ascii=True), encoding="utf-8")
    assert len(order) == 3492
    return p


def _run(src_dir: Path, oracle_path: Path, full: bool = False) -> dict:
    cmd = [*O.host_cmd("node"), str(HARNESS), str(src_dir), str(oracle_path)] + (["full"] if full else [])
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def _mutated_copy(tmp: Path, rel: str, old: str, new: str) -> Path:
    dst = tmp / "src"
    shutil.copytree(RUNTIME, dst, ignore=shutil.ignore_patterns("*.map", "*.test.mjs", "fixtures"))
    f = dst / rel
    text = f.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"mutant anchor not unique in {rel}: {old!r}"
    f.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
    return dst


def test_shipped_order_equals_cpython_on_every_pair(oracle):
    got = _run(RUNTIME, oracle, full=True)
    assert got["pairs"] == 3492 * 3492
    assert (got["pairsBad"], got["otherOpsBad"], got["samplesBad"]) == (0, 0, 0), got
    assert got["sortedOk"] and got["keyCmpOk"], got


@pytest.mark.parametrize("mid,rel,old,new,want", MUTANTS, ids=[m[0] for m in MUTANTS])
def test_comparator_mutant_goes_red(mid, rel, old, new, want, oracle, tmp_path):
    got = _run(_mutated_copy(tmp_path, rel, old, new), oracle)
    assert got["pairsBad"] == want, f"mutant {mid}: {got['pairsBad']} pair mismatches, expected {want}: {got}"
    assert not (got["sortedOk"] and got["keyCmpOk"]) or rel == "operators.js", got
