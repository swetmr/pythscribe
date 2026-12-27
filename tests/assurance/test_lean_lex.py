"""verification/comparator/lean_lex.py -- the ONE comment/string-aware Lean view behind every textual
Lean scan (axiom_footprint's escape-hatch scan, lean_gate.sh's sorry/admit belt, whole_tree_axiom_gate's
source-theorem enumeration).

SPOTs: the in-run paired controls (planted REAL uses RED on their line; nested block / doc / module-doc /
line-comment / string mentions GREEN; unterminated comment / string and a stray `-/` UNLEXABLE) pass on the
shipped lexer, and each plausible wrong lexer (the two pre-fix scanners included) turns them RED.
SPOTs through the shipped scan: `axiom_footprint.scan_escape_hatches` on the REAL verification/ tree
is clean, and the doc-comment prose that tripped the old scan is still present (the fix is not vacuous).
PBT: random sources assembled from code / comment / string / char segments with a known ground truth;
`code_only` keeps exactly the code words, in place (also over Lean's token classes: Unicode primed
identifiers, char literals glued to Unicode operators).
ORACLE (r2, B1): every plant that Lean 4.31 compiles (`lake env lean`) is checked against Lean itself --
Lean's `declaration uses 'sorry'` lines == the scan's sorry-family hit lines -- and each r1-era wrong lexer
(prime after any non-ASCII char, comment body at i+2, form feed ending a line comment, splitlines
numbering, kept `«...»` text) makes that differential disagree. Skipped by name without `lake`.
"""
from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import sys
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

REAL = Path(__file__).resolve().parents[2]
COMP = REAL / "verification" / "comparator"
sys.path.insert(0, str(COMP))
import lean_lex as L  # noqa: E402



def _load_axiom_footprint():
    spec = importlib.util.spec_from_file_location("axiom_footprint_t", COMP / "axiom_footprint.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


AF = _load_axiom_footprint()
ESC = AF.ESCAPE_RE                  # the gate's own pattern and words (one authority, not a copy)
WORDS = AF.ESCAPE_WORDS
SA = re.compile(r"\b(sorry|admit)\b")


def _blank(s: str) -> str:
    return "".join(c if c == "\n" else " " for c in s)


# ---- plausible WRONG lexers (each must turn the paired controls RED) --------------------------------
def _old_axiom_footprint(src):      # only lines STARTING with `--` were skipped
    return "\n".join("" if ln.lstrip().startswith("--") else ln for ln in src.split("\n"))


def _old_whole_tree(src):           # non-nested `/-.*?-/` regex, applied to a fixed point
    rx = re.compile(r"/-.*?-/", re.S)
    prev = None
    while prev != src:
        prev, src = src, rx.sub(lambda m: _blank(m.group(0)), src)
    return src


def _old_lean_gate(src):            # nested comments, but no string lexing and no fail-closed
    out, i, n, d = list(src), 0, len(src), 0
    while i < n:
        two = src[i:i + 2]
        if d:
            if two in ("/-", "-/"):
                d += 1 if two == "/-" else -1; out[i] = out[i + 1] = " "; i += 2; continue
            if out[i] != "\n":
                out[i] = " "
            i += 1
        elif two == "/-":
            d = 1; out[i] = out[i + 1] = " "; i += 2
        elif two == "--":
            while i < n and src[i] != "\n":
                out[i] = " "; i += 1
        else:
            i += 1
    return "".join(out)


def _swallow_errors(src):           # the shipped lexer with fail-closed removed
    try:
        return REAL_CODE_ONLY(src)
    except L.LeanLexError:
        return _blank(src)


REAL_CODE_ONLY = L.code_only
MUTANTS = {"blank-everything": _blank, "old-axiom_footprint-linescan": _old_axiom_footprint,
           "old-whole_tree-non-nested": _old_whole_tree, "old-lean_gate-no-strings": _old_lean_gate,
           "no-fail-closed": _swallow_errors}


def test_paired_controls_pass_on_the_shipped_lexer():
    assert L.paired_controls(ESC, WORDS) == []
    assert L.paired_controls(SA, ("sorry", "admit")) == []


@pytest.mark.parametrize("name", sorted(MUTANTS))
def test_each_wrong_lexer_turns_the_controls_red(name, monkeypatch):
    monkeypatch.setattr(L, "code_only", MUTANTS[name])
    fails = L.paired_controls(ESC, WORDS)
    assert fails, f"mutant {name} survived the paired controls"


def test_unlexable_sources_fail_closed():
    for src in ("/- /- x -/\n", 'def s := "abc\n', "theorem t : True := trivial -/\n",
                'def s := s!"{ (1 : Nat)"\n', "def x := «foo\n", 'def s := r#"abc"\n'):
        with pytest.raises(L.LeanLexError):
            L.code_only(src)


@pytest.mark.parametrize("src,kept,gone", [
    ("/- a /- b sorry -/ c sorry -/ theorem t : True := sorry\n", ["theorem", "sorry"], []),
    ('def s : String := "-- x" ++ "/- y"\ntheorem t : True := sorry\n', ["sorry"], ["x", "y"]),
    ("def c : Char := '\"'\ntheorem t : True := sorry -- trailing\n", ["sorry"], ["trailing"]),
    ("theorem h' : True := trivial -- sorry\n", ["h'"], ["sorry"]),
    ('def s : String := s!"pre {(sorry : Nat)} post"\n', ["sorry"], ["pre", "post"]),
    ('def r : String := r#"has "quote" and -- not a comment"#\ntheorem t : True := sorry\n', ["sorry"], ["quote"]),
    ("def «odd -- name» : Nat := 1\ntheorem t : True := sorry\n", ["sorry"], ["odd"]),
])
def test_spots(src, kept, gone):
    code = L.code_only(src)
    assert len(code) == len(src) and code.count("\n") == src.count("\n")
    for w in kept:
        assert w in code, (w, code)
    for w in gone:
        assert not re.search(rf"\b{re.escape(w)}\b", code), (w, code)


def test_real_tree_is_clean_and_the_prose_that_tripped_the_old_scan_is_still_there():
    assert AF.scan_escape_hatches() == []
    exc = (REAL / "verification" / "ExcPropagation.lean").read_text(encoding="utf-8")
    # non-vacuity: the doc-comment prose the old line scan reported (ExcPropagation.lean :59, :2014) exists
    old_hits = [i for i, ln in enumerate(exc.splitlines(), 1)
                if not ln.lstrip().startswith("--") and ESC.search(ln)]
    assert old_hits, "the old false positives are gone from the source: this test no longer discriminates"


# ---- PBT: a source assembled from segments with known kind --------------------------------------------
IDENT = st.sampled_from(["sorry", "admit", "native_decide", "foo", "h'", "x1", "theorem", "trivial"])
TEXT = st.lists(st.sampled_from(list("ab -/{}\"'\\!#\n") + ["sorry", "admit", "native_decide"]),
                max_size=12).map("".join)


def _comment_body(t: str) -> str:   # a body that cannot close or open a comment
    return t.replace("-/", "- /").replace("/-", "/ -").rstrip("-/").lstrip("-/") or "x"


@st.composite
def segments(draw):
    out = []
    for _ in range(draw(st.integers(1, 12))):
        kind = draw(st.sampled_from(["code", "line", "block", "nested", "doc", "str", "char"]))
        if kind == "code":
            out.append(("code", draw(IDENT)))
        elif kind == "line":
            out.append(("drop", "-- " + draw(TEXT).replace("\n", " ") + "\n"))
        elif kind == "block":
            out.append(("drop", "/- " + _comment_body(draw(TEXT)) + " -/"))
        elif kind == "nested":
            out.append(("drop", "/- " + _comment_body(draw(TEXT)) + " /- " + _comment_body(draw(TEXT)) + " -/ " +
                        _comment_body(draw(TEXT)) + " -/"))
        elif kind == "doc":
            out.append(("drop", "/-- " + _comment_body(draw(TEXT)) + " -/"))
        elif kind == "str":
            body = draw(TEXT).replace("\\", "\\\\").replace('"', '\\"')
            out.append(("str", '"' + body + '"'))
        else:
            out.append(("str", draw(st.sampled_from(["'a'", "'\"'", "'\\''", "'-'", "'/'"]))))
    return out


@settings(max_examples=400, deadline=None)
@given(segments())
def test_pbt_code_only_keeps_exactly_the_code_words(segs):
    src = " ".join(t for _, t in segs) + "\n"
    code = L.code_only(src)
    assert len(code) == len(src) and code.count("\n") == src.count("\n")
    expect = [t for k, t in segs if k == "code"]
    got = re.findall(r"[A-Za-z_][A-Za-z0-9_']*", code)
    assert got == expect, (src, code)


# ---- PBT over Lean's token classes: Unicode identifiers with primes, char literals glued to operators --
U_IDENT = st.sampled_from(["sorry", "foo", "h'", "h₁'", "α'", "café'", "x₁", "ℕ'", "theorem"])
GLUE = st.sampled_from(["⟨", "≠", "→", "×", "∧", "λ", "(", ",", " "])   # none is an identifier character
U_WORD = r"[A-Za-z_αéℕ][A-Za-z0-9_'₁αéℕ]*"


@st.composite
def u_segments(draw):
    out = []
    for _ in range(draw(st.integers(1, 10))):
        kind = draw(st.sampled_from(["code", "char", "str", "line"]))
        if kind == "code":
            out.append(("code", draw(U_IDENT)))
        elif kind == "char":                                     # a char literal glued to a non-ident char
            out.append(("str", draw(GLUE) + draw(st.sampled_from(["'\"'", "'-'", "'/'", "'\\''", "'\\\\'"]))))
        elif kind == "str":
            out.append(("str", '"' + draw(st.sampled_from(["a\\\"b", "-- x", "/- y", "sorry", "\\u0041"])) + '"'))
        else:
            out.append(("drop", "-- " + draw(st.sampled_from(["sorry", "\"", "'\"'", "x\x0cy"])) + "\n"))
    return out


@settings(max_examples=400, deadline=None)
@given(u_segments())
def test_pbt_unicode_token_classes(segs):
    src = " ".join(t for _, t in segs) + "\n"
    code = L.code_only(src)
    assert len(code) == len(src) and code.count("\n") == src.count("\n")
    assert re.findall(U_WORD, code) == [t for k, t in segs if k == "code"], (src, code)


# ---- the reviewer's reproducers and the S1 / S2 / S3 cases, through the shipped scan ------------------
@pytest.mark.parametrize("src,line", [
    ("def p : Char × Nat := ⟨'\"', 1⟩\ntheorem t : True := sorry\ndef g : String := \"a\\\"b\"\n", 2),   # B1 p30
    ("def f (c : Char) : Bool := c≠'\"'\ntheorem t : True := sorry\ndef g : String := \"a\\\"b\"\n", 2),  # B1 p10c
    ("/-/- -/ theorem t : True := sorry\ndef q : String := \"-/\"  -- \"\n", 1),                        # S1 p11
    ("theorem ok : True := trivial -- a\x0c then sorry\ntheorem t : True := sorry\n", 2),                # S3 p24
    ("def s : String := \"\\u0022\" ++ \"x\"\ntheorem t : True := sorry\n", 2),                          # S2
])
def test_review_reproducers_are_hits_on_their_line(tmp_path, src, line):
    f = tmp_path / "Repro.lean"
    f.write_text(src, encoding="utf-8", newline="\n")
    assert [h[1] for h in L.scan_files([f], SA)] == [line]


def test_doc_comment_opened_by_slash_lexes(tmp_path):              # S1 p27: valid Lean, no false RED
    f = tmp_path / "Doc.lean"
    f.write_text("/--/ body -/\ntheorem ok : True := trivial\n", encoding="utf-8", newline="\n")
    assert L.scan_files([f], SA) == []


def test_identifier_classes_follow_lean():
    for ch in "aZ_αΩϊἀℕé" + chr(0x1D49C):
        assert L.is_id_first(ch), ch
    for ch in "⟨⟩≠→×÷λΠΣ.₁" + "0'!?" + "∀∃·":
        assert not L.is_id_first(ch), ch
    for ch in "a9_'!?₁ₐᵢⱼαé":
        assert L.is_id_rest(ch), ch
    for ch in "⟨≠→×÷λ.-\"":
        assert not L.is_id_rest(ch), ch


# ---- wrong lexers for the r2 classes: each must turn the paired controls RED ---------------------------
_SRC = (COMP / "lean_lex.py").read_text(encoding="utf-8")


def _text_mutant(name, *edits):
    """The shipped lexer with `edits` applied; each edit's target must occur exactly once (no silent no-op)."""
    s = _SRC
    for old, new in edits:
        assert s.count(old) == 1, (name, old)
        s = s.replace(old, new)
    mod = types.ModuleType(f"lean_lex_{name}")
    exec(compile(s, f"<lean_lex mutant {name}>", "exec"), mod.__dict__)
    return mod


TEXT_MUTANTS = {
    "comment-body-at-i+2": [("depth, j = 1, i + 3", "depth, j = 1, i + 2")],
    "line-comment-ends-at-form-feed": [('k = src.find("\\n", i)',
                                        'k = min([x for x in (src.find("\\n", i), src.find("\\x0c", i)) if x != -1]'
                                        ' or [-1])')],
    "lines-numbered-by-splitlines": [('_KEEP = frozenset("\\n\\r")', '_KEEP = frozenset("\\n\\r\\x0c")'),
                                     ('return code_only(src).split("\\n")', 'return code_only(src).splitlines()'),
                                     ('zip(raw.split("\\n"), code)', 'zip(raw.splitlines(), code)')],
    "prime-after-any-non-ascii (the r1 lexer)": [
        ("    return _is_ascii_alpha(ch) or ch == \"_\" or _is_letter_like(ch)\n",
         "    return _is_ascii_alpha(ch) or ch == \"_\" or ord(ch) > 127\n"),
        ("            or _is_letter_like(ch) or _is_subscript_alnum(ch))\n",
         "            or ord(ch) > 127)\n")],
    "ascii-only-identifiers": [
        ("    return _is_ascii_alpha(ch) or ch == \"_\" or _is_letter_like(ch)\n",
         "    return _is_ascii_alpha(ch) or ch == \"_\"\n"),
        ("            or _is_letter_like(ch) or _is_subscript_alnum(ch))\n", "            )\n")],
    "escaped-identifier-text-kept (the r1 lexer)": [
        ("                blank(i + 1, k)                  # a name, never a keyword", "                # ")],
    "letterlike-without-latin1 (pre-4.31 ranges)": [
        ("            or (0x00C0 <= v <= 0x00FF and v not in (0x00D7, 0x00F7))  # Latin-1 letters, but × and ÷\n"
         "            or 0x0100 <= v <= 0x017F)", "            )")],
}


@pytest.mark.parametrize("name", sorted(TEXT_MUTANTS))
def test_each_r2_wrong_lexer_turns_the_controls_red(name):
    mut = _text_mutant(re.sub(r"\W", "_", name), *TEXT_MUTANTS[name])
    assert mut.paired_controls(ESC, WORDS), f"mutant {name} survived the paired controls"


def test_s4_spellings_are_scanned_and_the_old_pattern_misses_them():
    old = re.compile(r"\bsorry\b|\badmit\b|^\s*axiom\s|native_decide")
    fails = L.paired_controls(old, WORDS)
    assert any(f.startswith("decide +native/real-use:") for f in fails), fails
    assert any(f.startswith("sorryAx/real-use:") for f in fails), fails
    assert L.paired_controls(ESC, WORDS) == []


# ---- S5: an unlexable source is a gate FAILURE line, not a traceback -----------------------------------
def _load_whole_tree():
    spec = importlib.util.spec_from_file_location("whole_tree_t", COMP / "whole_tree_axiom_gate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("src,unlexable", [("/- never closed\ntheorem t : True := trivial\n", True),
                                           ("/- closed -/\ntheorem t : True := trivial\n", False)])
def test_whole_tree_reports_unlexable_as_a_gate_failure(tmp_path, monkeypatch, capsys, src, unlexable):
    wt = _load_whole_tree()
    f = tmp_path / "M.lean"
    f.write_text(src, encoding="utf-8", newline="\n")
    monkeypatch.setattr(wt, "discover_source_modules", lambda: {"M": f})
    fails = wt.completeness_check(["M"], {"M.t"}, verbose=False)
    assert any(x.startswith("UNLEXABLE (fail closed): M.lean:") for x in fails) is unlexable, fails
    rc = wt.main(["whole_tree_axiom_gate.py", "count"])
    out = capsys.readouterr().out
    assert (rc, "GATE FAILED: UNLEXABLE (fail closed): M.lean:" in out) == ((1, True) if unlexable else (0, False))


# ---- the ORACLE: Lean itself, on every plant that compiles --------------------------------------------
LAKE = shutil.which("lake")
SORRY_FAMILY = re.compile(r"\b(sorry|admit|sorryAx)\b")
_LEAN_SORRY = re.compile(r"\.lean:(\d+):\d+: warning: declaration uses [`']sorry[`']")


def _lean(path):
    r = subprocess.run([LAKE, "env", "lean", str(path)], cwd=REAL / "verification", capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=300)
    return r.returncode, r.stdout + r.stderr


needs_lake = pytest.mark.skipif(LAKE is None,
                                reason="test_lean_oracle_differential: `lake` is not on PATH (no Lean oracle)")


@pytest.fixture(scope="module")
def lean_compiled(tmp_path_factory):
    """{(word, plant): (file, Lean's sorry-warning lines)} for every plant Lean compiles (exit 0); each plant
    is compiled once (≤4 Lean processes at a time, each with a timeout)."""
    d = tmp_path_factory.mktemp("lean_oracle")
    jobs = []
    for w in WORDS:
        for name, src, _want in L.plants(w):
            f = d / L.plant_file_name(w, name)
            f.write_text(src, encoding="utf-8", newline="\n")
            jobs.append((w, name, f))
    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(lambda j: _lean(j[2]), jobs))
    return {(w, name): (f, {int(m.group(1)) for m in _LEAN_SORRY.finditer(out)})
            for (w, name, f), (rc, out) in zip(jobs, results) if rc == 0}


def _oracle_diffs(lexer, compiled):
    diffs = []
    for (w, name), (f, lean_lines) in sorted(compiled.items()):
        scan_lines = {h[1] for h in lexer.scan_files([f], SORRY_FAMILY)}
        if lean_lines != scan_lines:
            diffs.append(f"{w}/{name}: Lean sorry lines {sorted(lean_lines)} != scan {sorted(scan_lines)}")
    return diffs


@needs_lake
def test_lean_oracle_differential(lean_compiled):
    """For every plant Lean compiles, Lean's `declaration uses 'sorry'` warning lines are EXACTLY the lines the
    shipped scan reports for the sorry family. Non-vacuous: the B1 / S1 / S3 / prime plants and a floor of
    plants must be among those Lean compiles."""
    assert _oracle_diffs(L, lean_compiled) == []
    must = {(w, n) for w in ("sorry", "admit", "sorryAx")
            for n in ("glued-char-after-angle", "glued-char-after-ne", "comment-opener-slash",
                      "line-comment-formfeed", "primed-ident-subscript", "primed-ident-greek",
                      "primed-ident-latin1", "doc-comment-slash", "real-use")} | {("sorry", "escaped-identifier")}
    assert must <= set(lean_compiled), sorted(must - set(lean_compiled))
    assert len(lean_compiled) >= 80, len(lean_compiled)
    assert sum(1 for _f, lines in lean_compiled.values() if lines) >= 20     # Lean really reported sorries


@needs_lake
@pytest.mark.parametrize("name", ["prime-after-any-non-ascii (the r1 lexer)", "comment-body-at-i+2",
                                  "line-comment-ends-at-form-feed", "lines-numbered-by-splitlines",
                                  "escaped-identifier-text-kept (the r1 lexer)"])
def test_lean_oracle_differential_catches_the_wrong_lexers(lean_compiled, name):
    """Paired control of the oracle differential: with each wrong lexer, Lean and the scan disagree."""
    mut = _text_mutant(re.sub(r"\W", "_", name), *TEXT_MUTANTS[name])
    assert _oracle_diffs(mut, lean_compiled), f"the Lean differential did not see mutant {name}"
