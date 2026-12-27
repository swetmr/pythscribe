"""V-U6 -- the one-authority lint: no host Unicode in the Python semantics (A.4-U validation V-U6).

A small JS lexer (code / comments / strings / templates / regex literals) and a Rust string-literal lexer, plus the
forbidden-pattern rules. `test_no_host_unicode.py` runs it over the runtime, the vendored mirror and the codegen's
emitted JS text, against the pinned allowlist `host_unicode_allow.json`.

Rules (validation V-U6):
  HOST_CALL    .toLowerCase( .toUpperCase( .toLocale*( .localeCompare( Intl. .normalize( .trim( .trimStart(
               .trimEnd( .trimLeft( .trimRight(; and the same methods in the routed form
               `__pyFnCall(__pyExcHost(x.trim), x)`
  BARE_SORT    .sort() / .toSorted() with no comparator argument
  REGEX_CLASS  a regex (literal, or a string literal inside a RegExp(...) call) holding \\s \\S \\d \\D \\w \\W \\b \\B
               or \\p{ / \\P{
  REGEX_IFLAG  a regex with the `i` flag
  NUM_PARSE    parseFloat( parseInt( Number(  (each surviving call site needs an allowlist entry)
"""
from __future__ import annotations

import re
from dataclasses import dataclass

RULES = ("HOST_CALL", "BARE_SORT", "REGEX_CLASS", "REGEX_IFLAG", "NUM_PARSE")

_HOST_NAMES = r"(?:toLowerCase|toUpperCase|toLocale\w*|localeCompare|normalize|trim|trimStart|trimEnd|trimLeft|trimRight)"
# the runtime's trusted-call form of the same call, `__pyFnCall(__pyExcHost(x.trim), x)`: the method is READ inside
# `__pyExcHost(...)` and never followed by `(`
_HOST_CALL_RE = re.compile(rf"\.\s*{_HOST_NAMES}\s*\(|__pyExcHost\((?:[^()]|\([^()]*\))*?\.\s*{_HOST_NAMES}\s*\)|\bIntl\s*\.")
_BARE_SORT_RE = re.compile(r"\.\s*(?:sort|toSorted)\s*\(\s*\)"
                           r"|__pyExcHost\([^()]*\.\s*(?:sort|toSorted)\s*\)\s*,\s*[\w$.]+\s*\)")
_NUM_PARSE_RE = re.compile(r"(?<![\w$.])(?:parseFloat|parseInt|Number)\s*\(|\bNumber\s*\.\s*(?:parseFloat|parseInt)\s*\(")
_REGEXP_CALL_RE = re.compile(r"(?<![\w$])RegExp\s*\(")

_REGEX_PREV_PUNCT = set("(,=:[!&|?{};+-*%<>~^")
_REGEX_PREV_WORDS = {"return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw",
                     "instanceof", "yield", "await"}


@dataclass(frozen=True)
class Finding:
    path: str
    rule: str
    line: int
    text: str  # the stripped source line (JS) or the decoded string literal (Rust): the allowlist key


@dataclass
class _JsLexed:
    code: str                      # the source with comments and string/template/regex BODIES blanked
    strings: list                  # (start, end, raw_source_without_quotes)
    regexes: list                  # (start, body, flags)


def lex_js(src: str) -> _JsLexed:
    out = list(src)
    strings, regexes = [], []
    n = len(src)
    i = 0
    # mode stack for template literals: each entry is the brace depth at which `${` opened
    tmpl_stack: list[int] = []
    depth = 0

    def blank(a, b):
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "

    def prev_sig(k):
        k -= 1
        while k >= 0 and out[k] in " \t\r\n":
            k -= 1
        return k

    while i < n:
        c = src[i]
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            j = src.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            blank(i, j)
            i = j
            continue
        if c in "'\"":
            j = i + 1
            while j < n and src[j] != c and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            strings.append((i, j + 1, src[i + 1:j]))
            blank(i + 1, j)
            i = j + 1
            continue
        if c == "`" or (c == "}" and tmpl_stack and tmpl_stack[-1] == depth):
            if c == "}":
                tmpl_stack.pop()
            # template body up to ` or ${
            j = i + 1
            start = j
            while j < n and src[j] != "`" and not (src[j] == "$" and j + 1 < n and src[j + 1] == "{"):
                j += 2 if src[j] == "\\" else 1
            strings.append((start - 1, j, src[start:j]))
            blank(start, j)
            if j < n and src[j] == "$":
                tmpl_stack.append(depth)
                i = j + 2
                # the `${` opens an expression at the current depth; its closing `}` is caught above
            else:
                i = j + 1
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        if c == "/":
            k = prev_sig(i)
            is_regex = k < 0 or out[k] in _REGEX_PREV_PUNCT
            if not is_regex and k >= 0 and (out[k].isalpha() or out[k] in "_$"):
                m = k
                while m >= 0 and (out[m].isalnum() or out[m] in "_$"):
                    m -= 1
                is_regex = "".join(out[m + 1:k + 1]) in _REGEX_PREV_WORDS
            if is_regex:
                j = i + 1
                in_cls = False
                while j < n and src[j] != "\n":
                    ch = src[j]
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == "[":
                        in_cls = True
                    elif ch == "]":
                        in_cls = False
                    elif ch == "/" and not in_cls:
                        break
                    j += 1
                body = src[i + 1:j]
                f = j + 1
                while f < n and src[f].isalpha():
                    f += 1
                regexes.append((i, body, src[j + 1:f]))
                blank(i + 1, j)
                i = f
                continue
        i += 1
    return _JsLexed("".join(out), strings, regexes)


def _regex_has_class(body: str) -> bool:
    """True when a regex source holds \\s \\S \\d \\D \\w \\W \\b \\B or \\p{ / \\P{ (escapes parsed, so `\\\\s` is not one)."""
    i = 0
    while i < len(body):
        if body[i] == "\\" and i + 1 < len(body):
            e = body[i + 1]
            if e in "sSdDwWbB":
                return True
            if e in "pP" and i + 2 < len(body) and body[i + 2] == "{":
                return True
            i += 2
            continue
        i += 1
    return False


def _js_string_value(raw: str) -> str:
    """The value of a JS string literal's source (the escapes this lint needs: \\\\ and the quote escapes)."""
    out, i = [], 0
    while i < len(raw):
        if raw[i] == "\\" and i + 1 < len(raw):
            out.append(raw[i + 1] if raw[i + 1] in "\\'\"`" else "\\" + raw[i + 1])
            i += 2
            continue
        out.append(raw[i])
        i += 1
    return "".join(out)


def _match_paren(code: str, open_idx: int) -> int:
    d = 0
    for k in range(open_idx, len(code)):
        if code[k] == "(":
            d += 1
        elif code[k] == ")":
            d -= 1
            if d == 0:
                return k
    return len(code)


def scan_js(path: str, src: str) -> list[Finding]:
    lx = lex_js(src)
    lines = src.split("\n")
    line_of = _line_index(src)
    found: list[Finding] = []

    def add(rule, pos):
        ln = line_of(pos)
        found.append(Finding(path, rule, ln, lines[ln - 1].strip()))

    for rule, rx in (("HOST_CALL", _HOST_CALL_RE), ("BARE_SORT", _BARE_SORT_RE), ("NUM_PARSE", _NUM_PARSE_RE)):
        for m in rx.finditer(lx.code):
            add(rule, m.start())
    for pos, body, flags in lx.regexes:
        if _regex_has_class(body):
            add("REGEX_CLASS", pos)
        if "i" in flags:
            add("REGEX_IFLAG", pos)
    for m in _REGEXP_CALL_RE.finditer(lx.code):
        op = lx.code.index("(", m.start())
        cl = _match_paren(lx.code, op)
        for s0, s1, raw in lx.strings:
            if op < s0 < cl:
                val = _js_string_value(raw)
                if _regex_has_class(val):
                    add("REGEX_CLASS", s0)
                if re.fullmatch(r"[dgimsuyv]+", val) and "i" in val:
                    add("REGEX_IFLAG", s0)
    found.sort(key=lambda f: (f.line, f.rule))
    return found


def _line_index(src: str):
    starts = [0]
    for k, ch in enumerate(src):
        if ch == "\n":
            starts.append(k + 1)
    import bisect

    return lambda pos: bisect.bisect_right(starts, pos)


# ------------------------------------------------------------------ Rust: the codegen's emitted JS text
_RUST_ESC = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\", '"': '"', "'": "'"}


def rust_strings(src: str) -> list[tuple[int, str]]:
    """(offset, decoded value) of every Rust string literal ("..." and r#"..."#), comments skipped."""
    res = []
    n, i = len(src), 0
    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        m = re.match(r'b?r(#*)"', src[i:i + 8]) if c in "rb" and (i == 0 or not (src[i - 1].isalnum() or src[i - 1] == "_")) else None
        if m:
            hashes = m.group(1)
            start = i + m.end()
            end = src.find('"' + hashes, start)
            end = n if end < 0 else end
            res.append((i, src[start:end]))
            i = end + 1 + len(hashes)
            continue
        if c == '"':
            j, buf = i + 1, []
            while j < n and src[j] != '"':
                if src[j] == "\\" and j + 1 < n:
                    e = src[j + 1]
                    if e == "\n":  # line continuation
                        j += 2
                        while j < n and src[j] in " \t\r\n":
                            j += 1
                        continue
                    if e == "u":
                        k = src.find("}", j)
                        buf.append(chr(int(src[j + 3:k], 16)))
                        j = k + 1
                        continue
                    if e == "x":
                        buf.append(chr(int(src[j + 2:j + 4], 16)))
                        j += 4
                        continue
                    buf.append(_RUST_ESC.get(e, "\\" + e))
                    j += 2
                    continue
                buf.append(src[j])
                j += 1
            res.append((i, "".join(buf)))
            i = j + 1
            continue
        if c == "'":
            m = re.match(r"'(?:\\.[^']*|[^\\'])'", src[i:i + 12])
            i += m.end() if m else 1
            continue
        i += 1
    return res


_BARE_HOST_NAME_RE = re.compile(r"(?:toLowerCase|toUpperCase|toLocale\w*|localeCompare|normalize|trim|trimStart|"
                                r"trimEnd|trimLeft|trimRight)")


def scan_rust_emitted(path: str, src: str, target_names: bool = False) -> list[Finding]:
    """HOST_CALL / BARE_SORT / REGEX_CLASS (`\\p{`) over the Rust string literals of a codegen file (the JS text the
    compiler writes). `target_names` (method_table.rs): a literal that IS a host method name is a lowering target
    and is reported too. The allowlist key is the stripped line of the literal holding the match."""
    line_of = _line_index(src)
    found = []

    def add(rule, off, val, k):
        before = val[:k]
        ln = line_of(off) + before.count("\n")
        a = before.rfind("\n") + 1
        b = val.find("\n", k)
        found.append(Finding(path, rule, ln, val[a:(len(val) if b < 0 else b)].strip()))

    for off, val in rust_strings(src):
        for m in _HOST_CALL_RE.finditer(val):
            add("HOST_CALL", off, val, m.start())
        if target_names and _BARE_HOST_NAME_RE.fullmatch(val):
            add("HOST_CALL", off, val, 0)
        for m in _BARE_SORT_RE.finditer(val):
            add("BARE_SORT", off, val, m.start())
        for m in re.finditer(r"\\[pP]\{", val):
            add("REGEX_CLASS", off, val, m.start())
    return found
