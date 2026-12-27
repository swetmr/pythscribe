"""The R2 differential driver (spec 25-09-26-lib-regex, validation V-E3 / V-E4 / V-E6): CPython answers on one side, the
ONE engine ABI (`pyths_sre::abi`: an `InRec` in, an `OutRec` of words out) on the other.

There is ONE request format, ONE `OutRec` decoder and ONE materialiser (all here). Two thin runners execute a request
file: `sre_diff --file` (native) and `_sre_blob_run.mjs` (the pinned blob under node). So V-E6 compares the two answers
byte for byte, and a host-side bug cannot hide in a second decoder.

Every child runs under `tests/conformance/spawn.run_capped` (1 GiB Job Object, a timeout that is a FAILURE, no orphan);
batches are at most MAX_BATCH cases.
"""
from __future__ import annotations

import json

import _re_sre_diff as D

O = D.O
MAX_BATCH = D.MAX_BATCH
STATUS_OK, STATUS_NO_MATCH = 0, 1
KIND = {2: "PatternError", 3: "IndexError", 4: "TypeError", 5: "OverflowError", 6: "RecursionError", 7: "MemoryError",
        8: "NotImplementedError", 9: "ValueError"}
P_SPAN, P_NONE, P_LIT, P_TUPLE = 1, 2, 3, 4
T_LIT, T_GROUP = 0, 1
MODE_MATCH, MODE_SEARCH, MODE_FULLMATCH = 0, 1, 2

# ------------------------------------------------------------------ the CPython side
CPYTHON_SIDE = r'''
import json, re, sys
from re import _compiler as C, _parser as P

def err(e):
    d = {"kind": type(e).__name__, "msg": str(e), "pos": None, "lineno": None, "colno": None}
    if isinstance(e, re.error):
        d["msg"], d["pos"], d["lineno"], d["colno"] = e.msg, e.pos, e.lineno, e.colno
    return {"err": d}

def m(x):
    if x is None:
        return None
    return [[list(r) for r in x.regs], -1 if x.lastindex is None else x.lastindex]

def one(c):
    op, s, pos, endpos = c["op"], c["subject"], c.get("pos", 0), c.get("endpos", 2**31 - 1)
    try:
        p = re.compile(c["pattern"], c["flags"])
        if op in ("match", "fullmatch", "search"):
            return {"ok": m(getattr(p, op)(s, pos, endpos))}
        if op == "findall":
            return {"ok": [list(x) if isinstance(x, tuple) else x for x in p.findall(s, pos, endpos)]}
        if op == "finditer":
            return {"ok": [m(x) for x in p.finditer(s, pos, endpos)]}
        if op == "scanmatch":
            sc, out = p.scanner(s, pos, endpos), []
            while True:
                x = sc.match()
                out.append(m(x))
                if x is None:
                    return {"ok": out}
        if op == "split":
            return {"ok": p.split(s, c.get("count", 0))}
        if op == "sub":
            return {"ok": list(p.subn(c["tpl"], s, c.get("count", 0)))}
        return {"harness": "unknown op " + repr(op)}
    except RecursionError as e:
        return {"err": {"kind": "RecursionError", "msg": str(e), "pos": None, "lineno": None, "colno": None}}
    except Exception as e:
        return err(e)

def own_code(c):
    with open(__import__("os").devnull, "w") as null:
        out, sys.stdout = sys.stdout, null
        try:
            p = P.parse(c["pattern"], c["flags"])
            code = C._code(p, c["flags"])
        except Exception:
            return None
        finally:
            sys.stdout = out
    return {"code": [int(x) for x in code], "groups": p.state.groups - 1}

cases = json.loads(open(sys.argv[-1], encoding="utf-8").read())
print(json.dumps([dict(one(c), own=own_code(c)) for c in cases], ensure_ascii=True))
'''


def run_cpython(cases: list[dict]) -> list[dict]:
    rc, out, err = D.capped([*O.oracle("3.14"), "-c", CPYTHON_SIDE], json.dumps(cases, ensure_ascii=True))
    if rc != 0:
        raise RuntimeError(f"CPython side failed (rc {rc}): {err[-2000:]}")
    res = json.loads(out.splitlines()[-1])
    if len(res) != len(cases):
        raise RuntimeError(f"CPython side answered {len(res)} of {len(cases)} cases")
    return res


# ------------------------------------------------------------------ requests
def request(op: str, code=(), subject="", width=4, pos=0, endpos=2**31 - 1, start=0, ma=0, mode=0, count=0, aux=(),
            flags=0) -> str:
    subj = subject if isinstance(subject, str) and subject[:2] in ("R:", "F:") else D._hex(subject)
    return "\t".join(["x", op, ",".join(map(str, code)), subj, str(width), str(pos), str(endpos), str(start), str(ma),
                      str(mode), str(count), ",".join(map(str, aux)), str(flags)])


def width_of(s: str) -> int:
    return 1 if all(ord(c) < 256 for c in s) else 4


def words(line: str) -> list[int]:
    if not line.startswith("OK\t"):
        raise RuntimeError(f"runner refused a request: {line[:300]}")
    out = []
    for w in line[3:].split(" "):
        v = int(w, 16)
        out.append(v - (1 << 32) if v >= (1 << 31) else v)
    return out


def runner_native(faults: tuple[str, ...] = ()):
    exe = str(D.sre_diff_bin(faults))

    def run(lines: list[str], timeout: int = D.CHILD_TIMEOUT) -> list[str]:
        rc, out, err = D.capped([exe, "--file"], "\n".join(lines) + "\n", timeout=timeout)
        if rc != 0:
            raise RuntimeError(f"sre_diff exited {rc}: {err[-2000:]}")
        got = [ln for ln in out.splitlines() if ln]
        if len(got) != len(lines):
            raise RuntimeError(f"sre_diff answered {len(got)} of {len(lines)} lines")
        return got

    return run


def templates(run=None) -> dict[int, str]:
    run = run or runner_native()
    line = run(["templates"])[0]
    assert line.startswith("OK\t"), line
    return {int(i): bytes.fromhex(h).decode("utf-8") for i, h in (x.split("=") for x in line[3:].split(";"))}


# ------------------------------------------------------------------ decoding one OutRec
def decode_error(w: list[int], text: str, tmpl: dict[int, str]) -> dict:
    args = []
    for k in range(w[6]):
        tag, a, b = w[7 + 3 * k:10 + 3 * k]
        args.append({0: f"S:{a}:{b}", 1: f"D:{a}:{b}", 2: f"I:{(b << 32) | (a & 0xFFFFFFFF)}"}[tag])
    opt = lambda v: None if v == -1 else v  # noqa: E731
    return {"err": {"kind": KIND[w[0]], "msg": D.format_msg(tmpl[w[2]], args, text), "pos": opt(w[3]),
                    "lineno": opt(w[4]), "colno": opt(w[5])}}


def decode_match(w: list[int]):
    regs = w[5:]
    return [[[regs[i], regs[i + 1]] for i in range(0, len(regs), 2)], w[2]]


def program(prog: list[int], s: str, tpl: list[int]) -> list:
    """The span program, materialised (the consumer never decides which spans appear)."""
    out, i = [], 0

    def item():
        nonlocal i
        t = prog[i]
        if t == P_SPAN:
            i += 3
            return s[prog[i - 2]:prog[i - 1]]
        if t == P_NONE:
            i += 1
            return None
        if t == P_LIT:
            i += 3
            return "".join(chr(c) for c in tpl[prog[i - 2]:prog[i - 2] + prog[i - 1]])
        if t == P_TUPLE:
            n = prog[i + 1]
            i += 2
            return [item() for _ in range(n)]
        raise AssertionError(f"bad span program tag {t} at {i}")

    while i < len(prog):
        out.append(item())
    return out


def decode(op: str, line: str, case: dict, tpl: list[int], tmpl: dict[int, str]):
    """One runner answer -> CPython's normal form ({"ok": ...} / {"err": ...})."""
    s = case["subject"]
    if op in ("finditer", "scanmatch"):
        res = []
        for rec in line[3:].split(";"):
            w = words("OK\t" + rec)
            if w[0] == STATUS_OK:
                res.append(decode_match(w))
            elif w[0] == STATUS_NO_MATCH:
                if op == "scanmatch":
                    res.append(None)
            else:
                return decode_error(w, case["pattern"], tmpl)
        return {"ok": res}
    w = words(line)
    if w[0] > STATUS_NO_MATCH:
        return decode_error(w, case.get("tpl", "") if w[0] == 2 and op == "template" else case["pattern"], tmpl)
    if op in ("match", "fullmatch", "search"):
        return {"ok": None if w[0] == STATUS_NO_MATCH else decode_match(w)}
    if op == "findall":
        assert w[2] == sum(1 for _ in program(w[3:], s, tpl)), "findall's item count"
        return {"ok": program(w[3:], s, tpl)}
    if op == "split":
        return {"ok": program(w[3:], s, tpl)}
    if op == "sub":
        n = (w[3] << 32) | (w[2] & 0xFFFFFFFF)
        return {"ok": ["".join(program(w[4:], s, tpl)), n]}
    raise AssertionError(op)


def clamp(v: int, n: int) -> int:
    return max(0, min(v, n))


def op_request(c: dict, code, groups: int, tpl, width: int) -> str:
    s, op = c["subject"], c["op"]
    pos, endpos = clamp(c.get("pos", 0), len(s)), clamp(c.get("endpos", 2**31 - 1), len(s))
    common = dict(code=code, subject=s, width=width, pos=pos, endpos=endpos, flags=groups)
    if op in ("match", "fullmatch", "search", "findall"):
        return request(op, **common)
    if op == "finditer":
        return request("steps", **common, start=pos, mode=MODE_SEARCH)
    if op == "scanmatch":
        return request("steps", **common, start=pos, mode=MODE_MATCH)
    if op == "split":
        return request("split", **common, count=c.get("count", 0))
    return request("sub", **common, count=c.get("count", 0), aux=tpl)


def compile_words(w: list[int]) -> tuple[list[int], int]:
    return [x & 0xFFFFFFFF for x in w[7:7 + w[4]]], w[2]


def _compile_all(cases, run):
    lines = [request("compile", aux=[ord(c) for c in x["pattern"]], flags=x["flags"]) for x in cases]
    return [words(ln) for ln in run(lines)]


def _template_all(cases, compiled, run):
    """`sre_template` for the sub cases whose pattern compiled."""
    lines, where = [], []
    for k, (c, w) in enumerate(zip(cases, compiled)):
        if c["op"] != "sub" or w[0] != STATUS_OK:
            continue
        names, at = [], 7 + w[4]
        for _ in range(w[6]):
            gid, n = w[at], w[at + 1]
            names += [n, gid, *w[at + 2:at + 2 + n]]
            at += 2 + n
        aux = [len(c["tpl"]), *[ord(x) for x in c["tpl"]], w[6], *names]
        lines.append(request("template", aux=aux, flags=w[2]))
        where.append(k)
    out = {}
    for k, ln in zip(where, run(lines) if lines else []):
        out[k] = ln
    return out


def run_engine(cases: list[dict], run, tmpl, own: list | None = None, widths=(None,)) -> list[list[dict]]:
    """The engine's answers, one list per width in `widths` (`None` = the subject's natural width). `own` (V-E3): feed
    CPython's own code array and group count, so a matcher defect is separated from a compiler defect."""
    compiled = _compile_all(cases, run)
    tpls = _template_all(cases, compiled, run)
    results = []
    for width in widths:
        lines, slots, fixed = [], [], {}
        for k, c in enumerate(cases):
            w = compiled[k]
            if w[0] != STATUS_OK:
                fixed[k] = decode_error(w, c["pattern"], tmpl)
                continue
            tpl = []
            if c["op"] == "sub":
                t = words(tpls[k])
                if t[0] != STATUS_OK:
                    fixed[k] = decode_error(t, c["tpl"], tmpl)
                    continue
                tpl = t[2:]
            code, groups = compile_words(w)
            if own is not None:
                code, groups = own[k]["code"], own[k]["groups"]
            lines.append(op_request(c, code, groups, tpl, width or width_of(c["subject"])))
            slots.append((k, tpl))
        answers = run(lines) if lines else []
        res = [None] * len(cases)
        for k, v in fixed.items():
            res[k] = v
        for (k, tpl), ln in zip(slots, answers):
            res[k] = decode(cases[k]["op"], ln, cases[k], tpl, tmpl)
        results.append(res)
    return results


def mismatch(c: dict, cp: dict, rs: dict) -> str | None:
    a = {k: v for k, v in cp.items() if k != "own"}
    if D.refused_named_escape(c, rs) or D.documented_depth_divergence(c, a, rs):
        return None
    return None if a == rs else f"{c!r}: cpython {a!r} != rust {rs!r}"


def diff(cases: list[dict], faults: tuple[str, ...] = (), own_code: bool = False) -> list[str]:
    """V-E3 (`own_code`) / V-E4: both sides over `cases`; every Latin-1 subject is run at both widths."""
    run, bad = runner_native(faults), []
    tmpl = templates(run)
    for i in range(0, len(cases), MAX_BATCH):
        batch = cases[i:i + MAX_BATCH]
        cp = run_cpython(batch)
        own = None
        if own_code:
            keep = [k for k, r in enumerate(cp) if r.get("own")]
            batch, cp = [batch[k] for k in keep], [cp[k] for k in keep]
            own = [r["own"] for r in cp]
        natural = run_engine(batch, run, tmpl, own)[0]
        wide = run_engine(batch, run, tmpl, own, widths=(4,))[0]
        for c, a, n, w in zip(batch, cp, natural, wide):
            m = mismatch(c, a, n)
            if m:
                bad.append(m)
            elif n != w:
                bad.append(f"{c!r}: the u8 and u32 monomorphisations disagree: {n!r} != {w!r}")
    return bad


def one(pattern: str, subject: str, op: str = "search", flags: int = 0, faults: tuple[str, ...] = (), **kw) -> dict:
    """One case through the engine (a control's value arm)."""
    run = runner_native(faults)
    c = {"pattern": pattern, "subject": subject, "op": op, "flags": flags, **kw}
    return run_engine([c], run, templates(run))[0][0]


def case(pattern: str, subject: str, op: str = "search", flags: int = 0, **kw) -> dict:
    return {"pattern": pattern, "subject": subject, "op": op, "flags": flags, **kw}
