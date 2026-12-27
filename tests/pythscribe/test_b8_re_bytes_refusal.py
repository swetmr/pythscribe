"""#554 (B8): a `bytes` pattern is the documented LOUD refusal on the shipped path, never a crash text.

The program runs through the SHIPPED binary (`pyths run`, whose runtime is the copy embedded in the compiler). Every
bytes-pattern entry -- each module function, `re.compile`, `re.escape` -- must be exactly the LINC refusal
`PythscribeRefused: LINC:A:re.*#bytes: ...` (main's linc; uncatchable; it was the NotImplementedError of regex spec
requirements §4.8 until then); before the fix each one raised `TypeError: can only join an iterable` (from stringifying the bytes), which this
test rejects. The str/bytes MIXING TypeErrors are CPython's and are differential rows in
tests/differential/corpus.d/re_bytes_554.json (paired control: main's re.js turns 21 of those 23 rows RED).

b8r2: the generated corpus runs through BOTH shipped paths. `tests/differential/run.mjs` drives the PACKAGE path
(`pyths compile`, the program imports the runtime package: one module instance); `test_554_corpus_through_pyths_run`
drives the INLINE path (`pyths run`: the program carries its own inlined runtime copy, and `stdlib/re.js` imports the
materialized package copy, so a value class tested by `instanceof` on the package's binding never matches the
program's values). Paired control: r1's re.js (`pat instanceof PyByteArray`) turns the inline lane RED on the
bytearray-pattern rows while run.mjs stays GREEN on them (PLAN_b8 r2 results).
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from conftest import gate

REPO = Path(__file__).resolve().parents[2]
BYTES_REFUSAL = "re: bytes patterns are not supported by PythScribe; it runs on CPython"
# linc (main): a bytes pattern / subject is the LINC refusal -- loud and UNCATCHABLE (`PythscribeRefused` is a
# BaseException; `except Exception` never sees it, the program ends) -- no longer a catchable NotImplementedError
REFUSAL = ("PythscribeRefused: LINC:A:re.*#bytes: re with a bytes pattern or subject is not supported by pythscribe "
           "(inclusion table; move it to @py / the server)")


def str_repl_refusal(t: str) -> str:
    """b8r3 (D-B8-re): what a str (or `class S(str)`) repl `t`-typed on a bytes pattern with a bytes-like subject
    raises on both shipped paths: a TypeError (CPython's kind whenever the pattern matches) carrying the refusal."""
    return (f"TypeError: {BYTES_REFUSAL} (a {t} repl on a bytes pattern raises TypeError there when the pattern "
            f"matches: expected a bytes-like object, {t} found)")
CALLS = [
    're.findall(b"a+", b"caaab")', 're.search(b"a", b"a")', 're.match(b"a", b"a")', 're.fullmatch(b"a", b"a")',
    'list(re.finditer(b"a", b"a"))', 're.sub(b"a", b"b", b"a")', 're.subn(b"a", b"b", b"a")', 're.split(b",", b"a,b")',
    're.compile(b"a")', 're.escape(b"a.b")', 're.escape(bytearray(b"a"))', 're.search(b"a", bytearray(b"a"))',
]
PROGRAM = "import re\n" + "".join(
    f"try:\n    print(repr({c}))\nexcept Exception as e:\n    print(type(e).__name__ + ': ' + str(e))\n" for c in CALLS)


# ---- the GENERATOR of tests/differential/corpus.d/re_bytes_554.json (cloud_rules edge sweep: generated, not hand-picked)
# surface: every module function taking (pattern, string) + the compiled-Pattern methods + sub/subn templates;
# values: str / bytes / bytearray patterns x str / '' / bytes / b'' / bytearray subjects; paths: the module function,
# a compiled Pattern, `getattr(re, name)`. Each row prints repr(value) or "<ExcType>: <message>". CPython raises a
# TypeError on every str/bytes MIX (PythScribe must match it: a normal row); a bytes pattern on a bytes subject is the
# documented refusal (`_xfail`, pinned in the manifest; its text is asserted by the test below).
# b8r2 axes (appended; the r1 rows keep their ids): `re.compile` of each pattern kind; a CALLABLE repl returning
# bytes / bytearray / None / int / str / '' / a str subclass / a str-then-bytes mix (CPython joins the pieces: the
# first non-str piece's index); a non-str, non-bytes SUBJECT (None / int / bool / list) and a str-subclass subject;
# a non-str, non-bytes PATTERN (None / int / list).
CORPUS = REPO / "tests" / "differential" / "corpus.d" / "re_bytes_554.json"
T = ("import re\ndef t(f):\n    try:\n        return repr(f())\n    except Exception as e:\n"
     "        return type(e).__name__ + ': ' + str(e)")
T_S = T + "\nclass S(str):\n    pass"
# b8r3 setup: + a KIND-only judge (`k`: the exception's type name, so a row whose message is the refusal but whose kind
# is CPython's is a NORMAL row) and the hashability edge values (cloud_rules edge catalogue: `__hash__` None, a
# `__hash__` raising its own TypeError, one raising a ValueError).
T_X = (T_S + "\ndef k(f):\n    try:\n        return repr(f())\n    except Exception as e:\n        return type(e).__name__"
       "\nclass SH(str):\n    __hash__ = None"
       "\nclass HB:\n    def __hash__(self):\n        raise TypeError(\"boom\")"
       "\nclass HV:\n    def __hash__(self):\n        raise ValueError(\"vboom\")"
       "\nclass CR:\n    def __call__(self, m):\n        return \"X\" + m.group()"
       "\nclass NC:\n    pass"
       "\nclass SubTE(TypeError):\n    pass"
       "\nclass HT:\n    def __hash__(self):\n        raise SubTE(\"sub\")"
       "\nclass HS:\n    def __hash__(self):\n        return \"x\""
       # b8a: a TypeError raised by an OPERATION inside `__hash__` (under `pyths run`, by the inlined runtime copy),
       # and a USER exception class that is merely named TypeError (CPython: not the builtin, never wrapped)
       "\nclass HA:\n    def __hash__(self):\n        return 1 + \"a\""
       "\ndef HU():\n    class TypeError(Exception):\n        pass\n    class H:\n        def __hash__(self):"
       "\n            raise TypeError(\"mine\")\n    return H()")
PATS = {"s": '"a"', "b": 'b"a"', "ba": 'bytearray(b"a")'}
SUBJ = {"s": '"za"', "se": '""', "b": 'b"za"', "be": 'b""', "ba": 'bytearray(b"za")'}
FUNCS = {"search": "re.search({p}, {s})", "match": "re.match({p}, {s})", "fullmatch": "re.fullmatch({p}, {s})",
         "findall": "re.findall({p}, {s})", "finditer": "list(re.finditer({p}, {s}))", "split": "re.split({p}, {s})",
         "sub": 're.sub({p}, "-", {s})', "subn": 're.subn({p}, "-", {s})',
         "getattr_search": 'getattr(re, "search")({p}, {s})'}
METHODS = {"search": "search({s})", "findall": "findall({s})", "split": "split({s})", "sub": 'sub("-", {s})'}
XFAIL = "#554: a bytes pattern on a bytes subject is the documented LOUD refusal (NotImplementedError) until the UCS1 path"
XFAIL_STR_REPL = ("#554 b8r3 (D-B8-re): a str repl on a bytes pattern with a bytes-like subject raises the documented "
                  "TypeError (CPython: TypeError 'sequence item <i>: expected a bytes-like object, str found' when the "
                  "pattern matches, the subject unchanged when it does not) until the UCS1 path")
STR_REPL_T: dict[str, str] = {}   # row id -> the repl's type name, for the XFAIL_STR_REPL rows (filled by gen_rows)
REPLS = {"bytes": 'lambda m: b"x"', "bytearray": 'lambda m: bytearray(b"x")', "none": "lambda m: None",
         "int": "lambda m: 5", "str": 'lambda m: "y"', "empty": 'lambda m: ""', "strsub": 'lambda m: S("q")',
         "mix": 'lambda m: "y" if m.start() == 0 else b"x"'}
REPL_SUBJ = {"a": '"a"', "za": '"za"', "aza": '"aza"', "e": '""'}
BAD_SUBJ = {"none": "None", "int": "5", "bool": "True", "list": '["a"]'}
BAD_PATS = {"none": "None", "int": "5", "list": '["a"]'}
# b8r3 axes
HASH_PATS = {"strsub_hash_none": 'SH("a")', "hash_typeerror": "HB()", "hash_valueerror": "HV()",
             "hash_typeerror_subclass": "HT()", "hash_not_int": "HS()", "hash_inline_typeerror": "HA()",
             "hash_user_typeerror_class": "HU()"}
BAD_REPLS = {"none": "None", "int": "5", "float": "1.5", "bool": "True", "tuple": "(1,)", "list": "[]",
             "dict": "{}", "tuple_list": "([],)", "instance": "NC()"}
CALL_REPLS = {"instance": "CR()", "bound": "CR().__call__"}   # callable objects other than a function / lambda
BAD_REPL_CASES = {"s_za": ('"a"', '"za"'), "s_zz": ('"a"', '"zz"'), "s_subj_none": ('"a"', "None"),
                  "b_za": ('b"a"', 'b"za"'), "b_s": ('b"a"', '"za"'), "b_subj_none": ('b"a"', "None")}
STR_REPLS = {"str": ('"-"', "str"), "strsub": ('S("-")', "S"), "template": ('"\\\\0"', "str"), "empty": ('""', "str")}
STR_REPL_SUBJ = {"za": 'b"za"', "az": 'b"az"', "ba": 'bytearray(b"za")'}
ESCAPES = {"strsub": 'S("a.b")', "none": "None", "int": "5", "list": "[]", "specials": '"a b-c&d~e#f\\tg\\nh"',
           "all": '"()[]{}?*+-|^$\\\\.&~# "', "roundtrip": 're.search(re.escape("1+1 = 2 #x"), "is 1+1 = 2 #x?").group()'}


def gen_rows() -> list[dict]:
    rows = []
    for fn, tpl in FUNCS.items():
        for pk, p in PATS.items():
            for sk, sv in SUBJ.items():
                row = {"id": f"re554_{fn}_{pk}_{sk}", "_setup": T, "expr": "t(lambda: " + tpl.format(p=p, s=sv) + ")"}
                if pk == "b" and sk in ("b", "be", "ba"):     # a BYTES pattern on a bytes-like subject: the refusal
                    row["_xfail"] = XFAIL
                    if fn in ("sub", "subn"):                   # ... with the str "-" repl: b8r3's TypeError
                        row["_xfail"] = XFAIL_STR_REPL
                        STR_REPL_T[row["id"]] = "str"
                rows.append(row)
    for m, tpl in METHODS.items():
        for sk, sv in SUBJ.items():
            rows.append({"id": f"re554_compiled_{m}_{sk}", "_setup": T,
                         "expr": 't(lambda: re.compile("a").' + tpl.format(s=sv) + ")"})
    for i, subj in enumerate(('"a"', '"za"', '"aza"', '"zza"', '"b"', '""')):      # a bytes TEMPLATE on a str subject
        rows.append({"id": f"re554_bytes_repl_{i}", "_setup": T, "expr": f't(lambda: re.subn("a", b"x", {subj}))'})
    # ---- b8r2
    for pk, p in PATS.items():                                                   # re.compile of each pattern kind
        row = {"id": f"re554r2_compile_{pk}", "_setup": T, "expr": f"t(lambda: re.compile({p}))"}
        if pk == "b":
            row["_xfail"] = XFAIL
        rows.append(row)
    for fn in ("sub", "subn"):                                                   # a CALLABLE repl
        for rk, r in REPLS.items():
            for sk, sv in REPL_SUBJ.items():
                rows.append({"id": f"re554r2_{fn}_callable_{rk}_{sk}", "_setup": T_S,
                             "expr": f't(lambda: re.{fn}("a", {r}, {sv}))'})
    for rk, r in REPLS.items():                                                  # ... through a compiled Pattern
        rows.append({"id": f"re554r2_compiled_sub_callable_{rk}", "_setup": T_S,
                     "expr": f't(lambda: re.compile("a").sub({r}, "zaza"))'})
    for fn, tpl in FUNCS.items():                                                # a non-str, non-bytes SUBJECT
        for pk, p in PATS.items():
            for sk, sv in BAD_SUBJ.items():
                rows.append({"id": f"re554r2_{fn}_{pk}_subj_{sk}", "_setup": T,
                             "expr": "t(lambda: " + tpl.format(p=p, s=sv) + ")"})
    for m, tpl in METHODS.items():
        for sk, sv in BAD_SUBJ.items():
            rows.append({"id": f"re554r2_compiled_{m}_subj_{sk}", "_setup": T,
                         "expr": 't(lambda: re.compile("a").' + tpl.format(s=sv) + ")"})
    for fn, tpl in FUNCS.items():                                                # a str-subclass subject
        rows.append({"id": f"re554r2_{fn}_s_subj_strsub", "_setup": T_S,
                     "expr": "t(lambda: " + tpl.format(p='"a"', s='S("za")') + ")"})
    for fn, tpl in FUNCS.items():                                                # a non-str, non-bytes PATTERN
        for bk, bp in BAD_PATS.items():
            rows.append({"id": f"re554r2_{fn}_pat_{bk}", "_setup": T,
                         "expr": "t(lambda: " + tpl.format(p=bp, s='"null"') + ")"})
    for bk, bp in BAD_PATS.items():
        rows.append({"id": f"re554r2_compile_pat_{bk}", "_setup": T, "expr": f"t(lambda: re.compile({bp}))"})
    for pk, p in PATS.items():                                                   # re.escape of each kind
        row = {"id": f"re554r2_escape_{pk}", "_setup": T, "expr": f"t(lambda: re.escape({p}))"}
        if pk != "s":
            row["_xfail"] = "#554: re.escape of a bytes-like is the documented LOUD refusal until the UCS1 path"
        rows.append(row)
    # ---- b8r3 (setup T_X)
    for fn, tpl in FUNCS.items():                                                # pattern hashability (__pyKeyAt)
        for hk, hp in HASH_PATS.items():
            rows.append({"id": f"re554r3_{fn}_pat_{hk}", "_setup": T_X,
                         "expr": "t(lambda: " + tpl.format(p=hp, s='"za"') + ")"})
    for hk, hp in HASH_PATS.items():
        rows.append({"id": f"re554r3_compile_pat_{hk}", "_setup": T_X, "expr": f"t(lambda: re.compile({hp}))"})
    # (b8a: the DICT_KEY rows -- a raising `__hash__` as a dict / set key -- are the B8 hashing track, cloud/b8-gates;
    # on this branch dict / set keys keep main's unhashable-prefix wrapping, so they are not generated here)
    for fn in ("sub", "subn"):                                                   # a repl neither str, bytes nor callable
        for rk, r in BAD_REPLS.items():
            for ck, (p, sv) in BAD_REPL_CASES.items():
                rows.append({"id": f"re554r3_{fn}_repl_{rk}_{ck}", "_setup": T_X,
                             "expr": f"t(lambda: re.{fn}({p}, {r}, {sv}))"})
    for fn in ("sub", "subn"):
        for rk, r in CALL_REPLS.items():
            for sk, sv in REPL_SUBJ.items():
                rows.append({"id": f"re554r3_{fn}_callrepl_{rk}_{sk}", "_setup": T_X,
                             "expr": f"t(lambda: re.{fn}(\"a\", {r}, {sv}))"})
    for rk, r in CALL_REPLS.items():
        rows.append({"id": f"re554r3_compiled_sub_callrepl_{rk}", "_setup": T_X,
                     "expr": f't(lambda: re.compile("a").sub({r}, "zaza"))'})
    for rk, r in BAD_REPLS.items():
        rows.append({"id": f"re554r3_compiled_sub_repl_{rk}", "_setup": T_X,
                     "expr": f't(lambda: re.compile("a").sub({r}, "zaza"))'})
    for fn in ("sub", "subn"):                                                   # a str repl on a bytes pattern
        for rk, (r, tn) in STR_REPLS.items():
            for sk, sv in STR_REPL_SUBJ.items():
                expr = f'lambda: re.{fn}(b"a", {r}, {sv})'
                # the KIND (a normal row: CPython raises TypeError on every one of these matching subjects) ...
                rows.append({"id": f"re554r3_kind_{fn}_b_{rk}_{sk}", "_setup": T_X, "expr": f"k({expr})"})
                # ... and the documented refusal text (a pinned divergence)
                rid = f"re554r3_{fn}_b_{rk}_{sk}"
                rows.append({"id": rid, "_setup": T_X, "expr": f"t({expr})", "_xfail": XFAIL_STR_REPL})
                STR_REPL_T[rid] = tn
        rid = f"re554r3_{fn}_b_str_nomatch"                                       # no match: CPython returns the subject
        rows.append({"id": rid, "_setup": T_X, "expr": f't(lambda: re.{fn}(b"a", "-", b"zz"))', "_xfail": XFAIL_STR_REPL})
        STR_REPL_T[rid] = "str"
    for fn in ("sub", "subn"):                    # a bytes / callable repl on a bytes pattern: still the NotImplementedError
        for rk, r in (("bytes", 'b"-"'), ("callable", 'lambda m: b"-"')):
            rows.append({"id": f"re554r3_{fn}_b_{rk}repl_za", "_setup": T_X,
                         "expr": f't(lambda: re.{fn}(b"a", {r}, b"za"))', "_xfail": XFAIL})
    for ek, ev in ESCAPES.items():                                               # re.escape: str subclass, type check
        expr = ev if ek == "roundtrip" else f"re.escape({ev})"
        rows.append({"id": f"re554r3_escape_{ek}", "_setup": T_X, "expr": f"t(lambda: {expr})"})
    return rows


def test_554_generated_corpus_is_fresh():
    import json
    committed = json.loads(CORPUS.read_text(encoding="utf-8"))
    assert committed == gen_rows(), "regenerate: python -c 'import test_b8_re_bytes_refusal as t; t.write_corpus()'"
    man = json.loads((CORPUS.parent / "MANIFEST.json").read_text(encoding="utf-8"))["corpora"]["re_bytes_554.json"]
    assert man["rows"] == len(committed) and man["xfails"] == [r["id"] for r in committed if "_xfail" in r]


def write_corpus() -> None:
    import json
    rows = gen_rows()
    CORPUS.write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    mp = CORPUS.parent / "MANIFEST.json"
    man = json.loads(mp.read_text(encoding="utf-8"))
    man["corpora"]["re_bytes_554.json"].update(rows=len(rows), xfails=[r["id"] for r in rows if "_xfail" in r])
    mp.write_text(json.dumps(man, indent=1) + "\n", encoding="utf-8", newline="\n")


def _pyths() -> str:
    pyths = os.environ.get("PYTHSCRIBE_PYTHS") or str(REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    gate(Path(pyths).is_file(), f"the shipped pyths binary is required ({pyths})")
    return pyths


def test_554_corpus_through_pyths_run(tmp_path):
    """The INLINE lane: every generated row through `pyths run`, judged against CPython 3.14.7 row by row (normal
    row: the exact line CPython prints; `_xfail` row: exactly the documented refusal)."""
    import shutil
    oracle = os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14").split()
    gate(bool(shutil.which(oracle[0])), f"the CPython oracle is required ({oracle[0]})")
    all_rows = gen_rows()
    assert {r["_setup"] for r in all_rows} <= {T, T_S, T_X}
    run = lambda argv: subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                      timeout=300, env=os.environ | {"PYTHS_NO_CACHE": "1"})
    # the LINC refusal ends the program: each refusal-judged row runs ALONE and must be exactly that refusal
    refused = [r for r in all_rows if "_xfail" in r and r["_xfail"] != XFAIL_STR_REPL]
    assert len(refused) == 28, len(refused)
    pyths = _pyths()

    def one(r):
        f = tmp_path / f"{r['id']}.ps"
        f.write_text(T_X + "\n" + f"print({r['expr']})\nprint('NOT REFUSED')\n", encoding="utf-8")
        p = run([pyths, "run", str(f)])
        return r["id"], p.returncode, p.stdout, p.stderr
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(4) as ex:
        loud = [f"{i}: rc {rc}, stdout {o[-200:]!r}, stderr {e[-400:]!r}" for i, rc, o, e in ex.map(one, refused)
                if rc == 0 or REFUSAL not in e or "NOT REFUSED" in o]
    assert not loud, f"{len(loud)} of {len(refused)} refusal rows are not the LINC refusal:\n" + "\n".join(loud[:20])
    rows = [r for r in all_rows if r not in refused]
    src = tmp_path / "re_corpus.ps"
    src.write_text(T_X + "\n" + "".join(f"print({r['expr']})\n" for r in rows), encoding="utf-8")
    py = run([*oracle, str(src)])
    assert py.returncode == 0, py.stderr
    ps = run([pyths, "run", str(src)])
    assert ps.returncode == 0, ps.stdout[-2000:] + ps.stderr[-2000:]
    want, got = py.stdout.splitlines(), ps.stdout.splitlines()
    assert len(want) == len(rows) and len(got) == len(rows), (len(want), len(got), len(rows))
    bad = []
    for r, w, g in zip(rows, want, got):
        expect = str_repl_refusal(STR_REPL_T[r["id"]]) if r.get("_xfail") == XFAIL_STR_REPL else w
        if g != expect:
            bad.append(f"{r['id']}: pyths run {g!r} != {'refusal' if '_xfail' in r else 'cpython'} {expect!r}")
        elif "_xfail" in r:
            assert w != g, f"{r['id']}: CPython now prints the refusal text?"
    assert not bad, f"{len(bad)} of {len(rows)} rows differ on the pyths run path:\n" + "\n".join(bad[:40])


def test_554_bytes_pattern_is_the_documented_not_implemented_refusal(tmp_path):
    """Each bytes-pattern entry, run ALONE (the LINC refusal is uncatchable and ends the program): exactly the
    documented refusal on stderr, a non-zero exit, nothing after it printed, never the old crash text."""
    pyths = _pyths()
    bad = []
    for n, call in enumerate(CALLS):
        src = tmp_path / f"re_bytes_{n}.ps"
        src.write_text(f"import re\ntry:\n    print(repr({call}))\nexcept Exception as e:\n"
                       f"    print('CAUGHT', type(e).__name__)\nprint('AFTER')\n", encoding="utf-8")
        r = subprocess.run([pyths, "run", str(src)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=300, env=os.environ | {"PYTHS_NO_CACHE": "1"})
        if r.returncode == 0 or REFUSAL not in r.stderr or r.stdout.strip() or "can only join an iterable" in r.stderr:
            bad.append(f"{call}: rc {r.returncode} stdout {r.stdout!r} stderr {r.stderr[-300:]!r}")
    assert not bad, "\n".join(bad)


DOC = REPO / "docs" / "known-limitations.md"


def _doc_parts() -> list[str]:
    """The D-B8-re #554 bullet, split into its sentences' blocks: the 4 sub-bullets, then the 'other errors' paragraph."""
    import re
    text = DOC.read_text(encoding="utf-8")
    sec = text[text.index("- **What a `bytes` / `bytearray` pattern does (#554)"):text.index("- **`Field(pattern=)` is not pydantic")]
    parts = re.split(r"\n  - |\n\n  The other ", sec)
    assert len(parts) == 6, len(parts)
    return [" ".join(p.split()) for p in parts[1:]]


def test_d_b8_re_doc_sentences_are_pinned():
    """b8r3 BLOCKER: D-B8-re says exactly what the runs show. Every row a sentence cites exists in the generated corpus
    and is judged the way that sentence says (both lanes then hold each row to that judgement: run.mjs and
    test_554_corpus_through_pyths_run); the quoted refusal texts are the ones the lanes assert; the counted row sets
    have the stated size."""
    import re
    rows = {r["id"]: r for r in gen_rows()}
    refusal, str_repl, bytearray_pat, bytes_on_str, other = _doc_parts()
    cited = lambda part: re.findall(r"`(re554\w+)`", part)
    for part in (refusal, str_repl, bytearray_pat, bytes_on_str, other):
        missing = [i for i in cited(part) if i not in rows]
        assert not missing, f"cited rows not in the generated corpus: {missing}"
    # 1. the NotImplementedError refusal: every cited row is a refusal-judged `_xfail` row
    assert REFUSAL in refusal
    for i in cited(refusal):
        assert "_xfail" in rows[i] and rows[i]["_xfail"] != XFAIL_STR_REPL, i
    plain = [i for i in rows if re.fullmatch(r"re554_(search|match|fullmatch|findall|finditer|split|getattr_search)_b_(b|be|ba)", i)]
    assert len(plain) == 21 and all(rows[i]["_xfail"] == XFAIL for i in plain) and "the 21 `_xfail` rows" in refusal
    # 2. a str repl on a bytes pattern: the TypeError text, the kind rows (normal: CPython raises TypeError too), the
    #    no-match rows (CPython returns the subject)
    assert str_repl_refusal("str").removeprefix("TypeError: ") in str_repl
    str_rows = [i for i, r in rows.items() if r.get("_xfail") == XFAIL_STR_REPL]
    kind_rows = [i for i in rows if i.startswith("re554r3_kind_")]
    assert len(str_rows) == 32 and "(32 `_xfail` rows)" in str_repl
    assert len(kind_rows) == 24 and "(the 24 normal rows `re554r3_kind_*`" in str_repl
    for i in cited(str_repl):
        if i.startswith("re554r3_kind_"):
            assert "_xfail" not in rows[i] and rows[i]["expr"].startswith("k("), i
        else:
            assert rows[i].get("_xfail") == XFAIL_STR_REPL, i
    for i in ("re554_sub_b_be", "re554r3_sub_b_str_nomatch", "re554r3_subn_b_str_nomatch"):   # the no-match rows
        assert i in cited(str_repl) and ('b""' in rows[i]["expr"] or 'b"zz"' in rows[i]["expr"]), i
    # 3.-5. CPython's own errors: normal rows (both lanes compare them to CPython's exact line)
    for part in (bytearray_pat, bytes_on_str, other):
        for i in cited(part):
            assert "_xfail" not in rows[i], f"{i} is cited as CPython's own behaviour but is a pinned divergence"
