"""The demo phone cleaner keeps every phone the earlier release cleaned, and adds the new formats.

`examples/dataframe-engine/kernels.py::clean_phone_s` replaced a cleaner whose whole rule was "keep the ASCII digits
of the text; clean when exactly ten remain" (`PREVIOUS` below, verbatim). The new cleaner must give the earlier value
for every input the earlier one cleaned, and clean the added formats (a `1` / `001` prefix, an `x` extension).

The inputs are GENERATED: number x separator x padding / surrounding text x prefix x extension x a digit of another
script inserted, so the axes are the characters a phone can carry, not a hand-picked list. Checked:
  * C1 compatibility: `PREVIOUS(x) is not None` implies `clean_phone_s(x) == PREVIOUS(x)` (on CPython);
  * C2 the added formats: for an input whose padding holds no `x` / `X`, the cleaned value is the generator's own
    expectation (the number for a `1` / `+1` / `001` prefix or none, with any extension; `None` for a foreign prefix);
  * C3 the twin: `clean_phone_re(x) == clean_phone_s(x)` for every input;
  * C4 the engine: `s.map(clean_phone_s, engine=wasm(fallback="raise"))` equals `s.map(clean_phone_s)` exactly (the
    lone-surrogate rows are excluded there: the str lane refuses them by name, see test_e2r4_sweep.py).
Paired controls: each mutant of `clean_phone_s` below (including the separator-whitelist rule of the intermediate
version) must make at least one of C1 / C2 / C3 RED on the same generated inputs.
"""
from __future__ import annotations

import importlib.util
import itertools
import json
import os
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EXAMPLE = REPO / "examples" / "dataframe-engine"
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _e2_frames as F  # noqa: E402

_spec = importlib.util.spec_from_file_location("demo_kernels_compat", EXAMPLE / "kernels.py")
K = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(K)


def PREVIOUS(raw: str) -> str | None:  # the earlier release's clean_phone_s, verbatim
    try:
        digits = "".join(c for c in raw.strip(" \t") if c in "0123456789")
        if len(digits) == 10:
            return f"+1-{digits[:3]}-{digits[3:6]}-{digits[6:]}"
        return None
    except (ValueError, AttributeError):
        return None


NUMBERS = [("555", "246", "8100"), ("212", "000", "0001"), ("909", "999", "9999")]
SEPS = ["", " ", "-", ".", "/", "_", "\t", ":", "–", " ", "　", "·", " - ", ") "]
PADS = [("", ""), (" ", " "), ("\t", "\t"), ("\n", ""), ("  ", "  "), ("　", ""), ("Tél ☎ ", " é"),
        ("phone: ", ""), ("(", ")"), ("🙂 ", ""), ("", " ☎"), ("Fax ", ""), ("", " x")]
PREFIXES = {"": "ok", "+1 ": "ok", "1 ": "ok", "1-": "ok", "+1-": "ok", "001 ": "ok", "001-": "ok",
            "+44 ": "none", "2 ": "none", "01 ": "none"}
EXTS = ["", " x12", " X7", "x9", " ext. 42", " x"]
INSERTS = ["", "５", "٥", "𝟓", "\ud800"]  # a full-width / Arabic-Indic / non-BMP digit, a lone surrogate


def generate() -> list[tuple[str, str | None]]:
    """(input, expected-or-None-when-not-modelled)."""
    out = []
    for (a, e, ln), sep, (pre_pad, post_pad), prefix, ext, ins in itertools.product(
            NUMBERS, SEPS, PADS, PREFIXES, EXTS, INSERTS):
        body = f"{prefix}{a}{sep}{e}{sep}{ln}"
        raw = f"{pre_pad}{ins}{body}{ext}{post_pad}"
        want = f"+1-{a}-{e}-{ln}"
        modelled = "x" not in (pre_pad + post_pad).lower() and not any(ch.isascii() and ch.isdigit() for ch in sep)
        if not modelled:
            exp = None
        elif PREFIXES[prefix] == "none":
            exp = "None"
        else:
            exp = want
        out.append((raw, exp))
    return out


CASES = generate()


def problems(clean) -> dict[str, list]:
    p = {"C1": [], "C2": [], "C3": []}
    for raw, exp in CASES:
        got = clean(raw)
        prev = PREVIOUS(raw)
        if prev is not None and got != prev:
            p["C1"].append((raw, prev, got))
        if exp is not None and got != (None if exp == "None" else exp):
            p["C2"].append((raw, exp, got))
        if K.clean_phone_re(raw) != got:
            p["C3"].append((raw, K.clean_phone_re(raw), got))
    return p


def test_the_generator_covers_every_axis():
    assert len(CASES) == len(NUMBERS) * len(SEPS) * len(PADS) * len(PREFIXES) * len(EXTS) * len(INSERTS)
    n_prev = sum(PREVIOUS(r) is not None for r, _ in CASES)
    n_new_only = sum(PREVIOUS(r) is None and K.clean_phone_s(r) is not None for r, _ in CASES)
    print(f"[compat] {len(CASES)} generated inputs; previous cleaner cleaned {n_prev}; "
          f"cleaned only by the new formats {n_new_only}")
    assert n_prev > 1000 and n_new_only > 1000


def test_c1_c2_c3_every_previously_cleaned_phone_is_kept_and_the_new_formats_clean():
    p = problems(K.clean_phone_s)
    n_prev = sum(PREVIOUS(r) is not None for r, _ in CASES)
    print(f"COMPAT previously-normalised inputs kept: {n_prev - len(p['C1'])}/{n_prev}")
    assert p == {"C1": [], "C2": [], "C3": []}, {k: v[:5] for k, v in p.items()}


def test_c1_the_review_witnesses():
    for raw in ["\t555-246-8100\t", "555/246/8100", "５555-246-8100", "Tél ☎ ５ 555-246-8100 é"]:
        assert PREVIOUS(raw) == "+1-555-246-8100" == K.clean_phone_s(raw) == K.clean_phone_re(raw), raw


# ---- the paired controls: mutants of clean_phone_s, each must be RED on the generated inputs
def _src_mutant(old: str, new: str):
    import inspect
    import textwrap

    src = textwrap.dedent(inspect.getsource(K.clean_phone_s))
    assert old in src, old
    ns = {"re": re}
    exec(src.replace(old, new, 1), ns)  # noqa: S102 -- a mutant of the shipped source, for the control only
    return ns["clean_phone_s"]


def whitelist_rule(raw: str) -> str | None:  # the intermediate version's rule (separators ` -.()+` only)
    try:
        s = raw.strip(" ")
        cut = s.find("x")
        up = s.find("X")
        if up >= 0 and (cut < 0 or up < cut):
            cut = up
        if cut >= 0:
            s = s[:cut]
        s = s.replace(" ", "").replace("-", "").replace(".", "").replace("(", "").replace(")", "").replace("+", "")
        if len(s) == 13:
            s = s.removeprefix("001")
        elif len(s) == 11 and s.startswith("1"):
            s = s[1:]
        if len(s) != 10 or s.strip("0123456789") != "":
            return None
        return "+1-" + s[:3] + "-" + s[3:6] + "-" + s[6:]
    except AttributeError:
        return None


MUTANTS = {
    "whitelist-rule": lambda: whitelist_rule,
    "cut-before-step1": lambda: _src_mutant("if len(digits) != 10:\n", "if True:\n"),
    "isdigit-not-ascii": lambda: _src_mutant('if c in "0123456789")\n        if len',
                                             'if c.isdigit())\n        if len'),
    "no-001-step": lambda: _src_mutant('len(digits) == 13 and digits.startswith("001")', "False"),
    "no-1-step (clean_phone_mut)": lambda: K.clean_phone_mut,
    "11-without-leading-1": lambda: _src_mutant('len(digits) == 11 and digits.startswith("1")', "len(digits) == 11"),
    "first-x-only": lambda: _src_mutant('if up >= 0 and (cut < 0 or up < cut):', "if False:"),
}


@pytest.mark.parametrize("name", list(MUTANTS))
def test_control_each_mutant_is_red(name):
    p = problems(MUTANTS[name]())
    red = {k: len(v) for k, v in p.items() if v}
    print(f"MUTANT {name}: RED {red}")
    assert red, f"the mutant {name} stayed GREEN on {len(CASES)} generated inputs"


# ---- C4: the engine, exactly engine="python"
def test_c4_the_engine_equals_engine_python_on_every_generated_input(tmp_path):
    pyths = Path(os.environ.get("PYTHSCRIBE_PYTHS") or REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    if not pyths.is_file():
        pytest.skip("a release `pyths` (PYTHSCRIBE_PYTHS, or target/release) is required")
    rows = [r for r, _ in CASES if "\ud800" not in r] + [None]
    (tmp_path / "rows.json").write_text(json.dumps(rows), encoding="utf-8")
    code = ("import json, pandas as pd, pandas.testing as pdt\nfrom kernels import clean_phone_s\nfrom pythscribe import wasm\n"
            f"s = pd.Series(json.load(open({str(tmp_path / 'rows.json')!r}, encoding='utf-8')), dtype='str')\n"
            "eng, ref = s.map(clean_phone_s, engine=wasm(fallback='raise')), s.map(clean_phone_s)\n"
            "pdt.assert_series_equal(eng, ref, check_exact=True)\n"
            "result = {'n': len(s), 'cleaned': int(ref.notna().sum())}\n")
    got = F.run_example(code, {"PYTHSCRIBE_PYTHS": str(pyths), "PYTHSCRIBE_NO_JIT": ""})
    print(f"ENGINE {got['n']} rows equal engine='python' ({got['cleaned']} cleaned)")
    assert got["n"] == len(rows)
