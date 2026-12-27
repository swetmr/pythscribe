"""The R1 differential driver (spec 25-09-26-lib-regex, validation V-E1 / V-E2, plan R1c): CPython generates, the
Rust `sre_diff` binary answers, this module compares.

* The CPython side runs under the PINNED 3.14.7 (`_oracle.oracle("3.14")`), one child per batch, reading its cases
  as JSON on stdin: the dump of `re._parser.parse(p, f)` captured from STDOUT (never its return value, which is
  `None` on both sides -- control C-29), `re._compiler._code(p, f)`, `re._compiler.compile(p, f)`'s `groups` /
  `groupindex` / `flags`, `re._compiler.dis(code)`'s stdout, and `re._parser.parse_template`.
* The Rust side is `crates/pyths_sre`'s `sre_diff` (built here with `cargo build --release --features native`
  plus any `fault-<name>` features; `PYTHSCRIBE_SRE_DIFF` names a prebuilt plain binary), one process per batch,
  the line protocol of `src/bin/sre_diff.rs`.
* Children: <= 60 s each, <= 2,000 cases per batch; a timeout is a FAILURE of the test, never a pass.

Structured errors from the Rust side are formatted HERE with CPython's own `%r` (the ONE repr authority of this
consumer) and compared with CPython's `(kind, msg, pos, lineno, colno)`.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
UNICODE_TESTS = REPO / "tests" / "pythscribe" / "unicode"
if str(UNICODE_TESTS) not in sys.path:
    sys.path.insert(0, str(UNICODE_TESTS))
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))
import _oracle as O  # noqa: E402

if str(REPO / "tests" / "conformance") not in sys.path:
    sys.path.insert(0, str(REPO / "tests" / "conformance"))
import spawn  # noqa: E402  (tests/conformance/spawn.py: the ONE capped spawner)

CHILD_TIMEOUT = 60
MAX_BATCH = 2000
FLAG_I, FLAG_L, FLAG_M, FLAG_S, FLAG_U, FLAG_X, FLAG_DEBUG, FLAG_A = 2, 4, 8, 16, 32, 64, 128, 256

# ------------------------------------------------------------------ the CPython side
CPYTHON_SIDE = r'''
import contextlib, io, json, sys
import re
from re import _parser as P, _compiler as C

def err(e):
    d = {"kind": type(e).__name__, "msg": str(e), "pos": None, "lineno": None, "colno": None}
    if isinstance(e, re.error):
        d["msg"] = e.msg
        d["pos"], d["lineno"], d["colno"] = e.pos, e.lineno, e.colno
    return {"err": d}

def captured(fn):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn()
    return buf.getvalue()

class OffsetList(list):
    """`State.groupwidths` with `preset` already-closed groups in front (V-E1's MAXGROUPS boundary: the counter is
    driven through a test entry on both sides, never by a 10^9-group pattern)."""
    def __init__(self, preset):
        super().__init__([None])
        self.preset = preset
    def __len__(self):
        return list.__len__(self) + self.preset
    def _i(self, i):
        if i == 0:
            return 0
        if i <= self.preset:
            return None
        return i - self.preset
    def __getitem__(self, i):
        j = self._i(i)
        return (0, 0) if j is None else list.__getitem__(self, j)
    def __setitem__(self, i, v):
        j = self._i(i)
        if j is not None:
            list.__setitem__(self, j, v)

_orig_state_init = P.State.__init__

def preset_state(preset):
    def init(self):
        _orig_state_init(self)
        self.groupwidths = OffsetList(preset)
    P.State.__init__ = init if preset else _orig_state_init

def one(c):
    op, pat, flags = c["op"], c["pattern"], c["flags"]
    preset_state(c.get("preset", 0))
    try:
        if op == "parse":
            with contextlib.redirect_stdout(io.StringIO()):
                p = P.parse(pat, flags)            # a DEBUG flag dumps here; discarded
            return {"ok": captured(lambda: p.dump())}
        # `_compiler.compile`'s computations WITHOUT `_sre.compile` and its `indexgroup = [None] * p.state.groups`
        # (8 GB for the MAXGROUPS boundary preset -- the harness drives the boundary, never materialises it):
        # groups / groupindex / flags come from the parsed state exactly as `compile` derives them.
        if op == "code":
            with contextlib.redirect_stdout(io.StringIO()):
                p = P.parse(pat, flags)
                code = C._code(p, flags)
            return {"ok": {"code": [int(x) for x in code], "groups": p.state.groups - 1,
                           "groupindex": dict(p.state.groupdict), "flags": flags | p.state.flags,
                           "dis": captured(lambda: C.dis(code))}}
        if op == "template":
            with contextlib.redirect_stdout(io.StringIO()):
                p = P.parse(pat, flags)
                C._code(p, flags)
            class Comp:
                groups = p.state.groups - 1
                groupindex = dict(p.state.groupdict)
            items = P.parse_template(c["tpl"], Comp)
            return {"ok": [["L", x] if isinstance(x, str) else ["G", x] for x in items]}
        return {"harness": "unknown op " + repr(op)}
    except RecursionError as e:
        return {"err": {"kind": "RecursionError", "msg": str(e), "pos": None, "lineno": None, "colno": None}}
    except Exception as e:
        return err(e)

cases = json.loads(sys.stdin.read())
sys.setrecursionlimit(1000)
print(json.dumps([one(c) for c in cases], ensure_ascii=True))
'''


def capped(cmd, input_text: str, timeout: int = CHILD_TIMEOUT, cwd=None, env=None):
    """EVERY child of this harness runs under the repo's ONE spawn helper (tests/conformance/spawn.py: a 1 GiB Job
    Object memory cap, a bounded output capture, the timeout, no orphan) -- feedback_cap_subprocess_resources. The
    input is handed over through a file (run_capped has no stdin), the child reads it on `sys.argv[-1]`."""
    import tempfile
    fd, path = tempfile.mkstemp(prefix="pyths_regex_in_", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(input_text)
        rc, out, err = spawn.run_capped([*cmd, path], cwd=cwd or REPO, env=env or O.child_env(), timeout=timeout,
                                        oracle=True)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    if rc == spawn.TIMEOUT_RC:
        raise RuntimeError(f"child timed out after {timeout}s (a timeout is a FAILURE, never a pass): {cmd[:1]}")
    if rc == spawn.RESOURCE_RC:
        raise RuntimeError(f"child exceeded the {spawn.MEM_LIMIT >> 20} MiB memory cap: {cmd[:1]} -- a case that needs "
                           "more than that on CPython is a harness design problem (drive it through a test entry)")
    return rc, out, err


def run_cpython(cases: list[dict]) -> list[dict]:
    # KNOWN NOTE (review r1 N4, left as is): the transport is JSON, and `json.loads` merges an escaped ADJACENT lone
    # high+low surrogate pair ('😀') into one astral character, while `sre_diff` receives the two code points
    # -- the two sides then see different patterns (CPython LITERAL 128512 vs Rust LITERAL 55357 / 56832). That can
    # only give a false RED, never a false GREEN, and no generator here emits such pairs. Shipping code-point lists
    # would close it (the C-14 injectivity class).
    cmd = O.oracle("3.14")
    rc, out, err = capped([*cmd, "-c", CPYTHON_SIDE.replace("sys.stdin.read()", "open(sys.argv[-1], encoding='utf-8').read()")],
                          json.dumps(cases, ensure_ascii=True))
    if rc != 0:
        raise RuntimeError(f"CPython side failed (rc {rc}): {err[-2000:]}")
    res = json.loads(out.splitlines()[-1])
    if len(res) != len(cases):
        raise RuntimeError(f"CPython side answered {len(res)} of {len(cases)} cases")
    return res


# ------------------------------------------------------------------ the Rust side
def cargo_target() -> Path:
    return Path(os.environ.get("CARGO_TARGET_DIR") or (REPO / "target"))


def sre_diff_bin(faults: tuple[str, ...] = ()) -> Path:
    """The `sre_diff` binary with the given `fault-<name>` features (built on demand; cached per feature set)."""
    env_bin = os.environ.get("PYTHSCRIBE_SRE_DIFF")
    if not faults and env_bin:
        p = Path(env_bin)
        O.require_oracle(p.is_file(), f"PYTHSCRIBE_SRE_DIFF={env_bin} is not a file")
        return p
    O.require_oracle(shutil.which("cargo") is not None, "cargo (to build pyths_sre's sre_diff harness)")
    # cargo writes every feature set to the SAME output path, so each variant is copied to its own stable file
    suffix = "-plain" if not faults else "-" + "-".join(faults)
    exe = ".exe" if os.name == "nt" else ""
    target = cargo_target()
    final = target / "release" / f"sre_diff{suffix}{exe}"
    features = ",".join(["native"] + [f"fault-{f}" for f in faults])
    r = subprocess.run(["cargo", "build", "--release", "-p", "pyths_sre", "--features", features, "--bin", "sre_diff"],
                       cwd=REPO, capture_output=True, text=True, timeout=1800,
                       env=os.environ | {"CARGO_BUILD_JOBS": os.environ.get("CARGO_BUILD_JOBS", "4")})
    if r.returncode != 0:
        raise RuntimeError(f"cargo build of sre_diff ({features}) failed:\n{r.stderr[-3000:]}")
    built = target / "release" / f"sre_diff{exe}"
    shutil.copy2(built, final)
    return final


def _hex(s: str) -> str:
    return " ".join(f"{ord(c):x}" for c in s)


def _unhex_cps(field: str) -> str:
    return "".join(chr(int(h, 16)) for h in field.split(" ") if h)


def _unhex_utf8(field: str) -> str:
    return bytes.fromhex(field).decode("utf-8")


def format_msg(template: str, args: list[str], subject: str) -> str:
    """CPython's message from the Rust template + argument spans (`%r` through this interpreter's repr)."""
    out = []
    i = 0
    ai = 0
    while i < len(template):
        if template[i] == "%" and i + 1 < len(template) and template[i + 1] in "rsda":
            kind = template[i + 1]
            a = args[ai] if ai < len(args) else "I:?"
            ai += 1
            tag, _, rest = a.partition(":")
            if tag == "S":
                s, e = (int(x) for x in rest.split(":"))
                text = subject[s:e]
                out.append(repr(text) if kind in "ra" else text)
            elif tag == "D":
                s, e = (int(x) for x in rest.split(":"))
                out.append(str(int(subject[s:e])))
            else:
                out.append(rest)
            i += 2
        else:
            out.append(template[i])
            i += 1
    return "".join(out)


def _decode_rust(line: str, case: dict) -> dict:
    f = line.split("\t")
    if f[0] == "ERR":
        kind, _tid, template, pos, lineno, colno, args = f[1:8]
        subject = case["tpl"] if (case["op"] == "template" and kind not in ("PatternError",)
                                  and False) else case["pattern"]
        if case["op"] == "template" and _template_error_in_template(template):
            subject = case["tpl"]
        arglist = [a for a in args.split(";") if a]
        opt = lambda v: None if v == "-" else int(v)  # noqa: E731
        return {"err": {"kind": kind, "msg": format_msg(template, arglist, subject), "pos": opt(pos),
                        "lineno": opt(lineno), "colno": opt(colno)}}
    if f[0] != "OK":
        return {"harness": line}
    if case["op"] == "parse":
        return {"ok": _unhex_utf8(f[1])}
    if case["op"] == "code":
        words, groups, flags, gi, dis = f[1:6]
        groupindex = {}
        for item in gi.split(";"):
            if item:
                name, _, g = item.rpartition("=")
                groupindex[_unhex_cps(name)] = int(g)
        return {"ok": {"code": [int(w) for w in words.split(",") if w], "groups": int(groups),
                       "groupindex": groupindex, "flags": int(flags), "dis": _unhex_utf8(dis)}}
    items = []
    for item in f[1].split(";"):
        if not item:
            continue
        tag, _, rest = item.partition(":")
        items.append(["L", _unhex_cps(rest)] if tag == "L" else ["G", int(rest)])
    return {"ok": items}


# A template error's spans index the TEMPLATE; a pattern error's (raised while compiling the pattern) index the pattern.
# `parse_template` can raise only these templates (plus the Tokenizer's trailing-backslash one).
_TEMPLATE_ONLY = ("missing <", "missing group name", "missing >, unterminated name", "bad character in group name %r",
                  "unknown group name %r", "invalid group reference %d",
                  "octal escape value %s outside of range 0-0o377", "bad escape %s", "bad escape (end of pattern)")


def _template_error_in_template(template_text: str) -> bool:
    return template_text in _TEMPLATE_ONLY


def run_rust(cases: list[dict], faults: tuple[str, ...] = ()) -> list[dict]:
    exe = sre_diff_bin(faults)
    lines = []
    for c in cases:
        if c["op"] == "template":
            lines.append(f"template\t{c['flags']}\t{_hex(c['pattern'])}\t{_hex(c['tpl'])}")
        else:
            lines.append(f"{c['op']}\t{c['flags']}\t{_hex(c['pattern'])}\t{c.get('preset', 0)}")
    # the harness binary reads its requests from the file named by its one argument (capped like the oracle)
    rc, stdout, stderr = capped([str(exe), "--file"], "\n".join(lines) + "\n")
    if rc != 0:
        raise RuntimeError(f"sre_diff exited {rc}: {stderr[-2000:]}")
    out = [ln for ln in stdout.splitlines() if ln]
    if len(out) != len(cases):
        raise RuntimeError(f"sre_diff answered {len(out)} of {len(cases)} lines")
    return [_decode_rust(ln, c) for ln, c in zip(out, cases)]


def rust_faults(faults: tuple[str, ...] = ()) -> list[str]:
    exe = sre_diff_bin(faults)
    _rc, stdout, _err = capped([str(exe), "--file"], "faults\n", timeout=30)
    line = stdout.rstrip("\r\n")
    assert line.startswith("OK\t"), line
    return [x for x in line[3:].split(",") if x]


# ------------------------------------------------------------------ compare
_NAMED_ESCAPE = re.compile(r"(?<!\\)(?:\\\\)*\\N")


def refused_named_escape(case: dict, rust: dict) -> bool:
    """requirements 4.8: a `\\N` escape in the PATTERN is refused loudly (NotImplementedError naming it), whatever
    CPython does with it."""
    return ("err" in rust and rust["err"]["kind"] == "NotImplementedError"
            and "\\N" in rust["err"]["msg"] and bool(_NAMED_ESCAPE.search(case["pattern"])))


def documented_depth_divergence(case: dict, cp: dict, rust: dict) -> bool:
    """requirements 4.2.1: above SRE_MAX_DEPTH (300) the port raises RecursionError where CPython (threshold ~450-500
    from the top level) still succeeds -- one-directional and loud, a documented value-domain contract."""
    return ("err" in rust and rust["err"]["kind"] == "RecursionError" and nesting_depth(case["pattern"]) > 300
            and ("ok" in cp or ("err" in cp and cp["err"]["kind"] == "RecursionError")))


def documented_too_many_groups_quirk(case: dict, cp: dict, rust: dict) -> bool:
    """CPython re-raises `opengroup`'s "too many groups" through `source.error(err.msg, len(name) + 1)`, which is its
    own TypeError (`len(None)`) for an UNNAMED group; the port raises the PatternError (offset 1). Documented."""
    return ("err" in rust and rust["err"]["msg"] == "too many groups" and "err" in cp
            and cp["err"]["kind"] == "TypeError" and "NoneType" in cp["err"]["msg"])


def _short(case: dict) -> str:
    c = dict(case)
    for k in ("pattern", "tpl"):
        if k in c and len(c[k]) > 80:
            c[k] = c[k][:40] + f"...[{len(c[k])} cps]..." + c[k][-30:]
    return repr(c)


def mismatch(case: dict, cp: dict, rust: dict) -> str | None:
    """None when the Rust outcome equals CPython's (or is a documented divergence); else a one-line ready SPOT."""
    if refused_named_escape(case, rust) or documented_depth_divergence(case, cp, rust) \
            or documented_too_many_groups_quirk(case, cp, rust):
        return None
    if "harness" in cp or "harness" in rust:
        return f"{_short(case)}: harness failure cpython={cp} rust={rust}"
    if "err" in cp or "err" in rust:
        if cp == rust:
            return None
        return f"{_short(case)}: cpython {cp} != rust {rust}"
    if case["op"] == "code":
        a, b = cp["ok"], rust["ok"]
        if a["code"] != b["code"]:
            k = next((i for i, (x, y) in enumerate(zip(a["code"], b["code"])) if x != y), min(len(a["code"]), len(b["code"])))
            return (f"{case!r}: code differs at word {k}: cpython {a['code'][k:k + 6]} != rust {b['code'][k:k + 6]} "
                    f"(lengths {len(a['code'])} / {len(b['code'])})")
        for key in ("groups", "groupindex", "flags", "dis"):
            # `Pattern.groupindex` order is observable (`list(p.groupindex)`, insertion order): compare it as an
            # ordered item list, never as a dict (review r1 N2)
            if (list(a[key].items()) != list(b[key].items())) if key == "groupindex" else (a[key] != b[key]):
                return f"{case!r}: {key} differs: cpython {a[key]!r} != rust {b[key]!r}"
        return None
    if cp["ok"] != rust["ok"]:
        return f"{case!r}: cpython {cp['ok']!r} != rust {rust['ok']!r}"
    return None


def diff(cases: list[dict], faults: tuple[str, ...] = ()) -> list[str]:
    """Run both sides over `cases` (batched) and return the mismatches."""
    out = []
    for i in range(0, len(cases), MAX_BATCH):
        batch = cases[i:i + MAX_BATCH]
        cp = run_cpython(batch)
        rs = run_rust(batch, faults)
        for c, a, b in zip(batch, cp, rs):
            m = mismatch(c, a, b)
            if m:
                out.append(m)
    return out


def self_check():
    """C-29: the driver captures `dump()`'s STDOUT; a driver comparing its return value (None on both sides) fails here
    before any comparison runs."""
    res = run_cpython([{"op": "parse", "pattern": "a|b", "flags": 0}, {"op": "parse", "pattern": "\\Z", "flags": 0}])
    want = ["IN\n  LITERAL 97\n  LITERAL 98\n", "AT AT_END_STRING\n"]
    got = [r.get("ok") for r in res]
    if got != want:
        raise AssertionError(f"driver self-check: captured dumps {got!r} != {want!r} (pattern a|b, \\Z)")


def case(op: str, pattern: str, flags: int = 0, tpl: str | None = None, preset: int = 0) -> dict:
    c = {"op": op, "pattern": pattern, "flags": flags}
    if tpl is not None:
        c["tpl"] = tpl
    if preset:
        c["preset"] = preset
    return c


def nesting_depth(pattern: str) -> int:
    """The group nesting depth of `pattern` (an upper bound: `(` outside classes/escapes), for the depth accept rule."""
    depth = best = 0
    i = 0
    in_class = False
    while i < len(pattern):
        c = pattern[i]
        if c == "\\":
            i += 2
            continue
        if in_class:
            if c == "]":
                in_class = False
        elif c == "[":
            in_class = True
        elif c == "(":
            depth += 1
            best = max(best, depth)
        elif c == ")":
            depth = max(0, depth - 1)
        i += 1
    return best
