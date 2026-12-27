"""V-J0 -- the gated path-J runner (spec 25-09-26-lib-regex, plan R0.1; hardened from evidence/regex_diff.py, r1 S4/N2).

ONE generated program (`cases.ps`, valid Python AND PythScribe) runs every case inside try/except and prints one
normalised line per case id; the same file runs under the pinned CPython 3.14.7 (`_oracle.oracle("3.14")`, the
REQUIRED oracle) and under `pyths run` (the shipped path: codegen + the embedded runtime, `materialize_runtime_package`).
Lines are compared per id.

* Every string is encoded with `ascii()` (INJECTIVE; r1's `\\u` + variable-length hex was not: `'\\r1'` and `'\\xd1'`
  collided, control C-14). The encoder source is ONE string (`ENCODER_SRC`) injected into the program and exec'd by
  the harness, so the echo self-check compares the shipped encoding against a HARNESS-COMPUTED expected string.
* `Match` outcomes carry span, group 0, groups, groupdict, `regs`, `lastindex`, `lastgroup`; exceptions carry the type
  and message and, for `re.error`, `msg` / `pos` / `lineno` / `colno`.
* Fail closed: a missing `DONE`, a crash, a timeout (60 s) or a case-count mismatch is a harness FAILURE, never a pass.
* Rows: `op` rows (the census shape: op, pattern, flag letters, subject, extra) and `expr` rows (setup lines + an
  expression, as a function per row). A compile refusal of an `expr` row is isolated (each row compiled alone) and
  becomes that row's outcome `("compile", <first error line>)`, so one refused row cannot hide the others.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "tests" / "pythscribe" / "unicode"))
import _oracle as O  # noqa: E402

if str(REPO / "tests" / "conformance") not in sys.path:
    sys.path.insert(0, str(REPO / "tests" / "conformance"))
import spawn  # noqa: E402  (tests/conformance/spawn.py: the ONE capped spawner)

CHILD_TIMEOUT = 60
MAX_CASES = 2000

ENCODER_SRC = "def enc(s):\n    return ascii(s)\n"
# CONTROL C-14's mutant: r1's encoder (`\\u` + variable-length hex), NOT injective
ENCODER_SRC_MUTANT = '''def enc(s):
    out = []
    for ch in s:
        o = ord(ch)
        if 32 <= o < 127 and ch != "\\\\":
            out.append(ch)
        else:
            out.append("\\\\u" + hex(o)[2:])
    return "".join(out)
'''
ECHO_PAIR = ("\r1", "\xd1")

PROLOGUE = r'''import re


def norm(v):
    if v is None:
        return "N"
    if isinstance(v, bool):
        return "b:" + str(v)
    if isinstance(v, str):
        return "s:" + enc(v)
    if isinstance(v, int):
        return "i:" + str(v)
    if isinstance(v, tuple):
        return "T(" + ",".join([norm(x) for x in v]) + ")"
    if isinstance(v, list):
        return "L(" + ",".join([norm(x) for x in v]) + ")"
    if isinstance(v, dict):
        return "D(" + ",".join([enc(k) + "=" + norm(v[k]) for k in sorted(v.keys())]) + ")"
    if hasattr(v, "keys") and not hasattr(v, "span"):
        return norm(dict(v))
    if hasattr(v, "span"):
        # a Match: span, group 0, groups, groupdict, regs, lastindex, lastgroup (a missing attribute renders as `?`,
        # a measured divergence of today's shim, not a harness crash); on the shipped side only the attributes the
        # inclusion table admits are read (`@@MATTRS@@`, filled by `emit_program`): a refused one is a LOUD refusal,
        # `getattr` with a default included, so it renders `?` as an absent one did (RCA_sweep18 A38)
        return "M(" + norm(v.span()) + norm(v.group(0)) + norm(v.groups()) + norm(v.groupdict()) + mattr(v, "regs") + mattr(v, "lastindex") + mattr(v, "lastgroup") + ")"
    return "R:" + enc(repr(v))


def exc(e):
    s = "EXC:" + type(e).__name__ + ":" + enc(str(e))
    if type(e).__name__ in ("PatternError", "error") and hasattr(e, "pos"):
        s += ":" + enc(getattr(e, "msg", "?")) + ":" + str(e.pos) + ":" + str(getattr(e, "lineno", "?")) + ":" + str(getattr(e, "colno", "?"))
    return s


# the flag constants are read dynamically, and on the shipped side only those the inclusion table admits (`@@FLAGS@@`,
# filled by `emit_program`): a name outside `admission/inclusion.json` A["re"] is a LOUD refusal at run time, `getattr`
# with a default included (LINC), which would take the whole program down; such a flag is None there, as an absent one
# was, and a row that needs it scores `EXC:AttributeError` (RCA_sweep18 A12)
FLAGS = {@@FLAGS@@}
MATTRS = {@@MATTRS@@}


def mattr(v, name):
    if not MATTRS[name]:
        return norm("?")
    return norm(getattr(v, name, "?"))


def flagval(name):
    f = 0
    for ch in name:
        v = FLAGS[ch]
        if v is None:
            raise AttributeError("module re has no attribute " + ch)
        f = f | v
    return f


def rcall(m):
    return "<" + m.group(0) + ">"


def rbad(m):
    return 5


def run(op, pat, fname, subj, extra):
    fl = flagval(fname)
    if op == "search":
        return re.search(pat, subj, fl)
    if op == "match":
        return re.match(pat, subj, fl)
    if op == "fullmatch":
        return re.fullmatch(pat, subj, fl)
    if op == "findall":
        return re.findall(pat, subj, fl)
    if op == "finditer":
        return [m for m in re.finditer(pat, subj, fl)]
    if op == "split":
        return re.split(pat, subj, extra, fl)
    if op == "sub":
        return re.sub(pat, extra[0], subj, extra[1], fl)
    if op == "subn":
        return re.subn(pat, extra[0], subj, extra[1], fl)
    if op == "subf":
        return re.sub(pat, rcall, subj, extra, fl)
    if op == "subf_bad":
        return re.sub(pat, rbad, subj, extra, fl)
    if op == "prepr":
        return repr(re.compile(pat, fl))
    if op == "flagrepr":
        return repr(fl)
    if op == "compile":
        return re.compile(pat, fl).pattern
    if op == "attrs":
        m = re.search(pat, subj, fl)
        if m is None:
            return None
        spans = [m.span(i) for i in range(len(m.groups()) + 1)]
        return [m.lastindex, m.lastgroup, spans]
    if op == "groups_default":
        return re.search(pat, subj, fl).groups(extra)
    if op == "groupdict_default":
        return re.search(pat, subj, fl).groupdict(extra)
    if op == "getitem":
        return re.search(pat, subj, fl)[extra]
    if op == "expand":
        return re.search(pat, subj, fl).expand(extra)
    if op == "group_multi":
        return re.search(pat, subj, fl).group(extra[0], extra[1], extra[2])
    if op == "group_bad":
        return re.search(pat, subj, fl).group(extra)
    if op == "mstr":
        m = re.search(pat, subj, fl)
        return [m.string, m.pos, m.endpos, m.re.pattern, m.start(), m.end()]
    if op == "span_named":
        m = re.search(pat, subj, fl)
        return [m.span(extra), m.start(extra), m.end(extra)]
    if op == "escape":
        return re.escape(subj)
    if op == "psearch_pos":
        return re.compile(pat, fl).search(subj, extra)
    if op == "pmatch_pos":
        return re.compile(pat, fl).match(subj, extra)
    if op == "pfullmatch_endpos":
        return re.compile(pat, fl).fullmatch(subj, 0, extra)
    if op == "pgroups":
        p = re.compile(pat, fl)
        return [p.groups, p.groupindex]
    if op == "pflags":
        return re.compile(pat, fl).flags & 2
    if op == "kw_sub":
        return re.sub(pat, extra[0], subj, count=extra[1])
    if op == "kw_split":
        return re.split(pat, subj, maxsplit=extra)
    if op == "kw_search":
        return re.search(pat, subj, flags=fl)
    if op == "kw_findall":
        return re.findall(pat, subj, flags=fl)
    if op == "hasattr":
        return hasattr(re, subj)
    if op == "echo":
        return [pat, subj]
    return "BADOP"


'''

EPILOGUE = r'''
for c in OPS:
    try:
        r = norm(run(c[1], c[2], c[3], c[4], c[5]))
    except Exception as e:
        r = exc(e)
    print(c[0] + "|" + r)
for c in EXPRS:
    try:
        r = norm(c[1]())
    except Exception as e:
        r = exc(e)
    print(c[0] + "|" + r)
print("DONE")
'''


def lit(v):
    if v is None:
        return "None"
    if isinstance(v, bool):
        return "True" if v else "False"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return ascii(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(lit(x) for x in v) + "]"
    raise TypeError(v)


FLAG_NAMES = ("I", "M", "S", "A", "X", "U", "L")


def shipped_flag_names(table: dict | None = None) -> tuple[str, ...]:
    """The flag names the shipped side may probe: those `A["re"]` of the inclusion table admits (THE table the compiler
    and runtime are generated from, `admission/inclusion.json`); every other one is refused at run time."""
    if table is None:
        table = json.loads((REPO / "admission" / "inclusion.json").read_text(encoding="utf-8"))
    admitted = set(table["A"]["re"])
    return tuple(n for n in FLAG_NAMES if n in admitted)


MATCH_ATTRS = ("regs", "lastindex", "lastgroup")


def shipped_match_attrs(table: dict | None = None) -> tuple[str, ...]:
    """The Match attributes `norm` may read on the shipped side: those `T["re.Match"]` of the inclusion table admits
    (RCA_sweep18 A38, the same rule as `shipped_flag_names`); every other one is refused at run time."""
    if table is None:
        table = json.loads((REPO / "admission" / "inclusion.json").read_text(encoding="utf-8"))
    admitted = set(table["T"].get("re.Match", ()))
    return tuple(n for n in MATCH_ATTRS if n in admitted)


def mattrs_src(attrs: tuple[str, ...]) -> str:
    return ", ".join(f'"{n}": ' + ("True" if n in attrs else "False") for n in MATCH_ATTRS)


def flags_src(probe: tuple[str, ...]) -> str:
    return ", ".join(f'"{n}": ' + (f'getattr(re, "{n}", None)' if n in probe else "None") for n in FLAG_NAMES)


def emit_program(rows: list[dict], encoder_src: str = ENCODER_SRC, probe: tuple[str, ...] | None = None,
                 attrs: tuple[str, ...] | None = None) -> str:
    """rows: {"id", "op": (op, pat, fl, subj, extra)} or {"id", "expr", "setup": [...]} (ascii-only source).
    `probe`: the flag names the program reads (default: all, CPython's side; the shipped side passes
    `shipped_flag_names()`). `attrs`: the Match attributes `norm` reads (default: all; the shipped side passes
    `shipped_match_attrs()`)."""
    prologue = PROLOGUE.replace("@@FLAGS@@", flags_src(FLAG_NAMES if probe is None else probe))
    prologue = prologue.replace("@@MATTRS@@", mattrs_src(MATCH_ATTRS if attrs is None else attrs))
    parts = [prologue, encoder_src, "\n"]
    exprs = []
    ops = []
    for i, r in enumerate(rows):
        if "op" in r:
            op, pat, fl, subj, extra = r["op"]
            ops.append(f"    [{lit(r['id'])}, {lit(op)}, {lit(pat)}, {lit(fl)}, {lit(subj)}, {lit(extra)}],")
        else:
            # non-ASCII inside an expr row's string literals becomes `\xhh` / `\uhhhh` escapes (both lexers agree)
            asc = lambda s: s.encode("ascii", "backslashreplace").decode("ascii")  # noqa: E731
            body = "".join(f"    {asc(ln)}\n" for ln in r.get("setup", ())) + f"    return {asc(r['expr'])}\n"
            parts.append(f"def _r{i}():\n{body}\n")
            exprs.append(f"    [{lit(r['id'])}, _r{i}],")
    parts.append("OPS = [\n" + "\n".join(ops) + "\n]\n")
    parts.append("EXPRS = [\n" + "\n".join(exprs) + "\n]\n")
    parts.append(EPILOGUE)
    src = "".join(parts)
    src.encode("ascii")  # both lexers must read identical strings
    return src


def parse_out(text: str):
    res, done = {}, False
    for line in text.splitlines():
        if line == "DONE":
            done = True
        elif "|" in line:
            k, v = line.split("|", 1)
            res[k] = v
    return res, done


class HarnessFailure(RuntimeError):
    pass


def _child(cmd, cwd):
    """Every child (the CPython oracle, `pyths run` -> node) under the repo's ONE capped spawner
    (tests/conformance/spawn.py: 1 GiB per process, bounded output, the timeout, no orphan)."""
    rc, out, err = spawn.run_capped(cmd, cwd=str(cwd), timeout=CHILD_TIMEOUT,
                                    env=os.environ | {"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTHS_NO_CACHE": "1"},
                                    oracle=True)
    if rc == spawn.TIMEOUT_RC:
        raise HarnessFailure(f"timed out after {CHILD_TIMEOUT}s: {cmd[:2]}")
    if rc == spawn.RESOURCE_RC:
        raise HarnessFailure(f"exceeded the {spawn.MEM_LIMIT >> 20} MiB memory cap: {cmd[:2]}")
    return rc, out, err


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _first_error_line(text: str) -> str:
    lines = [_ANSI.sub("", ln).strip() for ln in text.splitlines()]
    return next((ln for ln in lines if ln.startswith("error:")), next((ln for ln in lines if ln), ""))


def run_rows(rows: list[dict], encoder_src: str = ENCODER_SRC):
    """{"cpython": {id: outcome}, "pyths": {id: outcome}} over `rows` (<= MAX_CASES), fail-closed."""
    if len(rows) > MAX_CASES:
        raise HarnessFailure(f"{len(rows)} rows > {MAX_CASES}")
    ids = [r["id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise HarnessFailure("duplicate row ids")
    cp_cmd = O.oracle("3.14")
    pyths = O.pyths_bin()
    work = Path(tempfile.mkdtemp(prefix="pyths_regex_j_"))
    try:
        prog = work / "cases.ps"
        prog.write_text(emit_program(rows, encoder_src), encoding="ascii", newline="\n")
        rc, out, err = _child([*cp_cmd, "-W", "ignore", str(prog)], work)
        cp, cp_done = parse_out(out)
        if rc != 0 or not cp_done or len(cp) != len(rows):
            raise HarnessFailure(f"CPython side: rc={rc} done={cp_done} rows={len(cp)}/{len(rows)}: {err[-1500:]}")
        shipped = shipped_flag_names()
        sattrs = shipped_match_attrs()
        sprog = work / "cases_shipped.ps"
        sprog.write_text(emit_program(rows, encoder_src, shipped, sattrs), encoding="ascii", newline="\n")
        rc, out, err = _child([pyths, "--quiet", "run", str(sprog)], work)
        ps, ps_done = parse_out(out)
        if rc != 0 or not ps_done or len(ps) != len(rows):
            # a LINC run-time refusal of ONE row (a row whose subject is a refused name, e.g. `m.lastindex`) is LOUD
            # and uncatchable in the program, so it ends the batch: peel it off and run the rest (RCA_sweep18 A38)
            if rc != 0 and LINC_REFUSAL.search(err) and not COMPILE_ERROR.search(err):
                ps = _peel_refusals(rows, ps, work, pyths, encoder_src, shipped, sattrs)
            # a compile refusal of ONE expr row must not hide the others: isolate (the unicode harness's rule)
            elif any("expr" in r for r in rows) and (("error:" in err) or not ps):
                ps = _isolate(rows, work, pyths, encoder_src, shipped, sattrs)
                if len(ps) != len(rows):
                    raise HarnessFailure(f"pyths side after isolation: rows={len(ps)}/{len(rows)}")
            else:
                raise HarnessFailure(f"pyths side: rc={rc} done={ps_done} rows={len(ps)}/{len(rows)}: {err[-1500:]}")
        return {"cpython": cp, "pyths": ps}
    finally:
        import shutil
        shutil.rmtree(work, ignore_errors=True)


LINC_REFUSAL = re.compile(r"PythscribeRefused: (LINC:[A-Z]:[^:\s]+)")
COMPILE_ERROR = re.compile(r"(?m)^error:")  # the compiler's diagnostic line (a refused name's text may hold `error:`)


def _peel_refusals(rows, first, work, pyths, encoder_src, probe, attrs):
    """The shipped outcomes of `rows` when a LINC run-time refusal ends a batch (RCA_sweep18 A38). The program runs its
    op rows, then its expr rows, printing each as it goes: the rows printed are kept, the first row NOT printed is the
    one that died; it must die alone with a LINC refusal too (else HarnessFailure), and scores `REFUSED:<its key>`;
    the rows after it run again. `first`: what the full batch printed."""
    out = dict(first)
    pending = [r for r in rows if r["id"] not in out]
    for _ in range(len(rows) + 1):
        order = [r for r in pending if "op" in r] + [r for r in pending if "op" not in r]
        died = order[0]
        p = work / "peel_one.ps"
        p.write_text(emit_program([died], encoder_src, probe, attrs), encoding="ascii", newline="\n")
        rc, o, e = _child([pyths, "--quiet", "run", str(p)], work)
        m = LINC_REFUSAL.search(e)
        if rc == 0 or m is None or parse_out(o)[1]:
            raise HarnessFailure(f"pyths side: row {died['id']} ended the batch but alone it does not die on a LINC "
                                 f"refusal: rc={rc}: {e[-800:]}")
        out[died["id"]] = "REFUSED:" + m.group(1)
        pending = order[1:]
        if not pending:
            return out
        p = work / "peel_rest.ps"
        p.write_text(emit_program(pending, encoder_src, probe, attrs), encoding="ascii", newline="\n")
        rc, o, e = _child([pyths, "--quiet", "run", str(p)], work)
        res, done = parse_out(o)
        out.update(res)
        if rc == 0 and done and len(res) == len(pending):
            return out
        if not LINC_REFUSAL.search(e) or COMPILE_ERROR.search(e):
            raise HarnessFailure(f"pyths side (after peeling): rc={rc} done={done} rows={len(res)}/{len(pending)}: "
                                 f"{e[-1500:]}")
        pending = [r for r in pending if r["id"] not in res]
    raise HarnessFailure("pyths side: peeling did not converge")


def _isolate(rows, work, pyths, encoder_src, probe, attrs):
    """Compile each expr row alone; a refused one gets ("compile", first error line); the rest run as one program."""
    out = {}
    keep = []
    for i, r in enumerate(rows):
        if "op" in r:
            keep.append(r)
            continue
        p = work / f"row{i}.ps"
        p.write_text(emit_program([r], encoder_src, probe, attrs), encoding="ascii", newline="\n")
        rc, o, e = _child([pyths, "--quiet", "run", str(p)], work)
        res, done = parse_out(o)
        if rc == 0 and done and r["id"] in res:
            keep.append(r)
        elif (m := LINC_REFUSAL.search(e)) and not COMPILE_ERROR.search(e):
            out[r["id"]] = "REFUSED:" + m.group(1)  # it compiled, and died on a LINC run-time refusal (A38)
        else:
            out[r["id"]] = "COMPILE:" + ascii(_first_error_line(e or o))[:300]
    if keep:
        p = work / "kept.ps"
        p.write_text(emit_program(keep, encoder_src, probe, attrs), encoding="ascii", newline="\n")
        rc, o, e = _child([pyths, "--quiet", "run", str(p)], work)
        res, done = parse_out(o)
        if rc != 0 and LINC_REFUSAL.search(e) and not COMPILE_ERROR.search(e):
            res = _peel_refusals(keep, res, work, pyths, encoder_src, probe, attrs)  # (RCA_sweep18 A38)
        elif rc != 0 or not done or len(res) != len(keep):
            raise HarnessFailure(f"pyths side (kept rows): rc={rc} done={done} rows={len(res)}/{len(keep)}: {e[-1500:]}")
        out.update(res)
    return out


def harness_encoder(encoder_src: str = ENCODER_SRC):
    ns = {}
    exec(encoder_src, ns)
    return ns["enc"]


def echo_rows(strings) -> list[dict]:
    return [{"id": f"H-echo-{i}", "op": ("echo", s, "", "", None)} for i, s in enumerate(strings)]


def echo_self_check(strings, encoder_src: str = ENCODER_SRC, shipped: dict | None = None) -> None:
    """The echo cases against a HARNESS-COMPUTED expected string (not CPython against the shim), and the encoder's
    injectivity over the echo set (control C-14 names the colliding pair). `shipped` = the pyths outcomes, if run."""
    enc = harness_encoder(encoder_src)
    strings = list(strings)
    seen = {}
    for s in strings:
        e = enc(s)
        if e in seen and seen[e] != s:
            raise AssertionError(f"encoder is not injective: {ascii(seen[e])} and {ascii(s)} both encode as {e!r}")
        seen[e] = s
    if shipped is not None:
        for i, s in enumerate(strings):
            want = "L(s:" + enc(s) + ",s:" + enc("") + ")"
            got = shipped.get(f"H-echo-{i}")
            if got != want:
                raise AssertionError(f"echo {s!r}: shipped {got!r} != harness-computed {want!r}")
