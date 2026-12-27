"""V-U10 (repr, every code point) and V-U12 (the ASCII fast path) exhaustive legs on the SHIPPED runtime
(A.4-U validation V-U10, V-U12).

- V-U10: `pyRepr(chr(cp))` equals CPython's `repr(chr(cp))` for all 0x110000 cps (lone surrogates included).
  Paired control: the assigned-only mutant (Cn printed raw, the pre-MU1 `__NP_RANGES` shape) is RED on ~819,000 cps.
- V-U12 (ASCII casing / classes are identical in every CPython 3, so the running interpreter is the reference
  there): every str op the R-U-L3 fast path or an ASCII scanner serves equals CPython on all 128 single ASCII cps and
  on 3,000 derandomized ASCII strings (the table path equals CPython by V-U2, so this is fast path == table path).
  Paired controls (the wrong-entry and lying-flag mutants) live in test_runtime_mutants.py; the wrong-entry mutant is
  also run here over the whole ASCII input set.
"""
from __future__ import annotations

import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

import _oracle as O

REPO = Path(__file__).resolve().parents[3]
RUNTIME = REPO / "runtime" / "src"
HARNESS = Path(__file__).resolve().parent / "exhaustive_str.mjs"

OPS = {"Lower": str.lower, "Upper": str.upper, "Casefold": str.casefold, "Title": str.title,
       "Capitalize": str.capitalize, "Swapcase": str.swapcase, "Isalpha": str.isalpha, "Isdigit": str.isdigit,
       "Isdecimal": str.isdecimal, "Isnumeric": str.isnumeric, "Isalnum": str.isalnum, "Isspace": str.isspace,
       "Isupper": str.isupper, "Islower": str.islower, "Istitle": str.istitle, "Isprintable": str.isprintable,
       "Isidentifier": str.isidentifier, "Strip": str.strip, "Lstrip": str.lstrip, "Rstrip": str.rstrip,
       "Split": str.split, "Splitlines": str.splitlines}


def _node(src: Path, *args, timeout=60) -> object:
    r = subprocess.run([*O.host_cmd("node"), "--max-old-space-size=2048", str(HARNESS), str(src), *args], capture_output=True,
                       timeout=timeout, encoding="utf-8", errors="surrogatepass")
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


def _copy_mutated(tmp: Path, rel: str, old: str, new: str) -> Path:
    dst = tmp / "src"
    shutil.copytree(RUNTIME, dst, ignore=shutil.ignore_patterns("*.map", "*.test.mjs", "fixtures"))
    f = dst / rel
    text = f.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"mutant anchor not unique in {rel}"
    f.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
    return dst


_CPY_REPR = "import json, sys; sys.stdout.write(json.dumps([repr(chr(c)) for c in range(0x110000)]))"


def _cpython_reprs() -> list[str]:
    """repr(chr(cp)) from the PINNED oracle (printability is Unicode-version dependent: never the running Python)."""
    r = O.run_python(O.oracle("3.14"), ["-c", _CPY_REPR], timeout=O.CHILD_TIMEOUT)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


def _repr_mismatches(src: Path) -> list[int]:
    got = _node(src, "repr")
    want = _cpython_reprs()
    assert len(got) == len(want) == 0x110000
    return [cp for cp in range(0x110000) if got[cp] != want[cp]]


def test_repr_every_code_point_equals_cpython():
    bad = _repr_mismatches(RUNTIME)
    assert not bad, f"{len(bad)} cps differ, first {[hex(c) for c in bad[:10]]}"


def test_repr_assigned_only_mutant_is_red(tmp_path):
    src = _copy_mutated(tmp_path, "ucd.js", "export function __ucdPrintable(cp) {\n",
                        "export function __ucdPrintable(cp) {\n    if (/\\p{Cn}/u.test(String.fromCodePoint(cp))) "
                        "return true;\n")
    bad = _repr_mismatches(src)
    assert len(bad) > 800000 and 0x378 in bad, f"mutant differs on only {len(bad)} cps"


def _ascii_inputs() -> list[str]:
    rnd = random.Random(1213)
    pool = [chr(c) for c in range(128)]
    out = list(pool)
    for _ in range(3000):
        out.append("".join(rnd.choice(pool) for _ in range(rnd.randint(0, 12))))
    return out


def _ascii_mismatches(src: Path, tmp: Path) -> dict:
    inputs = _ascii_inputs()
    p = tmp / "ascii_inputs.json"
    p.write_text(json.dumps({"inputs": inputs}), encoding="utf-8")
    got = _node(src, "ascii", str(p))
    bad = {}
    for op, f in OPS.items():
        want = [f(s) for s in inputs]
        diffs = [inputs[i] for i, (g, w) in enumerate(zip(got[op], want)) if g != w]
        if diffs:
            bad[op] = (len(diffs), diffs[:3])
    return bad


def test_ascii_fast_path_equals_cpython_on_every_ascii_input(tmp_path):
    bad = _ascii_mismatches(RUNTIME, tmp_path)
    assert not bad, bad


def test_ascii_wrong_entry_mutant_is_red(tmp_path):
    src = _copy_mutated(tmp_path, "ucd.js", "return __isAscii(s) ? __pyFnCall(__pyExcHost(s.toLowerCase), s) : undefined;",
                        "return __isAscii(s) ? s.toLowerCase().replaceAll(\"i\", \"\\u0131\") : undefined;")
    bad = _ascii_mismatches(src, tmp_path)
    assert bad.get("Lower", (0, []))[0] > 0, bad
