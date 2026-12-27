"""The path-J SPOT table (spec 25-09-26-lib-regex, validation section 1; plan R0.2), one row per witness.

Every row runs TWICE through `_re_shipped.run_rows`: as plain Python under the pinned CPython 3.14.7 (the expected value --
never a literal from validation.md, so oracle drift is caught) and through `pyths run` (today's JS-RegExp shim; the Rust
engine from R3). A row with an `expect` literal (S-DEPTH's 301, requirements 4.2.1: the port's loud divergence) is
asserted against that literal on BOTH sides' terms (CPython must give its own value; the shipped side the literal).

Rows are `op` rows (the census shape, ids = `_re_census.CASES` indices, the ids validation section 1 cites) or `expr` rows
(setup lines + an expression). `XFAIL` (in `_re_spots_xfail.py`, MEASURED against today's shim) holds the strict-xfail
rows with the quoted shipped outcome; `DEFERRED` lists the section-1 groups that cannot run on today's shim as plain
programs (test hooks, the `node --jitless` lane, `re.DEBUG` stdout) with the milestone that adds them -- the count
assertion (C-12, `tests/pythscribe/_collection_guard.py`) sees them: `test_re_spots.py::test_deferred_group` is one test
per group, and the guard pins the literal number of groups (and of rows, and of strict-xfail rows).
3.10-compatible by design (`scripts/gen_re_engine_divergence.py` imports `op_rows()` under every supported minor).
"""
from _re_census import CASES

# ------------------------------------------------------------------ the census-derived groups (ids per validation section 1)
def _ids(*ranges):
    out = []
    for r in ranges:
        if isinstance(r, tuple):
            out.extend(range(r[0], r[1] + 1))
        else:
            out.append(r)
    return out


CENSUS_GROUPS = {
    "S-U": _ids(0, 1, 2, 4, 5, 6, (8, 11), (14, 29), 119, 161, 209),
    "S-D": _ids(30, 32, 34, 36, 37, (42, 45)),
    "S-E": _ids((46, 50), 54),
    "S-F": _ids((66, 70), 74, (77, 82), (86, 90), (92, 103), 133, 134, 263),
    "S-N": _ids((59, 63)),
    "S-S": _ids(111, 112, 117, 118, 122, 123, 132),
    "S-P": _ids(135, (138, 140), 146, 148, 149),
    "S-A": _ids((150, 163)),
    "S-M": _ids((164, 166), 168, 171, 172),
    "S-L": _ids(179, 180, 185),
    "S-K": _ids((187, 195)),
    "S-B": _ids((197, 202), 206, 208, 209),
    "S-R": _ids((211, 252)),
    "S-X": _ids(253, 256, (260, 262), (264, 267), (277, 298)),
    "S-W": _ids((299, 306)),
}


def _op(sid, i):
    c = CASES[i]
    assert c[0] == i
    return {"id": f"{sid}-{i}", "sid": sid, "op": (c[2], c[3], c[4], c[5], c[6])}


def _e(sid, name, expr, setup=(), expect=None):
    r = {"id": f"{sid}-{name}", "sid": sid, "expr": expr, "setup": list(setup)}
    if expect is not None:
        r["expect"] = expect
    return r


def _opx(sid, name, op, pat, fl, subj, extra=None):
    return {"id": f"{sid}-{name}", "sid": sid, "op": (op, pat, fl, subj, extra)}


IX = ["class Ix:",
      "    def __init__(self, v, tag='ix'):",
      "        self.v = v",
      "        self.tag = tag",
      "    def __index__(self):",
      "        log.append(self.tag)",
      "        return self.v",
      "class IxRaise:",
      "    def __index__(self):",
      "        raise ValueError('from __index__')",
      "log = []"]

ROWS = []
for _sid, _ids_ in CENSUS_GROUPS.items():
    seen = set()
    for _i in _ids_:
        if _i not in seen:
            seen.add(_i)
            ROWS.append(_op(_sid, _i))

ROWS += [
    # S-E extra
    _opx("S-E", "fm-lazy-S", "fullmatch", "S*?|S", "S", "S"),
    _opx("S-E", "fm-b-boundary", "fullmatch", "b|\\b", "S", "S"),
    # S-P extra
    _e("S-P", "split-dollar-M", "re.split('$', '', flags=re.M)"),
    _e("S-P", "split-dotstar", "re.split('.*', 'ab')"),
    # S-L quantified assertions (r1 S2)
    _opx("S-L", "qa-star", "search", "(?=a)*b", "", "ab"),
    _opx("S-L", "qa-two", "search", "(?<=a){2}b", "", "aab"),
    # S-B extras
    _opx("S-B", "backref-I", "search", "(a)\\1", "I", "aA"),
    _opx("S-B", "repeat-captures", "match", "(?:(a)|b)*", "", "ab"),
    # S-OVF (r3)
    _e("S-OVF", "rep-max", "re.compile('a{4294967295}')"),
    _e("S-OVF", "rep-max-hi", "re.compile('a{1,4294967295}')"),
    _e("S-OVF", "rep-max-plus", "re.compile('a{4294967296}')"),
    _e("S-OVF", "rep-max-minus", "re.compile('a{4294967294}').pattern"),
    _e("S-OVF", "pos-2^63", "re.compile('a').search('a', 2**63)"),
    _e("S-OVF", "pos-neg", "re.compile('a').search('a', -2**63-1)"),
    _e("S-OVF", "count-2^63", "re.sub('a', 'b', 'aa', count=2**63)"),
    _e("S-OVF", "maxsplit-2^63", "re.split('a', 'bab', maxsplit=2**63)"),
    _e("S-OVF", "pos-2^63-1", "re.compile('a').search('a', 2**63-1)"),
    _e("S-OVF", "group-2^64", "re.match('a', 'a').group(2**64)"),
    _e("S-OVF", "g-4294967296", "re.sub('a', '\\\\g<4294967296>', 'a')"),
    _e("S-OVF", "g-20-digits", "re.sub('a', '\\\\g<99999999999999999999>', 'a')"),
    # S-F7 (RegexFlag int contexts)
    _e("S-F7", "str", "str(re.I)"),
    _e("S-F7", "fstr", "f'{re.I}'"),
    _e("S-F7", "format-x", "format(re.I, 'x')"),
    _e("S-F7", "json", "json.dumps(re.I | re.M)", ["import json"]),
    _e("S-F7", "isinstance", "isinstance(re.I, int)"),
    _e("S-F7", "dictkey", "{re.I: 'x'}.get(2)"),
    _e("S-F7", "lt", "re.I < 5"),
    _e("S-F7", "repr-invert", "repr(~re.I)"),
    _e("S-F7", "repr-or-int", "repr(re.I | 4096)"),
    _e("S-F7", "repr-noflag", "repr(re.NOFLAG)"),
    _e("S-F7", "int-debug", "int(re.DEBUG)"),
    _e("S-F7", "pattern-flags", "re.compile('a', re.I).flags"),
    _e("S-F7", "L-str", "re.compile('a', re.L)"),
    _e("S-F7", "A-U", "re.compile('a', re.A | re.U)"),
    # S-LI (lastindex is sre's state variable)
    _e("S-LI", "lookahead", "re.search('(?=(ab))(a)', 'ab').lastindex"),
    _e("S-LI", "lookbehind", "re.search('(a)(?<=(a))', 'a').lastindex"),
    _e("S-LI", "nested", "re.search('((a)b)', 'ab').lastindex"),
    _e("S-LI", "optional", "re.search('(-?)?(\\\\d+)', '5').lastindex"),
    _e("S-LI", "digits-x", "re.search('(\\\\d*)?x', 'x').lastindex"),
    _e("S-LI", "lastgroup-named", "re.search('(?P<a>(?P<b>a)b)', 'ab').lastgroup"),
    _e("S-LI", "lastgroup-optional", "re.search('(?P<s>-?)?(?P<d>\\\\d+)', '5').lastgroup"),
    # S-E12 (empty-match retry)
    _opx("S-E12", "sub-bb", "sub", "(\\b\\b|\\s)*?", "", " \n", ["-", 0]),
    _opx("S-E12", "split-lazy", "split", "([^a])*?", "M", "b.a.", 1),
    # S-CL (the r1 review's class witnesses)
    _opx("S-CL-B1", "long-s", "search", "ſ", "I", "S"),
    _opx("S-CL-B1", "dotless-i", "search", "ı", "I", "I"),
    _opx("S-CL-B1", "dotless-i-dot", "search", "ı", "I", "İ"),
    _opx("S-CL-B1", "micro", "search", "µ", "I", "Μ"),
    _opx("S-CL-B1", "range-kelvin", "match", "[℀-Ⅿ]", "I", "k"),
    _opx("S-CL-B1", "range-i", "match", "[Ā-ı]", "I", "i"),
    _opx("S-CL-B1", "range-I", "match", "[Ā-ı]", "I", "I"),
    _opx("S-CL-B2", "opt-dash", "search", "(-?)?(\\d+)", "", "5"),
    _opx("S-CL-B2", "digits-x", "search", "(\\d*)?x", "", "x"),
    _opx("S-CL-B2", "findall-empty-alt", "findall", "(?:|a)*.", "", "ab"),
    _opx("S-CL-B2", "lazy-plus", "match", "(?:a??)+", "", "a"),
    _opx("S-CL-B2", "la-or-a", "match", "(?:(?=a)|a)*", "", "aa"),
    _opx("S-CL-B2", "lazy-opt", "search", "(?:a??)?a(?=a+)", "", "aaa"),
    _opx("S-CL-B3", "lb-atomic", "search", "(?<=(?>ab))c", "", "abc"),
    _opx("S-CL-B3", "lb-possessive", "search", "(?<=a{2}+)c", "", "aac"),
    _opx("S-CL-B3", "lb-atomic-alt", "search", "(?<=(?>a|b))c", "", "bc"),
    _opx("S-CL-B3", "nlb-atomic", "search", "(?<!(?>ab))c", "", "abc"),
    _opx("S-CL-B4", "findall-astral", "findall", "", "", "\U0001f600a"),
    _opx("S-CL-B4", "sub-astral", "sub", "x*", "", "\U0001f600", ["-", 0]),
    # S-REF (the 4.8 refusals)
    _e("S-REF", "bytes-pattern", "re.search(b'a', b'a')"),
    _e("S-REF", "named-escape", "re.compile('\\\\N{EM DASH}')"),
    _e("S-REF", "scanner", "re.Scanner([])"),
    _e("S-REF", "str-on-bytes", "re.search('a', b'a')"),
    _e("S-REF", "hasattr-scanner", "hasattr(re, 'Scanner')"),
    # S-DEPTH (300 compiles on both; 301: the port's loud RecursionError, a literal, not CPython's value)
    _e("S-DEPTH", "300", "re.compile('(?:' * 300 + 'a' + ')' * 300).match('a').span()"),
    _e("S-DEPTH", "301", "re.compile('(?:' * 301 + 'a' + ')' * 301).match('a').span()",
       expect="EXC:RecursionError:'maximum recursion depth exceeded'"),
    _e("S-DEPTH", "lb-300", "re.compile('(?<=' * 300 + 'a' + ')' * 300).search('a')"),
    _e("S-DEPTH", "rep-300", "re.compile('(?:' * 300 + 'a' + ')*' * 300).match('a').span()"),
    _e("S-DEPTH", "cond-300", "re.compile('(a)(?(1)' * 300 + 'a' + ')' * 300).match('a' * 301).span()"),
    # S-IT (iterator and scanner state)
    _e("S-IT", "scanner-match", "[sp(sc.match()), sp(sc.match()), sp(sc.search()), sp(sc.search())]",
       ["sp = lambda m: m.span() if m else None", "sc = re.compile('a').scanner('aba')"]),
    _e("S-IT", "finditer-b", "[m.span() for m in re.finditer('\\\\b|a', 'aa')]"),
    _e("S-IT", "finditer-next", "(next(it).span(), next(it).span())", ["it = re.finditer('\\\\b|a', 'aa')"]),
    _e("S-IT", "finditer-la", "[m.span() for m in re.finditer('(?=a)|a', 'aa')]"),
    _e("S-IT", "finditer-xstar", "[m.span() for m in re.finditer('x*|b', 'abc')]"),
    _e("S-IT", "finditer-pos", "[(m.span(), m.pos, m.endpos) for m in re.compile('a').finditer('aaaa', 1, 3)]"),
    _e("S-IT", "finditer-clamp", "[(m.span(), m.pos, m.endpos) for m in re.compile('a').finditer('aaa', -5, 99)]"),
    _e("S-IT", "finditer-empty-range", "list(re.compile('').finditer('aaa', 2, 1))"),
    _e("S-IT", "scanner-5", "[(lambda m: (m.span(), m.pos, m.endpos) if m else None)(sc.search()) for _ in range(5)]",
       ["sc = re.compile('\\\\b|a').scanner('aa')"]),
    _e("S-IT", "scanner-pos", "[(lambda m: (m.span(), m.pos, m.endpos) if m else None)(sc.search()) for _ in range(3)]",
       ["sc = re.compile('a').scanner('aaaa', 1, 3)"]),
    _e("S-IT", "exhausted", "(next(it).span(), list(it), list(it))", ["it = re.finditer('a', 'a')"]),
    _e("S-IT", "string-identity", "re.search('y', s).string is s", ["s = ''.join(['x', 'y', 'z'])"]),
    # S-EM (empty matches through both loop owners)
    _e("S-EM", "finditer-xstar", "[m.span() for m in re.finditer('x*', 'axb')]"),
    _e("S-EM", "sub-callable", "re.sub('x*', lambda m: '-', 'abc')"),
    _opx("S-EM", "sub-template", "sub", "x*", "", "abc", ["-", 0]),
    _opx("S-EM", "sub-template-2", "sub", "x*", "", "abxd", ["-", 0]),
    _opx("S-EM", "split-b", "split", "\\b", "", "a b", 0),
    _opx("S-EM", "findall-empty", "findall", "", "", "ab"),
    # S-RE (re-entrant / interleaved calls, the hook-free rows)
    _e("S-RE", "1", "re.sub('\\\\d', lambda m: str(len(re.findall('\\\\d', 'xxxxxxxx9'))), '1a2b3')"),
    _e("S-RE", "2", "[first, re.search('q', 'qqqqqqqqqq') is not None, [m.span() for m in it]]",
       ["it = re.finditer('a', 'aXa')", "first = next(it).span()"]),
    _e("S-RE", "3", "[a, len(re.findall('\\\\d', 'xxxxxx')), (lambda m: m.span() if m else None)(sc.search())]",
       ["sc = re.compile('\\\\d').scanner('1a2')", "a = sc.search().span()"]),
    _e("S-RE", "4", "re.sub('(\\\\w+)', lambda m: re.sub('(.)', lambda n: n.group(1).upper() * 2, m.group(1)), 'ab cd')"),
    _e("S-RE", "6", "[next(a).span(), next(b).span(), next(a).span(), next(b).span()]",
       ["a = re.finditer('\\\\d', '1x2')", "b = re.finditer('[a-z]', 'p9q')"]),
    _e("S-RE", "7", "[kind, re.sub('a', 'b', 'aa')]",
       ["kind = None", "try:", "    re.sub('a', lambda m: 1 / 0, 'aa')", "except ZeroDivisionError:",
        "    kind = 'ZeroDivisionError'"]),
    # S-CNT (count / maxsplit exactly as Py_ssize_t, never clamped)
    _e("S-CNT", "sub-neg", "re.sub('a', 'x', 'aa', count=-1)"),
    _e("S-CNT", "sub-min", "re.sub('a', 'x', 'aa', count=-2**63)"),
    _e("S-CNT", "sub-0", "re.sub('a', 'x', 'aa', count=0)"),
    _e("S-CNT", "sub-1", "re.sub('a', 'x', 'aa', count=1)"),
    _e("S-CNT", "sub-max", "re.sub('a', 'x', 'aa', count=2**63-1)"),
    _e("S-CNT", "subn-neg", "re.subn('a', 'x', 'aa', count=-1)"),
    _e("S-CNT", "subn-0", "re.subn('a', 'x', 'aa', count=0)"),
    _e("S-CNT", "sub-empty-3", "re.sub('', '-', 'ab', count=3)"),
    _e("S-CNT", "sub-empty-2", "re.sub('', '-', 'ab', count=2)"),
    _e("S-CNT", "subn-la-3", "re.subn('(?=a)|a', '<', 'aa', count=3)"),
    _e("S-CNT", "subn-la-4", "re.subn('(?=a)|a', '<', 'aa', count=4)"),
    _e("S-CNT", "subn-la-5", "re.subn('(?=a)|a', '<', 'aa', count=5)"),
    _e("S-CNT", "subn-xstar-5", "re.subn('x*|b', '-', 'abc', count=5)"),
    _e("S-CNT", "split-neg", "re.split('a', 'bab', maxsplit=-1)"),
    _e("S-CNT", "split-min", "re.split('a', 'bab', maxsplit=-2**63)"),
    _e("S-CNT", "split-max", "re.split('a', 'bab', maxsplit=2**63-1)"),
    _e("S-CNT", "split-cap-neg", "re.split('(a)', 'bab', maxsplit=-1)"),
    _e("S-CNT", "split-empty-3", "re.split('', 'ab', maxsplit=3)"),
    _e("S-CNT", "split-la-3", "re.split('(?=a)|a', 'aa', maxsplit=3)"),
    _e("S-CNT", "split-la-4", "re.split('(?=a)|a', 'aa', maxsplit=4)"),
    _e("S-CNT", "psub-neg", "re.compile('a').sub('x', 'aa', -1)"),
    _e("S-CNT", "psplit-neg", "re.compile('a').split('bab', -1)"),
    _e("S-CNT", "bad-template-neg", "re.sub('a', '\\\\2', 'aa', count=-1)"),
    _e("S-CNT", "bad-template-ovf", "re.sub('a', '\\\\2', 'aa', count=2**63)"),
    _e("S-CNT", "callable-neg", "(re.sub('a', f, 'aa', count=-1), n)",
       ["n = 0", "def f(m):", "    global n", "    n += 1", "    return 'x'"]),
    _e("S-CNT", "callable-1", "re.sub('a', lambda m: 'x', 'aa', count=1)"),
    _e("S-CNT", "callable-unchecked", "re.sub('a', lambda m: 1, 'aa', count=-1)"),
    _e("S-CNT", "count-true", "re.sub('a', 'x', 'aa', count=True)"),
    _e("S-CNT", "count-float", "re.sub('a', 'x', 'aa', count=1.0)"),
    _e("S-CNT", "count-str", "re.sub('a', 'x', 'aa', count='1')"),
    # S-ORD (CPython's order of argument processing; the plain-program rows)
    _e("S-ORD", "pattern-first-count", "re.sub('(', 'x', 'a', count=2**63)"),
    _e("S-ORD", "pattern-first-float", "re.sub('(', 'x', 'a', count=1.0)"),
    _e("S-ORD", "pattern-first-ix", "(kind(lambda: re.sub('(', 'x', 'a', count=Ix(1))), log)",
       IX + ["def kind(f):", "    try:", "        return f()", "    except Exception as e:", "        return type(e).__name__"]),
    _e("S-ORD", "pattern-first-repl", "re.sub('(', 5, 'a')"),
    _e("S-ORD", "pattern-first-subject", "re.sub('(', 'x', 5)"),
    _e("S-ORD", "pattern-first-split", "re.split('(', 5)"),
    _e("S-ORD", "search-int-subject", "re.search('a', 5)"),
    _e("S-ORD", "finditer-int-subject", "re.finditer('a', 5)"),
    _e("S-ORD", "flags-float", "re.search('(', 'a', flags=1.0)"),
    _e("S-ORD", "ints-before-repl", "re.sub('a', '\\\\2', 'aa', count=2**63)"),
    _e("S-ORD", "ints-before-repl-float", "re.sub('a', '\\\\2', 'aa', count=1.0)"),
    _e("S-ORD", "ix-then-template", "(kind(lambda: re.sub('a', '\\\\2', 'aa', count=Ix(1))), log)",
       IX + ["def kind(f):", "    try:", "        return f()", "    except Exception as e:", "        return type(e).__name__"]),
    _e("S-ORD", "ix-raise", "re.sub('a', '\\\\2', 'aa', count=IxRaise())", IX),
    _e("S-ORD", "template-before-subject", "re.sub('a', '\\\\2', 5)"),
    _e("S-ORD", "repl-int-subject-int", "re.sub('a', 5, 5)"),
    _e("S-ORD", "callable-subject-int", "(kind(lambda: re.sub('a', f, 5)), calls)",
       ["calls = []", "def f(m):", "    calls.append(1)", "    return 'x'", "def kind(g):", "    try:", "        return g()",
        "    except Exception as e:", "        return type(e).__name__"]),
    _e("S-ORD", "p-search-5-ix", "(kind(lambda: p.search(5, Ix(1))), log)",
       IX + ["p = re.compile('a')", "def kind(f):", "    try:", "        return f()", "    except Exception as e:",
             "        return type(e).__name__"]),
    _e("S-ORD", "p-search-5-ovf", "re.compile('a').search(5, 2**63)"),
    _e("S-ORD", "p-search-ovf-float", "re.compile('a').search('a', 2**63, 1.0)"),
    _e("S-ORD", "p-search-float-ovf", "re.compile('a').search('a', 1.0, 2**63)"),
    _e("S-ORD", "p-search-kw-order", "re.compile('a').search('a', endpos=2**63, pos=1.0)"),
    _e("S-ORD", "p-search-ix-order", "(re.compile('a').search('xa', endpos=Ix(2, 'endpos'), pos=Ix(1, 'pos')).span(), log)", IX),
    _e("S-ORD", "p-sub-5-ix", "(kind(lambda: p.sub('x', 5, Ix(1))), log)",
       IX + ["p = re.compile('a')", "def kind(f):", "    try:", "        return f()", "    except Exception as e:",
             "        return type(e).__name__"]),
    _e("S-ORD", "p-sub-bad-ovf", "re.compile('a').sub('\\\\2', 5, 2**63)"),
    _e("S-ORD", "sig-too-many", "re.sub('(', 'x', 'a', 1, 0, 9)"),
    _e("S-ORD", "sig-bogus-kw", "re.sub('(', 'x', 'a', bogus=1)"),
    _e("S-ORD", "sig-dup-count", "re.sub('(', 'x', 'a', 1, count=1)"),
    _e("S-ORD", "sig-split", "re.split('(', 'a', 1, 0, 9)"),
    _e("S-ORD", "flags-str", "re.compile('a', 'x')"),
    _e("S-ORD", "flags-none", "re.compile('a', None)"),
    _e("S-ORD", "flags-true", "re.compile('a', True).flags"),
    _e("S-ORD", "flags-2^31", "re.compile('a', 2**31)"),
    _e("S-ORD", "flags-2^40-bad", "re.compile('(', 2**40)"),
    _e("S-ORD", "flags--1", "re.compile('a', -1)"),
    _e("S-ORD", "flags--2^31", "re.compile('a', -2**31).flags"),
    _e("S-ORD", "flags-512", "re.compile('a', 512).flags"),
    _e("S-ORD", "flags-list", "re.compile('a', [])"),
    _e("S-ORD", "compiled-0.0", "re.compile(p, 0.0) is p", ["p = re.compile('a')"]),
    _e("S-ORD", "compiled-1.5", "re.compile(re.compile('a'), 1.5)"),
    _e("S-ORD", "cache-float", "(re.compile('a').flags, re.compile('a', 0.0).flags)"),
    # S-ID (identity details)
    _e("S-ID", "regs-identity", "(lambda m: m.regs is m.regs)(re.search('(a)', 'xa'))"),
    _e("S-ID", "groupindex-identity", "(lambda p: p.groupindex is p.groupindex)(re.compile('(?P<n>a)'))"),
    _e("S-ID", "groupindex-plain", "type(re.compile('a').groupindex).__name__"),
    _e("S-ID", "sub-type", "(type(re.sub('a', 'x', 'xa')).__name__, type(re.sub('q', 'x', 'xa')).__name__, type(re.search('a', 'xa').group()).__name__)"),
    _e("S-ID", "string-identity", "re.search('a', s).string is s", ["s = ''.join(['x', 'a'])"]),
    # S-X4 (the module surface: __all__ names)
    _e("S-X4", "all", "sorted(re.__all__)"),
    _e("S-X4", "hasattr-all", "[n for n in ['match', 'fullmatch', 'search', 'sub', 'subn', 'split', 'findall', 'finditer', "
                              "'compile', 'purge', 'escape', 'error', 'PatternError', 'Pattern', 'Match', 'A', 'I', 'L', 'M', 'S', "
                              "'X', 'U', 'ASCII', 'IGNORECASE', 'LOCALE', 'MULTILINE', 'DOTALL', 'VERBOSE', 'UNICODE', "
                              "'NOFLAG', 'RegexFlag', 'DEBUG', 'GLOBAL', 'Scanner'] if hasattr(re, n)]"),
]

# section-1 groups that cannot run on today's shim as plain programs; each names the milestone that adds its rows
DEFERRED = [
    ("S-DBG", "re.DEBUG writes to stdout inside the protocol stream; needs a captured-stdout row shape (R3)"),
    ("S-HOST", "the `node --jitless` lane (PythscribeRefused on hosts without dynamic WebAssembly): R3's loader"),
    ("S-HOST-W", "node with WebAssembly.Module stubbed to throw the Workers error: R3's loader"),
    ("S-RE-5", "needs the memory-growth precondition hook (__sre_test_*): R3"),
    ("S-RE-8", "needs the residency hook and the (?#trap) enabling fault: R3"),
    ("S-RE-9", "needs __sre_test_set_budget / __sre_test_resident_bytes: R3"),
    ("S-RES", "the residency count gates need the __sre_test_counts hooks: R3"),
    ("S-RES-OFF", "needs the residency snapshots: R3"),
    ("S-REENT", "needs __sre_test_residency / latch_refusals: R3 (the plain rows ride S-ORD)"),
    ("S-SC", "needs __sre_test_set_subject_cache_floor: R3"),
    ("S-S", "the 29 `re_*` corpus programs ride tests/differential/cpython_corpus.json (R5c, the E7 ratchet)"),
    ("S-K-*", "kernel path rows (S-K-LAYOUT, S-K-BATCHMEM, S-K-ARENA, S-K-MATCH, S-K-RTPAT, S-PIN, S-MSG): R4"),
]


def op_rows():
    """The op rows as (op, pattern, flags, subject, extra) tuples -- the divergence generator's corpus share."""
    return [r["op"] for r in ROWS if "op" in r]


def ids():
    return [r["id"] for r in ROWS]
