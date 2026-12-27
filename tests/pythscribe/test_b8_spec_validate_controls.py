"""#518 (B8) paired negative controls for the spec-validate gates (`spec-validate-str`, `spec-validate-dict`).

Each gate differentially checks a Python transliteration of a Lean model against REAL CPython. Its control is a
FALSE-WORLD twin of the model: the REGISTERED gate file is imported as a module, ONE model function is replaced by a
planted mutant (a plausible transliteration slip), and the gate's own `main()` must go RED (exit 1) with a `[FAIL]` row
naming the mutated method. GREEN-BEFORE: the unmutated module returns 0 in the same process, so the RED is the
mutant's. The gate's `main()` reads the model functions as module globals at call time, so the mutant is what the
gate executes -- a gate that stopped comparing (or a model it never called) would stay GREEN and fail this test.
"""
from __future__ import annotations

import sys
from pathlib import Path

from conftest import import_module_from

REPO = Path(__file__).resolve().parents[2]


def _run(mod, capsys) -> tuple[int, str]:
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(100000)                     # what the gate's own `__main__` sets
    try:
        rc = mod.main()
    finally:
        sys.setrecursionlimit(old)
    return rc, capsys.readouterr().out


def test_spec_validate_str_planted_model_mutant_is_red(capsys, monkeypatch):
    mod = import_module_from(REPO / "verification" / "spec_validate_strmethods.py")
    rc, out = _run(mod, capsys)
    assert rc == 0 and "checks passed" in out, out[-2000:]          # GREEN-BEFORE

    def is_prefix_drops_last(needle, hay):           # mutant: the last code point of the needle is never compared
        if len(needle) <= 1:
            return len(hay) >= len(needle)
        return needle[0] == hay[0] and is_prefix_drops_last(needle[1:], hay[1:]) if hay else False

    monkeypatch.setattr(mod, "sm_is_prefix", is_prefix_drops_last)
    rc, out = _run(mod, capsys)
    assert rc == 1, out[-2000:]
    assert "[FAIL] startswith " in out and "checks FAILED" in out, out[-2000:]


def test_spec_validate_dict_planted_model_mutant_is_red(capsys, monkeypatch):
    mod = import_module_from(REPO / "verification" / "spec_validate_dictmethods.py")
    rc, out = _run(mod, capsys)
    assert rc == 0 and "checks passed" in out, out[-2000:]          # GREEN-BEFORE

    def lookup_first_wins(k, es):                    # mutant: the FIRST entry wins (CPython: the last write wins)
        for k2, v in es:
            if k2 == k:
                return v
        return None

    monkeypatch.setattr(mod, "dict_lookup", lookup_first_wins)
    rc, out = _run(mod, capsys)
    assert rc == 1, out[-2000:]
    assert "[FAIL] lookup " in out and "checks FAILED" in out, out[-2000:]
