"""V-E5 (exhaustive per code point) and the blob's gates (spec 25-09-26-lib-regex, plan R2 exit): V-E6 (the pinned blob
under node = native, byte for byte, both modules), V-S1 (the size ledger), V-S5 (2) (no abort path, on the pre-strip artifact
of the same invocation), V-S7 (1)-(2) (the SRE -> UCD link), the stack reserve (static, and by running the optimized bytes),
the JS module's widening of a Latin-1 subject, and their paired controls C-30, C-31, C-32, C-43, C-57, C-67, TO-1, TO-11.

Exhaustive runs stream: one subject (`R:0:110000`), compared as sorted range lists (`\\d+` over consecutive code points
gives the maximal runs), never a per-code-point list. Every child runs under the capped spawner.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

import _re_regen as G
import _re_matchgen as MG
import _re_sre_diff as D
import _re_sre_exec as X
import test_sre_engine as E
from _crm_support import RELEASE_MACHINE, need_toolchain

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BLOB_DIR = REPO / "crates" / "pyths_sre" / "blob"
BLOB = BLOB_DIR / "sre.wasm"
DEBUG_DIR = REPO / "crates" / "pyths_sre" / "blob_debug"
DEBUG_BLOB = DEBUG_DIR / "sre_debug.wasm"
FAULTS = REPO / "crates" / "pyths_sre" / "faults"
UCD = REPO / "crates" / "pyths_codegen_wasm" / "src" / "crm" / "blob" / "ucd.wasm"
RUN = HERE / "_sre_blob_run.mjs"
ALL = "R:0:110000"
LIMIT = 65536  # V-S1

sys.path.insert(0, str(REPO / "scripts" / "crm"))
import build_crm_blob as B  # noqa: E402
import wasmscan as W  # noqa: E402


def pinned_sha(directory: Path = BLOB_DIR) -> str:
    return (directory / "SHA256SUMS").read_text(encoding="utf-8").split()[0]


def runner_blob(blob: Path = BLOB, runner=RUN, debug: Path = DEBUG_BLOB):
    def run(lines: list[str], timeout: int = D.CHILD_TIMEOUT) -> list[str]:
        rc, out, err = D.capped(["node", str(runner), str(blob), str(UCD), str(debug)], "\n".join(lines) + "\n",
                                timeout=timeout)
        if rc != 0:
            raise RuntimeError(f"the blob runner exited {rc}: {err[-2000:]}")
        got = out.splitlines()
        if not got or not got[0].startswith("SHA\t"):
            raise AssertionError("blob-side sha256 missing on batch 1")
        if len(got) != len(lines) + 1:
            raise RuntimeError(f"the blob runner answered {len(got) - 1} of {len(lines)} lines")
        return got
    return run


def wants_debug(line: str) -> bool:
    f = line.split("\t")
    if f[0] == "inrec":
        f = f[3:]
    return (f[0] == "x" and f[1] in ("dump", "dis")) or (f[0] == "stack" and f[1] == "debug")


def blob_answers(lines, sha=None, blob=BLOB, runner=RUN, debug=DEBUG_BLOB, debug_sha=None):
    """Both modules: the node side hashes the bytes it instantiated. The debug module's hash appears iff a request needed
    it, so a batch without `dump` / `dis` is also the proof that it was not loaded."""
    got = runner_blob(blob, runner, debug)(lines)
    want = f"SHA\t{sha or pinned_sha()}"
    if any(wants_debug(ln) for ln in lines):
        want += f"\tDEBUG\t{debug_sha or pinned_sha(DEBUG_DIR)}"
    assert got[0] == want, f"blob-side sha256 {got[0]} != pinned {want}"
    return got[1:]


def recording():
    """The native runner, keeping every (request, answer): the corpus V-E6 replays on the blob."""
    native, rec = X.runner_native(), []

    def run(lines, timeout=D.CHILD_TIMEOUT):
        out = native(lines, timeout)
        rec.extend(zip(lines, out))
        return out
    return run, rec


def v_e6(rec, sha=None, blob=BLOB, debug=DEBUG_BLOB, debug_sha=None):
    bad = []
    for i in range(0, len(rec), X.MAX_BATCH):
        part = rec[i:i + X.MAX_BATCH]
        for (line, native), got in zip(part, blob_answers([r for r, _ in part], sha, blob, debug=debug, debug_sha=debug_sha)):
            if native != got:
                bad.append(f"{line[:160]!r}: native {native[:120]!r}, blob {got[:120]!r}")
    return bad


# ------------------------------------------------------------------ V-E6
def _corpus():
    run, rec = recording()
    tmpl = X.templates(X.runner_native())
    cases = [X.case(p, s, "search", f) for p, s, f in E.S_CL] + E.SPOT_OPS + MG.cases(400)
    X.run_engine(cases, run, tmpl)
    X.run_engine(cases, run, tmpl, widths=(4,))
    for p, f in G.PINNED:
        run([X.request("compile", aux=[ord(c) for c in p], flags=f), X.request("dump", aux=[ord(c) for c in p], flags=f)])
    for w, (p, f) in zip(X._compile_all([X.case(p, "", "search", f) for p, f in G.PINNED], X.runner_native()), G.PINNED):
        if w[0] == X.STATUS_OK:
            run([X.request("dis", code=X.compile_words(w)[0])])
    run([X.request("escape", aux=[ord(c) for c in "a.b*c\né \U0001f600"])])
    return rec


def test_v_e6_the_blob_is_the_engine():
    """The pinned corpora on the blob = native, word for word, incl. the 300-level depth patterns (the blob's own stack
    reserve carries them) and `dump` / `dis` (S-DBG's engine half); the node side hashes the bytes it instantiated."""
    rec = _corpus()
    assert len(rec) > 1500
    assert any("\t" in r and a.startswith("OK\t0 ") for r, a in rec), "no ok record: a vacuous corpus"
    assert any(r.startswith("x\tdump\t") for r, _ in rec) and any(r.startswith("x\tdis\t") for r, _ in rec)
    assert any(r.split("\t")[4] == "1" for r, _ in rec if r.startswith("x\t")), "no width-1 case: widening is untested"
    bad = v_e6(rec)
    assert not bad, f"{len(bad)} of {len(rec)}; first:\n" + "\n".join(bad[:10])


def test_c30_a_stale_blob_is_red():
    """CONTROL C-30: C-2's mutant blob as the pinned blob with a MATCHING sha (the realistic stale pair) -> V-E6 fails
    naming the case: native (0, 1), blob no-match."""
    blob = FAULTS / "c2-at-end.wasm"
    sha = hashlib.sha256(blob.read_bytes()).hexdigest()
    run, rec = recording()
    assert X.run_engine([X.case("a$", "a\n", "search")], run, X.templates(X.runner_native()))[0][0]["ok"][0][0] == [0, 1]
    assert v_e6(rec) == []
    bad = v_e6(rec, sha, blob)
    assert len(bad) == 1 and "native 'OK\\t0 " in bad[0] and "blob 'OK\\t1 " in bad[0], bad


def test_c31_a_runner_without_the_blob_side_sha_is_red(tmp_path):
    """CONTROL C-31: a runner feeding the native results to both sides has no blob-side sha: the driver fails on batch 1."""
    fake = tmp_path / "fake_runner.mjs"
    fake.write_text('import { readFileSync } from "node:fs";\n'
                    'for (const l of readFileSync(process.argv.at(-1), "utf8").split("\\n")) if (l) console.log("OK\\t0 7");\n',
                    encoding="utf-8")
    with pytest.raises(AssertionError, match="blob-side sha256 missing on batch 1"):
        runner_blob(BLOB, fake)([X.request("match", code=[1], subject="a")])


# ------------------------------------------------------------------ V-E6's debug leg: the second module
def _debug_requests() -> list[str]:
    """`dump` of one pattern per family, and `dis` of each pattern's code array."""
    pats = [("a|b", 0), (r"(?P<n>x)(?<=y)\1+?[^a-z\d]{2,5}", 2), (r"(a)(?(1)b|c)", 0), (r"\bé\Z", 64)]
    native = X.runner_native()
    lines = [X.request("dump", aux=[ord(c) for c in p], flags=f) for p, f in pats]
    for w in X._compile_all([X.case(p, "", "search", f) for p, f in pats], native):
        assert w[0] == X.STATUS_OK
        lines.append(X.request("dis", code=X.compile_words(w)[0]))
    return lines


def test_v_e6_the_debug_module_is_the_engine():
    """`dump` / `dis` through the second module = native, word for word, and its bytes are hashed on the node side."""
    lines = _debug_requests()
    assert blob_answers(lines) == X.runner_native()(lines)


def test_v_e6_debug_leg_a_stale_debug_module_is_red(tmp_path):
    """CONTROL (C-30's twin for the second module): the pinned module with one opcode name changed in its data, with a
    MATCHING sha -> the leg fails naming the request, native `LITERAL`, blob not."""
    raw = DEBUG_BLOB.read_bytes()
    assert raw.count(b"LITERAL") >= 1
    bad_blob = tmp_path / "stale_debug.wasm"
    bad_blob.write_bytes(raw.replace(b"LITERAL", b"LITERBL"))
    sha = hashlib.sha256(bad_blob.read_bytes()).hexdigest()
    lines = _debug_requests()
    rec = list(zip(lines, X.runner_native()(lines)))
    assert v_e6(rec) == []
    bad = v_e6(rec, debug=bad_blob, debug_sha=sha)
    assert bad and "native 'OK\\t0 " in bad[0] and "x\\tdump" in bad[0], bad


@pytest.mark.parametrize("arm", ["missing", "truncated", "not-the-debug-module"])
def test_a_debug_module_load_failure_is_loud_and_only_debug_needs_it(arm, tmp_path):
    """The module is loaded on the first `dump` / `dis`: a failure there is a named error, never an answer, and a run that
    never asks for it does not read it (the batch with `match` passes over the same broken path)."""
    bad = tmp_path / "broken.wasm"
    if arm == "truncated":
        bad.write_bytes(DEBUG_BLOB.read_bytes()[:1024])
    elif arm == "not-the-debug-module":
        bad.write_bytes(BLOB.read_bytes())
    want = {"missing": "sre-unavailable: sre_debug: ENOENT", "truncated": "sre-unavailable: sre_debug: ",
            "not-the-debug-module": "sre-unavailable: sre_debug: no export sre_dump"}
    with pytest.raises(RuntimeError, match=want[arm]):
        runner_blob(debug=bad)([X.request("dump", aux=[ord("a")])])
    native = X.runner_native()
    code = X.compile_words(X.words(native([X.request("compile", aux=[97])])[0]))[0]
    line = X.request("match", code=code, subject="a", endpos=1)
    assert blob_answers([line], debug=bad) == native([line])


def test_the_two_modules_split_the_surface():
    """Remedy (a): the engine exports no `dump` / `dis`, the debug module nothing else."""
    debug_ops = {"sre_dump", "sre_dis"}
    names = {p: {n for n, k, _ in W.parse(p.read_bytes()).exports if k == "func"} for p in (BLOB, DEBUG_BLOB)}
    assert names[DEBUG_BLOB] == debug_ops
    assert len(names[BLOB]) == 10 and not names[BLOB] & debug_ops


# ------------------------------------------------------------------ the JS module's subject width
LATIN1 = [X.case("é", "café"), X.case(r"\w+", "naïve Æon", "findall"), X.case("[à-ÿ]+", "ÀÉ àé ÿ", "findall", 2),
          X.case("Ÿ", "ÿ", "search", 2), X.case("Μ", "µ", "search", 2), X.case(r"\xff", "\xff"), X.case("\xa0", "a\xa0b"),
          X.case(r"\s+", "a\x85\xa0b", "findall"), X.case(r"\d", "\xb2"), X.case("^.$", "\x80"),
          X.case(r"\W", "é", "search", 256), X.case("ß", "SS", "search", 2), X.case("ſ", "s", "search", 2),
          X.case(",", "a,é,\xff", "split"), X.case("é", "aéb", "sub", tpl="[\\g<0>]"), X.case(r"\b", "é a", "finditer"),
          X.case("(?<=é)x", "éx"),
          # ASCII is the same arm, and the common one
          X.case("a+", "caaandy"), X.case(r"(\w+) (\w+)", "hello world"), X.case("x*", "aaa", "findall")]


def test_a_latin1_subject_is_widened_correctly():
    """SPOT, requirements 5 remedy (b): the JS module has no `u8` matcher, so a Latin-1 or ASCII subject reaches it as width
    4 (the host's job, `widen` in the runner). CPython's value = the native `u8` monomorphisation = the widened blob."""
    native = X.runner_native()
    tmpl = X.templates(native)
    cp = X.run_cpython(LATIN1)
    assert all(X.width_of(c["subject"]) == 1 for c in LATIN1)
    n = X.run_engine(LATIN1, native, tmpl)[0]
    b = X.run_engine(LATIN1, lambda ls: blob_answers(ls), tmpl)[0]
    for c, a, x, y in zip(LATIN1, cp, n, b):
        assert X.mismatch(c, a, x) is None, c
        assert x == y, c


def test_c_a_sign_extending_widen_is_red(tmp_path):
    """CONTROL (the plausible wrong method, bytes read through an `Int8Array`): `\\xff` becomes 0xFFFFFFFF. CPython's span is
    (0, 1); the mutant finds nothing."""
    src = RUN.read_text(encoding="utf-8")
    assert src.count("const widen = (c) => c;") == 1
    bad = tmp_path / "bad_widen.mjs"
    bad.write_text(src.replace("const widen = (c) => c;", "const widen = (c) => (c << 24 >> 24) >>> 0;"), encoding="utf-8")
    native = X.runner_native()
    c = X.case(r"\xff", "\xff")
    tmpl = X.templates(native)
    assert E._span(X.run_engine([c], lambda ls: blob_answers(ls), tmpl)[0][0]) == (0, 1)
    assert E._span(X.run_engine([c], lambda ls: blob_answers(ls, runner=bad), tmpl)[0][0]) is None


def test_a_narrow_record_is_refused_by_the_js_module_never_misread():
    """A host that forgets to widen gets a named refusal, not a misread: the record that `sre_diff` answers OK (`u8`, the arm
    a kernel keeps) is `internal: a malformed engine input record` on the JS module."""
    native = X.runner_native()
    code, groups = X.compile_words(X.words(native([X.request("compile", aux=[0xE9])])[0]))
    line = X.request("search", code=code, subject="é", width=1, endpos=1, flags=groups)
    assert X.words(native([line])[0])[0] == X.STATUS_OK
    w = X.words(blob_answers(["narrow" + line[1:]])[0])
    assert w[0] == 8 and X.templates(native)[w[2]] == "internal: a malformed engine input record", w[:8]


# ------------------------------------------------------------------ the record's shape (review B1, requirements 4.3)
SOURCE = r"(?P<name>ab+c)|[x-z]{2,}\d"
ESCAPED = "a.b*c"
TEMPLATE = [3, ord("<"), ord("1"), ord(">"), 0]  # `sre_template`'s aux: tpl_len, cps, nnames


def cps(s: str) -> list[int]:
    return [ord(c) for c in s]


def one_shots() -> dict[str, str]:
    return {
        "compile": X.request("compile", aux=cps(SOURCE)),
        "template": X.request("template", aux=TEMPLATE),
        "escape": X.request("escape", aux=cps(ESCAPED)),
        "dump": X.request("dump", aux=cps(SOURCE)),
    }


def forced(line: str, size: int, aux: str = "tail") -> str:
    return f"inrec\t{size}\t{aux}\t{line}"


def outcome(answer: str) -> tuple[list[int], int]:
    """A forced request's answer: the OutRec's words, and its offset from the `InRec`."""
    words, delta = answer.rsplit("\t", 1)
    return X.words(words), int(delta)


def is_refused(w: list[int], tmpl: dict[int, str]) -> bool:
    return w[0] == 8 and tmpl[w[2]] == "internal: a malformed engine input record"


def test_b1_an_inrec_size_short_of_the_source_is_refused_never_answered():
    """Review B1, the T13 witness (the committed runner, `inrec_size` forced): with 0, 8 or 64 the arena began inside the
    one-shot source, and the engine's own allocations overwrote the text it was reading, so a VALID pattern answered
    `PatternError` and `sre_escape` answered OK with NULs. The unmodified record stays OK on every op: the refusal is not
    a blanket one."""
    tmpl = X.templates(X.runner_native())
    ops = one_shots()
    for name, ok in zip(ops, blob_answers(list(ops.values()))):
        assert X.words(ok)[0] == X.STATUS_OK, (name, ok[:120])
    bad = []
    for size in (0, 8, 64):
        lines = [forced(line, size) for line in ops.values()]
        for name, answer in zip(ops, blob_answers(lines)):
            w, delta = outcome(answer)
            if not is_refused(w, tmpl) or delta != 64:
                bad.append(f"{name} inrec_size={size}: {w[:8]} at +{delta}")
    assert not bad, "\n".join(bad)


def test_b1_the_shape_of_the_record_at_its_boundaries():
    """Each arm of `check_record`, at the word that decides it. Accepted: a size that exactly covers the source, a larger
    one, an empty source at 64, and `sub` / `dis`, whose aux is not one-shot. Refused: a size that is not rounded to 8 or
    that wraps, a source one word past the size, a source inside the record, and a short size on an op without a source.
    A wrapped size must not move the arena either: the error record stays just after the `InRec`, never below it."""
    tmpl = X.templates(X.runner_native())
    code, groups = X.compile_words(X.words(X.runner_native()([X.request("compile", aux=cps("a"))])[0]))
    two = X.request("escape", aux=cps("ab"))
    three = X.request("escape", aux=cps("a.b"))
    search = X.request("search", code=code, subject="xa", flags=groups)
    sub = X.request("sub", code=code, subject="xa", flags=groups, aux=[0, 1, ord("Z")])
    dis = X.request("dis", code=code)
    plain = dict(zip(("two", "search", "sub", "dis"), blob_answers([two, search, sub, dis])))

    accepted = [
        ("exact cover", forced(two, 72), plain["two"]),
        ("a larger size", forced(two, 128), plain["two"]),
        ("a resident template, 64", forced(sub, 64, "resident"), plain["sub"]),
        ("dis, 64", forced(dis, 64), plain["dis"]),
        ("search, 64", forced(search, 64), plain["search"]),
    ]
    for (name, line, want), answer in zip(accepted, blob_answers([ln for _, ln, _ in accepted])):
        w, delta = outcome(answer)
        assert w == X.words(want), name
        assert delta >= 64, name
    empty = outcome(blob_answers([forced(X.request("compile"), 64)])[0])[0]
    assert empty[0] == X.STATUS_OK

    refused = [
        ("size 65", forced(two, 65)),
        ("size 68", forced(two, 68)),
        ("size 76", forced(three, 76)),
        ("one word past the size", forced(three, 72)),
        ("a source inside the record", forced(two, 128, "inside")),
        ("a resident source is not one-shot", forced(two, 72, "resident")),
        ("search, size 0", forced(search, 0)),
        ("sub, size 8", forced(sub, 8, "resident")),
        ("dis, size 0", forced(dis, 0)),
        ("a wrapped size", forced(two, 2**32 - 8)),  # rounded to 8, and it wraps the address space
    ]
    for (name, _), answer in zip(refused, blob_answers([ln for _, ln in refused])):
        w, delta = outcome(answer)
        assert is_refused(w, tmpl), (name, w[:8])
        assert delta >= 64, (name, delta)


def test_b1_a_step_state_outside_the_subject_is_refused():
    """The audit of the other `InRec` fields: `start` is the one word that reached the matcher unclamped. `start = len + 1`
    answered a match at `(len + 1, len + 1)` and `start = -1` one at `(-1, -1)`, and a `mode` outside the three fell through
    to `match`. `start = len` is legal (an empty match at the end)."""
    tmpl = X.templates(X.runner_native())
    code, groups = X.compile_words(X.words(X.runner_native()([X.request("compile")])[0]))
    step = dict(code=code, subject="abc", endpos=3, flags=groups)
    good = X.words(blob_answers([X.request("step", **step, start=3, mode=X.MODE_MATCH)])[0])
    assert good[0] == X.STATUS_OK and good[3] == 3
    lines = [X.request("step", **step, start=s, mode=m) for s, m in ((4, X.MODE_MATCH), (-1, X.MODE_MATCH), (0, 3))]
    for line, answer in zip(lines, blob_answers(lines)):
        w = X.words(answer)
        assert is_refused(w, tmpl), (line, w[:8])


# ------------------------------------------------------------------ V-E5
CP_SIDE = r'''
import _sre, json, re, sys
from re._casefix import _EXTRA_CASES as XC
q = json.loads(open(sys.argv[-1], encoding="utf-8").read())
S = "".join(map(chr, range(0x110000)))
def rle(f):
    out, last = [], None
    for c in range(0x110000):
        v = f(c)
        if v != last:
            out.append(f"{c:x}:{v}")
            last = v
    return " ".join(out)
def fix(c):
    t = XC.get(c, ())
    h = len(t)
    for x in t:
        h = h * 0x110000 + x
    return h
PROPS = {"lower": lambda c: _sre.unicode_tolower(c) - c, "upper": lambda c: ord(chr(c).upper()[0]) - c,
         "cased": lambda c: int(_sre.unicode_iscased(c)), "decimal": lambda c: int(chr(c).isdecimal()),
         "alnum": lambda c: int(chr(c).isalnum()), "space": lambda c: int(chr(c).isspace()),
         "linebreak": lambda c: int(len((chr(c) + "x").splitlines()) == 2), "casefix": fix}
if q["op"] == "props":
    print(json.dumps({"props": {p: rle(PROPS[p]) for p in q["props"]}, "cap": max(len(v) for v in XC.values())}))
elif q["op"] == "spans":
    print(json.dumps([[m.span() for m in re.compile(p, f).finditer(S, 0, n)] for p, f, n in q["cases"]]))
elif q["op"] == "cased":
    cased = [c for c in range(0x110000) if _sre.unicode_iscased(c)]
    pool = set(cased)
    for c in cased:
        pool.add(_sre.unicode_tolower(c))
        pool.add(ord(chr(c).upper()[0]))
        pool.update(XC.get(_sre.unicode_tolower(c), ()))
    pool = sorted(pool)
    T = "".join(map(chr, pool))
    print(json.dumps({"pool": pool, "hits": [[m.start() for m in re.finditer(re.escape(chr(c)), T, re.I)] for c in cased],
                      "cased": cased}))
elif q["op"] == "tables":
    low = [_sre.unicode_tolower(c) for c in range(0x110000)]
    up = [ord(chr(x).upper()[0]) for x in low]
    import array
    array.array("I", low).tofile(open(q["low"], "wb"))
    array.array("I", up).tofile(open(q["up"], "wb"))
    print("[]")
elif q["op"] == "code":
    from re import _compiler as C, _parser as P
    print(json.dumps([[int(x) for x in C._code(P.parse(p, f), f)] for p, f in q["cases"]]))
'''


def cpython(query: dict, timeout: int = D.CHILD_TIMEOUT):
    rc, out, err = D.capped([*X.O.oracle("3.14"), "-c", CP_SIDE], json.dumps(query), timeout=timeout)
    assert rc == 0, err[-2000:]
    return json.loads(out.splitlines()[-1])


def spans_of(line: str) -> list[list[int]]:
    w = X.words(line)
    assert w[0] == X.STATUS_OK, w[:8]
    prog = w[3:]
    return [[prog[i + 1], prog[i + 2]] for i in range(0, len(prog), 3)]


def _class_cases():
    """`\\B` holds at about a million positions, so it runs over a bounded prefix (`\\b` stays exhaustive, and `\\B` is
    its complement in `SRE(at)`): an exhaustive span list would be the unbounded output these runs must not produce."""
    out = [(p, f, 0x110000) for f in (0, 256) for p in (r"\d+", r"\D+", r"\w+", r"\W+", r"\s+", r"\S+", r"\b")]
    return out + [(r"\B", f, 0x3000) for f in (0, 256)]


# the pinned range set of V-E5: the special-cased code points as singletons and inside a wider BMP range, ranges crossing
# the BMP boundary, a beyond-BMP range, and the upper_first discriminators (requirements 4.4)
SPECIAL = [0x212A, 0x2126, 0x130, 0x131, 0x1E9E, 0x17F, 0xB5, 0x3D0, 0x3D1, 0x3D5, 0x3D6, 0x3F0, 0x3F1, 0x3F5, 0x345, 0x1FBE]
DISCRIMINATORS = [("[ʼ-\U00010000]", "ŉ"), ("[Ὰ-\U00010000]", "ᾲ"), ("[Ὴ-\U00010000]", "ῂ"),
                  ("[Ὼ-\U00010000]", "ῲ")]


def _range_cases():
    out = []
    for c in SPECIAL:
        out.append(f"[{re.escape(chr(c))}]+")
        out.append(f"[{chr(max(c - 3, 0x30))}-{chr(c + 3)}]+")
    out += ["[＀-\U00010400]+", "[\U00010400-\U00010427]+", "[\U00010000-\U0010ffff]+", "[Ι-\U00010000]+",
            "[ʼ-￿]+"] + [p + "+" for p, _ in DISCRIMINATORS]
    return [(p, 2, 0x110000) for p in out]


@pytest.mark.parametrize("arm", ["native", "blob"])
def test_v_e5_classes_and_the_pinned_range_set(arm):
    """Every code point, default and ASCII: `\\d \\w \\s` (both polarities) and `\\b \\B`; and the pinned IGNORECASE range
    set over every code point, as range lists, against CPython's own `re`."""
    cases = _class_cases() + _range_cases()
    want = cpython({"op": "spans", "cases": cases})
    run = X.runner_native() if arm == "native" else (lambda ls: blob_answers(ls))
    compiled = [X.words(ln) for ln in run([X.request("compile", aux=[ord(c) for c in p], flags=f) for p, f, _ in cases])]
    lines = [X.request("findall", code=X.compile_words(w)[0], subject=ALL, width=4, endpos=c[2], flags=w[2])
             for c, w in zip(cases, compiled)]
    for (p, f, _), w, ans, exp in zip(cases, compiled, run(lines), want):
        assert w[0] == X.STATUS_OK and spans_of(ans) == exp, (p, f)


def test_v_e5_every_cased_literal_under_ignorecase_native_and_blob(tmp_path):
    """For every cased cp c: the literal c under re.I matches exactly CPython's set, over every code point that can match
    a cased literal (the cased cps, their lower and upper forms, the casefix members)."""
    q = cpython({"op": "cased"}, timeout=120)
    f = tmp_path / "pool.txt"
    f.write_text(" ".join(f"{c:x}" for c in q["pool"]), encoding="utf-8")
    assert len(q["cased"]) > 2500
    native, n = X.runner_native(), 0
    for i in range(0, len(q["cased"]), X.MAX_BATCH // 2):
        part = q["cased"][i:i + X.MAX_BATCH // 2]
        lines = [X.request("compile", aux=[ord(ch) for ch in re.escape(chr(c))], flags=2) for c in part]
        cw = [X.words(a) for a in native(lines)]
        reqs = [X.request("findall", code=X.compile_words(w)[0], subject=f"F:{f}", width=4, flags=w[2]) for w in cw]
        ans = native(reqs)
        assert blob_answers(lines) == native(lines)
        assert blob_answers(reqs) == ans
        for c, a, hits in zip(part, ans, q["hits"][i:]):
            assert [s for s, _ in spans_of(a)] == hits, hex(c)
            n += 1
    assert n == len(q["cased"])


@pytest.mark.parametrize("arm", ["native", "blob"])
def test_v_e5_compile_over_every_code_point_through_the_adapters(arm):
    """TO-1 on the shipped artifact: a literal of every code point, in chunks, under re.I: `is_cased`, `lower_first` and
    `casefix` of each cp decide its words, which equal `_compiler._code`'s. (Surrogates are V-E3's: JSON merges a pair.)"""
    cps = [c for c in range(0x110000) if not 0xD800 <= c < 0xE000]
    run = X.runner_native() if arm == "native" else (lambda ls: blob_answers(ls))
    for i in range(0, len(cps), 1 << 16):
        p = "".join(re.escape(chr(c)) for c in cps[i:i + (1 << 16)])
        want = cpython({"op": "code", "cases": [[p, 2]]})[0]
        w = X.words(run([X.request("compile", aux=[ord(c) for c in p], flags=2)])[0])
        assert w[0] == X.STATUS_OK and X.compile_words(w)[0] == want, f"chunk {i}"


@pytest.mark.parametrize("arm", ["native", "blob"])
def test_v_e5_lower_and_upper_of_every_code_point(arm, tmp_path):
    """Every code point through the matcher's own reads: LITERAL_UNI_IGNORE with CPython's `lower(cp)` and RANGE_UNI_IGNORE
    with `upper_first(lower(cp))` (the value `SRE(charset)` reads) must both match, for all 0x110000."""
    low, up = tmp_path / "low.bin", tmp_path / "up.bin"
    cpython({"op": "tables", "low": str(low), "up": str(up)})
    run = X.runner_native() if arm == "native" else (lambda ls: blob_answers(ls))
    assert run([f"sweep\t40\t{low}"]) == ["OK\t0\t-1"]
    assert run([f"sweep\t42\t{up}"]) == ["OK\t0\t-1"]


def test_to1_the_adapters_exhaustively_natively():
    q = cpython({"op": "props", "props": ["lower", "upper", "cased", "decimal", "alnum", "space", "linebreak", "casefix"]}, 120)
    assert q["cap"] == 2, "TO-1: the adapter's cap is the table's maximum set size"
    src = (REPO / "crates" / "pyths_sre" / "src" / "ucd.rs").read_text(encoding="utf-8")
    assert "    2\n};" in src
    run = X.runner_native()
    for prop, want in q["props"].items():
        assert run([f"adapter\t{prop}"]) == [f"OK\t{want}"], prop


def test_to1_to11_a_casefix_set_that_does_not_fit_is_refused_never_truncated():
    """TO-1 / TO-11: `cap = 1` -> `ucd_casefix` answers ERR_SPACE at U+0345, the first two-member key, and the adapter
    refuses by name, in both the adapter sweep and a compile; CPython's span is (0, 1) with the real cap. Control
    `casefix-ignore-neg`: an adapter that ignores the negative return reads the empty set at U+0345."""
    assert E._span(X.one("ͅ", "ι", flags=2)) == (0, 1)
    cap1 = ("casefix-cap1",)
    assert X.runner_native(cap1)(["adapter\tcasefix"]) == ["REFUSED\t345"]
    r = X.one("ͅ", "ι", flags=2, faults=cap1)
    assert r["err"]["kind"] == "NotImplementedError" and "casefix" in r["err"]["msg"], r
    both = ("casefix-cap1", "casefix-ignore-neg")
    line = X.runner_native(both)(["adapter\tcasefix"])[0]
    want = cpython({"op": "props", "props": ["casefix"]})["props"]["casefix"]
    assert line.startswith("OK\t") and line[3:] != want
    lost = set(want.split(" ")) - set(line[3:].split(" "))
    first = min(lost, key=lambda r: int(r.split(":")[0], 16))
    assert first.split(":")[0] == "345", first  # the run lists are compared as sets: a lost run shifts every later index
    assert E._span(X.one("ͅ", "ι", flags=2, faults=both)) is None


@pytest.mark.parametrize("pattern,subject", DISCRIMINATORS)
def test_c43_v_e5_arm_the_simple_mapping_is_red(pattern, subject):
    """CONTROL C-43's V-E5 arm: `upper_first` from the simple mapping -> `None` for the four discriminators; `ΐ` stays
    `(0, 1)` under either mapping (requirements 4.4: not a discriminator)."""
    assert E._span(X.one(pattern, subject, flags=2)) == (0, 1)
    fault = ("c43-simple-upper",)
    assert E._span(X.one(pattern, subject, flags=2, faults=fault)) is None
    assert E._span(X.one("[Ι-\U00010000]", "ΐ", flags=2, faults=fault)) == (0, 1)


def test_bmp_twin_of_the_discriminator_uses_the_charmap():
    assert E._span(X.one("[ʼ-￿]", "ŉ", flags=2)) is None


# ------------------------------------------------------------------ V-S1
def gz(data: bytes) -> int:
    return len(gzip.compress(data, 9, mtime=0))


def as_js(module: bytes) -> bytes:
    """A module as base64 inside the JS string: the form `engine.js` ships."""
    return b'const B = "' + base64.b64encode(module) + b'";\n'


def v_s1(module: bytes) -> tuple[bool, str]:
    size = gz(as_js(module))
    return size <= LIMIT, f"measured {size} B gzip (limit {LIMIT})"


LOADER = REPO / "runtime" / "src" / "crm" / "_load.js"
# `_load.js` does not exist yet: R3b builds it (requirements 4.5, r8 B2). Until then this stand-in, the contract of
# `__wasmLoadSync` / `__wasmReload` written out, stands for its bytes; the ledger takes the real file as soon as it exists.
LOADER_STANDIN = b"""const modules = new Map();
function refuse(reason, name, e) {
  throw new PythscribeRefused(`${reason}: ${name}: ${e && e.message}`);
}
function thrower(reason, name, exportSet, e) {
  const t = () => refuse(reason, name, e);
  const out = Object.create(null);
  for (const k of exportSet) out[k] = t;
  return Object.freeze(out);
}
function decode(b64) {
  const s = atob(b64);
  const a = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) a[i] = s.charCodeAt(i);
  return a;
}
export function __wasmLoadSync(name, b64, exportSet, reason, imports) {
  const had = modules.get(name);
  if (had) return had.exports;
  let rec;
  try {
    const module = new WebAssembly.Module(decode(b64));
    const inst = new WebAssembly.Instance(module, imports ? imports() : {});
    for (const k of exportSet) if (typeof inst.exports[k] !== "function") throw new Error(`no export ${k}`);
    rec = { module, imports, exports: inst.exports };
  } catch (e) {
    rec = { exports: thrower(reason, name, exportSet, e) };
  }
  modules.set(name, rec);
  return rec.exports;
}
export function __wasmReload(name) {
  const rec = modules.get(name);
  rec.exports = new WebAssembly.Instance(rec.module, rec.imports ? rec.imports() : {}).exports;
  return rec.exports;
}
"""
UCD_IMPORTS = ("ucd_lower_first", "ucd_upper_first", "ucd_is_cased", "ucd_props", "ucd_is_decimal", "ucd_is_alnum",
               "ucd_is_space", "ucd_is_linebreak", "ucd_casefix")


def ucd_parts() -> tuple[bytes, bytes]:
    """What the JS module takes from `pyths_ucd` once R2d resolves `pyths_ucd.*`: the PROPS, CASE and CASEFIX sub-tables
    (never NORM; the bytes `pin.rs` lists), and the code of the helpers reachable from the imports the engine declares."""
    blob = (REPO / "ucd" / "ucd-16.0.0.bin").read_bytes()
    pin = (REPO / "crates" / "pyths_ucd" / "src" / "pin.rs").read_text(encoding="utf-8")
    tables = b"".join(blob[int(o):int(o) + int(n)] for name, o, n in re.findall(r'\("(\w+)", (\d+), (\d+), "[0-9a-f]{64}"\)', pin)
                      if name in ("PROPS", "CASE", "CASEFIX"))
    m = W.parse(UCD.read_bytes())
    seen: set[int] = set()
    for e in UCD_IMPORTS:
        seen.update(W.reachable(m, m.export_func(e)))
    return tables, b"".join(b.code for b in m.bodies if b.index in seen)


def v_s1_ledger() -> dict[str, int]:
    """The ledger of requirements 5, in the form that ships. `module` is what `engine.js` embeds: the engine plus the UCD
    parts, gzipped together as one base64 string. `loader` is `_load.js` (or its stand-in), on its own line. `total` is
    what an `re`-using program loads and what the 64 KiB budget binds. `debug` loads only on `re.DEBUG`: not in the total."""
    engine = BLOB.read_bytes()
    tables, code = ucd_parts()
    loader = LOADER.read_bytes() if LOADER.is_file() else LOADER_STANDIN
    module = gz(as_js(engine + code + tables))
    return {"engine_raw": len(engine), "engine": gz(as_js(engine)), "ucd_tables_raw": len(tables),
            "ucd_code_raw": len(code), "ucd_share": module - gz(as_js(engine)), "module": module,
            "loader_raw": len(loader), "loader": gz(loader), "total": module + gz(loader),
            "debug_raw": DEBUG_BLOB.stat().st_size, "debug": gz(as_js(DEBUG_BLOB.read_bytes()))}


def test_v_s1_the_ledger_is_within_the_budget_and_control_c32_is_red():
    """V-S1 over everything an `re`-using program loads (requirements 5). CONTROL C-32: 64 KiB of incompressible bytes
    appended -> the check fails naming a size of at least 65,536 + the baseline's - 64."""
    led = v_s1_ledger()
    print("\nV-S1:", led)
    assert led["total"] <= LIMIT, led
    assert led["ucd_tables_raw"] == 22068 + 12596 + 628
    base = 4096
    small = bytes(base)
    assert v_s1(small)[0]
    size0 = int(re.search(r"measured (\d+)", v_s1(small)[1]).group(1))
    noise = hashlib.shake_256(b"C-32").digest(65536)
    bad, m = v_s1(small + noise)
    assert not bad and int(re.search(r"measured (\d+)", m).group(1)) >= 65536 + size0 - 64, m


# ------------------------------------------------------------------ V-S5 (2), the pre-strip artifact
FORBIDDEN = ["handle_alloc_error", "__rust_alloc_error_handler", "capacity_overflow", "alloc::raw_vec::handle_error",
             "finish_grow", "__rdl_oom"]


def stripped_sha(prestrip: Path, work: Path) -> str:
    """The pre-strip artifact through the same two steps the build runs: `strip_args`, then `optimize_unit`."""
    recipe = B.load_recipe()
    root = B.check_toolchain(recipe)
    linked = work / "restripped.wasm"
    r = subprocess.run([B.tool(root, "llvm-objcopy"), *B.strip_args(recipe), str(prestrip), str(linked)], capture_output=True,
                       text=True)
    assert r.returncode == 0, r.stderr
    return hashlib.sha256(B.optimize_unit(recipe, linked, work / "reoptimized.wasm", [])).hexdigest()


def prestrip_gate(prestrip: Path, work: Path, directory: Path = BLOB_DIR) -> list[str]:
    """V-S5's identity check first, then the backstop over the names of the artifact it just proved is the pinned link."""
    sha, want = stripped_sha(prestrip, work), pinned_sha(directory)
    if sha != want:
        return [f"pre-strip artifact is not the pinned link: {sha} != {want}"]
    data = prestrip.read_bytes().decode("latin-1")
    return [n for n in FORBIDDEN if n in data]


def _detached(out: Path, *extra) -> Path:
    need_toolchain(RELEASE_MACHINE)     # its skips are the literal table `_collection_guard.TOOLCHAIN_SKIPS`
    r = subprocess.run([sys.executable, str(REPO / "scripts" / "crm" / "build_crm_blob.py"), "--detached", "--out", str(out),
                        *extra], capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stderr[-2000:]
    return out / "detached"


@pytest.fixture(scope="module")
def rebuilt(tmp_path_factory):
    return _detached(tmp_path_factory.mktemp("sre"))


def test_blob_rederives_byte_identically(rebuilt):
    """Both modules, their SHA256SUMS and reserve.json from a fresh build by the ONE script: `wasm-opt` is a step of that
    build, so this is the rebuild under the pinned binaryen (`--check` runs the same)."""
    assert B.detached_compare(B.load_recipe(), {"sre": rebuilt / "sre", "sre_debug": rebuilt / "sre_debug"}) == []


@pytest.mark.parametrize("unit,directory", [("sre", BLOB_DIR), ("sre_debug", DEBUG_DIR)], ids=["sre", "sre_debug"])
def test_v_s5_backstop_and_identity(rebuilt, tmp_path, unit, directory):
    assert prestrip_gate(rebuilt / unit / f"{unit}.prestrip.wasm", tmp_path, directory) == []


def test_c57_a_side_build_is_red(tmp_path):
    """CONTROL C-57: V-S5 reading a pre-strip blob from a SEPARATE build with different flags fails by name."""
    d = _detached(tmp_path / "side", "--units", "sre", "--extra-rustflag=-Copt-level=s")
    out = prestrip_gate(d / "sre" / "sre.prestrip.wasm", tmp_path)
    assert len(out) == 1 and out[0].startswith("pre-strip artifact is not the pinned link: "), out


def test_the_wasm_opt_pin_is_enforced():
    """CONTROL: another binaryen is an ERROR naming the pin, never a different blob."""
    recipe = B.load_recipe()
    assert B.wasm_opt_exe(recipe)
    other = {**recipe, "wasm_opt": {**recipe["wasm_opt"], "version_line": "wasm-opt version 122 (version_122)"}}
    with pytest.raises(SystemExit, match="no wasm-opt matches the recipe's pin"):
        B.wasm_opt_exe(other)


def test_the_mutant_blobs_are_the_recipes(tmp_path):
    """Every committed mutant is pinned and differs from the product, and C-30's mutant is rebuilt here by the recipe, so
    the stale-blob control runs a mutant of THIS build, not of an older one."""
    spec = B.load_recipe()["fault_blobs"]
    sums = dict(reversed(ln.split()) for ln in (FAULTS / "SHA256SUMS").read_text(encoding="utf-8").splitlines())
    assert sorted(sums) == sorted(f"{f}.wasm" for f in spec["faults"])
    for name, sha in sums.items():
        raw = (FAULTS / name).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == sha and raw != BLOB.read_bytes(), name
    d = _detached(tmp_path / "c2", "--units", "sre", "--fault", "c2-at-end")
    assert (d / "sre" / "sre.wasm").read_bytes() == (FAULTS / "c2-at-end.wasm").read_bytes()


# ------------------------------------------------------------------ V-S7, the reserve, S4
def imports_txt() -> list[str]:
    text = (REPO / "crates" / "pyths_sre" / "imports.txt").read_text(encoding="utf-8")
    return sorted(ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#"))


def ucd_slices() -> dict[str, bytes]:
    """Each sub-table's first 32 bytes that are unique in the UCD blob (the manifest of `pyths_ucd/src/pin.rs`)."""
    blob = (REPO / "ucd" / "ucd-16.0.0.bin").read_bytes()
    pin = (REPO / "crates" / "pyths_ucd" / "src" / "pin.rs").read_text(encoding="utf-8")
    out = {}
    for name, off, n in re.findall(r'\("(\w+)", (\d+), (\d+), "[0-9a-f]{64}"\)', pin):
        off, n = int(off), int(n)
        out[name] = next(blob[i:i + 32] for i in range(off, off + n - 32) if blob.count(blob[i:i + 32]) == 1)
    return out


def v_s7(raw: bytes) -> list[str]:
    m = W.parse(raw)
    got = sorted(f"{a}.{b}" for a, b, k, _ in m.imports if k == "func")
    bad = [f"missing import {x}" for x in imports_txt() if x not in got]
    bad += [f"undeclared import {x}" for x in got if x not in imports_txt()]
    for name, s in ucd_slices().items():
        at = raw.find(s)
        if at >= 0:
            bad.append(f"{name} sub-table slice at offset {at}")
    return bad


def test_v_s7_the_link_is_by_import():
    assert v_s7(BLOB.read_bytes()) == []
    assert len(ucd_slices()) >= 3
    # the second module carries no table either; it imports a subset, because `dump` / `dis` never match
    raw = DEBUG_BLOB.read_bytes()
    assert not [x for x in v_s7(raw) if not x.startswith("missing import ")]


def test_c67_a_statically_linked_table_is_red():
    """CONTROL C-67 (M-4 on what the gate reads): a blob that carries the UCD tables and imports none of them (the UCD blob
    itself is that module) -> V-S7 (1) names the first missing import, sorted (`pyths_ucd.ucd_casefix`: the spec's
    `lower_first` predates TO-1's landed names), and (2) names a sub-table with its offset."""
    bad = v_s7(UCD.read_bytes())
    assert bad[0] == "missing import pyths_ucd.ucd_casefix", bad[:3]
    assert any(re.fullmatch(r"\w+ sub-table slice at offset \d+", b) for b in bad), bad[-3:]


@pytest.mark.parametrize("path,unit", [(BLOB, 0), (DEBUG_BLOB, 1)], ids=["sre", "sre_debug"])
def test_the_blob_is_s4_clean_and_not_hollow(path, unit):
    raw = path.read_bytes()
    assert W.feature_scan(raw) == []
    m = W.parse(raw)
    u = B.load_recipe()["detached_units"][unit]
    assert sum(len(b.code) for b in m.bodies) >= u["min_code_bytes"], "a hollow link (the null-provenance class)"
    assert [g["mutable"] for g in m.globals] == [True], "only the stack global (INV-ARENA)"


def test_no_data_section_but_rodata_on_the_linked_module(rebuilt):
    """INV-ARENA item 2, read where the names are: `wasm-opt` drops them, and `check_final` binds the two modules' data."""
    for unit in ("sre", "sre_debug"):
        m = W.parse((rebuilt / unit / f"{unit}.prestrip.wasm").read_bytes())
        assert m.data and not [s for s in m.data if s.name != ".rodata"], "no .data / .bss (INV-ARENA item 2)"


def test_c_hollow_link_floor_is_red(tmp_path):
    """CONTROL (the hollow link): the unit's `min_code_bytes` floor refuses a module with the engine optimised away, on
    the linked module and on the optimized one, and the pinned module clears it."""
    u = dict(B.load_recipe()["detached_units"][0])
    tiny = bytes.fromhex("0061736d01000000")
    with pytest.raises(SystemExit, match="the link is hollow"):
        B.measure(u, tiny)
    with pytest.raises(SystemExit, match="the link is hollow"):
        B.check_final(u, tiny, BLOB.read_bytes())
    assert sum(len(b.code) for b in W.parse(BLOB.read_bytes()).bodies) >= u["min_code_bytes"]


def test_check_final_refuses_a_module_the_optimizer_changed():
    """CONTROL: the ledger is read from the linked module, so `check_final` is what binds it to the bytes that ship: other
    data is RED."""
    u = B.load_recipe()["detached_units"][0]
    raw = BLOB.read_bytes()
    B.check_final(u, raw, raw)
    seg = next(s.data for s in W.parse(raw).data if len(s.data) > 64)
    with pytest.raises(SystemExit, match="changed the data segments"):
        B.check_final(u, raw, raw.replace(seg, bytes([seg[0] ^ 1]) + seg[1:]))


UNITS = [("sre", BLOB_DIR, "sre_compile"), ("sre_debug", DEBUG_DIR, "sre_dump")]


@pytest.mark.parametrize("unit,directory,entry", UNITS, ids=["sre", "sre_debug"])
def test_stack_reserve_is_read_from_the_linked_module(rebuilt, unit, directory, entry):
    """requirements 4.2.5: `SRE_MAX_DEPTH x C_max + M`, recomputed from the linked module of the same build (the pre-strip
    artifact V-S5 proves is the pinned link), equals the record; the guard covers one level and everything below it; and a
    cycle's cost really is the frames of the cycle (`wasmscan`'s control below)."""
    rec = json.loads((directory / "reserve.json").read_text(encoding="utf-8"))
    m = W.parse((rebuilt / unit / f"{unit}.prestrip.wasm").read_bytes())
    r = W.recursive_reserve(m, m.export_func(entry), 300)
    assert (r["C_max"], r["M"], r["tail"]) == (rec["C_max"], rec["M"], rec["tail"])
    assert rec["reserve"] == 300 * rec["C_max"] + rec["M"] and rec["stack_top"] >= rec["reserve"]
    src = (REPO / "crates" / "pyths_sre" / "src" / "alloc.rs").read_text(encoding="utf-8")
    guard = int(re.search(r"STACK_GUARD: usize = (\d+)", src).group(1))
    # a guard above the margin refuses the depth the contract admits (the blob answered RecursionError at level 300,
    # which only V-E6 could see: native builds have no guard)
    assert rec["C_max"] <= rec["tail"] <= guard <= B.load_recipe()["stack_margin"], (rec["tail"], guard)
    with pytest.raises(W.WasmError, match="call cycle"):
        W.max_need(m, m.export_func(entry))


DEPTH_FAMILIES = [("(?:", ")"), ("(?<=", ")"), ("(?:", ")*"), ("(a)(?(1)", ")"), ("(", ")")]


def _stack_used(module: str, op: str, pattern: str, top: int) -> tuple[int, int]:
    line = "\t".join(["stack", module, str(top), X.request(op, aux=[ord(c) for c in pattern])])
    got = blob_answers([line])[0].split("\t")
    assert got[0] == "OK", got
    return int(got[1]), int(got[2], 16)


def _nest(fam: tuple[str, str], n: int) -> str:
    return fam[0] * n + "a" + fam[1] * n


@pytest.mark.parametrize("family", DEPTH_FAMILIES, ids=lambda f: f[0])
@pytest.mark.parametrize("module,op,directory", [("sre", "compile", BLOB_DIR), ("debug", "dump", DEBUG_DIR)],
                         ids=["sre", "sre_debug"])
def test_the_reserve_bounds_the_optimized_bytes_at_300_levels(family, module, op, directory):
    """SPOT S-DEPTH on the modules that ship: 300 levels of each family are legal (CPython's limit is higher, so the depth
    contract is unchanged), the memory shows how deep the frames really went, and that is within the reserve read from
    the linked module; 301 levels are `RecursionError`. CONTROL: the measurement exceeds a bound of half of `C_max`, so the
    check can fail, and it grows with the nesting, so the fill saw the recursion."""
    rec = json.loads((directory / "reserve.json").read_text(encoding="utf-8"))
    used, status = _stack_used(module, op, _nest(family, 300), rec["stack_top"])
    assert status == X.STATUS_OK and 0 < used <= rec["reserve"], (used, rec["reserve"])
    assert _stack_used(module, op, _nest(family, 301), rec["stack_top"])[1] == 6, "RecursionError at level 301"
    assert used > 300 * (rec["C_max"] // 2) + rec["M"], "the bound does not discriminate at half of C_max"
    assert used > 100 * _stack_used(module, op, _nest(family, 1), rec["stack_top"])[0] / 10, "the fill saw no recursion"
