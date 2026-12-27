#!/usr/bin/env python3
"""lean_lex -- the ONE comment/string-aware view of a Lean 4 source for every textual Lean scan.

Every textual scan over `verification/*.lean` reads the source through `code_only` / `code_lines`:
  * the escape-hatch scan of `comparator/axiom_footprint.py` (`gate`, and the `global_sorry_count`,
    decl lines and theorem count it writes into formalization.yaml), via `scan_files`;
  * the `sorry`/`admit` belt at the end of `scripts/lean_gate.sh`, via `scan_files`;
  * the source-theorem enumeration of `comparator/whole_tree_axiom_gate.py` (completeness check and
    the LEAN_PIN theorem count), via `code_lines`.
So a word inside a comment or a string literal is never mistaken for code, and a source this lexer
cannot read fails CLOSED instead of hiding code.

`code_only(src)` returns `src` with every character of a comment, and the CONTENT of every string /
char literal, replaced by a space. `\\n` and `\\r` are kept and nothing moves. Lines are numbered on
`\\n` only, as Lean numbers them (`code_lines` and `scan_files` split on `\\n`, never with
`str.splitlines`, which also breaks on form feeds, U+2028 and the like), so the line and column of
the code that remains are those Lean reports.

Lexical rules, as Lean 4.31 `Lean.Parser.Basic` (`whitespace`, `finishCommentBlock`, `tokenFnAux`,
`identFnAux`, `charLitFnAux`, `strLitFnAux`, `quotedCharCoreFn`) and `Init.Meta.Defs`
(`isIdFirst`, `isIdRest`, `isLetterLike`, `isSubScriptAlnum`) define them:
  * `--` starts a line comment that runs to the next `\\n` (only `\\n` ends it).
  * `/-` starts a block comment (`/--` doc comments and `/-!` module docs are block comments). Lean
    consumes the opener's THIRD character with the opener (`/-X`, `/--`, `/-!`), so the body starts
    three characters in: `/--/ x -/` is one doc comment. Block comments NEST: inside one, only `/-`
    (depth + 1) and `-/` (depth - 1) are significant; strings and `--` are NOT lexed inside a comment.
  * An identifier starts with an `isIdFirst` character (ASCII letter, `_`, or `isLetterLike`) and runs
    over `isIdRest` characters (ASCII letters and digits, `_ ' ! ?`, `isLetterLike`,
    `isSubScriptAlnum`). It is consumed as ONE token, so the `'` in `h'`, `h₁'`, `α'` is part of the
    identifier. Every other non-ASCII character (`⟨`, `≠`, `→`, `×`, `λ`, ...) is NOT an identifier
    character, and a `'` after it begins a char literal.
  * `"..."` is a string literal: a backslash escapes the next character (Lean's escapes are `\\\\`,
    `\\"`, `\\'`, `\\n`, `\\t`, `\\r`, `\\xHH`, `\\uHHHH` and a `\\`-newline string gap; skipping the
    character after the backslash is exact for every one of them). It may span lines. In an
    interpolated string (the identifier token `s!`, `m!` or `f!` right before the `"`) an unescaped `{`
    opens a code hole, lexed as code up to its matching `}` (comments and strings nest inside the hole).
  * `r"..."`, `r#"..."#` (any number of `#`) are raw strings, recognised at a token start only (an `r`
    inside an identifier is the identifier's): no escapes.
  * A `'` at a token start that is not followed by another `'` begins a char literal: `'c'`, `'\\n'`,
    `'\\x41'`, `'\\u0041'`.
  * `«...»` is an escaped identifier (Lean takes everything up to the `»`): a NAME, never a keyword, so
    its content is blanked like a literal's (`«sorry»` is not a `sorry`), and `--`, `/-` and `"` inside
    it are not lexed.

Fail-closed (`LeanLexError`): an unterminated block comment, string, raw string, `«identifier»` or
interpolation hole, and a `-/` outside any comment (never code in Lean; here it means the lexer and the
source disagree, so nothing it reports could be trusted). `scan_files` turns that into a hit.

`paired_controls(pattern, words)` is the in-run negative control every scan that uses `scan_files`
runs on each gate run: planted REAL uses of each word in code must be hits on (exactly) the planted
line; mentions in nested block, doc, module-doc and line comments and in string literals must not be;
an unterminated comment / string and a stray `-/` must be UNLEXABLE hits. The plants include the
token-class cases (a char literal glued to a Unicode operator; primed subscripted / Greek / Latin-1
identifiers), the comment-opener cases (`/-/-`, `/--/`) and a form feed inside a line comment.
`tests/assurance/test_lean_lex.py` checks every plant that Lean compiles against Lean itself.
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path

__all__ = ["LeanLexError", "code_only", "code_lines", "line_of", "scan_files", "paired_controls",
           "is_id_first", "is_id_rest", "plants", "plant_ok"]


class LeanLexError(ValueError):
    """The source cannot be lexed: the scan must fail closed, not report green."""


# Lean's char-literal escapes (`quotedCharCoreFn isQuotableCharDefault`): exactly these, no `\u{..}`.
_CHAR_LIT = re.compile(r"""'(?:\\(?:x[0-9A-Fa-f]{2}|u[0-9A-Fa-f]{4}|[\\"'rnt])|[^\\'])'""", re.S)
_RAW_OPEN = re.compile(r'r(#*)"')
_INTERP_PREFIX = frozenset(("s!", "m!", "f!"))
_KEEP = frozenset("\n\r")                            # never blanked: the line structure is unchanged
_OPEN_ID, _CLOSE_ID = chr(0xAB), chr(0xBB)          # « »


def line_of(src: str, i: int) -> int:
    return src.count("\n", 0, i) + 1


# ---- Lean's identifier character classes (Init/Meta/Defs.lean, Lean 4.31.0) ---------------------------
def _is_letter_like(ch: str) -> bool:
    v = ord(ch)
    return ((0x3B1 <= v <= 0x3C9 and v != 0x3BB)                       # lower Greek, but lambda
            or (0x391 <= v <= 0x3A9 and v not in (0x3A0, 0x3A3))      # upper Greek, but Pi and Sigma
            or 0x3CA <= v <= 0x3FB                                    # Coptic
            or 0x1F00 <= v <= 0x1FFE                                  # polytonic Greek
            or 0x2100 <= v <= 0x214F                                  # letterlike block
            or 0x1D49C <= v <= 0x1D59F                                # script, double-struck, Fraktur
            or (0x00C0 <= v <= 0x00FF and v not in (0x00D7, 0x00F7))  # Latin-1 letters, but × and ÷
            or 0x0100 <= v <= 0x017F)                                 # Latin Extended-A


def _is_subscript_alnum(ch: str) -> bool:
    v = ord(ch)
    return 0x2080 <= v <= 0x2089 or 0x2090 <= v <= 0x209C or 0x1D62 <= v <= 0x1D6A or v == 0x2C7C


def _is_ascii_alpha(ch: str) -> bool:
    return ("a" <= ch <= "z") or ("A" <= ch <= "Z")


def is_id_first(ch: str) -> bool:
    """Lean `isIdFirst`: `Char.isAlpha` (ASCII) || `_` || `isLetterLike`."""
    return _is_ascii_alpha(ch) or ch == "_" or _is_letter_like(ch)


def is_id_rest(ch: str) -> bool:
    """Lean `isIdRest`: `Char.isAlphanum` (ASCII) || `_ ' ! ?` || `isLetterLike` || `isSubScriptAlnum`."""
    return (_is_ascii_alpha(ch) or "0" <= ch <= "9" or ch in "_'!?"
            or _is_letter_like(ch) or _is_subscript_alnum(ch))


def code_only(src: str) -> str:
    out = list(src)
    n = len(src)

    def blank(a: int, b: int) -> None:
        for k in range(a, b):
            if out[k] not in _KEEP:
                out[k] = " "

    def block_comment(i: int) -> int:            # src[i:i+2] == "/-"
        depth, j = 1, i + 3                      # Lean consumes the opener's third character with it
        while j < n and depth:
            if src.startswith("/-", j):
                depth += 1; j += 2
            elif src.startswith("-/", j):
                depth -= 1; j += 2
            else:
                j += 1
        if depth:
            raise LeanLexError(f"unterminated block comment opened at line {line_of(src, i)}")
        blank(i, j)
        return j

    def string(i: int, interp: bool) -> int:     # src[i] == '"'; returns the index after the closing quote
        j = i + 1
        seg = j
        while j < n:
            c = src[j]
            if c == "\\":
                j += 2                           # every Lean escape: the char after `\` is never a delimiter
                continue
            if c == '"':
                blank(seg, j)
                return j + 1
            if interp and c == "{":
                blank(seg, j)
                j = code(j + 1, in_hole=True)     # the index after the matching `}`
                seg = j
                continue
            j += 1
        raise LeanLexError(f"unterminated string literal opened at line {line_of(src, i)}")

    def raw_string(i: int, hashes: str) -> int:  # src[i] == 'r'
        start = i + 1 + len(hashes) + 1
        close = '"' + hashes
        k = src.find(close, start)
        if k == -1:
            raise LeanLexError(f"unterminated raw string literal opened at line {line_of(src, i)}")
        blank(start, k)
        return k + len(close)

    def code(i: int, in_hole: bool) -> int:
        braces = 0
        ident_end, ident = -1, ""                # the last identifier token, and the index after it
        while i < n:
            c = src[i]
            two = src[i:i + 2]
            if two == "/-":
                i = block_comment(i); continue
            if two == "--":
                k = src.find("\n", i)
                k = n if k == -1 else k
                blank(i, k); i = k; continue
            if two == "-/":
                raise LeanLexError(f"`-/` outside a comment at line {line_of(src, i)}")
            if c == _OPEN_ID:
                k = src.find(_CLOSE_ID, i)
                if k == -1:
                    raise LeanLexError(f"unterminated escaped identifier at line {line_of(src, i)}")
                blank(i + 1, k)                  # a name, never a keyword: `«sorry»` is not `sorry`
                i = k + 1; continue
            if c == '"':
                i = string(i, interp=(ident_end == i and ident in _INTERP_PREFIX)); continue
            if c == "r":                         # a token start: an identifier's own `r` went with it
                m = _RAW_OPEN.match(src, i)
                if m:
                    i = raw_string(i, m.group(1)); continue
            if c == "'" and src[i + 1:i + 2] != "'":
                m = _CHAR_LIT.match(src, i)
                if m:
                    blank(i + 1, m.end() - 1); i = m.end(); continue
            if is_id_first(c):                   # ONE identifier token: its primes are its own
                k = i + 1
                while k < n and is_id_rest(src[k]):
                    k += 1
                ident_end, ident = k, src[i:k]
                i = k; continue
            if in_hole:
                if c == "{":
                    braces += 1
                elif c == "}":
                    if braces == 0:
                        return i + 1
                    braces -= 1
            i += 1
        if in_hole:
            raise LeanLexError("unterminated `{` interpolation hole in a string literal")
        return i

    code(0, in_hole=False)
    return "".join(out)


def code_lines(src: str) -> list[str]:
    """`code_only(src)` split into lines on `\\n` (Lean's line numbering): line k is element k-1."""
    return code_only(src).split("\n")


def scan_files(paths, pattern: re.Pattern) -> list[tuple[str, int, str]]:
    """(file, line, text) for every line whose CODE (comments and string content blanked) matches
    `pattern`; an unlexable file is ONE hit at line 0 whose text starts `UNLEXABLE` (fail closed)."""
    hits = []
    for p in paths:
        p = Path(p)
        raw = p.read_text(encoding="utf-8")
        try:
            code = code_lines(raw)
        except LeanLexError as e:
            hits.append((p.name, 0, f"UNLEXABLE (fail closed): {e}"))
            continue
        for i, (line, cline) in enumerate(zip(raw.split("\n"), code), 1):
            if pattern.search(cline):
                hits.append((p.name, i, line.strip()))
    return hits


# A REAL use of each scanned word, as Lean code.
_CODE_FORM = {
    "sorry": "theorem planted_x : True := sorry",
    "admit": "theorem planted_x : True := by admit",
    "native_decide": "theorem planted_x : 2 + 2 = 4 := by native_decide",
    "decide +native": "theorem planted_x : 2 + 2 = 4 := by decide +native",
    "sorryAx": "theorem planted_x : True := sorryAx True false",
    "axiom": "axiom planted_x : False",
}


def plants(w: str):
    """(name, source, expected) for word `w`: expected is ('red', line) -- hits on exactly that line --,
    'green' (no hit) or 'unlexable' (exactly one UNLEXABLE hit)."""
    use = _CODE_FORM[w]
    tricky = 'def t1 : String := "-- /- \\" {"\ndef t2 : Char := \'"\'\n'   # strings/char holding comment openers
    resync = 'def g : String := "a\\"b"\n'       # a later `\"` string: re-synchronises a wrong quote count
    p = [
        ("real-use", f"{use}\n", ("red", 1)),
        ("real-use-after-strings", f"{tricky}{use}\n", ("red", 3)),
        ("real-use-after-nested-comment", f"/- outer /- inner -/ still comment -/\n{use}\n", ("red", 2)),
        ("real-use-after-inline-comment", f"/- a /- b -/ c -/ {use}\n", ("red", 1)),
        ("nested-block-comment", f"/- outer /- inner {w} -/ still {w} -/\ntheorem ok : True := trivial\n",
         "green"),
        ("doc-comment", f"/-- no `{w}` here; /- nested `{w}` -/ -/\ntheorem ok : True := trivial\n", "green"),
        ("module-doc", f"/-! STATUS: no `{w}`,\n  {w} again on a continuation line -/\n", "green"),
        ("line-comment", f"theorem ok : True := trivial -- {w}\n-- {w}\n", "green"),
        ("string-literal", f'def msg : String := "{w} -- /- {w}"\n', "green"),
        ("escaped-identifier", f"def «{w}» : Nat := 0\ndef z : Nat := «{w}» + 1\n", "green"),
        ("unterminated-comment", f"/- /- {w} -/ never closed\ntheorem ok : True := trivial\n", "unlexable"),
        ("unterminated-string", f'def msg : String := "{w}\n', "unlexable"),
        ("stray-close", "theorem ok : True := trivial -/\n", "unlexable"),
        # B1 (token classes): a char literal glued to a Unicode operator is a char literal, not a prime.
        ("glued-char-after-angle", f"def p : Char × Nat := ⟨'\"', 1⟩\n{use}\n{resync}", ("red", 2)),
        ("glued-char-after-ne", f"def f (c : Char) : Bool := c≠'\"'\n{use}\n{resync}", ("red", 2)),
        # ... and a prime after a subscript / Greek / Latin-1 identifier character is the identifier's
        # (misread as the char literal `','`, it would open a string at `"'` that never closes).
        ("primed-ident-subscript", f"def h₁' : Nat := 0\ndef y : Nat × Char × Nat := ⟨h₁','\"', 0⟩ -- {w}\n",
         "green"),
        ("primed-ident-greek", f"def α' : Nat := 0\ndef y : Nat × Char × Nat := ⟨α','\"', 0⟩ -- {w}\n", "green"),
        ("primed-ident-latin1", f"def café' : Nat := 0\ndef y : Nat × Char × Nat := ⟨café','\"', 0⟩ -- {w}\n",
         "green"),
        # S1 (comment openers): the body starts after the opener's third character.
        ("comment-opener-slash", f"/-/- -/ {use}\ndef q : String := \"-/\"  -- \"\n", ("red", 1)),
        ("doc-comment-slash", f"/--/ mentions {w} -/\ntheorem ok : True := trivial\n", "green"),
        # S3: only `\n` ends a line comment (a form feed is comment text), and lines count on `\n` only.
        ("line-comment-formfeed", f"theorem ok : True := trivial -- a\x0c then {w}\n{use}\n", ("red", 2)),
    ]
    if w != "axiom":
        p.append(("real-use-in-interpolation-hole", f'def s : String := s!"x {{({w} : Nat)}} y"\n', ("red", 1)))
    return p


def plant_ok(hits, want) -> bool:
    unlex = [h for h in hits if h[2].startswith("UNLEXABLE")]
    if want == "green":
        return not hits
    if want == "unlexable":
        return len(unlex) == 1 and len(hits) == 1
    return not unlex and bool(hits) and {h[1] for h in hits} == {want[1]}


def plant_file_name(w: str, name: str) -> str:
    return f"Plant_{re.sub(r'[^A-Za-z0-9]', '_', w)}_{name.replace('-', '_')}.lean"


def paired_controls(pattern: re.Pattern, words) -> list[str]:
    """Run every plant through `scan_files` (the shipped scan path) on temp files; return the failures
    (empty = every control behaved). A scan that cannot see a planted real use (or reports it on another
    line), reports a comment / string mention, or reports an unlexable source as clean is a FAILED control."""
    fails = []
    with tempfile.TemporaryDirectory(prefix="lean_lex_ctl_") as d:
        for w in words:
            for name, src, want in plants(w):
                f = Path(d) / plant_file_name(w, name)
                f.write_text(src, encoding="utf-8", newline="\n")
                hits = scan_files([f], pattern)
                if not plant_ok(hits, want):
                    fails.append(f"{w}/{name}: expected {want}, scan returned {hits}")
    return fails


if __name__ == "__main__":                       # `python comparator/lean_lex.py`: run the controls standalone
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from axiom_footprint import ESCAPE_RE, ESCAPE_WORDS   # the gate's own pattern and words (one authority)
    bad = (paired_controls(ESCAPE_RE, ESCAPE_WORDS)
           + paired_controls(re.compile(r"\b(sorry|admit)\b"), ("sorry", "admit")))
    for b in bad:
        print("PAIRED CONTROL FAILED: " + b)
    print("lean_lex paired controls: " + ("RED" if bad else "all behaved"))
    sys.exit(1 if bad else 0)
